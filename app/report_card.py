"""
Visual HTML-to-PNG cluster health report card generator for Telegram alerts.

Matches the SERVER_HEALTH_MONITORING report card design (Image 2) and renders
it to a crisp PNG via Playwright or headless Chromium/Google Chrome.
"""
from datetime import datetime, timedelta, timezone
from html import escape
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


CARD_STYLE = """
* { box-sizing: border-box; }
body { margin: 0; background: #eef3f9; color: #1b2b4b; font: 16px/1.4 'Inter', 'Segoe UI', system-ui, -apple-system, sans-serif; }
main.report-card { width: 1050px; background: #ffffff; border-radius: 22px; padding: 24px 28px 22px; border: 1px solid #d7e2ef; }
.hdr { display: flex; justify-content: space-between; align-items: center; gap: 16px; padding-bottom: 16px; border-bottom: 1.5px solid #e4edf7; }
.hdr-left { display: flex; align-items: center; gap: 16px; }
.hdr-icon { width: 56px; height: 56px; flex: 0 0 auto; }
.hdr-divider { width: 2px; height: 48px; background: #dce6f2; }
.hdr h1 { margin: 0; font-size: 31px; font-weight: 800; letter-spacing: -.02em; color: #162647; line-height: 1.1; }
.hdr-sub { margin: 3px 0 0; font-size: 16px; color: #546884; font-weight: 500; }
.agent-badge { display: flex; align-items: center; gap: 10px; padding: 10px 16px; border-radius: 14px; background: #f4f8fd; border: 1.5px solid #d5e3f4; color: #1d355e; }
.agent-badge strong { display: block; font-size: 15px; font-weight: 700; line-height: 1.2; }
.agent-badge span { display: block; font-size: 13px; color: #526785; }
.meta-box { margin-top: 14px; background: #edf4fc; border: 1px solid #d3e3f5; border-radius: 14px; padding: 14px 20px; display: grid; grid-template-columns: 1.25fr 1fr; gap: 18px; }
.meta-col { display: grid; gap: 6px; }
.meta-col + .meta-col { border-left: 1.5px solid #cfe0f3; padding-left: 20px; }
.meta-row { display: grid; grid-template-columns: 120px 1fr; gap: 8px; align-items: baseline; font-size: 15px; }
.meta-k { color: #4f6482; font-weight: 600; }
.meta-v { color: #162647; font-weight: 700; overflow-wrap: anywhere; }
.summary-bar { margin-top: 14px; border-radius: 16px; padding: 14px 18px; display: flex; justify-content: space-between; align-items: center; gap: 16px; border: 1.5px solid transparent; }
.summary-bar.critical { background: #fdecef; border-color: #f6c7cf; }
.summary-bar.warning { background: #fef5e4; border-color: #f8dda9; }
.summary-bar.healthy { background: #eaf8ef; border-color: #bfe8cd; }
.overall-box { display: flex; flex-direction: column; align-items: flex-start; gap: 7px; }
.overall-title { font-size: 17px; font-weight: 700; color: #1a2947; }
.summary-tiles { display: flex; gap: 10px; }
.tile { min-width: 112px; border-radius: 12px; padding: 10px 14px; text-align: center; background: #ffffff; border: 1px solid #d7e3f0; }
.tile strong { display: block; font-size: 26px; font-weight: 800; line-height: 1.05; font-variant-numeric: tabular-nums; }
.tile span { display: inline-flex; align-items: center; gap: 5px; margin-top: 4px; font-size: 13px; font-weight: 700; color: #3f5574; }
.tile.total { background: #e8f1fc; border-color: #cadef7; }
.tile.total strong { color: #153e80; }
.tile.ok { background: #e6f7ec; border-color: #bee8cd; }
.tile.ok strong { color: #15803d; }
.tile.crit { background: #fde6ea; border-color: #f4bec8; }
.tile.crit strong { color: #dc2626; }
.tile.warn { background: #fef3d9; border-color: #f6d58e; }
.tile.warn strong { color: #b45309; }
.rows { margin-top: 14px; display: grid; gap: 11px; }
.comp-row { display: grid; grid-template-columns: 245px 1fr 225px 140px; align-items: center; gap: 15px; padding: 14px 18px; border-radius: 16px; background: #ffffff; border: 1.5px solid #dce6f2; }
.comp-row.critical { background: #fff8f9; border-color: #f1b3bd; }
.comp-row.warning { background: #fffdf7; border-color: #f5d38a; }
.comp-id { display: flex; align-items: center; gap: 13px; min-width: 0; }
.comp-ico { width: 42px; height: 42px; border-radius: 11px; background: #eff5fc; display: grid; place-items: center; color: #205295; flex: 0 0 auto; }
.comp-row.critical .comp-ico { background: #fde9ec; color: #c81e32; }
.comp-row.warning .comp-ico { background: #fef3dc; color: #b45309; }
.comp-id h2 { margin: 0; font-size: 18px; font-weight: 800; color: #152544; line-height: 1.15; overflow-wrap: anywhere; }
.comp-id p { margin: 2px 0 0; font-size: 12.5px; color: #5b6e89; font-weight: 500; overflow-wrap: anywhere; }
.comp-mid { border-left: 1.5px solid #e4ecf5; padding-left: 16px; min-width: 0; }
.comp-right { min-width: 0; font-size: 13.5px; color: #334866; display: grid; gap: 4px; }
.comp-status { display: flex; justify-content: flex-end; }
.kv { display: flex; justify-content: space-between; gap: 8px; font-size: 13.5px; }
.kv span { color: #586c87; font-weight: 600; }
.kv strong { color: #152544; font-weight: 700; text-align: right; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.bar-wrap { margin-top: 6px; }
.bar-label { display: flex; justify-content: space-between; font-size: 12px; color: #4f6482; font-weight: 600; margin-bottom: 3px; }
.bar { height: 9px; border-radius: 99px; background: #e2e9f2; overflow: hidden; }
.bar span { display: block; height: 100%; border-radius: 99px; }
.chk { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 600; color: #1e3153; margin: 3px 0; }
.chk-dot { width: 18px; height: 18px; border-radius: 99px; display: inline-grid; place-items: center; font-size: 11px; font-weight: 800; color: #fff; flex: 0 0 auto; }
.chk-dot.ok { background: #22a947; }
.chk-dot.bad { background: #dc2626; }
.pill { display: inline-flex; align-items: center; justify-content: center; gap: 6px; padding: 6px 13px; border-radius: 99px; font-size: 13px; font-weight: 800; letter-spacing: .03em; color: #fff; white-space: nowrap; }
.pill-lg { padding: 8px 16px; font-size: 16px; }
.pill-ico { width: 16px; height: 16px; flex: 0 0 auto; }
.pill.healthy { background: #1e9e49; }
.pill.warning { background: #d97706; }
.pill.critical { background: #dc2626; }
.sub { font-size: 12.5px; color: #526785; overflow-wrap: anywhere; }
.incident-banner { margin-top: 14px; border-radius: 14px; padding: 12px 18px; display: flex; align-items: center; gap: 16px; border: 1.5px solid #f1b3bd; background: #fdf0f2; }
.incident-banner.healthy { border-color: #bfe8cd; background: #eefaf2; }
.incident-banner.warning { border-color: #f6d58e; background: #fff9eb; }
.incident-title { display: flex; align-items: center; gap: 8px; font-size: 16px; font-weight: 800; color: #b91c1c; white-space: nowrap; padding-right: 16px; border-right: 1.5px solid #e7bcc4; }
.incident-banner.healthy .incident-title { color: #15803d; border-right-color: #bfe8cd; }
.incident-banner.warning .incident-title { color: #b45309; border-right-color: #f3d08a; }
.incident-text { font-size: 14px; color: #1f3050; font-weight: 500; overflow-wrap: anywhere; }
.card-footer { margin-top: 10px; display: flex; justify-content: space-between; font-size: 12px; color: #64748b; }
"""


