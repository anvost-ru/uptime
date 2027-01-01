import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from yandex import index


class TimerTest(unittest.TestCase):
    def test_confirmation_delivery_failure_and_recovery(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(index, "STATE", Path(root) / "state.json"), \
                patch.dict(index.os.environ, DRY_RUN="0"), \
                patch.object(index, "notify") as notify, \
                patch.object(index, "check", return_value=["/ – HTTP 502"]) as check, \
                patch.object(index.time, "time") as clock:
            index.STATE.write_text("{}")

            def tick(now):
                clock.return_value = now
                return index.handler({}, None)

            tick(10000)
            self.assertTrue(tick(10005)["duplicate"])
            tick(10300)  # gap too long to confirm the previous failure
            notify.assert_not_called()
            notify.side_effect = RuntimeError("offline")
            with self.assertRaises(RuntimeError):
                tick(10360)
            self.assertEqual(json.loads(index.STATE.read_text())["alert"], 0)
            notify.side_effect = None
            tick(10420)
            tick(10480)
            self.assertEqual(notify.call_count, 2)
            tick(14020)
            self.assertEqual(notify.call_count, 3)
            check.return_value = []
            tick(14080)
            tick(14140)
            self.assertEqual(notify.call_count, 4)
            self.assertIn("восстановлена", notify.call_args.args[0])

    def test_healthy_checkpoint_and_transient_failure(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(index, "STATE", Path(root) / "state.json"), \
                patch.dict(index.os.environ, DRY_RUN="0"), \
                patch.object(index, "notify") as notify, \
                patch.object(index, "check", return_value=[]) as check, \
                patch.object(index.time, "time") as clock:
            index.STATE.write_text("{}")

            def tick(now):
                clock.return_value = now
                index.handler({}, None)
                return json.loads(index.STATE.read_text())

            self.assertEqual(tick(10000)["checked"], 10000)
            self.assertEqual(tick(10540)["checked"], 10000)
            self.assertEqual(tick(10600)["checked"], 10600)
            check.return_value = ["timeout"]
            self.assertTrue(tick(10660)["failed"])
            check.return_value = []
            self.assertEqual(tick(10720), dict(checked=10720, failed=False, alert=0))
            check.return_value = ["timeout"]
            tick(10780)
            notify.assert_not_called()

    def test_api_must_be_go(self):
        with patch.object(index.http.client, "HTTPSConnection") as factory:
            conn = factory.return_value
            conn.sock.getpeercert.return_value = {"notAfter": "Jan 23 15:25:04 2099 GMT"}
            response = conn.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.getheader.return_value = "node"
            self.assertIn("X-Anvost-Reference-Route", index.probe(index.API))
            response.getheader.return_value = "go"
            self.assertIsNone(index.probe(index.API))
            conn.connect.side_effect = TimeoutError()
            self.assertIn("таймаут", index.probe("/"))
