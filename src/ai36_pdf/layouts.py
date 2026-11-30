"""Golden ТЭП table layout for the real Chulpanovo page 22.

Edges were read from the 150 DPI render bboxes: columns are N | name | unit |
value, rows are the header band followed by the three indicator rows. The
layout is explicit on purpose — a grid is never inferred from the document.
"""

TEP_P22_LAYOUT = {
    "table_id": "chulp_p22_tep_indicators",
    "x_edges": [140, 190, 940, 1080, 1200],
    "y_edges": [800, 850, 889, 926, 960],
    "columns": [
        {"key": "n", "type": "decimal"},
        {"key": "name", "type": "text"},
        {"key": "unit", "type": "unit"},
        {"key": "value", "type": "decimal"},
    ],
}
