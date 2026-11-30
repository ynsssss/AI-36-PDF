FROM python:3.13.16-slim-trixie@sha256:70729b46c69b4f1e97c4822c1af3df53a1476cf5ddc6c087c0c10bc3a5678c2f
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
RUN python -c "from pathlib import Path; p=Path('/etc/apt/sources.list.d/debian.sources'); p.write_text(p.read_text().replace('http://deb.debian.org','https://deb.debian.org'))" \
 && apt-get -o Acquire::Retries=1 -o Acquire::https::Timeout=30 update -qq \
 && apt-get install --no-install-recommends -y tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/*
COPY requirements-cpu.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements-cpu.txt
COPY pyproject.toml README.md ./
COPY src/ai36_pdf/ src/ai36_pdf/
COPY schemas/ schemas/
COPY artifacts/rules/ artifacts/rules/
COPY artifacts/templates/canonical_blank.v11.xlsx artifacts/templates/canonical_template_profile.v11.json artifacts/templates/
RUN python -m pip install --no-build-isolation --no-deps . && python -m pip check \
 && tesseract --list-langs | grep -Fx rus && tesseract --list-langs | grep -Fx eng
COPY tests/test_project_run_acceptance.py tests/test_project_openrouter.py tests/test_table_work_quantities.py tests/test_contracts.py tests/
COPY scripts/check_scan.py scripts/
ENV TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata
ENTRYPOINT ["ai36-pdf"]
CMD ["--help"]
