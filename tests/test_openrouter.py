import json
import os
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request
from unittest.mock import patch

from ai36_pdf.openrouter import (
    OpenRouterClient,
    OpenRouterConfig,
    OpenRouterError,
    _MAX_REQUEST_BYTES,
    _MAX_RESPONSE_BYTES,
    _NoRedirectHandler,
    load_local_env,
)


class OpenRouterConfigTests(unittest.TestCase):
    def test_environment_overrides_defaults(self):
        with patch.dict(os.environ, {
            "OPENROUTER_API_KEY": "test-only-key",
            "OPENROUTER_MODEL": "z-ai/glm-5.3-flash",
            "OPENROUTER_BASE_URL": "https://openrouter.ai/api/v1",
            "OPENROUTER_TIMEOUT_SECONDS": "23",
        }, clear=True):
            config = OpenRouterConfig.from_env()
        self.assertEqual(config.model, "z-ai/glm-5.3-flash")
        self.assertEqual(config.base_url, "https://openrouter.ai/api/v1")
        self.assertEqual(config.timeout_seconds, 23)
        self.assertEqual(config.api_key, "test-only-key")

    def test_default_model_url_and_timeout(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-only-key"}, clear=True):
            config = OpenRouterConfig.from_env()
        self.assertEqual(config.model, "z-ai/glm-5.3-flash")
        self.assertEqual(config.base_url, "https://openrouter.ai/api/v1")
        self.assertEqual(config.timeout_seconds, 60)

    def test_secret_is_not_in_config_repr(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-only-key"}, clear=True):
            config = OpenRouterConfig.from_env()
        self.assertNotIn("test-only-key", repr(config))

    def test_non_finite_timeout_is_rejected(self):
        with patch.dict(os.environ, {
            "OPENROUTER_API_KEY": "test-only-key",
            "OPENROUTER_TIMEOUT_SECONDS": "nan",
        }, clear=True):
            with self.assertRaisesRegex(ValueError, "TIMEOUT_SECONDS"):
                OpenRouterConfig.from_env()

    def test_missing_key_is_rejected(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "OPENROUTER_API_KEY"):
                OpenRouterConfig.from_env()

    def test_api_key_with_header_control_characters_is_rejected_without_echo(self):
        bad_key = "test-only-key\r\nX-Injected: value"
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": bad_key}, clear=True):
            with self.assertRaisesRegex(ValueError, "header characters") as caught:
                OpenRouterConfig.from_env()
        self.assertNotIn("test-only-key", str(caught.exception))

    def test_dotenv_does_not_override_process_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("OPENROUTER_MODEL=file-model\n", encoding="utf-8")
            with patch.dict(os.environ, {"OPENROUTER_MODEL": "process-model"}, clear=True):
                load_local_env(env_file)
                self.assertEqual(os.environ["OPENROUTER_MODEL"], "process-model")


class OpenRouterTransportTests(unittest.TestCase):
    def setUp(self):
        self.config = OpenRouterConfig(
            "test-only-key", "z-ai/glm-5.3-flash",
            "https://openrouter.ai/api/v1", 23,
        )

    def test_client_posts_to_openrouter_with_configured_model(self):
        response = {
            "choices": [{"message": {"content":
                '{"suggestions":[],"unresolved_questions":[]}'}}]
        }
        with patch("ai36_pdf.openrouter.urlopen") as urlopen_mock:
            urlopen_mock.return_value.__enter__.return_value.read.return_value = (
                json.dumps(response).encode("utf-8")
            )
            OpenRouterClient(self.config).complete_json(
                [{"role": "user", "content": "{}"}]
            )
        request = urlopen_mock.call_args.args[0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request.full_url,
                         "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-only-key")
        self.assertEqual(body["model"], "z-ai/glm-5.3-flash")
        self.assertFalse(body["stream"])
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(urlopen_mock.call_args.kwargs["timeout"], 23)

    def test_redirect_is_rejected_before_authorization_can_be_forwarded(self):
        request = Request(
            "https://openrouter.ai/api/v1/chat/completions", data=b"{}",
            headers={"Authorization": "Bearer test-only-key"}, method="POST",
        )
        redirected = _NoRedirectHandler().redirect_request(
            request, None, 302, "Found", {}, "https://attacker.invalid/",
        )
        self.assertIsNone(redirected)

    def test_oversized_request_is_rejected_without_transport(self):
        with patch("ai36_pdf.openrouter.urlopen") as urlopen_mock:
            with self.assertRaisesRegex(OpenRouterError, "request exceeds"):
                OpenRouterClient(self.config).complete_json([
                    {"role": "user", "content": "x" * _MAX_REQUEST_BYTES},
                ])
        urlopen_mock.assert_not_called()

    def test_oversized_response_is_rejected_without_echoing_body(self):
        with patch("ai36_pdf.openrouter.urlopen") as urlopen_mock:
            urlopen_mock.return_value.__enter__.return_value.read.return_value = (
                b"x" * (_MAX_RESPONSE_BYTES + 1)
            )
            with self.assertRaisesRegex(OpenRouterError, "response exceeds") as caught:
                OpenRouterClient(self.config).complete_json([])
        self.assertNotIn("x" * 100, str(caught.exception))

    def test_http_error_does_not_echo_provider_reason_or_key(self):
        provider_error = HTTPError(
            "https://openrouter.ai/api/v1/chat/completions", 403,
            "test-only-key", Message(), None,
        )
        with patch("ai36_pdf.openrouter.urlopen", side_effect=provider_error) as urlopen_mock:
            with self.assertRaisesRegex(OpenRouterError, "HTTP status 403") as caught:
                OpenRouterClient(self.config).complete_json([])
        self.assertNotIn("test-only-key", str(caught.exception))
        urlopen_mock.assert_called_once()

    def test_invalid_provider_json_is_not_echoed(self):
        secret_diagnostic = "upstream private diagnostic"
        with patch("ai36_pdf.openrouter.urlopen") as urlopen_mock:
            urlopen_mock.return_value.__enter__.return_value.read.return_value = (
                secret_diagnostic.encode("utf-8")
            )
            with self.assertRaisesRegex(OpenRouterError, "invalid JSON") as caught:
                OpenRouterClient(self.config).complete_json([])
        self.assertNotIn(secret_diagnostic, str(caught.exception))

    def test_missing_completion_json_is_rejected(self):
        response = {"choices": []}
        with patch("ai36_pdf.openrouter.urlopen") as urlopen_mock:
            urlopen_mock.return_value.__enter__.return_value.read.return_value = (
                json.dumps(response).encode("utf-8")
            )
            with self.assertRaisesRegex(OpenRouterError, "did not contain a JSON object"):
                OpenRouterClient(self.config).complete_json([])