_DEFAULT_SITE_A_PREFIX = "Site A ("
_DEFAULT_SITE_B_PREFIX = "Site B ("
_APP_DIR = os.path.dirname(os.path.abspath(__file__))


def _read_dashboard_site_labels() -> Tuple[str, str]:
    """Read the current Site A / Site B display names directly from the dashboard UI files."""
    label_a = "Main Database"
    label_b = "Backup Database"

    script_path = os.path.join(_APP_DIR, "static", "script.js")
    if os.path.isfile(script_path):
        try:
            with open(script_path, "r", encoding="utf-8") as f:
                js = f.read()
            ma = re.search(r"replace\(/Site A/g,\s*['\"]([^'\"]+)['\"]\)", js)
            mb = re.search(r"replace\(/Site B/g,\s*['\"]([^'\"]+)['\"]\)", js)
            if ma:
                label_a = ma.group(1).strip()
            if mb:
                label_b = mb.group(1).strip()
            if ma or mb:
                return label_a, label_b
        except Exception:
            pass

    dash_path = os.path.join(_APP_DIR, "templates", "dashboard.html")
    if os.path.isfile(dash_path):
        try:
            with open(dash_path, "r", encoding="utf-8") as f:
                html = f.read()
            ma = re.search(r"<!--\s*SITE A CARD.*?<h3>([^<]+)</h3>", html, re.DOTALL)
            mb = re.search(r"<!--\s*SITE B CARD.*?<h3>([^<]+)</h3>", html, re.DOTALL)
            if ma:
                label_a = ma.group(1).strip()
            if mb:
                label_b = mb.group(1).strip()
        except Exception:
            pass

    return label_a, label_b


