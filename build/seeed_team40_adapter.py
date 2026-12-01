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
        "kind": "large_coordinated",
        # Operator-verified physical directions from the prepared crouched pose:
        # motor 3 negative raises the arm, motor 4 negative continues the
        # previously verified wrist direction.  Motor 5 remains untouched.
        # Absolute endpoint taught interactively by the operator.  Absolute
        # targets make the large voice command idempotent if it is repeated.
        "targets": {
            "shoulder_lift": -40.0,
            "elbow_flex": 26.0,
            "wrist_flex": -14.0,
        },
        "gripper_target": 90.0,
        "duration": 4.0,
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
            if spec["kind"] == "large_coordinated":
                self.last_result = direct_control.execute_coordinated_targets(
                    {**spec["targets"], "gripper": spec["gripper_target"]},
                    duration=spec["duration"],
                )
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
