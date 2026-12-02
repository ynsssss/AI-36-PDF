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
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

import pymupdf

from ai36_pdf.borders import detect_tables
from ai36_pdf.table_cells import viewer_records

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"

# Vision trigger words used for the coverage audit. Deliberately narrow: these
# are the words that introduce an engineering commitment, not every mention of
# construction in prose.
TRIGGERS = re.compile(r"строительств|монтаж|установк", re.I)

# Draw order and colour. `unseen` is last so it is never hidden by another kind.
# label, colour, and a one-line answer to "why is this group here?".
KINDS = {
    "table": ("Границы таблиц", "#bf3989",
              "Сетка, найденная PyMuPDF по векторным линиям; только геометрия и текст ячеек."),
    "tableframe": ("Рамки листов", "#8c959f",
                   "Рамка чертёжного листа и штамп: PyMuPDF принял её за таблицу, это не данные."),
    "route": ("Маршруты", "#1a7f37",
              "Строительство линии: что строят, откуда и куда."),
    "note": ("Примечания", "#b26a00",
             "Прочитано, но не записано в шаблон; рядом указана причина."),
    "packet": ("На проверку", "#8250df",
               "Спорные значения: варианты собраны, решение ещё не принято."),
    "installation": ("Установки", "#6f42c1",
                     "Упоминание устанавливаемого объекта: СТП, щит, аппарат."),
    "fact": ("Значения", "#0969da",
             "Отдельные значения из текста и таблиц."),
    "material": ("Материалы", "#0f766e",
                 "Позиции спецификации; к опорам пока не распределены."),
    "apparatus": ("Аппараты", "#7c2d12",
                  "Строки ведомости: наименование, количество, единица."),
    "unseen": ("Без карточки", "#cf222e",
               "Есть ключевое слово, но ни одна карточка на блок не ссылается."),
    "write": ("Ячейки Excel", "#6e7781",
              "Записано в шаблон: лист!ячейка = значение."),
}
PRIORITY = ["tableframe", "table", "route", "note", "packet", "installation", "fact", "material", "apparatus", "write", "unseen"]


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


def item(kind, ident, title, subtitle="", refs=(), fields=(), text="", status="", why="", key=""):
    why = why or ""
    if why:
        why = why[0].upper() + why[1:]
    return {
        "id": ident,
        "kind": kind,
        "title": title,
        "sub": subtitle,
        "refs": list(dict.fromkeys(r for r in refs if r)),
        "fields": [[str(k), "" if v is None else str(v)] for k, v in fields],
        "text": text or "",
        "status": status,
        "why": why,
        "key": key or "",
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
                    ("исправления OCR", "; ".join(
                        f"{x.get('raw')} → {x.get('value')} ({x.get('kind')})"
                        for x in (r.get("repairs") or [])) or "—"),
                ],
                r.get("name", ""),
                "held" if held else "ok",
                why=why,
                key=r.get("id") or "",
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
                    ("ячейки", ", ".join(c["ref"] for c in (f.get("cells") or ())[:8]) or "—"),
                    ("ячейки на проверку", ", ".join(
                        c["ref"] for c in (f.get("cell_review") or ())[:8]) or "—"),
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
        # Every extracted project fact gets its own card. Without it a cell
        # click has no fact to open and falls through to whichever other card
        # happens to cite the same source block.
        for n, f in enumerate(project.get("project_facts") or [], 1):
            value = f.get("value")
            unit = f.get("unit") or ""
            reason = f.get("withheld_reason")
            if reason is None and f.get("unassigned"):
                reason = "Владелец не установлен"
            cells = f.get("cells") or []
            review = f.get("cell_review") or []
            why = (f"прочитано из PDF, поле «{f.get('field')}» "
                   f"(роль {f.get('role') or '—'})")
            if f.get("condition"):
                why += f"; условие: {_oneline(f.get('condition'), 160)}"
            if cells:
                why += f"; ячеек-доказательств: {len(cells)}"
            if review:
                why += f"; ячеек на проверку: {len(review)}"
            why += f"; в шаблон: {f.get('sheet') or 'не записано'}."
            add(item(
                "fact", f"pfact-{n}",
                f"{f.get('field')} = {'значение не выбрано' if value is None else value} {unit}".strip(),
                f.get("owner") or "",
                f.get("refs") or [],
                [
                    ("роль", f.get("role")),
                    ("лист", f.get("sheet") or "—"),
                    ("состояние", "не записано" if reason else "записано"),
                    ("причина", reason or "—"),
                    ("условие", f.get("condition") or "—"),
                    ("ячейки", ", ".join(c["ref"] for c in cells[:8]) or "—"),
                    ("ячейки на проверку", ", ".join(c["ref"] for c in review[:8]) or "—"),
                ],
                f.get("raw") or "",
                "held" if reason else "ok",
                why=why,
            ))

        # Route notes are already cards above. Project-level notes add the
        # refusals raised by the later rules: mostly specification rows that
        # were read but deliberately left out of the material ledger.
        seen = {(n.get("owner"), n.get("text"), n.get("reason"))
                for n in (routes or {}).get("notes", [])}
        for note in project.get("notes", []):
            key = (note.get("owner"), note.get("text"), note.get("reason"))
            if key in seen:
                continue
            add(item(
                "note", f"pnote-{len(items) + 1}", note.get("owner") or "Проект",
                note.get("reason") or "",
                note.get("refs") or [],
                [("источник", note.get("text")), ("причина", note.get("reason"))],
                note.get("text") or "",
                "held",
                why=(f"правило проекта: {note.get('reason') or 'причина не указана'} "
                     f"Источник: «{_oneline(note.get('text'), 160)}»."),
                key=note.get("owner_id") or "",
            ))

        for n, packet in enumerate(project.get("adjudication_packets") or [], 1):
            candidates = packet.get("candidates") or []
            rendered = "; ".join(
                f"{c.get('id') or '—'}: {c.get('value')} {c.get('unit') or ''}".strip()
                for c in candidates)
            add(item(
                "packet", f"packet-{n}",
                "На проверку: " + (packet.get("field") or "поле"),
                packet.get("owner") or "",
                packet.get("refs") or [],
                [
                    ("вопрос", packet.get("question")),
                    ("варианты", rendered),
                    ("допустимые решения", ", ".join(packet.get("allowed_relations") or [])),
                    ("состояние", "ждёт решения"),
                ],
                rendered,
                "held",
                why=(f"правила не выбрали значение: {packet.get('question') or packet.get('field')}. "
                     f"Собраны варианты: {rendered}. Поле остаётся пустым до решения."),
                key=packet.get("id") or "",
            ))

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
                key=w.get("fact_id") or "",
            ))

    return items, accounted


