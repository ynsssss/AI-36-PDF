"""OpenRouter-only integration for the project route.

The tests drive the real ``run --project`` CLI and the real
``OpenRouterClient``. Only the HTTP transport is replaced, so request bodies,
checkpoints, consent, provider audit and offline replay are exercised without
any network call or credential.
"""

from __future__ import annotations

import io
import json
import socket
from pathlib import Path

import pytest

from ai36_pdf.cli import main

# Import PyMuPDF before pytest captures stdout; PyMuPDF caches the stream and
# later unrelated tests must not write warnings into a closed capture file.
fitz = pytest.importorskip("pymupdf")

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "artifacts" / "templates"
V11_TEMPLATE = TEMPLATES / "canonical_blank.v11.xlsx"
V11_PROFILE = TEMPLATES / "canonical_template_profile.v11.json"
MODEL = "vendor/project-test-model"
BASE_URL = "https://openrouter.ai/api/v1"
KEY = "test-only-key"


def _write_pdf(path):
    fitz = pytest.importorskip("pymupdf")
    document = fitz.open()
    page = document.new_page(width=1200, height=260)
    page.insert_font(fontname="FixtureUnicode", fontbuffer=fitz.Font("helv").buffer)
    page.insert_text((30, 60),
                     "Строительство ВЛ 0,4 кВ Л.1 КТП-100 проводом марки СИП-4 2х16; "
                     "длина трассы 120 м", fontname="FixtureUnicode", fontsize=9)
    document.save(path)
    document.close()
    return path


def _args(pdf, output):
    return [
        "run", "--project", "--pdf", str(pdf), "--profile", str(V11_PROFILE),
        "--template", str(V11_TEMPLATE), "--output", str(output), "--pdf-only",
    ]


def _configure(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    monkeypatch.setenv("OPENROUTER_MODEL", MODEL)
    monkeypatch.setenv("OPENROUTER_BASE_URL", BASE_URL)
    monkeypatch.setenv("OPENROUTER_TIMEOUT_SECONDS", "7")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")


def _transport(calls, *, fail_first=False):
    def transport(request, *, timeout):
        calls.append({"request": request, "timeout": timeout})
        if fail_first and len(calls) == 1:
            raise OSError("simulated provider connection failure")
        envelope = {
            "id": f"gen-{len(calls)}",
            "model": "served/project-model",
            "provider": "upstream-project",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                      "total_tokens": 15, "cost": 0.001},
            "choices": [{"message": {"content": json.dumps({"items": []})}}],
        }
        return io.BytesIO(json.dumps(envelope).encode("utf-8"))
    return transport


def _report(output):
    return json.loads((output / "project_report.json").read_text("utf-8"))


def _last_json(text):
    for line in reversed([line.strip() for line in text.splitlines() if line.strip()]):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return None


def test_project_live_mode_rejects_any_other_provider_and_needs_consent(tmp_path):
    from ai36_pdf.cli import build_parser
    from ai36_pdf.pipeline import PipelineError
    from ai36_pdf.project_run import run_project

    parser = build_parser()
    base = _args(tmp_path / "in.pdf", tmp_path / "run")
    live = parser.parse_args(base + ["--allow-external-llm", "--llm-provider", "openrouter"])
    live.llm_provider = "other-provider"
    with pytest.raises(PipelineError, match="openrouter"):
        run_project(live)
    offline = parser.parse_args(base + ["--without-llm"])
    offline.llm_provider = "openrouter"
    with pytest.raises(PipelineError, match="allow-external-llm"):
        run_project(offline)


