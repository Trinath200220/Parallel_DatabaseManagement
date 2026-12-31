import asyncio
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("TELEGRAM_ENABLED", "true")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123456:TEST_TOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "-100123456789")
os.environ.setdefault("TELEGRAM_ALERT_COOLDOWN_SECONDS", "300")
os.environ.setdefault("TELEGRAM_SERVER_NAME", "Test Parallel Cluster")

from fastapi import HTTPException

import app.database as db
import app.main as main_app
from app.report_card import (
    _read_dashboard_site_labels,
    build_cluster_caption,
    build_cluster_report_html,
    display_active_primary,
    display_node_name,
    get_report_now,
    render_html_to_png,
)
from app.telegram_alerts import TelegramAlerter


class TestTelegramAlerter(unittest.TestCase):
    def _make_alerter(self, **env_overrides):
        env = {
            "TELEGRAM_ENABLED": "true",
            "TELEGRAM_BOT_TOKEN": "123456:TEST_TOKEN",
            "TELEGRAM_CHAT_ID": "-100123456789",
            "TELEGRAM_ALERT_COOLDOWN_SECONDS": "300",
            "TELEGRAM_SERVER_NAME": "Test Cluster",
        }
        env.update(env_overrides)
        with patch.dict(os.environ, env, clear=False):
            return TelegramAlerter()

    def test_status_and_configured(self):
        alerter = self._make_alerter()
        self.assertTrue(alerter.configured())
        status = alerter.status()
        self.assertTrue(status["enabled"])
        self.assertTrue(status["configured"])
        self.assertEqual(status["server_name"], "Test Cluster")
        self.assertEqual(status["cooldown_seconds"], 300)
        self.assertTrue(status["has_token"])
        self.assertTrue(status["has_chat_id"])

        disabled = self._make_alerter(TELEGRAM_ENABLED="false")
        self.assertFalse(disabled.configured())

    def test_cooldown_and_bypass(self):
        alerter = self._make_alerter(TELEGRAM_ALERT_COOLDOWN_SECONDS="300")
        with patch.object(alerter, "_deliver") as mock_deliver, patch("app.telegram_alerts.threading.Thread") as mock_thread:
            mock_thread.return_value.start = MagicMock()
            alerter.enqueue("down:site_a", "first")
            alerter.enqueue("down:site_a", "second_suppressed")
            self.assertEqual(mock_thread.call_count, 1)

            alerter.enqueue("down:site_a", "bypassed", bypass_cooldown=True)
            self.assertEqual(mock_thread.call_count, 2)
            self.assertIsNotNone(mock_deliver)

    def test_notify_messages_content(self):
        alerter = self._make_alerter()
        sent = []
        alerter.enqueue = lambda key, text, bypass_cooldown=False, **kwargs: sent.append((key, text, bypass_cooldown, kwargs))

        label_a, label_b = _read_dashboard_site_labels()
        alerter.notify_started({
            "active_primary": "Site A (Primary)",
            "nodes": [{"id": "site_a", "name": "Site A", "host": "1.2.3.4", "port": 5432, "db": "db1", "is_online": True}],
        })
        self.assertEqual(sent[-1][0], "startup")
        self.assertTrue(sent[-1][2])
        self.assertIn(f"{label_a}: ONLINE (1.2.3.4:5432/db1)", sent[-1][1])

        alerter.notify_node(
            {"id": "site_a", "name": "Site A", "host": "1.2.3.4", "port": 5432, "db": "db1", "last_error": "Simulated Outage Enabled by User"},
            online=False,
            active_primary="Site B (Failover Active)",
        )
        self.assertEqual(sent[-1][0], "down:site_a")
        self.assertIn("SIMULATED OUTAGE", sent[-1][1])
        self.assertIn(label_a, sent[-1][1])
        self.assertIn(f"Now serving from: {label_b} (Failover Active)", sent[-1][1])

        alerter.notify_node(
            {"id": "site_a", "name": "Site A", "host": "1.2.3.4", "port": 5432, "db": "db1"},
            online=True,
            active_primary="Site A (Primary)",
        )
        self.assertEqual(sent[-1][0], "up:site_a")
        self.assertIn("DATABASE ONLINE", sent[-1][1])

        alerter.notify_all_down("ALL NODES OFFLINE")
        self.assertEqual(sent[-1][0], "all_down")
        self.assertIn("ALL DATABASES OFFLINE", sent[-1][1])

    def test_send_message_429_retry_after(self):
        alerter = self._make_alerter()
        resp_429 = MagicMock(status_code=429, ok=False, headers={"Retry-After": "1"})
        resp_429.json.return_value = {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 1}}
        resp_200 = MagicMock(status_code=200, ok=True, headers={})
        resp_200.json.return_value = {"ok": True}

        with patch("app.telegram_alerts.requests.post", side_effect=[resp_429, resp_200]) as mock_post, \
             patch("app.telegram_alerts.time.sleep") as mock_sleep:
            res = alerter.send_message("hello")
        self.assertEqual(res, {"delivery": "sent", "attempts": 2})
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once()

    def test_visual_report_card_html_and_png_render(self):
        sample_state = {
            "active_primary": "Site A (Primary)",
            "nodes": [
                {
                    "id": "site_a",
                    "name": "Site A (Remote 132.154.154.202)",
                    "host": "132.154.154.202",
                    "port": 5432,
                    "db": "demobariflo_db",
                    "is_online": True,
                    "latency_ms": 14.2,
                    "user_count": 5,
                    "file_count": 2,
                    "cpu_percent": 12.5,
                    "connections_used": 4,
                    "connections_max": 100,
                    "db_size_mb": 16.5,
                },
                {
                    "id": "site_b",
                    "name": "Site B (Local 192.168.1.206)",
                    "host": "192.168.1.206",
                    "port": 5432,
                    "db": "siteb_database",
                    "is_online": False,
                    "last_error": "Simulated Outage Enabled by User",
                    "user_count": 0,
                    "file_count": 0,
                },
            ],
        }
        html_doc = build_cluster_report_html(
            sample_state,
            server_name="Parallel Database Cluster",
            report_type="Simulated Outage · Backup Database",
        )
        self.assertIn("SERVER HEALTH REPORT", html_doc)
        self.assertIn("Main Database", html_doc)
        self.assertIn("Backup Database", html_doc)
        self.assertIn("WARNING", html_doc)

        caption = build_cluster_caption(
            sample_state,
            server_name="Parallel Database Cluster",
            title="SIMULATED OUTAGE — Site B",
        )
        self.assertIn("Nodes: 1/2 online", caption)

        png_bytes = render_html_to_png(html_doc, node_count=2)
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(png_bytes), 5000)

    def test_dynamic_node_names_override_defaults(self):
        nodes = [
            {"id": "site_a", "name": "Delhi Primary"},
            {"id": "site_b", "name": "Mumbai Standby"},
            {"id": "node_c", "name": "Analytics DB"},
        ]
        self.assertEqual(display_node_name(nodes[0]), "Delhi Primary")
        self.assertEqual(display_node_name(nodes[1]), "Mumbai Standby")
        self.assertEqual(display_node_name(nodes[2]), "Analytics DB")
        self.assertEqual(display_active_primary("Site A (Primary)", nodes), "Delhi Primary (Primary)")
        self.assertEqual(display_active_primary("Site B (Failover Active)", nodes), "Mumbai Standby (Failover Active)")

        label_a, label_b = _read_dashboard_site_labels()
        default_nodes = [
            {"id": "site_a", "name": "Site A (Remote 132.154.154.202)"},
            {"id": "site_b", "name": "Site B (Local 192.168.1.206)"},
        ]
        self.assertEqual(display_node_name(default_nodes[0]), label_a)
        self.assertEqual(display_node_name(default_nodes[1]), label_b)
        self.assertEqual(display_active_primary("Site A (Primary)", default_nodes), f"{label_a} (Primary)")

        now_ist = get_report_now()
        self.assertEqual(now_ist.tzname(), "IST")

    def test_deliver_photo_and_text_fallback(self):
        alerter = self._make_alerter()
        visual_meta = {
            "cluster_state": {"active_primary": "Site A (Primary)", "nodes": []},
            "report_type": "Startup Snapshot",
            "banner_state": None,
            "banner_title": None,
            "banner_text": None,
            "caption": "Startup",
        }
        with patch("app.telegram_alerts.render_html_to_png", return_value=b"\x89PNG\r\n\x1a\nfakepng"), \
             patch.object(alerter, "send_photo", return_value={"delivery": "sent", "attempts": 1}) as mock_photo, \
             patch.object(alerter, "send_message") as mock_msg:
            alerter._deliver("startup", "fallback text", visual_meta)
        mock_photo.assert_called_once()
        mock_msg.assert_not_called()

        with patch("app.telegram_alerts.render_html_to_png", side_effect=RuntimeError("no browser")), \
             patch.object(alerter, "send_message", return_value={"delivery": "sent", "attempts": 1}) as mock_msg:
            alerter._deliver("startup", "fallback text", visual_meta)
        mock_msg.assert_called_once_with("fallback text")


