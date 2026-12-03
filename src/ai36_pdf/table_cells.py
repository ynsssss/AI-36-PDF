"""Read cell text from ruled tables, scanned or native."""
from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image, ImageChops

from ai36_pdf.borders import sheet_stamp_text

DPI = 300
INK = 200
LINE = 250
SCALE = 6
COL_FRAC = 0.5
RULE_FRAC = 0.35
RULE_GAP = 6
ROW_GAP_PT = 55.0
# The form readers map five column roles; a grid much wider than that is a
# drawing, certificate or decorative pattern.  Reading one costs minutes of
# OCR and has not produced a form in the audited PDFs.
MAX_TABLE_COLUMNS = 12
_INK_TABLE = bytes(0 if value < INK else 255 for value in range(256))


def _load(pdf: Path, page_number: int) -> tuple[Image.Image, float]:
    with pymupdf.open(pdf) as doc:
        page = doc[page_number - 1]
        images = page.get_images(full=True)
        if len(images) == 1 and not page.get_text().strip():
            info = doc.extract_image(images[0][0])
            image = Image.open(io.BytesIO(info["image"])).convert("L")
        else:
            pix = page.get_pixmap(dpi=DPI)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
        scale = image.width / page.rect.width
    return image, scale


def _rules(image: Image.Image) -> list[tuple[int, int, int]]:
    """Return (y, x0, x1) for horizontal rules spanning most of the width.

    Works on a 3-row min projection and finds dark runs with a C-level regex
    scan, so cost stays near the image size instead of a Python pixel loop.
    """
    w, h = image.size
    if h < 3:
        return []
    binary = image.point(lambda value: 0 if value < LINE else 255)
    band = ImageChops.darker(
        binary.crop((0, 0, w, h - 2)),
        ImageChops.darker(binary.crop((0, 1, w, h - 1)),
                          binary.crop((0, 2, w, h))),
    )
    data = band.tobytes()
    need = int(w * RULE_FRAC)
    found = []
    for y in range(band.height):
        row = data[y * w:(y + 1) * w]
        best = start = end = 0
        for match in re.finditer(rb'\x00+', row):
            length = match.end() - match.start()
            if length > best:
                best, start, end = length, match.start(), match.end() - 1
        if best >= need:
            found.append((y + 1, start, end))
    merged: list[tuple[int, int, int]] = []
    for row in found:
        if merged and row[0] - merged[-1][0] <= RULE_GAP:
            prev = merged[-1]
            merged[-1] = (round((prev[0] + row[0]) / 2), min(prev[1], row[1]), max(prev[2], row[2]))
        else:
            merged.append(row)
    return merged


def _has_ink(image: Image.Image, x0: int, x1: int, y0: int, y1: int) -> bool:
    """True when a cell body holds glyphs, not just rule remnants or speckle."""
    left, top = max(0, x0 + 2), max(0, y0 + 2)
    right, bottom = min(image.width, x1 - 2), min(image.height, y1 - 2)
    if right <= left or bottom <= top:
        return False
    crop = image.crop((left, top, right, bottom))
    dark = crop.tobytes().translate(_INK_TABLE)
    if dark.count(0) < 4:
        return False
    bands = _bands(crop)
    if not bands:
        return False
    return max(b - a for a, b in bands) >= max(3, (bottom - top) * 0.15)


def _dominant(rules: list[tuple[int, int, int]]) -> tuple[int, int]:
    widths = [r[2] - r[1] for r in rules]
    width = max(set(widths), key=widths.count)
    same = [r for r in rules if abs((r[2] - r[1]) - width) <= 8]
    return min(r[1] for r in same), max(r[2] for r in same)


def _columns(image: Image.Image, x0: int, x1: int, y0: int, y1: int,
             merge: int = 3) -> list[int]:
    w = image.width
    y0 = max(0, y0)
    y1 = min(image.height, y1)
    if y1 <= y0:
        return []
    data = image.tobytes()[y0 * w:y1 * w]
    dark = data.translate(_INK_TABLE)
    height = y1 - y0
    out = []
    for x in range(x0, x1 + 1):
        if dark[x::w].count(0) >= height * COL_FRAC:
            out.append(x)
    merged: list[int] = []
    for x in out:
        if merged and x - merged[-1] <= merge:
            continue
        merged.append(x)
    return merged


