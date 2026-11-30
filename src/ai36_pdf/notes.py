"""Read-only PDF-position Notes ledger. No allocation or resolution authority."""
from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy


_MATERIAL_ALLOCATION_REASONS = frozenset({
    'aggregate_specification_without_support_matrix',
    'support_type_without_individual_parent',
    'support_category_without_individual_parent',
    'allocation_not_established',
})

_OCR_FRAME_LABEL = re.compile(
    r'изм\s*\.\s*кол\s*\.\s*уч\s*\.?|'
    r'лист\s*№\s*[°º]?\s*док\s*\.\s*(?:подпись\s*\.?)?|'
    r'формат\s+[aа][0-5]', re.IGNORECASE)


def partition_material_note_furniture(notes: list[dict]) -> tuple[list[dict], list[dict]]:
    """Archive furniture-only allocation notes with their complete source evidence."""
    from .engineering_items import table_furniture_reason

    kept, diagnostics = [], []
    for note in notes:
        raw = note.get('raw_text')
        eligible = (note.get('reason') in _MATERIAL_ALLOCATION_REASONS
                    and isinstance(raw, str) and raw.strip()
                    and '\n' not in raw
                    and len(note.get('source_ids') or []) <= 1
                    and len(note.get('evidence_refs') or []) <= 1)
        code = None
        if eligible and isinstance(raw, str):
            if not re.search(r'\d', raw):
                code = table_furniture_reason({'item_kind': 'work_row', 'raw_text': raw})
            if (not code and note.get('parent_entity_id') is None
                    and _OCR_FRAME_LABEL.fullmatch(raw.strip())):
                code = 'title_block_label'
        if code:
            diagnostics.append({**deepcopy(note), 'diagnostic_code': code})
        else:
            kept.append(note)
    return kept, diagnostics


def partition_empty_field_diagnostics(notes: list[dict]) -> tuple[list[dict], list[dict]]:
    """Keep empty-template coverage diagnostics out of source-bound user Notes."""
    kept, diagnostics = [], []
    for note in notes:
        position = note.get('source_position') or {}
        header = position.get('field_header')
        placeholder = ('Поле: ' + str(header) +
                       '. Подтверждённый исходный текст/значение не установлен; уровень документа.')
        if (header and position.get('page') is None and note.get('raw_text') == placeholder
                and all(ref.get('page') is None for ref in note.get('evidence_refs', []))):
            diagnostics.append({**deepcopy(note), 'diagnostic_code': 'empty_template_field_without_source'})
        else:
            kept.append(note)
    return kept, diagnostics