class TestClusterTelegramIntegration(unittest.TestCase):
    def setUp(self):
        self._orig_a = dict(db.cluster_state["site_a"])
        self._orig_b = dict(db.cluster_state["site_b"])
        self._orig_primary = db.cluster_state.get("active_primary")
        self._orig_history = list(db.cluster_state.get("failover_history", []))
        self._orig_last_ts = db._last_health_refresh_ts

    def tearDown(self):
        db.cluster_state["site_a"].clear()
        db.cluster_state["site_a"].update(self._orig_a)
        db.cluster_state["site_b"].clear()
        db.cluster_state["site_b"].update(self._orig_b)
        db.cluster_state["active_primary"] = self._orig_primary
        db.cluster_state["failover_history"] = self._orig_history
        db._last_health_refresh_ts = self._orig_last_ts

    def test_refresh_cluster_health_notifies_failover_recovery_and_all_down(self):
        db.cluster_state["site_a"]["is_online"] = True
        db.cluster_state["site_b"]["is_online"] = True
        db.cluster_state["active_primary"] = "Site A (Primary)"

        def fake_check(node_key, force=False):
            if node_key == "site_a":
                return False, 10.0, "connection refused", 0, 0
            return True, 5.0, None, 2, 1

        with patch.object(db, "check_node_health", side_effect=fake_check), \
             patch.object(db, "fetch_host_metrics", return_value={}), \
             patch.object(db, "fetch_pg_sql_metrics", return_value={}), \
             patch.object(db, "log_activity"), \
             patch.object(db, "sync_databases", return_value={"message": "ok"}), \
             patch.object(db.telegram_alerter, "notify_node") as mock_notify_node, \
             patch.object(db.telegram_alerter, "notify_all_down") as mock_all_down:
            state = db.refresh_cluster_health(force=True)
            self.assertEqual(state["active_primary"], "Site B (Failover Active)")
            mock_notify_node.assert_called_once()
            args, _ = mock_notify_node.call_args
            self.assertEqual(args[0]["id"], "site_a")
            self.assertFalse(args[1])
            self.assertEqual(args[2], "Site B (Failover Active)")
            mock_all_down.assert_not_called()

            # Now site_b also goes down -> ALL NODES OFFLINE
            mock_notify_node.reset_mock()
            with patch.object(db, "check_node_health", return_value=(False, 0.0, "timeout", 0, 0)):
                state = db.refresh_cluster_health(force=True)
            self.assertEqual(state["active_primary"], "ALL NODES OFFLINE")
            mock_notify_node.assert_called_once()
            mock_all_down.assert_called_once()
            self.assertEqual(mock_all_down.call_args[0][0], "ALL NODES OFFLINE")
            self.assertIs(mock_all_down.call_args[1]["cluster_state"], db.cluster_state)

            # Now site_a recovers -> notify_node(..., online=True, ...)
            mock_notify_node.reset_mock()
            mock_all_down.reset_mock()
            with patch.object(db, "check_node_health", side_effect=lambda k, force=False: (k == "site_a", 4.0, None if k == "site_a" else "timeout", 1, 0)):
                state = db.refresh_cluster_health(force=True)
            self.assertEqual(state["active_primary"], "Site A (Primary)")
            mock_notify_node.assert_called_once()
            args, _ = mock_notify_node.call_args
            self.assertEqual(args[0]["id"], "site_a")
            self.assertTrue(args[1])
            self.assertEqual(args[2], "Site A (Primary)")

    def test_execute_read_with_failover_notifies_on_live_failure(self):
        db.cluster_state["site_a"]["is_online"] = True
        db.cluster_state["site_b"]["is_online"] = True

        bad_session = MagicMock()
        good_session = MagicMock()

        with patch.dict(db.cluster_nodes["site_a"], {"session_maker": lambda: bad_session}), \
             patch.dict(db.cluster_nodes["site_b"], {"session_maker": lambda: good_session}), \
             patch.object(db.telegram_alerter, "notify_node") as mock_notify_node:
            def query_fn(sess):
                if sess is bad_session:
                    raise RuntimeError("socket closed")
                return "ok"

            result, node_name, failover = db.execute_read_with_failover(query_fn)

        self.assertEqual(result, "ok")
        self.assertTrue(failover)
        self.assertEqual(node_name, db.cluster_state["site_b"]["name"])
        mock_notify_node.assert_called_once()
        args, _ = mock_notify_node.call_args
        self.assertEqual(args[0]["id"], "site_a")
        self.assertFalse(args[1])
        self.assertEqual(args[2], "Site B (Failover Active)")


class TestTelegramEndpoints(unittest.TestCase):
    def test_telegram_status_and_test_endpoints(self):
        data = asyncio.run(main_app.api_telegram_status())
        self.assertIn("enabled", data)
        self.assertIn("configured", data)

        fake_req = MagicMock()
        # Unauthenticated test call should raise 401
        with patch.object(main_app, "get_current_user", return_value=None):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(main_app.api_telegram_test(fake_req))
            self.assertEqual(ctx.exception.status_code, 401)

        # Authenticated test call should send via telegram_alerter (photo or text fallback)
        with patch.object(main_app, "get_current_user", return_value={"email": "admin@bariflo.com"}), \
             patch.object(main_app.telegram_alerter, "configured", return_value=True), \
             patch.object(main_app.telegram_alerter, "visual_reports", False), \
             patch.object(main_app.telegram_alerter, "send_message", return_value={"delivery": "sent", "attempts": 1}) as mock_send:
            res = asyncio.run(main_app.api_telegram_test(fake_req))
        self.assertTrue(res["success"])
        mock_send.assert_called_once()


if __name__ == "__main__":
    unittest.main()
