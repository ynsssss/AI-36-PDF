"""Identify named project circuits in source clauses, never from a supply chain alone."""
import hashlib
import re
from decimal import Decimal

from ..evidence.index import evidence_index
from .branches import branch_routes
from .designations import DESIGNATION, LABEL, MARK_OPTIONS, REASON
from .statements import NEGATED_WORK, WRAPPED_NEGATION, next_text, statement_routes

WORK = r'строительство|реконструкция|капитальный\s+ремонт|вынос|переустройство|проектируемая|прокладка'
KIND = r'(?:ВЛ[ЗИ3]?|КЛ)'
V = r'(?:0[,.]4|6|10)'
LINE = re.compile(rf'^\s*(?:[▪•]|\d+[.)])?\s*(?P<work>{WORK})\s+(?:участка\s+)?(?P<kind>{KIND})[ -]*(?P<v>{V})\s*кВ\b', re.I)
ASSIGNMENT_LINE = re.compile(rf'^(?P<work>строительства)\s+(?P<kind>{KIND})[ -]*(?P<v>{V})\s*кВ\b', re.I)
# Full local designation and supplying point, not an ordinal invented by the planner.
IDENT = re.compile(r'^\s*(?P<feeder>(?:л(?:иния)?|ф(?:идер)?)\s*\.?\s*№?\s*\d+(?:/\d+)?)\s+(?P<supply>(?:[КС]?ТП\s*[-№]?\s*\d+(?:/\d+)?|ПС\s+(?:«[^»]+»|[А-ЯЁ][а-яё-]+)))(?=$|[\s,;:*.(])', re.I)
STOP = re.compile(r'\b(?:вариант\w*|альтернатив\w*|демонтаж\w*|существующ\w*|не\s+предусмотр\w*)\b', re.I)
FOREIGN = re.compile(rf'\b(?:{KIND}|КВЛ|ВКЛ)\s*[- ]?\s*{V}\s*кВ', re.I)
NUM = r'([0-9]+(?:[,.]\d+)?)\s*(км|м)\b'
SUPPLY_MENTION = re.compile(r'\b(?:[КС]?ТП|ПС)\b', re.I)
NUMBER_LIST = re.compile(r'^\s*(?:[,/–—-]|\bи\b)\s*(?:№\s*)?\d', re.I)
PARALLEL_LENGTH = re.compile(r'\b(?:нитк\w*|ниток|параллельн\w*|цепях|цепи|цепей)\b', re.I)
MARK = re.compile(r'\b(?:проводом\s+марки|марка\s+провода\s*[:=])\s*(СИП[- ]?\d+[Аа]?\s+\d+\s*[xх×]\s*\d+(?:[,.]\d+)?(?:\s*\+\s*\d+\s*[xх×]\s*\d+(?:[.,]\d+)?)?)(?![\w+])', re.I)
CABLE = re.compile(r'\b(?:кабелем\s+марки|марка\s+кабеля\s*[:=])\s*([А-ЯA-Z][А-Яа-яЁёA-Za-z()0-9-]+\s+\d+[хx×]\d+(?:[,.]\d+)?(?:/\d+)?)\b', re.I)


def evidence_index(doc):
    records = {}
    for pg in doc['pages']:
        for method in ('native_text', 'ocr'):
            for i, b in enumerate((pg.get(method) or {}).get('blocks', [])):
                ref = f'p{pg["page"]}:{method}:{i}'
                records[ref] = {'ref': ref, 'page': pg['page'], 'text': b['text'],
                                'box': b.get('bbox_px', b.get('bbox_pt')), 'method': method}
    return records


