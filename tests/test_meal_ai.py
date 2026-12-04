"""Provider selection and request shape for Grok and OpenAI. No network."""

import io
import json
import os
import unittest
from email.message import EmailMessage
from unittest.mock import patch
from urllib import error

import meal_ai


SUGGESTION = {
    "title": "Yogurt",
    "category": "Snack",
    "calories": 210,
    "protein_g": 12.0,
    "carbs_g": 18.5,
    "fat_g": 5.0,
}
PROVIDER_KEYS = (
    "MEAL_AI_PROVIDER",
    "XAI_API_KEY",
    "XAI_MODEL",
    "XAI_BASE_URL",
    "XAI_REASONING_EFFORT",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "OPENAI_BASE_URL",
)


def completed(reply, suggestion=SUGGESTION, leading="reasoning"):
    output = []
    if leading:
        output.append({"type": leading, "content": []})
    output.append({
        "type": "message",
        "content": [{"type": "output_text", "text": json.dumps({"reply": reply, "suggestion": suggestion})}],
    })
    return {"status": "completed", "output": output}


class Response:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()

    def __enter__(self):
        return io.BytesIO(self.payload)

    def __exit__(self, *args):
        return False


class ProviderTest(unittest.TestCase):
    def setUp(self):
        self._saved = {name: os.environ.get(name) for name in PROVIDER_KEYS}
        for name in PROVIDER_KEYS:
            os.environ.pop(name, None)
        self.addCleanup(self._restore)

    def _restore(self):
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _capture(self, payload, **env):
        seen = {}

        def fake_open(req, timeout=None):
            seen["url"] = req.full_url
            seen["timeout"] = timeout
            seen["auth"] = req.get_header("Authorization")
            seen["body"] = json.loads(req.data.decode())
            return Response(payload)

        os.environ.update(env)
        with patch("meal_ai.request.urlopen", fake_open):
            result = meal_ai.analyze([
                {"role": "user", "content": "One cup", "image": "data:image/jpeg;base64,abc"},
            ])
        return result, seen

    def test_openai_only_keeps_the_current_request(self):
        result, seen = self._capture(completed("Estimated 210 kcal."), OPENAI_API_KEY="sk-test")
        self.assertEqual(result, ("Estimated 210 kcal.", SUGGESTION))
        self.assertEqual(seen["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(seen["timeout"], 110)
        self.assertEqual(seen["auth"], "Bearer sk-test")
        self.assertEqual(set(seen["body"]), {"model", "instructions", "input", "store", "text"})
        self.assertEqual(seen["body"]["model"], "gpt-6.2-astra")
        self.assertFalse(seen["body"]["store"])
        image = seen["body"]["input"][0]["content"]
        self.assertEqual(image[0]["type"], "input_text")
        self.assertEqual(image[1], {
            "type": "input_image",
            "image_url": "data:image/jpeg;base64,abc",
            "detail": "high",
        })

    def test_xai_key_is_the_default_and_sends_a_vision_request(self):
        _, seen = self._capture(
            completed("Looks like yogurt."),
            XAI_API_KEY="xai-test",
            OPENAI_API_KEY="sk-test",
        )
        self.assertEqual(seen["url"], "https://api.x.ai/v1/responses")
        self.assertEqual(seen["auth"], "Bearer xai-test")
        self.assertEqual(seen["body"]["model"], "grok-4.7")
        self.assertEqual(seen["body"]["reasoning"], {"effort": "low"})
        self.assertFalse(seen["body"]["store"])
        self.assertEqual(seen["body"]["text"]["format"]["name"], "meal_turn")

    def test_model_base_url_and_effort_are_configurable(self):
        _, seen = self._capture(
            completed("Ok."),
            XAI_API_KEY="xai-test",
            XAI_MODEL="grok-4.6",
            XAI_BASE_URL="https://example.test/v1/",
            XAI_REASONING_EFFORT="medium",
        )
        self.assertEqual(seen["url"], "https://example.test/v1/responses")
        self.assertEqual(seen["body"]["model"], "grok-4.6")
        self.assertEqual(seen["body"]["reasoning"], {"effort": "medium"})

    def test_blank_effort_uses_the_model_default(self):
        _, seen = self._capture(completed("Ok."), XAI_API_KEY="xai-test", XAI_REASONING_EFFORT="")
        self.assertNotIn("reasoning", seen["body"])

    def test_explicit_openai_wins_when_both_keys_exist(self):
        _, seen = self._capture(
            completed("Ok."),
            MEAL_AI_PROVIDER="openai",
            XAI_API_KEY="xai-test",
            OPENAI_API_KEY="sk-test",
            OPENAI_MODEL="gpt-test",
        )
        self.assertEqual(seen["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(seen["body"]["model"], "gpt-test")
        self.assertNotIn("reasoning", seen["body"])

    def test_grok_alias_and_missing_key(self):
        os.environ["MEAL_AI_PROVIDER"] = "grok"
        os.environ["OPENAI_API_KEY"] = "sk-test"
        with self.assertRaisesRegex(meal_ai.MealAIError, "XAI_API_KEY"):
            meal_ai.analyze([{"role": "user", "content": "Soup"}])
        self.assertFalse(meal_ai.configured())

    def test_no_keys_mentions_both_providers(self):
        self.assertFalse(meal_ai.configured())
        with self.assertRaisesRegex(meal_ai.MealAIError, "XAI_API_KEY"):
            meal_ai.analyze([{"role": "user", "content": "Soup"}])

    def test_openai_key_alone_is_still_configured(self):
        os.environ["OPENAI_API_KEY"] = "sk-test"
        self.assertTrue(meal_ai.configured())
        self.assertEqual(meal_ai.choose_provider(), "openai")

    def test_unknown_provider_is_rejected(self):
        os.environ["MEAL_AI_PROVIDER"] = "anthropic"
        with self.assertRaisesRegex(meal_ai.MealAIError, "xai or openai"):
            meal_ai.configured()

    def test_unauthorized_names_the_provider(self):
        def fake_open(req, timeout=None):
            raise error.HTTPError(req.full_url, 401, "unauthorized", EmailMessage(), io.BytesIO(b""))

        os.environ["XAI_API_KEY"] = "xai-test"
        with patch("meal_ai.request.urlopen", fake_open):
            with self.assertRaisesRegex(meal_ai.MealAIError, "Grok key"):
                meal_ai.analyze([{"role": "user", "content": "Soup"}])

    def test_whitespace_keys_are_ignored(self):
        os.environ["XAI_API_KEY"] = "  "
        os.environ["OPENAI_API_KEY"] = "sk-test"
        self.assertEqual(meal_ai.choose_provider(), "openai")
