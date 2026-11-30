"""Source-bound representations of quarantined discovery, never fact release."""
import hashlib
import json

from .discovery import records_for_discovery
from .llm_batch import _digest
from .notes_readable import pretty_payload


def discovery_note_records(extracted, artifact):
    """Render rejected envelopes and active review questions with literal sources.

    Accepted corrections/selections and resolved/replaced question history are
    audit-only, not automatically additional unresolved engineering questions.
    """
    if not artifact:
        return []
    digest = extracted['document']['sha256']
    if artifact.get('source_document_sha256') != digest:
        raise ValueError('Discovery Notes document identity mismatch')
    if extracted.get('pages') and artifact.get('extracted_sha256') not in (None, _digest(extracted)):
        raise ValueError('Discovery Notes extracted identity mismatch')
    known = {r['evidence_id']: r for r in records_for_discovery(extracted)} if extracted.get('pages') else {}
    pages = {p['page'] for p in extracted.get('pages', [])}
    for record in artifact.get('supplemental_evidence', []):
        if not isinstance(record, dict) or record.get('page') not in pages:
            continue
        config = record.get('config', {})
        if not isinstance(config, dict) or any(config.get(k, digest) != digest for k in
                ('source_document_sha256', 'source_pdf_sha256')):
            continue  # Foreign readings cannot become this document's evidence.
        if record.get('source') not in {'ocr', 'visual_review'} or record.get('evidence_id') in known:
            continue
        if isinstance(record.get('text'), str):
            known[record['evidence_id']] = record

    def represent(payload, reason, kind):
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        sid = kind + ':' + hashlib.sha256((digest + serialized + reason).encode()).hexdigest()[:24]
        refs = payload.get('evidence_refs', []) if isinstance(payload, dict) else []
        refs = refs if isinstance(refs, list) else []
        proof, readings, unknown = [], [], []
        for reference in refs:
            record = known.get(reference) if isinstance(reference, str) else None
            if record is None:
                unknown.append(reference)
                continue
            source, index = record['source'], record.get('block_index')
            locator = {'document_sha256': digest, 'page': record['page'], 'source_id': reference}
            if type(index) is int:
                locator['native_block_indices' if source == 'native_text' else 'block_indices'] = [index]
            elif record.get('bbox_px'):
                locator['bbox_px'] = record['bbox_px']
            proof.append(locator)
            readings.append(f"Сохранённое чтение [{reference}] ({source}): {record['text']}")
        title = ('Отклонённое предложение (НЕ подтверждённый факт)' if kind == 'discovery_rejected'
                 else 'Активный комментарий локальной сверки (НЕ инженерное согласование)')
        raw = f'{title}:\n{pretty_payload(payload)}\nПричина/комментарий проверки: {reason}'
        if readings:
            raw += '\n' + '\n'.join(readings)
        if unknown:
            raw += '\nНепроверенные ссылки (не источник PDF): ' + json.dumps(unknown, ensure_ascii=False)
        result = {'source_id': sid, 'source_ids': [sid] + [r['source_id'] for r in proof],
                  'raw_text': raw, 'evidence_refs': proof, 'reason_code': kind,
                  'representation_kind': 'review_proposal', '_no_parent': True}
        if not proof:
            result.update(_document_scope=True, page=None,
                          header=kind + '/' + str(payload.get('field_key', 'unknown') if isinstance(payload, dict) else 'malformed'))
        return result

    records = []
    for rejected in artifact.get('rejected_items', []):
        if isinstance(rejected, dict):
            records.append(represent(rejected.get('item', rejected), str(rejected.get('reason', 'invalid_discovery_item')), 'discovery_rejected'))
        else:
            records.append(represent(rejected, 'invalid_rejected_envelope', 'discovery_rejected'))
    for question in artifact.get('local_review', {}).get('questions', []):
        records.append(represent(question, str(question.get('question', 'active_local_review')), 'discovery_local_review'))
    return records