def build_table_items(tables):
    """One card per detected grid.  The card says what was detected, not what it means."""
    items = []
    for table in tables:
        ref = table["table_id"]
        frame = bool(table.get("sheet_frame"))
        kind = "tableframe" if frame else "table"
        cells = [cell["text"] for row in table.get("rows", [])
                 for cell in row.get("cells", []) if cell and cell.get("text")]
        preview = " / ".join(cells)
        warnings = "; ".join(table.get("warnings") or []) or "—"
        items.append(item(
            kind, ref.replace(":", "-"),
            (f"Рамка листа {table['row_count']}×{table['col_count']}" if frame
             else f"Сетка {table['row_count']}×{table['col_count']}"),
            f"стр. {table['page']} · {table['method']}",
            [ref],
            [
                ("страница", table["page"]),
                ("строк", table["row_count"]),
                ("столбцов", table["col_count"]),
                ("ячеек", table["cell_count"]),
                ("непустых", table["nonempty_cells"]),
                ("метод", table["method"]),
                ("качество", "рамка листа" if frame else
                 ("ок" if table.get("plausible") else "проверить")),
                ("предупреждения", warnings),
            ],
            preview,
            "held" if frame or not table.get("plausible") else "ok",
            why=(f"PyMuPDF нашёл по векторным линиям сетку {table['row_count']}×"
                 f"{table['col_count']} на весь лист. Это рамка чертёжного листа и штамп, "
                 f"а не таблица данных; строки штампа нельзя читать как инженерные значения."
                 if frame else
                 f"Сетка найдена по линиям таблицы: {table['row_count']} строк, "
                 f"{table['col_count']} столбцов, {table['nonempty_cells']} непустых ячеек. "
                 f"Это только разметка страницы; значения ещё не прошли инженерные правила."),
            key=ref,
        ))
    return items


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


# ----------------------------------------------------------------------- trace


def _step(label, value, state=""):
    return {"label": label, "value": "" if value is None else str(value), "state": state}


