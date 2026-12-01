"""Strict English command parser and guarded direct COM control for SO-101."""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import time

ROOT = Path(__file__).resolve().parents[1]
CALIBRATION = ROOT / "config/so101-follower-team40-approved.json"
FOLLOWER_SERIAL = "5B91026201"
JOINTS = (
    "shoulder_pan",
    "shoulder_lift",
    "elbow_flex",
    "wrist_flex",
    "wrist_roll",
    "gripper",
)
MOTOR_NAMES = {
    "1": "shoulder_pan", "one": "shoulder_pan", "base": "shoulder_pan", "shoulder pan": "shoulder_pan",
    "2": "shoulder_lift", "two": "shoulder_lift", "shoulder": "shoulder_lift", "shoulder lift": "shoulder_lift",
    "3": "elbow_flex", "three": "elbow_flex", "elbow": "elbow_flex", "elbow flex": "elbow_flex",
    "4": "wrist_flex", "four": "wrist_flex", "wrist flex": "wrist_flex",
    "5": "wrist_roll", "five": "wrist_roll", "wrist roll": "wrist_roll",
    "6": "gripper", "six": "gripper", "gripper": "gripper",
}
NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90, "one hundred": 100,
}
CONTROLLED = tuple(joint for joint in JOINTS if joint != "wrist_roll")
ADDR = {"range_min": 9, "range_max": 11, "homing": 31, "torque": 40,
        "goal": 42, "present": 56}


def _number(text: str) -> float:
    text = text.strip().lower().replace("-", " ")
    try:
        return float(text)
    except ValueError:
        pass
    parts = text.split()
    if text in NUMBER_WORDS:
        return float(NUMBER_WORDS[text])
    if len(parts) == 2 and parts[0] in {
        "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"
    } and parts[1] in NUMBER_WORDS and NUMBER_WORDS[parts[1]] < 10:
        return float(NUMBER_WORDS[parts[0]] + NUMBER_WORDS[parts[1]])
    raise ValueError("Use a numeric amount, for example: five degrees.")


def parse_command(text: str) -> dict:
    """Parse one explicit command; never infer a physical direction."""
    normalized = " ".join(re.sub(r"[^a-z0-9.+%-]+", " ", text.lower()).split())
    # Whisper normally finishes a sentence with a period. Keep decimal points
    # inside numbers, but discard sentence-final punctuation.
    normalized = normalized.rstrip(".")
    if not normalized:
        raise ValueError("Say or type one command.")
    if normalized in {"stop", "release", "release torque", "torque off"}:
        return {"type": "release"}

    grip = re.fullmatch(r"(?:motor\s+(?:6|six)\s+)?(?:set\s+)?gripper\s+(?:open\s+)?(?:to\s+)?([a-z0-9.-]+(?:\s+[a-z]+)?)\s*(?:percent|%)", normalized)
    if grip:
        value = _number(grip.group(1))
        if not 0 <= value <= 100:
            raise ValueError("Gripper percentage must be between 0 and 100.")
        return {"type": "gripper", "joint": "gripper", "motor": 6,
                "target_percent": value, "unit": "percent"}

    names = "|".join(sorted((re.escape(name) for name in MOTOR_NAMES), key=len, reverse=True))
    pattern = re.compile(
        rf"(?:move\s+|turn\s+|rotate\s+)?(?:motor\s+)?(?P<name>{names})\s+"
        rf"(?P<direction>positive|plus|increase|negative|minus|decrease)\s+"
        rf"(?P<amount>[a-z0-9.-]+(?:\s+[a-z]+)?)\s+degrees?"
    )
    match = pattern.fullmatch(normalized)
    if not match:
        raise ValueError("Use: 'Motor one positive five degrees' or 'Gripper open to fifty percent'.")
    joint = MOTOR_NAMES[match.group("name")]
    if joint == "gripper":
        raise ValueError("Control the gripper with an opening percentage.")
    amount = _number(match.group("amount"))
    if not math.isfinite(amount) or not 0 < amount <= 30:
        raise ValueError("Angle must be greater than 0 and no more than 30 degrees.")
    sign = 1 if match.group("direction") in {"positive", "plus", "increase"} else -1
    return {"type": "relative", "joint": joint, "motor": JOINTS.index(joint) + 1,
            "delta_degrees": sign * amount, "unit": "degrees"}


