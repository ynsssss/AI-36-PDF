#!/usr/bin/env bash
# Build the viewer for the example run from the step artifacts.
set -euo pipefail
cd "$(dirname "$0")/../.."

PREPARED=$(ls -t output/step3/prepared-*.json 2>/dev/null | head -1 || true)
if [ -z "${PREPARED}" ]; then
  echo "no output/step3/prepared-*.json yet; run the step 3 chain first" >&2
  exit 1
fi

PYTHON=${PYTHON:-python3}
if [ -x .venv/bin/python ]; then
  PYTHON=.venv/bin/python
fi

exec "${PYTHON}" tools/viewer/build.py \
  --pdf example/input/source.pdf \
  --prepared "${PREPARED}" \
  --evidence output/step4/evidence.json \
  --routes output/step5/routes.json \
  --facts output/step6/facts.json \
  --project output/baseline/project.project.json \
  --out output/viewer/example \
  --dpi 110 \
  "$@"
