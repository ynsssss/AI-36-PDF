"""Offline round trip of raw PDF vector evidence through the pilot."""
import json

import pytest

pytest.importorskip('spikes.agentic_document_research_pilot')
pytest.importorskip('spikes.agentic_research_loop')

import pymupdf
from jsonschema import validate

from spikes.agentic_document_research_pilot import Reader, delta_research_schema
from spikes.agentic_research_loop import run_pilot


def test_model_can_request_vector_paths_and_receive_source_coordinates(tmp_path):
    source = tmp_path / 'source.pdf'
    with pymupdf.open() as doc:
        page = doc.new_page(width=200, height=200)
        shape = page.new_shape()
        shape.draw_polyline([(20, 70), (55, 70), (80, 25)])
        shape.finish(closePath=False)
        shape.commit()
        page.draw_line((125, 125), (175, 175))
        doc.save(source)
    reader = Reader({'target': source}, tmp_path / 'observations')
    action = {'tool': 'vectors', 'document': 'target', 'page': 1, 'region': [0, 0, .5, .5]}

    class Client:
        def complete_json(self, messages):
            payload = json.loads(messages[1]['content'][0]['text'])
            revision = payload['revision']
            if revision:
                observation = payload['observations'][-1]
                assert observation['tool'] == 'vectors'
                assert observation['source']['bbox_pt'] == [0, 0, 100, 100]
                assert observation['paths'] == [{'seqno': 0, 'lines': [
                    [[20, 70], [55, 70]], [[55, 70], [80, 25]]]}]
            response = {'status': 'needs_source' if revision else 'continue',
                        'actions': [] if revision else [action], 'questions': [],
                        'delta': {'base_revision': revision, 'objects': [], 'facts': [], 'relations': []}}
            validate(response, delta_research_schema())
            return response

    result = run_pilot(reader, Client(), {}, tmp_path / 'run', max_calls=2, delta_mode=True)
    assert result['stop_reason'] == 'requires_source_or_decision'
    assert result['calls'] == 2
    assert result['prepared_external_images'] == 0
