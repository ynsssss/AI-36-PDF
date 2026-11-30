"""Explain blank targets without claiming all blanks are missing source data."""
from __future__ import annotations

import json

from .mapping import _APPROVED_HEADERS, _normalized_header
from .material_bindings import category_of_header, canonical_material_unit, positive_piece_count


def explain_cell_coverage(facts, bindings, review, profile, mapped):
    sheet=review['sheet']
    headers=profile['sheets'][sheet]['header_paths']
    writes={w['cell']:w for w in mapped['writes'] if w.get('sheet')==sheet}
    supports=bindings.get('row_entities',{}).get(sheet,{})
    issues={}
    for issue in mapped.get('review_issues',[]):
        for path in issue.get('affected_paths',[]):
            prefix='/'+sheet+'/'
            if path.startswith(prefix):
                issues.setdefault(path[len(prefix):],[]).append(issue)
    output=[]
    for row in review['rows']:
        for column,header in headers.items():
            if column == profile['sheets'][sheet].get('notes', {}).get('column'):
                continue  # Notes coverage does not change engineering completeness.
            cell=f"{column}{row['row']}"
            record={'cell':cell,'header':header,'entity_id':row['entity_id'],
                    'fact_id':writes.get(cell,{}).get('fact_id')}
            normalized=_normalized_header(header)
            related=[f for f in facts['facts'] if normalized in _APPROVED_HEADERS.get(f['field_key'],set())
                     and (f['entity_id']==row['entity_id'] or f['field_key'].startswith('project.'))]
            record['candidate_fact_ids']=[f['fact_id'] for f in related]
            if cell in writes:
                status,reason='written',None
                record['resolution_status'] = 'complete'
                record['unresolved_item_indices'] = []
                written_fact = next((fact for fact in facts['facts']
                                     if fact['fact_id'] == record['fact_id']), None)
                if written_fact and written_fact['field_key'] == 'support.other_materials':
                    # A physical JSON write is not proof that its items are resolved.
                    try:
                        payload = json.loads(written_fact['normalized_value'])
                        items = payload['items']
                        if not isinstance(items, list) or not items:
                            raise ValueError('Missing material items')
                        unresolved = [index for index, item in enumerate(items)
                                      if not isinstance(item, dict)
                                      or item.get('quantity') is None or not item.get('unit')
                                      or item.get('status') not in {None, 'resolved', 'confirmed'}
                                      or (canonical_material_unit(item.get('unit')) == 'шт'
                                          and not positive_piece_count(item.get('quantity')))]
                    except (TypeError, ValueError, KeyError):
                        record['resolution_status'] = 'unresolved'
                        reason = 'Записанное содержимое «Прочее» не имеет проверяемого списка материалов.'
                    else:
                        record['unresolved_item_indices'] = unresolved
                        if unresolved:
                            record['resolution_status'] = 'partial' if len(unresolved) < len(items) else 'unresolved'
                            reason = 'Ячейка записана, но отдельные позиции «Прочее» требуют проверки; см. unresolved_item_indices.'
            elif review.get('source_boundary', {}).get('mode') == 'pdf_only' and (
                    normalized == 'код объекта' or 'дата ввода' in normalized):
                status,reason='not_applicable','Значение АИС исключено явным режимом PDF-only; это не пропуск извлечения.'
            elif row['row'] != review['rows'][0]['row'] and column in {'A','B','C','D','E','F','G','H','J','K','L','M'}:
                status,reason='not_applicable','Общепроектное поле записывается один раз в строке шапки, а не повторяется в строках опор/провода.'
            elif issues.get(cell):
                item=issues[cell][0]
                status='policy_unconfirmed' if item['code'] in {
                    'CUSTOMER_DECISION_OPEN_GATE','COMMISSIONING_DATE_TARGET_UNCONFIRMED',
                    'GROUNDING_RULE_UNRESOLVED','FIELD_TARGET_POLICY_MISSING'} else 'mapping_unresolved'
                reason=item['code']+': '+item['message']
            elif any(f['status']=='conflict' for f in related):
                status,reason='source_conflict','Для целевого поля сохранены противоречащие друг другу исходные значения.'
            elif normalized=='филиал-балансодержатель' and any('филиал' in q['question'].casefold() for q in review.get('questions',[])):
                status,reason='source_conflict','Филиал расходится между заданием и пояснительной запиской; см. источники в вопросах.'
            elif 'координата' in normalized or 'корордината' in normalized:
                status,reason='policy_unconfirmed','Не подтверждены проектные CRS, порядок XY/зона и привязка координат к этой строке.'
            elif 'дата ввода' in normalized:
                status,reason='policy_unconfirmed','Плановая дата АИС не приравнена к дате ввода Excel; требуется правило и формат записи.'
            elif 'заземляющего проводника' in normalized:
                status,reason='policy_unconfirmed','Не разрешены диаметр/площадь мм² и применимость именно заземляющего спуска к этой опоре.'
            elif normalized.endswith('/ наименование') and str(supports.get(str(row['row']),'' )).startswith('support:plan:'):
                status,reason='policy_unconfirmed','Нет доказанного соответствия локального номера чертежа эксплуатационному номеру.'
            elif normalized in {'вид объекта','тип объекта'}:
                status,reason='source_missing','Нет подтверждённого значения целевого классификатора АИС КС; код объекта не является расшифровкой.'
            elif category_of_header(header):
                if str(row['row']) not in supports:
                    status,reason='applicability_unconfirmed','Строка не является подтверждённой строкой опоры для поопорной арматуры.'
                else:
                    material=[r for r in review.get('material_resolution',[]) if r.get('parent_entity_id')==row['entity_id']]
                    states={r['status'] for r in material}
                    if 'source_conflict' in states:
                        status,reason='source_conflict','Для материала этой опоры есть несовместимые классификации/источники.'
                    elif any(s.startswith('slot_') for s in states):
                        status,reason='mapping_unresolved','Для подтверждённого материала не найден свободный разрешённый слот.'
                    elif material and 'candidate_for_mapper' in states:
                        status,reason='applicability_unconfirmed','Для этой конкретной категории/слота нет отдельного разрешённого материала; см. разбор привязки.'
                    else:
                        status,reason='category_unresolved','Поопорная категория/марка не подтверждена; общую спецификацию распределять нельзя.'
            elif any(f['status'] in {'present','derived'} for f in related):
                status,reason='mapping_missing','Факт существует, но для этой строки/роли нет разрешённой целевой привязки.'
            elif related:
                status,reason='not_extracted','Кандидаты найдены, но не получили разрешённого однозначного значения; см. candidate_fact_ids.'
            else:
                status,reason='applicability_unconfirmed','Для сочетания этого заголовка и роли строки не установлен применимый факт; требуется правило применимости или извлечение.'
            record.update(status=status,reason=reason)
            output.append(record)
    return output
