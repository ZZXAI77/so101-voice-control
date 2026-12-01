"""Read-only inventory and register verification for the team's SO-101 follower.

Without ``--port`` this only lists serial metadata. With ``--port`` it accepts
only the recorded follower board serial, pings motor IDs 1..6 and reads a fixed
register allowlist. It never sends a motor-register write or a movement target.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from serial.tools import list_ports

ROOT = Path(__file__).resolve().parents[1]
FOLLOWER_SERIAL = "5B91026201"
JOINTS = (
    "shoulder_pan",
    "shoulder_lift",
    "elbow_flex",
    "wrist_flex",
    "wrist_roll",
    "gripper",
)
CALIBRATION = ROOT / ".cache/robot/calibration/so101_follower.json"

# LeRobot v0.4.4 STS3215 control table. Only READ instructions are used.
READ_REGISTERS = {
    "firmware_major": (0, 1),
    "firmware_minor": (1, 1),
    "range_min": (9, 2),
    "range_max": (11, 2),
    "homing_offset": (31, 2),
    "operating_mode": (33, 1),
    "torque_enabled": (40, 1),
    "present_position": (56, 2),
    "voltage_tenths": (62, 1),
    "temperature_c": (63, 1),
}


def read_registers(packet, handler, motor_id: int) -> dict:
    values = {}
    for name, (address, size) in READ_REGISTERS.items():
        reader = packet.read1ByteTxRx if size == 1 else packet.read2ByteTxRx
        value, comm, error = reader(handler, motor_id, address)
        if comm != 0 or error != 0:
            raise RuntimeError(f"Motor {motor_id}, {name}: comm={comm}, error={error}")
        if name in {"homing_offset", "present_position"}:
            sign_bit = 11 if name == "homing_offset" else 15
            if value & (1 << sign_bit):
                value = -(value & ((1 << sign_bit) - 1))
        values[name] = value
    return values


def inventory() -> list[dict]:
    result = []
    for port in sorted(list_ports.comports(), key=lambda item: item.device):
        if port.vid is None:
            continue
        result.append(
            {
                "device": port.device,
                "serial_number": port.serial_number,
                "vid": port.vid,
                "pid": port.pid,
                "team_role": "follower" if port.serial_number == FOLLOWER_SERIAL else None,
            }
        )
    return result


def probe(device: str, boards: list[dict], calibration_path: Path = CALIBRATION) -> dict:
    matches = [
        board
        for board in boards
        if board["device"].casefold() == device.casefold() and board["team_role"] == "follower"
    ]
    if len(matches) != 1:
        raise ValueError("Port must identify follower board serial 5B91026201")
    if not calibration_path.is_file():
        raise ValueError(f"Protected calibration file is missing: {calibration_path}")

    from scservo_sdk import COMM_SUCCESS, PacketHandler, PortHandler

    calibration = json.loads(calibration_path.read_text(encoding="utf-8"))
    if set(calibration) != set(JOINTS):
        raise ValueError("Calibration must contain exactly the six expected joints")

    handler = PortHandler(device)
    packet = PacketHandler(0)
    motors = []
    try:
        # This configures and opens the host serial port. It does not write a
        # servo register or alter calibration stored on the motor bus.
        if not handler.setBaudRate(1_000_000):
            raise RuntimeError("Cannot open the serial port at 1 Mbps")
        for motor_id, joint in enumerate(JOINTS, 1):
            model, comm, error = packet.ping(handler, motor_id)
            motor = {
                "id": motor_id,
                "model": model if comm == COMM_SUCCESS else None,
                "communication_result": comm,
                "device_error": error,
                "ok": comm == COMM_SUCCESS and error == 0 and model == 777,
                "joint": joint,
            }
            if motor["ok"]:
                registers = read_registers(packet, handler, motor_id)
                expected = calibration[joint]
                motor.update(
                    registers=registers,
                    calibration_matches=all(
                        registers[key] == expected[key]
                        for key in ("homing_offset", "range_min", "range_max")
                    ),
                    position_within_calibrated_range=(
                        expected["range_min"] <= registers["present_position"] <= expected["range_max"]
                    ),
                )
            motors.append(motor)
    finally:
        if handler.is_open:
            handler.closePort()

    return {
        "board": matches[0],
        "baudrate": 1_000_000,
        "protocol": 0,
        "motors": motors,
        "all_six_expected_motors": all(motor["ok"] for motor in motors),
        "calibration_file": str(calibration_path),
        "calibration_verified": all(motor.get("calibration_matches", False) for motor in motors),
        "positions_within_calibrated_ranges": all(
            motor.get("position_within_calibrated_range", False) for motor in motors
        ),
        "motor_register_writes": 0,
        "executed_actions": 0,
        "motion_readiness_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="Explicit follower port to open; omitted means metadata only")
    args = parser.parse_args()
    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "ping_and_register_read" if args.port else "metadata_only",
        "motor_register_writes": 0,
        "executed_actions": 0,
        "boards": inventory(),
    }
    exit_code = 0
    if args.port:
        try:
            report["probe"] = probe(args.port, report["boards"])
            if not (
                report["probe"]["all_six_expected_motors"]
                and report["probe"]["calibration_verified"]
                and report["probe"]["positions_within_calibrated_ranges"]
            ):
                exit_code = 1
        except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
            report["error"] = str(exc)
            exit_code = 1

    directory = ROOT / ".cache/robot/reports"
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({**report, "report_file": str(output)}, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
