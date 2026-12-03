from copy import deepcopy

from ai36_pdf.form_tables import FormTable
from ai36_pdf.project_document_facts import (
    _scan_incomplete_name, _vor_scan_facts, extract_project_facts,
    releasable_operation, releasable_row)
from ai36_pdf.table_work_quantities import attach_model_references, ROLE
from ai36_pdf.work_grid import _scan_verified, _vector_verified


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


def test_a_repeated_continuation_overlay_is_not_attached_to_the_next_row():
    blocks = _table([
        (33, 'Прокладка провода СИП-2 3ģ50 по СТП в гофрированной трубе d=75мм', 'м.', 5),
    ])
    blocks.append(_block('34\n Подключение провода СИП-2 в РУ-0.4кВ\nшт.\n1',
                         blocks[-1][1][3] + 8, height=14))
    blocks.append(_block('в гофрированной трубе d=75мм', blocks[-1][1][3] + 3))
    facts = _vor(_extract({42: blocks}))
    by_position = {f['proof']['position']: f for f in facts}
    assert by_position[34]['field'] == 'Подключение провода СИП-2 в РУ-0.4кВ'
    assert by_position[33]['field'].endswith('в гофрированной трубе d=75мм')


def test_unrecognized_work_heading_closes_the_previous_section():
    blocks = _table([
        (1, 'Проверка наличия цепи между заземлителями', 'шт.', 1),
    ], section='Пусконаладочные работы СТП 10/0.4кВ')
    y = blocks[-1][1][3] + 4
    blocks.append(_block('Земляные работы', y))
    blocks.append(_block('2\n Трансформатор силовой трехфазный\nшт.\n1', y + 18, height=14))
    blocks.append(_block('3\n Монтаж шкафа РУ-0.4кВ\nшт.\n2', y + 36, height=14))
    facts = _vor(_extract({42: blocks}))
    by_position = {f['proof']['position']: f for f in facts}
    assert by_position[3]['proof']['section'] == 'Земляные работы'
    # Rows under the new sub-scope must not be read as commissioning anymore.
    assert not releasable_row(by_position[2]['proof']['section'], by_position[2]['field'])
    assert releasable_row(by_position[3]['proof']['section'], by_position[3]['field'])


def test_vor_accepts_a_loose_header_and_a_standalone_scope():
    blocks = [
        _block('Ведомость объемов работ', 10, height=20),
        _block('№\nп/п\nНаименование вида работ\nЕд. изм.\nКол.\nПримечание', 32, height=40),
        _block('Монтаж', 80),
        _block('1\n Монтаж шкафа ВЩУ на Ж/Б опоре ВЛ\nшт.\n1', 100, height=14),
        _block('2\n Прокладка провода СИП-4 4х16 по Ж/Б опоре\nм\n5,5', 122, height=14),
    ]
    facts = _vor(_extract({45: blocks}))
    assert [(f['proof']['section'], f['proof']['position'], f['value'], f['unit'])
            for f in facts] == [('Монтаж', 1, 1, 'шт'), ('Монтаж', 2, 5.5, 'м')]


def test_vector_verification_compares_sections_case_insensitively():
    fact = {
        'role': 'work.table_quantity',
        'field': 'Монтаж шкафа ВЩУ на Ж/Б опоре ВЛ',
        'value': 1,
        'unit': 'шт',
        'proof': {'header_ref': 'p45:native_text:0', 'position': 1,
                  'section': 'Монтаж', 'row_box': [10, 86, 250, 96]},
    }
    form = FormTable(
        table_id='p45:table:1', page=45, kind='spec', source='vector',
        bbox=(10, 30, 250, 100), header=[],
        columns={'pos': 0, 'name': 1, 'unit': 2, 'qty': 3},
        rows=[[
            {'text': None, 'box': (10, 64, 250, 76)},
            {'text': 'Монтаж', 'box': None},
            {'text': None, 'box': None},
            {'text': None, 'box': None},
        ], [
            {'text': '1', 'box': (10, 86, 30, 96)},
            {'text': 'Монтаж шкафа ВЩУ на Ж/Б опоре ВЛ', 'box': (30, 86, 200, 96)},
            {'text': 'шт.', 'box': (200, 86, 220, 96)},
            {'text': '1', 'box': (220, 86, 250, 96)},
        ]],
    )
    assert _vector_verified(fact, [form]) is True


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
    assert releasable_operation('Повторное заземление нулевого провода')
    assert releasable_operation('Гробарка наличия цепи между заземлителями')
    assert not releasable_operation('Трансформатор силовой трехфазный маслянный')
    assert not releasable_operation('Выключатель трехполюсный напряжением до 1кВ')


