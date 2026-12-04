"""Offline regression for PNG delivery through the real research loop."""
import base64
import hashlib
import json
from pathlib import Path

import pytest

pytest.importorskip('httpx')
pytest.importorskip('spikes.agentic_research_loop')

import httpx
import pymupdf

from ai36_pdf.openrouter import OpenRouterConfig
from ai36_pdf.research_tools import Reader, digest
from ai36_pdf.research_transport import PilotClient
from spikes.agentic_research_loop import run_pilot

CONTINUE_WITH_IMAGE = json.dumps({
    'status': 'continue',
    'actions': [{'tool': 'image', 'document': 'target', 'page': 1,
                 'region': [0, 0, 0.5, 0.5]}],
    'registry': {'objects': [], 'facts': [], 'relations': []},
    'questions': []}, ensure_ascii=False)

DONE = json.dumps({
    'status': 'done', 'actions': [],
    'registry': {'objects': [], 'facts': [], 'relations': []},
    'questions': []}, ensure_ascii=False)


def provider_response(content):
    return httpx.Response(200, json={
        'id': 'mocked-turn', 'model': 'fixture-model', 'provider': 'mock',
        'usage': {'prompt_tokens': 111, 'completion_tokens': 7},
        'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]})


def build_pipeline(tmp_path):
    source = tmp_path / 'source.pdf'
    with pymupdf.open() as pdf:
        pdf.new_page(width=200, height=100).insert_text((20, 20), 'SOURCE')
        pdf.save(source)
    reader = Reader({'target': source}, tmp_path / 'observations')
    config = OpenRouterConfig('test-key', 'fixture-model', 'https://example.invalid', 10)
    return source, reader, config


def verify_delivered_png(body, reader):
    """Assert the follow-up request carries the exact Reader crop as a data URL."""
    content = body['messages'][-1]['content']
    assert isinstance(content, list)
    images = [part for part in content if part.get('type') == 'image_url']
    assert len(images) == 1, f'expected exactly one image part, got {len(images)}'
    observation = reader.observations[-1]
    expected = Path(observation['image_path']).read_bytes()
    assert expected[:8] == b'\x89PNG\r\n\x1a\n', 'Reader crop is not a PNG'
    url = images[0]['image_url']['url']
    assert url.startswith('data:image/png;base64,')
    delivered = base64.b64decode(url.split(',', 1)[1], validate=True)
    assert delivered == expected, 'delivered bytes differ from the Reader crop'
    assert hashlib.sha256(delivered).hexdigest() == observation['image_sha256']
    assert content[-2] == {'type': 'text',
                           'text': 'Image ' + observation['observation_id']}
    payload = json.loads(content[0]['text'])
    entry = next(item for item in payload['observations']
                 if item['observation_id'] == observation['observation_id'])
    assert entry['image_sha256'] == observation['image_sha256']


def run_loop(tmp_path, reader, config, second_reply):
    captured = []
    problems = []

    def handler(request):
        body = json.loads(request.content)
        captured.append({'url': str(request.url), 'headers': dict(request.headers),
                         'body': body})
        if len(captured) == 1:
            return provider_response(CONTINUE_WITH_IMAGE)
        try:  # run_pilot swallows handler exceptions, so collect and re-raise later
            verify_delivered_png(body, reader)
        except Exception as error:
            problems.append(error)
        return provider_response(second_reply)

    client = PilotClient(config, transport=httpx.MockTransport(handler))
    result = run_pilot(reader, client, {'task': 'offline PNG delivery regression'},
                       tmp_path / 'run', max_calls=3)
    assert not problems, problems
    return captured, result


def test_loop_delivers_real_reader_png_and_completes(tmp_path):
    source, reader, config = build_pipeline(tmp_path)
    original = digest(source)
    captured, result = run_loop(tmp_path, reader, config, DONE)

    assert len(captured) == 2
    first, second = captured[0]['body'], captured[1]['body']
    assert captured[0]['url'] == 'https://example.invalid/chat/completions'
    assert captured[0]['headers']['authorization'] == 'Bearer test-key'
    assert first['model'] == 'fixture-model'
    assert first['stream'] is False
    assert first['response_format']['json_schema']['strict'] is True
    assert not [part for part in first['messages'][-1]['content']
                if part.get('type') == 'image_url']
    assert [part for part in second['messages'][-1]['content']
            if part.get('type') == 'image_url']
    assert result['stop_reason'] == 'completed'
    assert result['calls'] == 2
    assert result['registry'] == {'objects': [], 'facts': [], 'relations': []}
    assert result['questions'] == []
    assert result['prepared_external_images'] == 1
    assert reader.image_count == 1
    assert digest(source) == original


def test_malformed_reply_after_delivery_does_not_complete(tmp_path):
    source, reader, config = build_pipeline(tmp_path)
    captured, result = run_loop(tmp_path, reader, config, '{')

    assert len(captured) == 2
    assert [part for part in captured[1]['body']['messages'][-1]['content']
            if part.get('type') == 'image_url']
    assert result['stop_reason'] == 'technical_failure'
    assert result['failure_type'] == 'JSONDecodeError'
    assert result['calls'] == 2
    assert result['prepared_external_images'] == 1
    assert result['stop_reason'] != 'completed'
