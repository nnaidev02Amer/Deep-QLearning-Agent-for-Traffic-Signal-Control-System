"""Tests for the CORS removal and the safe reset / worker lifecycle.

No SUMO simulation is started: the "workers" below are plain threads that mimic one.
"""

import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from backend import server

ROOT = Path(__file__).resolve().parents[1]


class CorsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = server.app.test_client()

    def test_flask_cors_not_used_or_declared(self) -> None:
        self.assertNotIn("flask_cors", (ROOT / "backend/server.py").read_text(encoding="utf-8-sig"))
        self.assertNotIn("flask-cors", (ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertNotIn("flask-cors", (ROOT / "uv.lock").read_text(encoding="utf-8"))

    def test_cross_origin_requests_get_no_cors_headers(self) -> None:
        evil = {"Origin": "http://evil.example"}
        resp = self.client.get("/api/health", headers=evil)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("Access-Control-Allow-Origin", resp.headers)
        pre = self.client.options(
            "/api/start", headers={**evil, "Access-Control-Request-Method": "POST"}
        )
        self.assertNotIn("Access-Control-Allow-Origin", pre.headers)

    def test_same_origin_api_still_works(self) -> None:
        for path in ("/api/health", "/api/models", "/api/network", "/api/training/medium_training",
                     "/api/status", "/api/runs", "/api/history"):
            resp = self.client.get(path)  # no Origin header: same-origin request
            self.assertEqual(resp.status_code, 200, path)
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'location.protocol === "file:" ? "http://127.0.0.1:5000" : ""', page.data)
        page.close()


class ResetLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = server.app.test_client()
        self.saved_worker = server.hub.worker
        server.hub.worker = None
        server.hub.stop_event.clear()
        server.hub.pause_event.clear()
        self.release = threading.Event()  # lets a fake worker finish
        self.threads: list[threading.Thread] = []

    def tearDown(self) -> None:
        self.release.set()
        for t in self.threads:
            t.join(timeout=5)
        server.hub.worker = self.saved_worker
        server.hub.stop_event.clear()
        server.hub.pause_event.clear()
        server.hub.reset()

    def _spawn(self, target) -> threading.Thread:
        t = threading.Thread(target=target, daemon=True)
        self.threads.append(t)
        t.start()
        server.hub.worker = t
        return t

    def _cooperative_worker(self) -> None:
        # exits as soon as a stop is requested (like Runner does)
        while not server.hub.stop_event.is_set():
            time.sleep(0.01)

    def _stuck_worker(self) -> None:
        # ignores the stop request until released
        self.release.wait(timeout=30)

    def test_reset_with_no_worker(self) -> None:
        resp = self.client.post("/api/reset")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["status"], "idle")
        self.assertFalse(server.hub.stop_event.is_set())

    def test_reset_with_already_terminated_worker(self) -> None:
        t = self._spawn(lambda: None)
        t.join()
        self.assertFalse(t.is_alive())
        resp = self.client.post("/api/reset")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(server.hub.stop_event.is_set())

    def test_reset_when_worker_stops_in_time(self) -> None:
        t = self._spawn(self._cooperative_worker)
        before = server.hub.run_id
        resp = self.client.post("/api/reset")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(t.is_alive())
        self.assertFalse(server.hub.stop_event.is_set())
        self.assertEqual(server.hub.status, "idle")
        self.assertGreater(server.hub.run_id, before)

    def test_reset_unblocks_a_paused_worker(self) -> None:
        def paused_worker() -> None:
            while server.hub.pause_event.is_set():
                if server.hub.stop_event.is_set():
                    return
                time.sleep(0.01)

        server.hub.pause_event.set()
        t = self._spawn(paused_worker)
        resp = self.client.post("/api/reset")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(t.is_alive())
        self.assertFalse(server.hub.pause_event.is_set())

    def test_reset_refused_while_worker_still_alive_after_timeout(self) -> None:
        t = self._spawn(self._stuck_worker)
        server.hub.set_status("running")
        run_id = server.hub.run_id
        with mock.patch.object(server, "RESET_JOIN_TIMEOUT", 0.2):
            resp = self.client.post("/api/reset")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["status"], "stopping")
        self.assertIn("still stopping", resp.get_json()["message"])
        self.assertTrue(t.is_alive())
        self.assertTrue(server.hub.stop_event.is_set(), "stop_event must stay set")
        self.assertEqual(server.hub.run_id, run_id, "state must not be reset")
        self.assertEqual(server.hub.status, "running")

        # a second reset succeeds once the worker has finally exited
        self.release.set()
        t.join(timeout=5)
        resp = self.client.post("/api/reset")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(server.hub.stop_event.is_set())

    def test_start_blocked_while_old_worker_active(self) -> None:
        t = self._spawn(self._stuck_worker)
        with mock.patch.object(server, "worker") as fake_worker:
            resp = self.client.post("/api/start", json={})
            fake_worker.assert_not_called()
        self.assertEqual(resp.status_code, 409)
        self.assertIs(server.hub.worker, t, "no new worker may replace the old one")

    def test_start_and_reset_refuse_while_lifecycle_lock_held(self) -> None:
        with server.lifecycle_lock:
            with mock.patch.object(server, "worker") as fake_worker:
                self.assertEqual(self.client.post("/api/start", json={}).status_code, 409)
                fake_worker.assert_not_called()
            self.assertEqual(self.client.post("/api/reset").status_code, 409)
        self.assertFalse(server.lifecycle_lock.locked())

    def test_start_launches_worker_when_idle(self) -> None:
        launched = threading.Event()
        with mock.patch.object(server, "worker", side_effect=lambda cfg: launched.set()):
            resp = self.client.post("/api/start", json={})
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(launched.wait(timeout=5))
            server.hub.worker.join(timeout=5)
        self.assertFalse(server.lifecycle_lock.locked())


if __name__ == "__main__":
    unittest.main()
