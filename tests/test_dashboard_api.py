import copy
import os
import sys
import time
import unittest
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["APP_PASSWORD"] = "test-dashboard-password"
os.environ["SESSION_SECRET"] = "s" * 64
os.environ["TERMINAL_TOKEN"] = "t" * 64
os.environ["MT5_ALLOWED_SYMBOLS"] = "EURUSD"
os.environ["COOKIE_SECURE"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app import Base, SessionLocal, TradeCommand, app, engine, login_attempts


TERMINAL_HEADERS = {"Authorization": f"Bearer {os.environ['TERMINAL_TOKEN']}"}
DEMO_HEARTBEAT = {
    "demo": True,
    "server": "Example-Demo",
    "currency": "USD",
    "balance": 10000.0,
    "equity": 10020.0,
    "free_margin": 9000.0,
    "positions": [
        {
            "ticket": "12345",
            "symbol": "EURUSD",
            "side": "BUY",
            "volume": 0.01,
            "open_price": 1.08,
            "current_price": 1.082,
            "profit": 2.0,
            "stop_loss": 1.06,
            "take_profit": 1.12,
        }
    ],
    "deals": [
        {
            "ticket": "98765",
            "timestamp": int(time.time()),
            "symbol": "EURUSD",
            "side": "SELL",
            "volume": 0.01,
            "profit": 1.5,
            "commission": -0.1,
            "swap": 0.0,
        }
    ],
}


class DashboardApiTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        login_attempts.clear()
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

    def tearDown(self):
        self.client_context.__exit__(None, None, None)

    def login(self):
        response = self.client.post(
            "/api/login", json={"password": os.environ["APP_PASSWORD"]}
        )
        self.assertEqual(response.status_code, 200)

    def connect_demo_terminal(self):
        heartbeat = copy.deepcopy(DEMO_HEARTBEAT)
        heartbeat["deals"][0]["timestamp"] = int(time.time()) + 1
        response = self.client.post(
            "/api/terminal/heartbeat",
            headers=TERMINAL_HEADERS,
            json=heartbeat,
        )
        self.assertEqual(response.status_code, 200)

    def test_dashboard_requires_login_and_shows_unconnected_terminal(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertIn("Aucune valeur fictive", self.client.get("/").text)
        self.assertEqual(self.client.get("/login").status_code, 200)
        self.assertEqual(self.client.get("/api/dashboard").status_code, 401)
        self.assertEqual(
            self.client.post("/api/login", json={"password": "wrong"}).status_code,
            401,
        )
        self.login()

        dashboard = self.client.get("/api/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertFalse(dashboard.json()["terminal"]["connected"])
        self.assertIsNone(dashboard.json()["account"]["equity"])

    def test_login_rate_limits_repeated_invalid_passwords(self):
        for _ in range(5):
            response = self.client.post("/api/login", json={"password": "wrong"})
            self.assertEqual(response.status_code, 401)
        limited = self.client.post(
            "/api/login", json={"password": os.environ["APP_PASSWORD"]}
        )
        self.assertEqual(limited.status_code, 429)

    def test_demo_order_is_queued_claimed_and_reported(self):
        self.login()
        self.connect_demo_terminal()

        order = self.client.post(
            "/api/orders",
            json={
                "symbol": "EURUSD",
                "side": "BUY",
                "volume": 0.01,
                "sl_points": 200,
                "tp_points": 400,
            },
        )
        self.assertEqual(order.status_code, 202)
        order_id = order.json()["id"]
        self.assertEqual(len(order_id), 36)

        poll = self.client.get("/api/terminal/poll", headers=TERMINAL_HEADERS)
        self.assertEqual(poll.status_code, 200)
        self.assertEqual(poll.text.split("|")[:3], [order_id, "BUY", "EURUSD"])

        result = self.client.post(
            "/api/terminal/result",
            headers=TERMINAL_HEADERS,
            json={
                "id": order_id,
                "success": True,
                "ticket": "54321",
                "price": 1.08234,
                "message": "done",
            },
        )
        self.assertEqual(result.status_code, 200)

        dashboard = self.client.get("/api/dashboard").json()
        self.assertTrue(dashboard["terminal"]["connected"])
        self.assertTrue(dashboard["terminal"]["demo"])
        self.assertEqual(dashboard["account"]["position_count"], 1)
        self.assertEqual(dashboard["positions"][0]["ticket"], "12345")
        self.assertEqual(dashboard["deals"][0]["net_profit"], 1.4)
        self.assertEqual(dashboard["commands"][0]["status"], "filled")

    def test_live_terminal_is_blocked_and_its_account_values_are_not_stored(self):
        self.login()
        live_payload = {
            **DEMO_HEARTBEAT,
            "demo": False,
            "balance": 900000.0,
            "equity": 900000.0,
        }
        response = self.client.post(
            "/api/terminal/heartbeat",
            headers=TERMINAL_HEADERS,
            json=live_payload,
        )
        self.assertEqual(response.status_code, 403)

        dashboard = self.client.get("/api/dashboard").json()
        self.assertFalse(dashboard["terminal"]["demo"])
        self.assertIsNone(dashboard["account"]["equity"])
        self.assertEqual(dashboard["positions"], [])

    def test_orders_reject_unlisted_symbols_and_excess_volume(self):
        self.login()
        self.connect_demo_terminal()
        for order in (
            {"symbol": "GBPUSD", "side": "BUY", "volume": 0.01, "sl_points": 200, "tp_points": 400},
            {"symbol": "EURUSD", "side": "BUY", "volume": 0.11, "sl_points": 200, "tp_points": 400},
        ):
            response = self.client.post("/api/orders", json=order)
            self.assertEqual(response.status_code, 422)

    def test_expired_queued_order_is_not_sent_late(self):
        self.login()
        self.connect_demo_terminal()
        order = self.client.post(
            "/api/orders",
            json={
                "symbol": "EURUSD",
                "side": "BUY",
                "volume": 0.01,
                "sl_points": 200,
                "tp_points": 400,
            },
        ).json()
        with SessionLocal() as db:
            command = db.get(TradeCommand, order["id"])
            command.created_at = time.time() - 61
            db.commit()

        poll = self.client.get("/api/terminal/poll", headers=TERMINAL_HEADERS)
        self.assertEqual(poll.text, "NO_COMMAND")
        dashboard = self.client.get("/api/dashboard").json()
        self.assertEqual(dashboard["commands"][0]["status"], "expired")

    def test_unconfirmed_order_can_be_reconciled_without_resending(self):
        self.login()
        self.connect_demo_terminal()
        order = self.client.post(
            "/api/orders",
            json={
                "symbol": "EURUSD",
                "side": "BUY",
                "volume": 0.01,
                "sl_points": 200,
                "tp_points": 400,
            },
        ).json()
        self.client.get("/api/terminal/poll", headers=TERMINAL_HEADERS)
        with SessionLocal() as db:
            command = db.get(TradeCommand, order["id"])
            command.created_at = time.time() - 61
            db.commit()

        resolve = self.client.post(
            f"/api/orders/{order['id']}/resolve", json={"acknowledged": True}
        )
        self.assertEqual(resolve.status_code, 200)
        self.assertEqual(resolve.json()["status"], "unconfirmed")
        self.assertEqual(
            self.client.get("/api/terminal/poll", headers=TERMINAL_HEADERS).text,
            "NO_COMMAND",
        )
        late_result = self.client.post(
            "/api/terminal/result",
            headers=TERMINAL_HEADERS,
            json={"id": order["id"], "success": True, "ticket": "54321"},
        )
        self.assertEqual(late_result.status_code, 200)
        self.assertEqual(late_result.json()["status"], "filled")


if __name__ == "__main__":
    unittest.main()