def load_calibration(path: Path = CALIBRATION) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if set(data) != set(JOINTS):
        raise ValueError("Approved six-joint calibration is missing or incomplete.")
    return data


def normalize(raw: int, joint: str, calibration: dict) -> float:
    item = calibration[joint]
    if joint == "gripper":
        return (raw - item["range_min"]) * 100 / (item["range_max"] - item["range_min"])
    middle = (item["range_min"] + item["range_max"]) / 2
    return (raw - middle) * 360 / 4095


def unnormalize(value: float, joint: str, calibration: dict) -> int:
    item = calibration[joint]
    if joint == "gripper":
        raw = item["range_min"] + value / 100 * (item["range_max"] - item["range_min"])
    else:
        middle = (item["range_min"] + item["range_max"]) / 2
        raw = middle + value * 4095 / 360
    return round(raw)


def _decode_homing(value: int) -> int:
    return -(value & 0x7FF) if value & 0x800 else value


def _port() -> str:
    from serial.tools import list_ports
    matches = [item.device for item in list_ports.comports() if item.serial_number == FOLLOWER_SERIAL]
    if len(matches) != 1:
        raise RuntimeError("Follower board 5B91026201 is not connected exactly once.")
    return matches[0]


class Bus:
    def __init__(self, calibration: dict, port: str | None = None):
        from scservo_sdk import PacketHandler, PortHandler
        self.calibration = calibration
        self.port = port or _port()
        self.handler = PortHandler(self.port)
        self.packet = PacketHandler(0)

    def __enter__(self):
        try:
            # PortHandler defaults to 1 Mbps. openPort() already applies that
            # baud rate; calling setBaudRate() again closes and reopens the same
            # Windows handle and can leave the SDK with a missing serial object.
            if not self.handler.openPort():
                raise RuntimeError(f"Cannot open {self.port} at 1 Mbps.")
            self.verify()
            return self
        except BaseException:
            if getattr(self.handler, "ser", None) is not None:
                self.handler.closePort()
            raise

    def __exit__(self, *_):
        if getattr(self.handler, "ser", None) is not None:
            self.handler.closePort()

    def read1(self, motor: int, address: int) -> int:
        value, comm, error = self.packet.read1ByteTxRx(self.handler, motor, address)
        if comm != 0 or error != 0:
            raise RuntimeError(f"Motor {motor} read failed: comm={comm}, error={error}.")
        return value

    def read2(self, motor: int, address: int) -> int:
        value, comm, error = self.packet.read2ByteTxRx(self.handler, motor, address)
        if comm != 0 or error != 0:
            raise RuntimeError(f"Motor {motor} read failed: comm={comm}, error={error}.")
        return value

    def write1(self, motor: int, address: int, value: int) -> None:
        self._write_confirmed(1, motor, address, value)

    def write2(self, motor: int, address: int, value: int) -> None:
        self._write_confirmed(2, motor, address, value)

    def _write_confirmed(self, size: int, motor: int, address: int, value: int) -> None:
        """Retry an idempotent register write, accepting verified timeout writes.

        Feetech can apply a write but miss the return status packet. A readback
        distinguishes that case from a write that genuinely did not arrive.
        """
        write = self.packet.write1ByteTxRx if size == 1 else self.packet.write2ByteTxRx
        read = self.read1 if size == 1 else self.read2
        last = (0, 0)
        for attempt in range(3):
            comm, error = write(self.handler, motor, address, value)
            last = (comm, error)
            if comm == 0 and error == 0:
                return
            try:
                if error == 0 and read(motor, address) == value:
                    return
            except RuntimeError:
                pass
            if attempt < 2:
                time.sleep(0.02)
        detail = self.packet.getTxRxResult(last[0]) if last[0] else f"device error {last[1]}"
        raise RuntimeError(
            f"Motor {motor} register {address} write was not confirmed after 3 attempts: {detail}."
        )

    def verify(self) -> None:
        for joint in JOINTS:
            item = self.calibration[joint]
            motor = item["id"]
            actual = (_decode_homing(self.read2(motor, ADDR["homing"])),
                      self.read2(motor, ADDR["range_min"]), self.read2(motor, ADDR["range_max"]))
            expected = (item["homing_offset"], item["range_min"], item["range_max"])
            if actual != expected:
                raise RuntimeError(f"Calibration mismatch for {joint}; no motor write allowed.")

    def positions(self) -> dict:
        return {joint: normalize(self.read2(self.calibration[joint]["id"], ADDR["present"]),
                                 joint, self.calibration) for joint in JOINTS}

    def release(self) -> None:
        for joint in JOINTS:
            self.write1(self.calibration[joint]["id"], ADDR["torque"], 0)

    def sync_goals(self, raw_by_joint: dict[str, int]) -> None:
        """Send one goal frame for several motors in a single bus packet."""
        from scservo_sdk import GroupSyncWrite
        group = GroupSyncWrite(self.handler, self.packet, ADDR["goal"], 2)
        for joint, raw in raw_by_joint.items():
            motor = self.calibration[joint]["id"]
            if not group.addParam(motor, [raw & 0xFF, (raw >> 8) & 0xFF]):
                raise RuntimeError(f"Could not stage synchronized goal for {joint}.")
        comm = group.txPacket()
        if comm != 0:
            raise RuntimeError(f"Synchronized goal packet failed: {self.packet.getTxRxResult(comm)}.")


