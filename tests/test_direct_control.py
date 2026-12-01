"""Pure parser and calibration math tests; no serial port is opened."""

from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
import direct_control as direct


class DirectParserTests(unittest.TestCase):
    def test_motor_number_and_named_joint(self):
        self.assertEqual(direct.parse_command("Motor one positive five degrees")["delta_degrees"], 5)
        self.assertEqual(direct.parse_command("Motor one positive one degree.")["delta_degrees"], 1)
        action = direct.parse_command("elbow negative 3 degrees")
        self.assertEqual((action["joint"], action["delta_degrees"]), ("elbow_flex", -3))

    def test_gripper_uses_percentage(self):
        action = direct.parse_command("Gripper open to fifty percent")
        self.assertEqual(action["target_percent"], 50)
        self.assertEqual(direct.parse_command("Gripper open to seventy five percent")["target_percent"], 75)

    def test_ambiguous_or_large_commands_are_rejected(self):
        for text in ("move left", "motor one clockwise five degrees", "motor one positive five",
                     "motor one positive 31 degrees"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                direct.parse_command(text)

    def test_calibration_round_trip(self):
        calibration = direct.load_calibration()
        for joint, value in (("shoulder_pan", 12.5), ("elbow_flex", -20), ("gripper", 47)):
            restored = direct.normalize(direct.unnormalize(value, joint, calibration), joint, calibration)
            self.assertAlmostEqual(restored, value, delta=.15)


class GuardedExecutionTests(unittest.TestCase):
    def setUp(self):
        self.instances = []

        outer = self

        class FakeBus:
            def __init__(self, calibration):
                self.calibration = calibration
                self.writes = []
                self.raw = {
                    joint: direct.unnormalize(50.0 if joint == "gripper" else 0.0,
                                              joint, calibration)
                    for joint in direct.JOINTS
                }
                outer.instances.append(self)

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def positions(self):
                return {joint: direct.normalize(self.raw[joint], joint, self.calibration)
                        for joint in direct.JOINTS}

            def read2(self, motor, address):
                self.writes.append(("read2", motor, address))
                joint = direct.JOINTS[motor - 1]
                return self.raw[joint]

            def read1(self, motor, address):
                return 0

            def write1(self, motor, address, value):
                self.writes.append(("write1", motor, address, value))

            def write2(self, motor, address, value):
                self.writes.append(("write2", motor, address, value))
                if address == direct.ADDR["goal"]:
                    self.raw[direct.JOINTS[motor - 1]] = value

            def sync_goals(self, raw_by_joint):
                self.writes.append(("sync_goals", dict(raw_by_joint)))
                self.raw.update(raw_by_joint)

        self.bus_patch = mock.patch.object(direct, "Bus", FakeBus)
        self.sleep_patch = mock.patch.object(direct.time, "sleep")
        self.bus_patch.start()
        self.sleep_patch.start()

    def tearDown(self):
        self.sleep_patch.stop()
        self.bus_patch.stop()

    def test_live_limit_rejects_before_any_write(self):
        with self.assertRaisesRegex(ValueError, "live limit"):
            direct.execute({"type": "relative", "joint": "shoulder_pan", "delta_degrees": 11})
        self.assertFalse([item for item in self.instances[0].writes if item[0].startswith("write")])

    def test_wrist_roll_is_rejected_before_opening_bus(self):
        with self.assertRaisesRegex(ValueError, "Motor five"):
            direct.execute({"type": "relative", "joint": "wrist_roll", "delta_degrees": 1})
        self.assertEqual(self.instances, [])

    def test_ten_degree_move_never_writes_motor_five(self):
        result = direct.execute({"type": "relative", "joint": "shoulder_pan", "delta_degrees": 10})
        writes = [item for item in self.instances[0].writes if item[0].startswith("write")]
        self.assertAlmostEqual(result["target"], 10, delta=.1)
        self.assertAlmostEqual(result["actual_delta"], 10, delta=.1)
        self.assertAlmostEqual(result["target_error"], 0, delta=.1)
        self.assertNotIn(5, [item[1] for item in writes])
        first_torque = next(i for i, item in enumerate(writes) if item[0] == "write1")
        self.assertTrue(all(item[0] == "write2" for item in writes[:first_torque]))

    def test_coordinated_move_uses_shared_frames(self):
        result = direct.execute_coordinated(
            {"shoulder_lift": 10, "elbow_flex": -10, "wrist_flex": 10},
            gripper_target=60,
        )
        frames = [item for item in self.instances[0].writes if item[0] == "sync_goals"]
        self.assertTrue(frames)
        self.assertEqual(
            set(frames[-1][1]), {"shoulder_lift", "elbow_flex", "wrist_flex", "gripper"}
        )
        self.assertEqual(result["type"], "coordinated")

    def test_large_absolute_move_uses_one_shared_trajectory(self):
        result = direct.execute_coordinated_targets(
            {"elbow_flex": -50, "wrist_flex": -40, "gripper": 90},
            duration=4.0,
        )
        frames = [item for item in self.instances[0].writes if item[0] == "sync_goals"]
        self.assertEqual(len(frames), 120)
        self.assertEqual(set(frames[-1][1]), {"elbow_flex", "wrist_flex", "gripper"})
        self.assertEqual(result["type"], "large_coordinated")
        self.assertAlmostEqual(result["measured"]["elbow_flex"], -50, delta=.1)


class ConfirmedWriteTests(unittest.TestCase):
    def bus(self, write_results, read_value):
        class Packet:
            def __init__(self):
                self.results = iter(write_results)

            def write1ByteTxRx(self, *_):
                return next(self.results)

            def read1ByteTxRx(self, *_):
                return read_value, 0, 0

            def getTxRxResult(self, result):
                return "timeout" if result == -6 else str(result)

        bus = direct.Bus.__new__(direct.Bus)
        bus.handler = object()
        bus.packet = Packet()
        return bus

    def test_timeout_is_accepted_when_readback_matches(self):
        bus = self.bus([(-6, 0)], read_value=1)
        bus.write1(2, direct.ADDR["torque"], 1)

    def test_unconfirmed_write_retries_then_fails(self):
        bus = self.bus([(-6, 0), (-6, 0), (-6, 0)], read_value=0)
        with mock.patch.object(direct.time, "sleep"), \
             self.assertRaisesRegex(RuntimeError, "not confirmed after 3 attempts"):
            bus.write1(2, direct.ADDR["torque"], 1)


if __name__ == "__main__":
    unittest.main()
