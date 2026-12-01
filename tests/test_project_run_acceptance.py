"""Public acceptance for the whole-project ``run --project`` route.

These tests use only a synthetic, native-text PDF and the registered v11
template pair.  They deliberately exercise the public contract instead of
calling private helpers:

* ``run --project`` does not require ``--sheet``;
* ``--without-llm`` remains a local, deterministic, partial/diagnostic run;
* ``DIR/project.xlsx`` and ``DIR/project_report.json`` are the standard
  artifacts, and the JSON response carries ``processing_status``;
* registered sheets keep typed engineering values, not stringified numbers;
* one feeder may feed two distinct projected targets, and full registered
  blocks must not discard the remainder;
* ``--resume`` reuses the same artifacts without rewriting them;
* readable documents without project routes and unreadable PDFs fail with a
  diagnostic instead of an empty workbook.
"""

from __future__ import annotations

import hashlib
import json
import socket
from pathlib import Path

import pytest
from openpyxl import load_workbook

from ai36_pdf.cli import main

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "artifacts" / "templates"
V11_TEMPLATE = TEMPLATES / "canonical_blank.v11.xlsx"
V11_PROFILE = TEMPLATES / "canonical_template_profile.v11.json"
FOUR_SHEETS = ("ВЛ-0,4кВ", "ВЛ-6-10кВ", "КЛ-0,4кВ", "КЛ-6-10кВ")
BUILT = "Характеристики строящегося/реконструируемого объекта / "


def _v11_pair():
    missing = [path for path in (V11_TEMPLATE, V11_PROFILE) if not path.is_file()]
    assert not missing, "the registered v11 pair is required: " + ", ".join(map(str, missing))
    profile = json.loads(V11_PROFILE.read_text("utf-8"))
    assert profile["blank_template_sha256"] == hashlib.sha256(V11_TEMPLATE.read_bytes()).hexdigest()
    assert set(profile["sheets"]) == set(FOUR_SHEETS)
    assert len(profile["sheets"]) == len(FOUR_SHEETS)
    return profile


def _write_pdf(path, lines):
    fitz = pytest.importorskip("pymupdf")
    document = fitz.open()
    page = document.new_page(width=1200, height=max(240, 60 + 30 * len(lines)))
    page.insert_font(fontname="FixtureUnicode", fontbuffer=fitz.Font("helv").buffer)
    for index, line in enumerate(lines):
        page.insert_text((30, 50 + index * 30), line,
                         fontname="FixtureUnicode", fontsize=9)
    document.save(path)
    document.close()
    return path


def _base_args(pdf, output):
    return [
        "run", "--project",
        "--pdf", str(pdf),
        "--profile", str(V11_PROFILE),
        "--template", str(V11_TEMPLATE),
        "--output", str(output),
    ]


def test_quarantined_quote_does_not_establish_owner_field_or_extra_source_pages(tmp_path):
    from ai36_pdf.cli import build_parser
    from ai36_pdf.project_run import run_project

    pdf = _write_pdf(tmp_path/'notes.pdf', [
        'Строительство ВЛ 10 кВ от оп. №62 ВЛ 10 кВ ф. 3 ПС «Источник» до проектируемой СТП №101',
    ])
    pymupdf = pytest.importorskip('pymupdf')
    with pymupdf.open(pdf) as doc:
        page = doc.new_page()
        page.insert_font(fontname='FixtureUnicode', fontbuffer=pymupdf.Font('helv').buffer)
        page.insert_text((30, 50), 'Исполнение шкафа: УХЛ1. Тип установки указан в спецификации.', fontname='FixtureUnicode')
        doc.saveIncr()

    class Client:
        def complete_json(self, messages):
            batch = json.loads(messages[1]['content'])
            records = batch['records']
            self.proposal = {'owner_id': batch['routes'][0]['id'], 'field': 'Климатический район',
                             'raw': 'УХЛ1', 'refs': [records[0]['ref'], records[-1]['ref']]}
            return {'items': [self.proposal]}

    client = Client()
    out = tmp_path/'result'
    args = build_parser().parse_args(_base_args(pdf, out) + ['--pdf-only', '--allow-external-llm', '--llm-provider', 'openrouter'])
    run_project(args, client=client)
    assert _report(out)['accepted_model_candidates'] == 0
    audit = json.loads((out/'project.project.json').read_text('utf-8'))['model_review']
    assert len(audit) == 1 and audit[0]['item'] == client.proposal
    note, = [row for row in _workbook(out)['Примечания и источники'].values if 'УХЛ1' in str(row[1])]
    assert note[0] == 'Принадлежность не доказана'
    assert note[1] == 'УХЛ1' and isinstance(note[2], str)
    assert 'Климатический район' in note[2] and 'Гипотеза модели' in note[2]
    assert note[3] == 'Страницы PDF: 2'
    assert audit[0]['quote_refs'] == [client.proposal['refs'][-1]]


