from ai36pipe.routes.discover import discover


def test_inflected_construction_is_a_title_not_a_free_text_trigger():
    title = 'Строительства ВЛ 0,4 кВ Л.5 КТП-825'
    header = '\n1.\nОснование для проектирования'
    source = {'accepted': title + header,
              'repeat': 'Строительство ВЛ 0,4 кВ Л.5 КТП-825',
              'other': title.replace('825', '112') + header,
              'historical': 'Отказ от\n' + title.replace('825', '123') + header,
              'wrapped_choice': title.replace('825', '124') + '\nили КТП-125' + header,
              'same_line_choice': title.replace('825', '126') + ' и КТП-127' + header,
              'arbitrary': title.replace('825', '128')}
    routes, _, _ = discover({'document': {'sha256': '3' * 64}},
                            {k: {'text': v} for k, v in source.items()})
    assert [(r['supply'], r['refs']) for r in routes] == [
        ('КТП-825', ['accepted', 'repeat']), ('КТП-112', ['other'])]
    assert all(not r['readings'] for r in routes)
    assert routes[0]['works'] == ['Строительство']
