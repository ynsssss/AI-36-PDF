"""Controlled output-only workbook extension. Never edit the registered blank."""
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from .template import _sheet_snapshot


def protected(ws, header_rows):
    return (_sheet_snapshot(ws, header_rows), {c.coordinate: (c.value, c.data_type,
            tuple(c._style or ()), c.comment.text if c.comment else None) for c in ws._cells.values()
            if c.value is not None or c.has_style or c.comment})


def extend(source, output, profile, tables):
    """Preserve every original typed cell, comment, style and registered layout."""
    w = load_workbook(source)
    original = {s.title: protected(s, profile['sheets'][s.title]['header_rows']) for s in w}
    for name, rows in tables.items():
        if name in w.sheetnames or not rows: raise ValueError('Invalid appendix: '+name)
        s = w.create_sheet(name); s.freeze_panes = 'B2'
        for row in rows:
            s.append(row)
            for c in s[s.max_row]:
                if isinstance(c.value, str):
                    if len(c.value) >= 32767: raise ValueError('Appendix cell exceeds Excel limit')
                    c.data_type = 's'
                c.alignment = Alignment(vertical='top', wrap_text=True)
                if c.row == 1: c.font = Font(bold=True, color='174A67')
        for j in range(len(rows[0])):
            s.column_dimensions[get_column_letter(j+1)].width = min(75, max(14, max(len(str(row[j] or '')) for row in rows)+2))
        s.auto_filter.ref=s.dimensions
    w.save(output); w.close(); w=load_workbook(output)
    try:
        for name,snap in original.items():
            if protected(w[name], profile['sheets'][name]['header_rows']) != snap: raise ValueError('Extension changed '+name)
        for name,rows in tables.items():
            actual = list(w[name].values)
            expected = [tuple(None if v == '' else v for v in r) for r in rows]
            if actual != expected: raise ValueError('Extension readback mismatch: '+name)
    finally: w.close()