def _ref_summary(refs):
    if not refs:
        return "нет привязки к блоку"
    pages = sorted({int(m.group(1)) for ref in refs
                    if (m := re.match(r"p(\d+):", ref))})
    ocr = sum(1 for ref in refs if ":ocr:" in ref)
    bits = [f"{len(refs)} {_plural(len(refs), 'блок', 'блока', 'блоков')}"]
    if pages:
        shown = ", ".join(str(p) for p in pages[:4])
        bits.append("стр. " + shown + ("…" if len(pages) > 4 else ""))
    if ocr:
        bits.append(f"OCR {ocr}")
    return " · ".join(bits)


# Human names for the few field keys that can remain unassigned on a route.
FIELD_LABELS = {
    "length.route_km": "протяжённость маршрута",
    "conductor.mark": "марка провода",
    "line.name": "наименование",
    "line.kind": "объект",
    "line.nominal_voltage_kv": "напряжение",
}


def _human_fields(value):
    keys = [k.strip() for k in str(value or "").split(",")
            if k.strip() and k.strip() != "—"]
    return ", ".join(FIELD_LABELS.get(k, k) for k in keys)


def attach_traces(items, project):
    """Give every card four plain steps: where → what → decision → destination.

    Labels are question words so a reader does not need the pipeline glossary:
    «откуда», «что нашли», «что решили», «куда записали».

    Project runs write two things: cells in the customer template (the `writes`
    list) and rows in the audit sheets. Cards that never reach a template cell
    still reach an audit sheet, so the last step names the sheet instead of
    pretending the item vanished.
    """
    audit = bool(project)
    by_route = {}
    for write in (project or {}).get("writes", []):
        fact_id = write.get("fact_id") or ""
        if fact_id.startswith("route:"):
            route_id = ":".join(fact_id.split(":")[:2])
            by_route.setdefault(route_id, []).append(write)

    def template(cells):
        names = ", ".join(f"{w.get('sheet')}!{w.get('cell')}" for w in cells[:4])
        return "В Excel, шаблон: " + names + ("…" if len(cells) > 4 else "")

    def audit_sheet(name):
        return f"В Excel, лист аудита «{name}»"

    for entry in items:
        fields = {k: v for k, v in entry.get("fields") or []}
        refs = entry.get("refs") or []
        src = _step("откуда", _ref_summary(refs), "source")
        kind = entry["kind"]

        if kind == "route":
            held = _human_fields(fields.get("не заполнено", "—"))
            cells = by_route.get(entry.get("key"), [])
            steps = [
                src,
                _step("что нашли", "Маршрут: " + _oneline(entry.get("sub"), 70), "ok"),
                _step("что решили",
                      ("Принят полностью" if not held else
                       "Принят частично — не хватает: " + held),
                      "ok" if not held else "held"),
                _step("куда записали",
                      template(cells) if cells else
                      (audit_sheet("Объекты проекта") if audit else "Никуда"),
                      "write" if (cells or audit) else "none"),
            ]
        elif kind == "note":
            reason = fields.get("причина") or entry.get("sub") or "причина не указана"
            owner = entry.get("title") or ""
            is_spec = "Ведомость" in owner or "спецификац" in owner.lower()
            steps = [
                src,
                _step("что нашли",
                      "Строка спецификации" if is_spec else "Замечание к объекту",
                      "ok"),
                _step("что решили", _oneline(reason, 150), "held"),
                _step("куда записали",
                      audit_sheet("Примечания и источники") if audit else "Никуда",
                      "write" if audit else "none"),
            ]
        elif kind == "packet":
            options = fields.get("варианты") or entry.get("sub") or ""
            steps = [
                src,
                _step("что нашли", "Спорные варианты: " + _oneline(options, 120), "held"),
                _step("что решили", "Правила не выбрали значение — нужна проверка", "held"),
                _step("куда записали", "Пока никуда — поле не заполнено", "none"),
            ]
        elif kind == "installation":
            steps = [
                src,
                _step("что нашли",
                      "Упоминание установки: " + _oneline(entry.get("title"), 56), "ok"),
                _step("что решили", "Учтено только как упоминание", "ok"),
                _step("куда записали", "Отдельной записи нет", "none"),
            ]
        elif kind == "fact":
            held = "не записано" in (fields.get("состояние") or "")
            steps = [
                src,
                _step("что нашли", _oneline(entry.get("title"), 88), "ok"),
                _step("что решили",
                      ("Отклонено: " + _oneline(fields.get("причина"), 130))
                      if held else "Прошло проверки",
                      "held" if held else "ok"),
                _step("куда записали",
                      "Никуда" if held else
                      (audit_sheet("Характеристики проекта") if audit
                       else "Пока никуда"),
                      "none" if held else ("write" if audit else "none")),
            ]
        elif kind == "material":
            steps = [
                src,
                _step("что нашли",
                      "Строка спецификации: " + _oneline(entry.get("title"), 62), "ok"),
                _step("что решили",
                      "Оставлено в спецификации, к объектам не привязано", "held"),
                _step("куда записали",
                      audit_sheet("Материалы") if audit else "Никуда",
                      "write" if audit else "none"),
            ]
        elif kind == "apparatus":
            published = fields.get("опубликовано") == "да"
            steps = [
                src,
                _step("что нашли",
                      "Строка ведомости: " + _oneline(entry.get("title"), 62), "ok"),
                _step("что решили", "Опубликована" if published else "Не опубликована",
                      "ok" if published else "held"),
                _step("куда записали",
                      (audit_sheet("Ведомость аппаратов") if audit else "В ведомость")
                      if published else "Никуда",
                      "write" if published else "none"),
            ]
        elif kind == "table":
            steps = [
                src,
                _step("что нашли",
                      f"Сетка {fields.get('строк', '?')}×{fields.get('столбцов', '?')}, "
                      f"непустых ячеек: {fields.get('непустых', '?')}", "ok"),
                _step("что решили",
                      "Только геометрия; текст ячеек ещё не является инженерным фактом",
                      "held"),
                _step("куда записали", "Никуда — слой просмотра", "none"),
            ]
        elif kind == "tableframe":
            steps = [
                src,
                _step("что нашли",
                      f"Рамка листа {fields.get('строк', '?')}×{fields.get('столбцов', '?')}",
                      "held"),
                _step("что решили",
                      "Это рамка и штамп чертежа, а не таблица данных", "held"),
                _step("куда записали", "Никуда — ложное срабатывание сохранено для проверки",
                      "none"),
            ]
        elif kind == "unseen":
            match = TRIGGERS.search(entry.get("text") or "")
            word = match.group(0) if match else "строительство/монтаж/установка"
            steps = [
                src,
                _step("что нашли", f"Ключевое слово «{word}»", "held"),
                _step("что решили", "Блок остался без карточки", "held"),
                _step("куда записали", "Никуда — блок не учтён", "none"),
            ]
        else:  # write
            header = fields.get("путь заголовка") or fields.get("факт") or ""
            label = header.split(" / ")[-1].strip() or entry.get("sub") or "поле"
            cell = (entry.get("title") or "").split(" = ")[0]
            steps = [
                src,
                _step("что нашли", f"Поле шаблона «{label}»", "ok"),
                _step("что решили", "Допущено к записи", "ok"),
                _step("куда записали", "В Excel, шаблон: " + cell, "write"),
            ]
        entry["trace"] = steps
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


