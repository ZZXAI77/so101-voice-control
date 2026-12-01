"""Tests for the unmodified Seeed workflow hardware adapter."""

from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
import seeed_team40_adapter as adapter
import seeed_local_llm as local_llm
import seeed_windows_tts as local_tts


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

    def test_stand_up_open_uses_five_guarded_coordinated_segments(self):
        positions = dict(self.state["positions"])

        def read_state():
            return {"status": "read_only", "port": "COM5", "positions": dict(positions)}

        def execute(deltas, *, gripper_target):
            for joint, delta in deltas.items():
                positions[joint] += delta
            positions["gripper"] = gripper_target
            return {"status": "completed", "positions": dict(positions)}

        with mock.patch.object(adapter.direct_control, "read_state", side_effect=read_state), \
             mock.patch.object(adapter.direct_control, "load_calibration", return_value={
                 name: {"range_min": 0, "range_max": 4095} for name in self.state["positions"]
             }), \
             mock.patch.object(adapter.direct_control, "unnormalize", return_value=2000), \
             mock.patch.object(adapter.direct_control, "execute_coordinated",
                               side_effect=execute) as execute_mock:
            arm = adapter.RobotArm()
            self.assertTrue(arm.send_action("stand_up_open"))
        self.assertEqual(execute_mock.call_count, 5)
        self.assertAlmostEqual(positions["elbow_flex"], 26.0)
        self.assertAlmostEqual(positions["wrist_flex"], -3.5)
        self.assertEqual(execute_mock.call_args_list[-1].kwargs["gripper_target"], 90.0)

    def test_stand_up_open_corrects_one_loaded_segment(self):
        positions = {
            **self.state["positions"], "elbow_flex": 76.0,
            "wrist_flex": 36.5, "gripper": 5.0,
        }
        calls = 0

        def read_state():
            return {"status": "read_only", "port": "COM5", "positions": dict(positions)}

        def execute(deltas, *, gripper_target):
            nonlocal calls
            calls += 1
            fraction = 0.7 if calls == 1 else 1.0
            for joint, delta in deltas.items():
                positions[joint] += delta * fraction
            positions["gripper"] += (gripper_target - positions["gripper"]) * fraction
            if calls == 1:
                raise RuntimeError("did not settle")
            return {"status": "completed", "positions": dict(positions)}

        with mock.patch.object(adapter.direct_control, "read_state", side_effect=read_state), \
             mock.patch.object(adapter.direct_control, "load_calibration", return_value={
                 name: {"range_min": 0, "range_max": 4095} for name in positions
             }), \
             mock.patch.object(adapter.direct_control, "unnormalize", return_value=2000), \
             mock.patch.object(adapter.direct_control, "execute_coordinated", side_effect=execute):
            self.assertTrue(adapter.RobotArm().send_action("stand_up_open"))
        self.assertEqual(calls, 6)
        self.assertAlmostEqual(positions["elbow_flex"], 26.0)
        self.assertAlmostEqual(positions["wrist_flex"], -3.5)
        self.assertAlmostEqual(positions["gripper"], 90.0)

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

    def test_exact_voice_command_uses_strict_executor(self):
        with mock.patch.object(adapter.direct_control, "read_state", return_value=self.state), \
             mock.patch.object(adapter.direct_control, "execute", return_value={"status": "completed"}) as execute:
            arm = adapter.RobotArm()
            self.assertTrue(arm.send_action("direct:Motor one negative ten degrees."))
        action = execute.call_args.args[0]
        self.assertEqual((action["joint"], action["delta_degrees"]), ("shoulder_pan", -10))


class LocalSelectorTests(unittest.TestCase):
    def test_exact_motor_command(self):
        result = local_llm.chat("Motor one negative ten degrees.")
        self.assertEqual(result["action"], "direct:Motor one negative ten degrees.")

    def test_named_actions(self):
        cases = {
            "Please turn around": "turn_around",
            "Open the gripper": "gripper_open",
            "Set the gripper halfway": "gripper_half",
            "Close the gripper": "gripper_close",
            "Stand up and open the arm": "stand_up_open",
            "Dance for me": "none",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(local_llm.chat(text)["action"], expected)

    def test_truncated_stand_up_does_not_open_gripper(self):
        self.assertEqual(local_llm.chat("Stand up.")["action"], "none")

    def test_truncated_combined_phrase_keeps_explicit_open_intent(self):
        self.assertEqual(local_llm.chat("Stand up and open.")["action"], "stand_up_open")

    def test_missing_windows_voice_does_not_block_action(self):
        with mock.patch.object(local_tts.readiness, "synthesize", side_effect=RuntimeError("no voice")):
            local_tts.speak("Continuing safely.")


if __name__ == "__main__":
    unittest.main()
