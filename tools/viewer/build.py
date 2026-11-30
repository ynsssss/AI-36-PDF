"""Read-only visual reviewer for ai36-pdf artifacts.

The pipeline produces JSON that is hard to trust because it is invisible: you
cannot see which page a value came from, which values were refused, or which
blocks the extractor never looked at. This tool renders the source pages and
draws every extracted evidence box on top of them, next to the structured
output.

It is strictly read-only with respect to the pipeline: it never writes into an
existing run directory, only into --out.

Usage
-----
    python tools/viewer/build.py \
        --pdf example/input/source.pdf \
        --prepared output/step3/prepared-<hash>.json \
        --evidence output/step4/evidence.json \
        --routes output/step5/routes.json \
        --facts output/step6/facts.json \
        --project output/baseline/project.project.json \
        --out output/viewer/example

Outputs, all inside --out:
    index.html        static viewer; opens from file:// with no server
    viewer.css/js     assets, copied from tools/viewer/assets
    viewer.json       the exact data the viewer renders
    pages/pNNNN.jpg   page images at --dpi
    proof.pdf         annotated copy of the source PDF, same boxes + legend
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"

# Vision trigger words used for the coverage audit. Deliberately narrow: these
# are the words that introduce an engineering commitment, not every mention of
# construction in prose.
TRIGGERS = re.compile(r"строительств|монтаж|установк", re.I)

# Draw order and colour. `unseen` is last so it is never hidden by another kind.
# label, colour, and a one-line answer to "why is this group here?".
KINDS = {
    "route": ("Маршруты", "#1a7f37",
              "Целые утверждения о строительстве линии: что строят, откуда и куда."),
    "note": ("Замечания (причины отказа)", "#b26a00",
             "Значения, которые программа прочитала, но не записала: проверка не прошла."),
    "installation": ("Установки", "#6f42c1",
                     "Упоминания устанавливаемого объекта: СТП, щит, аппарат."),
    "fact": ("Факты", "#0969da",
             "Отдельные поля и значения, извлечённые из текста и таблиц."),
    "material": ("Материалы", "#0f766e",
                 "Позиции спецификации материалов; к опорам пока не распределены."),
    "apparatus": ("Ведомость аппаратов", "#7c2d12",
                  "Строки таблицы аппаратов: наименование, количество, единица."),
    "unseen": ("Не учтено", "#cf222e",
               "В блоке есть слово «строительств/монтаж/установк», но ни одна карточка "
               "не ссылается на него."),
    "write": ("Exported to xlsx", "#6e7781",
              "Ячейки, которые реально записаны в xlsx: лист!ячейка = значение."),
}
PRIORITY = ["route", "note", "installation", "fact", "material", "apparatus", "write", "unseen"]


# --------------------------------------------------------------------------- io


def load_json(path: Path | None):
    if path is None:
        return None
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def prepared_block_facts(doc: dict) -> dict:
    """Map ref -> {text, score} using the same ref scheme as the evidence index.

    evidence.json carries text but not OCR confidence. Merge the scores from the
    prepared document so the viewer can show confidence without rebuilding OCR.
    """
    facts = {}
    for page in doc["pages"]:
        native, ocr = page["native_text"], page["ocr"]
        if native["status"] == "usable" and native["blocks"]:
            method, blocks = "native_text", native["blocks"]
        elif ocr["status"] == "success" and ocr["blocks"]:
            method, blocks = "ocr", ocr["blocks"]
        else:
            continue
        for index, block in enumerate(blocks):
            facts[f"p{page['page']}:{method}:{index}"] = {
                "text": block.get("text", ""),
                "score": block.get("score"),
            }
    return facts


def records_from_prepared(doc: dict) -> dict:
    """Rebuild the evidence index when evidence.json is not supplied.

    Mirrors the project rule: usable native text wins, otherwise successful OCR.
    The losing channel is kept visible in the page image but not trusted here.
    """
    records = {}
    for page in doc["pages"]:
        native, ocr = page["native_text"], page["ocr"]
        if native["status"] == "usable" and native["blocks"]:
            method, blocks = "native_text", native["blocks"]
        elif ocr["status"] == "success" and ocr["blocks"]:
            method, blocks = "ocr", ocr["blocks"]
        else:
            continue
        for i, block in enumerate(blocks):
            ref = f"p{page['page']}:{method}:{i}"
            records[ref] = {
                "ref": ref,
                "page": page["page"],
                "method": method,
                "box": block.get("bbox_px") or block.get("bbox_pt"),
                "text": block.get("text", ""),
                "score": block.get("score"),
            }
    return records


# ------------------------------------------------------------------------ items


def _oneline(text, limit=220):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def item(kind, ident, title, subtitle="", refs=(), fields=(), text="", status="", why=""):
    return {
        "id": ident,
        "kind": kind,
        "title": title,
        "sub": subtitle,
        "refs": list(dict.fromkeys(r for r in refs if r)),
        "fields": [[str(k), "" if v is None else str(v)] for k, v in fields],
        "text": text or "",
        "status": status,
        "why": why or "",
    }


def build_items(routes, facts, project):
    items = []
    accounted = set()

    def add(entry):
        items.append(entry)
        accounted.update(entry["refs"])

    if routes:
        for n, r in enumerate(routes.get("routes", []), 1):
            held = r.get("held_fields") or []
            works = ", ".join(r.get("works") or []) or (r.get("kind") or "работы")
            why = (f"явное утверждение о строительстве: работы «{works}», "
                   f"границы «{r.get('start') or 'не указано'} → {r.get('end') or 'не указано'}»; "
                   f"{r.get('voltage')} кВ, {r.get('feeder') or 'фидер не указан'}, "
                   f"лист {r.get('sheet') or '—'}.")
            if held:
                why += f" Часть полей не присвоена: {', '.join(held)} — см. замечания."
            add(item(
                "route", f"route-{n}", r.get("name", "маршрут"),
                f"{r.get('kind')} · {r.get('voltage')} кВ · {r.get('feeder')} · {r.get('supply')}",
                r.get("refs") or [],
                [
                    ("лист", r.get("sheet")),
                    ("начало", r.get("start")),
                    ("конец", r.get("end")),
                    ("область", r.get("scope")),
                    ("не заполнено", ", ".join(held) or "—"),
                    ("пересечение", ", ".join(r.get("possible_overlap_ids") or []) or "—"),
                ],
                r.get("name", ""),
                "held" if held else "ok",
                why=why,
            ))
            for field, readings in (r.get("readings") or {}).items():
                for reading in readings:
                    unit = reading.get("unit") or ""
                    add(item(
                        "fact", f"route-{n}-reading-{field}",
                        f"{field} = {reading.get('value')} {unit}".strip(),
                        f"из маршрута {n}",
                        reading.get("refs") or [],
                        [("значение", reading.get("value")), ("единица", reading.get("unit")),
                         ("источник", reading.get("raw"))],
                        why=(f"прочитано из маршрута «{r.get('name')}»: "
                             f"{field} = {reading.get('value')} {unit}".strip() + "."),
                    ))
        for n, note in enumerate(routes.get("notes", []), 1):
            add(item(
                "note", f"note-{n}", note.get("owner") or "Проект",
                note.get("reason") or "",
                note.get("refs") or [],
                [("источник", note.get("text"))],
                note.get("text") or "",
                "held",
                why=(f"отказ при разборе: {note.get('reason') or 'причина не указана'} "
                     f"Источник: «{_oneline(note.get('text'), 160)}»."),
            ))
        for n, inst in enumerate(routes.get("installations", []), 1):
            add(item(
                "installation", f"inst-{n}", inst.get("kind") or "установка",
                " ".join((inst.get("text") or "").split())[:160],
                [inst.get("ref")] if inst.get("ref") else [],
                why=(f"формулировка «{_oneline(inst.get('text'), 160)}» распознана "
                     f"как установка объекта типа {inst.get('kind') or '—'}."),
            ))

    if facts:
        for n, f in enumerate(facts.get("facts", []), 1):
            value = f.get("value")
            unit = f.get("unit") or ""
            reason = f.get("withheld_reason")
            why = f"извлечено поле «{f.get('field')}» (роль {f.get('role') or '—'})"
            if f.get("condition"):
                why += f"; условие: {_oneline(f.get('condition'), 140)}"
            why += (f"; не записано: {reason}." if reason
                    else "; значение прошло проверки.")
            add(item(
                "fact", f"fact-{n}", f"{f.get('field')} = {value} {unit}".strip(),
                f.get("owner") or "",
                f.get("refs") or [],
                [
                    ("роль", f.get("role")),
                    ("лист", f.get("sheet") or "—"),
                    ("состояние", "не записано" if reason else "записано"),
                    ("причина", reason or "—"),
                    ("условие", f.get("condition") or "—"),
                ],
                f.get("raw") or "",
                "held" if reason else "ok",
                why=why,
            ))
        for n, m in enumerate(facts.get("materials", []), 1):
            add(item(
                "material", f"mat-{n}", f"{m.get('mark')}",
                f"{m.get('quantity')} {m.get('unit')} · {m.get('scope')}",
                m.get("refs") or [],
                [("основание", m.get("basis"))],
                why=(f"строка спецификации ({m.get('category') or '—'}): "
                     f"«{_oneline(m.get('mark'), 100)}», "
                     f"{m.get('quantity')} {m.get('unit')}. {m.get('basis') or ''}".strip()),
            ))
        for n, row in enumerate((facts.get("apparatus_ledger") or {}).get("rows", []), 1):
            enum = {
                "count_matches_enumeration": "количество совпало с перечнем опор",
                "count_enumeration_mismatch": "количество и перечень опор расходятся",
                "enumeration_range_not_expanded": "перечень опор задан диапазоном",
            }.get(row.get("enumeration_status"), row.get("enumeration_status") or "перечень не проверен")
            add(item(
                "apparatus", f"app-{n}", row.get("name_raw") or "аппарат",
                f"стр. {row.get('page')} · {row.get('mark_raw') or '—'}",
                row.get("source_refs") or [],
                [
                    ("количество", row.get("count_value")),
                    ("единица", row.get("unit_raw") or "—"),
                    ("опубликовано", "да" if row.get("publishable") else "нет"),
                    ("на опору", "да" if row.get("local_one_per_support") else "нет"),
                ],
                status="ok" if row.get("publishable") else "held",
                why=(f"строка ведомости аппаратов на стр. {row.get('page')}: "
                     f"«{_oneline(row.get('name_raw'), 90)}», "
                     f"количество {row.get('count_raw')}; {enum}. "
                     f"{'Опубликована.' if row.get('publishable') else 'Не опубликована.'}"),
            ))

    if project:
        for n, w in enumerate(project.get("writes", []), 1):
            fact = next((f for f in project.get("facts", []) if f.get("fact_id") == w.get("fact_id")), None)
            refs = []
            if fact:
                for p in fact.get("provenance") or []:
                    refs.append(p.get("ref") or p.get("source_id") or
                                f"p{p.get('page')}:{p.get('method')}:{p.get('block_index', '')}")
            add(item(
                "write", f"write-{n}", f"{w.get('sheet')}!{w.get('cell')} = {w.get('value')}",
                w.get("field_key") or "",
                refs,
                [("строка", w.get("row")), ("роль строки", w.get("row_role")),
                 ("путь заголовка", w.get("semantic_header_path")),
                 ("факт", w.get("fact_id"))],
                status="ok",
                why=(f"запись в книгу: поле «{w.get('field_key') or '—'}» → "
                     f"{w.get('sheet')}!{w.get('cell')}; строка {w.get('row')} "
                     f"({w.get('row_role') or '—'}); заголовок "
                     f"«{_oneline(w.get('semantic_header_path'), 120)}»."),
            ))

    return items, accounted


def build_unseen(records, accounted):
    items = []
    for ref, rec in records.items():
        if ref in accounted:
            continue
        match = TRIGGERS.search(rec.get("text") or "")
        if not match:
            continue
        items.append(item(
            "unseen", f"unseen-{len(items) + 1}",
            " ".join((rec.get("text") or "").split())[:120],
            f"стр. {rec.get('page')} · {rec.get('method')} · не участвовало в разборе",
            [ref],
            [("полный текст", rec.get("text"))],
            rec.get("text") or "",
            "unseen",
            why=(f"в блоке есть слово «{match.group(0)}», но его не использовали ни маршрут, "
                 f"ни замечание, ни факт, ни ведомость — покрытие не подтверждено."),
        ))
    return items


# ------------------------------------------------------------------------ boxes


def _percent(rec, info, dpi):
    """Map one evidence box into percentages of its rendered page image."""
    w_pt, h_pt = info["size_pt"]
    ocr_dpi = (info.get("render") or {}).get("dpi") or 150
    scale = dpi / (ocr_dpi if rec.get("method") == "ocr" else 72.0)
    x0, y0, x1, y1 = rec["box"]
    width_px, height_px = w_pt * dpi / 72.0, h_pt * dpi / 72.0
    left, top, right, bottom = x0 * scale, y0 * scale, x1 * scale, y1 * scale
    if not (-2 <= left <= width_px + 2 and -2 <= top <= height_px + 2
            and right > left and bottom > top):
        return None
    return {
        "x": round(left / width_px * 100, 3),
        "y": round(top / height_px * 100, 3),
        "w": round((right - left) / width_px * 100, 3),
        "h": round((bottom - top) / height_px * 100, 3),
        "pt": [round(v, 2) for v in (
            x0 * (72.0 / ocr_dpi if rec.get("method") == "ocr" else 1.0),
            y0 * (72.0 / ocr_dpi if rec.get("method") == "ocr" else 1.0),
            x1 * (72.0 / ocr_dpi if rec.get("method") == "ocr" else 1.0),
            y1 * (72.0 / ocr_dpi if rec.get("method") == "ocr" else 1.0),
        )],
    }


def build_boxes(items, records, pages, dpi):
    """Map every referenced block into percentage coordinates of its page image."""
    page_info = {p["page"]: p for p in pages}
    box_by_ref = {}
    warnings = []
    for entry in items:
        for ref in entry["refs"]:
            if ref in box_by_ref:
                box_by_ref[ref]["kinds"].append(entry["kind"])
                continue
            rec = records.get(ref)
            if not rec or not rec.get("box"):
                continue
            info = page_info.get(rec.get("page"))
            if not info:
                continue
            geometry = _percent(rec, info, dpi)
            if geometry is None:
                warnings.append(f"{ref}: box outside page")
                continue
            box_by_ref[ref] = {"ref": ref, "page": rec.get("page"), "method": rec.get("method"),
                               "kind": entry["kind"], "kinds": [entry["kind"]],
                               "text": rec.get("text", ""), "score": rec.get("score"),
                               **geometry}
    # One box per ref, coloured by the most structural claim on that ref.
    for box in box_by_ref.values():
        box["kind"] = next((k for k in PRIORITY if k in box["kinds"]), box["kinds"][0])
    return box_by_ref, warnings


def build_plain_blocks(records, box_by_ref, pages, dpi):
    """Every extracted block that no artifact claimed, as a faint outline.

    This is what separates "read but unused" from "not read at all": without it
    both look like blank paper.
    """
    page_info = {p["page"]: p for p in pages}
    out = {}
    for ref, rec in records.items():
        if ref in box_by_ref or not rec.get("box"):
            continue
        info = page_info.get(rec.get("page"))
        if not info:
            continue
        geometry = _percent(rec, info, dpi)
        if geometry is None:
            continue
        out.setdefault(rec["page"], []).append({"ref": ref, "method": rec.get("method"),
                                                "text": rec.get("text", ""),
                                                "score": rec.get("score"), **geometry})
    return out


# ------------------------------------------------------------------------ pages


def render_pages(pdf_path: Path, doc: dict, out: Path, dpi: int):
    pages_dir = out / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    pages, warnings = [], []
    zoom = dpi / 72.0
    with pymupdf.open(pdf_path) as source:
        for page in doc["pages"]:
            number = page["page"]
            # Rotated pages render as displayed and the extraction boxes use the
            # same space, so no extra transform is applied here (verified on the
            # 270-degree drawing pages of the example document).
            target = source.load_page(number - 1)
            pixmap = target.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            name = f"p{number:04d}.jpg"
            pixmap.pil_save(str(pages_dir / name), format="JPEG", quality=82, optimize=True)
            pages.append({
                "page": number,
                "img": f"pages/{name}",
                "size_pt": page["size_pt"],
                "px": [pixmap.width, pixmap.height],
                "render": page.get("render") or {},
                "boxes": [],
            })
    return pages, warnings


def render_proof(pdf_path: Path, doc: dict, box_by_ref: dict, counts: dict, out: Path):
    colours = {kind: tuple(int(hex[i:i + 2], 16) / 255 for i in (1, 3, 5)) for kind, (_, hex, _) in KINDS.items()}
    with pymupdf.open(pdf_path) as source:
        # Draw first: inserting the legend page shifts every page index by one.
        for box in box_by_ref.values():
            page = source.load_page(box["page"] - 1)
            page.draw_rect(pymupdf.Rect(box["pt"]), color=colours[box["kind"]], width=1.2)
        legend = source.new_page(0, width=595, height=842)
        y = 60
        legend.insert_text((48, y), "ai36-pdf viewer - annotated proof copy", fontsize=14)
        legend.insert_text((48, y + 16), "Boxes mark the blocks the pipeline looked at.", fontsize=9)
        y += 52
        for kind, (label, _, _) in KINDS.items():
            if not counts.get(kind):
                continue
            legend.draw_rect(pymupdf.Rect(48, y - 8, 66, y + 2), color=colours[kind], width=1.2)
            legend.insert_text((78, y), f"{kind:<13} {counts[kind]:>5}", fontsize=9)
            y += 20
        y += 16
        legend.insert_text((48, y), "unseen = trigger word present, never consumed by the pipeline.", fontsize=8)
        source.save(out / "proof.pdf", garbage=3, deflate=True)


# ------------------------------------------------------------------------- html


HTML = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>__TITLE__</title>
<link rel="stylesheet" href="viewer.css">
</head>
<body>
<header class="top">
  <div class="titles">
    <h1>__TITLE__</h1>
    <p class="doc">__DOC__</p>
  </div>
  <div class="tools">
    <span class="hint">кнопка «в PDF» — показать источник на странице</span>
    <a id="workbook" class="link-button" href="workbook.xlsx" download hidden
       title="скачать только листы шаблона">export xlsx</a>
    <a id="workbook-full" class="link-button" href="workbook-full.xlsx" download hidden
       title="скачать рабочую книгу вместе с листами аудита">export xlsx + audit</a>
    <a id="workbook-preview" class="link-button" href="workbook-preview.html"
       target="_blank" rel="noopener" hidden
       title="открыть записанные ячейки в новой вкладке">open table</a>
    <button id="toggle-blocks" title="показать все извлечённые блоки, включая неиспользованные">все блоки</button>
    <button id="toggle-order" title="порядок блоков: номер на каждом блоке и стрелка к следующему">порядок</button>
    <button id="zoom-out" title="мельче">A−</button>
    <button id="zoom-in" title="крупнее">A+</button>
  </div>
</header>
<div class="app">
  <main class="pages" id="pages"></main>
  <aside class="panel">
    <div class="search-wrap" id="search-wrap">
      <input id="search" type="search" placeholder="Поиск: текст блока или карточка" autocomplete="off">
      <div id="search-results" class="search-results" hidden></div>
    </div>
    <div class="coverage" id="coverage" hidden>
      <span id="coverage-text"></span>
      <span class="cov-btns">
        <button id="cov-prev" title="предыдущий неучтённый блок">‹</button>
        <button id="cov-next" title="следующий неучтённый блок">›</button>
      </span>
    </div>
    <div class="chips" id="chips"></div>
    <div class="groups" id="groups"></div>
  </aside>
</div>
<div id="block-pop" class="block-pop" role="dialog" aria-label="текст блока" hidden>
  <div class="pop-head">
    <span class="pop-num" id="pop-num"></span>
    <span class="pop-meta" id="pop-meta"></span>
    <button class="pop-close" id="pop-close" title="закрыть">×</button>
  </div>
  <pre id="pop-text"></pre>
  <div class="pop-foot"><button id="pop-card" hidden>открыть карточку</button></div>
</div>
<script type="application/json" id="data">__DATA__</script>
<script src="viewer.js"></script>
</body>
</html>
"""