def read_state() -> dict:
    calibration = load_calibration()
    with Bus(calibration) as bus:
        return {"status": "read_only", "port": bus.port, "positions": bus.positions(),
                "motion_sent": False, "motor_register_writes": 0}


def release_torque() -> dict:
    calibration = load_calibration()
    with Bus(calibration) as bus:
        bus.release()
        return {"status": "torque_released", "port": bus.port}


def _tolerance(joint: str) -> float:
    return {
        "shoulder_pan": 0.75,
        "shoulder_lift": 1.5,
        "elbow_flex": 2.0,
        "wrist_flex": 1.5,
        "gripper": 1.0,
    }[joint]


def execute_coordinated(deltas: dict[str, float], gripper_target: float | None = None) -> dict:
    """Move several joints on one shared smooth timeline and verify feedback."""
    if not deltas and gripper_target is None:
        raise ValueError("A coordinated move needs at least one target.")
    if "wrist_roll" in deltas or any(joint not in CONTROLLED for joint in deltas):
        raise ValueError("The coordinated move contains an unavailable joint.")
    if any(not math.isfinite(value) or abs(value) > 10 for value in deltas.values()):
        raise ValueError("Each coordinated joint delta must be finite and no more than 10 degrees.")
    if gripper_target is not None and (not math.isfinite(gripper_target) or not 0 <= gripper_target <= 100):
        raise ValueError("Gripper target must be between 0 and 100 percent.")
    calibration = load_calibration()
    with Bus(calibration) as bus:
        current = bus.positions()
        targets = {joint: current[joint] + delta for joint, delta in deltas.items()}
        if gripper_target is not None:
            if abs(gripper_target - current["gripper"]) > 20:
                raise ValueError("A coordinated gripper change is limited to 20 percent.")
            targets["gripper"] = gripper_target
        raw_targets = {joint: unnormalize(value, joint, calibration) for joint, value in targets.items()}
        for joint, raw in raw_targets.items():
            item = calibration[joint]
            if not item["range_min"] + 20 <= raw <= item["range_max"] - 20:
                raise ValueError(f"Coordinated target for {joint} is too close to its physical limit.")
        for name in CONTROLLED:
            motor = calibration[name]["id"]
            bus.write2(motor, ADDR["goal"], bus.read2(motor, ADDR["present"]))
        for name in CONTROLLED:
            motor = calibration[name]["id"]
            if bus.read1(motor, ADDR["torque"]) == 0:
                bus.write1(motor, ADDR["torque"], 1)
        duration, hz = 1.8, 30
        frames = math.ceil(duration * hz)
        try:
            for step in range(1, frames + 1):
                u = step / frames
                smooth = u * u * (3 - 2 * u)
                frame = {
                    joint: unnormalize(current[joint] + (target - current[joint]) * smooth,
                                       joint, calibration)
                    for joint, target in targets.items()
                }
                bus.sync_goals(frame)
                time.sleep(1 / hz)
            deadline = time.monotonic() + 2.5
            while True:
                measured = bus.positions()
                errors = {joint: measured[joint] - target for joint, target in targets.items()}
                if all(abs(errors[joint]) <= _tolerance(joint) for joint in targets):
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("Coordinated targets did not settle within tolerance; torque remains holding.")
                time.sleep(0.05)
            return {
                "status": "completed", "type": "coordinated", "duration_seconds": duration,
                "start": {joint: current[joint] for joint in targets}, "target": targets,
                "measured": {joint: measured[joint] for joint in targets},
                "actual_delta": {joint: measured[joint] - current[joint] for joint in targets},
                "target_error": errors, "positions": measured, "torque": "holding",
            }
        except BaseException:
            for name in CONTROLLED:
                motor = calibration[name]["id"]
                bus.write2(motor, ADDR["goal"], bus.read2(motor, ADDR["present"]))
            raise