def test_real_cli_posts_consented_openrouter_requests_and_audits_identity(tmp_path, capsys, monkeypatch):
    _configure(monkeypatch)
    calls = []
    monkeypatch.setattr("ai36_pdf.openrouter.urlopen", _transport(calls))
    pdf, output = _write_pdf(tmp_path / "project.pdf"), tmp_path / "run"

    code = main(_args(pdf, output) + [
        "--allow-external-llm", "--llm-provider", "openrouter",
        "--no-numeric-check", "--no-review-workbook",
    ])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    payload = _last_json(captured.out)
    assert payload and payload["processing_status"] == "completed", payload

    assert calls, "the consented live run made no provider request"
    for call in calls:
        request = call["request"]
        body = json.loads(request.data.decode("utf-8"))
        assert request.full_url == BASE_URL + "/chat/completions"
        assert request.get_header("Authorization") == f"Bearer {KEY}"
        assert body["model"] == MODEL
        assert body["response_format"] == {"type": "json_object"}
        assert body["stream"] is False
        assert call["timeout"] == 7

    report = _report(output)
    assert report["llm"] == {"provider": "openrouter", "model": MODEL, "endpoint": BASE_URL}
    assert report["model_batches"]
    assert all(row["status"] == "validated" for row in report["model_batches"])
    assert all(row["provider_mode"] == "live" for row in report["model_batches"])
    assert all(row["provider_response"]["response_model"] == "served/project-model"
               for row in report["model_batches"])

    checkpoints = sorted(path for path in output.glob("batch-*.json")
                         if not path.name.endswith(".attempt.json"))
    assert checkpoints, "no resumable model checkpoints were published"
    for path in checkpoints:
        checkpoint = json.loads(path.read_text("utf-8"))
        assert checkpoint["provider"] == "openrouter"
        assert checkpoint["model"] == MODEL
        assert checkpoint["endpoint"] == BASE_URL
        assert len(checkpoint["request_sha256"]) == 64
        assert KEY not in path.read_text("utf-8")


def test_replay_reads_saved_openrouter_answers_without_contacting_provider(tmp_path, capsys, monkeypatch):
    _configure(monkeypatch)
    calls = []
    monkeypatch.setattr("ai36_pdf.openrouter.urlopen", _transport(calls))
    pdf, first = _write_pdf(tmp_path / "project.pdf"), tmp_path / "run"
    code = main(_args(pdf, first) + [
        "--allow-external-llm", "--llm-provider", "openrouter",
        "--no-numeric-check", "--no-review-workbook",
    ])
    assert code == 0, capsys.readouterr().err
    original = _report(first)
    made = len(calls)

    def deny_network(socket_object, address, *args, **kwargs):
        raise AssertionError(f"offline replay contacted the network: {address}")

    monkeypatch.setattr(socket.socket, "connect", deny_network)
    second = tmp_path / "replay"
    code = main(_args(pdf, second) + [
        "--replay-llm", "--project-replay-from", str(first),
        "--no-numeric-check", "--no-review-workbook",
    ])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert len(calls) == made, "offline replay repeated a paid provider request"

    replayed = _report(second)
    assert replayed["llm"] == original["llm"]
    assert all(row["status"] == "validated" for row in replayed["model_batches"])
    assert replayed["model_batches"] == original["model_batches"]
    assert not list(second.glob("batch-*.attempt.json")), \
        "replay started a new provider attempt instead of using saved answers"


def test_ambiguous_provider_failure_is_not_retried_on_resume(tmp_path, capsys, monkeypatch):
    _configure(monkeypatch)
    calls = []
    monkeypatch.setattr("ai36_pdf.openrouter.urlopen", _transport(calls, fail_first=True))
    pdf, output = _write_pdf(tmp_path / "project.pdf"), tmp_path / "run"
    code = main(_args(pdf, output) + [
        "--allow-external-llm", "--llm-provider", "openrouter",
        "--no-numeric-check", "--no-review-workbook",
    ])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    report = _report(output)
    assert report["processing_status"] == "partial", report
    assert calls, "the first attempt was never made"
    attempted = len(calls)
    assert list(output.glob("batch-*.attempt.json")), "no ambiguous-attempt marker was saved"

    # A healthy transport is installed, but resume must not spend again on the
    # request whose outcome is unknown.
    monkeypatch.setattr("ai36_pdf.openrouter.urlopen", _transport(calls))
    code = main(_args(pdf, output) + [
        "--allow-external-llm", "--llm-provider", "openrouter", "--resume",
        "--no-numeric-check", "--no-review-workbook",
    ])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert len(calls) == attempted, "resume repeated a request with an unknown outcome"
    resumed = _report(output)
    assert resumed["processing_status"] == "partial"
    assert resumed["unfinished_stages"]
