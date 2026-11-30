"""Narrow, offline single-cable native PDF pilot; not a general PD parser."""
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import tempfile

from .cable_designation import DESIGNATION, REASON
from .project_appendix import extend
from .cable_kl import HEADERS, VOLTAGES, kl_row_catalog
from .mapping import map_structured_facts
from .pdf_extract import extract_pdf
from .template import export_workbook
from .validation import require_valid

NUMBER = r'[0-9]{1,9}(?:[.,][0-9]{1,6})?'
MARK = r'[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё0-9×/()., +\-]{0,99}'
BLOCK = re.compile(
    rf'Проектируемая КЛ (?P<voltage>{NUMBER}) кВ\n'
    rf'Марка кабеля: (?P<mark>{MARK})\n'
    rf'Протяж[её]нность по трассе: (?P<route>{NUMBER}) (?P<route_unit>км|м)\n'
    rf'Протяж[её]нность кабеля: (?P<installed>{NUMBER}) (?P<installed_unit>км|м)', re.I)


def _readings(document):
    if not document['pages'] or any(p['native_text']['status'] != 'usable' for p in document['pages']):
        raise ValueError('Пилот КЛ требует читаемый текстовый слой на каждой странице PDF')
    candidates = []
    for page in document['pages']:
        for index, block in enumerate(page['native_text']['blocks']):
            text = '\n'.join(' '.join(line.split()) for line in block['text'].strip().splitlines())
            if re.search(r'^Проектируемая КЛ\b', text, re.I | re.M):
                candidates.append((page['page'], index, block, BLOCK.fullmatch(text)))
    if len(candidates) != 1 or candidates[0][3] is None:
        raise ValueError('КЛ: нужен один полный текстовый блок «Проектируемая КЛ»; неоднозначный PDF не экспортирован')
    page, index, block, match = candidates[0]
    source = {'page': page, 'block_index': index, 'bbox_pt': block['bbox_pt'],
              'raw_text': block['text'], 'source': 'native_pdf'}
    mark = match['mark']
    voltage = float(Decimal(match['voltage'].replace(',', '.')))
    result: dict[str, tuple[str, str | None, float | str]] = {
        'cable.voltage_kv': (match['voltage'] + ' кВ', 'кВ', voltage)}
    if DESIGNATION.fullmatch(mark):
        result['cable.mark'] = (mark, None, mark)
    else:
        source['withheld_mark'] = mark
    for group, key in [('route', 'cable.route_km'), ('installed', 'cable.installed_km')]:
        raw, raw_unit = match[group], match[group + '_unit']
        amount = Decimal(raw.replace(',', '.'))
        if amount <= 0:
            raise ValueError('КЛ: длина должна быть положительной')
        result[key] = (raw + ' ' + raw_unit, 'км', float(amount / 1000 if raw_unit.casefold() == 'м' else amount))
    return source, result


def complete_cable(args):
    """Export one evidenced cable row, optionally matching saved native evidence."""
    output = Path(args.output).expanduser().resolve()
    receipt = output.with_suffix('.verification.json')
    if output.suffix.lower() != '.xlsx' or any(p.exists() for p in (output, receipt)):
        raise ValueError('КЛ: выберите новый выход .xlsx без существующего отчёта проверки')
    read = lambda path: json.loads(Path(path).read_text(encoding='utf-8'))
    profile = read(args.profile)
    require_valid('template_profile', profile)
    if args.sheet not in VOLTAGES or args.sheet not in profile['sheets']:
        raise ValueError('КЛ: выберите один из двух зарегистрированных кабельных листов')
    layout = profile['sheets'][args.sheet]
    if layout['body_start_row'] != 3:
        raise ValueError('КЛ: требуется зарегистрированный шаблон с телом от строки 3')
    document = extract_pdf(args.pdf)  # no OCR adapter, model, AIS or network
    require_valid('extracted_document', document)
    source, readings = _readings(document)
    digest = document['document']['sha256']
    if args.replay:
        saved = read(args.replay)
        require_valid('extracted_document', saved)
        if (saved['document']['sha256'] != digest or saved['document']['page_count'] != document['document']['page_count']
                or _readings(saved) != (source, readings)):
            raise ValueError('КЛ: сохранённое чтение не совпадает с оригинальным PDF')
    if readings['cable.voltage_kv'][2] not in VOLTAGES[args.sheet]:
        raise ValueError('КЛ: напряжение в PDF не соответствует выбранному листу')
    catalog = kl_row_catalog(profile, args.sheet)
    entity = f'cable:{digest}:p{source["page"]}:native:{source["block_index"]}'
    facts, bindings = [], []
    for key, (raw, unit, value) in readings.items():
        header = HEADERS[key]
        columns = [item['column'] for item in catalog if item['header_path'] == header]
        if len(columns) != 1:
            raise ValueError(f'КЛ: профиль не задаёт единственную ячейку для {header}')
        fact_id = f'{entity}:{key}'
        facts.append({'fact_id': fact_id, 'entity_id': entity, 'field_key': key,
                      'status': 'present', 'raw_value': raw, 'normalized_value': value,
                      'unit': unit, 'source_role': 'pdf_native', 'provenance': [source]})
        bindings.append({'fact_id': fact_id, 'entity_id': entity, 'sheet': args.sheet,
                         'cell': columns[0] + '3', 'row': 3, 'row_role': 'cable',
                         'semantic_header_path': header})
    mapped = map_structured_facts({'document': document['document'], 'facts': facts}, profile, bindings=bindings)
    if {w['field_key'] for w in mapped['writes']} != set(readings) or len(mapped['writes']) != len(readings):
        raise ValueError(f'КЛ: не все подтверждённые поля размещены: {mapped["review_issues"]}')
    trace = {'schema_version': '1.0.0', 'entries': mapped['mapping_trace']}
    require_valid('mapping_trace', trace)
    if 'withheld_mark' in source:
        output.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
            core = Path(tmp)/'core.xlsx'; ready = Path(tmp)/'ready.xlsx'
            result = export_workbook(args.template, core, profile, writes=mapped['writes'])
            extend(core,ready,profile,{'Примечания и источники':[['Объект','Сведения','Причина','Источник'],
                [args.sheet+' (строка 3)',source['withheld_mark'],REASON,f'Страница PDF: {source["page"]}']]})
            output.hardlink_to(ready)
    else:
        result = export_workbook(args.template, output, profile, writes=mapped['writes'])
    report = {'mode': 'native_replay_verified' if args.replay else 'native_pdf',
              'sheet': args.sheet, 'source_pdf_sha256': digest,
              'profile_sha256': hashlib.sha256(Path(args.profile).read_bytes()).hexdigest(),
              'output_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
              'replay_sha256': hashlib.sha256(Path(args.replay).read_bytes()).hexdigest() if args.replay else None,
              'validation_report': result['validation_report'], 'trace': trace,
              'withheld_mark_source':source if 'withheld_mark' in source else None}
    with receipt.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps({'output': str(output), 'mode': report['mode'], 'writes': len(mapped['writes']),
                      'template_integrity': result['validation_report']['template_integrity']}, ensure_ascii=False))
    return 0