def execute_coordinated_targets(targets: dict[str, float], duration: float = 4.0) -> dict:
    """Run one continuous, preflighted large-amplitude absolute trajectory."""
    if not targets:
        raise ValueError("A large coordinated move needs at least one target.")
    if "wrist_roll" in targets or any(joint not in CONTROLLED for joint in targets):
        raise ValueError("The large coordinated move contains an unavailable joint.")
    if any(not math.isfinite(value) for value in targets.values()):
        raise ValueError("Every large coordinated target must be finite.")
    if "gripper" in targets and not 0 <= targets["gripper"] <= 100:
        raise ValueError("Gripper target must be between 0 and 100 percent.")
    if not math.isfinite(duration) or not 2.0 <= duration <= 10.0:
        raise ValueError("Large coordinated duration must be between 2 and 10 seconds.")

    calibration = load_calibration()
    with Bus(calibration) as bus:
        current = bus.positions()
        raw_targets = {
            joint: unnormalize(value, joint, calibration)
            for joint, value in targets.items()
        }
        # This is the essential boundary guard.  Large angular travel is
        # allowed, but no target may approach a calibrated hardware endpoint.
        for joint, raw in raw_targets.items():
            item = calibration[joint]
            if not item["range_min"] + 20 <= raw <= item["range_max"] - 20:
                raise ValueError(f"Large coordinated target for {joint} is too close to its physical limit.")

        for name in CONTROLLED:
            motor = calibration[name]["id"]
            bus.write2(motor, ADDR["goal"], bus.read2(motor, ADDR["present"]))
        for name in CONTROLLED:
            motor = calibration[name]["id"]
            if bus.read1(motor, ADDR["torque"]) == 0:
                bus.write1(motor, ADDR["torque"], 1)

        hz = 30
        frames = math.ceil(duration * hz)
        try:
            for step in range(1, frames + 1):
                u = step / frames
                smooth = u * u * (3 - 2 * u)
                frame = {
                    joint: unnormalize(
                        current[joint] + (target - current[joint]) * smooth,
                        joint,
                        calibration,
                    )
                    for joint, target in targets.items()
                }
                bus.sync_goals(frame)
                time.sleep(1 / hz)

            deadline = time.monotonic() + 4.0
            while True:
                measured = bus.positions()
                errors = {
                    joint: measured[joint] - target
                    for joint, target in targets.items()
                }
                tolerances = {
                    joint: max(
                        _tolerance(joint),
                        3.5 if joint == "elbow_flex" else 2.5 if joint == "wrist_flex" else 0.0,
                    )
                    for joint in targets
                }
                if all(abs(errors[joint]) <= tolerances[joint] for joint in targets):
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "Large coordinated endpoint did not settle within tolerance; torque remains holding."
                    )
                time.sleep(0.05)
            return {
                "status": "completed",
                "type": "large_coordinated",
                "duration_seconds": duration,
                "start": {joint: current[joint] for joint in targets},
                "target": dict(targets),
                "measured": {joint: measured[joint] for joint in targets},
                "actual_delta": {
                    joint: measured[joint] - current[joint] for joint in targets
                },
                "target_error": errors,
                "positions": measured,
                "torque": "holding",
            }
        except BaseException:
            for name in CONTROLLED:
                motor = calibration[name]["id"]
                bus.write2(motor, ADDR["goal"], bus.read2(motor, ADDR["present"]))
            raise