TEXT_INK = 220
TARGET_HEIGHT = 56
ROW_TARGET = 84
NUMERIC = re.compile(r'^[\d\s.,/№()+–-]+$')
ALPHA = re.compile(r'[A-Za-zА-Яа-яЁё]')
# A header row starts a new segment.  A bare "№" is a position cell in every
# data row, so only the wording of a column header may open a segment.
HEADER = re.compile(r'п/п|n\s*/\s*n|наименован|кол-?во|ед\.?\s*изм|примечан', re.I)


def _clean(text: str) -> str:
    text = re.sub(r'[|\[\]{}_~^`\\]', ' ', text)
    text = re.sub(r'([/,])\1+', r'\1', text)
    tokens = [t for t in text.split() if re.search(r'[\wА-Яа-яЁё]', t)]
    return ' '.join(tokens).strip(' .,:;-—–')


def _strip_edges(crop: Image.Image) -> Image.Image:
    """Whiten rule remnants touching the cell edge so they do not read as text."""
    w, h = crop.size
    data = bytearray(crop.tobytes())
    for y in list(range(0, 4)) + list(range(max(0, h - 4), h)):
        if sum(1 for x in range(w) if data[y * w + x] < TEXT_INK) > w * 0.75:
            data[y * w:(y + 1) * w] = b'\xff' * w
    for x in list(range(0, 3)) + list(range(max(0, w - 3), w)):
        if sum(1 for y in range(h) if data[y * w + x] < TEXT_INK) > h * 0.75:
            for y in range(h):
                data[y * w + x] = 255
    return Image.frombytes('L', (w, h), bytes(data))


