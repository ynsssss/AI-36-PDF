# viewer

Read-only visual reviewer for `ai36-pdf` artifacts: source pages on the left,
everything the pipeline extracted on the right, and — most importantly — the
blocks it **never looked at**.

Nothing here writes into a run. Output goes only to `--out`.

## Three viewers, one per input PDF

```sh
bash tools/viewer/all.sh                    # all three PDFs
bash tools/viewer/all.sh --only 7161522     # one PDF
bash tools/viewer/all.sh --force            # rebuild the runs, then the viewers
```

| output | source PDF |
|---|---|
| `output/viewer/source` | `input/source.pdf` |
| `output/viewer/7161522` | `input/7161522.pdf` |
| `output/viewer/ПРД Хаванский А. О Т88-06` | `input/ПРД Хаванский А. О Т88-06.pdf` |

Each folder is named after its PDF and contains one bundle. Runs are kept in
`output/runs/viewer/<name>/` and reused when their `project.project.json`
exists, so the script does not re-OCR a document it already has.

The old `fresh-ocr` / `no-ocr` pair is gone. The source bundle always includes
the OCR pages; the confidence lens simply hides itself when a document has no
OCR blocks. `make_runs.py` is kept as a manual OCR-comparison tool only.

**Dashed outline = OCR.** Solid = native text layer. Same page, different channel.

Each card has an **«open PDF»** button, and the card body lists one clickable chip per
source block (`стр. 8`, `стр. 13 · OCR`). Clicking either scrolls to that page
and pulses the exact block. A dashed chip means the block exists but has no
rectangle on the page.

Every card also states **«Почему здесь»** — the concrete reason it landed in
that group — and each group header carries a one-line description of what the
group means.

## Card trace

Every card contains a four-step trace written as plain questions:

```text
откуда         where it was read: page, block count, OCR or native
что нашли      the artifact: a route, a field, a spec row, a trigger word
что решили     accepted, held or refused, and the recorded reason
куда записали  template cell, audit sheet, or «Никуда»
```

Examples:

```text
откуда         PDF, стр. 8 · 1 блок
что нашли      Маршрут: ВЛ · 10.0 кВ · ф.13 · ПС Каратун
что решили     Принят частично — не хватает: протяжённость маршрута, марка провода
куда записали  В Excel, шаблон: ВЛ-6-10кВ!O4, ВЛ-6-10кВ!N4, ВЛ-6-10кВ!AA4
```

The first step is clickable and jumps to the source block. Route traces are
joined to project writes through the route id in the fact id, so the cell list
is read from the real write list, not guessed.

The last step separates the two outputs of a project run: the customer template
(the `writes` list) and the audit sheets. A refused reading is still a row in
`Примечания и источники`; a specification position is still a row in
`Материалы`. The trace only states what the artifacts already record; it does
not invent rejected candidates that the pipeline never saved.

## Why

The JSON artifacts are hard to trust because they are invisible. You cannot see
which page a value came from, which values were refused, or which blocks the
extractor skipped. This tool draws every referenced block on the page, so
coverage becomes something you can look at instead of something you assume.

## Use

```sh
cd /home/yunus/AI-36-PDF
bash tools/viewer/all.sh
```

Then open `output/viewer/source/index.html` in a browser (`file://`, no
server), or `output/viewer/source/proof.pdf` for the annotated copy.

## Navigation

The sticky header can jump to any page: type a number in **page**, step it with
the spinner, or press Enter. The field always shows the page currently at the
middle of the screen, so the spinner advances from there. `+` / `−` zoom, `0`
fits the width, and the percentage button resets zoom. Zoom now passes
fit-width; the old `1400px` cap stopped `A+` from doing anything on a wide
screen.

Pages and cards are two independent panes: the page strip scrolls in both
directions on the left, the panel scrolls on the right, and neither hides the
other. When zoomed in, drag anywhere on the page to move it, or drag the
position bar at the top of the page pane. The bar is always visible while the
page is wider than the pane, so the hidden right side is never a mystery.

