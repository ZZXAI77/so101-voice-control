"""Tests for the unmodified Seeed workflow hardware adapter."""

from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
import seeed_team40_adapter as adapter


class SeeedAdapterTests(unittest.TestCase):
    def setUp(self):
        adapter._arm = None
        self.state = {"status": "read_only", "port": "COM5", "positions": {
            "shoulder_pan": 0.0, "shoulder_lift": 0.0, "elbow_flex": 0.0,
            "wrist_flex": 0.0, "wrist_roll": 0.0, "gripper": 50.0,
        }}

    def test_turn_around_uses_verified_relative_executor(self):
        with mock.patch.object(adapter.direct_control, "read_state", return_value=self.state), \
             mock.patch.object(adapter.direct_control, "execute", return_value={"status": "completed"}) as execute:
            arm = adapter.RobotArm()
            self.assertTrue(arm.send_action("turn_around"))
        action = execute.call_args.args[0]
        self.assertEqual((action["joint"], action["delta_degrees"]), ("shoulder_pan", 10.0))

    def test_author_specific_poses_remain_blocked(self):
        with mock.patch.object(adapter.direct_control, "read_state", return_value=self.state), \
             mock.patch.object(adapter.direct_control, "execute") as execute:
            arm = adapter.RobotArm()
            for action in adapter.BLOCKED_ACTIONS:
                self.assertFalse(arm.send_action(action))
        execute.assert_not_called()

    def test_unknown_action_does_not_move(self):
        with mock.patch.object(adapter.direct_control, "read_state", return_value=self.state), \
             mock.patch.object(adapter.direct_control, "execute") as execute:
            self.assertFalse(adapter.RobotArm().send_action("dance"))
        execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
