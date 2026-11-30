from copy import deepcopy

from ai36_pdf.project_note_display import project_display


def test_move_only_presentation_keep_rejected_evidence_and_material_owners():
    prefix='Стр. 5\n• '
    raw=prefix+'Размещение не подтверждено.\nИсходное содержание:\nЕд.\nСсылки для проверки: header\n\n'+prefix+'Предложение модели отклонено.\nИсходное содержание:\n'+('труба 1,5 м; ' * 65)+'\nСсылки для проверки: p5:ocr:9'
    ws=[{'sheet':'ВЛ','cell':'AW4','field_key':'review.notes','value':raw,'source_ids':['header','p5:ocr:9']},
        {'sheet':'ВЛ','cell':'AV4','field_key':'support.other_materials','value':'original serialized items'},
        {'sheet':'ВЛ','cell':'AA4','field_key':'line.nominal_voltage_kv','value':10}]
    frozen=deepcopy(ws);notes=[['owner','text','reason','source'], ['existing']];materials=[['header'],['A','ВЛ!AV5'],['B','ВЛ!AV4']]
    out,archive=project_display(ws,notes,materials)
    assert ws==frozen and archive==frozen[:2] and out[2]==ws[2]
    assert out[0]['value']==f'См. «Примечания и источники», строки 3–{len(notes)}.'
    assert out[1]['value']=='См. лист «Материалы», строки 3.'
    assert all(r[0]=='ВЛ!AW4' and r[2]=='Предложение модели отклонено.' and r[3]=='Страница PDF: 5' and len(r[1])<=330 for r in notes[2:])
    assert ' '.join(r[1] for r in notes[2:])==('труба 1,5 м; '*65).strip()


def test_rejected_proposal_is_not_a_source_quote_or_a_confirmed_measurement():
    raw=('Стр. 34, 37\n• Предложение модели отклонено.\nИсходное содержание:\n'
         'Отклонённое предложение (НЕ подтверждённый факт):\nТип объекта предложения: line\n'
         'Поле: line.nominal_voltage_kv\nПредложенное исходное значение: 0,4\nЕдиница: кВ\n'
         'Причина/комментарий проверки: target_line_voltage_role_unproven\n'
         'Сохранённое чтение [p34:ocr:6] (ocr): уч. ВЛ 0,4 кВ\n'
         'Сохранённое чтение [p37:ocr:7] (ocr): Монтажные работы\nСсылки для проверки: p34:ocr:6; p37:ocr:7')
    w={'sheet':'ВЛ','cell':'AW4','field_key':'review.notes','value':raw}; notes=[['header']]
    display,archive=project_display([w],notes,[['header']]); assert archive==[w]
    assert 'Примечания и источники' in display[0]['value']
    visible=' '.join(str(v) for row in notes[1:] for v in row)
    assert all(s not in visible for s in ('target_line_voltage_role_unproven','line.nominal_voltage_kv','p34:ocr:6'))
    assert all(s in visible for s in ('Гипотеза','0,4','кВ','уч. ВЛ 0,4 кВ','Монтажные работы'))
    assert any('Страница PDF: 34' == row[3] and 'уч. ВЛ' in row[1] for row in notes[1:])
    assert any('Страница PDF: 37' == row[3] and 'Монтажные работы' in row[1] for row in notes[1:])