Links are shareable. Opening a card writes `#item-route-1` to the address and
`#p13` jumps to a page on load; refreshing re-opens the linked card.

A single bundle can also be rendered directly:

```sh
python tools/viewer/build.py \
  --pdf input/source.pdf \
  --prepared output/runs/viewer/source/prepared-*.json \
  --project output/runs/viewer/source/project.project.json \
  --workbook output/runs/viewer/source/project.xlsx \
  --template artifacts/templates/canonical_blank.v11.xlsx \
  --out output/viewer/source
```

## Inputs

| flag | meaning |
|---|---|
| `--pdf` | source PDF |
| `--prepared` | prepared document (`prepared-<hash>.json`) |
| `--evidence` | evidence index; rebuilt from `--prepared` when omitted |
| `--routes` | `routes.json` from route discovery |
| `--facts` | facts/materials/apparatus bundle |
| `--project` | `project.project.json` — gives workbook writes their provenance |
| `--workbook` | `project.xlsx` — copied next to the viewer and linked from the header |
| `--template` | blank template; the primary download keeps only its sheets |
| `--out` | output directory, recreated on every build |
| `--dpi` | page render DPI for viewing (default 110) |
| `--no-proof` | skip `proof.pdf` |

## Outputs

```
index.html        static viewer, opens from file://
viewer.css/js     assets
viewer.json       the data the viewer renders
pages/pNNNN.jpg   page images
workbook.xlsx     download: only the sheets of --template
workbook-full.xlsx run workbook incl. audit sheets (when they exist)
proof.pdf         annotated PDF: same boxes + legend page
```

The project run appends audit sheets (Сводка, Материалы, Примечания, …). The
header therefore has two downloads: **«export xlsx»** is the template-only
edition, **«export xlsx + audit»** is the exact run workbook. The four template
sheets are structurally identical in both (same rows, columns and merges). The
template-only file opens at the first filled cell, because the data starts in
columns `I`/`N`/`O`/`AA`/`AC`, not at `A1`.

**«open table»** opens `workbook-preview.html` in a new tab, a direct read-back
of the saved `.xlsx`. Each sheet is shown as a spreadsheet grid: column letters,
row numbers, all template fields and empty cells, with written cells highlighted.
No Excel involved. Use it to distinguish an empty file from an app that is
showing the wrong view.

The primary bundle also publishes `project.xlsx` first, and the viewer opens
with **«Ячейки Excel»** at the top: one card per written cell
(`sheet!cell = value`), its field, row and header path, plus a link to the
actual workbook. **open cell** on a write card opens `workbook-preview.html` at
that exact `sheet!cell` and highlights it for a few seconds.

## Tags

The filter tags form one legend in four rows, in pipeline order:

| row | tags |
|---|---|
| **Найдено** | Маршруты · Установки · Значения · Материалы · Аппараты |
| **Отклонено** | Примечания · Без карточки |
| **На проверку** | Проверка |
| **Записано** | Ячейки Excel |

Clicking a tag shows **only** that group: the other groups and their page boxes
are hidden, the tag stays highlighted, and the panel scrolls to the group.
Clicking the same tag again, or **reset**, brings every group back. Labels are
short plural nouns, so the legend reads the same way at every level: what the
pipeline found, what it refused, what awaits a decision, what it wrote.

## Colour legend

| colour | tag | meaning |
|---|---|---|
| green | Маршруты (`route`) | explicit construction statement accepted as a line |
| purple | Установки (`installation`) | installed object mention (e.g. СТП) |
| blue | Значения (`fact`) | value extracted from text or a table |
| teal | Материалы (`material`) | specification position |
| brown | Аппараты (`apparatus`) | apparatus ledger row |
| amber | Примечания (`note`) | a reading that was refused, with a reason |
| light purple | Проверка (`packet`) | conflicting candidates waiting for a decision; field stays empty |
| red | Без карточки (`unseen`) | trigger word present, **never consumed** by the pipeline |
| grey | Ячейки Excel (`write`) | a cell actually written to the workbook |