def discover(doc, sources=None, *, distinct_sections=False):
    entities, notes, installations = {}, [], []
    sources = evidence_index(doc) if sources is None else sources
    branches = branch_routes(doc['document']['sha256'], sources)
    consumed = {(span['ref'], line) for b in branches for span in b['source_spans']
                for line in range(span['start_line'], span['end_line_exclusive'])}
    statements, statement_notes, statement_lines = statement_routes(
        doc['document']['sha256'], sources, distinct_sections=distinct_sections)
    notes.extend(statement_notes)
    for ref, rec in sources.items():
        lines = rec.get('clause', rec['text']).splitlines()
        # Only attach explicit labelled continuations in the same source block;
        # never scan into another heading, feeder or equipment schedule.
        clauses = []
        for i,line in enumerate(lines):
            if (ref, i) in statement_lines or ('clause' not in rec and (ref,i) in consumed):
                clauses.append('')  # also stop any pending single-line continuation
                continue
            if LINE.match(line):
                after_i, after = next_text(lines, i + 1)
                if WRAPPED_NEGATION.match(after):
                    notes.append({'owner': 'Проект', 'text': '\n'.join(lines[i:after_i+1]),
                                  'reason': NEGATED_WORK, 'refs': [ref]})
                    clauses.append('')
                    continue
            if clauses and LINE.match(clauses[-1]) and re.fullmatch(r'\s*(?:марка (?:кабеля|провода)|длина (?:кабеля|трассы)|протяж[её]нность (?:по трассе|кабеля))\s*[:=]\s*[^:;\n]{1,90}',line,re.I):
                clauses[-1] += '; ' + line.strip()
            else: clauses.append(line)
        for j,raw in enumerate(clauses):
            text = raw.strip()
            if not text:
                continue
            install = re.match(r'^(?:[▪•]|\d+[.)])?\s*(?:установка|монтаж)\s+(?:проектируемой\s+)?([КС]ТП)\b', text, re.I)
            if install:
                installations.append({'kind': install[1].upper(), 'text': text, 'ref': ref})
            m = LINE.match(text)
            work = m['work'] if m else None
            # A genitive construction title is not a stand-alone work statement.
            # Require the form boundary and a single complete named circuit.
            if not m and j == 0 and re.fullmatch(r'1[.)]\s+Основание для проектирования',
                                                  ' '.join(s.strip() for s in clauses[1:3]), re.I):
                title = ASSIGNMENT_LINE.match(text)
                if title and IDENT.fullmatch(text[title.end():]):
                    m, work = title, 'Строительство'
            if not m:
                if re.match(r'^\s*(?:вариант|демонтаж|существующ\w*|питание\s+от|альтернатив\w*)\b',text,re.I) and FOREIGN.search(text):
                    notes.append({'owner':'Проект','text':text,'reason':'Контекст, демонтаж или вариант; не новая проектная линия','refs':[ref]})
                continue
            ident = IDENT.match(text[m.end():]); tail = text[m.end():]
            if not ident and m['work'].casefold()=='проектируемая' and re.match(r'^\s+приняты\s+согласно\b',tail,re.I):
                # This sentence cites a normative reference, not a route proposal.
                continue
            if not tail.strip() and re.fullmatch(r'Наименование\s+Кол\.\s+Ед\.\s*изм\.\s+Примечание',
                                                  ' '.join(clauses[max(0,j-3):j]).strip(),re.I):
                # A work-schedule section heading is not an individual circuit.
                continue
            if ident and ('/' in ident['supply'] or NUMBER_LIST.match(tail[ident.end():]) or SUPPLY_MENTION.search(tail[ident.end():])):
                notes.append({'owner':'Проект','text':text,'reason':'Питающий пункт не определён однозначно: характеристики не присвоены первой из перечисленных линий.','refs':[ref]})
                continue
            scope_tail = LABEL.sub(lambda m: '' if MARK_OPTIONS.fullmatch(m[1].strip()) else m[0], tail) if m['kind'].upper()=='КЛ' else tail
            if not ident or STOP.search(text) or FOREIGN.search(tail) or re.search(r'\b(?:или|либо|вариант)\b', scope_tail, re.I):
                notes.append({'owner':'Проект','text':text,'reason':'Нет однозначной идентичности одного проектного участка в этой строке', 'refs':[ref]}); continue
            v = float(m['v'].replace(',', '.')); category = 'КЛ' if m['kind'].upper()=='КЛ' else 'ВЛ'
            feeder = re.sub(r'[.№\s]', '', ident['feeder'].casefold()); supply = re.sub(r'[№\s-]+','',ident['supply'].casefold())
            key = (category, v, feeder, supply); ident_end = m.end() + ident.end(); name = text[m.start('kind'):ident_end]
            ent = entities.setdefault(key, {'id':'route:'+hashlib.sha256(repr((doc['document']['sha256'],key)).encode()).hexdigest()[:20], 'name':name, 'kind':category, 'voltage':v, 'feeder':ident['feeder'], 'supply':ident['supply'], 'sheet':category+('-0,4кВ' if v==0.4 else '-6-10кВ'), 'works':[], 'refs':[], 'readings':{}})
            if ref not in ent['refs']: ent['refs'].append(ref)
            if work not in ent['works']: ent['works'].append(work)
            def collect(field, value, unit, raw):
                ent['readings'].setdefault(field, []).append({'value':value,'unit':unit,'raw':raw,'refs':[ref]})
            local = text[ident_end:]
            for hit in (LABEL if category=='КЛ' else MARK).finditer(local):
                value = hit[1].strip()
                if category=='КЛ' and not DESIGNATION.fullmatch(value):
                    notes.append({'owner':name,'text':hit[0],'reason':REASON,'refs':[ref]})
                else: collect('cable.mark' if category=='КЛ' else 'conductor.mark',value,None,hit[0])
            for pattern, field in [(r'(?:длина трассы|протяж[её]нность(?:ю)? по трассе)', 'length.route_km' if category=='ВЛ' else 'cable.route_km'), (r'(?:протяж[её]нность(?:ю)? кабеля|длина кабеля)', 'cable.installed_km')]:
                if category!='КЛ' and field.startswith('cable.'): continue
                for hit in re.finditer(pattern+r'\s*[:=–-]?\s*'+NUM,local,re.I):
                    clause = local[local.rfind(';',0,hit.start())+1:].split(';',1)[0]
                    if field=='cable.installed_km' and PARALLEL_LENGTH.search(clause):
                        notes.append({'owner':name,'text':clause.strip(),'reason':'Указаны несколько ниток или цепей. Не установлено, дана длина одной нитки или всего кабеля.','refs':[ref]})
                        continue
                    amount = Decimal(hit[1].replace(',','.'))
                    if amount>0: collect(field,float(amount/(1000 if hit[2].lower()=='м' else 1)),'км',hit[0])
    return list(entities.values()) + branches + statements, notes, installations
