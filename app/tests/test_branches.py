from ai36pipe.routes.branches import branch_routes
from ai36pipe.routes.discover import discover


def test_bounded_branch_keeps_origin_and_requires_single_supply_and_endpoint():
    def text(supply='71', pole='8'):
        return ('Строительство участка ВЛ 0,4 кВ с\n'
                f'реконструкцией ВЛ 0,4 кВ Л.2 КТП-{supply} от оп.{pole} до участка заявителя')
    cases = [text(), text(), text('72'), text(pole='9'), text('71 и КТП-72'),
             text() + '\nили до границы второго участка',
             text().replace('ВЛ 0,4 кВ Л.', 'ВЛ 10 кВ Л.')]
    got = branch_routes('a' * 64, {str(i): {'text': s} for i, s in enumerate(cases)})
    assert len(got) == len({e['id'] for e in got}) == 3
    assert [(e['start'], e['supply'], e['refs']) for e in got] == [
        ('оп.8', 'КТП-71', ['0', '1']), ('оп.8', 'КТП-72', ['2']), ('оп.9', 'КТП-71', ['3'])]
    assert all(not e['readings'] and e['scope'] == 'bounded_branch' for e in got)


def test_wrapped_branch_only_clears_its_own_occurrence():
    head = 'Строительство участка ВЛ 0,4 кВ с'
    ok = 'реконструкцией ВЛ 0,4 кВ Л.3 КТП-71 от оп.8 до участка заявителя'
    rows = {'x': {'text': '\n'.join([head, ok, head, 'неопределённым продолжением'])},
            'y': {'text': head}}
    routes, notes, _ = discover({'document': {'sha256': 'd' * 64}}, rows)
    route, = routes
    assert [(n['refs'], n['text']) for n in notes] == [(['x'], head), (['y'], head)]
    assert all(w in head + ' ' + ok for w in route['works'])


def test_context_only_headings_leave_unidentified_sibling_visible():
    label = 'Строительство ВЛИ-0,4кВ'
    rows = {'x': {'text': '\n'.join(['Наименование', 'Кол.', 'Ед. изм. Примечание', label, '1', label])},
            'y': {'text': 'проектируемая ВЛИ-0,4кВ приняты согласно региональным картам'}}
    routes, notes, _ = discover({'document': {'sha256': 'a' * 64}}, rows)
    assert not routes
    assert [(n['refs'], n['text']) for n in notes] == [(['x'], label)]


def test_feeder_without_dot_does_not_create_a_second_branch():
    text = 'Строительство участка ВЛ 0,4 кВ с реконструкцией ВЛ 0,4 кВ Л3 КТП-11 от оп.22 до участка заявителя'
    route, = branch_routes('d' * 64, {'a': {'text': text}, 'b': {'text': text.replace('Л3', 'Л.3')}})
    assert route['refs'] == ['a', 'b']
