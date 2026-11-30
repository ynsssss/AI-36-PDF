"""Native, cross-page wire extent: unit checks on the local geometry reader."""
import pytest

from ai36pipe.routes.extent import _captions, _work_rows


def _block(text, box, ref, lines):
    return {'ref': ref, 'text': text, 'box': box, 'layout': {'lines': lines}}


def _line(text, box, origin=(0, 0), direction=(0.6, 0.8)):
    return dict(bbox=box, dir=direction, spans=[dict(text=text, origin=origin, size=10)])


@pytest.mark.parametrize('case', ['valid', 'station', 'feeder', 'end', 'start', 'ambiguous_owner',
                                  'other_label', 'two_dimensions', 'wrong_angle', 'too_far', 'outside', 'downlead'])
def test_split_label_needs_one_directional_dimension_and_complete_section(case):
    text = 'Подвес провода СИП-2 3х35+1х54,6 от РУ 0,4 кВ КТП-98 Л.12 до границы участка заявителя протяженностью'
    if case == 'downlead':
        text = text.replace('Подвес провода', 'Спуск провода')
    label = _block(text, (10, 10, 130, 150), 'label', [_line(text, (10, 10, 130, 150), (24, 26))])
    dimension = _block('L=82,5м', (40, 59, 70, 89), 'dim', [_line('L=82,5м', (40, 59, 70, 89), (45, 71))])
    owner = dict(id='test-route', kind='ВЛ', voltage=0.4, supply='КТП-98', feeder='Л.12',
                 start='РУ 0,4 кВ КТП-98', end='граница участка заявителя')
    if case in ('station', 'feeder', 'end', 'start'):
        k, v = {'station': ('supply', 'КТП-9'), 'feeder': ('feeder', 'Л.1'), 'end': ('end', 'опора №2'),
                'start': ('start', 'РУ 6 кВ КТП-98')}[case]
        owner[k] = v
    if case == 'wrong_angle':
        dimension['layout']['lines'][0]['dir'] = (1, 0)
    if case == 'too_far':
        dimension['layout']['lines'][0]['spans'][0]['origin'] = (45, 100)
    if case == 'outside':
        dimension['box'] = (140, 59, 170, 89)
    blocks, routes = [label, dimension], [owner]
    if case == 'ambiguous_owner':
        routes.append(dict(owner, id='other'))
    if case == 'two_dimensions':
        blocks.append(dict(dimension, ref='second', text='L=18м'))
    if case == 'other_label':
        blocks.append(dict(label, ref='other', text='Соседний участок'))
    found = list(_captions(blocks, routes))
    if case == 'valid':
        assert len(found) == 1 and float(found[0][3]) == 0.0825 and found[0][4] == ['label', 'dim']
    else:
        assert not found


@pytest.mark.parametrize('case', ['valid', 'route_total', 'wrong_column', 'wrong_unit',
                                  'missing_group', 'shifted_number'])
def test_independent_work_quantity_needs_its_semantic_row_and_column(case):
    title = _block('Ведомость объемов работ', (40, 5, 80, 10), 'title', [])
    heads = [('№', 5, 12), ('п/п', 4, 13), ('Наименование', 38, 64), ('Ед.', 76, 84), ('изм.', 76, 86),
             ('Количество', 93, 109), ('Примечания', 120, 139)]
    header = _block('header', (4, 19, 139, 29), 'header',
                    [_line(t, (a, 19, b, 29)) for t, a, b in heads])
    group = _block('Строительные работы ВЛИ-0,4кВ', (40, 31, 85, 40), 'group', [])
    name = 'Строительная длина ВЛИ' if case == 'route_total' else 'Подвес провода СИП-2 3х35+1х54,6'
    x = 125 if case == 'wrong_column' else 100
    y = 70 if case == 'shifted_number' else 55
    row = _block('row', (6, 50, 108, 80), 'work',
                 [_line('9', (6, 50, 10, 58)), _line(name, (18, 50, 74, 58)),
                  _line('шт.' if case == 'wrong_unit' else 'м', (76, 50, 83, 58)),
                  _line('82,5', (x, y, x + 4, y + 8))])
    if case == 'missing_group':
        group['text'] = 'Существующие ВЛИ-0,4кВ'
    found = list(_work_rows([title, header, group, row]))
    if case == 'valid':
        assert len(found) == 1 and float(found[0][2]) == 0.0825
    else:
        assert not found