def compact_allocation_notes(notes: list[dict]) -> list[dict]:
    """Represent document-level allocation gaps once per page and reason.

    The displayed preview and full audit are separate. Conflicts and
    object-specific notes are never folded in.
    """
    from .notes_readable import compact_page_preview

    reasons = _MATERIAL_ALLOCATION_REASONS | {
        'work_without_mark', 'type_reference', 'unparsed_table_position',
        'unsupported_table_headers', 'logical_row_review_required', 'discovery_rejected'}
    groups, output = {}, []
    for index, note in enumerate(notes):
        position = note.get('source_position') or {}
        kind = note.get('representation_kind')
        eligible = (note.get('reason') in reasons
                    and note.get('parent_entity_id') is None
                    and (kind == 'uncertainty' or
                         (kind == 'review_proposal' and note.get('reason') == 'discovery_rejected'))
                    and position.get('page') is not None and not position.get('field_header')
                    and not note.get('compacted_note_ids'))
        if eligible:
            key = note['document_sha256'], position['page'], note['reason'], kind
            groups.setdefault(key, []).append((index, note))
        else:
            output.append((index, deepcopy(note)))
    for (_, page, _, _), entries in groups.items():
        if len(entries) == 1:
            output.append((entries[0][0], deepcopy(entries[0][1])))
            continue
        originals = [note for _, note in entries]
        combined = deepcopy(originals[0])
        identities = [note['note_id'] for note in originals]
        combined['note_id'] = hashlib.sha256(_json(identities).encode()).hexdigest()[:24]
        combined['compacted_note_ids'] = identities
        combined['source_ids'] = sorted({alias for note in originals for alias in note['source_ids']})
        combined['source_id'] = combined['source_ids'][0]
        combined['evidence_refs'] = list({_json(ref): deepcopy(ref)
                                         for note in originals for ref in note['evidence_refs']}.values())
        combined['source_position'] = {'page': page, 'block_indices': sorted({
            index for note in originals for index in note['source_position'].get('block_indices', [])})}
        native = sorted({index for note in originals
                         for index in note['source_position'].get('native_block_indices', [])})
        if native:
            combined['source_position']['native_block_indices'] = native
        combined['raw_text'] = '\n\n'.join(
            'Источник [' + ', '.join(note['source_ids']) + ']:\n' + note['raw_text']
            for note in originals)
        combined['text'] = compact_page_preview(combined, originals)
        # When the literal cannot fit in an Excel comment, keep it in the
        # value so the note mapper can stream it across continuation rows.
        if len(combined['raw_text'].encode('utf-16-le')) > 60000:
            combined['text'] += '\n' + combined['raw_text']
        output.append((entries[0][0], combined))
    return [note for _, note in sorted(output, key=lambda item: item[0])]


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _position(record):
    """Keep native and OCR block indices in their declared source namespaces."""
    sources = {str(record.get(key) or '').strip().lower()
               for key in ('source', 'evidence_source')}
    native_source = 'native_text' in sources and 'ocr' not in sources
    native_indices = sorted(set(record.get('native_block_indices', []) or
                            ([record['native_block_index']] if record.get('native_block_index') is not None else [])))
    block_indices = sorted(set(record.get('block_indices', []) or []))
    remapped_native = False
    if record.get('block_index') is not None:
        if native_source:
            if not native_indices and not block_indices:
                native_indices = [record['block_index']]
                remapped_native = True
        elif not block_indices:
            block_indices = [record['block_index']]
    position = {**({'field_header': record.get('header')} if record.get('_document_scope') else {}),
                'page': record.get('page', record.get('source_page')),
                'block_indices': block_indices}
    if native_indices:
        position['native_block_indices'] = native_indices
    if record.get('bbox_pt') and (not record.get('native_block_indices') or remapped_native):
        position['bbox_pt'] = record['bbox_pt']
    if record.get('bbox_px') and not record.get('block_indices'):
        position['bbox_px'] = record['bbox_px']
    return position


