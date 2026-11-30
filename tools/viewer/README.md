# viewer

Read-only visual reviewer for `ai36-pdf` artifacts: source pages on the left,
everything the pipeline extracted on the right, and — most importantly — the
blocks it **never looked at**.

Nothing here writes into a run. Output goes only to `--out`.

## Three example viewers

```sh
bash tools/viewer/all.sh            # builds all three
```

| output | OCR source | purpose |
|---|---|---|
| `output/viewer/example` | the cached extraction shipped in `example/ocr/` | the step-chain run we walked through |
| `output/viewer/fresh-ocr` | Tesseract 5 run today on the 12 non-usable pages | proves the OCR path on this machine |
| `output/viewer/no-ocr` | none — native text layer only | what the pipeline sees without OCR (12 pages missing) |

`fresh-ocr` and `no-ocr` bundles come from `python tools/viewer/make_runs.py`
(add `--force` to re-run Tesseract). They have no `--project` provenance, so
their run has no workbook tab.

**Dashed outline = OCR.** Solid = native text layer. Same page, different channel.

## Why

The JSON artifacts are hard to trust because they are invisible. You cannot see
which page a value came from, which values were refused, or which blocks the
extractor skipped. This tool draws every referenced block on the page, so
coverage becomes something you can look at instead of something you assume.

## Use

```sh
cd /home/yunus/AI-36-PDF
. .venv/bin/activate

# rebuild the example viewer from the step artifacts
bash tools/viewer/example.sh
```

Then open `output/viewer/example/index.html` in a browser (`file://`, no server),
or `output/viewer/example/proof.pdf` for the annotated copy of the document.

## Inputs

| flag | meaning |
|---|---|
| `--pdf` | source PDF |
| `--prepared` | prepared document (`prepared-<hash>.json`) |
| `--evidence` | evidence index; rebuilt from `--prepared` when omitted |
| `--routes` | `routes.json` from route discovery |
| `--facts` | facts/materials/apparatus bundle |
| `--project` | `project.project.json` — gives workbook writes their provenance |
| `--out` | output directory, recreated on every build |
| `--dpi` | page render DPI for viewing (default 110) |
| `--no-proof` | skip `proof.pdf` |

## Outputs

```
index.html        static viewer, opens from file://
viewer.css/js     assets
viewer.json       the data the viewer renders
pages/pNNNN.jpg   page images
proof.pdf         annotated PDF: same boxes + legend page
```

## Colour legend

| colour | kind | meaning |
|---|---|---|
| green | `route` | explicit construction statement accepted as a line |
| amber | `note` | a reading that was refused, with a reason |
| purple | `installation` | installed object mention (e.g. СТП) |
| blue | `fact` | fact extracted into the workbook |
| teal | `material` | specification position |
| brown | `apparatus` | apparatus ledger row |
| grey | `write` | a cell actually written to the workbook |
| red | `unseen` | trigger word present, **never consumed** by the pipeline |

## «все блоки»

A box only exists where an artifact claimed a block. Everything else was still
read, so hiding it would make "unused" and "unread" look identical. The
**все блоки** button draws the remaining blocks as faint grey outlines:

```text
coloured outline   claimed by a route / note / fact / ledger / unseen trigger
faint grey         extracted, correct, unused by anything
no outline at all  genuinely not read: drawings, seals, vector line work
```

`unseen` is the coverage audit: every block containing
`строительств|монтаж|установк` that no route, note, fact or ledger claimed.
It should trend to zero; today it does not.

## Known limits

- Boxes are **block**-level, not sentence-level: a paragraph containing two
  statements highlights as one box.
- Rotated pages are rendered as displayed; text and OCR coordinates were
  verified to match the same space (see `output/viewer/example/proof.pdf`).
- No spreadsheet grid view yet — the workbook tab is a trace table
  (`sheet!cell = value` plus source refs), which is more useful than a
  pixel-faithful Excel clone. A grid preview is a separate step.
