import json
from types import SimpleNamespace

import pytest

from ai36_pdf.llm_batch import run_llm_batches
from ai36_pdf.llm_suggestions import build_evidence_records
from ai36_pdf.validation import validate_payload


def document(pages=4, blocks=2, width=400):
    return {"document": {"sha256": "a" * 64}, "pages": [
        {"page": p, "native_text": {"status": "usable", "blocks": [
            {"text": f"{p}:{b} " + "я" * width} for b in range(blocks)]}}
        for p in range(1, pages + 1)]}


class Client:
    def __init__(self, fail=None, bad=False, base_url="https://example.invalid"):
        self.config = SimpleNamespace(base_url=base_url)
        self.calls = []
        self.fail = fail
        self.bad = bad

    def complete_json(self, messages):
        self.calls.append(messages)
        if len(self.calls) == self.fail:
            raise RuntimeError("SECRET SOURCE")
        evidence = json.loads(messages[1]["content"])["evidence"]
        return {"suggestions": [dict(kind="candidate", field_key=None,
            raw_value=e["text"], unit=None, rationale="Source", uncertainty="low",
            evidence_refs=["unknown" if self.bad else e["evidence_id"]]) for e in evidence],
            "unresolved_questions": [{"question": "Review?", "evidence_refs": []}] * 2}


def test_prompt_includes_supported_project_text_fields(tmp_path):
    client=Client()
    run_llm_batches(document(pages=1),client,model='test',checkpoint_dir=tmp_path)
    assert 'project.department' in client.calls[0][0]['content']
    assert 'project.supply_chain' in client.calls[0][0]['content']


def test_checkpoint_captures_provider_response_identity(tmp_path):
    client=Client()
    client.last_response_metadata={'request_id':'gen-real','response_model':'actual'}
    run_llm_batches(document(pages=1),client,model='test',checkpoint_dir=tmp_path)
    data=json.loads(next(tmp_path.glob('*.json')).read_text())
    assert data['provider_response']['request_id']=='gen-real'


def test_full_coverage_and_resume(tmp_path):
    doc = document()
    client = Client()
    result = run_llm_batches(doc, client, model="test", checkpoint_dir=tmp_path, max_request_bytes=6500)
    sent = [r for call in client.calls for r in json.loads(call[1]["content"])["evidence"]]
    assert sent == build_evidence_records(doc)
    assert len(client.calls) > 1
    assert len(result["unresolved_questions"]) == 1
    assert not validate_payload("llm_suggestions", result)
    assert run_llm_batches(doc, client, model="test", checkpoint_dir=tmp_path, max_request_bytes=6500) == result
    assert len(client.calls) == len(list(tmp_path.glob("*.json")))


def test_failure_resumes_only_successful_batches(tmp_path):
    client = Client(fail=2)
    with pytest.raises(ValueError) as error:
        run_llm_batches(document(), client, model="test", checkpoint_dir=tmp_path, max_request_bytes=6500)
    assert "SECRET" not in str(error.value)
    assert error.value.__cause__ is None
    assert len(client.calls) == 2
    assert len(list(tmp_path.glob("*.json"))) == 1
    resumed = Client()
    result = run_llm_batches(document(), resumed, model="test", checkpoint_dir=tmp_path, max_request_bytes=6500)
    assert len(resumed.calls) == 3
    assert len(result["suggestions"]) == 8


@pytest.mark.parametrize("change", ["model", "endpoint", "text", "source", "prompt"])
def test_config_invalidates(tmp_path, monkeypatch, change):
    import ai36_pdf.llm_batch as module
    doc = document(pages=1)
    run_llm_batches(doc, Client(), model="test", checkpoint_dir=tmp_path)
    model, client = "test", Client()
    if change == "model":
        model = "other"
    elif change == "endpoint":
        client.config.base_url = "https://other.invalid"
    elif change == "text":
        doc["pages"][0]["native_text"]["blocks"][0]["text"] += "new"
    elif change == "source":
        doc["document"]["sha256"] = "b" * 64
    else:
        monkeypatch.setattr(module, "PROMPT_VERSION", "changed")
    run_llm_batches(doc, client, model=model, checkpoint_dir=tmp_path)
    assert len(client.calls) == 1


@pytest.mark.parametrize("change", ["response", "request", "digest", "invalid_json"])
def test_tampering_rejected(tmp_path, change):
    doc = document(pages=1)
    run_llm_batches(doc, Client(), model="test", checkpoint_dir=tmp_path)
    path = next(tmp_path.glob("*.json"))
    data = json.loads(path.read_text())
    if change == "response":
        data["response"]["suggestions"] = []
    elif change == "request":
        data["request"]["source_document_sha256"] = "b" * 64
    elif change == "digest":
        data["sha256"] = "0" * 64
    path.write_text("broken" if change == "invalid_json" else json.dumps(data))
    client = Client()
    with pytest.raises(ValueError):
        run_llm_batches(doc, client, model="test", checkpoint_dir=tmp_path)
    assert not client.calls


def test_bad_refs_are_not_checkpointed(tmp_path):
    client = Client(bad=True)
    with pytest.raises(ValueError):
        run_llm_batches(document(), client, model="test", checkpoint_dir=tmp_path)
    assert len(client.calls) == 1
    assert not list(tmp_path.glob("*.json"))


def test_oversized_later_record_rejects_before_calls(tmp_path):
    doc = document()
    doc["pages"][-1]["native_text"]["blocks"][-1]["text"] = "я" * 5000
    client = Client()
    with pytest.raises(ValueError):
        run_llm_batches(doc, client, model="test", checkpoint_dir=tmp_path, max_request_bytes=6500)
    assert not client.calls


def test_pages_preserved_and_exact_request_bound(tmp_path):
    client = Client()
    doc = document()
    run_llm_batches(doc, client, model="test", checkpoint_dir=tmp_path, max_request_bytes=6500)
    for call in client.calls:
        evidence = json.loads(call[1]["content"])["evidence"]
        assert len(evidence) == 2
        assert len({e["page"] for e in evidence}) == 1
        assert len(json.dumps({"model": "test", "messages": call,
            "response_format": {"type": "json_object"}, "stream": False}, ensure_ascii=False).encode()) <= 6500


def test_large_page_splits_without_loss(tmp_path):
    doc = document(pages=1, blocks=8)
    client = Client()
    run_llm_batches(doc, client, model="test", checkpoint_dir=tmp_path, max_request_bytes=6500)
    assert len(client.calls) > 1
    assert [e for c in client.calls for e in json.loads(c[1]["content"])["evidence"]] == build_evidence_records(doc)
