import io
import json
import os
import unittest
import urllib.error
from unittest import mock

from core import keystore
from core.config import load_settings, parse_value, read_user_config, set_user_value
from core.llm_router import GroqProvider, HttpResponse, LLMError, LLMRouter, OllamaProvider, ProviderUnavailable
from tests.helpers import IsolatedCase


class FakeProvider:
    def __init__(self, name, available=True, answer=None, error=None):
        self.name, self._available, self.answer, self.error, self.model = name, available, answer, error, "m"

    def available(self):
        return self._available, "ok" if self._available else "down"

    def chat(self, messages, temperature, max_tokens, **options):
        if self.error:
            raise LLMError(self.error)
        return self.answer


class ConfigTests(IsolatedCase):
    def test_env_override_parses_json(self):
        os.environ["JARVIS_LLM__FALLBACK_ORDER"] = '["ollama","groq"]'
        settings = load_settings()
        self.assertEqual(settings.get("llm.fallback_order"), ["ollama", "groq"])
        self.assertEqual(settings.origin("llm.fallback_order"), "environment")

    def test_powershell_stripped_quotes_still_parse(self):
        self.assertEqual(parse_value("[ollama,groq]"), ["ollama", "groq"])
        self.assertEqual(parse_value("false"), False)
        self.assertEqual(parse_value("ctrl+alt+j"), "ctrl+alt+j")

    def test_user_config_layer(self):
        set_user_value("window.hotkey", "ctrl+shift+space")
        settings = load_settings()
        self.assertEqual(settings.get("window.hotkey"), "ctrl+shift+space")
        self.assertEqual(settings.origin("window.hotkey"), "user config")

    def test_storing_a_key_never_pins_the_provider(self):
        keystore.store_key("groq", "gsk_test_value")
        self.assertEqual(keystore.get_key("groq"), "gsk_test_value")
        self.assertEqual(read_user_config(), {})
        settings = load_settings()
        self.assertEqual(settings.get("llm.provider"), "auto")
        self.assertEqual(LLMRouter(settings).order(), ["groq", "gemini", "ollama"])

    def test_all_providers_exist_and_are_unavailable_without_keys(self):
        router = LLMRouter(load_settings())
        self.assertEqual(set(router.providers), {"groq", "gemini", "ollama"})
        for name in ("groq", "gemini"):
            ok, reason = router.providers[name].available()
            self.assertFalse(ok)
            self.assertIn("no API key", reason)

    def test_cloud_chain_falls_through_to_the_first_provider_with_a_key(self):
        keystore.store_key("gemini", "test-key")
        os.environ["GEMINI_API_KEY"] = "test-key"
        router = LLMRouter(load_settings())
        with mock.patch("core.llm_router.http_json",
                        return_value=HttpResponse(200, {"choices": [{"message": {"content": "hi"}}]}, "", {})):
            self.assertEqual(router.complete("hello"), "hi")  # groq has no key -> gemini answers
        self.assertEqual(router.last_provider, "gemini")


class VisionTests(IsolatedCase):
    def test_describe_image_uses_gemini_when_available(self):
        from core import vision
        keystore.store_key("gemini", "k")
        img = self.tmp / "x.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\n")
        self.assertTrue(vision.available())
        with mock.patch("core.vision.http_json",
                        return_value=HttpResponse(200, {"choices": [{"message": {"content": "a cat on a desk"}}]}, "", {})):
            self.assertEqual(vision.describe_image(str(img)), "a cat on a desk")

    def test_describe_image_none_without_a_vision_model(self):
        from core import vision
        self.assertFalse(vision.available())
        self.assertIsNone(vision.describe_image("whatever.png"))


