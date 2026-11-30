"""Preserve warnings separately from mapped cell values during v11 placement."""
import runpy
from pathlib import Path
import pytest

carry = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/place_v11_from_v10.py'))['carry_comments']
layout = {'sheets': {'VL': {'allowed_write_cells': ['A4','B10'], 'notes': {'document_rows': [10]}}}}


def test_blank_comments_not_duplicated_and_moved_warning_follows_note():
    base = {('VL','A4'): 'template'}
    annotations, expected = carry(base, base, {('VL','A4'): 'template\nreview', ('VL','B10'): 'warning'}, {('VL','B10'): 'B124'}, layout)
    assert annotations == [{'sheet':'VL','cell':'A4','comment':'review'}, {'sheet':'VL','cell':'B124','comment':'warning'}]
    assert expected == {('VL','A4'): 'template\nreview', ('VL','B124'): 'warning'}


def test_document_comment_without_destination_refused():
    with pytest.raises(ValueError, match='unmapped document comment'):
        carry({}, {}, {('VL','B10'): 'warning'}, {}, layout)