def test_installation_verbs_are_released_as_operations():
    assert releasable_operation('спуск по телу опоры - круг стальной d=10мм')
    assert releasable_operation('Разводка по устройствам и подключение жил кабелей')
    assert releasable_operation('Прокладка провода СИП-2 3ģ50+1 ģ54,6+1 ģ16 по СТП')
    assert releasable_operation('Подключение провода СИП-2 в РУ-0.4кВ')


def test_a_multiplication_sign_in_the_mark_does_not_block_the_operation():
    assert releasable_operation('Подвес провода СИП-2 3ģ50+1 ģ54,6+1 ģ16 с применением АГП')
    assert not releasable_operation('Монтаж опоры \ufffd')


def test_equipment_rows_are_released_only_in_a_commissioning_section():
    equipment = 'Трансформатор силовой трехфазный маслянный двухобмоточный'
    assert releasable_row('Пусконаладочные работы СТП 10/0.4кВ', equipment)
    assert releasable_row('Пуско-наладочные работы B/-0,4KB', equipment)
    assert not releasable_row('Строительно-монтажные работы ВЛИ-0,4кВ', equipment)
    assert not releasable_row('Пусконаладочные работы', 'Итого по разделу')
    assert not releasable_row('Пусконаладочные работы', 'Материалы и оборудование')
    assert releasable_row('Пусконаладочные работы', 'Монтаж аппарата')


def test_commissioning_equipment_fact_explains_it_is_not_an_operation():
    blocks = _table(
        [(1, 'Трансформатор силовой трехфазный', 'шт.', 1)],
        section='Пусконаладочные работы СТП 10/0.4кВ')
    facts = _vor(_extract({42: blocks}))
    assert [(f['value'], f['unit']) for f in facts] == [(1, 'шт')]
    assert 'названо оборудование' in facts[0]['condition']


def _scan_cell(text, conf=0.9, x=0, y=0):
    return {'text': text, 'conf': conf, 'box': (x, y, x + 20, y + 10), 'alts': []}


def _scan_row(position, name, unit, qty, *, position_conf=0.9, name_conf=0.9,
              unit_conf=0.9, qty_conf=0.9, y=0):
    return [_scan_cell(position, position_conf, 0, y),
            _scan_cell(name, name_conf, 20, y),
            _scan_cell(unit, unit_conf, 200, y),
            _scan_cell(qty, qty_conf, 250, y), None]


def _scan_form(rows, *, table_id='p36:raster:0', continuation=False, kind='spec'):
    header = ([None] * 5 if continuation else
              [None, _scan_cell('Наименование'), _scan_cell('Ед. изм.'),
               _scan_cell('Кол-во'), None])
    return FormTable(table_id=table_id, page=36, kind=kind, source='raster',
                     bbox=(0, 0, 300, 220), header=header,
                     columns={'name': 1, 'unit': 2, 'qty': 3}, rows=rows,
                     continuation=continuation)


def _scan_document():
    return {'pages': [{
        'page': 36, 'render': {'dpi': 72},
        'native_text': {'status': 'empty', 'blocks': []},
        'ocr': {'blocks': [{'text': 'Ведомость объемов работ',
                            'bbox_px': [10, 10, 300, 20]}]},
    }]}


def test_scan_vor_publishes_gated_rows_and_skips_group_rows():
    rows = [
        _scan_row('', 'Монтажные работы ВЛИ-0,4кВ', '', ''),
        _scan_row('', 'Установка опор, всего, из них:', '', ''),
        _scan_row('2', 'Монтаж одностоечных ж/б опор', 'шт', '2'),
        _scan_row('', 'Заземление опор, в том числе:', '', '2'),
    ]
    form = _scan_form(rows)
    facts = list(_vor_scan_facts(_scan_document(), {}, [form]))
    assert [(f['proof']['position'], f['value'], f['unit']) for f in facts] == [
        (2, 2, 'шт')]
    assert facts[0]['proof']['section'] == 'Монтажные работы ВЛИ-0,4кВ'
    assert _scan_verified(facts[0], {form.table_id: form})


def test_scan_vor_does_not_publish_below_confidence_gate():
    rows = [
        _scan_row('', 'Монтажные работы ВЛИ-0,4кВ', '', ''),
        _scan_row('3', 'Монтаж опор', 'шт', '2', qty_conf=0.55),
    ]
    assert list(_vor_scan_facts(_scan_document(), {}, [_scan_form(rows)])) == []