class UsageAndModelTests(IsolatedCase):
    def test_usage_store_accumulates_and_resets(self):
        from core.usage import UsageStore
        store = UsageStore(self.tmp / "usage.json")
        store.record("groq", 10, 5)
        store.record("groq", 3, 2)
        store.record("gemini", 1, 1)
        data = store.all()
        self.assertEqual((data["groq"]["calls"], data["groq"]["prompt_tokens"], data["groq"]["completion_tokens"]),
                         (2, 13, 7))
        self.assertEqual(data["gemini"]["calls"], 1)
        store.reset()
        self.assertEqual(store.all(), {})

    def test_router_records_usage_of_the_answering_provider(self):
        class Capturing:
            def __init__(self):
                self.records = []

            def record(self, provider, prompt_tokens=0, completion_tokens=0):
                self.records.append((provider, prompt_tokens, completion_tokens))

        provider = FakeProvider("x", answer="hi")
        provider.last_usage = {"prompt": 12, "completion": 4}
        cap = Capturing()
        os.environ["JARVIS_LLM__PROVIDER"] = "x"  # pin so the router uses our fake provider
        router = LLMRouter(load_settings(), providers={"x": provider}, usage=cap)
        self.assertEqual(router.complete("hi"), "hi")
        self.assertEqual(cap.records, [("x", 12, 4)])

    def test_set_model_pins_persists_and_rebuilds(self):
        from core.orchestrator import Jarvis
        from core.skill_loader import SkillRegistry
        from memory.store import MemoryStore
        jarvis = Jarvis(load_settings(), registry=SkillRegistry(self.tmp / "skills"),
                        memory=MemoryStore(self.tmp / "memory"))
        msg = jarvis.set_model("gemini")
        self.assertIn("gemini", msg)
        self.assertEqual(jarvis.llm.order(), ["gemini"])           # pinned live
        self.assertEqual(load_settings().get("llm.provider"), "gemini")  # persisted
        jarvis.set_model("auto")
        self.assertEqual(load_settings().get("llm.provider"), "auto")
        self.assertEqual(jarvis.set_model("nope"), "Unknown model 'nope'. Choose one of: auto, gemini, groq, ollama.")

    def test_environment_key_wins(self):
        keystore.store_key("groq", "stored")
        os.environ["GROQ_API_KEY"] = "from-env"
        self.assertEqual(keystore.get_key("groq"), "from-env")


class RouterTests(IsolatedCase):
    def test_falls_through_unavailable_and_failing_providers(self):
        os.environ["JARVIS_LLM__FALLBACK_ORDER"] = '["a","b","c"]'
        router = LLMRouter(load_settings(), providers={
            "a": FakeProvider("a", available=False),
            "b": FakeProvider("b", error="boom"),
            "c": FakeProvider("c", answer="hello"),
        })
        self.assertEqual(router.complete("hi"), "hello")
        self.assertEqual(router.last_provider, "c")

    def test_pinned_provider_is_the_only_one_tried(self):
        os.environ["JARVIS_LLM__PROVIDER"] = "b"
        router = LLMRouter(load_settings(), providers={"a": FakeProvider("a", answer="x"), "b": FakeProvider("b", error="down")})
        with self.assertRaises(LLMError):
            router.complete("hi")

    def test_groq_retries_rate_limits_then_answers(self):
        os.environ["GROQ_API_KEY"] = "test"
        sleeps = []
        provider = GroqProvider(load_settings(), sleep=sleeps.append)
        responses = [
            HttpResponse(429, {"error": {"message": "slow down"}}, "", {"retry-after": "1"}),
            HttpResponse(429, None, "", {}),
            HttpResponse(200, {"choices": [{"message": {"content": "hi"}}]}, "", {}),
        ]
        with mock.patch("core.llm_router.http_json", side_effect=lambda *a, **k: responses.pop(0)):
            self.assertEqual(provider.chat([{"role": "user", "content": "x"}], 0.1, 10), "hi")
        self.assertEqual(sleeps, [1.0, 4.0])

    def test_groq_gives_up_after_four_retries_so_fallback_can_run(self):
        os.environ["GROQ_API_KEY"] = "test"
        sleeps = []
        provider = GroqProvider(load_settings(), sleep=sleeps.append)
        with mock.patch("core.llm_router.http_json", return_value=HttpResponse(429, None, "", {})):
            with self.assertRaises(ProviderUnavailable):
                provider.chat([{"role": "user", "content": "x"}], 0.1, 10)
        self.assertEqual(len(sleeps), 4)


