import json
import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from codex_reset_notifier import (
    _build_pushcut_request,
    _validate_pushcut_url,
    parse_status,
)


class StatusApiTests(unittest.TestCase):
    def test_latest_confirmed_reset_becomes_observation(self):
        payload = json.loads(
            (PROJECT_ROOT / "tests" / "fixtures" / "status.json").read_text(
                encoding="utf-8"
            )
        )

        observation = parse_status(payload)

        self.assertEqual("2093014447833116908", observation.reset_id)
        self.assertIn("2026-08-27", observation.summary)
        self.assertIn("regular", observation.summary)

    def test_forecast_without_confirmed_reset_is_not_a_reset(self):
        payload = {
            "data": {
                "latest_reset": None,
                "active_watch": {"level": "strong", "reset_chance_percent": 90},
            }
        }

        with self.assertRaisesRegex(ValueError, "latest_reset"):
            parse_status(payload)

    def test_malformed_reset_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "id"):
            parse_status({"data": {"latest_reset": {"text": "missing id"}}})

    def test_pushcut_url_rejects_nonstandard_port(self):
        with self.assertRaisesRegex(ValueError, "api.pushcut.io"):
            _validate_pushcut_url("https://api.pushcut.io:444/secret/notification")

    def test_pushcut_request_uses_free_fixed_notification_webhook(self):
        webhook = "https://api.pushcut.io/secret/notifications/CodexReset"

        req = _build_pushcut_request(webhook)

        self.assertEqual("POST", req.get_method())
        self.assertIsNone(req.data)
        self.assertNotIn("Content-type", req.headers)


if __name__ == "__main__":
    unittest.main()
