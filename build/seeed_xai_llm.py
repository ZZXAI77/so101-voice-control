"""xAI/Grok action selector compatible with Seeed voice_arm/llm.py."""

from __future__ import annotations

import json
import os

import httpx

import seeed_team40_adapter

ALLOWED = sorted(seeed_team40_adapter.SAFE_ACTIONS)
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["speech", "action"],
    "properties": {
        "speech": {"type": "string"},
        "action": {"type": "string", "enum": [*ALLOWED, "none"]},
    },
}
SYSTEM = """You select one safe action for a Team 40 SO-101 robot arm.
Return only the required JSON. Available actions:
- turn_around: rotate the base positive ten degrees
- gripper_open: open the gripper to ninety percent
- gripper_half: set the gripper to fifty percent
- gripper_close: close the gripper to five percent
- none: questions, unclear requests, or anything else
Never substitute an action. Keep speech short and do not claim completion."""


def chat(user_text: str) -> dict:
    key = os.getenv("XAI_API_KEY", "").strip()
    model = os.getenv("XAI_MODEL", "grok-4.3").strip()
    if not key:
        raise RuntimeError("Set a new XAI_API_KEY in the local .env file.")
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.post(
                "https://api.x.ai/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": SYSTEM},
                        {"role": "user", "content": user_text},
                    ],
                    "max_tokens": 256,
                    "stream": False,
                    "reasoning_effort": os.getenv("XAI_REASONING_EFFORT", "none"),
                    "response_format": {"type": "json_schema", "json_schema": {
                        "name": "seeed_team40_action", "strict": True, "schema": SCHEMA,
                    }},
                },
            )
    except httpx.HTTPError:
        raise RuntimeError("Grok connection failed; no robot action was executed.") from None
    if response.status_code != 200:
        raise RuntimeError(f"Grok HTTP {response.status_code}; no robot action was executed.")
    try:
        choice = response.json()["choices"][0]
        if choice.get("finish_reason") != "stop":
            raise ValueError
        result = json.loads(choice["message"]["content"])
        if set(result) != {"speech", "action"} or not isinstance(result["speech"], str):
            raise ValueError
        if result["action"] not in {*ALLOWED, "none"}:
            raise ValueError
    except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError):
        raise RuntimeError("Grok returned an invalid action; no robot action was executed.") from None
    print(f"[LLM/xAI] Input={user_text!r} Action={result['action']!r}")
    return result


def reset_history() -> None:
    pass
