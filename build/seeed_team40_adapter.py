"""Team 40 hardware adapter for the unmodified Seeed voice_arm workflow."""

from __future__ import annotations

import direct_control


SAFE_ACTIONS = {
    "gripper_open": {"kind": "gripper", "target": 90.0},
    "gripper_half": {"kind": "gripper", "target": 50.0},
    "gripper_close": {"kind": "gripper", "target": 5.0},
    # The original project uses an unsafe absolute author-specific pose here.
    # On Team 40, turn_around is deliberately a visible relative base nudge.
    "turn_around": {"kind": "relative", "joint": "shoulder_pan", "delta": 10.0},
    "stand_up_open": {
        "kind": "segmented_coordinated",
        # Operator-verified physical directions from the prepared crouched pose:
        # motor 3 negative raises the arm, motor 4 negative continues the
        # previously verified wrist direction.  Motor 5 remains untouched.
        # Absolute endpoint taught interactively by the operator.  Absolute
        # targets make the large voice command idempotent if it is repeated.
        "targets": {"elbow_flex": 26.0, "wrist_flex": -3.5},
        "gripper_target": 90.0,
        "segments": 5,
    },
}

BLOCKED_ACTIONS = {
    "home": "Team 40 home pose has not been taught and approved yet.",
    "pickup_mode": "Team 40 pickup pose has not been taught and approved yet.",
    "wave_hi": "Team 40 wave trajectory has not been taught and approved yet.",
}


class RobotArm:
    """Expose the exact interface expected by Seeed examples/voice_arm/pipeline.py."""

    def __init__(self):
        self.last_result: dict | None = None
        state = direct_control.read_state()
        self._connected = state["status"] == "read_only"
        self.last_result = state
        print(f"[Team40Adapter] Connected read-only on {state['port']}; calibration verified")

    def is_connected(self) -> bool:
        return self._connected

    def send_action(self, action: str) -> bool:
        if action.startswith("direct:"):
            try:
                parsed = direct_control.parse_command(action.removeprefix("direct:"))
                self.last_result = direct_control.execute(parsed)
                print(f"[Team40Adapter] Completed exact command: {self.last_result}")
                return True
            except (OSError, RuntimeError, ValueError) as exc:
                self.last_result = {"status": "error", "action": action, "error": str(exc)}
                print(f"[Team40Adapter] Failed exact command: {exc}")
                return False
        if action in BLOCKED_ACTIONS:
            print(f"[Team40Adapter] BLOCKED {action!r}: {BLOCKED_ACTIONS[action]}")
            return False
        spec = SAFE_ACTIONS.get(action)
        if spec is None:
            print(f"[Team40Adapter] Unknown action: {action!r}")
            return False
        try:
            if spec["kind"] == "segmented_coordinated":
                self.last_result = self._move_segmented_coordinated(spec)
            elif spec["kind"] == "coordinated":
                self.last_result = direct_control.execute_coordinated(
                    spec["deltas"], gripper_target=spec["gripper_target"]
                )
            elif spec["kind"] == "relative":
                joint = spec["joint"]
                self.last_result = direct_control.execute({
                    "type": "relative",
                    "joint": joint,
                    "motor": direct_control.JOINTS.index(joint) + 1,
                    "delta_degrees": spec["delta"],
                    "unit": "degrees",
                })
            else:
                self.last_result = self._move_gripper_to(spec["target"])
            print(f"[Team40Adapter] Completed {action!r}: {self.last_result}")
            return True
        except (OSError, RuntimeError, ValueError) as exc:
            self.last_result = {"status": "error", "action": action, "error": str(exc)}
            print(f"[Team40Adapter] Failed {action!r}: {exc}")
            return False

    def _move_segmented_coordinated(self, spec: dict) -> dict:
        """Preflight a large move, then execute it through guarded 10° segments."""
        start = direct_control.read_state()["positions"]
        calibration = direct_control.load_calibration()
        final = dict(spec["targets"])
        final["gripper"] = spec["gripper_target"]

        # Validate every final target before sending the first motor write.  All
        # segments are monotonic, so valid start and final points bound them.
        for joint, target in final.items():
            raw = direct_control.unnormalize(target, joint, calibration)
            item = calibration[joint]
            if not item["range_min"] + 20 <= raw <= item["range_max"] - 20:
                raise ValueError(f"Final segmented target for {joint} is too close to its physical limit.")

        count = spec["segments"]
        gripper_start = start["gripper"]
        results = []
        for index in range(1, count + 1):
            # Distribute both joints over the same five-segment timeline so
            # the elbow, wrist and gripper continue moving together.
            intended = {
                joint: start[joint] + (target - start[joint]) * index / count
                for joint, target in spec["targets"].items()
            }
            intended_gripper = gripper_start + (
                spec["gripper_target"] - gripper_start
            ) * index / count
            for attempt in range(2):
                measured = direct_control.read_state()["positions"]
                deltas = {
                    joint: target - measured[joint]
                    for joint, target in intended.items()
                }
                try:
                    result = direct_control.execute_coordinated(
                        deltas, gripper_target=intended_gripper
                    )
                    results.append(result)
                    break
                except RuntimeError:
                    if attempt:
                        raise
                    print(
                        f"[Team40Adapter] Segment {index} needs feedback correction; retrying once"
                    )
            else:  # pragma: no cover - the loop either breaks or raises
                raise RuntimeError("Segment correction did not complete.")
        return {
            "status": "completed",
            "type": "segmented_coordinated",
            "segments": results,
            "targets": spec["targets"],
            "gripper_target": spec["gripper_target"],
            "final": results[-1]["positions"],
            "torque": "holding",
        }

    def _move_gripper_to(self, target: float) -> dict:
        results = []
        while True:
            current = direct_control.read_state()["positions"]["gripper"]
            remaining = target - current
            if abs(remaining) <= 1.0:
                return {"status": "completed", "action": "gripper", "target": target,
                        "measured": current, "segments": results}
            # Stay below the 10% live limit after raw-position round trips.
            next_target = current + max(-9.0, min(9.0, remaining))
            result = direct_control.execute({
                "type": "gripper", "joint": "gripper", "motor": 6,
                "target_percent": next_target, "unit": "percent",
            })
            results.append(result)

    def get_observation(self) -> dict:
        state = direct_control.read_state()["positions"]
        return {f"{joint}.pos": value for joint, value in state.items()}

    def close(self):
        if self._connected:
            direct_control.release_torque()
            self._connected = False
            print("[Team40Adapter] Disconnected; torque released")


_arm: RobotArm | None = None


def get_arm() -> RobotArm:
    global _arm
    if _arm is None:
        _arm = RobotArm()
    return _arm
