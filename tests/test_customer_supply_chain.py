from ai36_pdf.project_header import extract_project_header


def test_supply_chain_includes_literal_destination_but_not_next_section():
    source = ('ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ\n'
              'ПС 35 Нижний Услон ВЛ 10 кВ №6 Нижний Услон-Завод '
              'к проектируемой опоре ВЛ 0.4\nкВ Л.2 КТП- 601\n'
              '8.\nПредоставить схему расположения Объекта')
    entry = extract_project_header([{'page': 6, 'text': source}])['project.supply_chain']
    assert entry['value'] == ('ПС 35 Нижний Услон ВЛ 10 кВ №6 Нижний Услон-Завод '
                              'к проектируемой опоре ВЛ 0.4 кВ Л.2 КТП- 601')
    assert entry['raw_value'] in source
    assert 'Предоставить' not in entry['value']


def test_supply_chain_cannot_absorb_a_numbered_section_without_destination():
    source = ('ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ\nПС 35 Нижний Услон\n8.\n'
              'Доставка материалов к проектируемой опоре')
    assert 'project.supply_chain' not in extract_project_header([{'page': 6, 'text': source}])