def write_html(out: Path, title: str, doc_line: str, data: dict):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/")
    html = (HTML.replace("__TITLE__", _escape(title))
                .replace("__DOC__", _escape(doc_line))
                .replace("__DATA__", payload))
    (out / "index.html").write_text(html, encoding="utf-8")


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def write_workbook_preview(book_path: Path, out: Path, writes=None) -> int:
    """Write a compact HTML read-back of the cells the pipeline wrote.

    The old preview dumped every non-empty cell of the template into one giant
    table row, which was unreadable. Here one row is one written cell, grouped
    by sheet, and the value is read back from the saved workbook.
    """
    import openpyxl

    book = openpyxl.load_workbook(book_path, data_only=True)
    groups = {}
    missing = 0
    if writes:
        for write in writes:
            sheet = write.get("sheet") or "—"
            addr = write.get("cell") or "—"
            actual = None
            if sheet in book.sheetnames and addr != "—":
                actual = book[sheet][addr].value
            value = write.get("value") if actual is None else actual
            if actual is None:
                missing += 1
            groups.setdefault(sheet, []).append((addr, write, value))
    else:
        for ws in book.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if cell.value in (None, ""):
                        continue
                    groups.setdefault(ws.title, []).append((cell.coordinate, {}, cell.value))

    total = sum(len(rows) for rows in groups.values())
    sections = []
    for sheet in book.sheetnames:
        rows = groups.get(sheet)
        if not rows:
            continue
        body = []
        for addr, write, value in rows:
            field = write.get("field_key") or "—"
            row_no = write.get("row")
            header = write.get("semantic_header_path") or ""
            human = header or field
            key_line = field + (f" · строка {row_no}" if row_no is not None else "")
            shown = "—" if value in (None, "") else str(value)
            body.append(
                f"<tr><td class=cell>{_escape(addr)}</td>"
                f"<td class=field title=\"{_attr(key_line)}\">"
                f"<span class=what>{_escape(human)}</span>"
                f"<span class=key>{_escape(key_line)}</span></td>"
                f"<td class=value>{_escape(shown)}</td></tr>")
        sections.append(
            f"<section><h2>{_escape(sheet)}"
            f"<span>{len(rows)} {_plural(len(rows), 'ячейка', 'ячейки', 'ячеек')}</span>"
            f"</h2><table><colgroup><col class=c-addr><col class=c-field><col></colgroup>"
            f"<thead><tr><th>Ячейка</th><th>Поле в шаблоне</th><th>Значение</th></tr></thead>"
            f"<tbody>{''.join(body)}</tbody></table></section>")

    note = ""
    if writes and missing:
        note = (f"<p class=warn>{missing} из {total} ячеек не найдены в файле — "
                f"это расхождение, а не пустой шаблон.</p>")
    html = f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Записанные ячейки · {_escape(book_path.name)}</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#f6f8fa;color:#1f2328;
  font:13px/1.45 -apple-system,"Segoe UI",Roboto,Arial,sans-serif}}
