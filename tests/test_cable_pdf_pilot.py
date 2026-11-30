"""Native text pilot: keep both measures in the scope of one cable block."""
from copy import deepcopy

import pytest

from ai36_pdf.cable_pdf import _readings


def native(text):
    return {'pages': [{'page': 1, 'native_text': {'status': 'usable', 'blocks': [
        {'text': text, 'bbox_pt': [40, 40, 250, 120]}]}}]}


BLOCK = ('Проектируемая КЛ 6 кВ\nМарка кабеля: АПвПу2г 1х240/25\n'
         'Протяженность по трассе: 0,38 км\nПротяженность кабеля: 412 м')


def test_one_cable_and_two_independent_measures():
    source, values = _readings(native(BLOCK))
    assert source['raw_text'] == BLOCK and source['page'] == 1
    assert values['cable.route_km'] == ('0,38 км', 'км', 0.38)
    assert values['cable.installed_km'] == ('412 м', 'км', 0.412)
    assert values['cable.voltage_kv'] == ('6 кВ', 'кВ', 6)


@pytest.mark.parametrize('case', ['split', 'duplicate', 'unread'])
def test_no_cable_export_basis_in_ambiguous_or_incomplete_doc(case):
    document = native(BLOCK)
    page = document['pages'][0]
    if case == 'duplicate':
        document['pages'].append(dict(deepcopy(page), page=2))
    elif case == 'split':
        first, last = BLOCK.rsplit('\n', 1)
        page['native_text']['blocks'] = [dict(page['native_text']['blocks'][0], text=t) for t in (first, last)]
    else:
        document['pages'].append({'page': 2, 'native_text': {'status': 'empty', 'blocks': []}})
    with pytest.raises(ValueError):
        _readings(document)
