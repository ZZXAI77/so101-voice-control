"""Validate the xAI action selector without network access."""

from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
import seeed_xai_llm as llm


class Response:
    status_code = 200

    def __init__(self, content):
        self.content = content

    def json(self):
        return {"choices": [{"finish_reason": "stop", "message": {"content": self.content}}]}


class Client:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def post(self, *_args, **_kwargs):
        return self.response


class XaiSelectorTests(unittest.TestCase):
    def test_safe_action_is_accepted(self):
        response = Response('{"speech":"Turning now.","action":"turn_around"}')
        with mock.patch.dict("os.environ", {"XAI_API_KEY": "test", "XAI_MODEL": "test"}), \
             mock.patch.object(llm.httpx, "Client", return_value=Client(response)):
            result = llm.chat("turn around")
        self.assertEqual(result["action"], "turn_around")

    def test_unlisted_action_is_rejected(self):
        response = Response('{"speech":"Moving.","action":"wave_hi"}')
        with mock.patch.dict("os.environ", {"XAI_API_KEY": "test", "XAI_MODEL": "test"}), \
             mock.patch.object(llm.httpx, "Client", return_value=Client(response)), \
             self.assertRaisesRegex(RuntimeError, "invalid action"):
            llm.chat("wave")


if __name__ == "__main__":
    unittest.main()
