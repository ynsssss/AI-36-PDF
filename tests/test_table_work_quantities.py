from copy import deepcopy

from ai36_pdf.project_document_facts import extract_project_facts
from ai36_pdf.table_work_quantities import attach_model_references, ROLE
from ai36_pdf.work_grid import releasable_operation


def _block(text, y, left=10, right=300, height=10):
    return text, (left, y, right, y + height)


def _page(rows, section='Строительные работы ВЛИ-0.4кВ',
          title='Ведомость объемов работ', header=None):
    header = header or '№\nп/п\nНаименование\nЕд.\nизм.\nКоличество\nПримечания'
    blocks = [_block(title, 10, height=20), _block(header, 35, height=40), _block(section, 85)]
    for index, (position, name, unit, quantity) in enumerate(rows):
        blocks.append(_block(f'{position}\n {name}\n{unit}\n{quantity}', 105 + index * 16))
    return blocks


def _extract(pages, routes=()):
    document = {'document': {'sha256': 'a' * 64, 'page_count': len(pages)}, 'pages': []}
    index = {}
    for page, blocks in pages.items():
        native = [{'text': text, 'bbox_pt': box} for text, box in blocks]
        document['pages'].append({'page': page, 'render': {'dpi': 72},
                                  'native_text': {'status': 'usable', 'blocks': native}})
        for i, block in enumerate(native):
            ref = f'p{page}:native_text:{i}'
            index[ref] = {'page': page, 'method': 'native_text',
                          'text': block['text'], 'box': block['bbox_pt']}
    before = deepcopy((document, routes, index))
    facts = extract_project_facts(document, routes, index)
    assert before == (document, routes, index)
    assert all(f['refs'] and set(f['refs']) <= index.keys() for f in facts)
    return facts


def _vor(facts):
    return [f for f in facts if f.get('role') == ROLE]


def _review(field, raw, refs, owner='route:17d49bf04e4f788cbc48',
            proposal_id='R004-P0032', position=32):
    return [{'item': {'owner_id': owner, 'field': field, 'raw': raw, 'refs': refs},
             'position': position, 'proposal_id': proposal_id,
             'batch_request_sha256': 'b' * 64}]


def test_vor_row_keeps_named_unit_and_quantity_separately():
    facts = _vor(_extract({42: _page([
        (7, 'Повторное заземление нулевого провода', 'шт.', 12),
        (8, 'Заземление опор', 'шт.', 5),
    ])}))
    by_position = {f['proof']['position']: f for f in facts}
    assert by_position[7]['field'] == 'Повторное заземление нулевого провода'
    assert (by_position[7]['value'], by_position[7]['unit']) == (12, 'шт')
    assert (by_position[8]['value'], by_position[8]['unit']) == (5, 'шт')
    assert by_position[7]['owner_id'].startswith('local:vor:')
    assert by_position[7]['proof']['header_ref'] == 'p42:native_text:1'
    assert by_position[7]['proof']['row_refs'] == ['p42:native_text:3']


def test_adjacent_rows_do_not_sum_or_borrow_the_neighbour():
    facts = _vor(_extract({42: _page([
        (7, 'Повторное заземление нулевого провода', 'шт.', 12),
        (8, 'Заземление опор', 'шт.', 5),
        (9, 'Установка плаката диспетчерского наименования', 'шт.', 12),
    ])}))
    assert sorted((f['proof']['position'], f['value']) for f in facts) == [(7, 12), (8, 5), (9, 12)]
    assert len({f['owner_id'] for f in facts}) == 3
    assert not any(f['value'] == 29 for f in facts)


def test_total_and_material_rows_are_not_table_quantities():
    facts = _vor(_extract({42: _page([
        (10, 'Всего по разделу', 'шт.', 29),
        (11, 'Материал кабель силовой', 'м', 100),
        (12, 'Заземление опор', 'шт.', 5),
    ])}))
    assert [(f['proof']['position'], f['value']) for f in facts] == [(12, 5)]