def display_node_name(node: Dict[str, Any]) -> str:
    """Return the dynamic dashboard display name for a cluster node."""
    node_id = str(node.get("id") or "").strip().lower()
    raw_name = str(node.get("name") or "").strip()
    if node_id in ("site_a", "site_b"):
        default_prefix = _DEFAULT_SITE_A_PREFIX if node_id == "site_a" else _DEFAULT_SITE_B_PREFIX
        default_short = "Site A" if node_id == "site_a" else "Site B"
        if not raw_name or raw_name == default_short or raw_name.startswith(default_prefix):
            label_a, label_b = _read_dashboard_site_labels()
            return label_a if node_id == "site_a" else label_b
        return raw_name
    return raw_name or str(node.get("id") or "Database Node")


def display_active_primary(
    active_primary: Optional[str],
    nodes: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Map active primary label using the dynamic node display names."""
    val = str(active_primary or "Unknown")
    node_by_id = {str(n.get("id") or "").lower(): n for n in (nodes or [])}
    label_a, label_b = _read_dashboard_site_labels()
    name_a = display_node_name(node_by_id["site_a"]) if "site_a" in node_by_id else label_a
    name_b = display_node_name(node_by_id["site_b"]) if "site_b" in node_by_id else label_b
    return val.replace("Site A", name_a).replace("Site B", name_b)


def _state_icon_svg(st: str) -> str:
    if st == "HEALTHY":
        return '<svg class="pill-ico" viewBox="0 0 16 16" fill="none"><circle cx="8" cy="8" r="7" fill="rgba(255,255,255,0.22)"/><path d="M5 8.2l2 2 4-4.2" stroke="#fff" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    if st == "WARNING":
        return '<svg class="pill-ico" viewBox="0 0 16 16" fill="none"><path d="M8 2L14.5 13.5H1.5L8 2z" fill="rgba(255,255,255,0.24)"/><path d="M8 6.2v3.6M8 11.7v.3" stroke="#fff" stroke-width="1.7" stroke-linecap="round"/></svg>'
    return '<svg class="pill-ico" viewBox="0 0 16 16" fill="none"><circle cx="8" cy="8" r="7" fill="rgba(255,255,255,0.22)"/><path d="M5.5 5.5l5 5M10.5 5.5l-5 5" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/></svg>'


def _badge_html(label: str, cls: str, large: bool = False) -> str:
    size_cls = " pill-lg" if large else ""
    return f'<span class="pill {cls}{size_cls}">{_state_icon_svg(label)}<span>{escape(label)}</span></span>'


def _db_icon_svg() -> str:
    return (
        '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">'
        '<ellipse cx="12" cy="5.5" rx="7.5" ry="2.8"/>'
        '<path d="M4.5 5.5v13c0 1.55 3.36 2.8 7.5 2.8s7.5-1.25 7.5-2.8v-13"/>'
        '<path d="M4.5 12c0 1.55 3.36 2.8 7.5 2.8s7.5-1.25 7.5-2.8"/>'
        '</svg>'
    )


def _bar_color(pct: float) -> str:
    if pct >= 90:
        return "#dc2626"
    if pct >= 75:
        return "#d97706"
    return "#22a947"


def _progress_bar(label: str, pct: Optional[float]) -> str:
    if pct is None:
        return ""
    width = min(100.0, max(0.0, float(pct)))
    return (
        f'<div class="bar-wrap">'
        f'<div class="bar-label"><span>{escape(label)}</span><strong>{width:.1f}%</strong></div>'
        f'<div class="bar"><span style="width:{width}%;background:{_bar_color(width)}"></span></div>'
        f'</div>'
    )


def get_report_now() -> datetime:
    """Return current time in configured report timezone (defaults to Asia/Kolkata IST)."""
    tz_name = (
        os.getenv("TELEGRAM_TIMEZONE")
        or os.getenv("REPORT_TIMEZONE")
        or os.getenv("TZ")
        or "Asia/Kolkata"
    ).strip()
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, Exception):
        tz = timezone(timedelta(hours=5, minutes=30), name="IST")
    return datetime.now(timezone.utc).astimezone(tz)


def build_cluster_report_html(
    cluster_state: Dict[str, Any],
    *,
    server_name: str = "Parallel Database Cluster",
    report_type: str = "Startup Snapshot",
    banner_state: Optional[str] = None,
    banner_title: Optional[str] = None,
    banner_text: Optional[str] = None,
) -> str:
    """Build a self-contained HTML report card matching SERVER_HEALTH_MONITORING."""
    now = get_report_now()
    tz_label = now.tzname() or "IST"
    date_str = now.strftime("%d %b %Y")
    time_str = f"{now.strftime('%I:%M:%S %p')} {tz_label}"

    nodes: List[Dict[str, Any]] = list(cluster_state.get("nodes") or [])
    if not nodes:
        nodes = [
            v for k, v in cluster_state.items()
            if isinstance(v, dict) and "is_online" in v and "host" in v
        ]

    total_count = len(nodes)
    online_count = sum(1 for n in nodes if n.get("is_online"))
    offline_count = total_count - online_count

    if total_count == 0 or online_count == 0:
        overall_label = "CRITICAL"
        overall_cls = "critical"
        badge_fill = "#dc2626"
    elif offline_count > 0:
        overall_label = "WARNING"
        overall_cls = "warning"
        badge_fill = "#d97706"
    else:
        overall_label = "HEALTHY"
        overall_cls = "healthy"
        badge_fill = "#22a947"

    active_primary = display_active_primary(cluster_state.get("active_primary"), nodes)

    tiles = [
        f'<div class="tile total"><strong>{total_count}</strong><span>Nodes</span></div>',
        f'<div class="tile ok"><strong>{online_count}</strong><span>Online</span></div>',
    ]
    if offline_count > 0:
        tiles.append(f'<div class="tile crit"><strong>{offline_count}</strong><span>Offline</span></div>')
    else:
        tiles.append('<div class="tile ok"><strong>0</strong><span>Issues</span></div>')

    node_rows: List[str] = []
    for node in nodes:
        is_up = bool(node.get("is_online"))
        row_cls = "" if is_up else "critical"
        pill_label = "HEALTHY" if is_up else "OFFLINE"
        pill_cls = "healthy" if is_up else "critical"

        name = display_node_name(node)
        host = node.get("host") or "?"
        port = node.get("port") or 5432
        db_name = node.get("db") or ""
        lat = node.get("latency_ms")
        lat_text = f"{lat} ms" if is_up and lat is not None else "Unavailable"

        if is_up:
            mid_html = (
                f'<div class="chk"><span class="chk-dot ok">✓</span>'
                f'<span>Query Status : <strong>Passed</strong></span></div>'
                f'<div class="chk"><span class="chk-dot ok">✓</span>'
                f'<span>Response Time : <strong>{escape(lat_text)}</strong></span></div>'
            )
            cpu_pct = node.get("cpu_percent")
            ram_pct = node.get("ram_percent")
            if cpu_pct is not None:
                mid_html += _progress_bar("Host CPU", cpu_pct)
            elif ram_pct is not None:
                mid_html += _progress_bar("Host RAM", ram_pct)
        else:
            err = (node.get("last_error") or "No response to health check.").strip()
            if len(err) > 120:
                err = err[:117] + "..."
            sim = node.get("simulated_offline", False) or "simulated" in err.lower()
            status_word = "Simulated Outage" if sim else "Failed"
            mid_html = (
                f'<div class="chk"><span class="chk-dot bad">✗</span>'
                f'<span>Query Status : <strong>{escape(status_word)}</strong></span></div>'
                f'<div class="sub">{escape(err)}</div>'
            )

        users_cnt = node.get("user_count", 0)
        files_cnt = node.get("file_count", 0)
        conn_used = node.get("connections_used")
        conn_max = node.get("connections_max")
        db_size = node.get("db_size_mb")

        right_parts = [
            f'<div class="kv"><span>Users / Files</span><strong>{users_cnt} / {files_cnt}</strong></div>'
        ]
        if is_up and conn_used is not None and conn_max is not None:
            right_parts.append(f'<div class="kv"><span>Connections</span><strong>{conn_used} / {conn_max}</strong></div>')
        if is_up and db_size is not None:
            right_parts.append(f'<div class="kv"><span>DB Size</span><strong>{db_size} MB</strong></div>')
        if not is_up:
            right_parts.append('<div class="kv"><span>Failover</span><strong>Skipped</strong></div>')

        node_rows.append(
            f'<section class="comp-row {row_cls}">'
            f'<div class="comp-id"><div class="comp-ico">{_db_icon_svg()}</div>'
            f'<div><h2>{escape(str(name))}</h2><p>{escape(f"{host}:{port} / {db_name}")}</p></div></div>'
            f'<div class="comp-mid">{mid_html}</div>'
            f'<div class="comp-right">{"".join(right_parts)}</div>'
            f'<div class="comp-status">{_badge_html(pill_label, pill_cls)}</div>'
            f'</section>'
        )

    b_state = banner_state or overall_cls
    if banner_title and banner_text:
        b_title = banner_title
        b_text = banner_text
    elif overall_cls == "healthy":
        b_title = "✓ System Status"
        b_text = f"All {total_count} database node(s) are online. Serving from {active_primary}."
    elif overall_cls == "warning":
        b_title = "▲ Failover Active"
        b_text = f"{offline_count} node(s) offline. Traffic automatically routed to {active_primary}."
    else:
        b_title = "▲ Critical Outage"
        b_text = "All database nodes are offline. Logins and writes cannot be saved until a node recovers."

    inc_html = (
        f'<div class="incident-banner {b_state}">'
        f'<div class="incident-title">{escape(b_title)}</div>'
        f'<div class="incident-text">{escape(b_text)}</div>'
        f'</div>'
    )

    header_svg = (
        '<svg class="hdr-icon" viewBox="0 0 64 64" fill="none">'
        '<rect x="6" y="8" width="40" height="12" rx="3" fill="#2c446e"/>'
        '<rect x="6" y="24" width="40" height="12" rx="3" fill="#2c446e"/>'
        '<rect x="6" y="40" width="40" height="12" rx="3" fill="#2c446e"/>'
        '<circle cx="13" cy="14" r="2.2" fill="#93c5fd"/><circle cx="13" cy="30" r="2.2" fill="#93c5fd"/><circle cx="13" cy="46" r="2.2" fill="#93c5fd"/>'
        f'<circle cx="46" cy="42" r="14" fill="{badge_fill}" stroke="#ffffff" stroke-width="3"/>'
        '<path d="M37 42h4l2.5-5 3.5 10 2.5-5h4" stroke="#ffffff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )
    bot_svg = (
        '<svg width="30" height="30" viewBox="0 0 32 32" fill="none" stroke="#2563eb" stroke-width="2">'
        '<rect x="5" y="9" width="22" height="16" rx="5"/><path d="M16 4v5M11 16h2M19 16h2M12 21h8"/></svg>'
    )

    return (
        f'<!doctype html><html lang="en"><meta charset="utf-8"><style>{CARD_STYLE}</style>'
        f'<main class="report-card">'
        f'<header class="hdr"><div class="hdr-left">{header_svg}<div class="hdr-divider"></div>'
        f'<div><h1>SERVER HEALTH REPORT</h1><div class="hdr-sub">Parallel Database Cluster Monitoring</div></div></div>'
        f'<div class="agent-badge">{bot_svg}<div><strong>Rule-Based Agent</strong><span>Cluster Monitoring</span></div></div></header>'
        f'<section class="meta-box">'
        f'<div class="meta-col">'
        f'<div class="meta-row"><span class="meta-k">Server</span><span class="meta-v">: {escape(server_name)}</span></div>'
        f'<div class="meta-row"><span class="meta-k">Serving From</span><span class="meta-v">: {escape(active_primary)}</span></div>'
        f'<div class="meta-row"><span class="meta-k">Report Type</span><span class="meta-v">: {escape(report_type)}</span></div>'
        f'</div><div class="meta-col">'
        f'<div class="meta-row"><span class="meta-k">Date</span><span class="meta-v">: {escape(date_str)}</span></div>'
        f'<div class="meta-row"><span class="meta-k">Time</span><span class="meta-v">: {escape(time_str)}</span></div>'
        f'<div class="meta-row"><span class="meta-k">Nodes</span><span class="meta-v">: {online_count} / {total_count} Online</span></div>'
        f'</div></section>'
        f'<section class="summary-bar {overall_cls}">'
        f'<div class="overall-box"><span class="overall-title">Overall System Status</span>{_badge_html(overall_label, overall_cls, large=True)}</div>'
        f'<div class="summary-tiles">{"".join(tiles)}</div></section>'
        f'<div class="rows">{"".join(node_rows)}</div>'
        f'{inc_html}'
        f'<footer class="card-footer"><span>Cluster: {escape(server_name)}</span>'
        f'<span>{escape(date_str)} · {escape(time_str)}</span></footer>'
        f'</main></html>'
    )


def build_cluster_caption(cluster_state: Dict[str, Any], *, server_name: str, title: str, detail: str = "") -> str:
    """Build a concise Telegram photo caption (<= 1024 chars)."""
    nodes = list(cluster_state.get("nodes") or [])
    online_count = sum(1 for n in nodes if n.get("is_online"))
    total_count = len(nodes)
    active_primary = display_active_primary(cluster_state.get("active_primary"), nodes)
    lines = [
        title,
        f"Server: {server_name}",
        f"Serving from: {active_primary}",
        f"Nodes: {online_count}/{total_count} online",
    ]
    if detail:
        lines.append("")
        lines.append(detail[:400])
    return "\n".join(lines)[:1024]


def _render_with_playwright(html_doc: str, executable: Optional[str]) -> Optional[bytes]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None

    with sync_playwright() as playwright:
        chromium = playwright.chromium
        browser_path = executable
        if os.path.isfile(chromium.executable_path):
            browser_path = chromium.executable_path
        if not browser_path:
            return None
        browser = chromium.launch(executable_path=browser_path, timeout=10_000)
        try:
            page = browser.new_page(viewport={"width": 1050, "height": 1000}, device_scale_factor=2)
            page.route("**/*", lambda route: route.abort())
            page.set_content(html_doc, wait_until="load", timeout=8_000)
            return page.locator("main").screenshot(timeout=8_000, animations="disabled")
        finally:
            browser.close()


def _render_with_chrome_cli(html_doc: str, executable: str, node_count: int) -> bytes:
    # Estimate height cleanly based on number of node rows (base ~470px + ~105px per node)
    est_height = max(560, 470 + max(1, node_count) * 105)
    with tempfile.TemporaryDirectory(prefix="db_report_") as tmpdir:
        html_path = os.path.join(tmpdir, "report.html")
        png_path = os.path.join(tmpdir, "report.png")
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html_doc)
        cmd = [
            executable,
            "--headless",
            "--no-sandbox",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            "--hide-scrollbars",
            f"--window-size=1050,{est_height}",
            "--force-device-scale-factor=2",
            f"--screenshot={png_path}",
            f"file://{html_path}",
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        with open(png_path, "rb") as f:
            return f.read()


def render_html_to_png(html_doc: str, node_count: int = 2) -> bytes:
    """Render an HTML report card to PNG bytes using Playwright or headless Chrome/Chromium."""
    executable = next(
        (path for name in ("chromium", "chromium-browser", "google-chrome") if (path := shutil.which(name))),
        None,
    )
    png_bytes = _render_with_playwright(html_doc, executable)
    if png_bytes:
        return png_bytes
    if executable:
        return _render_with_chrome_cli(html_doc, executable, node_count=node_count)
    raise FileNotFoundError("No headless Chromium or Google Chrome executable found for report image rendering.")