.wrap{{max-width:1040px;margin:0 auto;padding:20px 18px 44px}}
header{{margin:0 0 16px}}
h1{{font-size:18px;margin:0 0 3px}}
.summary{{color:#656d76;font-size:12px;margin:0}}
section{{background:#fff;border:1px solid #d8dee4;border-radius:8px;
  margin:0 0 12px;overflow:hidden}}
h2{{display:flex;justify-content:space-between;align-items:baseline;gap:12px;
  font-size:13.5px;margin:0;padding:9px 14px;border-bottom:1px solid #eaeef2;
  background:#fbfcfd}}
h2 span{{color:#656d76;font-size:11px;font-weight:400}}
table{{width:100%;border-collapse:collapse;table-layout:fixed}}
col.c-addr{{width:84px}} col.c-field{{width:230px}}
th,td{{padding:6px 12px;text-align:left;vertical-align:top;
  border-bottom:1px solid #eef1f4;overflow-wrap:anywhere}}
tr:last-child td{{border-bottom:0}}
th{{font-size:10.5px;color:#656d76;text-transform:uppercase;letter-spacing:.04em;
  background:#fff;font-weight:600}}
td.cell{{font:12px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;color:#0969da}}
td.field{{font-size:12px;line-height:1.35}}
td.field .what{{display:block;color:#1f2328}}
td.field .key{{display:block;margin-top:1px;color:#656d76;
  font:10.5px/1.3 ui-monospace,SFMono-Regular,Menlo,monospace}}
td.value{{font-size:13px}}
.warn{{margin:0 0 12px;padding:7px 11px;border:1px solid #f0c2c7;border-radius:6px;
  background:#fff4f4;color:#a11b27;font-size:12px}}
@media (max-width:640px){{
  .wrap{{padding:14px 10px 32px}} col.c-field{{width:130px}}
  th,td{{padding:5px 8px}}
}}
</style></head><body>
<div class="wrap">
<header>
  <h1>{_escape(book_path.name)}</h1>
  <p class="summary">{total} {_plural(total, 'записанная ячейка', 'записанные ячейки', 'записанных ячеек')} ·
    {len(sections)} {_plural(len(sections), 'лист', 'листа', 'листов')} ·
    прочитано напрямую из файла, без Excel. Показаны только записанные ячейки,
    не заголовки шаблона.</p>
</header>
{note}
{''.join(sections)}
</div>
</body></html>"""
    (out / "workbook-preview.html").write_text(html, encoding="utf-8")
    return total


def _attr(text: str) -> str:
    return _escape(str(text)).replace('"', "&quot;")


def _escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def publish_workbook(source: Path, template: Path | None, out: Path):
    """Copy the run workbook, plus a template-only edition for download.

    The project run appends audit sheets (Сводка, Материалы, Примечания, …).
    Those are useful, but the downloaded file should match the customer
    template unless the reader explicitly asks for the audit edition.
    """
    import hashlib
    from copy import copy
    from datetime import datetime

    full_name = None
    dropped = []
    if template and template.exists():
        import openpyxl
        from openpyxl.styles import Color

        blank = openpyxl.load_workbook(template, read_only=True)
        keep = set(blank.sheetnames)
        blank.close()
        book = openpyxl.load_workbook(source)
        dropped = [name for name in book.sheetnames if name not in keep]
        if dropped:
            for name in dropped:
                book.remove(book[name])
            # A transparent/zero-alpha font makes filled cells look empty in
            # some viewers. Force opaque black on every written cell.
            for ws in book.worksheets:
                for row in ws.iter_rows():
                    for cell in row:
                        if cell.value in (None, ""):
                            continue
                        colour = cell.font.color if cell.font else None
                        if colour is not None and str(colour.rgb).upper() in ("00000000", "00FFFFFF"):
                            font = copy(cell.font)
                            font.color = Color(rgb="FF000000")
                            cell.font = font
            # Excel opens on A1 by default, while the filled cells sit far to the
            # right (N/O/AA/AC). Jump to the first written cell so the result is
            # visible immediately instead of looking like an empty form.
            first_sheet = None
            for index, ws in enumerate(book.worksheets):
                for row in ws.iter_rows(min_row=4):
                    filled = next((c for c in row if c.value not in (None, "")), None)
                    if filled:
                        ws.sheet_view.selection[0].activeCell = filled.coordinate
                        ws.sheet_view.selection[0].sqref = filled.coordinate
                        ws.sheet_view.topLeftCell = filled.coordinate
                        ws.sheet_view.zoomScale = 80
                        if first_sheet is None:
                            first_sheet = index
                        break
            if first_sheet is not None:
                book.active = first_sheet
            book.save(out / "workbook.xlsx")
            shutil.copy2(source, out / "workbook-full.xlsx")
            full_name = "workbook-full.xlsx"
        else:
            shutil.copy2(source, out / "workbook.xlsx")
    else:
        shutil.copy2(source, out / "workbook.xlsx")

    # Unique download name per build: a cached workbook.xlsx from an earlier
    # build is otherwise easy to mistake for the current one.
    data = (out / "workbook.xlsx").read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:10]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    unique = f"workbook-{stamp}-{digest}.xlsx"
    shutil.copy2(out / "workbook.xlsx", out / unique)

    full_unique = None
    if full_name:
        full_data = (out / full_name).read_bytes()
        full_digest = hashlib.sha256(full_data).hexdigest()[:10]
        full_unique = f"workbook-full-{stamp}-{full_digest}.xlsx"
        shutil.copy2(out / full_name, out / full_unique)
    return unique, full_unique, dropped


# ------------------------------------------------------------------------- main


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--prepared", type=Path, required=True)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--routes", type=Path)
    parser.add_argument("--facts", type=Path)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--workbook", type=Path, help="project.xlsx to publish next to the viewer")
    parser.add_argument("--template", type=Path,
                        help="blank template; download keeps only its sheets")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dpi", type=int, default=110)
    parser.add_argument("--title", default="")
    parser.add_argument("--no-proof", action="store_true", help="skip the annotated PDF")
    args = parser.parse_args(argv)

    if args.out.exists():
        shutil.rmtree(args.out)
    args.out.mkdir(parents=True)

    doc = load_json(args.prepared)
    evidence = load_json(args.evidence)
    records = (evidence or {}).get("records") or records_from_prepared(doc)
    prepared = prepared_block_facts(doc)
    for ref, record in records.items():
        facts = prepared.get(ref) or {}
        if not record.get("text") and facts.get("text"):
            record["text"] = facts["text"]
        if record.get("score") is None and facts.get("score") is not None:
            record["score"] = facts["score"]
    routes = load_json(args.routes)
    facts = load_json(args.facts)
    project = load_json(args.project)

    items, accounted = build_items(routes, facts, project)
    unseen = build_unseen(records, accounted)
    items.extend(unseen)

    pages, page_warnings = render_pages(args.pdf, doc, args.out, args.dpi)
    boxes, box_warnings = build_boxes(items, records, pages, args.dpi)
    plain = build_plain_blocks(records, boxes, pages, args.dpi)
    for page in pages:
        page["boxes"] = [b for b in boxes.values() if b["page"] == page["page"]]
        page["blocks"] = plain.get(page["page"], [])
    plain_count = sum(len(p["blocks"]) for p in pages)

    counts = {}
    for entry in items:
        counts[entry["kind"]] = counts.get(entry["kind"], 0) + 1
    boxes_per_kind = {}
    for box in boxes.values():
        boxes_per_kind[box["kind"]] = boxes_per_kind.get(box["kind"], 0) + 1

    title = args.title or f"Разбор: {args.pdf.name}"
    doc_line = (f"{doc['document'].get('page_count')} стр · "
                f"sha256 {doc['document'].get('sha256', '')[:12]} · "
                f"{len(records)} блоков · {len(boxes)} рамок")

    workbook = None
    workbook_full = None
    workbook_extra = []
    workbook_preview = None
    writes = (project or {}).get("writes", [])
    if args.workbook and args.workbook.exists():
        workbook, workbook_full, workbook_extra = publish_workbook(
            args.workbook, args.template, args.out)
        write_workbook_preview(args.out / "workbook.xlsx", args.out, writes)
        workbook_preview = "workbook-preview.html"

    data = {
        "title": title,
        "document": doc["document"],
        "counts": counts,
        "boxCounts": boxes_per_kind,
        "plainBlocks": plain_count,
        "kinds": {k: {"label": v[0], "color": v[1], "desc": v[2]} for k, v in KINDS.items()},
        "pages": pages,
        "items": items,
        "workbook": {
            "file": workbook,
            "full": workbook_full,
            "preview": workbook_preview,
            "extraSheets": workbook_extra,
            "writes": len(writes),
            "sheets": sorted({w.get("sheet") for w in writes if w.get("sheet")}),
        },
    }
    write_html(args.out, title, doc_line, data)
    (args.out / "viewer.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for name in ("viewer.css", "viewer.js"):
        shutil.copy(ASSETS / name, args.out / name)
    if not args.no_proof:
        try:
            render_proof(args.pdf, doc, boxes, counts, args.out)
        except Exception as error:  # a broken proof must not hide the viewer
            page_warnings.append(f"proof.pdf skipped: {type(error).__name__}: {error}")

    print(json.dumps({
        "out": str(args.out),
        "pages": len(pages),
        "items": counts,
        "boxes": len(boxes),
        "plain_blocks": plain_count,
        "unaccounted_triggers": len(unseen),
        "warnings": page_warnings + box_warnings[:12],
        "warning_count": len(page_warnings) + len(box_warnings),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
