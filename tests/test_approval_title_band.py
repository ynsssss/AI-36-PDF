from ai36_pdf.approval_title import name_band


def form():
    return [('Согласования проектно-рабочей документации на объект',(50,10,250,20)),
            ('Наименование :',(10,45,45,55)),('Шифр ПД:',(10,60,40,70)),
            ('2025/А/123, Реконструкция',(60,35,230,45)),('ВЛ 6 кВ с. Лесное',(61,45,150,55)),
            ('2025/987',(60,60,150,70))]


def test_full_name_but_not_pd_code():
    assert [t for t,_ in name_band(form())] == ['2025/А/123, Реконструкция','ВЛ 6 кВ с. Лесное']


def test_duplicate_label_or_interleaved_column_is_ambiguous():
    assert not name_band(form()+[form()[1]])
    assert not name_band(form()+[('Чужая колонка',(250,35,400,45))])


def test_cannot_consume_truncated_title_or_contract_code_alone():
    assert not name_band(form()+[('Продолжение',(60,53,150,65))])
    assert not name_band([x for x in form() if not x[0].startswith('2025/А/')])