def build_table_layers(tables, pages, dpi):
    """Turn table bboxes/cells into page-percent geometry and clickable table boxes."""
    page_info = {p["page"]: p for p in pages}
    grids = {}
    boxes = []
    for table in tables:
        info = page_info.get(table["page"])
        if not info or not table.get("bbox_pt"):
            continue
        outer = _percent({"box": table["bbox_pt"], "method": "native_text"}, info, dpi)
        if outer is None:
            continue
        cells = []
        for row in table.get("rows", []):
            for cell in row.get("cells", []):
                if not cell or not cell.get("bbox_pt"):
                    continue
                geometry = _percent({"box": cell["bbox_pt"], "method": "native_text"},
                                    info, dpi)
                if geometry is not None:
                    cells.append({key: geometry[key] for key in ("x", "y", "w", "h")})
        grid = {
            "table_id": table["table_id"],
            "page": table["page"],
            "x": outer["x"], "y": outer["y"], "w": outer["w"], "h": outer["h"],
            "cells": cells,
            "row_count": table["row_count"],
            "col_count": table["col_count"],
            "plausible": table.get("plausible"),
            "sheet_frame": bool(table.get("sheet_frame")),
            "warnings": table.get("warnings") or [],
        }
        grids.setdefault(table["page"], []).append(grid)
        text = " / ".join(cell["text"] for row in table.get("rows", [])
                          for cell in row.get("cells", []) if cell and cell.get("text"))
        boxes.append({
            "ref": table["table_id"],
            "page": table["page"],
            "method": "native_text",
            "kind": "tableframe" if table.get("sheet_frame") else "table",
            "kinds": ["tableframe" if table.get("sheet_frame") else "table"],
            "text": text,
            "score": None,
            **outer,
        })
    return grids, boxes


