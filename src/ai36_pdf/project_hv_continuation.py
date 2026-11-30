"""Output-only engineering continuation of the single registered overhead HV block."""

SHEET = 'Участки ВЛ 6–10 кВ'
HEADERS = ['Наименование участка', 'Фидер', 'Питающий пункт', 'Напряжение, кВ',
           'Марка провода', 'Протяженность по трассе, км', 'Источник в PDF']


def add_route(rows, trace, route, index, digest, notes):
    """Keep each circuit on its own row; conflicting measurements remain nonnumeric."""
    refs = route['refs']
    entries = [('line.name', route['name'], refs, None), ('line.feeder', route['feeder'], refs, None),
               ('line.supply', route['supply'], refs, None), ('line.nominal_voltage_kv', route['voltage'], refs, 'кВ')]
    for key in ('conductor.mark', 'length.route_km'):
        variants = route['readings'].get(key, [])
        values = {(v['value'], v['unit']) for v in variants}
        if len(values) == 1:
            value, unit = values.pop()
            entries.append((key, value, list(dict.fromkeys(ref for v in variants for ref in v['refs'])), unit))
        else:
            entries.append((key, None, [], None))
            for v in variants:
                notes.append({'owner':route['name'], 'text':v['raw'], 'refs':v['refs'],
                              'reason':'Для одной характеристики указаны разные значения.'})
    row = len(rows)+1
    for column, (key, value, evidence, unit) in zip('ABCDEF', entries):
        if value is None: continue
        trace.append({'sheet':SHEET, 'cell':column+str(row), 'entity_id':route['id'], 'field_key':key,
                      'value':value, 'unit':unit, 'provenance':[dict(index[r], document_sha256=digest) for r in evidence]})
    pages = sorted({index[r]['page'] for _, _, evidence, _ in entries for r in evidence})
    rows.append([v for _,v,_,_ in entries] + ['Страницы PDF: '+', '.join(map(str,pages))])
    return row
