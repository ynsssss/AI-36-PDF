# Архитектура и карта модулей

Описание текущей реализации конвейера: карта модулей и точки входа в код.

Конвейер управляется CLI `ai36-pdf` и опирается на координатор `PipelineRun`.

## Поток обработки

```mermaid
flowchart TD
    IN["Input: PDF, template v11, profile"] --> S1["1. CLI / run control"]
    S1 --> S2["2. PDF extraction"]
    S2 --> Q1{"text layer?"}
    Q1 -->|yes| S3["3. Routes & objects"]
    Q1 -->|no| OCR["OCR: Tesseract 5 / cache"]
    OCR --> S3
    S3 --> S4["4. Facts & tables"]
    S4 --> S5["5. Rules & policies"]
    S5 --> Q2{"external LLM?"}
    Q2 -->|opt-in| S6["6. OpenRouter + local validation"]
    S6 --> S7["7. Excel export / report"]
    Q2 -->|off| S7
    S7 --> OUT["project.xlsx + project.project.json + project_report.json"]
```

Режимы запуска: fresh, `--resume`, `--replay-llm`. Контрольные точки:
`pipeline_manifest.json`, `batch-*.json`.

## Модули по этапам

| Этап | Модули | Зона ответственности |
| :--- | :--- | :--- |
| **1. CLI и управление запуском** | `cli.py`, `project_run.py`, `pipeline.py`, `completion_identity.py` | Проверка хешей PDF, шаблона и профиля; выбор нового запуска, `--resume` или `--replay-llm`; контрольные точки `pipeline_manifest.json`. |
| **2. Извлечение PDF и OCR** | `pdf_extract.py`, `project_ocr.py`, `ocr_tesseract.py` | Чтение текстового слоя с координатами; на сканах — Tesseract 5 (`rus+eng`, режим разметки 11); поддержка `--ocr-cache`. |
| **3. Поиск участков и объектов** | `project_routes.py`, `project_route_statements.py`, `project_cable_journal.py` | Различение ВЛ/КЛ, классов напряжения, фидеров, начала и конца линий. |
| **4. Извлечение фактов и таблиц** | `project_document_facts.py`, `logical_engineering_rows.py`, `native_specifications.py`, `work_grid.py`, `apparatus_ledger_tables.py` | Разбор В1/В2/В3, спецификаций и ведомости аппаратов; разделение работ, материалов и аппаратов; проверка единиц и владельца. |
| **5. Применение правил и политик** | `decision_rules.py`, `artifacts/rules/*.v1.json` | Глобальные (`confirmed`), проектные (`limited`), визуальные правки и словари материалов. |
| **6. Обогащение через LLM (опц.)** | `openrouter.py`, `project_model.py`, `semantic_mapping.py`, `table_work_quantities.py` | Отправка отобранных фрагментов в OpenRouter при `--allow-external-llm`; локальная проверка владельца, цитаты, ссылки и единицы/роли. |
| **7. Экспорт в Excel и отчётность** | `project_book.py`, `project_hv_continuation.py`, `mapping.py`, `project_appendix.py`, `template.py`, `cable_kl.py` | Сопоставление подтверждённых фактов с разрешёнными ячейками v11; вынос неразмещённого в приложения; запись `project.xlsx`, `project.project.json`, `project_report.json`. |

## Ключевые точки входа (код)

- CLI: `src/ai36_pdf/cli.py`, `src/ai36_pdf/project_run.py`
- Координатор выполнения: `src/ai36_pdf/pipeline.py`
- Контракты данных: `src/ai36_pdf/contracts.py`
- Правила: `src/ai36_pdf/decision_rules.py`, `artifacts/rules/`
- Профиль шаблона: `artifacts/templates/canonical_template_profile.v11.json`

## Статус и пробелы

Известные пробелы реализации (переносы ведомостей, контракт кандидатов LLM,
проверка КЛ на реальных PDF, кроссплатформенность) и доказательства прогонов
ведутся в `STATUS.md`.
