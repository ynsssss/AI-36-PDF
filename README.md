# AI-36-PDF: из инженерного PDF в Excel

Программа читает проект электросетей, находит участки линий и заполняет книгу Excel. Подтверждённые сведения распределяются по листам. Для спорных чтений остаются примечания и ссылки на страницы. Книга нужна для инженерной сверки: в ней могут отсутствовать сведения, даже если они есть в PDF. Основной шаблон — **v11**. Состояние и первые задачи разработчика — в [STATUS.md](STATUS.md).

## Быстрый запуск: Python

Откройте терминал в распакованной папке `AI-36-PDF`, где лежит этот README. Команды ниже для POSIX shell и CPython 3.13; на хосте использовалась 3.13.7 (macOS arm64). Установке нужны PyPI или заранее загруженные wheels. Не используйте окружение от другой копии проекта.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-cpu.txt
python -m pip install --no-build-isolation --no-deps .
python -m pip check
ai36-pdf --help
```

**Пример без сети, ключей и системного OCR:** штатный CLI читает PDF и приложенные результаты чтения страниц, заново извлекает сведения и записывает их в пустой шаблон.

```sh
ai36-pdf run --project --pdf-only --pdf example/input/source.pdf \
  --template artifacts/templates/canonical_blank.v11.xlsx \
  --profile artifacts/templates/canonical_template_profile.v11.json \
  --without-llm --ocr-cache example/ocr/prepared.json --output output/example
python scripts/check_example.py output/example
```

Откройте **`output/example/project.xlsx`**. Рядом лежат `project_report.json` и журнал `project.project.json`. Статус примера `partial` ожидаем: модель намеренно не запускалась; все 49 страниц прочитаны. Повторите в новой папке, если хотите заново сформировать книгу. `example/expected/` содержит эталон и выписки из его отчёта (`summary.json`) и журнала записи (`writes.json`). Они нужны для сравнения **после** запуска, а не как вход. Ни ручная сверка, ни заранее заполненная книга, ни ответы модели не подаются на вход.

## Запуск через Docker

Конфигурация для CPU, `linux/arm64`. Само приложение в Compose работает без сети.

```sh
mkdir -p input output
cp example/input/source.pdf input/source.pdf
docker compose config --quiet
docker compose build app
docker compose run --rm app --help
docker compose run --rm app run --project --pdf-only --pdf /input/source.pdf \
  --template artifacts/templates/canonical_blank.v11.xlsx \
  --profile artifacts/templates/canonical_template_profile.v11.json \
  --without-llm --ocr-cache /ocr/prepared.json --output /output/docker-example