def _bands(crop: Image.Image) -> list[tuple[int, int]]:
    """Split a cell crop into text lines by its horizontal ink projection."""
    w, h = crop.size
    dark = crop.point(lambda v: 0 if v < TEXT_INK else 255).tobytes()
    rows = [any(dark[y * w + x] == 0 for x in range(w)) for y in range(h)]
    bands: list[tuple[int, int]] = []
    start = None
    for y, ink in enumerate(rows + [False]):
        if ink and start is None:
            start = y
        elif not ink and start is not None:
            bands.append((start, y))
            start = None
    if not bands:
        return []
    heights = [b - a for a, b in bands]
    gap = max(3, round(sorted(heights)[len(heights) // 2] * 0.3))
    merged: list[tuple[int, int]] = [bands[0]]
    for a, b in bands[1:]:
        if a - merged[-1][1] <= gap:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def _trim(crop: Image.Image, thr: int = TEXT_INK) -> Image.Image | None:
    """Cut the cell down to its ink so rules and blank margins do not reach OCR."""
    w, h = crop.size
    dark = crop.point(lambda v: 0 if v < thr else 255).tobytes()
    xs = [x for x in range(w) if any(dark[y * w + x] == 0 for y in range(h))]
    if not xs:
        return None
    ys = [y for y in range(h) if any(dark[y * w + x] == 0 for x in range(w))]
    pad = 2
    return crop.crop((max(0, xs[0] - pad), max(0, ys[0] - pad),
                      min(w, xs[-1] + pad + 1), min(h, ys[-1] + pad + 1)))


def _run(crop: Image.Image, scale: int, lang: str, psm: int,
         whitelist: str | None = None, binarize: bool = True) -> tuple[str, float]:
    words = _run_words(crop, scale, lang, psm, whitelist, binarize)
    text = _clean(' '.join(w["text"] for w in words))
    conf = sum(w["conf"] for w in words) / len(words) if words else 0.0
    return text, round(conf, 2)


def _run_words(crop: Image.Image, scale: int, lang: str, psm: int,
               whitelist: str | None = None, binarize: bool = True) -> list[dict[str, Any]]:
    # A wide crop at a high scale can make Tesseract run for minutes; cap the
    # rendered pixel size instead of trusting the caller's scale.
    scale = max(1, min(scale,
                       max(1, 2000 // max(crop.width, 1)),
                       max(1, 1200 // max(crop.height, 1))))
    big = crop.resize((crop.width * scale, crop.height * scale), Image.LANCZOS)
    if whitelist and binarize:
        big = big.point(lambda v: 0 if v < 150 else 255)
    cmd = ["tesseract", "-", "-", "-l", lang, "--psm", str(psm), "tsv"]
    if whitelist:
        cmd += ["-c", f"tessedit_char_whitelist={whitelist}"]
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        big.save(tmp.name)
        name = tmp.name
    try:
        cmd[1] = name
        # Tesseract's OpenMP threads oversubscribe the CPU when several pages
        # run in parallel, so each call is kept single-threaded.
        env = dict(os.environ, OMP_THREAD_LIMIT="1")
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=25, env=env)
    except subprocess.TimeoutExpired:
        return []
    finally:
        Path(name).unlink(missing_ok=True)
    words = []
    for line in out.stdout.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 12 or parts[0] != "5" or not parts[11].strip():
            continue
        left, width = int(parts[6]) / scale, int(parts[8]) / scale
        height = int(parts[9]) / scale
        conf = float(parts[10]) / 100 if parts[10] not in ("-1", "") else 0.0
        words.append({"text": parts[11].strip(), "x0": left, "x1": left + width,
                      "h": height, "conf": conf})
    return words


def _numeric_cell(image: Image.Image, x0: int, x1: int, y0: int, y1: int) -> tuple[str, float]:
    """Read a numeric cell from a tight ink crop.

    A tight crop keeps genuine decimal commas; a loose crop can invent one
    between wide-spaced digits, so it is only a fallback when the tight crop
    yields nothing.
    """
    def read(crop: Image.Image, binarize: bool) -> tuple[str, float]:
        bands = _bands(crop)
        if not bands:
            return "", 0.0
        height = sorted(b - a for a, b in bands)[len(bands) // 2]
        scale = max(2, min(10, round(TARGET_HEIGHT / max(height, 1))))
        return _run(crop, scale, "eng", 6 if len(bands) > 1 else 7,
                    "0123456789,./", binarize=binarize)

    def valid(text: str) -> bool:
        return bool(text) and bool(NUMERIC.match(text)) and len(text.replace(" ", "")) <= 14

    if x1 - x0 <= 2 or y1 - y0 <= 2:
        return "", 0.0
    tight = _trim(_strip_edges(image.crop((x0 + 1, y0, x1 - 1, y1))))
    if tight is not None:
        for binarize in (True, False):
            text, conf = read(tight, binarize)
            if valid(text):
                return text, conf
    inset = max(1, min(8, round((y1 - y0) * 0.06),
                       (x1 - x0) // 3, (y1 - y0) // 3))
    loose = image.crop((x0 + inset, y0 + inset, x1 - inset, y1 - inset))
    text, conf = read(loose, False)
    if valid(text):
        return text, conf
    return "", 0.0


def _cell(image: Image.Image, x0: int, x1: int, y0: int, y1: int) -> dict[str, Any]:
    """Read one cell: scale to its own glyph height, then pick the better of a
    script-aware pass and a numeric pass."""
    if x1 - x0 <= 2 or y1 - y0 <= 2:
        return {"text": "", "conf": 0.0, "alts": []}
    crop = _trim(_strip_edges(image.crop((x0 + 1, y0, x1 - 1, y1))))
    if crop is None:
        return {"text": "", "conf": 0.0, "alts": []}
    bands = _bands(crop)
    if not bands:
        return {"text": "", "conf": 0.0, "alts": []}
    height = sorted(b - a for a, b in bands)[len(bands) // 2]
    scale = max(2, min(10, round(TARGET_HEIGHT / max(height, 1))))
    psm = 6 if len(bands) > 1 else 7

    text, conf = _run(crop, scale, "rus+eng", psm)
    if not text and psm == 7:
        text, conf = _run(crop, scale, "rus+eng", 6)
    if not text:
        return {"text": "", "conf": 0.0, "alts": []}
    alts: list[dict[str, Any]] = []
    if not ALPHA.search(text) or conf < 0.6:
        num, num_conf = _run(crop, scale, "eng", 6 if len(bands) > 1 else 7,
                             "0123456789,./№ ")
        numeric = bool(num) and bool(NUMERIC.match(num)) and len(num.replace(" ", "")) <= 14
        if numeric and (not ALPHA.search(text) or conf < 0.5) and num_conf >= conf:
            alts.append({"text": text, "conf": conf})
            text, conf = num, num_conf
        elif numeric and num_conf >= conf + 0.3:
            alts.append({"text": text, "conf": conf})
            text, conf = num, num_conf
    return {"text": text, "conf": conf, "alts": alts}


def _plausible(text: str, conf: float) -> bool:
    """Reject rule fragments and other non-linguistic noise read as a cell."""
    body = re.sub(r'\s', '', text)
    if not body:
        return False
    letters = sum(1 for ch in body if ch.isalnum())
    if letters / len(body) < 0.5:
        return False
    if re.search(r'(.)\1{2,}', body):
        return False
    if conf < 0.35 and len(body) > 2:
        return False
    if len(body) == 1 and not body.isdigit() and conf < 0.8:
        return False
    if body.isdigit() and len(body) == 1 and conf < 0.6:
        return False
    return True


def _row_cells(image: Image.Image, xs: list[int], top: int, bottom: int,
               psm: int, scale: float = 1.0) -> list[dict[str, Any]]:
    """Read a whole rule-bounded row once and distribute its words into cells.

    Wide context keeps Tesseract from misreading short words; the numeric pass
    recovers counts that the line pass turns into a stray letter.  Cells that are
    blank or already read confidently are left alone, so OCR runs twice per row
    rather than once per cell.
    """
    crop = image.crop((xs[0], top, xs[-1], bottom))
    row_scale = max(2, min(8, round(ROW_TARGET / max(bottom - top, 2))))
    text = _run_words(crop, row_scale, "rus+eng", psm)
    nums = _run_words(crop, row_scale, "eng", psm, "0123456789,./№ ")
    cells = []
    for c in range(len(xs) - 1):
        lo, hi = xs[c], xs[c + 1]
        if hi - lo <= 2 or not _has_ink(image, lo, hi, top, bottom):
            cells.append({"text": "", "conf": 0.0, "alts": []})
            continue
        tw = [w for w in text if lo <= xs[0] + (w["x0"] + w["x1"]) / 2 < hi]
        nw = [w for w in nums if lo <= xs[0] + (w["x0"] + w["x1"]) / 2 < hi]
        label = _clean(' '.join(w["text"] for w in tw))
        number = _clean(' '.join(w["text"] for w in nw))
        chosen, conf = label, (sum(w["conf"] for w in tw) / len(tw) if tw else 0.0)
        if number and NUMERIC.match(number) and len(number.replace(" ", "")) <= 14:
            num_conf = sum(w["conf"] for w in nw) / len(nw)
            if not label or (len(label) <= 2 and not NUMERIC.match(label)) or conf < 0.35:
                chosen, conf = number, num_conf
        if chosen and not _plausible(chosen, conf):
            chosen, conf = "", 0.0
        cell = {"text": chosen, "conf": round(conf, 2), "alts": []}
        trusted = bool(chosen) and conf >= 0.35 and (
            len(chosen) > 2 or NUMERIC.match(chosen)
            or (len(chosen) == 1 and conf >= 0.8))
        if not trusted:
            num, num_conf = _numeric_cell(image, lo, hi, top, bottom)
            if num and NUMERIC.match(num) and num_conf >= 0.5:
                cell = {"text": num, "conf": round(num_conf, 2), "alts": []}
            elif not cell["text"]:
                read = _cell(image, lo, hi, top, bottom)
                if _plausible(read["text"], read["conf"]):
                    cell = read
        cells.append(cell)
    return cells


_STAMP_WORD = re.compile(
    r"изм|№\s*док|n\s*°?\s*док|подп|взам|инв|гип", re.IGNORECASE
)


def _title_block_stamp(segment: list[dict[str, Any]], image: Image.Image) -> bool:
    """True when a raster block is the drawing title block, not a table.

    The stamp sits in the bottom band, has a few short cells, and repeats the
    change/signature labels.  A real data table in that band has more cells and
    carries values instead of those labels.
    """
    if not segment or segment[0]["y0"] < 0.70 * image.height:
        return False
    texts = [cell["text"] for row in segment for cell in row["cells"] if cell["text"]]
    if not texts or len(texts) > 12:
        return False
    return bool(_STAMP_WORD.search(" ".join(texts)))


def _rule_groups(rules: list[tuple[int, int, int]],
                 left_tol: int = 25, right_tol: int = 10) -> list[list[tuple[int, int, int]]]:
    """Cluster horizontal rules by their left and right edge.

    One scan can hold several ruled forms of different widths (a poster
    request next to support lists).  Taking only the most common width drops
    the others, so each cluster is read on its own.
    """
    groups: list[list[tuple[int, int, int]]] = []
    for rule in sorted(rules, key=lambda r: (r[1], r[2], r[0])):
        for group in groups:
            anchor = group[0]
            if (abs(rule[1] - anchor[1]) <= left_tol
                    and abs(rule[2] - anchor[2]) <= right_tol):
                group.append(rule)
                break
        else:
            groups.append([rule])
    return [group for group in groups if len(group) >= 3]


def _middle(values: list[int]) -> int:
    values = sorted(values)
    return values[len(values) // 2]


def page_tables(pdf: Path, page_number: int) -> list[dict[str, Any]]:
    image, scale = _load(pdf, page_number)
    rules = _rules(image)
    if len(rules) < 3:
        return []
    tables: list[dict[str, Any]] = []
    for group in _rule_groups(rules):
        x0 = _middle([rule[1] for rule in group])
        x1 = _middle([rule[2] for rule in group])
        tables.extend(_group_tables(image, scale, group, x0, x1))
    for index, table in enumerate(tables):
        table['table_id'] = f"p{page_number}:raster:{index}"
    return tables


def _ocr_shape(columns: int, row_bounds: list[tuple[int, int]]) -> bool:
    """True when a ruled block can still become a table after OCR.

    A block with fewer than four rows can never survive the segment split
    below.  A grid wider than the form readers can map is a drawing or a
    certificate pattern, not a row/column form.
    """
    return len(row_bounds) >= 4 and columns <= MAX_TABLE_COLUMNS


def _group_tables(image: Image.Image, scale: float,
                  group: list[tuple[int, int, int]], x0: int, x1: int
                  ) -> list[dict[str, Any]]:
    blocks: list[list[tuple[int, int, int]]] = []
    row_gap = ROW_GAP_PT * scale
    for rule in sorted(group, key=lambda r: r[0]):
        if blocks and rule[0] - blocks[-1][-1][0] <= row_gap:
            blocks[-1].append(rule)
        else:
            blocks.append([rule])

    tables = []
    for block in blocks:
        if len(block) < 3:
            continue
        top, bottom = block[0][0], block[-1][0]
        xs = _columns(image, x0, x1, top + 2, bottom - 2,
                      merge=max(3, round(2.5 * scale)))
        if len(xs) < 3:
            continue
        heights = [b[0] - a[0] for a, b in zip(block, block[1:])]
        row_bounds = [(a[0], b[0]) for a, b in zip(block, block[1:])
                      if b[0] - a[0] >= 6]
        if not _ocr_shape(len(xs) - 1, row_bounds):
            continue
        rows = []
        typical = sorted(heights)[len(heights) // 2]
        for a, b in row_bounds:
            row = (a, b)
            psm = 6 if row[1] - row[0] > typical * 1.6 else 7
            cells = _row_cells(image, xs, row[0], row[1], psm, scale)
            for c, cell in enumerate(cells):
                cell["bbox_px"] = (xs[c], row[0], xs[c + 1], row[1])
                cell["bbox_pt"] = tuple(round(v / scale, 2)
                                        for v in (xs[c], row[0], xs[c + 1], row[1]))
            rows.append({"y0": row[0], "y1": row[1], "cells": cells,
                         "bbox_px": (xs[0], row[0], xs[-1], row[1]),
                         "bbox_pt": tuple(round(v / scale, 2)
                                          for v in (xs[0], row[0], xs[-1], row[1]))})

        segments: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        for row in rows:
            label = ' '.join(c["text"] for c in row["cells"]).lower()
            if current and HEADER.search(label):
                segments.append(current)
                current = [row]
            else:
                current.append(row)
        if current:
            segments.append(current)

        for segment in segments:
            if len(segment) < 4:
                continue
            if _title_block_stamp(segment, image):
                continue
            tables.append({
                "bbox_px": (xs[0], segment[0]["y0"], xs[-1], segment[-1]["y1"]),
                "bbox_pt": tuple(round(v / scale, 2) for v in
                                 (xs[0], segment[0]["y0"], xs[-1], segment[-1]["y1"])),
                "xs": xs,
                "rows": segment,
            })
    return tables


def _page_tables_job(args: tuple[str, int]) -> tuple[int, list[dict[str, Any]]]:
    pdf, number = args
    import time
    start = time.perf_counter()
    print(f"raster tables: page {number} start", file=sys.stderr, flush=True)
    tables = page_tables(Path(pdf), number)
    print(f"raster tables: page {number} done {time.perf_counter() - start:.1f}s",
          file=sys.stderr, flush=True)
    return number, tables


def viewer_records(pdf: Path, pages: set[int] | None = None) -> list[dict[str, Any]]:
    """Return raster tables in the shape ``borders.detect_tables`` uses for the viewer."""
    out = []
    with pymupdf.open(pdf) as doc:
        # A scan usually carries no text at all, but on a drawing sheet the
        # title-block stamps remain as real text while the table itself is an
        # image.  Both kinds of page belong to the raster reader.
        numbers = [p.number + 1 for p in doc
                   if (not p.get_text().strip() or sheet_stamp_text(p.get_text()))
                   and (pages is None or p.number + 1 in pages)]
    results: dict[int, list[dict[str, Any]]] = {}
    workers = min(len(numbers), max(1, (os.cpu_count() or 2) - 1))
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_page_tables_job, (str(pdf), number))
                       for number in numbers]
            for future in as_completed(futures):
                number, tables = future.result()
                results[number] = tables
                print(f"raster tables: page {number} -> {len(tables)}", file=sys.stderr,
                      flush=True)
    else:
        for number in numbers:
            results[number] = page_tables(pdf, number)
            print(f"raster tables: page {number} -> {len(results[number])}", file=sys.stderr,
                  flush=True)
    for number in numbers:
        for table in results.get(number, []):
            cells_all = [c for row in table["rows"] for c in row["cells"]]
            low = [c for c in cells_all if c["text"] and c["conf"] < 0.6]
            warnings = []
            if low:
                warnings.append(f"{len(low)} ячеек с уверенностью ниже 0.6")
            out.append({
                "table_id": table["table_id"],
                "page": number,
                "index": len(out),
                "bbox_pt": table["bbox_pt"],
                "row_count": len(table["rows"]),
                "col_count": len(table["xs"]) - 1,
                "cell_count": len(cells_all),
                "nonempty_cells": sum(1 for c in cells_all if c["text"]),
                "rows": [{"bbox_pt": row["bbox_pt"], "cells": row["cells"]}
                         for row in table["rows"]],
                "method": "raster-lines+ocr",
                "sheet_frame": False,
                "plausible": not low,
                "warnings": warnings,
            })
    return out


def print_table(table: dict[str, Any]) -> None:
    print(f"{table['table_id']}  {len(table['rows'])} rows x {len(table['xs']) - 1} cols  "
          f"bbox_pt={table['bbox_pt']}")
    for row in table["rows"]:
        cells = []
        for c in row["cells"]:
            text = (c["text"] or "·")[:38]
            flag = "" if c["conf"] >= 0.6 else "?"
            cells.append(text + flag)
        print("  " + " | ".join(cells))


if __name__ == "__main__":
    pdf, page = Path(sys.argv[1]), int(sys.argv[2])
    for table in page_tables(pdf, page):
        print_table(table)
        print()
