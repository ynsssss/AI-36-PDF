"""Stage-2 Reader hardening: OCR crop integrity at recall, bounded saved text/map.

Offline contract tests only: synthetic PDFs, fixture OCR, fake delta clients.
No network, no real tesseract, no Excel/export authority involved.
"""
import json
import os
from pathlib import Path

import pymupdf
import pytest

from ai36_pdf.research_tools import Reader, digest


class OCRFixture:
    def __init__(self):
        self.calls = 0

    def recognize(self, path, *, page, config):
        self.calls += 1
        return [{'text': 'OCR observation', 'bbox_px': [0, 0, 10, 10], 'score': 0.9}]


def _write_pdf(path, pages):
    with pymupdf.open() as doc:
        for text, width, height in pages:
            page = doc.new_page(width=width, height=height)
            if text:
                page.insert_text((30, 40), text)
        doc.save(path)
    return path


def _reader(tmp_path, source, **kwargs):
    return Reader({'target': source}, tmp_path / 'observations', **kwargs)


def _big_text_pdf(path):
    """One tall page with ~18k chars across 300 native blocks (no block-list cap hit)."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=800, height=6500)
        page.insert_text((30, 20), 'SOURCE MARK ' + 'X' * 48)
        for i in range(1, 300):
            page.insert_text((30, 20 + 20 * i), f'LINE {i:03d} ' + 'X' * 50)
        doc.save(path)
    return path


def _many_blocks_pdf(path):
    """450 native blocks with small texts: exercises only the block-list axis."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=800, height=20000)
        for i in range(450):
            page.insert_text((30, 30 + 40 * i), f'BLOCK {i:03d} ' + 'Y' * 20)
        doc.save(path)
    return path


