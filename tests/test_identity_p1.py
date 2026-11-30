import pytest

from ai36_pdf.discovery import validate_discovery_response
from ai36_pdf.support_identity import line_marks, support_mentions, support_number


@pytest.mark.parametrize('raw,number', [('№99–102', None), ('№99-102', None),
    ('№108/1', '108/1'), ('№108/2', '108/2'), ('№7 / склад', '7'),
    ('No77', '77'), ('N°77', '77'), ('№77', '77')])
def test_support_mention_does_not_take_range_prefix(raw, number):
    assert support_mentions(f'Опора {raw}') == ({number} if number else set())


def test_discovery_accepts_spaced_slash_but_not_wrong_label():
    ref = 'p1:ocr:0'
    records = [{'evidence_id': ref, 'text': 'Опора №7 / склад'}]
    def item(label):
        return {'entity_type': 'support', 'entity_label': label, 'existing': 'unknown',
                'field_key': 'support.drawing_label', 'raw_value': label, 'unit': None,
                'evidence_refs': [ref]}
    valid = item('№7')
    result = validate_discovery_response({'items': [valid, item('№70')], 'questions': []}, records)
    assert result[0]['items'] == [valid]
    assert support_number('№108/1') != support_number('№108/2')


def test_same_line_number_with_different_supply_objects():
    a = line_marks('ВЛ 0,4 кВ Л.1 КТП-7070')
    assert a == line_marks('ВЛ-0.4 кВ л.01 КТП - 7070')
    assert a.isdisjoint(line_marks('ВЛ 0,4 кВ Л.1 КТП-7071'))
    assert a.isdisjoint(line_marks('ВЛ 0,4 кВ Л.1 СТП-7070'))
    assert a.isdisjoint(line_marks('КЛ 0,4 кВ Л.1 КТП-7070'))
