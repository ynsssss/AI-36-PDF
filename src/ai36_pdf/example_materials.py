"""Exact, uniquely observed category correspondences, not an inferred catalogue."""
from .decision_rules import load_supplemental_policy


def normalize_example_mark(value):
    """User-approved normalization: no punctuation or alphabet folding."""
    return ' '.join(str(value).split()).casefold()


def example_mapping(mark, *, register=None):
    register = load_supplemental_policy('example_materials.v1.json') if register is None else register
    matches = [entry for entry in register['entries']
               if normalize_example_mark(mark) in {normalize_example_mark(m) for m in entry['marks']}]
    categories = {entry['category'] for entry in matches}
    if len(categories) != 1:
        return None
    return {'category': next(iter(categories)), 'evidence': [entry['evidence'] for entry in matches],
            'rule_id': 'materials.exact-example-mappings'}
