"""Read ruled form tables (vector or scanned) as cell-level evidence.

The module only reports what a drawn grid and its cells contain: table kind,
header columns, row values, per-cell confidence and a stable cell reference.
Fact meaning is decided by the caller (``project_document_facts``), exactly as
with the text-block readers.

Two sources are merged:

* ``borders.detect_tables`` for native vector grids;
* ``table_cells.viewer_records`` for scans whose text layer holds only the
  title-block stamps.

A cell reference has the shape ``p12:table:3:r4c2`` (or ``p12:raster:0:r4c2``)
and resolves to the same ``{ref, page, text, box, method}`` record the rest of
the pipeline uses for evidence.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import pymupdf

from .borders import detect_tables
from .table_cells import viewer_records

# Confidence below this is not published as a confirmed reading.
REVIEW_CONFIDENCE = 0.6

# Title wording selects the reader. A table is admitted by its caption and its
# drawn header, never by page number or table position.
_TITLES = (
    ('tep', re.compile(
        r'(?:технико[-– ]экономические\s+показатели|ТЭП)\b', re.I)),
    ('ledger', re.compile(r'ведомость\s+опор\b', re.I)),
    ('work_scope', re.compile(r'ведомость\s+объ[её]мов\s+работ\b', re.I)),
    ('plates', re.compile(r'плакат', re.I)),
)


def _fold(text: str) -> str:
    value = (text or '').casefold().replace('ё', 'е')
    value = re.sub(r'[^0-9a-zа-я]+', ' ', value)
    return re.sub(r'\s+', ' ', value).strip()


def _cell(cell: Any) -> dict[str, Any] | None:
    if not isinstance(cell, dict):
        return None
    text = ' '.join(str(cell.get('text') or '').split())
    box = cell.get('bbox_pt')
    if not text or not box or len(box) != 4:
        return None
    conf = cell.get('conf')
    return {
        'text': text,
        'box': tuple(float(v) for v in box),
        'conf': float(conf) if isinstance(conf, (int, float)) else None,
        'alts': cell.get('alts') or [],
    }


def _row(row: Any) -> list[dict[str, Any] | None]:
    if not isinstance(row, dict):
        return []
    return [_cell(cell) for cell in row.get('cells') or ()]


def _column(header: list[dict[str, Any] | None]) -> dict[str, int]:
    """Match a header row to column roles, tolerating clipped OCR headers."""
    columns: dict[str, int] = {}
    for index, cell in enumerate(header):
        if not cell:
            continue
        text = _fold(cell['text'])
        if 'name' not in columns and ('наимен' in text or 'показател' in text):
            columns['name'] = index
        elif 'unit' not in columns and 'измер' in text:
            columns['unit'] = index
        elif 'unit' not in columns and re.fullmatch(r'(?:ед|ед изм)', text):
            columns['unit'] = index
        elif 'qty' not in columns and (
                'количест' in text or re.search(r'\bкол\b|\bкол во\b', text)):
            columns['qty'] = index
        elif 'pos' not in columns and (
                text.startswith('n ') or text in {'n', 'no'} or 'п п' in text
                or text.startswith('№')):
            columns['pos'] = index
        elif 'note' not in columns and 'примеч' in text:
            columns['note'] = index
    return columns


@dataclass
class FormTable:
    table_id: str
    page: int
    kind: str
    source: str
    bbox: tuple[float, float, float, float]
    header: list[dict[str, Any] | None]
    columns: dict[str, int]
    rows: list[list[dict[str, Any] | None]] = field(default_factory=list)
    caption: str = ''
    continuation: bool = False

    @property
    def title(self) -> str:
        return self.caption or ('Сетка ' + self.table_id)

    def value(self, row: list[dict[str, Any] | None], role: str) -> dict[str, Any] | None:
        index = self.columns.get(role)
        if index is None or index >= len(row):
            return None
        return row[index]

    def cell_ref(self, row_index: int, column: int) -> str:
        return f'{self.table_id}:r{row_index}c{column}'

    def ref_of(self, row_index: int, role: str) -> str | None:
        index = self.columns.get(role)
        return None if index is None else self.cell_ref(row_index, index)


def _columns_from(row: list[dict[str, Any] | None]) -> dict[str, int]:
    columns = _column(row)
    if 'name' not in columns or 'qty' not in columns:
        return {}
    return columns


def _overlaps(first: Iterable[float], second: Iterable[float]) -> bool:
    a, b = list(first), list(second)
    if len(a) != 4 or len(b) != 4:
        return False
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return False
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return smaller > 0 and width * height >= 0.5 * smaller


def _reader(caption: str, header_text: str) -> str:
    joined = f'{caption} {header_text}'
    for name, pattern in _TITLES:
        if pattern.search(joined):
            return name
    return 'spec'


def _forms_from_record(
    record: dict[str, Any], source: str, caption: str = ''
) -> FormTable | None:
    rows = [_row(row) for row in record.get('rows') or ()]
    if len(rows) < 3:
        return None
    winner: tuple[int, dict[str, int]] | None = None
    for index, row in enumerate(rows[:3]):
        columns = _columns_from(row)
        if columns and (winner is None or len(columns) > len(winner[1])):
            winner = (index, columns)
    if winner is None:
        return None
    header_index, columns = winner
    joined = ' '.join(
        cell['text'] for cell in rows[header_index] if cell
    ).casefold()
    bbox = record.get('bbox_pt') or (0, 0, 0, 0)
    return FormTable(
        table_id=str(record['table_id']),
        page=int(record['page']),
        kind=_reader(caption, joined),
        source=source,
        bbox=tuple(float(v) for v in bbox),
        header=rows[header_index],
        columns=columns,
        rows=rows[header_index + 1:],
        caption=caption,
    )


def _caption(document: Any, page_number: int, bbox: Iterable[float]) -> str:
    """Return the nearest caption above a grid, as plain text."""
    box = list(bbox)
    if len(box) != 4:
        return ''
    best: tuple[float, str] | None = None
    for block in document[page_number - 1].get_text('blocks'):
        x0, y0, x1, y1, text = block[:5]
        text = ' '.join(str(text).split())
        if not text:
            continue
        gap = box[1] - y1
        if gap < -2 or gap > 40:
            continue
        if x0 > (box[0] + box[2]) / 2 or x1 < box[0]:
            continue
        if best is None or gap < best[0]:
            best = (gap, text)
    return best[1] if best else ''


def _page_area(document: Any, page_number: int) -> float:
    rect = document[page_number - 1].rect
    return float(rect.width) * float(rect.height)


def _page_frame(record: dict[str, Any], area: float) -> bool:
    if record.get('sheet_frame'):
        return True
    box = record.get('bbox_pt')
    if not box or len(box) != 4 or area <= 0:
        return False
    covered = (box[2] - box[0]) * (box[3] - box[1])
    return covered / area > 0.85


def _continues(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    """True when a raster grid sits directly under an earlier grid, same width."""
    a, b = previous.get('bbox_pt'), current.get('bbox_pt')
    if not a or not b or len(a) != 4 or len(b) != 4:
        return False
    return (abs(a[0] - b[0]) <= 3 and abs(a[2] - b[2]) <= 3
            and abs(a[3] - b[1]) <= 4)


def _contained(inner: dict[str, Any], outer: dict[str, Any], tol: float = 3.0) -> bool:
    a, b = inner.get('bbox_pt'), outer.get('bbox_pt')
    if not a or not b:
        return False
    return (a[0] >= b[0] - tol and a[1] >= b[1] - tol
            and a[2] <= b[2] + tol and a[3] <= b[3] + tol)


def collect_forms(
    pdf: str | Path, *, raster: bool = False
) -> list[FormTable]:
    """Return every readable form grid in the document.

    ``raster`` also reads scanned pages through Tesseract; it is opt-in because
    it costs seconds per page.
    """
    found = detect_tables(pdf)[0]
    with pymupdf.open(Path(pdf)) as document:
        records = []
        for record in found:
            if not record.get('bbox_pt'):
                continue
            if _page_frame(record, _page_area(document, int(record['page']))):
                continue
            records.append(record)
        # A page frame can carry an inner table; prefer the inner grid when
        # both were reported, because only it splits real columns.
        kept = [record for record in records
                if not any(other is not record
                           and other['page'] == record['page']
                           and _contained(record, other)
                           and record.get('nonempty_cells', 0) >= other.get('nonempty_cells', 0)
                           for other in records)]
        pairs = [(record, 'vector') for record in (kept or records)]
        if raster:
            for record in viewer_records(Path(pdf)):
                if any(
                    record['page'] == other['page']
                    and _overlaps(record.get('bbox_pt') or (), other.get('bbox_pt') or ())
                    for other, _ in pairs if other.get('bbox_pt')
                ):
                    continue
                pairs.append((record, 'raster'))
        captions = {str(record['table_id']):
                    _caption(document, int(record['page']), record['bbox_pt'])
                    for record, _ in pairs}
    pairs.sort(key=lambda pair: (
        int(pair[0].get('page') or 0),
        (pair[0].get('bbox_pt') or [0, 0, 0, 0])[1],
        (pair[0].get('bbox_pt') or [0, 0, 0, 0])[0]))
    forms = []
    previous: dict[int, tuple[dict[str, Any], str, FormTable | None]] = {}
    for record, source in pairs:
        page = int(record.get('page') or 0)
        caption = captions.get(str(record['table_id']), '')
        form = _forms_from_record(record, source, caption)
        if form is None and source == 'raster':
            prior = previous.get(page)
            if (prior is not None and prior[2] is not None
                    and _continues(prior[0], record)):
                rows = [_row(row) for row in record.get('rows') or ()]
                width = max((len(row) for row in rows), default=0)
                if rows and width and prior[2].columns:
                    bbox = tuple(float(v) for v in
                                 (record.get('bbox_pt') or (0, 0, 0, 0)))
                    form = FormTable(
                        table_id=str(record['table_id']), page=page,
                        kind=_reader(caption, ''), source=source, bbox=bbox,
                        header=[None] * width, columns=dict(prior[2].columns),
                        rows=rows, caption=caption, continuation=True)
        if form is not None:
            forms.append(form)
        previous[page] = (record, source, form)
    return forms


def cell_index(forms: Iterable[FormTable]) -> dict[str, dict[str, Any]]:
    """Return evidence records for every non-empty cell of every form."""
    index: dict[str, dict[str, Any]] = {}
    for form in forms:
        for row_index, row in enumerate([form.header, *form.rows]):
            for column, cell in enumerate(row):
                if not cell:
                    continue
                ref = form.cell_ref(row_index, column)
                index[ref] = {
                    'ref': ref,
                    'page': form.page,
                    'text': cell['text'],
                    'box': list(cell['box']),
                    'method': 'table_cell',
                    'table_id': form.table_id,
                    'row': row_index,
                    'column': column,
                    'conf': cell['conf'],
                }
    return index


def _confidence(*cells: dict[str, Any] | None) -> float | None:
    values = [cell['conf'] for cell in cells if cell and cell.get('conf') is not None]
    return min(values) if values else None


def _quantity(text: str) -> tuple[float | int | None, str]:
    match = re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*([^\s\d]+)\s*', text or '')
    if not match:
        return None, ''
    try:
        value = float(match.group(1).replace(',', '.'))
    except ValueError:
        return None, ''
    if value <= 0:
        return None, ''
    amount = int(value) if value == int(value) else value
    return amount, match.group(2)


def _norm(text: str) -> str:
    return re.sub(r'\s+', ' ', (text or '').casefold().replace('ё', 'е')).strip()


def cell_records(forms: Iterable[FormTable]) -> dict[str, dict[str, Any]]:
    """Return one evidence record per non-empty cell, keyed by stable ref."""
    index: dict[str, dict[str, Any]] = {}
    for form in forms:
        for row_index, row in enumerate([form.header, *form.rows]):
            for column, cell in enumerate(row):
                if not cell:
                    continue
                ref = form.cell_ref(row_index, column)
                index[ref] = {
                    'ref': ref,
                    'page': form.page,
                    'text': cell['text'],
                    'box': list(cell['box']),
                    'conf': cell['conf'],
                    'alts': cell['alts'],
                    'method': 'table_cell',
                    'table_id': form.table_id,
                    'caption': form.caption,
                    'row': row_index,
                    'column': column,
                }
    return index


def evidence(record: dict[str, Any]) -> dict[str, Any]:
    """The fact-side subset of a cell record; no method or table plumbing."""
    return {key: record[key] for key in
            ('ref', 'page', 'text', 'box', 'conf', 'alts')}


def attach_cell_evidence(
    facts: Iterable[dict[str, Any]], forms: Iterable[FormTable]
) -> dict[str, int]:
    """Attach proven grid cells to facts that already cite the same reading.

    A cell is attached only when its text is a whole line of the fact's raw
    reading and at least two cells of the same grid row also match, so a unit
    or a stray number never becomes evidence on its own. Vector cells are
    exact (``conf`` is ``None``); scanned cells below ``REVIEW_CONFIDENCE``
    are listed for review and are not presented as confirmed.
    """
    forms = list(forms)
    columns = {form.table_id: form.columns for form in forms}
    records = cell_records(forms)
    by_page: dict[int, dict[str, list[dict[str, Any]]]] = {}
    for record in records.values():
        by_page.setdefault(record['page'], {}).setdefault(
            _norm(record['text']), []).append(record)
    counts = {'facts': 0, 'cells': 0, 'review': 0}
    for fact in facts:
        pages = {int(ref.split(':')[0][1:]) for ref in fact.get('refs') or ()
                 if re.match(r'p\d+:', str(ref))}
        lines = {_norm(line) for line in str(fact.get('raw') or '').splitlines()}
        groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for page in pages:
            for text, found in by_page.get(page, {}).items():
                if text not in lines:
                    continue
                for record in found:
                    groups.setdefault(
                        (record['table_id'], record['row']), []).append(record)
        confirmed, review = [], []
        for (table_id, _), group in groups.items():
            # A unit and a repeated number are not a row. The row must include
            # the name and quantity columns the caption actually declares.
            roles = columns.get(table_id, {})
            matched = {record['column'] for record in group}
            if roles.get('name') not in matched or roles.get('qty') not in matched:
                continue
            for record in group:
                item = evidence(record)
                if item['conf'] is not None and item['conf'] < REVIEW_CONFIDENCE:
                    review.append(item)
                else:
                    confirmed.append(item)
        if confirmed:
            fact['cells'] = confirmed
            counts['facts'] += 1
            counts['cells'] += len(confirmed)
        if review:
            fact['cell_review'] = review
            counts['review'] += len(review)
    return counts


def quantity_rows(forms: Iterable[FormTable], *, kind: str = 'work_scope'):
    """Yield one read row: form, row, name, unit, value, confidence, refs, pos, pos-cell, unit-cell."""
    for form in forms:
        if form.kind != kind:
            continue
        for offset, row in enumerate(form.rows):
            name_cell = form.value(row, 'name')
            qty_cell = form.value(row, 'qty')
            if not name_cell or not qty_cell:
                continue
            name = name_cell['text']
            value, unit = _quantity(qty_cell['text'])
            if value is None:
                only = re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*', qty_cell['text'])
                if only:
                    try:
                        number = float(only.group(1).replace(',', '.'))
                    except ValueError:
                        number = 0.0
                    if number > 0:
                        value = int(number) if number == int(number) else number
            if value is not None and not unit:
                # A ruled sheet keeps the unit in its own column.
                unit_cell = form.value(row, 'unit')
                if unit_cell:
                    unit = re.sub(r'\s+', '', unit_cell['text']).casefold()
            if value is None or not unit:
                continue
            row_index = offset + 1
            refs = [form.cell_ref(row_index, form.columns[role])
                    for role in ('name', 'qty') if role in form.columns]
            yield (form, row_index, name, unit, value,
                   _confidence(name_cell, qty_cell), refs,
                   form.value(row, 'pos'), form.value(row, 'unit'))


def plate_rows(forms: Iterable[FormTable]):
    """Yield ``(form, row_index, name, value, confidence, refs)`` for posters."""
    for form in forms:
        if form.kind != 'plates':
            continue
        for offset, row in enumerate(form.rows):
            name_cell = form.value(row, 'name')
            qty_cell = form.value(row, 'qty')
            if not name_cell or not qty_cell:
                continue
            value, unit = _quantity(qty_cell['text'])
            if value is None and re.fullmatch(r'\s*\d+(?:[.,]\d+)?\s*', qty_cell['text']):
                # The column caption carries the unit ("Количество плакатов, шт").
                header = form.value(form.header, 'qty')
                if header and re.search(r'\bшт\b|\bштук', header['text'], re.I):
                    value, unit = _quantity(qty_cell['text'] + ' шт')
            if value is None or unit.casefold().rstrip('.') not in {'шт', 'штук'}:
                continue
            row_index = offset + 1
            yield (form, row_index, name_cell['text'], value,
                   _confidence(name_cell, qty_cell),
                   [form.cell_ref(row_index, form.columns[role])
                    for role in ('name', 'qty') if role in form.columns])
