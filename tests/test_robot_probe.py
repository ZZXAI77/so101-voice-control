"""Read-only probe validation; no serial port or motor is opened."""

import json
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
import robot_probe


class ProbeTests(unittest.TestCase):
    def test_inventory_marks_only_recorded_follower_serial(self):
        ports = [
            SimpleNamespace(device="COM5", serial_number="5B91026201", vid=0x1A86, pid=0x55D3),
            SimpleNamespace(device="COM3", serial_number="unrelated", vid=1, pid=2),
        ]
        with patch.object(robot_probe.list_ports, "comports", return_value=ports):
            result = robot_probe.inventory()
        self.assertEqual(result[0]["team_role"], None)
        self.assertEqual(result[1]["team_role"], "follower")

    def test_wrong_serial_is_rejected_before_sdk_import_or_port_open(self):
        boards = [{"device": "COM5", "serial_number": "wrong", "team_role": None}]
        with self.assertRaisesRegex(ValueError, "follower board serial"):
            robot_probe.probe("COM5", boards)

    def test_register_decoder_handles_signed_values(self):
        packet = SimpleNamespace(
            read1ByteTxRx=lambda *_: (1, 0, 0),
            read2ByteTxRx=lambda _handler, _motor, address: (
                0x0801 if address == 31 else 0x8002 if address == 56 else 100,
                0,
                0,
            ),
        )
        values = robot_probe.read_registers(packet, object(), 1)
        self.assertEqual(values["homing_offset"], -1)
        self.assertEqual(values["present_position"], -2)

    def test_calibration_requires_exact_six_joint_set(self):
        boards = [
            {"device": "COM5", "serial_number": "5B91026201", "team_role": "follower"}
        ]
        with tempfile.TemporaryDirectory() as directory:
            calibration = Path(directory) / "bad.json"
            calibration.write_text(json.dumps({"shoulder_pan": {}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "exactly the six"):
                robot_probe.probe("COM5", boards, calibration)


if __name__ == "__main__":
    unittest.main()
