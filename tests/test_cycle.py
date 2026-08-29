import json
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from codex_reset_notifier import Observation, run_cycle


class RecordingSender:
    def __init__(self, failures=0):
        self.calls = []
        self.failures = failures

    def __call__(self, observation):
        self.calls.append(observation)
        if self.failures:
            self.failures -= 1
            raise RuntimeError("delivery failed")


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_path = Path(self.temp_dir.name) / "state.json"
        self.mac = RecordingSender()
        self.push = RecordingSender()

    def tearDown(self):
        self.temp_dir.cleanup()

    def observe(self, reset_id="reset-1", summary="Reset announced"):
        return Observation(reset_id=reset_id, summary=summary)

    def test_first_observation_seeds_state_without_notifying(self):
        result = run_cycle(self.observe(), self.state_path, self.mac, self.push)

        self.assertEqual("seeded", result.status)
        self.assertEqual([], self.mac.calls)
        self.assertEqual([], self.push.calls)
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual("reset-1", state["last_seen_id"])

    def test_same_observation_is_silent(self):
        run_cycle(self.observe(), self.state_path, self.mac, self.push)

        result = run_cycle(self.observe(), self.state_path, self.mac, self.push)

        self.assertEqual("unchanged", result.status)
        self.assertEqual([], self.mac.calls)
        self.assertEqual([], self.push.calls)

    def test_new_observation_notifies_each_channel_once(self):
        run_cycle(self.observe(), self.state_path, self.mac, self.push)

        result = run_cycle(
            self.observe("reset-2", "New reset"),
            self.state_path,
            self.mac,
            self.push,
        )
        repeated = run_cycle(
            self.observe("reset-2", "New reset"),
            self.state_path,
            self.mac,
            self.push,
        )

        self.assertEqual("delivered", result.status)
        self.assertEqual("unchanged", repeated.status)
        self.assertEqual(["reset-2"], [item.reset_id for item in self.mac.calls])
        self.assertEqual(["reset-2"], [item.reset_id for item in self.push.calls])

    def test_failed_push_retries_without_repeating_mac_notification(self):
        run_cycle(self.observe(), self.state_path, self.mac, self.push)
        flaky_push = RecordingSender(failures=1)

        first = run_cycle(
            self.observe("reset-2", "New reset"),
            self.state_path,
            self.mac,
            flaky_push,
        )
        second = run_cycle(
            self.observe("reset-2", "New reset"),
            self.state_path,
            self.mac,
            flaky_push,
        )

        self.assertEqual("pending", first.status)
        self.assertEqual("delivered", second.status)
        self.assertEqual(1, len(self.mac.calls))
        self.assertEqual(2, len(flaky_push.calls))

    def test_empty_reset_id_is_rejected_before_state_changes(self):
        with self.assertRaisesRegex(ValueError, "reset_id"):
            invalid = Observation(reset_id="", summary="Bad data")
            run_cycle(invalid, self.state_path, self.mac, self.push)

        self.assertFalse(self.state_path.exists())
        self.assertEqual([], self.mac.calls)
        self.assertEqual([], self.push.calls)

    def test_new_reset_does_not_overwrite_older_pending_delivery(self):
        run_cycle(self.observe(), self.state_path, self.mac, self.push)
        flaky_push = RecordingSender(failures=1)
        run_cycle(
            self.observe("reset-2", "Second reset"),
            self.state_path,
            self.mac,
            flaky_push,
        )

        old_delivery = run_cycle(
            self.observe("reset-3", "Third reset"),
            self.state_path,
            self.mac,
            flaky_push,
        )
        new_delivery = run_cycle(
            self.observe("reset-3", "Third reset"),
            self.state_path,
            self.mac,
            flaky_push,
        )

        self.assertEqual("delivered", old_delivery.status)
        self.assertEqual("delivered", new_delivery.status)
        self.assertEqual(
            ["reset-2", "reset-3"], [item.reset_id for item in self.mac.calls]
        )
        self.assertEqual(
            ["reset-2", "reset-2", "reset-3"],
            [item.reset_id for item in flaky_push.calls],
        )


if __name__ == "__main__":
    unittest.main()