```

Кладите свои PDF в **`input/` рядом с README**. В контейнере эта папка доступна только для чтения как `/input`. Итог примера на вашем компьютере — **`output/docker-example/project.xlsx`**. Внешняя папка `output/` хранит также отчёты и контрольные точки после удаления контейнера. Входные файлы, ключи и результаты в образ не попадают. На Linux у процесса должны быть права записи в `output/`.

Проверки в отдельных одноразовых контейнерах:

```sh
docker compose run --rm --entrypoint python -v "$PWD/scripts/check_example.py:/check.py:ro" -v "$PWD/example/expected:/expected:ro" app /check.py /output/docker-example --expected /expected
docker compose run --rm --entrypoint python app scripts/check_scan.py /input/source.pdf /output/scan
docker compose run --rm --entrypoint tesseract app --list-langs
docker compose run --rm --entrypoint python app -m pytest -q tests/test_contracts.py tests/test_table_work_quantities.py tests/test_project_run_acceptance.py tests/test_project_openrouter.py
```

`check_scan.py` требует новый каталог `/output/scan`. Он берёт страницу 3 реального PDF, проверяет отсутствие текста и запускает OCR без готовых чтений. Смысл всех цифр на странице этот тест не проверяет.

### OCR и подготовка к работе без сети

Проектный CLI использует **Tesseract 5, языки `rus+eng`, режим разметки 11**. `rus.traineddata` и `eng.traineddata` скачиваются **при сборке** вместе с Debian-пакетами `tesseract-ocr-rus`, `tesseract-ocr-eng`. При чтении страниц скрытой загрузки нет. Папка в образе — `/usr/share/tesseract-ocr/5/tessdata`. Docker копирует её в пустой именованный том `tessdata` при первом подключении; следующие контейнеры используют тот же том только для чтения. Не выполняйте `docker compose down -v`, если том нужен. Чтения конкретного PDF хранятся отдельно в `output/`.

Для изолированной машины заранее соберите образ на проверенной платформе, сохраните через `docker save` и перенесите для `docker load`. До отключения сети проверьте языки и реальный скан командами выше. Для нового PDF на обычном Python заранее установите Tesseract и `rus`/`eng` пакетами своей ОС; проверьте `tesseract --list-langs`. Узкий тест: `python scripts/check_scan.py example/input/source.pdf output/native-scan`. Отдельные команды вне `run --project` используют PaddleOCR: они могут загружать веса при первом обращении и в этот офлайн-сценарий не входят.

## Обработка нового PDF

Положите документ в `input/project.pdf`. В активированном окружении определите команду:

```sh
project() {
  ai36-pdf run --project --pdf-only --pdf input/project.pdf \
    --template artifacts/templates/canonical_blank.v11.xlsx \
    --profile artifacts/templates/canonical_template_profile.v11.json "$@"
}
project --without-llm --output output/local
```

Для нового PDF **не подставляйте кэш примера**. В Docker замените в команде примера `/input/source.pdf` на `/input/project.pdf`, уберите `--ocr-cache /ocr/prepared.json` и выберите новую папку `/output/local`.

### OpenRouter API: только по явному разрешению

Перед запуском убедитесь, что выбранные фрагменты документа можно передавать внешнему сервису, и установите лимит расходов в своём аккаунте. Создайте **свой** `.env` из `.env.example`, заполните `OPENROUTER_API_KEY` и `OPENROUTER_MODEL` (точный ID доступной вам модели с поддержкой JSON). Не публикуйте этот файл. По умолчанию используется `https://openrouter.ai/api/v1`; произвольной точке доступа доверять ключ нельзя. Переменные процесса имеют приоритет над `.env`. Без `--allow-external-llm` проектный запуск ничего не отправляет.

```sh
project --allow-external-llm --llm-provider openrouter --env-file .env --output output/live
# Продолжение в том же каталоге, с теми же входами, версией кода и моделью:
project --allow-external-llm --llm-provider openrouter --env-file .env --output output/live --resume
# Новая книга по сохранённым ответам этого запуска. Сеть и ключ не нужны:
project --replay-llm --project-replay-from output/live --output output/rebuilt
```

После неоднозначного обрыва не начинайте новый платный запуск вслепую: проверьте отчёт, контрольные точки и расход в аккаунте. Пример **сетевого** контейнера, отдельно от офлайн-Compose; параметры передаются при запуске, не при сборке:

```sh
docker run --rm --platform linux/arm64 --env-file .env \
  -v "$PWD/input:/input:ro" -v "$PWD/output:/output" \
  ai36-pdf:20261125-openrouter-cpu run --project --pdf-only --pdf /input/project.pdf \
  --template artifacts/templates/canonical_blank.v11.xlsx --profile artifacts/templates/canonical_template_profile.v11.json \
  --allow-external-llm --llm-provider openrouter --output /output/live
```

Для этой команды укажите в `.env` только параметры OpenRouter. При проверке поставки реальный API не вызывался. **АИС КС** не нужна ни для примера, ни для обработки локального PDF. При собственном доступе отдельная команда `aisks-ingest` может получить PDF и метаданные; нужны extra `.[aisks]`, настройки `AISKS_*` и доверенный TLS. Приложение не изменяет АИС.

## Как устроена программа

