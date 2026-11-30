from ai36_pdf import project_book as pb


def test_reviewed_line_summary_uses_bound_names_and_types_only():
    def fact(entity, field, value, page, source='reviewed_pdf'):
        return dict(entity_id=entity, field_key=field, normalized_value=value, source_role=source,
                    provenance=[{'page':page}])
    facts=[fact('a','line.kind','ВЛ',2),fact('a','line.name','Ответвление ф.2',2),
           fact('b','line.kind','ВЛ',5),fact('b','line.name','Л.1 КТП-12',5),
           fact('a','line.nominal_voltage_kv',10,3),fact('x','conductor.mark','СИП',9),
           fact('other','line.name','Не включать',1,'pdf_clause')]
    rows=pb.reviewed_line_rows(facts)
    assert rows==[['Участок по сверке с PDF','Ответвление ф.2','ВЛ; 10 кВ. Страницы PDF: 2, 3'],
                  ['Участок по сверке с PDF','Л.1 КТП-12','ВЛ. Страницы PDF: 5']]
    assert pb.reviewed_line_rows([fact('x','line.name','Без подтверждённого вида',3)])==[]
