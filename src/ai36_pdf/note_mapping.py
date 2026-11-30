"""Map literal uncertainty representations without releasing engineering values."""
from collections import defaultdict


def _chunks(text, limit=32767):
    """Excel counts UTF-16 code units; never silently truncate a raw note."""
    chunk, size = [], 0
    for character in text:
        width = 2 if ord(character) > 0xffff else 1
        if size + width > limit:
            yield ''.join(chunk)
            chunk, size = [], 0
        chunk.append(character)
        size += width
    if chunk:
        yield ''.join(chunk)


def map_note_representations(facts, profile, notes, *, sheet, row_entities, occupied=(), engineering_writes=()):
    """Return writes/trace/coverage for separately typed, source-bound notes.

    Parent proof is established by the source collector, not inferred here.
    A Notes-only document row has no row entity or engineering binding.
    """
    sheet_profile = profile.get('sheets', {}).get(sheet, {})
    config = sheet_profile.get('notes')
    if not config or sheet_profile.get('header_paths', {}).get(config['column']) != 'Примечания':
        raise ValueError('Notes require a registered Примечания column')
    digest = facts['document']['sha256']
    document_rows = config.get('document_rows', [])
    if (not document_rows or document_rows != sorted(set(document_rows))
            or any(type(row) is not int or not config['engineering_body_end_row'] < row <= sheet_profile['max_row'] for row in document_rows)
            or any(int(row) in document_rows for row in (row_entities or {}).get(sheet, {}))):
        raise ValueError('Invalid registered Notes-only row capacity')
    allowed = set(sheet_profile['allowed_write_cells'])
    occupied = set(occupied)
    entity_ids = {e['entity_id'] for e in facts.get('entities', [])}
    parent_rows = defaultdict(list)
    for row, parent in (row_entities or {}).get(sheet, {}).items():
        if parent in entity_ids and int(row) not in config['document_rows']:
            parent_rows[parent].append(int(row))
    for write in engineering_writes:
        if write.get('sheet') == sheet and write.get('entity_id') in entity_ids:
            row = int(write['row'])
            if row not in config['document_rows']:
                parent_rows[write['entity_id']].append(row)
    groups, unique = defaultdict(list), {}
    for note in notes:
        if note.get('document_sha256') != digest:
            raise ValueError('Notes document identity mismatch')
        if not all(note.get(key) for key in ('note_id', 'source_id', 'reason', 'text')):
            raise ValueError('Notes require source identity, reason and literal text')
        parent = note.get('parent_entity_id')
        if parent and parent not in entity_ids:
            raise ValueError('Notes parent is not a registered engineering row entity')
        old = unique.get(note['note_id'])
        if old is not None and old != note:
            raise ValueError('Conflicting representations share a note ID')
        unique[note['note_id']] = note
    for note in sorted(unique.values(), key=lambda n: n['note_id']):
        parent = note.get('parent_entity_id')
        groups[min(parent_rows[parent]) if parent in parent_rows else None].append(note)
    display_groups = []
    for parent_row, bucket in sorted(groups.items(), key=lambda pair: pair[0] or 0):
        if parent_row is None and config.get('entry_layout') == 'source_rows':
            by_text = defaultdict(list)
            for note in bucket:
                by_text[note['text']].append(note)
            display_groups.extend((None, same_text) for same_text in by_text.values())
        else:
            display_groups.append((parent_row, bucket))
    document_rows = iter(config['document_rows'])
    writes, trace, coverage = [], [], []
    for parent_row, bucket in display_groups:
        parent_ids = sorted({n['parent_entity_id'] for n in bucket if n.get('parent_entity_id')})
        parent = parent_ids[0] if len(parent_ids) == 1 else None
        value = '\n\n'.join(dict.fromkeys(n['text'] for n in bucket))
        cells = []
        for index, chunk in enumerate(_chunks(value)):
            if parent_row is not None and index == 0:
                row = parent_row
                row_role, row_entity = 'parent_notes', parent
            else:
                try:
                    row = next(document_rows)
                except StopIteration as exc:
                    raise ValueError('Registered Notes-only row capacity exhausted') from exc
                row_role, row_entity = ('parent_notes_continuation' if parent_row is not None else 'document_notes'), None
            cell = f"{config['column']}{row}"
            if cell not in allowed or (sheet, cell) in occupied:
                raise ValueError('Notes target is forbidden or collides with an existing write')
            occupied.add((sheet, cell))
            cells.append({'sheet': sheet, 'cell': cell})
            write = {'fact_id': f'notes:{bucket[0]["note_id"]}:{index}', 'entity_id': parent,
                     'row_entity_id': row_entity, 'row': row, 'row_role': row_role,
                     'field_key': 'review.notes', 'sheet': sheet, 'cell': cell,
                     'semantic_header_path': 'Примечания', 'value': chunk}
            writes.append(write)
            trace.append({**write, 'representation_status': 'represented_in_notes',
                'document_sha256': digest, 'parent_entity_ids': parent_ids, 'note_ids': [n['note_id'] for n in bucket],
                'source_ids': sorted({sid for n in bucket for sid in n.get('source_ids', [n['source_id']])}),
                'provenance': [ref for n in bucket for ref in n.get('evidence_refs', [])],
                'raw_value': chunk, 'normalized_value': chunk, 'source_role': 'uncertainty_representation'})
        coverage.extend({'note_id': n['note_id'], 'source_id': n['source_id'],
                         'source_ids': list(n.get('source_ids', [n['source_id']])),
                         'representation_status': 'represented_in_notes', 'targets': list(cells)} for n in bucket)
    return {'writes': writes, 'mapping_trace': trace, 'notes_coverage': coverage}