def build_cells(project, pages, dpi):
    """Draw the exact grid cells a fact cites, with its field and value.

    These boxes are a separate layer: they never replace the block evidence,
    and a low-confidence cell is drawn in the review style rather than hidden.
    """
    page_info = {p["page"]: p for p in pages}
    cells = {}
    for index, fact in enumerate((project or {}).get("project_facts") or [], 1):
        card = f"pfact-{index}"
        value = fact.get("value")
        shown = "значение не выбрано" if value is None else f"{value} {fact.get('unit') or ''}".strip()
        label = f"{fact.get('field')} = {shown}"
        refs = fact.get("refs") or []
        fact_ref = refs[0] if refs else None
        for review, group in ((False, fact.get("cells") or ()),
                              (True, fact.get("cell_review") or ())):
            for cell in group:
                if not cell.get("box") or len(cell["box"]) != 4:
                    continue
                info = page_info.get(cell.get("page"))
                if not info:
                    continue
                geometry = _percent({"box": cell["box"], "method": "native_text"},
                                    info, dpi)
                if geometry is None:
                    continue
                entry = cells.setdefault((cell["ref"], card), {
                    "ref": cell["ref"], "page": cell["page"],
                    "card": card, "fact_ref": fact_ref, "labels": [],
                    "text": cell.get("text") or "",
                    "conf": cell.get("conf"), "review": False, **geometry,
                })
                if label not in entry["labels"]:
                    entry["labels"].append(label)
                entry["review"] = entry["review"] or review
    by_page = {}
    for entry in cells.values():
        by_page.setdefault(entry["page"], []).append(entry)
    return by_page, len(cells)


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
    """Every extracted block with a box, claimed or not.

    The text layer is independent of the evidence layer: a block used by a card
    is still a text block.  ``claimed`` lets the viewer hide the duplicate while
    the coloured evidence box is visible.
    """
    page_info = {p["page"]: p for p in pages}
    out = {}
    for ref, rec in records.items():
        if not rec.get("box"):
            continue
        info = page_info.get(rec.get("page"))
        if not info:
            continue
        geometry = _percent(rec, info, dpi)
        if geometry is None:
            continue
        out.setdefault(rec["page"], []).append({
            "ref": ref,
            "method": rec.get("method"),
            "text": rec.get("text", ""),
            "score": rec.get("score"),
            "claimed": ref in box_by_ref,
            **geometry,
        })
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
<link rel="stylesheet" href="viewer.css?v=__ASSET_V__">
</head>
<body>
<header class="top">
  <div class="titles">
    <h1>__TITLE__</h1>
    <p class="doc">__DOC__</p>
  </div>
  <div class="tools">
    <a id="workbook" class="link-button" href="workbook.xlsx" download hidden
       title="download template sheets only">export xlsx</a>
    <a id="workbook-full" class="link-button" href="workbook-full.xlsx" download hidden
       title="download the run workbook with audit sheets">export xlsx + audit</a>
    <a id="workbook-preview" class="link-button" href="workbook-preview.html"
       target="_blank" rel="noopener" hidden
       title="open the sheet grid in a new tab">open table</a>
    <details class="menu" id="layout-menu">
      <summary title="show or hide page layers">layout</summary>
      <div class="menu-body">
        <label class="check" id="row-evidence" title="show the boxes that produced routes, facts, notes and writes">
          <input type="checkbox" id="opt-evidence" checked> evidence boxes
        </label>
        <label class="check" id="row-blocks" title="show every extracted text block, including blocks already used by a card">
          <input type="checkbox" id="opt-blocks" checked> text blocks
        </label>
        <label class="check" id="row-native" title="show boxes from the PDF text layer">
          <input type="checkbox" id="opt-native" checked> native text
        </label>
        <label class="check" id="row-ocr" title="show boxes from OCR">
          <input type="checkbox" id="opt-ocr" checked> OCR text
        </label>
        <label class="check" id="row-tables" title="show the cell borders PyMuPDF detected from vector lines">
          <input type="checkbox" id="opt-tables" checked> table grids
        </label>
        <label class="check" id="row-frames" title="show drawing-sheet frames that PyMuPDF mistook for tables">
          <input type="checkbox" id="opt-frames" checked> sheet frames
        </label>
        <label class="check" id="row-cells" title="cells that produced a fact value; a dashed box is a cell below 0.6 confidence">
          <input type="checkbox" id="opt-cells" checked> fact cells
        </label>
        <span id="cell-legend" class="lens-legend" hidden>
          ячейки фактов:
          <span class="sw cell"></span>подтверждено
          <span class="sw cell review"></span>на проверку
        </span>
        <label class="check" id="row-order" title="number every block and draw an arrow to the next one">
          <input type="checkbox" id="opt-order"> block numbers
        </label>
        <label class="check" id="row-confidence" title="outline low-confidence OCR blocks">
          <input type="checkbox" id="opt-confidence"> OCR confidence
        </label>
        <span id="lens-legend" class="lens-legend" hidden>
          уверенность OCR:
          <span class="sw low"></span>ниже 30%
          <span class="sw mid"></span>30–60%
        </span>
      </div>
    </details>
    <label class="jump" title="jump to a page">page
      <input id="page-jump" type="number" min="1" inputmode="numeric" value="1">
      <span class="jump-total">/ __PAGES__</span>
    </label>
    <button id="zoom-out" title="smaller (−)">A−</button>
    <button id="zoom-in" title="larger (+)">A+</button>
    <button id="zoom-fit" class="zoom-fit" title="fit width (0)">100%</button>
  </div>
