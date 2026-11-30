"""Human-readable presentation of existing Notes; never fact resolution."""
from collections import defaultdict
from copy import deepcopy
import json
import re
from textwrap import wrap


REASONS: dict[str, str] = {
    'route_description_not_conductor_name': 'Описание участка линии, а не наименование провода. В строку провода не перенесено.',
    'parent_unresolved':'Не установлено, к какой опоре относится запись. По опорам не распределяли.',
    'allocation_not_established':'Принадлежность записи конкретному объекту не подтверждена.',
    'quantity_unresolved':'Количество не подтверждено. Исходное чтение сохранено без догадки.',
    'quantity_conflict':'Источники дают разные количества или единицы. Выбор не сделан.',
    'source_conflict':'В источниках есть противоречащие друг другу сведения.',
    'fact_conflict':'Для одного поля найдены противоречащие друг другу варианты.',
    'fact_unresolved':'Исходное значение найдено, но однозначно подтвердить его не удалось.',
    'invalid_piece_count':'В единице «шт» указано нецелое или некорректное количество. В целые штуки не пересчитывали.',
    'support_type_without_individual_parent':'Типовой состав не подтверждает состав каждой отдельной опоры.',
    'support_category_without_individual_parent':'Сведения относятся к категории опор; распределение по отдельным опорам не подтверждено.',
    'aggregate_specification_without_support_matrix':'Общий состав или итог по проекту не распределён по отдельным опорам.',
    'support_reference_without_individual_parent':'Есть ссылка на опору или типовой узел, но индивидуальная принадлежность не доказана.',
    'type_reference':'Типовой состав сохранён справочно; применимость к конкретной опоре не подтверждена.',
    'work_without_mark':'Это строка работ без самостоятельной подтверждённой марки материала. В материальные поля её не подставляли.',
    'grounding_section_unresolved':'Не согласованы показатель и единица целевого поля заземления. Диаметр в площадь не пересчитывали.',
    'unsupported_table_headers':'Не удалось надёжно определить колонки таблицы. Сохранён исходный текст.',
    'table_position_header_missing':'Не распознан заголовок позиций таблицы; строки не распределяли по догадке.',
    'table_row_anchors_missing':'Не удалось надёжно разделить таблицу на позиции.',
    'quantity_header_not_aligned':'Не удалось однозначно связать колонку количества с описанием.',
    'unparsed_table_position':'Позиция таблицы не разобрана однозначно.',
    'logical_row_review_required':'Строка таблицы требует проверки исходного чтения или единицы.',
    'mapping_missing':'Сведение извлечено, но для него не подтверждено целевое размещение в этой строке Excel.',
    'mapping_unresolved':'Перенос в целевое поле заблокирован проверкой соответствия.',
    'not_extracted':'Есть исходные кандидаты, но однозначное значение не извлечено.',
    'source_missing':'Подтверждённое значение целевого поля пока не установлено.',
    'policy_unconfirmed':'Правило записи этого показателя или его принадлежность требуют подтверждения.',
    'applicability_unconfirmed':'Не подтверждено, что показатель применим к этому объекту и полю.',
    'category_unresolved':'Не подтверждена запись в эту категорию материалов. Неизвестная категория сама по себе не разрешает угадывать родителя или количество.',
    'discovery_rejected':'Предложение модели отклонено. Оно сохранено для проверки, а не принято как инженерный факт.',
    'discovery_local_review':'Сохранён активный комментарий сверки источников, не инженерное согласование.',
    'UNBOUND_COMPONENT_PARENT_UNKNOWN':'Изделие найдено, но принадлежность конкретной опоре не доказана.',
    'CUSTOMER_DECISION_REVIEW_REQUIRED':'Для применения ранее принятого правила остаётся адресная проверка источника.',
    'FACT_NOT_WRITEABLE':'Значение не прошло подтверждение для записи в поле.',
}

FIELD_LABELS = {
    'support.drawing_label':'Метка опоры на чертеже', 'support.pole_mark':'Марка стойки',
    'support.plan_mark':'Обозначение опоры', 'conductor.mark':'Марка провода',
    'length.route_km':'Длина трассы', 'length.wire_km':'Длина провода',
    'project.technical_solutions':'Объём технических решений', 'line.name':'Название линии',
}
KEY_LABELS = {'entity_type':'Тип объекта предложения','entity_label':'Объект предложения',
    'existing':'Статус объекта в предложении','field_key':'Поле','raw_value':'Предложенное исходное значение',
    'unit':'Единица','evidence_refs':'Ссылки предложения','question':'Комментарий проверки',
    'field_keys':'Поля','mark_raw':'Марка','quantity':'Количество','status':'Состояние',
    'source':'Источник','source_pages':'Страницы','raw_labels':'Исходные подписи',
    'quantity_alternatives':'Варианты количества'}