| Этап | Где смотреть | Результат |
|---|---|---|
| Аргументы и входные файлы | `src/ai36_pdf/cli.py`, `project_run.py` | Проверяет PDF, шаблон и профиль; выбирает новый запуск, продолжение или повтор. |
| PDF → текст и OCR | `pdf_extract.py`, `project_ocr.py` | Сначала читает текст с координатами. При плохом или пустом слое распознаёт изображение. |
| Текст → объекты и участки | `project_routes.py`, `project_route_statements.py`, `project_cable_journal.py` | Различает участки, классы напряжения, питание и концы линий. |
| Строки → характеристики | `project_document_facts.py`, `logical_engineering_rows.py`, `native_specifications.py`, `work_grid.py`, `apparatus_ledger_tables.py` | Правила проверяют заголовок, единицу, роль и принадлежность. Работа, материал и установленный аппарат — разные записи. |
| Предложения модели → факты или замечания | `openrouter.py`, `project_model.py`, `table_work_quantities.py` | Клиент передаёт отобранный текст; локальный код проверяет владельца, цитату, ссылку и роль величины. |
| Факты → лист, строка и Excel | `project_book.py`, `project_hv_continuation.py`, `mapping.py`, `project_appendix.py`, `template.py` | Выбирает разрешённую ячейку, записывает значение. При нехватке места оставляет реестр, приложение или причину пропуска. |
| Результаты → контрольные точки | `pipeline.py` (`PipelineRun`), `completion_identity.py`, `project_run.py` | Сверяет хеши входов и сохранённых файлов; связывает ответы с запросом и моделью. |

`schemas/` — схемы данных; `artifacts/rules/` и `artifacts/catalogs/` — правила и справочники. `artifacts/templates/` — пустые книги и профили: v11 для текущего запуска, v10 и более ранние для сборки шаблонов, совместимости и тестов. Две исходные книги заказчика в корне не служат входом примера. `tests/` — тесты и небольшие фикстуры; `example/` — реальный пример; `scripts/` — служебные проверки. `VERSION`, `SHA256SUMS`, `GOAL.md` — версия, состав и требования.

## Какие файлы появляются после запуска

- `project.xlsx` — итог. Начните с листов «Объекты проекта» и «Примечания и источники».
- `project.project.json` — обнаруженные объекты, сведения, ссылки на источники, записи `writes` и причины неразмещения. `project_report.json` — чем читались страницы, какие этапы не завершены и каков хеш книги. `completed` — этапы завершены, **не** все данные верны.
- `prepared-*.json`, `renders/`, `ocr_checkpoint/` — чтения страниц, изображения и состояние свежего распознавания. `batch-*.json` — контрольные точки модельных пакетов. Они содержат данные проекта: проверьте их перед передачей третьим лицам.
- Сохраняйте для `--resume` **весь каталог запуска**, включая `pipeline_manifest.json`. Новая публикация после продолжения может иметь суффикс `.0002`. Для повтора нужен исходный PDF с тем же SHA и подходящая пара шаблон/профиль.

## Как проверять изменения

```sh
python -m pytest -q tests/test_contracts.py tests/test_table_work_quantities.py tests/test_project_run_acceptance.py tests/test_project_openrouter.py
```

Набор проверяет контракты фактов, роли табличных строк, CLI, запись ячеек и запросы OpenRouter с подменённым HTTP-транспортом. Два независимых теста данных — `check_example.py` (книга) и `check_scan.py` (реальный скан). Ни один из них не требует платного сервиса. Для дополнительных исторических тестов могут понадобиться исходные комплекты batch5, Stage C, Хаван, Ильин, S23, а также `AI36_7161382_INPUT_ROOT`, `AI36_S23_INPUT_ROOT`, `AI36_NUMERIC_OCR_FIXTURE` или `AI36_A1_REPLAY_ROOT`. Они не являются обязательными проверками этой передачи. Часть тестов разработки без внешних данных и исследовательских модулей не собирается. Не считайте их автоматически прошедшими.
