"""Present packed legacy notes in a project book; retain original writes in its audit."""
import re
import textwrap


_PACKED = re.compile(r'^Стр\. (\d+(?:, *\d+)*)\n(.*?)\nИсходное содержание:\n(.*?)\nСсылки для проверки: ([^\n]+)\Z', re.S)
_HEADER = {'ед.', 'кол.', 'ед. изм.', '№°', 'поз.', 'изм.', 'лист', 'подп.', 'дата'}


def _parts(text):
    return textwrap.wrap(' '.join(text.split()), 330, break_long_words=True, break_on_hyphens=False) or ['—']


_REJECTED = 'Отклонённое предложение (НЕ подтверждённый факт):'
_READING = re.compile(r'^Сохранённое чтение \[p(\d+):(ocr|native_text):\d+\] \(\2\): ', re.M)


def _proposal_rows(excerpt, addr, source):
    """Render one recognized envelope; retain unfamiliar or mixed evidence verbatim."""
    if not excerpt.startswith(_REJECTED+'\n') or excerpt.count(_REJECTED)!=1:
        return []
    readings=list(_READING.finditer(excerpt))
    if not readings or 'Непроверенные ссылки' in excerpt or excerpt.count('Сохранённое чтение [')!=len(readings):
        return []
    head=excerpt[:readings[0].start()]
    value=re.search(r'^Предложенное исходное значение: (.+?)\nЕдиница: ([^\n]+)$',head,re.M|re.S)
    if not value: return []
    unit=value[2] if value[2]!='не указано' else ''
    reason='Предложение отклонено; не использовать как подтверждённый факт.'
    if 'Причина/комментарий проверки: target_line_voltage_role_unproven\n' in head:
        reason='Из цитат не следует, что напряжение относится именно к проектной линии.'
    rows=[[addr,chunk,reason,source] for chunk in _parts('Гипотеза модели: '+value[1]+' '+unit)]
    for i,m in enumerate(readings):
        quote=excerpt[m.end():readings[i+1].start() if i+1<len(readings) else len(excerpt)]
        rows.extend([addr,chunk,'Исходное чтение; само по себе не подтверждает гипотезу.',
                     'Страница PDF: '+m[1]] for chunk in _parts(quote))
    return rows


def project_display(writes, note_rows, materials):
    """Only change presentation; originals remain associated with the exact cell."""
    display, archive = [], []
    for w in writes:
        raw = w['value']; addr = w['sheet']+'!'+w['cell']; preview = None
        if w['field_key']=='review.notes' and isinstance(raw, str) and raw.startswith('Стр. '):
            first = len(note_rows)+1
            for block in re.split(r'\n\n(?=Стр\. \d)', raw):
                m = _PACKED.fullmatch(block.strip())
                if m:
                    page, reasons, excerpt, _ = m.groups()
                    if excerpt.strip().casefold() in _HEADER and not any(k in reasons.casefold() for k in ('противореч','конфликт','отклон','сверк')):
                        continue
                    source = 'Страница PDF: '+page
                    reason = ' '.join(x.strip('• ') for x in reasons.splitlines())
                else:
                    source,reason,excerpt = '', 'Исходная запись; отдельно не подтверждена.',block
                # Every continuation remains explicitly unconfirmed, including model text.
                proposal=_proposal_rows(excerpt,addr,source) if m else []
                if proposal:
                    note_rows.extend(proposal)
                    continue
                reason = reason or 'Сведение не подтверждено.'
                for chunk in _parts(excerpt):
                    note_rows.append([addr,chunk,reason,source])
            last=len(note_rows)
            preview=(f'См. «Примечания и источники», строки {first}–{last}.' if last>=first
                     else 'Только заголовки таблицы; отдельной характеристики нет.')
        elif w['field_key']=='review.notes' and isinstance(raw,str) and len(raw)>500:
            reviewed=re.fullmatch(r'Сверка источника · стр\. PDF ([\d, ]+)\n(.+?)\nИсточники: ([^\n]+)',raw,re.S)
            if reviewed:
                first=len(note_rows)+1
                for chunk in _parts(reviewed[2]):
                    note_rows.append([addr,chunk,'Комментарий сверки источника.', 'Страницы PDF: '+reviewed[1]])
                preview=f'См. «Примечания и источники», строки {first}–{len(note_rows)}.'
        elif w['field_key']=='support.other_materials':
            related=[i for i,row in enumerate(materials[1:],2) if row[-1]==addr]
            if related:
                preview='См. лист «Материалы», строки '+', '.join(map(str,related))+'.'
        if preview is None:
            display.append(w)
        else:
            archive.append(w)
            display.append({**w,'value':preview,'display_representation':'appendix_reference'})
    return display,archive