def collect_notes(extracted: dict, facts: dict, review: dict, mapped: dict) -> list[dict]:
    """Collect source-bound notes; inputs are never changed and text is unbounded.

    Each note includes source_position and source_ids for downstream coverage.
    Unknown or merely asserted parents remain None. Evidence references are
    sanitized PDF locators, never external metadata or arbitrary review payloads.
    """
    digest = extracted.get('document', {}).get('sha256') or facts.get('document', {}).get('sha256')
    if not digest:
        raise ValueError('Notes require document SHA256')
    if facts.get('document', {}).get('sha256') not in (None, digest):
        raise ValueError('Notes document identity mismatch')
    ledger = {}
    source_text = {}
    for page in extracted.get('pages', []):
        for source in ('ocr', 'native_text'):
            for i, block in enumerate(page.get(source, {}).get('blocks', [])):
                source_text[page.get('page'), source, i] = block.get('text', '')

    def pdf_ref(ref):
        if not isinstance(ref, dict) or ref.get('document_sha256', digest) != digest:
            return None
        if ref.get('source_role') in {'metadata', 'project_metadata', 'ais_metadata'} or str(ref.get('method', '')).lower() in {'metadata', 'ais', 'ais_ks', 'database'}:
            return None
        p = _position(ref)
        evidence_id = ref.get('source_id') or ref.get('config', {}).get('evidence_id')
        locator = re.fullmatch(r'p(\d+):(ocr|native_text):(\d+)', evidence_id or '')
        if locator and int(locator[1]) == p['page']:
            source, index = locator[2], int(locator[3])
            indices_key = 'native_block_indices' if source == 'native_text' else 'block_indices'
            if ((p['page'], source, index) in source_text
                    and not p.get('block_indices') and not p.get('native_block_indices')):
                p[indices_key] = [index]
        if p['page'] is None and not ref.get('_document_scope'):
            return None
        return {'document_sha256': digest, **p, **({'source_id': evidence_id} if evidence_id else {})}

    def ref_position(ref):
        clean = pdf_ref(ref)
        return ({k: v for k, v in clean.items() if k not in ('document_sha256', 'source_id')}
                if clean else None)

    def refs_of(record):
        refs = []
        for key in ('evidence_refs', 'provenance', 'evidence', 'logical_row_refs'):
            for ref in record.get(key, []) or []:
                if isinstance(ref, dict) and (clean := pdf_ref(ref)):
                    refs.append(clean)
        if (not refs or record.get('block_indices') or record.get('block_index') is not None or record.get('bbox_px')) and (record.get('page', record.get('source_page')) is not None or record.get('_document_scope')) and (clean := pdf_ref(record)):
            refs.append(clean)
        return list({_json(r): r for r in refs}.values())

    def raw_parts(record):
        result = []
        for key in ('raw_text', 'raw_value', 'quantity_raw', 'unit_raw', 'mark_raw'):
            value = record.get(key)
            if isinstance(value, str) and value not in result:
                result.append(value)
        for reading in record.get('source_review_readings', []):
            value = reading.get('normalized_value')
            if isinstance(value, str):
                result.append('Чтение исходного изображения: ' + value +
                              '; исходное число не заменено автоматически.')
                result.append('Исходное OCR-чтение: ' + str(record.get('raw_text', 'не установлено')))
        if 'quantity' in record:
            result.append(_json({k: record[k] for k in ('quantity', 'unit', 'mark_raw', 'source') if k in record}))
        for key in ('quantity_evidence', 'prior_readings', 'source_blocks', 'alternatives', 'raw_rows'):
            for child in record.get(key, []) or []:
                for value in raw_parts(child) if isinstance(child, dict) else ([child] if isinstance(child, str) else []):
                    if value not in result:
                        result.append(value)
        return result

    selected = [f for f in facts.get('facts', []) if f.get('status') == 'present'
                and f.get('resolution', {}).get('status') == 'selected'
                and f.get('source_role') not in {'metadata', 'project_metadata', 'ais_metadata'}]

    def emit(record, reason, siblings=()):
        refs = refs_of(record)
        if not refs:
            return
        parts = raw_parts(record)
        for sibling in siblings:
            for value in raw_parts(sibling):
                if value not in parts:
                    parts.append(value)
        for ref in refs:
            pos = {k: v for k, v in ref.items() if k not in ('document_sha256', 'source_id')}
            sid = record.get('source_item_id') or record.get('source_id') or ref.get('source_id') or hashlib.sha256(_json([digest, pos]).encode()).hexdigest()[:24]
            key = _json([digest, pos, reason])
            note = ledger.setdefault(key, {'note_id': hashlib.sha256(key.encode()).hexdigest()[:24],
                'source_id': sid, 'source_ids': [], 'document_sha256': digest,
                'source_position': pos, 'reason': str(reason), 'evidence_refs': [],
                'parent_entity_id': None, 'representation_kind': record.get('representation_kind', 'uncertainty'), '_parts': []})
            for alias in [sid, *record.get('source_ids', [])]:
                if alias not in note['source_ids']:
                    note['source_ids'].append(alias)
            if ref not in note['evidence_refs']:
                note['evidence_refs'].append(ref)
            for value in parts:
                if value not in note['_parts']:
                    note['_parts'].append(value)
            if not parts:
                for source, indices in [('ocr','block_indices'), ('native_text','native_block_indices')]:
                    for index in pos.get(indices, []):
                        value = source_text.get((pos['page'], source, index))
                        if value and value not in note['_parts']:
                            note['_parts'].append(value)
            # An exact selected-fact locator is required; parent claims alone
            # (including plan proximity) confer no attachment authority.
            parents = {f['entity_id'] for f in selected if f.get('entity_id') and not record.get('_no_parent')
                       and any(pos.get(k) for k in ('block_indices', 'native_block_indices', 'bbox_px', 'bbox_pt'))
                       and any((candidate := ref_position(p)) is not None and candidate == pos
                               for p in f.get('provenance', []))}
            if len(parents) == 1:
                note['parent_entity_id'] = next(iter(parents))

    written = {w['fact_id'] for w in mapped.get('writes', []) if 'fact_id' in w}
    for fact in selected:
        if fact.get('field_key') == 'line.route_description' and fact['fact_id'] not in written:
            emit({**fact, '_no_parent': True}, 'route_description_not_conductor_name')

    rows = review.get('logical_engineering_rows', []) + review.get('engineering_items', [])
    dispositions = review.get('engineering_dispositions', [])
    resolved_positions = set()
    complete = {'written', 'specialized_written', 'other_written', 'resolved', 'confirmed_written', 'written_specialized', 'written_other'}
    for disposition in dispositions:
        related = [r for r in rows if any(_position(r) == _position(ref) for ref in refs_of(disposition))]
        reason = disposition.get('disposition') or disposition.get('reason_code') or 'engineering_review_required'
        if reason in complete:
            resolved_positions.update(_json(_position(r)) for r in related)
            continue
        emit(disposition, reason, related)
    for row in rows:
        pos = _json(_position(row))
        if pos in resolved_positions:
            continue
        if any(any(_position(row) == _position(ref) for ref in refs_of(d)) for d in dispositions):
            continue
        if row.get('status') not in {'resolved', 'written'}:
            reason = row.get('status') if row.get('status') not in {None, 'readable'} else 'allocation_not_established'
            emit(row, reason)
    for field in ('engineering_issues', 'logical_engineering_issues', 'parser_diagnostics',
                  'unverified_plan_materials', 'unbound_materials', 'material_resolution',
                  'material_relations', 'review_items', 'questions'):
        for record in review.get(field, []) or []:
            if record.get('status') in {'closed', 'resolved', 'complete', 'accepted', 'written'}:
                continue
            # Question prose can contain external metadata even beside PDF refs.
            # Only source literals and a reason code are carried across.
            reason = record.get('reason_code') or record.get('code') or record.get('unbound_reason') or record.get('status') or field
            if (field in {'review_items', 'questions'} and record.get('targets')
                    and not record.get('evidence_refs') and reason not in {'written', 'not_applicable'}):
                emit({'_document_scope': True, 'page': None, 'header': record.get('header'),
                      'raw_text': 'Поле: '+str(record.get('header') or 'целевое поле')+
                          '. Подтверждённый исходный текст/значение не установлен; уровень документа.'}, reason)
            else:
                emit(record, reason)
    from .notes_discovery import discovery_note_records
    for record in discovery_note_records(extracted, review.get('discovery')):
        emit(record, record['reason_code'])
    by_id = {f.get('fact_id'): f for f in facts.get('facts', [])}
    for fact in facts.get('facts', []):
        if fact.get('status') in {'present', 'not_applicable', 'absent'} or fact.get('source_role') in {'metadata', 'project_metadata', 'ais_metadata'}:
            continue
        candidates = [c for c in fact.get('candidates', []) if refs_of(c)
                      and c.get('source_role') not in {'metadata', 'project_metadata', 'ais_metadata'}]
        # Never copy a fact-level raw value when its candidate provenance is mixed.
        for candidate in candidates:
            emit(candidate, 'fact_' + str(fact.get('status', 'unresolved')), candidates)
        if not fact.get('candidates') and refs_of(fact):
            emit(fact, 'fact_' + str(fact.get('status', 'unresolved')))
    for issue in mapped.get('review_issues', []) + facts.get('review_issues', []):
        # The component's actual source positions have already been retained.
        # A second page-only warning has no literal value to recover and must
        # not claim that the available source text is missing.
        if (issue.get('code') == 'UNBOUND_COMPONENT_PARENT_UNKNOWN'
                and any(component.get('entity_id') == issue.get('entity_id') and refs_of(component)
                        for component in review.get('unbound_materials', []))):
            continue
        linked = [by_id[i] for i in issue.get('fact_ids', []) if i in by_id]
        linked += [by_id[p[7:]] for p in issue.get('affected_paths', []) if p.startswith('/facts/') and p[7:] in by_id]
        emit(issue, issue.get('code') or issue.get('reason_code') or 'mapper_review_required')
        for fact in linked:
            if fact.get('source_role') not in {'metadata', 'project_metadata', 'ais_metadata'}:
                emit(fact, issue.get('code') or issue.get('reason_code') or 'mapper_review_required')
    result = []
    for key in sorted(ledger):
        note = ledger[key]
        note['raw_text'] = '\n'.join(note.pop('_parts')) or 'Исходный текст недоступен; см. ссылки на свидетельства.'
        note['source_ids'].sort()
        note['source_id'] = note['source_ids'][0]
        note['evidence_refs'].sort(key=_json)
        prefix = 'Проверка источников (не инженерный факт): ' if note['representation_kind']=='review_proposal' else 'Источник PDF: '
        note['text'] = (f"{prefix}{note['raw_text']}\nПричина: {note['reason']}. "
                        f"Страница/позиция PDF: {_json(note['source_position'])}. "
                        f"SourceIDs: {', '.join(note['source_ids'])}")
        result.append(deepcopy(note))
    from .notes_readable import humanize_notes
    return humanize_notes(result)
