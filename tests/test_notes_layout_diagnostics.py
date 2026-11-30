from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows


def block(text,x,y):
    return {'text':text,'bbox_px':[x,y,x+80,y+10]}


def test_unsupported_table_headers_do_not_disappear():
    extracted={'document':{'sha256':'a'*64},'pages':[{'page':3,'ocr':{'blocks':[
        block('Спецификация',0,0),block('Наименование',80,20),
        block('Нечитаемый заголовок',180,20),block('PA25',80,40),block('2/4,0',180,40)]}}]}
    result=reconstruct_engineering_rows(extracted)
    assert not result['rows']
    issue=next(i for i in result['issues'] if i['code']=='unsupported_table_headers')
    assert issue['page']==3 and 'PA25' in issue['raw_text'] and '2/4,0' in issue['raw_text']
    assert issue['block_indices']==[0,1,2,3,4]


def test_missing_position_header_is_addressed_with_raw_source():
    extracted={'pages':[{'page':2,'ocr':{'blocks':[
        block('Спецификация',0,0),block('Наименование',80,20),block('Кол-во',180,20),
        block('Материал',80,40),block('два?',180,40)]}}]}
    result=reconstruct_engineering_rows(extracted)
    assert any(i['code']=='table_position_header_missing' and 'два?' in i['raw_text'] for i in result['issues'])