def _offline_args(pdf, output):
    # Keep existing output flags in the acceptance path.  They are not the
    # reason for the assertions, but a project run must accept them too.
    return _base_args(pdf, output) + [
        "--without-llm", "--no-numeric-check", "--no-review-workbook",
    ]


@pytest.mark.parametrize('mode', ['assignment', 'ordinary_heading', 'alternative', 'second_assignment'])
def test_assignment_work_kind_is_not_an_object_view(tmp_path, mode):
    title = 'ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ ОБЪЕКТА' if mode != 'ordinary_heading' else 'Ведомость работ'
    lines = [title, '2.', 'Вид работ:', 'Капитальное строительство', '3.', 'Технические решения:',
             'Строительство ВЛ 6 кВ от существующей опоры №23 ВЛ 6 кВ ф.7 ПС «Озеро» до проектируемой КТП №17',
             'Строительство ВЛ 0,4 кВ Л.3 от РУ 0,4 кВ КТП-17 до границы участка заявителя']
    if mode == 'alternative':
        lines.insert(4, 'или реконструкция')
    pdf = _write_pdf(tmp_path/'work.pdf', lines)
    pymupdf = pytest.importorskip('pymupdf')
    with pymupdf.open(pdf) as doc:
        page = doc.new_page(width=1100, height=300)
        page.insert_font(fontname='FixtureUnicode', fontbuffer=pymupdf.Font('helv').buffer)
        extra = (['ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ ОБЪЕКТА', '2.', 'Вид работ:', 'Реконструкция', '3.']
                 if mode == 'second_assignment' else [])
        for i,s in enumerate(extra + ['Строительство КЛ 6 кВ ф.2 ПС «Река»; длина трассы: 90 м']):
            page.insert_text((30,45+i*22),s,fontname='FixtureUnicode',fontsize=10)
        doc.saveIncr()
    out = tmp_path/'out'
    main(_offline_args(pdf,out)+['--pdf-only'])
    audit = json.loads((out/'project.project.json').read_bytes())
    wb = _workbook(out)
    try:
        assert any(r['kind']=='КЛ' for r in audit['routes'])
        assert all(wb[s]['F4'].value is None for s in FOUR_SHEETS)
        facts = [f for f in audit['project_facts'] if f['role']=='project.work_kind']
        rows = [r for r in wb['Характеристики проекта'].values if r[1]=='Вид работ по заданию'] if 'Характеристики проекта' in wb else []
        assert len(rows) == len(facts) == {'assignment':1,'ordinary_heading':0,'alternative':1,'second_assignment':2}[mode]
        assert all(f['owner_id'].startswith('project:') and not f['sheet'] for f in facts)
        if mode == 'assignment':
            assert rows[0][2] == 'Капитальное строительство' and rows[0][6] == 'Страницы PDF: 1'
        elif mode == 'alternative':
            assert rows[0][2] is None and isinstance(rows[0][4], str) and 'или реконструкция' in rows[0][4]
        elif mode == 'second_assignment':
            assert {str(r[6]) for r in rows} == {'Страницы PDF: 1','Страницы PDF: 2'}
            assert all(r[2] is None and isinstance(r[7], str) and 'Разночтение' in r[7] for r in rows)
    finally:
        wb.close()