def pretty_payload(value):
    if isinstance(value, dict):
        if isinstance(value.get('items'), list):
            return '\n'.join(pretty_payload(item) for item in value['items'])
        lines=[]
        for key,item in value.items():
            if key in {'schema_version','parent_entity_id'}:
                continue
            if key=='field_key':
                item=FIELD_LABELS.get(item,item)
            lines.append(KEY_LABELS.get(key,key)+': '+pretty_payload(item))
        return '\n'.join(lines)
    if isinstance(value,list):
        return '; '.join(pretty_payload(item) for item in value)
    return 'не указано' if value is None else str(value)


def readable_raw(raw):
    try:
        payload=json.loads(raw)
    except (ValueError,TypeError):
        return raw
    return pretty_payload(payload) if isinstance(payload,(dict,list)) else raw


_PREVIEW_WIDTH = 68
_PREVIEW_LINES = 6
# Isolated voltage labels are common in frames and titles. Prefer dimensions,
# quantities and resistance when choosing an illustrative source fragment.
_READABLE_MEASUREMENT = re.compile(r'\d\s*(?:мм|см|км|м|ом|шт|упак)\b', re.I)
_SHORT_REASONS = {
    'aggregate_specification_without_support_matrix': 'По отдельным опорам не распределено.',
    'support_type_without_individual_parent': 'Применимость типового состава к опорам не подтверждена.',
    'support_category_without_individual_parent': 'Не подтверждено распределение по отдельным опорам.',
    'allocation_not_established': 'Принадлежность конкретным объектам не подтверждена.',
    'work_without_mark': 'Для работ не подтверждена самостоятельная марка.',
    'type_reference': 'Типовая ссылка, без подтверждения по отдельным опорам.',
    'unparsed_table_position': 'Не удалось разобрать позиции таблицы.',
    'unsupported_table_headers': 'Не удалось определить колонки таблицы.',
    'logical_row_review_required': 'Нужно сверить чтение строк или единицы.',
    'discovery_rejected': 'Предложения модели отклонены; это не инженерные факты.',
}


def compact_page_preview(combined, originals):
    """Keep a bounded, searchable preview; do not change the source or its status."""
    page = combined['source_position']['page']
    heading = f'Страница PDF {page} · Записей: {len(originals)}'
    lines = [heading, _SHORT_REASONS[combined['reason']]]
    # Examples only: favor literal readings with units over bare indices and
    # short OCR fragments. A ranking score is not an engineering disposition.
    if combined['representation_kind'] != 'review_proposal':
        examples = dict.fromkeys(' '.join(n['raw_text'].split()) for n in originals)
        candidates = [text for text in examples if len(re.findall(r'[а-яёa-z]{2,}', text, re.I)) >= 2]
        for text in sorted(candidates, key=lambda s: not _READABLE_MEASUREMENT.search(s))[:2]:
            space = _PREVIEW_LINES - 1 - len(lines)
            if space == 0:
                break
            excerpt = wrap('• «' + text + '»', _PREVIEW_WIDTH)
            if len(excerpt) <= min(2, space):
                lines.extend(excerpt)
    lines.append('Подробности — в примечании Excel или в продолжении текста.')
    return '\n'.join(lines)


def humanize_notes(notes):
    result=deepcopy(notes)
    groups=defaultdict(list)
    for note in result:
        position=json.dumps(note['source_position'],ensure_ascii=False,sort_keys=True)
        groups[note.get('parent_entity_id'),note.get('representation_kind'),position].append(note)
    for bucket in groups.values():
        position=bucket[0]['source_position']
        page=position.get('page')
        location=f'Стр. {page}' if page is not None else 'По документу, без подтверждённой страницы'
        if position.get('field_header'):
            location+=' — '+position['field_header']
        raw=list(dict.fromkeys(readable_raw(n['raw_text']) for n in bucket))
        reasons=list(dict.fromkeys(REASONS.get(n['reason'],'Сведения требуют проверки ('+n['reason']+').') for n in bucket))
        aliases=sorted({sid for n in bucket for sid in n['source_ids']})
        text=location+'\n'+'\n'.join('• '+reason for reason in reasons)
        text+='\nИсходное содержание:\n'+'\n'.join(raw)
        text+='\nСсылки для проверки: '+', '.join(aliases)
        for note in bucket:
            note['text']=text
    return result
