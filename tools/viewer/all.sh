#!/usr/bin/env bash
# Build the two example viewers:
#   fresh-ocr  - Tesseract actually run on the non-usable pages (primary)
#   no-ocr     - native text layer only, OCR absent (comparison)
set -euo pipefail
cd "$(dirname "$0")/../.."

PYTHON=.venv/bin/python
[ -x "${PYTHON}" ] || PYTHON=python3
CLI=.venv/bin/ai36-pdf
[ -x "${CLI}" ] || CLI=ai36-pdf

if [ ! -f output/runs/fresh-ocr/prepared.json ] || [ "${1:-}" = "--force" ]; then
  "${PYTHON}" tools/viewer/make_runs.py "$@"
fi

# Publish the workbook for the primary run, so the viewer can show the actual
# cells (and link the .xlsx). The no-OCR bundle intentionally has no workbook.
if [ ! -f output/runs/fresh-ocr/project/project.project.json ] || [ "${1:-}" = "--force" ]; then
  rm -rf output/runs/fresh-ocr/project
  "${CLI}" run --project --pdf-only \
    --pdf example/input/source.pdf \
    --template artifacts/templates/canonical_blank.v11.xlsx \
    --profile artifacts/templates/canonical_template_profile.v11.json \
    --without-llm \
    --ocr-cache output/runs/fresh-ocr/prepared.json \
    --output output/runs/fresh-ocr/project
fi

for name in fresh-ocr no-ocr; do
  case "${name}" in
    fresh-ocr) title="Свежий OCR (Tesseract, 12 страниц)" ;;
    no-ocr)    title="Без OCR (только текстовый слой)" ;;
  esac
  extra=()
  if [ "${name}" = "fresh-ocr" ]; then
    extra=(--project output/runs/fresh-ocr/project/project.project.json
           --workbook output/runs/fresh-ocr/project/project.xlsx
           --template artifacts/templates/canonical_blank.v11.xlsx)
  fi
  "${PYTHON}" tools/viewer/build.py \
    --pdf example/input/source.pdf \
    --prepared "output/runs/${name}/prepared.json" \
    --evidence "output/runs/${name}/evidence.json" \
    --routes "output/runs/${name}/routes.json" \
    --facts "output/runs/${name}/facts.json" \
    --out "output/viewer/${name}" \
    --dpi 110 \
    --title "${title}" \
    ${extra[@]+"${extra[@]}"}
done