def test_material_section_is_rejected_wholesale():
    facts = _vor(_extract({42: _page([
        (1, 'Кабель силовой', 'м', 100),
    ], section='Материалы')}))
    assert facts == []


def test_off_column_row_is_not_in_the_table_region():
    blocks = _page([(7, 'Повторное заземление нулевого провода', 'шт.', 12)])
    blocks[-1] = _block('7\n Повторное заземление нулевого провода\nшт.\n12', 105, left=700, right=900)
    assert _vor(_extract({42: blocks})) == []


def test_conflicting_readings_keep_provenance_but_withhold_value():
    blocks = _page([(7, 'Повторное заземление нулевого провода', 'шт.', 12)])
    blocks.append(_block('7\n Повторное заземление нулевого провода\nшт.\n13', 105, left=10, right=300))
    facts = _vor(_extract({42: blocks}))
    assert len(facts) == 1
    fact = facts[0]
    assert fact['value'] is None
    assert fact['withheld_reason']
    assert fact['conflict_values'] == [{'value': 12, 'unit': 'шт'}, {'value': 13, 'unit': 'шт'}]
    assert len(fact['refs']) == 5


def test_model_reference_is_provenance_only_and_owner_is_rejected():
    facts = _vor(_extract({42: _page([
        (7, 'Повторное заземление нулевого провода', 'шт.', 12),
    ])}))
    fact = facts[0]
    row_ref = fact['proof']['row_refs'][0]
    updated, report = attach_model_references(facts, _review(fact['field'], '12 шт.', [row_ref]))
    assert updated[0]['value'] == 12 and updated[0]['owner_id'] == fact['owner_id']
    assert updated[0]['model_refs'][0]['owner_accepted'] is False
    assert report['matched_model_refs'] == 1
    assert report['rejected_owners'][0]['owner_claimed'] == 'route:17d49bf04e4f788cbc48'
    assert report['facts'] == 1


def test_duplicate_model_references_do_not_duplicate_the_number():
    facts = _vor(_extract({42: _page([
        (7, 'Повторное заземление нулевого провода', 'шт.', 12),
    ])}))
    row_ref = facts[0]['proof']['row_refs'][0]
    review = _review(facts[0]['field'], '12 шт.', [row_ref], proposal_id='R004-P0032', position=32)
    review += _review(facts[0]['field'], '12 шт.', [row_ref], proposal_id='R004-P0032b', position=32)
    updated, report = attach_model_references(facts, review)
    assert len(_vor(updated)) == 1
    assert updated[0]['value'] == 12
    assert len(updated[0]['model_refs']) == 2
    assert report['matched_model_refs'] == 2
    assert report['facts'] == 1


def test_wrong_or_adjacent_object_does_not_attach_a_reference():
    facts = _vor(_extract({42: _page([
        (7, 'Повторное заземление нулевого провода', 'шт.', 12),
        (8, 'Заземление опор', 'шт.', 5),
    ])}))
    row7 = next(f for f in facts if f['proof']['position'] == 7)['proof']['row_refs'][0]
    updated, report = attach_model_references(facts, _review('Заземление опор', '12 шт.', [row7]))
    assert report['matched_model_refs'] == 0
    assert not any(f.get('model_refs') for f in updated)


def test_separate_positive_row_is_available_locally_and_by_reference():
    facts = _vor(_extract({42: _page([
        (8, 'Заземление опор', 'шт.', 5),
    ])}))
    assert [(f['value'], f['unit']) for f in facts] == [(5, 'шт')]
    row_ref = facts[0]['proof']['row_refs'][0]
    updated, report = attach_model_references(facts, _review('Заземление опор', '5 шт.', [row_ref],
                                                            proposal_id='R004-P0033', position=33))
    assert updated[0]['value'] == 5
    assert report['matched_model_refs'] == 1
    assert updated[0]['model_refs'][0]['proposal_id'] == 'R004-P0033'