def test_scan_vor_joins_caption_continuation():
    rows = [
        _scan_row('', 'Пусконаладочные работы ВЛИ-0,4кВ', '', ''),
        _scan_row('1', 'Измерение сопротивления растеканию тока', 'изм', '3'),
        _scan_row('', 'заземлителя', '', '', name_conf=0.8),
    ]
    form = _scan_form(rows)
    facts = list(_vor_scan_facts(_scan_document(), {}, [form]))
    assert facts[0]['field'].endswith('заземлителя')
    assert len(facts[0]['proof']['continuations']) == 1
    assert _scan_verified(facts[0], {form.table_id: form})


def test_scan_continuation_grid_inherits_section():
    base = _scan_form([
        _scan_row('', 'Монтажные работы ВЛИ-0,4кВ', '', ''),
        _scan_row('2', 'Монтаж одностоечных опор', 'шт', '2'),
    ])
    continuation = _scan_form([
        _scan_row('9', 'Монтаж гофратрубы', 'м', '5'),
    ], table_id='p36:raster:1', continuation=True)
    facts = list(_vor_scan_facts(_scan_document(), {}, [base, continuation]))
    assert sorted(f['proof']['position'] for f in facts) == [2, 9]
    assert {f['proof']['section'] for f in facts} == {'Монтажные работы ВЛИ-0,4кВ'}
    assert _scan_verified(facts[1], {continuation.table_id: continuation})


def test_clipped_scan_caption_is_not_published():
    assert _scan_incomplete_name('Подвес провода (ИП-4 4х16 с АГП')
    assert _scan_incomplete_name('Проверка наличия цепи между заземлителем и')
    assert not _scan_incomplete_name(
        'Проверка наличия цепи между заземлителем и заземляемым элементом')
    rows = [
        _scan_row('', 'Монтажные работы ВЛИ-0,4кВ', '', ''),
        _scan_row('2', 'Подвес провода (ИП-4 4х16 с АГП', 'м', '40'),
        _scan_row('3', 'Монтаж одностоечных опор', 'шт', '2'),
    ]
    facts = list(_vor_scan_facts(_scan_document(), {}, [_scan_form(rows)]))
    assert [f['proof']['position'] for f in facts] == [3]


def test_scan_caption_with_low_confidence_continuation_is_not_published():
    rows = [
        _scan_row('', 'Пусконаладочные работы ВЛИ-0,4кВ', '', ''),
        _scan_row('2', 'Проверка наличия цепи между заземлителем и', 'шт', '2'),
        _scan_row('', 'заземляемым элементом', '', '', name_conf=0.44),
    ]
    assert list(_vor_scan_facts(_scan_document(), {}, [_scan_form(rows)])) == []


def test_scan_equipment_row_publishes_only_in_a_commissioning_section():
    equipment = _scan_row('1', 'Трансформатор силовой трехфазный', 'шт', '1')
    commissioning = _scan_form([
        _scan_row('', 'Пусконаладочные работы СТП 10/0.4кВ', '', ''),
        equipment,
    ])
    facts = list(_vor_scan_facts(_scan_document(), {}, [commissioning]))
    assert [(f['proof']['position'], f['value']) for f in facts] == [(1, 1)]
    construction = _scan_form([
        _scan_row('', 'Строительно-монтажные работы ВЛИ-0,4кВ', '', ''),
        equipment,
    ])
    assert list(_vor_scan_facts(_scan_document(), {}, [construction])) == []


def test_scan_unrecognized_work_heading_closes_the_previous_section():
    rows = [
        _scan_row('', 'Пусконаладочные работы СТП 10/0.4кВ', '', ''),
        _scan_row('', 'Земляные работы', '', ''),
        _scan_row('2', 'Трансформатор силовой трехфазный', 'шт', '1'),
        _scan_row('3', 'Монтаж шкафа РУ-0.4кВ', 'шт', '2'),
    ]
    facts = list(_vor_scan_facts(_scan_document(), {}, [_scan_form(rows)]))
    assert [f['proof']['position'] for f in facts] == [3]


def test_scan_non_vor_form_kind_is_not_read_as_work():
    rows = [
        _scan_row('', 'Пусконаладочные работы СТП 10/0.4кВ', '', ''),
        _scan_row('2', 'Монтаж опор', 'шт', '2'),
    ]
    for kind in ('ledger', 'tep', 'plates'):
        form = _scan_form(rows, kind=kind)
        assert list(_vor_scan_facts(_scan_document(), {}, [form])) == []


def test_scan_verification_rejects_a_changed_value():
    rows = [
        _scan_row('', 'Монтажные работы ВЛИ-0,4кВ', '', ''),
        _scan_row('2', 'Монтаж одностоечных опор', 'шт', '2'),
    ]
    form = _scan_form(rows)
    fact = list(_vor_scan_facts(_scan_document(), {}, [form]))[0]
    changed = deepcopy(fact)
    changed['value'] = 99
    assert not _scan_verified(changed, {form.table_id: form})