def execute(action: dict) -> dict:
    if action["type"] == "release":
        return release_torque()
    joint = action["joint"]
    if joint == "wrist_roll":
        raise ValueError("Motor five remains unpowered to preserve the trained grasp policy.")
    calibration = load_calibration()
    limit = 10
    with Bus(calibration) as bus:
        current = bus.positions()
        target = action["target_percent"] if joint == "gripper" else current[joint] + action["delta_degrees"]
        if abs(target - current[joint]) > limit:
            raise ValueError(f"First-stage live limit is {limit} {'percent' if joint == 'gripper' else 'degrees'} per command.")
        item = calibration[joint]
        raw_target = unnormalize(target, joint, calibration)
        if not item["range_min"] + 20 <= raw_target <= item["range_max"] - 20:
            raise ValueError("Target is too close to the calibrated physical limit.")
        # Prime every controlled motor with its measured position while torque is
        # off, then enable holding torque. This prevents stale goals from jumping.
        for name in CONTROLLED:
            motor = calibration[name]["id"]
            bus.write2(motor, ADDR["goal"], bus.read2(motor, ADDR["present"]))
        for name in CONTROLLED:
            motor = calibration[name]["id"]
            if bus.read1(motor, ADDR["torque"]) == 0:
                bus.write1(motor, ADDR["torque"], 1)
        start = current[joint]
        duration, hz = max(1.0, 1.5 * abs(target - start) / 10), 20
        began = time.monotonic()
        try:
            for step in range(1, math.ceil(duration * hz) + 1):
                u = min(1.0, step / math.ceil(duration * hz))
                smooth = u * u * (3 - 2 * u)
                bus.write2(item["id"], ADDR["goal"], unnormalize(start + (target - start) * smooth, joint, calibration))
                time.sleep(1 / hz)
            tolerance = _tolerance(joint)
            settle_deadline = time.monotonic() + 2.0
            while True:
                measured = bus.positions()
                if abs(measured[joint] - target) <= tolerance:
                    break
                if time.monotonic() >= settle_deadline:
                    raise RuntimeError(
                        "Target was not confirmed within the settling tolerance; torque remains holding."
                    )
                time.sleep(0.05)
            return {"status": "completed", "joint": joint, "start": start, "target": target,
                    "measured": measured[joint], "actual_delta": measured[joint] - start,
                    "target_error": measured[joint] - target,
                    "positions": measured, "torque": "holding"}
        except BaseException:
            # Hold the latest measured pose instead of sending another movement.
            for name in CONTROLLED:
                motor = calibration[name]["id"]
                bus.write2(motor, ADDR["goal"], bus.read2(motor, ADDR["present"]))
            raise
