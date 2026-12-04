"""Exercise the packaged reader and HTTP request together without a network."""
import base64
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


@pytest.mark.parametrize('field', ['tool', 'document'])
def test_invalid_action_type_does_not_abort_loop(tmp_path, field):
    source = tmp_path / 'source.pdf'
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.save(source)
    reader = Reader({'target': source}, tmp_path / 'observations')
    invalid = {'tool': 'text', 'document': 'target', 'page': 1, field: []}
    valid = {'tool': 'text', 'document': 'target', 'page': 1}

    class Client:
        def complete_json(self, messages):
            payload = json.loads(messages[1]['content'][0]['text'])
            actions = [] if payload['observations'] else [invalid, valid]
            return {'status': 'continue' if actions else 'done', 'actions': actions,
                    'registry': {'objects': [], 'facts': [], 'relations': []}, 'questions': []}

    output = tmp_path / 'run'
    result = run_pilot(reader, Client(), {}, output, max_calls=2)
    assert result['stop_reason'] == 'completed'
    assert [o['tool'] for o in reader.observations] == ['text']
    checkpoint = json.loads((output / 'checkpoint_001.json').read_text())
    assert checkpoint['feedback'] == [{'action': invalid, 'error': 'ValueError'}]


def test_crop_bytes_reach_transport_and_invalid_reply_is_rejected(tmp_path):
    source = tmp_path / 'source.pdf'
    with pymupdf.open() as pdf:
        pdf.new_page(width=200, height=100).insert_text((20, 20), 'SOURCE')
        pdf.save(source)
    original_hash = digest(source)
    reader = Reader({'target': source}, tmp_path / 'observations')
    crop = reader.execute({'tool': 'image', 'document': 'target', 'page': 1,
                           'region': [0, 0, .5, .5]})
    assert crop['source']['bbox_pt'] == [0, 0, 100, 50]
    assert crop['source']['document_sha256'] == original_hash
    image = Path(crop['image_path']).read_bytes()
    config = OpenRouterConfig('test-key', 'fixture-model', 'https://example.invalid', 10)
    calls = []

    def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        assert body['model'] == 'fixture-model'
        assert body['response_format']['json_schema']['strict'] is True
        url = body['messages'][0]['content'][0]['image_url']['url']
        assert url.startswith('data:image/png;base64,')
        assert base64.b64decode(url.split(',', 1)[1], validate=True) == image
        return httpx.Response(200, json={'id': 'bad-json', 'choices': [
            {'finish_reason': 'stop', 'message': {'content': '{'}}]})

    client = PilotClient(config, transport=httpx.MockTransport(respond))
    messages = [{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {
        'url': 'data:image/png;base64,' + base64.b64encode(image).decode('ascii')}}]}]
    with pytest.raises(json.JSONDecodeError):
        client.complete_json(messages)
    assert len(calls) == 1
    assert client.last_response_metadata['request_id'] == 'bad-json'
    assert digest(source) == original_hash
