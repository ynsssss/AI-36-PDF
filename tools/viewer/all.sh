#!/usr/bin/env bash
# Build the two example viewers:
#   fresh-ocr  - Tesseract actually run on the non-usable pages (primary)
#   no-ocr     - native text layer only, OCR absent (comparison)
set -euo pipefail
cd "$(dirname "$0")/../.."

PYTHON=.venv/bin/python
[ -x "${PYTHON}" ] || PYTHON=python3

if [ ! -f output/runs/fresh-ocr/prepared.json ] || [ "${1:-}" = "--force" ]; then
  "${PYTHON}" tools/viewer/make_runs.py "$@"
fi

for name in fresh-ocr no-ocr; do
  case "${name}" in
    fresh-ocr) title="Свежий OCR (Tesseract, 12 страниц)" ;;
    no-ocr)    title="Без OCR (только текстовый слой)" ;;
  esac
  "${PYTHON}" tools/viewer/build.py \
    --pdf example/input/source.pdf \
    --prepared "output/runs/${name}/prepared.json" \
    --evidence "output/runs/${name}/evidence.json" \
    --routes "output/runs/${name}/routes.json" \
    --facts "output/runs/${name}/facts.json" \
    --out "output/viewer/${name}" \
    --dpi 110 \
    --title "${title}"
done