## Confidence lens

OCR blocks carry the extractor's confidence. **confidence** turns on a lens:
red outline below 30%, amber for 30–60%, and every block is shown so flagged
ones are visible. The button's tooltip states how many OCR blocks fall below
30%. The button is hidden when a document has no OCR blocks and all text is native.

Each card's source trace gets a small `OCR 24%` badge for its weakest source,
and each source chip repeats that block's own score. Native-text blocks have no
score and are never flagged.

This is evidence quality, not a pipeline verdict: a clean-looking line can still
carry a low score, and a low score does not mean the extracted value is wrong.

## «all blocks»

A box only exists where an artifact claimed a block. Everything else was still
read, so hiding it would make "unused" and "unread" look identical. The
**all blocks** button draws the remaining blocks as faint grey outlines:

```text
coloured outline   claimed by a route / note / fact / ledger / unseen trigger
faint grey         extracted, correct, unused by anything
no outline at all  genuinely not read: drawings, seals, vector line work
```

`unseen` is the coverage audit: every block containing
`строительств|монтаж|установк` that no route, note, fact or ledger claimed.
It should trend to zero; today it does not.

## «order»

**order** numbers every extracted block in the order the extractor stored it
and draws a thin arrow to the next block. Native numbers are red, OCR blue.

- native text: PDF content-stream order (paragraph blocks, not sorted)
- OCR: sorted by the box top-left corner — `y0`, then `x0`

The number is the stored index + 1, so `12` is `p3:ocr:11`. This makes the
geometric sort visible: on a table page one visual row becomes several numbers,
and on a two-column page the top of the right column can precede the bottom of
the left one. Dense drawing pages look like confetti because Tesseract
`--psm 11` emits word-sized fragments.

Pressing a number opens a popover with the **raw stored text** of that block,
its channel, OCR confidence and (if claimed) its artifact category. This is the
only place that shows the untouched text, before any route/fact/ledger step.
Claimed blocks also get an **open card** button.

## Block inspector

Below every page: `блоки: 218 · использовано 42 · не учтено 4 ·
без ключевого слова 172`. Expand it for a readable list of all blocks in stored
order. Each row shows the number, raw text, channel, OCR confidence and status.
**не учтено** means a block with a trigger word (`строительств`/`монтаж`/
`установк`) that no card cites; **без ключевого слова** is any block without a
trigger word. Filters: **all**, **used**, **unused**. Click
a row to highlight that block on the page and open its card in the right panel;
rows with a card are marked `card`. Unclaimed rows highlight the block and leave
the panel alone. This is the usable view for dense OCR pages where the number
overlay is unreadable.

The page header counts consumed and unaccounted trigger blocks:
`стр. 28 · 218 блоков … 42 использовано · 4 не учтено`. Those **не учтено**
counts sum to the coverage total (96 blocks in the primary bundle today).

## Search

The panel search matches **block text** and **card titles/fields/why**. Results
show page, stored number, channel and claim status; click a block result to
highlight it, or a card result to open that card and its first source. Press
`/` to focus the search, `Esc` to clear it.

## Coverage stepper

The red banner shows the total **не учтено** and a cursor. `‹` / `›` walk
through those blocks in page order, opening the card and pulsing its source.
Use it to audit the 96 blocks with a trigger word but no card behind them.

The order layer also reveals unclaimed blocks, so it is usable without pressing
**all blocks** first.

## Known limits

- Boxes are **block**-level, not sentence-level: a paragraph containing two
  statements highlights as one box.
- Rotated pages are rendered as displayed; text and OCR coordinates were
  verified to match the same space (see `output/viewer/source/proof.pdf`).
- The trace shows every artifact the pipeline saved, not every internal branch.
  Candidates that were rejected before being persisted have no card and no
  trace step.
- The workbook preview is a structural grid, not a pixel-faithful Excel clone:
  it preserves values, merged ranges and column/row addresses, not fonts,
  widths or conditional colours.