</header>
<div class="app">
  <div class="pane">
    <div class="panebar" id="panebar" hidden><div class="panethumb" id="panethumb"></div></div>
    <main class="pages" id="pages"></main>
  </div>
  <aside class="panel">
    <div class="search-wrap" id="search-wrap">
      <input id="search" type="search" placeholder="Search: block text or card" autocomplete="off">
      <div id="search-results" class="search-results" hidden></div>
    </div>
    <div class="coverage" id="coverage" hidden>
      <span id="coverage-text"></span>
      <span class="cov-btns">
        <button id="cov-prev" title="previous unaccounted block">‹</button>
        <button id="cov-next" title="next unaccounted block">›</button>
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
    <button class="pop-close" id="pop-close" title="close">×</button>
  </div>
  <pre id="pop-text"></pre>
  <div class="pop-foot"><button id="pop-card" hidden>open card</button></div>
</div>
<script type="application/json" id="data">__DATA__</script>
<script src="viewer.js?v=__ASSET_V__"></script>
</body>
</html>
"""


def _asset_version() -> str:
    digest = hashlib.md5()
    for name in ("viewer.css", "viewer.js"):
        path = ASSETS / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


def write_html(out: Path, title: str, doc_line: str, data: dict):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/")
    html = (HTML.replace("__TITLE__", _escape(title))
                .replace("__DOC__", _escape(doc_line))
                .replace("__PAGES__", str(len(data["pages"])))
                .replace("__ASSET_V__", _asset_version())
                .replace("__DATA__", payload))
    (out / "index.html").write_text(html, encoding="utf-8")


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def write_workbook_preview(book_path: Path, out: Path, writes=None) -> int:
    """Write a spreadsheet-shaped HTML read-back of the whole visible grid.

    Every cell in the used rectangle is rendered, including empty ones, with
    Excel-style column letters and row numbers. Merged ranges stay merged, and
    cells written by the pipeline are highlighted. Values are read back from
    the saved workbook, not from the run payload.
    """
    import openpyxl
    from openpyxl.utils import get_column_letter

    book = openpyxl.load_workbook(book_path, data_only=True)
    write_map = {}
    missing = 0
    for write in writes or []:
        sheet = write.get("sheet") or ""
        addr = write.get("cell") or ""
        actual = None
        if sheet in book.sheetnames and addr:
            actual = book[sheet][addr].value
        if actual is None:
            missing += 1
        write_map[(sheet, addr)] = write

    total = len(writes or [])
    sections = []
    for ws in book.worksheets:
        last_row = 0
        last_col = 0
        filled = 0
        for row in ws.iter_rows():
            for cell in row:
                if cell.value in (None, ""):
                    continue
                filled += 1
                last_row = max(last_row, cell.row)
                last_col = max(last_col, cell.column)
        if not last_row or not last_col:
            continue

        # Keep only the part of each merged range that is inside the visible
        # rectangle, so the table never grows past the non-empty area.
        merged = {}
        covered = set()
        for rng in ws.merged_cells.ranges:
            min_col, min_row, max_col, max_row = rng.bounds
            if min_row > last_row or min_col > last_col:
                continue
            max_row = min(max_row, last_row)
            max_col = min(max_col, last_col)
            merged[(min_row, min_col)] = (max_row - min_row + 1, max_col - min_col + 1)
            for r in range(min_row, max_row + 1):
                for c in range(min_col, max_col + 1):
                    if (r, c) != (min_row, min_col):
                        covered.add((r, c))

        head = "".join(
            f"<th class=colhead>{get_column_letter(c)}</th>"
            for c in range(1, last_col + 1))
        body = []
        for r in range(1, last_row + 1):
            cells = []
            for c in range(1, last_col + 1):
                if (r, c) in covered:
                    continue
                rowspan, colspan = merged.get((r, c), (1, 1))
                cell = ws.cell(row=r, column=c)
                addr = f"{get_column_letter(c)}{r}"
                write = write_map.get((ws.title, addr))
                cls = "write" if write else ""
                attr = f" data-cell=\"{_attr(f'{ws.title}!{addr}')}\""
                if write:
                    field = write.get("field_key") or ""
                    header = write.get("semantic_header_path") or ""
                    attr += f" title=\"{_attr(' · '.join(x for x in (field, header) if x))}\""
                value = "" if cell.value in (None, "") else str(cell.value)
                span = ""
                if rowspan > 1:
                    span += f" rowspan={rowspan}"
                if colspan > 1:
                    span += f" colspan={colspan}"
                cells.append(
                    f"<td class=\"{cls}\"{span}{attr}>{_escape(value)}</td>")
            body.append(
                f"<tr><th class=rowhead>{r}</th>{''.join(cells)}</tr>")

        written = sum(1 for w in (writes or []) if w.get("sheet") == ws.title)
        count = (f"{written} {_plural(written, 'запись', 'записи', 'записей')}"
                 if writes else f"{filled} заполнено")
        sections.append(
            f"<section><h2>{_escape(ws.title)}"
            f"<span>{last_row} {_plural(last_row, 'строка', 'строки', 'строк')} × "
            f"{last_col} {_plural(last_col, 'колонка', 'колонки', 'колонок')} · {count}</span>"
            f"</h2><div class=grid-wrap><table class=grid>"
            f"<thead><tr><th class=\"corner\"></th>{head}</tr></thead>"
            f"<tbody>{''.join(body)}</tbody></table></div></section>")

    note = ""
    if writes and missing:
        note = (f"<p class=warn>{missing} из {total} записей не найдены в файле — "
                f"это расхождение, а не пустой шаблон.</p>")
    html = f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Все поля · {_escape(book_path.name)}</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#f6f8fa;color:#1f2328;
  font:13px/1.45 -apple-system,"Segoe UI",Roboto,Arial,sans-serif}}
.wrap{{max-width:1600px;margin:0 auto;padding:20px 18px 44px}}
header{{margin:0 0 12px}}
h1{{font-size:18px;margin:0 0 3px}}
.summary{{color:#656d76;font-size:12px;margin:0}}
.legend{{display:flex;align-items:center;gap:14px;margin:10px 0 14px;
  color:#656d76;font-size:11.5px}}
.legend .sw{{display:inline-block;width:12px;height:12px;margin-right:5px;
  vertical-align:-2px;border:1px solid #c9d0d6;background:#fff}}
.legend .sw.write{{border-color:#7fb0ea;background:#e8f2ff}}
section{{background:#fff;border:1px solid #d8dee4;border-radius:8px;
  margin:0 0 14px;overflow:hidden}}
h2{{display:flex;justify-content:space-between;align-items:baseline;gap:12px;
  font-size:13.5px;margin:0;padding:9px 14px;border-bottom:1px solid #eaeef2;
  background:#fbfcfd}}
h2 span{{color:#656d76;font-size:11px;font-weight:400}}
.grid-wrap{{overflow:auto;max-height:74vh}}
table.grid{{border-collapse:separate;border-spacing:0;table-layout:fixed;
  width:max-content;min-width:100%}}
.grid th,.grid td{{border-right:1px solid #e1e5ea;border-bottom:1px solid #e1e5ea;
  padding:4px 6px;text-align:left;vertical-align:top;overflow-wrap:anywhere;
  width:132px;min-width:132px;max-width:132px;height:24px;
  font-size:11.5px;line-height:1.3;background:#fff}}
.grid thead th{{position:sticky;top:0;z-index:3;height:23px;padding:3px 4px;
  text-align:center;background:#f1f4f7;color:#57606a;
  font:600 10px/1.2 ui-monospace,SFMono-Regular,Menlo,monospace}}
.grid th.rowhead{{position:sticky;left:0;z-index:2;width:42px;min-width:42px;
  max-width:42px;text-align:right;background:#f1f4f7;color:#57606a;
  font:10px/1.2 ui-monospace,SFMono-Regular,Menlo,monospace}}
.grid thead th.corner{{position:sticky;left:0;z-index:4;background:#e9edf1}}
.grid td.write{{background:#e8f2ff;box-shadow:inset 0 0 0 2px #9cc4f2}}
.grid td.focus{{background:#fff3b0;box-shadow:inset 0 0 0 3px #d29922;
  animation:pulse 1.1s ease-in-out 2}}
@keyframes pulse{{50%{{background:#ffe58a}}}}
.warn{{margin:0 0 12px;padding:7px 11px;border:1px solid #f0c2c7;border-radius:6px;
  background:#fff4f4;color:#a11b27;font-size:12px}}
@media (max-width:640px){{
  .wrap{{padding:14px 8px 32px}}
  .grid th,.grid td{{width:112px;min-width:112px;max-width:112px}}
}}
</style></head><body>
<div class="wrap">
<header>
  <h1>{_escape(book_path.name)}</h1>
  <p class="summary">{total} {_plural(total, 'запись', 'записи', 'записей')} ·
    {len(sections)} {_plural(len(sections), 'лист', 'листа', 'листов')} ·
    прочитано напрямую из файла, без Excel. Показаны все поля шаблона,
    включая пустые ячейки.</p>
  <div class="legend"><span><span class="sw write"></span>записано</span>
    <span><span class="sw"></span>шаблон или пусто</span></div>
</header>
{note}
{''.join(sections)}
</div>
<script>
(function () {{
  var raw = decodeURIComponent((location.hash || "").replace(/^#/, ""));
  if (raw.indexOf("cell=") !== 0) return;
  var key = raw.slice(5);
  var cells = document.querySelectorAll("[data-cell]");
  for (var i = 0; i < cells.length; i++) {{
    if (cells[i].getAttribute("data-cell") !== key) continue;
    var cell = cells[i];
    cell.classList.add("focus");
    cell.scrollIntoView({{ block: "center", inline: "center" }});
    window.setTimeout(function () {{ cell.classList.remove("focus"); }}, 5000);
    break;
  }}
}})();
</script>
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
    parser.add_argument("--detect-tables", action="store_true",
                        help="draw PyMuPDF ruled-table borders (vector pages only)")
    parser.add_argument("--raster-tables", action="store_true",
                        help="read ruled tables on scanned pages and draw their cells")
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
    tables, table_warnings = ([], [])
    if args.detect_tables:
        tables, table_warnings = detect_tables(args.pdf)
    if args.raster_tables:
        known = {t["page"] for t in tables}
        scanned = [t for t in viewer_records(args.pdf) if t["page"] not in known]
        tables.extend(scanned)

    items, accounted = build_items(routes, facts, project)
    if tables:
        items.extend(build_table_items(tables))
    unseen = build_unseen(records, accounted)
    items.extend(unseen)
    attach_traces(items, project)

    pages, page_warnings = render_pages(args.pdf, doc, args.out, args.dpi)
    boxes, box_warnings = build_boxes(items, records, pages, args.dpi)
    table_grids, table_boxes = ({}, [])
    if tables:
        table_grids, table_boxes = build_table_layers(tables, pages, args.dpi)
        for box in table_boxes:
            boxes[box["ref"]] = box
    plain = build_plain_blocks(records, boxes, pages, args.dpi)
    cells_by_page, cell_count = build_cells(project, pages, args.dpi)
    for page in pages:
        page["boxes"] = [b for b in boxes.values() if b["page"] == page["page"]]
        page["blocks"] = plain.get(page["page"], [])
        page["tableGrids"] = table_grids.get(page["page"], [])
        page["cells"] = cells_by_page.get(page["page"], [])
    plain_count = sum(1 for p in pages for block in p["blocks"] if not block.get("claimed"))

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
        "cellEvidence": cell_count,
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
        "warnings": page_warnings + box_warnings[:12] + table_warnings[:12],
        "warning_count": len(page_warnings) + len(box_warnings) + len(table_warnings),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