class OllamaStreamingTests(IsolatedCase):
    def test_streams_reply_and_drops_think_for_models_without_it(self):
        provider = OllamaProvider(load_settings())
        sent, events = [], []

        def fake_urlopen(request, timeout=None):
            body = json.loads(request.data)
            sent.append(body)
            if "think" in body:
                error = b'{"error": "\\"qwen2.5-coder:1.5b\\" does not support thinking"}'
                raise urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, io.BytesIO(error))
            return io.BytesIO(b'{"message": {"content": "Hel"}, "done": false}\n'
                              b'{"message": {"content": "lo"}, "done": false}\n{"done": true}\n')

        with mock.patch("core.llm_router.urllib.request.urlopen", side_effect=fake_urlopen), \
                mock.patch("core.llm_router.http_json", return_value=HttpResponse(200, {"models": []}, "", {})):
            text = provider.chat([{"role": "user", "content": "hi"}], 0.1, 50,
                                 json_schema={"type": "object"}, progress=events.append)

        self.assertEqual(text, "Hello")
        self.assertEqual([("think" in body) for body in sent], [True, False])
        self.assertEqual(sent[1]["format"], {"type": "object"})
        self.assertEqual(sent[1]["keep_alive"], "3m")
        self.assertTrue(sent[1]["stream"])
        self.assertTrue(any("reading the request" in e for e in events))

    def test_mid_stream_error_is_reported(self):
        provider = OllamaProvider(load_settings())
        with mock.patch("core.llm_router.urllib.request.urlopen",
                        return_value=io.BytesIO(b'{"error": "model runner crashed"}\n')), \
                mock.patch("core.llm_router.http_json", return_value=HttpResponse(200, {"models": []}, "", {})):
            with self.assertRaisesRegex(LLMError, "runner crashed"):
                provider.chat([{"role": "user", "content": "hi"}], 0.1, 50)


if __name__ == "__main__":
    unittest.main()


class RoleTests(IsolatedCase):
    """Different work wants a different brain: talking fast, drafting code strong, remembering cheap."""

    def router(self, **overrides):
        from core.config import load_settings
        from core.llm_router import LLMRouter

        settings = load_settings()
        for key, value in overrides.items():
            node = settings.data
            parts = key.split(".")
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value
        return LLMRouter(settings)

    def test_a_role_with_its_own_order_uses_it(self):
        router = self.router(**{"llm.fallback_order": ["groq", "ollama"],
                                "llm.roles": {"coder": ["ollama", "groq"]}})
        self.assertEqual(router.order(), ["groq", "ollama"])
        self.assertEqual(router.order("coder"), ["ollama", "groq"])

    def test_a_role_with_no_order_of_its_own_falls_back(self):
        router = self.router(**{"llm.fallback_order": ["groq", "gemini"], "llm.roles": {"chat": []}})
        self.assertEqual(router.order("chat"), ["groq", "gemini"])

    def test_a_role_nobody_configured_still_works(self):
        """A new call site naming a role is not allowed to break because the config predates it."""
        router = self.router(**{"llm.fallback_order": ["groq"], "llm.roles": {}})
        self.assertEqual(router.order("translator"), ["groq"])

    def test_pinning_a_model_beats_every_role(self):
        """Pinning exists precisely to override the cleverness."""
        router = self.router(**{"llm.provider": "gemini", "llm.roles": {"coder": ["ollama"]}})
        self.assertEqual(router.order("coder"), ["gemini"])
        self.assertEqual(router.order(), ["gemini"])

    def test_the_role_decides_which_provider_is_actually_called(self):
        called = []

        class Provider:
            def __init__(self, name):
                self.name = name
                self.model = name
                self.last_usage = {}

            def available(self):
                return True, ""

            def chat(self, messages, temperature, max_tokens, json_schema=None, progress=None):
                called.append(self.name)
                return "answered by " + self.name

        from core.config import load_settings
        from core.llm_router import LLMRouter

        settings = load_settings()
        settings.data["llm"]["provider"] = "auto"
        settings.data["llm"]["fallback_order"] = ["groq", "gemini"]
        settings.data["llm"]["roles"] = {"coder": ["gemini", "groq"]}
        router = LLMRouter(settings, providers={"groq": Provider("groq"), "gemini": Provider("gemini")})
        self.assertEqual(router.complete("hello"), "answered by groq")
        self.assertEqual(router.complete("write code", role="coder"), "answered by gemini")
        self.assertEqual(called, ["groq", "gemini"])

    def test_roles_reports_what_each_one_resolves_to(self):
        router = self.router(**{"llm.fallback_order": ["groq"], "llm.roles": {"coder": ["ollama"], "chat": []}})
        self.assertEqual(router.roles(), {"coder": ["ollama"], "chat": ["groq"]})

    def test_the_forge_asks_for_the_coder_and_conversation_asks_for_chat(self):
        """The wiring, not just the ability: a role nothing passes is a role nothing uses."""
        import inspect

        from core import understand
        from evolution_engine import drafter

        self.assertIn('role="coder"', inspect.getsource(drafter.draft_skill))
        self.assertIn('role="chat"', inspect.getsource(understand.understand))
