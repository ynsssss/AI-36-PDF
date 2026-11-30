"""Derive local object counts from reconciled, repeated plan inventories."""
from collections import defaultdict
import re


def enumerated_support_counts(plan_labels, logical_rows):
    """Count distinct positioned IDs; never divide a total or infer from a noun.

    Require two complete agreeing plans and a readable installation total for
    the same support assembly. Raw aggregate units (including unreadable OCR)
    are retained, not normalized: the exported count is of enumerated IDs,
    not a conversion of the aggregate quantity or its units.
    """
    by_mark = defaultdict(dict)
    for number, labels in plan_labels.items():
        marks = {mark for mark, _, _ in labels}
        if len(marks) != 1:
            return {}
        by_mark[next(iter(marks))][number] = labels
    result = {}
    for mark, inventory in by_mark.items():
        pages = defaultdict(set)
        positions = defaultdict(set)
        for number, labels in inventory.items():
            for _, page, span in labels:
                pages[page['page']].add(number)
                positions[page['page'], number].add(tuple(span['bbox_px']))
        if (len(pages) < 2 or any(ids != set(inventory) for ids in pages.values())
                or any(len(boxes) != 1 for boxes in positions.values())):
            continue
        matching = [r for r in logical_rows
                    if re.match(r'^Установка\s+опор\s+ВЛ', r.get('description_raw', ''), re.I)
                    and re.search(r'\(' + re.escape(mark) + r'\)',
                                  r['description_raw'].upper().replace('P', 'П'))]
        if (not matching or any(r.get('status') != 'readable'
                or not r.get('quantity_evidence')
                or str(r.get('quantity_raw', '')).strip() != str(len(inventory))
                or str(r.get('unit_raw', '')).strip().lower() in {'м', 'm', 'км', 'km'}
                for r in matching)):
            continue
        evidence = [label for labels in inventory.values() for label in labels]
        raw = {'enumerated_ids': sorted(inventory), 'plan_pages': sorted(pages),
               'aggregate_quantity_raw': [r['quantity_raw'] for r in matching],
               'aggregate_unit_raw': [r.get('unit_raw') for r in matching],
               'rule': 'distinct_plan_object_count_reconciled_v1',
               'meaning': 'one distinct positioned local ID, not pole count or divided aggregate'}
        for number in inventory:
            result[f'support:plan:{number}'] = {'value': 1, 'raw': raw,
                                               'labels': evidence, 'rows': matching}
    return result
