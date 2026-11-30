"""Conservative whole-field cable designation, not a product catalogue lookup."""
import re

DIM = r'\d+[хx×]\d+(?:[,.]\d+)?(?:/\d+)?'
FAMILY = r'[А-ЯЁA-Z][А-Яа-яЁёA-Za-z0-9()-]+'
DESIGNATION = re.compile(rf'{FAMILY}\s+{DIM}')
LABEL = re.compile(r'\b(?:кабелем\s+марки\s+|марка\s+кабеля\s*[:=]\s*)([^;\n]*)', re.I)
# Only remove mark alternatives from the *route alternative* detector when the
# entire labelled value is a list of conductor dimensions, not another route.
_OPTION = rf'(?:или|либо)\s+(?:{FAMILY}\s+)?{DIM}'
MARK_OPTIONS = re.compile(
    rf'{FAMILY}\s+{DIM}(?:\s+(?:{_OPTION}|\(\s*{_OPTION}\s*\)))+'
    r'(?:,\s*\d+\s+(?:нитки|ниток|шт\.?))?')
REASON = 'Не установлена одна марка кабеля; исходное обозначение оставлено без выбора варианта.'