def _last_json(text):
    for line in reversed([line.strip() for line in text.splitlines() if line.strip()]):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return None


def _invoke(pdf, output, capsys, *flags):
    code = main(_offline_args(pdf, output) + list(flags))
    captured = capsys.readouterr()
    return code, _last_json(captured.out), captured


def _report(output):
    path = output / "project_report.json"
    assert path.is_file(), f"missing standardized project report: {path}"
    return json.loads(path.read_text("utf-8"))


def _workbook(output):
    path = output / "project.xlsx"
    assert path.is_file(), f"missing standardized project workbook: {path}"
    return load_workbook(path)


def _column(profile, sheet, semantic):
    expected = BUILT + semantic
    found = [column for column, header in profile["sheets"][sheet]["header_paths"].items()
             if header == expected]
    assert len(found) == 1, f"{sheet}: expected one {expected!r} column, got {found}"
    return found[0]


def _row_with(worksheet, column, needle, start, end):
    for row in range(start, end + 1):
        value = worksheet[f"{column}{row}"].value
        if isinstance(value, str) and needle in value:
            return row
    raise AssertionError(f"{worksheet.title}!{column}: no line name containing {needle!r}")


def _diagnostic_text(report):
    for key in ("unfinished_stages", "pending_stages", "limitations", "warnings",
                "diagnostics", "reason", "status_reason", "message"):
        value = report.get(key)
        if value:
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return ""


def _route_count(report):
    value = report.get("routes")
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, list):
        return len(value)
    return 0


def _line_name_entries(workbook, profile):
    """Return (sheet, row, value) for rendered engineering line-name cells.

    The four registered sheets use the profile's exact name column.  An
    overflow/continuation sheet is accepted only when it has a readable
    ``Наименование`` header; a notes-only mention is not an engineering row.
    """
    entries = []
    for sheet in FOUR_SHEETS:
        if sheet not in workbook.sheetnames:
            continue
        worksheet = workbook[sheet]
        name_column = _column(profile, sheet, "Наименование")
        sheet_profile = profile["sheets"][sheet]
        start = int(sheet_profile["body_start_row"])
        end = min(int(sheet_profile.get("body_end_row", worksheet.max_row)), worksheet.max_row)
        for row in range(start, end + 1):
            value = worksheet[f"{name_column}{row}"].value
            if isinstance(value, str) and value.strip():
                entries.append({"sheet": sheet, "row": row, "value": value})
    for worksheet in workbook.worksheets:
        if worksheet.title in FOUR_SHEETS:
            continue
        header_row = None
        name_column = None
        for row in range(1, min(5, worksheet.max_row) + 1):
            for cell in worksheet[row]:
                if isinstance(cell.value, str) and "Наименование" in cell.value:
                    header_row, name_column = row, cell.column_letter
                    break
            if name_column:
                break
        if not name_column:
            continue
        for row in range(header_row + 1, worksheet.max_row + 1):
            value = worksheet[f"{name_column}{row}"].value
            if isinstance(value, str) and value.strip():
                entries.append({"sheet": worksheet.title, "row": row, "value": value})
    return entries


def _header_columns(worksheet, *needles):
    columns = []
    for row in range(1, min(5, worksheet.max_row) + 1):
        for cell in worksheet[row]:
            if not isinstance(cell.value, str):
                continue
            header = cell.value.casefold()
            if any(needle.casefold() in header for needle in needles):
                columns.append(cell.column_letter)
    return list(dict.fromkeys(columns))


