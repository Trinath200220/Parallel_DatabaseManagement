"""
Telegram alerts for database failure detection.

Sends a message when a cluster node goes offline or comes back online,
including a simulated disconnect from the dashboard. Repeat alerts for the
same node and state are held for TELEGRAM_ALERT_COOLDOWN_SECONDS.

Settings come from the environment (same names as SERVER_HEALTH_MONITORING):
TELEGRAM_ENABLED, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
TELEGRAM_ALERT_COOLDOWN_SECONDS, TELEGRAM_SERVER_NAME.
"""
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import requests
from dotenv import load_dotenv

from app.report_card import (
    build_cluster_caption,
    build_cluster_report_html,
    display_active_primary,
    display_node_name,
    get_report_now,
    render_html_to_png,
)

load_dotenv()

logger = logging.getLogger("telegram_alerts")


def _flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


class TelegramAlerter:
    def __init__(self) -> None:
        self.enabled = _flag("TELEGRAM_ENABLED")
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        try:
            self.cooldown = max(0, int(os.getenv("TELEGRAM_ALERT_COOLDOWN_SECONDS", "300")))
        except ValueError:
            self.cooldown = 300
        self.server_name = (
            os.getenv("TELEGRAM_SERVER_NAME")
            or os.getenv("SERVER_NAME")
            or "Parallel Database Cluster"
        ).strip()
        self.visual_reports = _flag("TELEGRAM_VISUAL_REPORTS", "true")
        self._last_sent: Dict[str, float] = {}
        self._lock = threading.Lock()

    def configured(self) -> bool:
        return bool(self.enabled and self.token and self.chat_id)

    def status(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "configured": self.configured(),
            "server_name": self.server_name,
            "cooldown_seconds": self.cooldown,
            "has_token": bool(self.token),
            "has_chat_id": bool(self.chat_id),
        }

    def notify_started(self, cluster_state: Dict[str, Any]) -> None:
        nodes = cluster_state.get("nodes") or []
        lines = [
            "Parallel database monitor is running.",
            f"Server: {self.server_name}",
            f"Serving from: {display_active_primary(cluster_state.get('active_primary'), nodes)}",
            "",
        ]
        if not nodes:
            lines.append("No database nodes are registered.")
        for node in nodes:
            mark = "ONLINE" if node.get("is_online") else "OFFLINE"
            host = node.get("host") or "?"
            port = node.get("port") or ""
            db = node.get("db") or ""
            lines.append(f"- {display_node_name(node)}: {mark} ({host}:{port}/{db})")
        lines.append("")
        lines.append("Alerts are sent when a database goes offline or recovers.")
        fallback_text = "\n".join(lines)
        caption = build_cluster_caption(
            cluster_state,
            server_name=self.server_name,
            title="STARTUP SNAPSHOT — Parallel Database Monitor",
            detail="Alerts are sent when a database goes offline or recovers.",
        )
        self.enqueue(
            "startup",
            fallback_text,
            bypass_cooldown=True,
            cluster_state=cluster_state,
            report_type="Startup Snapshot",
            caption=caption,
        )

    def notify_node(
        self,
        node: Dict[str, Any],
        online: bool,
        active_primary: str,
        cluster_state: Optional[Dict[str, Any]] = None,
    ) -> None:
        node_id = str(node.get("id") or node.get("name") or "node")
        name = display_node_name(node)
        nodes_list = (cluster_state or {}).get("nodes") or [node]
        serving_from = display_active_primary(active_primary, nodes_list)
        host = node.get("host") or "?"
        port = node.get("port") or ""
        db = node.get("db") or ""
        reason = (node.get("last_error") or "").strip()
        simulated = "simulated" in reason.lower()
        when_dt = get_report_now()
        when = when_dt.strftime(f"%Y-%m-%d %H:%M:%S {when_dt.tzname() or 'IST'}")

        if online:
            text = (
                f"DATABASE ONLINE\n\n"
                f"Server: {self.server_name}\n"
                f"Node: {name}\n"
                f"Host: {host}:{port}\n"
                f"Database: {db}\n"
                f"Serving from: {serving_from}\n"
                f"Time: {when}\n\n"
                f"{name} is back online. Reads can use it again and missing rows will be copied from the healthy nodes."
            )
            state_snapshot = cluster_state or {"active_primary": serving_from, "nodes": [node]}
            caption = build_cluster_caption(
                state_snapshot,
                server_name=self.server_name,
                title=f"DATABASE ONLINE — {name}",
                detail=f"{name} is back online. Reads can use it again and missing rows will be synced.",
            )
            self.enqueue(
                f"up:{node_id}",
                text,
                cluster_state=state_snapshot,
                report_type=f"Restored · {name}",
                banner_state="healthy",
                banner_title="✓ System Restored",
                banner_text=f"{name} is back online. Reads can use it again and missing rows will be copied from the healthy nodes.",
                caption=caption,
            )
            return

        kind = "SIMULATED OUTAGE" if simulated else "DATABASE OFFLINE"
        detail = reason or "No response to the health check."
        text = (
            f"{kind}\n\n"
            f"Server: {self.server_name}\n"
            f"Node: {name}\n"
            f"Host: {host}:{port}\n"
            f"Database: {db}\n"
            f"Reason: {detail[:400]}\n"
            f"Now serving from: {serving_from}\n"
            f"Time: {when}\n\n"
            f"This node is skipped. Traffic continues on the remaining online databases."
        )
        state_snapshot = cluster_state or {"active_primary": serving_from, "nodes": [node]}
        caption = build_cluster_caption(
            state_snapshot,
            server_name=self.server_name,
            title=f"{kind} — {name}",
            detail=f"Reason: {detail[:250]}",
        )
        self.enqueue(
            f"down:{node_id}",
            text,
            cluster_state=state_snapshot,
            report_type=f"{kind.title()} · {name}",
            banner_state="critical" if active_primary == "ALL NODES OFFLINE" else "warning",
            banner_title=f"▲ {kind.title()}",
            banner_text=f"{name} ({host}:{port}) is offline: {detail[:180]}. Now serving from: {serving_from}.",
            caption=caption,
        )

    def notify_all_down(
        self,
        active_primary: str,
        cluster_state: Optional[Dict[str, Any]] = None,
    ) -> None:
        when_dt = get_report_now()
        when = when_dt.strftime(f"%Y-%m-%d %H:%M:%S {when_dt.tzname() or 'IST'}")
        text = (
            f"ALL DATABASES OFFLINE\n\n"
            f"Server: {self.server_name}\n"
            f"Status: {active_primary}\n"
            f"Time: {when}\n\n"
            f"Every database node failed the health check. Logins and writes cannot be saved until one node answers."
        )
        state_snapshot = cluster_state or {"active_primary": active_primary, "nodes": []}
        caption = build_cluster_caption(
            state_snapshot,
            server_name=self.server_name,
            title="ALL DATABASES OFFLINE",
            detail="Every database node failed the health check.",
        )
        self.enqueue(
            "all_down",
            text,
            cluster_state=state_snapshot,
            report_type="Critical Outage · All Nodes",
            banner_state="critical",
            banner_title="▲ Critical Outage",
            banner_text="Every database node failed the health check. Logins and writes cannot be saved until one node answers.",
            caption=caption,
        )

    def enqueue(
        self,
        key: str,
        text: str,
        bypass_cooldown: bool = False,
        *,
        cluster_state: Optional[Dict[str, Any]] = None,
        report_type: str = "Cluster Alert",
        banner_state: Optional[str] = None,
        banner_title: Optional[str] = None,
        banner_text: Optional[str] = None,
        caption: Optional[str] = None,
    ) -> None:
        if not self.configured():
            logger.info("[Telegram] Alert skipped (%s): Telegram is disabled or missing token/chat id.", key)
            return
        now = time.monotonic()
        with self._lock:
            last = self._last_sent.get(key)
            if not bypass_cooldown and last is not None and (now - last) < self.cooldown:
                logger.info("[Telegram] Alert suppressed by cooldown (%s).", key)
                return
            self._last_sent[key] = now
        visual_meta = None
        if self.visual_reports and cluster_state is not None:
            # Snapshot mutable state on the calling thread before background rendering
            nodes_copy = [dict(n) for n in (cluster_state.get("nodes") or [])]
            visual_meta = {
                "cluster_state": {
                    "active_primary": cluster_state.get("active_primary"),
                    "nodes": nodes_copy,
                },
                "report_type": report_type,
                "banner_state": banner_state,
                "banner_title": banner_title,
                "banner_text": banner_text,
                "caption": caption or text[:1024],
            }
        threading.Thread(
            target=self._deliver,
            args=(key, text, visual_meta),
            name="telegram-alert",
            daemon=True,
        ).start()

    def _post_with_retry(self, method: str, **req_kwargs) -> Dict[str, Any]:
        """Send one Telegram Bot API request with bounded retries and 429 Retry-After."""
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        last_reason = "not sent"
        for attempt in range(1, 4):
            try:
                response = requests.post(url, timeout=15, **req_kwargs)
                try:
                    body = response.json()
                except ValueError:
                    body = {}
                if response.ok and isinstance(body, dict) and body.get("ok") is True:
                    return {"delivery": "sent", "attempts": attempt}
                description = body.get("description") if isinstance(body, dict) else ""
                last_reason = f"HTTP {response.status_code} {description}".strip()
                retryable = response.status_code in {408, 429} or response.status_code >= 500
                if not retryable or attempt == 3:
                    return {"delivery": "failed", "attempts": attempt, "reason": last_reason}
                delay = 1.5 * attempt
                if response.status_code == 429:
                    params = body.get("parameters") if isinstance(body, dict) else None
                    retry_after = params.get("retry_after") if isinstance(params, dict) else None
                    retry_after = retry_after or response.headers.get("Retry-After")
                    try:
                        if retry_after is not None:
                            delay = min(30.0, max(delay, float(retry_after)))
                    except (TypeError, ValueError):
                        pass
                time.sleep(delay)
                continue
            except requests.RequestException as exc:
                last_reason = type(exc).__name__
            if attempt < 3:
                time.sleep(1.5 * attempt)
        return {"delivery": "failed", "attempts": 3, "reason": last_reason}

    def send_message(self, text: str) -> Dict[str, Any]:
        """Send one text message and return Telegram's result."""
        return self._post_with_retry("sendMessage", json={"chat_id": self.chat_id, "text": text[:4000]})

    def send_photo(self, image_bytes: bytes, caption: str = "", filename: str = "cluster-health.png") -> Dict[str, Any]:
        """Send one PNG report card photo with optional caption."""
        data: Dict[str, Any] = {"chat_id": self.chat_id}
        if caption:
            data["caption"] = caption[:1024]
        return self._post_with_retry(
            "sendPhoto",
            data=data,
            files={"photo": (filename, image_bytes, "image/png")},
        )

    def _deliver(self, key: str, text: str, visual_meta: Optional[Dict[str, Any]] = None) -> None:
        result: Optional[Dict[str, Any]] = None
        if visual_meta is not None:
            try:
                snapshot = visual_meta["cluster_state"]
                html_doc = build_cluster_report_html(
                    snapshot,
                    server_name=self.server_name,
                    report_type=visual_meta["report_type"],
                    banner_state=visual_meta.get("banner_state"),
                    banner_title=visual_meta.get("banner_title"),
                    banner_text=visual_meta.get("banner_text"),
                )
                png_bytes = render_html_to_png(html_doc, node_count=len(snapshot.get("nodes") or []))
                result = self.send_photo(png_bytes, caption=visual_meta["caption"])
            except Exception as exc:
                logger.warning("[Telegram] Visual report failed (%s): %s. Falling back to text.", key, exc)

        if not result or result.get("delivery") != "sent":
            result = self.send_message(text)

        reason = str(result.get("reason") or "")
        if self.token:
            reason = reason.replace(self.token, "***")
        if result.get("delivery") == "sent":
            logger.info("[Telegram] Alert sent (%s) in %s attempt(s).", key, result.get("attempts"))
        else:
            logger.error("[Telegram] Alert failed (%s): %s", key, reason)


telegram_alerter = TelegramAlerter()


def reload_alerter() -> TelegramAlerter:
    """Rebuild the process-wide alerter after environment values change."""
    global telegram_alerter
    telegram_alerter = TelegramAlerter()
    return telegram_alerter
