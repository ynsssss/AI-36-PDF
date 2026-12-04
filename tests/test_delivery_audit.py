"""The delivery audit must check kilometre values and preserve literal citations."""
import runpy
from pathlib import Path

import pytest

AUDIT_PATH = Path(__file__).resolve().parents[1] / 'audit_delivery.py'
if not AUDIT_PATH.is_file():
    pytest.skip('local delivery audit script is not installed', allow_module_level=True)
AUDIT = runpy.run_path(str(AUDIT_PATH))


def test_disputed_fourteen_metres_is_detected_in_kilometre_columns():
    pattern = AUDIT['Q_RE']
    for value in ('0.014', '0,014', '0.014000', '14', '14 м'):
        assert pattern.fullmatch(value)
    assert not pattern.fullmatch('0.028')
    assert not pattern.fullmatch('1.4')


def test_material_audit_keeps_literal_row_and_inference_class():
    row = {'page': 48, 'native_block_indices': [7], 'mark_raw': 'NC 20.1',
           'raw_text': 'NC 20.1\nСкрепа\nупак\n0,08'}
    entry = {'provenance': [{'config': {'relation_type': 'verified_standard_application_join',
                                       'relation_evidence': [row]}}]}
    source, method, parent, limitation = AUDIT['literal_source'](entry, mark='NC 20.1')
    assert row['raw_text'] in source
    assert 'p48:native_text:7' in source
    assert 'межстраничный' in method and parent == 'verified_standard_application_join'


def test_normalized_value_is_not_labelled_as_literal_source_value():
    entry = {'raw_value': '0,4', 'value': 0.4,
             'provenance': [{'config': {'evidence_id': 'p1:native_text:0'}}]}
    extracted = {'pages': [{'page': 1, 'native_text': {'blocks': [{'text': 'Напряжение 0,4 кВ'}]}}]}
    source, method, _, _ = AUDIT['literal_source'](entry, extracted=extracted)
    assert 'Напряжение 0,4 кВ' in source
    assert 'нормализованное' in method
