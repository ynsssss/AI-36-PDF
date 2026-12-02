#!/usr/bin/env bash
# Build one viewer per input PDF, named after the file:
#   output/viewer/source
#   output/viewer/7161522
#   output/viewer/ПРД Хаванский А. О Т88-06
#
# Run data lives in output/runs/viewer/<name>.  A run is reused when its
# project.project.json exists; --force rebuilds it.  --only <name> builds one.
set -euo pipefail
cd "$(dirname "$0")/../.."

PYTHON=.venv/bin/python
[ -x "${PYTHON}" ] || PYTHON=python3
CLI=.venv/bin/ai36-pdf
[ -x "${CLI}" ] || CLI=ai36-pdf

FORCE=
ONLY=
while [ $# -gt 0 ]; do
  case "$1" in
    --force) FORCE=1 ;;
    --only)
      shift
      ONLY="${1:-}"
      [ -n "${ONLY}" ] || { echo "--only needs a name" >&2; exit 2; }
      ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done

# Globs keep the exact on-disk spelling (the PRD name uses и + combining breve).
PDFS=(input/source.pdf input/7161522.pdf input/ПРД*.pdf)

for pdf in "${PDFS[@]}"; do
  [ -f "${pdf}" ] || { echo "missing PDF: ${pdf}" >&2; exit 1; }
  name="$(basename "${pdf}" .pdf)"
  if [ -n "${ONLY}" ]; then
    case "${name}" in
      "${ONLY}"*) ;;
      *) continue ;;
    esac
  fi
  run="output/runs/viewer/${name}"
  out="output/viewer/${name}"

  if [ -n "${FORCE}" ] || [ ! -f "${run}/project.project.json" ]; then
    rm -rf "${run}"
    echo "run: ${name}"
    "${CLI}" run --project --pdf-only \
      --pdf "${pdf}" \
      --table-cells-raster \
      --template artifacts/templates/canonical_blank.v11.xlsx \
      --profile artifacts/templates/canonical_template_profile.v11.json \
      --without-llm \
      --output "${run}"
  fi

  prepared=("${run}"/prepared-*.json)
  if [ ! -f "${prepared[0]}" ]; then
    echo "no prepared artifact in ${run}" >&2
    exit 1
  fi
  echo "viewer: ${name}"
  rm -rf "${out}"
  "${PYTHON}" tools/viewer/build.py \
    --pdf "${pdf}" \
    --prepared "${prepared[0]}" \
    --project "${run}/project.project.json" \
    --workbook "${run}/project.xlsx" \
    --template artifacts/templates/canonical_blank.v11.xlsx \
    --out "${out}" \
    --dpi 110 \
    --detect-tables \
    --raster-tables
done
