"""Offline action selector compatible with Seeed voice_arm/llm.py."""

from __future__ import annotations

import re

import direct_control


def chat(user_text: str) -> dict:
    text = " ".join(user_text.strip().split())
    lowered = text.lower()
    # Exact degree/percentage commands use the already tested strict parser.
    try:
        direct_control.parse_command(text)
    except ValueError:
        pass
    else:
        print(f"[LLM/Local] Exact command: {text!r}")
        return {"speech": f"Executing {text}", "action": f"direct:{text}"}

    # A coordinated action must explicitly request both parts.  Whisper can
    # truncate a longer utterance to just "stand up"; treating that fragment
    # as an open-gripper command makes the arm do something the user did not
    # actually confirm.
    wants_stand = bool(re.search(r"\b(?:stand up|unfold|extend)\b", lowered))
    wants_open_arm = bool(
        re.search(r"\b(?:open the arm|open the gripper)\b", lowered)
        or (wants_stand and re.search(r"\band open\b", lowered))
    )
    if wants_stand and wants_open_arm:
        action, speech = "stand_up_open", "Standing up and opening the arm together."
    elif re.search(r"\b(?:half|halfway|fifty percent)\b", lowered) and "gripper" in lowered:
        action, speech = "gripper_half", "Setting the gripper halfway."
    elif re.search(r"\b(?:open|release|let go|drop)\b", lowered) and "gripper" in lowered:
        action, speech = "gripper_open", "Opening the gripper."
    elif re.search(r"\b(?:close|grab|grip|hold)\b", lowered) and "gripper" in lowered:
        action, speech = "gripper_close", "Closing the gripper."
    elif re.search(r"\b(?:turn around|rotate the base|turn the base)\b", lowered):
        action, speech = "turn_around", "Turning the base ten degrees."
    else:
        action = "none"
        speech = (
            "I did not recognize a safe action. Say turn around, open or close the gripper, "
            "or give an exact motor direction and angle."
        )
    print(f"[LLM/Local] Input={text!r} Action={action!r}")
    return {"speech": speech, "action": action}


def reset_history() -> None:
    pass