def _irreducible_text_pdf(path):
    """350 blocks x 1400 chars: even a char-capped text stays over any sane saved budget."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=14400, height=9000)
        for i in range(350):
            page.insert_text((30, 40 + 25 * i), 'W' * 1400)
        doc.save(path)
    return path


def _many_pages_pdf(path, *, pages=250, toc_title='SECTION'):
    with pymupdf.open() as doc:
        for _ in range(pages):
            doc.new_page()
        doc.set_toc([[1, f'{toc_title} {i}', i + 1] for i in range(pages)])
        doc.save(path)
    return path


def test_recall_of_ocr_rejects_removed_or_swapped_local_crop(tmp_path):
    source = _write_pdf(tmp_path / 'source.pdf', [('SOURCE 71', 595, 842)])
    reader = _reader(tmp_path, source, ocr=OCRFixture())
    reading = reader.execute({'tool': 'ocr', 'document': 'target', 'page': 1})
    crop = Path(reading['local_image_path'])
    assert crop.is_file() and reader.image_count == 0
    recalled = reader.execute({'tool': 'recall', 'document': 'target',
                               'observation_id': reading['observation_id']})
    assert recalled['origin_tool'] == 'ocr'
    assert recalled['local_image_sha256'] == digest(crop)
    assert 'image_path' not in recalled and 'image_sha256' not in recalled
    crop.unlink()
    with pytest.raises(ValueError, match='missing or unreadable'):
        reader.execute({'tool': 'recall', 'document': 'target',
                        'observation_id': reading['observation_id']})
    crop.write_bytes(b'TAMPERED CROP')
    with pytest.raises(ValueError, match='changed'):
        reader.execute({'tool': 'recall', 'document': 'target',
                        'observation_id': reading['observation_id']})
    assert reader.image_count == 0


def test_recall_of_ocr_requires_local_crop_identity_and_never_laundered_external_image(tmp_path):
    source = _write_pdf(tmp_path / 'source.pdf', [('SOURCE 71', 595, 842)])
    reader = _reader(tmp_path, source, ocr=OCRFixture())
    genuine = reader.execute({'tool': 'ocr', 'document': 'target', 'page': 1})
    identityless = {'observation_id': 'observation:9', 'tool': 'ocr', 'text': 'seed text',
                    'source': json.loads(json.dumps(genuine['source']))}
    reader.observations = [identityless]
    with pytest.raises(ValueError, match='identity'):
        reader.execute({'tool': 'recall', 'document': 'target', 'observation_id': 'observation:9'})
    laundered = json.loads(json.dumps(genuine))
    laundered.update(image_path=str(Path(genuine['local_image_path']).resolve()),
                     image_sha256=genuine['local_image_sha256'], dimensions=[100, 100])
    laundered['observation_id'] = 'observation:9'
    reader.observations = [laundered]
    recalled = reader.execute({'tool': 'recall', 'document': 'target', 'observation_id': 'observation:9'})
    assert recalled['local_image_path'] == genuine['local_image_path']
    assert 'image_path' not in recalled and 'image_sha256' not in recalled
    assert 'dimensions' not in recalled
    assert reader.image_count == 0


def test_saved_text_is_explicitly_truncated_with_coordinates_preserved(tmp_path):
    source = _big_text_pdf(tmp_path / 'source.pdf')
    reader = _reader(tmp_path, source)
    observation = reader.execute({'tool': 'text', 'document': 'target', 'page': 1})
    assert observation.get('text_truncated') is True
    assert len(observation['text']) == observation['text_chars_saved']
    assert observation['text_chars_saved'] < observation['text_chars_total']
    with pymupdf.open(source) as doc:
        assert observation['text_chars_total'] == len(doc[0].get_text())
    assert 'SOURCE MARK' in observation['text']
    assert observation['blocks'] and all('bbox_pt' in block for block in observation['blocks'])
    assert observation.get('blocks_truncated') is None
    stored = json.loads((Path(reader.output) / 'observation_001.json').read_text())
    assert stored['text_truncated'] is True and stored['text'] == observation['text']


def test_saved_text_block_list_is_bounded_with_explicit_metadata(tmp_path):
    source = _many_blocks_pdf(tmp_path / 'source.pdf')
    reader = _reader(tmp_path, source)
    observation = reader.execute({'tool': 'text', 'document': 'target', 'page': 1})
    with pymupdf.open(source) as doc:
        total_blocks = len(doc[0].get_text('blocks'))
    assert observation.get('blocks_truncated') is True
    assert observation['blocks_total'] == total_blocks
    assert len(observation['blocks']) == observation['blocks_saved'] < observation['blocks_total']
    assert observation['blocks'][0]['bbox_pt'] and observation['blocks'][-1]['bbox_pt']
    assert observation.get('text_truncated') is None
    assert len(json.dumps(observation, ensure_ascii=False)) < 262144


def test_irreducibly_oversized_text_observation_is_refused_without_partial_save(tmp_path):
    source = _irreducible_text_pdf(tmp_path / 'source.pdf')
    reader = _reader(tmp_path, source)
    with pytest.raises(ValueError, match='saved size limit'):
        reader.execute({'tool': 'text', 'document': 'target', 'page': 1})
    assert reader.observations == [] and reader.serial == 0
    assert not list(Path(reader.output).glob('observation_*.json'))
    # Refusal is all-or-nothing: a later small reading still gets serial 1.
    followup = _write_pdf(tmp_path / 'small.pdf', [('SMALL PAGE', 595, 842)])
    small = Reader({'target': followup}, tmp_path / 'observations2')
    assert small.execute({'tool': 'text', 'document': 'target', 'page': 1})['observation_id'] == 'observation:1'


def test_saved_map_is_bounded_with_page_count_and_coordinates_intact(tmp_path):
    source = _many_pages_pdf(tmp_path / 'source.pdf')
    reader = _reader(tmp_path, source)
    mapping = reader.execute({'tool': 'map', 'document': 'target'})
    assert mapping['page_count'] == 250
    assert mapping.get('pages_truncated') is True
    assert mapping['pages_total'] == 250
    assert len(mapping['pages']) == mapping['pages_saved'] < mapping['pages_total']
    assert mapping['pages'][0]['page'] == 1
    assert mapping['pages'][-1]['page'] == mapping['pages_saved']
    assert mapping.get('toc_truncated') is True
    assert mapping['toc_total'] == 250
    assert len(mapping['toc']) == mapping['toc_saved'] < mapping['toc_total']
    assert len(json.dumps(mapping, ensure_ascii=False)) < 262144


def test_irreducibly_oversized_map_observation_is_refused_without_partial_save(tmp_path):
    with pymupdf.open() as doc:
        for _ in range(250):
            doc.new_page()
        doc.set_toc([[1, 'BIG ' + 'T' * 300000, 1]]
                    + [[1, f'SECTION {i}', i + 1] for i in range(250)])
        doc.save(tmp_path / 'source.pdf')
    reader = _reader(tmp_path, tmp_path / 'source.pdf')
    with pytest.raises(ValueError, match='saved size limit'):
        reader.execute({'tool': 'map', 'document': 'target'})
    assert reader.observations == [] and reader.serial == 0
    assert not list(Path(reader.output).glob('observation_*.json'))


def test_native_search_reports_unsearched_pages(tmp_path):
    source = _many_pages_pdf(tmp_path / 'source.pdf', pages=201)
    with pymupdf.open(source) as doc:
        doc[200].insert_text((30, 40), 'NEEDLE')
        doc.saveIncr()
    reader = _reader(tmp_path, source)
    result = reader.execute({'tool': 'search', 'document': 'target', 'query': 'NEEDLE'})
    assert result['hits'] == []
    assert (result['pages_scanned'], result['pages_total']) == (200, 201)
    assert result['truncated'] is True
    assert 'NEEDLE' in reader.execute({'tool': 'text', 'document': 'target', 'page': 201})['text']


def test_observation_write_is_atomic_on_rename_failure(tmp_path, monkeypatch):
    """A crash between payload write and rename leaves no partial observation file."""
    source = _write_pdf(tmp_path / 'source.pdf', [('SOURCE ATOMIC', 595, 842)])
    reader = _reader(tmp_path, source)

    def failing_replace(src, dst):
        raise OSError('simulated crash before rename')

    monkeypatch.setattr(os, 'replace', failing_replace)
    with pytest.raises(OSError, match='simulated crash'):
        reader.execute({'tool': 'text', 'document': 'target', 'page': 1})
    monkeypatch.undo()
    assert list((tmp_path / 'observations').glob('observation_*.json')) == []
    assert list((tmp_path / 'observations').glob('.observation*')) == []
    assert reader.serial == 0 and reader.observations == []
    reading = reader.execute({'tool': 'text', 'document': 'target', 'page': 1})
    assert reading['observation_id'] == 'observation:1'
    assert (tmp_path / 'observations' / 'observation_001.json').is_file()


def test_recall_preserves_truncation_metadata_of_saved_text(tmp_path):
    source = _big_text_pdf(tmp_path / 'source.pdf')
    reader = _reader(tmp_path, source)
    observation = reader.execute({'tool': 'text', 'document': 'target', 'page': 1})
    recalled = reader.execute({'tool': 'recall', 'document': 'target',
                               'observation_id': observation['observation_id']})
    assert recalled['origin_tool'] == 'text'
    assert recalled['text'] == observation['text']
    assert recalled.get('text_truncated') is True
    assert recalled.get('text_chars_total') == observation['text_chars_total']
    assert recalled['text_chars_saved'] == observation['text_chars_saved']


def test_compact_delta_continuation_accepts_bounded_map_and_text_observations(tmp_path):
    """Compatibility guard: registry-delta/compact paths stay green with bounded observations."""
    pytest.importorskip('spikes.agentic_research_loop')
    from spikes.agentic_research_loop import run_pilot

    source = _many_pages_pdf(tmp_path / 'source.pdf')
    with pymupdf.open(source) as doc:
        doc[0].insert_text((30, 40), 'SOURCE 71')
        doc.saveIncr()
    reader = _reader(tmp_path, source)
    observations = [reader.execute({'tool': 'map', 'document': 'target'}),
                    reader.execute({'tool': 'text', 'document': 'target', 'page': 1})]

    class Client:
        last_response_metadata = {}

        def complete_json(self, messages):
            payload = json.loads(messages[1]['content'][0]['text'])
            mapped, read = payload['observations']
            assert 'pages' not in mapped
            assert mapped['page_count'] == 250
            assert 'toc' in mapped and 'page_count' in mapped
            assert read['source_excerpt'].startswith('SOURCE 71')
            assert 'text' not in read
            return {'status': 'done', 'actions': [], 'questions': [],
                    'delta': {'base_revision': 0, 'objects': [], 'facts': [], 'relations': []}}

    result = run_pilot(reader, Client(), {'_compact_delta': True}, tmp_path / 'run',
                       max_calls=1, delta_mode=True, seed_observations=observations)
    assert result['stop_reason'] == 'completed'
    assert result['revision'] == 1
