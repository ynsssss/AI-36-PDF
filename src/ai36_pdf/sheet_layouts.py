"""Registered per-sheet row blocks of the canonical workbook.

The ВЛ-6-10кВ sheet is not a wider copy of ВЛ-0,4кВ: its body is built from
merged object blocks. Row planning and semantic material slots must therefore
agree on the same anchors, and neither may infer coordinates from the other
sheet's layout.
"""

SHEET_ROW_PLANS = {
    'ВЛ-0,4кВ': {'project_row': 4, 'conductor_row': None, 'support_rows': None},
    # ВЛ-6-10кВ registers one merged block per support group; rows inside a
    # group stay free for material slots. Equipment blocks are merged at
    # 6-11 (coordinate sub-slots 6/8/10) and the single row 12.
    'ВЛ-6-10кВ': {'project_row': 4, 'conductor_row': 5,
                  'support_rows': (13, 29, 45, 60, 61), 'skip_merged_cells': True},
}

EQUIPMENT_ROW_SLOTS = {'ВЛ-6-10кВ': (6, 12)}