def _assert_numeric(worksheet, row, *needles):
    columns = _header_columns(worksheet, *needles)
    assert columns, f"{worksheet.title}: no header for {needles!r}"
    numeric = [column for column in columns
               if worksheet[f"{column}{row}"].data_type == "n"
               and worksheet[f"{column}{row}"].value is not None]
    assert numeric, (
        f"{worksheet.title}: no numeric {needles!r} value in row {row}; "
        f"candidates were {[(column, worksheet[f'{column}{row}'].value) for column in columns]}"
    )
    return float(worksheet[f"{numeric[0]}{row}"].value)


def _characteristic_rows(workbook):
    """Rows from the output-only ``Характеристики проекта`` appendix."""
    rows = []
    for worksheet in workbook.worksheets:
        header_row = None
        columns = {}
        for row in range(1, min(5, worksheet.max_row) + 1):
            headers = {cell.column_letter: cell.value for cell in worksheet[row]
                       if isinstance(cell.value, str)}
            object_column = next((column for column, value in headers.items()
                                  if "объект" in value.casefold()), None)
            characteristic_column = next((column for column, value in headers.items()
                                          if "характеристика" in value.casefold()), None)
            value_column = next((column for column, value in headers.items()
                                 if "значение" in value.casefold()), None)
            if object_column and characteristic_column and value_column:
                header_row = row
                columns = {"object": object_column, "characteristic": characteristic_column,
                           "value": value_column}
                break
        if header_row is None:
            continue
        for row in range(header_row + 1, worksheet.max_row + 1):
            owner = worksheet[f"{columns['object']}{row}"].value
            characteristic = worksheet[f"{columns['characteristic']}{row}"].value
            if not (isinstance(owner, str) and owner.strip()
                    and isinstance(characteristic, str) and characteristic.strip()):
                continue
            value_cell = worksheet[f"{columns['value']}{row}"]
            rows.append({"sheet": worksheet.title, "row": row, "owner": owner,
                         "characteristic": characteristic, "value": value_cell.value,
                         "numeric": value_cell.data_type == "n" and value_cell.value is not None})
    return rows


def _route_rows(workbook, profile, needle):
    """All engineering renderings of one route: line rows and appendix rows."""
    line_rows = [entry for entry in _line_name_entries(workbook, profile)
                 if needle in entry["value"]]
    characteristic_rows = [entry for entry in _characteristic_rows(workbook)
                          if needle in entry["owner"]]
    return line_rows, characteristic_rows


