"""Compact representation retains every literal and locator, not engineering resolution."""
import copy
from ai36_pdf.notes import (compact_allocation_notes, partition_empty_field_diagnostics,
                            partition_material_note_furniture)


def note(identity, raw, page: int | None = 2, reason='aggregate_specification_without_support_matrix', parent=None):
    return {'note_id': identity, 'source_id': identity, 'source_ids': [identity],
            'document_sha256': 'a' * 64, 'source_position': {'page': page, 'block_indices': [int(identity)]},
            'evidence_refs': [{'document_sha256': 'a' * 64, 'page': page, 'block_indices': [int(identity)]}],
            'reason': reason, 'parent_entity_id': parent, 'representation_kind': 'uncertainty',
            'raw_text': raw, 'text': raw}


def test_document_allocation_notes_compact_without_losing_evidence_or_mutating_input():
    source = [note('1', 'NC 20.1 — 0,08 упак.'), note('2', 'Труба — 1,5 м')]
    old = copy.deepcopy(source)
    result = compact_allocation_notes(source)
    assert source == old
    assert len(result) == 1
    combined = result[0]
    assert combined['parent_entity_id'] is None
    assert combined['source_ids'] == ['1', '2']
    assert combined['evidence_refs'] == [source[0]['evidence_refs'][0], source[1]['evidence_refs'][0]]
    assert all(item['raw_text'] in combined['raw_text'] for item in source)
    assert combined['source_position']['block_indices'] == [1, 2]
    assert combined['compacted_note_ids'] == ['1', '2']


def test_conflicts_object_notes_and_other_pages_are_not_folded_together():
    source = [note('1', 'Материал A'), note('2', 'Материал B'),
              note('3', 'Количество 1 или 4', reason='quantity_conflict'),
              note('4', 'Материал C', parent='support:1'), note('5', 'Материал D', page=3)]
    result = compact_allocation_notes(source)
    assert len(result) == 4
    assert source[2] in result and source[3] in result and source[4] in result
    assert compact_allocation_notes(result) == result


def test_empty_template_placeholders_are_diagnostics_but_source_unknowns_stay():
    placeholder = note('1', 'Поле: марка. Подтверждённый исходный текст/значение не установлен; уровень документа.', page=None)
    placeholder['source_position']['field_header'] = 'марка'
    actual = note('2', 'Нечитаемая марка СИП-?', reason='source_missing')
    actual_with_header = note('3', 'Варианты: 23 / 28 м', page=None, reason='source_conflict')
    actual_with_header['source_position']['field_header'] = 'длина'
    kept, archived = partition_empty_field_diagnostics([placeholder, actual, actual_with_header])
    assert kept == [actual, actual_with_header]
    assert archived[0]['note_id'] == placeholder['note_id']
    assert archived[0]['diagnostic_code'] == 'empty_template_field_without_source'


def test_unparsed_rows_are_page_compacted_but_not_resolved():
    source = [note('1', 'Провод — количество не прочитано', reason='unparsed_table_position'),
              note('2', 'Скрепа — 0,08 упак.', reason='unparsed_table_position')]
    result = compact_allocation_notes(source)
    assert len(result) == 1
    assert all(n['raw_text'] in result[0]['raw_text'] for n in source)
    assert result[0]['reason'] == 'unparsed_table_position'
    assert result[0]['parent_entity_id'] is None


def test_large_page_group_has_bounded_preview_and_full_audit():
    source = [note(str(i), 'фрагмент распознавания') for i in range(1, 70)]
    source += [note('70', 'Сталь круглая Ф16 длиной 3000 мм'),
               note('71', 'Сталь круглая Ф10 длиной 10000 мм')]
    [preview] = compact_allocation_notes(source)
    assert len(preview['text'].splitlines()) <= 6
    assert max(map(len, preview['text'].splitlines())) <= 68
    assert 'Сталь круглая Ф16 длиной 3000 мм' in preview['text']
    assert 'Сталь круглая Ф10 длиной 10000 мм' in preview['text']
    assert 'в примечании Excel' in preview['text']
    assert preview['compacted_note_ids'] == [n['note_id'] for n in source]
    assert preview['evidence_refs'] == [n['evidence_refs'][0] for n in source]
    assert all(n['raw_text'] in preview['raw_text'] for n in source)


def test_exact_ocr_frame_labels_are_archived_but_ambiguous_values_are_kept():
    source = [note('1', 'Изм. Кол.уч.'), note('2', 'Лист№°док.Подпись'),
              note('3', 'Формат A4'), note('4', 'Лист'), note('5', '1,58'),
              note('6', 'Формат A4 — 10 шт.'), note('7', 'Изм. Кол.уч.', parent='support:1')]
    kept, archived = partition_material_note_furniture(source)
    assert kept == source[3:]
    assert [{k: v for k, v in n.items() if k != 'diagnostic_code'} for n in archived] == source[:3]