def _table(rows, *, title='Ведомость объемов работ', section=None, leading=None):
    blocks = [_block(title, 10, height=20),
              _block('№\nп/п\nНаименование\nЕд.\nизм.\nКоличество\nПримечания', 35, height=40)]
    y = 85
    if section:
        blocks.append(_block(section, y)); y += 20
    if leading:
        blocks.append(_block(leading, y)); y += 20
    for position, name, unit, quantity in rows:
        blocks.append(_block(f'{position}\n {name}\n{unit}\n{quantity}', y, height=14))
        y += 22
    return blocks


def test_continuation_line_completes_the_caption():
    blocks = _table([(8, 'Монтаж комплекта разъединителя РЛНД-10,', 'компл.', 1)])
    blocks.append(_block('с применением АГП', blocks[-1][1][3] + 3))
    facts = _vor(_extract({42: blocks}))
    assert [f['field'] for f in facts] == [
        'Монтаж комплекта разъединителя РЛНД-10, с применением АГП']
    assert len(facts[0]['proof']['row_refs']) == 2


def test_title_scopes_a_table_that_opens_with_a_row():
    blocks = _table([(19, 'Монтаж шкафа РУ-0.4кВ', 'шт.', 2)],
                    title='Ведомость объемов работ (продолжение)')
    facts = _vor(_extract({42: blocks}))
    assert [f['proof']['section_from_title'] for f in facts] == [True]
    assert facts[0]['proof']['section'] == 'Ведомость объемов работ (продолжение)'


def test_leading_scope_line_scopes_a_table_without_a_section():
    blocks = _table([(1, 'Монтаж ж/б стойки СВЗ 105 под СТП', 'шт.', 1)],
                    title='Ведомость объемов работ (начало)',
                    leading='Монтаж СТП 10/0.4кВ')
    facts = _vor(_extract({42: blocks}))
    assert [f['proof']['scope_from_leading'] for f in facts] == [True]
    assert facts[0]['proof']['section'] == 'Монтаж СТП 10/0.4кВ'


def test_material_heading_blocks_the_title_fallback():
    blocks = _table([(1, 'Монтаж шкафа РУ-0.4кВ', 'шт.', 2)])
    blocks.append(_block('Материалы', 130))
    blocks.append(_block('2\n Кабель силовой\nм\n100', 150, height=14))
    assert _vor(_extract({42: blocks})) == []


def test_commissioning_rows_keep_literal_estimate_units():
    blocks = _table([
        (2, 'Проверка наличия цепи между заземлителями и заземленными элементами',
         '100 точек', '0.05'),
        (3, 'Измерение сопротивления растеканию тока контура с диагональю до 20м',
         'изм.', 1),
        (7, 'Испытание аппарата коммутационного напряжением: до 1кВ (рубильник)',
         'исп.', 1),
        (1, 'Измерение сопротивления растеканию тока: заземлятеля', '1 линия', 14),
    ], title='Ведомость объемов работ (окончание)',
        section='Пусконаладочные работы СТП 10/0.4кВ')
    facts = _vor(_extract({39: blocks}))
    assert sorted((f['proof']['position'], f['value'], f['unit']) for f in facts) == [
        (1, 14, '1 линия'),
        (2, 0.05, '100 точек'),
        (3, 1, 'изм'),
        (7, 1, 'исп'),
    ]


def test_only_self_named_operations_are_released():
    assert releasable_operation('Измерение сопротивления изоляции мегаомметром')
    assert releasable_operation('Испытание аппарата коммутационного')
    assert releasable_operation('Проверка наличия цепи между заземлителями')
    assert not releasable_operation('Трансформатор силовой трехфазный маслянный')
    assert not releasable_operation('Выключатель трехполюсный напряжением до 1кВ')
