"""Source-local installation positions, distinct from cabinet model marks."""
import re

_POSITION = re.compile(
    r'(?<![\w-])ВЩУ[ \t]+поз(?:иция)?\.?[ \t]*№?[ \t]*'
    r'(?P<position>[A-ZА-ЯЁ0-9]+(?:[-/][A-ZА-ЯЁ0-9]+)*)(?![\w/-])', re.I)
_BOUNDARY = re.compile(r'[;\n§]|(?<!\d)\.(?=\s|$)|\.(?=\s+[А-ЯЁA-Z])')
_PIECES = re.compile(r'\s*[:—–-]\s*([1-9][0-9]*)\s+шт\.?(?:\s|$)', re.I)

_STATION = r'(?:[СК]?ТП|(?:трансформаторн\w+\s+)?подстанци\w+)\b'
_STATION_SUBJECT = re.compile(
    rf'^\s*(?:\d+[.)]?\s+)?(?:(?:установка|монтаж|комплектация|в составе)\s+)?'
    rf'(?:проектируем\w+\s+)?{_STATION}', re.I)


def station_as_line_equipment(label, raw, cited_texts):
    """Reject an explicit station subject, not a station mentioned as a line endpoint."""
    if any(_STATION_SUBJECT.match(text) for text in (label, raw)):
        return True
    # Check the clause containing the quoted reading: a separate apparatus
    # operation in the same PDF block is not part of the station's contents.
    for text in cited_texts:
        for clause in re.split(r';|\.\s+(?=[А-ЯЁA-Z])', text):
            if raw in clause and _STATION_SUBJECT.match(clause):
                return True
    return False


def installation_positions(text):
    """Explicit cabinet position labels in a literal, without script folding."""
    return {match['position'].upper() for match in _POSITION.finditer(text)}


def positioned_cabinet_anchor(item, records, support_number):
    """Use only a position proved by the field's literal source clause.

    A shared block and mounting support do not identify a particular cabinet.
    For a bare count require its own scalar piece expression, not another
    number in the position, a catalogue designation or a neighboring sentence.
    """
    refs = item['evidence_refs']
    if not any(installation_positions(records[ref]['text']) for ref in refs):
        return None
    declared = installation_positions(item['entity_label'])
    raw = ' '.join(str(item['raw_value']).split()).casefold()
    is_count = item['field_key'] == 'equipment.quantity'
    owners = set()
    for ref in refs:
        text = records[ref]['text']
        matches = list(_POSITION.finditer(text))
        supported = set()
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            tail = text[match.end():end]
            position = match['position'].upper()
            if is_count:
                count = _PIECES.match(tail)
                if count and count[1] == str(item['normalized_value']):
                    supported.add(position)
            else:
                clause = ' '.join((match[0] + _BOUNDARY.split(tail, maxsplit=1)[0]).split()).casefold()
                if re.search(r'(?<![\w/-])' + re.escape(raw) + r'(?![\w/-])', clause):
                    supported.add(position)
        if len(supported) != 1:
            raise ValueError('equipment_identity_ambiguous' if supported else 'equipment_identity_unproven')
        owners.update(supported)
    if len(owners) != 1 or (declared and declared != owners):
        raise ValueError('equipment_identity_conflict')
    return ('installation_position', next(iter(owners)), None if support_number else tuple(sorted(refs)))
