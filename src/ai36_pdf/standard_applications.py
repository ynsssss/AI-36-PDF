"""Source-bound standard-material applications for one installed cabinet.

An application record is a saved, human-reviewed proof that a standard
specification table belongs to one cabinet installation.  This module only
re-establishes the saved proof against the original extraction: it never
creates parents, allocates totals, normalizes unrelated products or guesses a
cabinet identity.  Everything it accepts is returned as an ordinary material
relation for the existing material bridge and mapper.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .narrative_equipment import _cabinet_identity
from .plan_verification import verify_plan_crop

POLICY = 'standard-application.source-bound.v1'
RELATION_TYPE = 'verified_standard_application_join'

_CABINET_MODEL = re.compile(r'НКУ\s*[-–—]\s*ЩУ\s*[-–—]\s*\d+\s*[-–—]\s*\d+', re.I)
_PARENT_REFERENCE = re.compile(r'support:plan:(\d+)')
_LOCAL_ENTITY = re.compile(r'support:([0-9a-f]{12}):local:(\d+)', re.I)
_VOLUME_REFERENCE = re.compile(r'том\s*№\s*(\d+)', re.I)
_RELEASE_CODE = re.compile(r'(?<![А-ЯЁA-Z0-9])[А-ЯЁA-Z][А-ЯЁA-Z0-9.]*?[-–—][ТT]\s*(\d+)\s*[-–—]')
_STANDARD_SUPPORT = re.compile(r'материалы\s+для\s+стойки\s+СВ\s*[-–—]?\s*(\d+)', re.I)
_PROJECT_SUPPORT = re.compile(r'марки\s+СВ\s*[-–—]\s*(\d+)\s*[-–—]\s*\d+(?:[.,]\d+)?', re.I)
_SUPPORT_LABEL = re.compile(r'(?<!\w)№\s*(\d+)(?!\w)')
_NUMBER = re.compile(r'\d+(?:[.,]\d+)?')
# A parent record must cite an actual cabinet installation sentence, not any
# unrelated object that happens to carry the selected support label.
_CABINET_CALLOUT = re.compile(
    r'(?:монтаж|установк\w*)\s+(?:ВЩУ|шкаф\w*|НКУ\s*[-–—]\s*ЩУ)', re.I)
_SPECIFICATION_TITLE = re.compile(r'спецификац', re.I)


def _reason(store, code, **detail):
    store.append({'code': code, **detail})


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _blocks(page, source):
    data = page.get(source) if isinstance(page, dict) else None
    if not isinstance(data, dict):
        return []
    blocks = data.get('blocks')
    return blocks if isinstance(blocks, list) else []


def _index_list(value):
    if not isinstance(value, list) or not value:
        return None
    if any(type(index) is not int or index < 0 for index in value):
        return None
    if len(set(value)) != len(value):
        return None
    return value


def _unique_cabinet_identity(text):
    """All complete cabinet identities in a source must agree exactly."""
    if not isinstance(text, str) or not text:
        return None, 'cabinet_identity_missing'
    starts = [match.start() for match in _CABINET_MODEL.finditer(text)]
    if not starts:
        return None, 'cabinet_identity_missing'
    identities = set()
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(text)
        identity = _cabinet_identity(text[start:end])
        if identity is None:
            return None, 'cabinet_identity_incomplete'
        identities.add(identity)
    if len(identities) != 1:
        return None, 'cabinet_identity_conflict'
    return next(iter(identities)), None


def _verify_native_source(pages, record, reasons, name):
    """Return the exact source text of a saved native citation."""
    if not isinstance(record, dict):
        _reason(reasons, name + '_missing')
        return None, None
    if record.get('evidence_source') != 'native_text':
        _reason(reasons, name + '_not_native_text')
        return None, None
    page = pages.get(record.get('page'))
    if page is None:
        _reason(reasons, name + '_page_missing')
        return None, None
    blocks = _blocks(page, 'native_text')
    indices = _index_list(record.get('native_block_indices'))
    if indices is None or any(index >= len(blocks) for index in indices):
        _reason(reasons, name + '_block_indices_invalid')
        return page, None
    text = ' '.join(str(blocks[index].get('text', '')) for index in indices)
    if record.get('raw_text') != text:
        _reason(reasons, name + '_raw_text_mismatch')
    expected = [{'index': index, 'text': str(blocks[index].get('text', ''))} for index in indices]
    if record.get('source_blocks') != expected:
        _reason(reasons, name + '_source_blocks_mismatch')
    return page, text


def _visual_reviewed(record):
    verification = record.get('verification')
    values = verification if isinstance(verification, list) else [verification]
    return 'visual_review' in values


def _verify_visual_source(extracted, pages, record, reasons, name):
    """Re-establish doc/render/crop/pixel and OCR text evidence for a saved visual record."""
    if not isinstance(record, dict):
        _reason(reasons, name + '_missing')
        return None, None
    digest = extracted['document']['sha256']
    if record.get('document_sha256') != digest:
        _reason(reasons, name + '_document_mismatch')
    page = pages.get(record.get('page'))
    if page is None:
        _reason(reasons, name + '_page_missing')
        return None, None
    render = page.get('render') or {}
    if record.get('dpi') != render.get('dpi'):
        _reason(reasons, name + '_dpi_mismatch')
    if record.get('render_sha256') != _file_sha256(render.get('path')):
        _reason(reasons, name + '_render_mismatch')
    if not _visual_reviewed(record):
        _reason(reasons, name + '_verification_missing')
    if not isinstance(record.get('reviewer'), str) or not record['reviewer'].strip():
        _reason(reasons, name + '_reviewer_missing')
    if not verify_plan_crop(extracted, page, record):
        _reason(reasons, name + '_crop_unverified')
    blocks = _blocks(page, 'ocr')
    indices = _index_list(record.get('block_indices'))
    if indices is None or any(index >= len(blocks) for index in indices):
        _reason(reasons, name + '_block_indices_invalid')
        return page, None
    text = ' '.join(str(blocks[index].get('text', '')) for index in indices)
    if record.get('raw_text') != text:
        _reason(reasons, name + '_raw_text_mismatch')
    evidence = record.get('evidence')
    expected = [{'text': str(blocks[index].get('text', '')),
                 'bbox_px': list(blocks[index].get('bbox_px') or ())} for index in indices]
    if not isinstance(evidence, list) or len(evidence) != len(expected):
        _reason(reasons, name + '_evidence_mismatch')
    else:
        for saved, original in zip(evidence, expected):
            if (not isinstance(saved, dict) or saved.get('text') != original['text']
                    or saved.get('bbox_px') != original['bbox_px']):
                _reason(reasons, name + '_evidence_mismatch')
                break
    return page, text


def _file_sha256(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except (OSError, TypeError):
        return None


def _positive_quantity(raw):
    if not isinstance(raw, str) or not _NUMBER.fullmatch(raw):
        return None
    try:
        quantity = Decimal(raw.replace(',', '.'))
    except InvalidOperation:
        return None
    if not quantity.is_finite() or quantity <= 0:
        return None
    return quantity


def _rejection_for_row(row, rebuilt):
    """One reason code explaining why a reconstructed standard row cannot be used."""
    description = str(row.get('description_raw') or '')
    mark = str(row.get('mark_raw') or '')
    # A conditional accessory (antenna) needs an explicit condition resolution
    # that this record cannot supply.  Never treat it as unconditional material.
    if re.search('антенн', description, re.I) or re.search('антенн', mark, re.I):
        return 'conditional_antenna_row'
    if row.get('evidence_source') != 'native_text':
        return 'row_not_native_text'
    if row.get('item_kind') != 'specification_row':
        return 'row_not_specification_row'
    if row.get('scope') != 'support_type':
        return 'row_scope_not_support_type'
    if row.get('status') != 'readable':
        return 'row_status_' + str(row.get('status') or 'missing')
    if not any(_canonical(row) == _canonical(candidate) for candidate in rebuilt):
        return 'row_not_reproduced_from_source'
    if not mark:
        return 'row_mark_missing'
    if not isinstance(row.get('unit_raw'), str) or not row['unit_raw'].strip():
        return 'row_unit_missing'
    if _positive_quantity(row.get('quantity_raw')) is None:
        return 'row_quantity_not_positive'
    return None


def _rebuild_page_rows(extracted, page_number):
    from .logical_engineering_rows import reconstruct_engineering_rows
    page = next((item for item in extracted.get('pages', ())
                 if item.get('page') == page_number), None)
    if page is None:
        return []
    return reconstruct_engineering_rows({'document': extracted['document'],
                                         'pages': [page]})['rows']


def _row_audit(row, reason_code=None):
    return {'position': row.get('position_raw'), 'mark': row.get('mark_raw'),
            'quantity': row.get('quantity_raw'), 'unit': row.get('unit_raw'),
            'status': row.get('status'), 'scope': row.get('scope'),
            'item_kind': row.get('item_kind'),
            'native_block_indices': row.get('native_block_indices'),
            'reason_code': reason_code}


def _row_identity_map(row_entities, sheet):
    if not isinstance(row_entities, dict):
        return None, None
    nested = bool(row_entities) and all(isinstance(value, dict) for value in row_entities.values())
    if nested:
        if sheet is None:
            if len(row_entities) != 1:
                return None, None
            sheet = next(iter(row_entities))
        return row_entities.get(sheet, {}), sheet
    return row_entities, sheet


def _application_records(payload):
    value = payload.get('applications') if isinstance(payload, dict) else payload
    if not isinstance(value, (list, tuple)):
        raise ValueError('standard applications payload must contain an applications array')
    return list(value)


def _parent_number(value):
    match = _PARENT_REFERENCE.fullmatch(value or '')
    return match[1] if match else None


def _identity_hint(application):
    source = application.get('project_source') if isinstance(application, dict) else None
    text = source.get('raw_text') if isinstance(source, dict) else None
    identity, _ = _unique_cabinet_identity(text)
    return identity


def _application_key(application):
    return _canonical({key: value for key, value in application.items()
                       if key != 'application_id'})


def _volume_check(project_text, standard_text, reasons):
    # Collect every project volume reference, not just the first one: a text
    # that names two different volumes cannot prove which table belongs here.
    project_volumes = {int(match[1]) for match in _VOLUME_REFERENCE.finditer(project_text or '')}
    if not project_volumes:
        _reason(reasons, 'project_volume_reference_missing')
        return None
    if len(project_volumes) != 1:
        _reason(reasons, 'project_volume_reference_ambiguous')
        return None
    volumes = {int(match[1]) for match in _RELEASE_CODE.finditer(standard_text or '')}
    if len(volumes) != 1:
        _reason(reasons, 'standard_release_code_volume_missing' if not volumes
                else 'standard_release_code_volume_ambiguous')
        return None
    volume = next(iter(project_volumes))
    if volume != next(iter(volumes)):
        _reason(reasons, 'volume_number_mismatch')
        return None
    return volume


def _support_family_check(project_text, standard_text, reasons):
    # Every explicit support family in a source must be the same one.  There is
    # no majority or first-match rule: two families are an unresolved proof.
    project_families = {int(match[1]) for match in _PROJECT_SUPPORT.finditer(project_text or '')}
    standard_families = {int(match[1]) for match in _STANDARD_SUPPORT.finditer(standard_text or '')}
    if not project_families:
        _reason(reasons, 'project_support_family_missing')
        return None
    if not standard_families:
        _reason(reasons, 'standard_support_family_missing')
        return None
    ambiguous = False
    if len(project_families) != 1:
        _reason(reasons, 'project_support_family_ambiguous')
        ambiguous = True
    if len(standard_families) != 1:
        _reason(reasons, 'standard_support_family_ambiguous')
        ambiguous = True
    if ambiguous:
        return None
    family = next(iter(project_families))
    if family != next(iter(standard_families)):
        _reason(reasons, 'support_number_mismatch')
        return None
    return family


def _standard_table_block_codes(page, page_rows):
    """Fail-closed codes when one page carries more than one specification table.

    The saved record binds one standard table, so a page with several
    specification titles or several distinct parsed header groups cannot prove
    which table the record belongs to.  No allocation/merge is attempted.
    """
    titles = [block for block in _blocks(page, 'native_text')
              if _SPECIFICATION_TITLE.search(str(block.get('text') or ''))]
    headers = set()
    for row in page_rows:
        indices = row.get('native_header_block_indices')
        if (isinstance(indices, list) and indices
                and all(type(index) is int and index >= 0 for index in indices)):
            headers.add(tuple(indices))
    codes = []
    if len(titles) > 1:
        codes.append('multiple_specification_titles')
    if len(headers) > 1:
        codes.append('multiple_standard_table_headers')
    return codes


def _select_rows(logical_rows, standard_page, rebuilt, page):
    page_rows = [row for row in logical_rows if row.get('page') == standard_page]
    block_codes = _standard_table_block_codes(page, page_rows)
    if block_codes:
        return [], [_row_audit(row, block_codes[0]) for row in page_rows], block_codes
    accepted, rejected = [], []
    for row in page_rows:
        reason = _rejection_for_row(row, rebuilt)
        if reason:
            rejected.append(_row_audit(row, reason))
        else:
            accepted.append(row)
    return accepted, rejected, []


def _installation_count_check(extracted, pages, record, identity, reasons):
    _, text = _verify_visual_source(extracted, pages, record, reasons, 'installation_count')
    if not isinstance(record, dict):
        return None
    if record.get('purpose') != 'project_cabinet_installation_count':
        _reason(reasons, 'installation_count_purpose_mismatch')
    quantity = record.get('quantity')
    if (type(quantity) is not int or quantity != 1
            or record.get('unit') != 'шт'
            or record.get('literal_quantity') != '1'
            or record.get('literal_unit') != 'шт'):
        _reason(reasons, 'installation_count_not_explicit_single_piece')
    literal_text = record.get('literal_text')
    if _cabinet_identity(literal_text or '') != identity:
        _reason(reasons, 'installation_count_identity_mismatch')
    return {'literal_text': literal_text,
            'literal_quantity': record.get('literal_quantity'),
            'literal_unit': record.get('literal_unit'),
            'raw_ocr_quantity': record.get('raw_ocr_quantity'),
            'read_quantity': quantity, 'unit': record.get('unit'),
            'purpose': record.get('purpose'), 'verification': record.get('verification'),
            'page': record.get('page'), 'evidence_source': record.get('evidence_source')}


def _parent_check(extracted, pages, record, parent_number, parent_entity, reasons):
    _, text = _verify_visual_source(extracted, pages, record, reasons, 'parent_association')
    if not isinstance(record, dict):
        return None
    if not _CABINET_CALLOUT.search(text or ''):
        _reason(reasons, 'parent_cabinet_callout_missing')
    if record.get('object_role') != 'cabinet_installation':
        _reason(reasons, 'parent_role_mismatch')
    if record.get('association_type') != 'shared_leader_endpoint':
        _reason(reasons, 'parent_association_type_mismatch')
    if _parent_number(record.get('parent_reference')) != parent_number:
        _reason(reasons, 'parent_reference_mismatch')
    matches = list(_SUPPORT_LABEL.finditer(text or ''))
    labels = [match[1] for match in matches]
    if any(re.match(r'\s*(?:[-–—−/,;]|\.{1,2}|и\b|или\b|по\b)\s*(?:№\s*)?\d',
                    (text or '')[match.end():], re.I) for match in matches):
        _reason(reasons, 'parent_label_ambiguous_list_or_range')
    if len(labels) != 1:
        _reason(reasons, 'parent_label_count_mismatch' if labels else 'parent_label_missing')
    elif int(labels[0]) != int(parent_number):
        _reason(reasons, 'parent_label_mismatch')
    return {'page': record.get('page'), 'object_role': record.get('object_role'),
            'association_type': record.get('association_type'),
            'parent_reference': record.get('parent_reference'),
            'literal_labels': record.get('literal_labels'),
            'observed_label': labels[0] if len(labels) == 1 else None,
            'parent_entity_id': parent_entity}


def _validate_application(extracted, pages, row_entities, application, logical_rows,
                          by_local, rebuilt_cache):
    reasons = []
    audit = {'application_id': application.get('application_id') if isinstance(application, dict) else None,
             'status': 'rejected', 'reason_codes': reasons, 'record': application}
    if not isinstance(application, dict):
        _reason(reasons, 'application_not_object')
        return audit, []
    digest = extracted['document']['sha256']
    if application.get('document_sha256') != digest:
        _reason(reasons, 'document_sha256_mismatch')

    project_page, project_text = _verify_native_source(
        pages, application.get('project_source'), reasons, 'project_source')
    standard_page_record, standard_text = _verify_native_source(
        pages, application.get('standard_source'), reasons, 'standard_source')

    standard_page = application.get('standard_page')
    if standard_page_record is not None and standard_page != standard_page_record.get('page'):
        _reason(reasons, 'standard_page_mismatch')
    if type(standard_page) is not int or standard_page not in pages:
        _reason(reasons, 'standard_page_missing')

    project_identity, project_identity_reason = _unique_cabinet_identity(project_text)
    standard_identity, standard_identity_reason = _unique_cabinet_identity(standard_text)
    if project_identity_reason:
        _reason(reasons, 'project_' + project_identity_reason)
    if standard_identity_reason:
        _reason(reasons, 'standard_' + standard_identity_reason)
    identity = project_identity
    if project_identity and standard_identity and project_identity != standard_identity:
        _reason(reasons, 'cabinet_identity_mismatch')
    if identity is None:
        identity = standard_identity
    audit['cabinet_identity'] = list(identity) if identity else None

    if project_text is not None and not re.search(r'монтаж', project_text, re.I):
        _reason(reasons, 'project_installation_statement_missing')
    volume = _volume_check(project_text, standard_text, reasons)
    audit['volume_number'] = volume
    support_number = _support_family_check(project_text, standard_text, reasons)
    audit['support_number'] = support_number

    parent_number = _parent_number(application.get('parent_reference'))
    parent_entity = None
    if parent_number is None:
        _reason(reasons, 'parent_reference_invalid')
    else:
        entities = by_local.get(parent_number, [])
        if len(entities) != 1:
            _reason(reasons, 'parent_row_entity_' + ('ambiguous' if entities else 'missing'))
        else:
            parent_entity = entities[0]
            audit['parent_entity_id'] = parent_entity
            row = next((str(number) for number, entity in row_entities.items()
                        if entity == parent_entity), None)
            audit['parent_row'] = row

    count_audit = _installation_count_check(
        extracted, pages, application.get('installation_count'), identity, reasons)
    audit['installation_count'] = count_audit
    parent_audit = None
    if parent_number is not None:
        parent_audit = _parent_check(
            extracted, pages, application.get('parent_association'), parent_number,
            parent_entity, reasons)
    audit['parent_association'] = parent_audit

    accepted_rows, rejected_rows = [], []
    if type(standard_page) is int and standard_page in pages:
        rebuilt = rebuilt_cache.get(standard_page)
        if rebuilt is None:
            rebuilt = _rebuild_page_rows(extracted, standard_page)
            rebuilt_cache[standard_page] = rebuilt
        accepted_rows, rejected_rows, block_codes = _select_rows(
            logical_rows, standard_page, rebuilt, pages[standard_page])
        for code in block_codes:
            _reason(reasons, code)
        if not accepted_rows:
            _reason(reasons, 'no_accepted_standard_rows')
    audit['standard_rows'] = {'accepted': [_row_audit(row) for row in accepted_rows],
                              'rejected': rejected_rows}

    relations = []
    if not reasons:
        for row in accepted_rows:
            quantity = _positive_quantity(row['quantity_raw'])
            assert quantity is not None
            relations.append({
                'entity_id': parent_entity,
                'mark': row['mark_raw'],
                'quantity': float(quantity),
                'unit': row['unit_raw'],
                'relation_type': RELATION_TYPE,
                'evidence': [row, application['project_source'],
                             application['standard_source'],
                             application['installation_count'],
                             application['parent_association']],
            })
    if not reasons:
        audit['status'] = 'accepted'
    return audit, relations


def validate_standard_applications(extracted, logical_rows, row_entities, applications,
                                   *, sheet=None):
    """Validate saved standard-application records and build material relations.

    ``logical_rows`` are the reconstructed rows of this extraction;
    ``row_entities`` is the existing sheet row/entity map.  No entity, row or
    workbook cell is created here.  The return value keeps every application
    (accepted, rejected or deduplicated) for the review payload.
    """
    records = _application_records(applications)
    pages = {page.get('page'): page for page in extracted.get('pages', ())}
    entity_map, sheet = _row_identity_map(row_entities, sheet)
    if entity_map is None:
        return {'policy': POLICY, 'relation_type': RELATION_TYPE, 'relations': [],
                'applications': [{'status': 'rejected',
                                  'reason_codes': [{'code': 'row_entities_ambiguous'}],
                                  'record': record} for record in records],
                'accepted': 0, 'rejected': len(records), 'deduplicated': 0}
    document_prefix = extracted['document']['sha256'][:12]
    by_local = defaultdict(list)
    for entity in entity_map.values():
        match = _LOCAL_ENTITY.fullmatch(entity or '')
        if match and match[1].lower() == document_prefix:
            by_local[match[2]].append(entity)

    # Exactly one application parent per cabinet identity; never pick between
    # competing parents.  For one identity+parent, two distinct saved proofs are
    # an unresolved conflict: reject every record rather than trusting order.
    # Only exact semantic duplicates (application_id differs) may deduplicate.
    groups = defaultdict(list)
    keys = [_application_key(record) if isinstance(record, dict) else _canonical(record)
            for record in records]
    for index, record in enumerate(records):
        identity = _identity_hint(record)
        if identity is not None:
            groups[(record.get('document_sha256'), identity)].append(index)
    overrides = {}
    for indexes in groups.values():
        parents = {_parent_number(records[index].get('parent_reference')) for index in indexes}
        if len(parents) > 1:
            for index in indexes:
                overrides[index] = ('rejected', 'competing_application_parent')
            continue
        if len({keys[index] for index in indexes}) > 1:
            for index in indexes:
                overrides[index] = ('rejected', 'conflicting_application_proofs')
            continue
        for index in indexes[1:]:
            overrides[index] = ('deduplicated', 'identical_application_record')

    rebuilt_cache = {}
    audits, relations = [], []
    accepted = rejected = deduplicated = 0
    for index, record in enumerate(records):
        audit, application_relations = _validate_application(
            extracted, pages, entity_map, record, logical_rows, by_local, rebuilt_cache)
        audit['record'] = record
        if index in overrides:
            status, code = overrides[index]
            audit['status'] = status
            audit.setdefault('reason_codes', []).append({'code': code})
            application_relations = []
        if audit['status'] == 'accepted':
            accepted += 1
            relations.extend(application_relations)
        elif audit['status'] == 'deduplicated':
            deduplicated += 1
        else:
            rejected += 1
        audits.append(audit)
    return {'policy': POLICY, 'relation_type': RELATION_TYPE, 'relations': relations,
            'applications': audits, 'accepted': accepted, 'rejected': rejected,
            'deduplicated': deduplicated}