def _snapshot(directory):
    return {
        str(path.relative_to(directory)): {
            "mtime_ns": path.stat().st_mtime_ns,
            "size": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for path in sorted(directory.rglob("*")) if path.is_file()
    }


def test_project_run_without_llm_fills_four_v11_sheets_with_typed_values(tmp_path, capsys):
    profile = _v11_pair()
    pdf = _write_pdf(tmp_path / "project.pdf", [
        "Строительство ВЛ 0,4 кВ Л.1 КТП-100 проводом марки СИП-4 2х16; длина трассы 120 м",
        "Строительство ВЛ 10 кВ Л.1 КТП-101 проводом марки СИП-3 1х50; длина трассы 300 м",
        "Строительство КЛ 0,4 кВ Л.5 КТП-33 кабелем марки ВБШв 4х70; длина трассы 70 м; длина кабеля 75 м",
        "Строительство КЛ 6 кВ ф.4 КТП-102 кабелем марки АПвПу2г 1х240/25; длина трассы 300 м; длина кабеля 320 м",
    ])
    output = tmp_path / "run"
    code, payload, captured = _invoke(pdf, output, capsys)
    assert code == 0, captured.err
    assert payload is not None, captured.err
    assert payload["processing_status"] == "partial", payload
    report = _report(output)
    assert report["processing_status"] == payload["processing_status"]
    assert _diagnostic_text(report), "a partial run must state what remains unfinished"
    assert _route_count(report) >= 4, report

    specs = [
        dict(sheet="ВЛ-0,4кВ", needle="КТП-100", kind="ВЛ", voltage=0.4,
             route_km=0.120, mark="СИП-4 2х16"),
        dict(sheet="ВЛ-6-10кВ", needle="КТП-101", kind="ВЛ", voltage=10.0,
             route_km=0.300, mark="СИП-3 1х50"),
        dict(sheet="КЛ-0,4кВ", needle="КТП-33", kind="КЛ", voltage=0.4,
             route_km=0.070, cable_km=0.075, mark="ВБШв 4х70"),
        dict(sheet="КЛ-6-10кВ", needle="КТП-102", kind="КЛ", voltage=6.0,
             route_km=0.300, cable_km=0.320, mark="АПвПу2г 1х240/25"),
    ]
    workbook = _workbook(output)
    try:
        assert set(FOUR_SHEETS).issubset(workbook.sheetnames)
        for spec in specs:
            worksheet = workbook[spec["sheet"]]
            sheet_profile = profile["sheets"][spec["sheet"]]
            name_column = _column(profile, spec["sheet"], "Наименование")
            kind_column = _column(profile, spec["sheet"], "Объект")
            mark_column = _column(profile, spec["sheet"], "Марка")
            voltage_column = _column(profile, spec["sheet"], "Уровень напряжения, кВ")
            route_column = _column(profile, spec["sheet"], "Протяженность по трассе, км")
            start = int(sheet_profile["body_start_row"])
            end = min(int(sheet_profile.get("body_end_row", worksheet.max_row)), worksheet.max_row)
            row = _row_with(worksheet, name_column, spec["needle"], start, end)

            assert worksheet[f"{name_column}{row}"].data_type == "s"
            assert worksheet[f"{kind_column}{row}"].value == spec["kind"]
            voltage = worksheet[f"{voltage_column}{row}"]
            assert voltage.data_type == "n", f"{spec['sheet']} voltage was not numeric: {voltage.value!r}"
            assert float(voltage.value) == pytest.approx(spec["voltage"])
            route = worksheet[f"{route_column}{row}"]
            assert route.data_type == "n", f"{spec['sheet']} route length was not numeric: {route.value!r}"
            assert float(route.value) == pytest.approx(spec["route_km"])
            if "cable_km" in spec:
                cable_column = _column(profile, spec["sheet"], "Протяженность кабеля, км")
                cable = worksheet[f"{cable_column}{row}"]
                assert cable.data_type == "n", f"{spec['sheet']} cable length was not numeric: {cable.value!r}"
                assert float(cable.value) == pytest.approx(spec["cable_km"])
            marks = [worksheet[f"{mark_column}{candidate}"].value
                     for candidate in range(row, min(row + 3, worksheet.max_row) + 1)]
            assert spec["mark"] in marks, f"{spec['sheet']}: mark {spec['mark']!r} not found near row {row}"
            mark_cell = next(worksheet[f"{mark_column}{candidate}"]
                             for candidate in range(row, min(row + 3, worksheet.max_row) + 1)
                             if worksheet[f"{mark_column}{candidate}"].value == spec["mark"])
            assert mark_cell.data_type == "s"
    finally:
        workbook.close()


def test_same_feeder_to_distinct_projected_targets_is_not_merged(tmp_path, capsys):
    profile = _v11_pair()
    pdf = _write_pdf(tmp_path / "feeder.pdf", [
        "Строительство ВЛ 10 кВ от оп. №62 ВЛ 10 кВ ф. 3 ПС «Источник» "
        "проводом марки СИП-3 1х50 до проектируемой СТП №101; длина трассы 300 м",
        "Строительство ВЛ 10 кВ от оп. №62 ВЛ 10 кВ ф. 3 ПС «Источник» "
        "проводом марки СИП-3 1х70 до проектируемой СТП №102; длина трассы 450 м",
    ])
    output = tmp_path / "run"
    code, payload, captured = _invoke(pdf, output, capsys)
    assert code == 0, captured.err
    assert payload is not None, captured.err
    assert _route_count(_report(output)) >= 2

    workbook = _workbook(output)
    try:
        first_lines, first_characteristics = _route_rows(workbook, profile, "№101")
        second_lines, second_characteristics = _route_rows(workbook, profile, "№102")
        assert first_lines or first_characteristics, "СТП №101 disappeared from the project workbook"
        assert second_lines or second_characteristics, "СТП №102 disappeared from the project workbook"
        line_locations = {(entry["sheet"], entry["row"]) for entry in first_lines + second_lines}
        assert len(line_locations) == len(first_lines) + len(second_lines), \
            "the two projected targets shared one line-name row"
        assert not any("№101" in entry["value"] and "№102" in entry["value"]
                       for entry in _line_name_entries(workbook, profile)), \
            "two projected targets were merged into one row"
        for line_rows, characteristic_rows in ((first_lines, first_characteristics),
                                               (second_lines, second_characteristics)):
            for entry in line_rows:
                assert "ВЛ" in entry["value"]
                assert "ф.3" in entry["value"].replace(" ", "")
                _assert_numeric(workbook[entry["sheet"]], entry["row"], "напряжен")
            if not line_rows:
                assert any(row["numeric"] for row in characteristic_rows), \
                    "an appendix-only target has no typed engineering value"
    finally:
        workbook.close()


def test_unnumbered_and_numbered_readings_are_linked_without_asserting_two_routes(tmp_path, capsys):
    _v11_pair()
    statements = [
        "Строительство ВЛ 10 кВ от оп. №62 ВЛ 10 кВ ф. 3 ПС «Источник» "
        "до проектируемой СТП ориентировочной протяженностью 0,700 км.",
        "Строительство ВЛ 10 кВ от оп. №61 ВЛ 10 кВ ф. 3 ПС «Источник» "
        "до проектируемой СТП №101; длина трассы 0,649 км.",
        "Строительство ВЛ 10 кВ от оп. №8 ВЛ 10 кВ ф. 3 ПС «Источник» "
        "до проектируемой КТП №102; длина трассы 120 м.",
    ]
    pdf = _write_pdf(tmp_path / "overlap.pdf", statements)
    output = tmp_path / "run"
    code, _, captured = _invoke(pdf, output, capsys)
    assert code == 0, captured.err

    workbook = _workbook(output)
    try:
        header, first, second, unrelated = list(workbook['Объекты проекта'].values)
        assert header[6] == 'Примечания'
        for row, pole, length in ((first, '№62', '0,700 км'), (second, '№61', '0,649 км')):
            assert row[1] == 'Возможное совпадение участков'
            assert pole in str(row[6]) and length in str(row[6]) and row[5] == 'Страницы PDF: 1'
        assert unrelated[1] == 'Проектный участок' and unrelated[6] is None
        assert not any(r[1] == 'Начало участка' and r[2] in ('оп.62', 'оп.61')
                       for r in workbook['Характеристики проекта'].values)
    finally:
        workbook.close()
    audit = json.loads((output / 'project.project.json').read_text('utf-8'))
    a, b, c = audit['routes']
    assert a['possible_overlap_ids'] == [b['id']] and b['possible_overlap_ids'] == [a['id']]
    assert not c.get('possible_overlap_ids') and c['readings']['length.route_km'][0]['value'] == .12
    assert all(r['start'] is None and 'length.route_km' in r['held_fields'] for r in (a,b))
    packets = audit.get('adjudication_packets') or []
    length_packet, = [p for p in packets if p['field'] == 'length.route_km'
                      and {c['value'] for c in p['candidates']} == {0.7, 0.649}]
    assert length_packet['kind'] == 'conflict'
    assert length_packet['allowed_relations'] == [
        'choose', 'refined', 'different', 'unresolved']
    assert {c['page'] for c in length_packet['candidates']} == {1}
    assert len(length_packet['sources']) == 2


def test_kl_overflow_preserves_every_route_and_typed_values(tmp_path, capsys):
    profile = _v11_pair()
    supplies = list(range(201, 211))
    marks = ("ВБШв 4х70", "АВБбШв 4х95", "ВБШв 4х120")
    statements = [
        f"Строительство КЛ 0,4 кВ Л.7 КТП-{supply} кабелем марки {marks[index % len(marks)]}; "
        f"длина трассы {70 + index * 10} м; длина кабеля {75 + index * 10} м"
        for index, supply in enumerate(supplies)
    ]
    pdf = _write_pdf(tmp_path / "overflow.pdf", statements)
    output = tmp_path / "run"
    code, payload, captured = _invoke(pdf, output, capsys)
    assert code == 0, captured.err
    assert payload is not None, captured.err
    assert _route_count(_report(output)) == len(supplies)

    workbook = _workbook(output)
    try:
        found = {}
        for supply in supplies:
            needle = f"КТП-{supply}"
            line_rows, characteristic_rows = _route_rows(workbook, profile, needle)
            assert line_rows or characteristic_rows, \
                f"route {needle} disappeared from both line rows and the characteristics appendix"
            found[supply] = (line_rows, characteristic_rows)
        main_entries = [entry for entries_for_supply in found.values()
                        for entry in entries_for_supply[0] if entry["sheet"] == "КЛ-0,4кВ"]
        locations = {(entry["sheet"], entry["row"]) for entry in main_entries}
        assert len(locations) == len(main_entries), "main-sheet overflow routes shared a workbook row"
        kl_profile = profile["sheets"]["КЛ-0,4кВ"]
        body_start = int(kl_profile["body_start_row"])
        body_end = int(kl_profile["body_end_row"])
        registered_rows = {("КЛ-0,4кВ", row) for row in range(body_start, body_end + 1)}
        assert len(registered_rows) < len(supplies), "fixture must exceed the registered block"
        in_registered_block = [entry for entry in main_entries
                               if (entry["sheet"], entry["row"]) in registered_rows]
        overflow = {supply: evidence for supply, evidence in found.items()
                    if not any(entry["sheet"] == "КЛ-0,4кВ"
                               and (entry["sheet"], entry["row"]) in registered_rows
                               for entry in evidence[0])}
        assert len(in_registered_block) == len(registered_rows), \
            "the registered block was not filled exactly"
        assert len(overflow) == len(supplies) - len(registered_rows), \
            "routes beyond the registered block were not preserved"
        for supply, (line_rows, characteristic_rows) in found.items():
            if line_rows:
                for entry in line_rows:
                    _assert_numeric(workbook[entry["sheet"]], entry["row"], "напряжен")
                    _assert_numeric(workbook[entry["sheet"]], entry["row"], "протяжен", "длин")
            if supply in overflow:
                assert characteristic_rows, f"overflow route КТП-{supply} has no appendix characteristics"
                numeric_lengths = [row for row in characteristic_rows if row["numeric"]
                                   and ("протяжен" in row["characteristic"].casefold()
                                        or "длин" in row["characteristic"].casefold())]
                assert numeric_lengths, \
                    f"overflow route КТП-{supply} has no typed length in the appendix"
                assert any(float(row["value"]) > 0 for row in numeric_lengths)
    finally:
        workbook.close()


def test_resume_reuses_project_artifacts_without_rewriting(tmp_path, capsys):
    _v11_pair()
    pdf = _write_pdf(tmp_path / "resume.pdf", [
        "Строительство ВЛ 0,4 кВ Л.1 КТП-100 проводом марки СИП-4 2х16; длина трассы 120 м",
        "Строительство КЛ 0,4 кВ Л.5 КТП-33 кабелем марки ВБШв 4х70; длина трассы 70 м; длина кабеля 75 м",
    ])
    output = tmp_path / "run"
    code, payload, captured = _invoke(pdf, output, capsys)
    assert code == 0, captured.err
    assert payload is not None, captured.err
    assert (output / "project.xlsx").is_file()
    assert (output / "project_report.json").is_file()
    before = _snapshot(output)

    code, resumed, captured = _invoke(pdf, output, capsys, "--resume")
    assert code == 0, captured.err
    assert resumed is not None, captured.err
    assert resumed["processing_status"] == payload["processing_status"]
    assert _snapshot(output) == before, "--resume rewrote or duplicated project artifacts"
    workbooks = sorted(path.name for path in output.iterdir()
                       if path.name.startswith("project") and path.suffix == ".xlsx")
    reports = sorted(path.name for path in output.iterdir()
                     if path.name.startswith("project_report"))
    assert workbooks == ["project.xlsx"], f"--resume created a second workbook: {workbooks}"
    assert reports == ["project_report.json"], f"--resume created a second report: {reports}"

    workbook = _workbook(output)
    try:
        names = [entry["value"] for entry in _line_name_entries(workbook, _v11_pair())]
        assert sum("КТП-100" in name for name in names) == 1
        assert sum("КТП-33" in name for name in names) == 1
    finally:
        workbook.close()


def test_readable_pdf_without_project_route_reports_failed_without_empty_workbook(tmp_path, capsys):
    _v11_pair()
    pdf = _write_pdf(tmp_path / "no-project.pdf", [
        "Пояснительная записка. Общие сведения о территории.",
        "Настоящий документ не содержит проектных решений и ведомостей.",
        "Проектирование не предусматривается.",
    ])
    output = tmp_path / "run"
    code, payload, captured = _invoke(pdf, output, capsys)
    assert code in (0, 1), captured.err
    assert payload is not None, captured.err
    assert payload["processing_status"] == "failed", payload
    report = _report(output)
    assert report["processing_status"] == "failed"
    assert _diagnostic_text(report), "a failed diagnostic must explain why no workbook was produced"
    assert not (output / "project.xlsx").exists(), "a failed run must not publish an empty workbook"


def test_unreadable_pdf_fails_without_workbook_or_traceback(tmp_path, capsys):
    _v11_pair()
    pdf = tmp_path / "broken.pdf"
    pdf.write_bytes(b"%PDF-1.7\nthis is not a readable PDF")
    output = tmp_path / "run"
    code = main(_offline_args(pdf, output))
    captured = capsys.readouterr()
    assert code != 0
    assert not (output / "project.xlsx").exists()
    assert "Traceback" not in captured.err
    if (output / "project_report.json").is_file():
        report = json.loads((output / "project_report.json").read_text("utf-8"))
        assert report["processing_status"] == "failed"


def test_project_openrouter_without_credentials_stays_honest_and_offline(tmp_path, capsys, monkeypatch):
    _v11_pair()
    pdf = _write_pdf(tmp_path / "openrouter.pdf", [
        "Строительство ВЛ 0,4 кВ Л.1 КТП-100 проводом марки СИП-4 2х16; длина трассы 120 м",
    ])
    output = tmp_path / "run"
    attempts = []

    def deny_network(socket_object, address, *args, **kwargs):
        attempts.append(address)
        raise OSError("network is forbidden in this acceptance test")

    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    # --env-file is optional; an absent default file must not block local work.
    code = main(_base_args(pdf, output) + [
        "--allow-external-llm", "--llm-provider", "openrouter",
        "--no-numeric-check", "--no-review-workbook",
    ])
    captured = capsys.readouterr()
    assert not attempts, f"OpenRouter mode attempted a network connection without credentials: {attempts}"
    assert code == 0, captured.err
    payload = _last_json(captured.out)
    assert payload is not None, captured.err
    assert payload["processing_status"] in {"partial", "failed"}, payload
    assert payload["processing_status"] != "completed", \
        "a live run without credentials must not claim completed processing"
    report = _report(output)
    assert report["processing_status"] == payload["processing_status"]
    assert report["llm"]["provider"] == "openrouter"
    explanation = (str(report.get("model_reason") or "") + " " +
                   str(report.get("unfinished_stages") or "")).casefold()
    assert "openrouter" in explanation or "model" in explanation
    if payload["processing_status"] == "partial":
        assert (output / "project.xlsx").is_file()
        assert report.get("unfinished_stages"), "partial OpenRouter diagnostics must name unfinished stages"

