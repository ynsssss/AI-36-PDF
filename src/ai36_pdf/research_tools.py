"""Bounded source-only PDF research tools."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from copy import deepcopy
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw
from ai36_pdf.pdf_extract import _native_blocks, _has_native_body_text
from ai36_pdf.ocr_tesseract import TesseractOCRAdapter


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _atomic_write_bytes(directory, path, payload):
    """All-or-nothing durable write: payload fsync, atomic rename, directory fsync."""
    with tempfile.NamedTemporaryFile(mode='wb', dir=directory, prefix='.observation-', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _checked_region(region):
    if (not isinstance(region,list) or len(region)!=4
            or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1 for v in region)
            or region[2]<=region[0] or region[3]<=region[1]):
        raise ValueError('Invalid normalized crop')
    return region


def _verified_image_identity(observation):
    """Deterministic ValueError, never KeyError/OSError, for stale or partial image seeds."""
    if 'image_path' not in observation or 'image_sha256' not in observation:
        raise ValueError('Seeded image observation lacks image identity')
    try:
        stored = digest(Path(observation['image_path']))
    except OSError as error:
        raise ValueError('Stored image file is missing or unreadable') from error
    if stored != observation['image_sha256']:
        raise ValueError('Stored image bytes changed')


def _verified_local_crop_identity(observation):
    """Deterministic ValueError, never KeyError/OSError, for removed or swapped OCR crops."""
    if 'local_image_path' not in observation or 'local_image_sha256' not in observation:
        raise ValueError('Seeded OCR observation lacks local crop identity')
    try:
        stored = digest(Path(observation['local_image_path']))
    except OSError as error:
        raise ValueError('Stored local crop is missing or unreadable') from error
    if stored != observation['local_image_sha256']:
        raise ValueError('Stored local crop bytes changed')


# Bounded saved observations. Text/map are the only unbounded result kinds left:
# every axis below is truncated explicitly with saved/total metadata so coordinates
# (block bbox_pt, kept page numbers, full page_count) and honest evidence survive,
# while an irreducibly oversized payload is refused whole, never saved partially.
TEXT_CHAR_LIMIT = 16000
BLOCK_LIMIT = 400
MAP_PAGE_LIMIT = 200
MAP_TOC_LIMIT = 200
SAVED_JSON_LIMIT = 262144


def _bounded_text_result(result):
    if len(result['text']) > TEXT_CHAR_LIMIT:
        result.update(text=result['text'][:TEXT_CHAR_LIMIT], text_truncated=True,
                      text_chars_saved=TEXT_CHAR_LIMIT, text_chars_total=len(result['text']))
    if len(result['blocks']) > BLOCK_LIMIT:
        result.update(blocks=result['blocks'][:BLOCK_LIMIT], blocks_truncated=True,
                      blocks_saved=BLOCK_LIMIT, blocks_total=len(result['blocks']))
    return result


def _bounded_map_result(result):
    if len(result['toc']) > MAP_TOC_LIMIT:
        result.update(toc=result['toc'][:MAP_TOC_LIMIT], toc_truncated=True,
                      toc_saved=MAP_TOC_LIMIT, toc_total=len(result['toc']))
    if result['page_count'] > len(result['pages']):
        result.update(pages=result['pages'][:MAP_PAGE_LIMIT], pages_truncated=True,
                      pages_saved=MAP_PAGE_LIMIT, pages_total=result['page_count'])
    return result


class Reader:
    """Only registered PDF identities; model actions never contain file paths."""
    def __init__(self, documents, output, *, ocr=None):
        self.documents = {name: Path(path).resolve() for name, path in documents.items()}
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=False)
        self.serial = 0
        self.observations = []
        self.image_count = 0
        self.ocr = ocr or TesseractOCRAdapter()

    def execute(self, action):
        if not isinstance(action, dict):
            raise ValueError('Action must be an object')
        tool = action.get('tool')
        fields = {'text': {'tool', 'document', 'page'},
                  'vectors': {'tool', 'document', 'page', 'region'},
                  'image': {'tool', 'document', 'page', 'region'},
                  'ocr': {'tool', 'document', 'page', 'region'},
                  'map': {'tool', 'document'},
                  'search_readings': {'tool', 'document', 'query'},
                  'recall': {'tool', 'document', 'observation_id'},
                  'zoom': {'tool','document','observation_id','region'},
                  'search': {'tool', 'document', 'query'},
                  'overview': {'tool', 'document', 'start'}}
        if not isinstance(tool, str) or tool not in fields or set(action) - fields[tool]:
            raise ValueError('Unknown action or fields')
        name = action.get('document')
        if not isinstance(name, str) or name not in self.documents:
            raise ValueError('Unregistered document')
        path = self.documents[name]
        reference={}
        with pymupdf.open(path) as document:
            source = {'document': name, 'document_sha256': digest(path)}
            if tool=='zoom':
                matches=[o for o in self.observations if o['observation_id']==action.get('observation_id')
                         and o['source']['document']==name and o['tool']=='image']
                if len(matches)!=1: raise ValueError('Unknown original image')
                original=matches[0]
                if original['source']['document_sha256']!=source['document_sha256']:
                    raise ValueError('Stored image PDF changed')
                _verified_image_identity(original)
                if 'region_normalized' not in original['source'] or 'page' not in original['source']:
                    raise ValueError('Seeded image observation lacks reference geometry')
                local=_checked_region(action.get('region'))
                base=_checked_region(original['source']['region_normalized'])
                absolute=[base[0]+local[0]*(base[2]-base[0]),base[1]+local[1]*(base[3]-base[1]),
                          base[0]+local[2]*(base[2]-base[0]),base[1]+local[3]*(base[3]-base[1])]
                reference={'reference_observation_id':original['observation_id'],
                           'region_on_reference':deepcopy(local)}
                action={'tool':'image','document':name,'page':original['source']['page'],'region':absolute}
                tool='image'
            if tool=='recall':
                identity=action.get('observation_id')
                matches=[o for o in self.observations if o['observation_id']==identity
                         and o['source']['document']==name and o['tool'] in {'text','ocr','image'}]
                if len(matches)!=1: raise ValueError('Unknown original reading')
                original=matches[0]
                if original['source']['document_sha256']!=source['document_sha256']:
                    raise ValueError('Stored reading PDF changed')
                if original['tool']=='image':
                    _verified_image_identity(original)
                elif original['tool']=='ocr':
                    _verified_local_crop_identity(original)
                allowed={'text','blocks','coordinate_namespace','has_native_body_text',
                         'text_truncated','text_chars_saved','text_chars_total',
                         'blocks_truncated','blocks_saved','blocks_total'}
                if original['tool']=='image':
                    allowed|={'image_path','image_sha256','dimensions'}
                elif original['tool']=='ocr':
                    allowed|={'local_image_path','local_image_sha256'}
                result=deepcopy({k:v for k,v in original.items() if k in allowed})
                result.update(recalled_from=identity,origin_tool=original['tool'],
                              scope='cached original text/OCR/image; not independent corroboration')
                return self._record(result,tool,deepcopy(original['source']))
            if tool in {'map', 'search', 'search_readings', 'overview'}:
                return self._document_action(action, document, source)
            number = action.get('page')
            if type(number) is not int or not 1 <= number <= len(document):
                raise ValueError('Page outside PDF')
            page = document[number - 1]
            source = {'document': name, 'document_sha256': digest(path), 'page': number,**reference}
            if tool == 'vectors':
                region = _checked_region(action.get('region'))
                rect = pymupdf.Rect(region[0]*page.rect.width, region[1]*page.rect.height,
                                    region[2]*page.rect.width, region[3]*page.rect.height)
                paths = []
                matched = 0
                for drawing in page.get_drawings():
                    lines = []
                    for item in drawing['items']:
                        if item[0] != 'l':
                            continue
                        a, b = (pt * page.rotation_matrix for pt in item[1:])
                        if rect.contains(a) and rect.contains(b) and (a-b).norm() >= 8:
                            lines.append([list(a), list(b)])
                    if lines:
                        matched += len(lines)
                        paths.append({'seqno': drawing['seqno'], 'lines': lines})
                paths.sort(key=lambda p: (-max(math.dist(*line) for line in p['lines']), p['seqno']))
                remaining = 64
                selected = []
                for entry in paths:
                    if not remaining:
                        break
                    selected.append({**entry, 'lines': entry['lines'][:remaining]})
                    remaining -= len(selected[-1]['lines'])
                source.update(region_normalized=region, bbox_pt=list(rect))
                result = {'paths': selected, 'matched_segments': matched, 'truncated': matched > 64,
                          'scope': 'PDF points in visible page space; straight segments >=8 pt with both endpoints inside region; geometry only'}
            elif tool == 'text':
                result = _bounded_text_result({'text': page.get_text(), 'blocks': _native_blocks(page),
                          'has_native_body_text': _has_native_body_text(page)})
            else:
                region = _checked_region(action.get('region', [0, 0, 1, 1]))
                rect = pymupdf.Rect(region[0]*page.rect.width, region[1]*page.rect.height,
                                    region[2]*page.rect.width, region[3]*page.rect.height)
                scale = min(200/72, 2047/max(rect.width, rect.height)) if tool == 'image' else 200/72
                if rect.width * rect.height * scale**2 > 20_000_000:
                    raise ValueError('Region exceeds local pixel limit')
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=rect)
                image = self.output / f'image_{self.serial+1:03d}.png'
                image.write_bytes(pix.tobytes('png'))
                source.update(region_normalized=region, bbox_pt=list(rect), render_scale=scale,
                              effective_dpi=scale*72)
                result = {'image_path': str(image.resolve()), 'image_sha256': digest(image),
                          'dimensions': [pix.width, pix.height]}
                if tool == 'ocr':
                    result = {'blocks': list(self.ocr.recognize(image, page=number,
                              config={'languages': 'rus+eng', 'psm': 3})),
                              'coordinate_namespace': 'crop_local_pixels',
                              'local_image_path': str(image.resolve()),
                              'local_image_sha256': digest(image)}
                    result['text'] = '\n'.join(block['text'] for block in result['blocks'])
                else:
                    self.image_count += 1
        return self._record(result, tool, source)

    def _record(self, result, tool, source):
        serial = self.serial + 1
        result.update(observation_id=f'observation:{serial}', tool=tool, source=source)
        payload = json.dumps(result, ensure_ascii=False, indent=2).encode('utf-8')
        if (tool in {'text', 'map'} or result.get('origin_tool') == 'text') and len(payload) > SAVED_JSON_LIMIT:
            raise ValueError('Observation exceeds saved size limit')
        _atomic_write_bytes(self.output, self.output / f'observation_{serial:03d}.json', payload)
        self.serial = serial
        self.observations.append(result)
        return result

    def _document_action(self, action, document, source):
        tool = action['tool']
        if tool == 'map':
            result = _bounded_map_result({'page_count': len(document), 'toc': document.get_toc(),
                      'pages': [{'page': i+1, 'native_chars': len(p.get_text()),
                                 'body_text': _has_native_body_text(p),
                                 'preview': p.get_text()[:300], 'size_pt': list(p.rect)}
                                for i, p in enumerate(document.pages(stop=min(len(document), MAP_PAGE_LIMIT)))]})
        elif tool == 'search_readings':
            query=action.get('query')
            if not isinstance(query,str) or not 1<=len(query)<=100:
                raise ValueError('Invalid reading search query')
            hits=[]
            for observation in self.observations:
                if observation['tool'] not in {'text','ocr'} or observation['source']['document']!=source['document']:
                    continue
                if observation['source']['document_sha256']!=source['document_sha256']:
                    raise ValueError('Stored reading PDF changed')
                text=observation.get('text','')
                offset=text.casefold().find(query.casefold())
                if offset>=0:
                    hits.append({'observation_id':observation['observation_id'],
                                 'page':observation['source']['page'],'tool':observation['tool'],
                                 'text':text[max(0,offset-150):offset+600]})
            result={'query':query,'hits':hits[:30],'truncated':len(hits)>30,
                    'scope':'saved native/OCR readings only; not unread pages or independent corroboration'}
        elif tool == 'search':
            query = action.get('query')
            if not isinstance(query, str) or not 1 <= len(query) <= 100:
                raise ValueError('Invalid search query')
            hits = []
            pages_total = len(document)
            pages_scanned = min(pages_total, MAP_PAGE_LIMIT)
            for i, p in enumerate(document.pages(stop=pages_scanned)):
                text = p.get_text()
                offset = text.casefold().find(query.casefold())
                if offset >= 0:
                    hits.append({'page': i+1, 'text': text[max(0,offset-150):offset+600]})
            result = {'query': query, 'hits': hits[:30],
                      'pages_scanned': pages_scanned, 'pages_total': pages_total,
                      'truncated': len(hits)>30 or pages_scanned < pages_total,
                      'scope': 'native text only; no claim about unread pages or scans'}
        else:
            start = action.get('start')
            if type(start) is not int or not 1 <= start <= len(document):
                raise ValueError('Overview start outside PDF')
            pages = list(range(start, min(start+12, len(document)+1)))
            sheet = Image.new('RGB', (1400, 1320), 'white')
            draw = ImageDraw.Draw(sheet)
            for index, n in enumerate(pages):
                p = document[n-1]
                scale = min(340/p.rect.width, 410/p.rect.height)
                pix = p.get_pixmap(matrix=pymupdf.Matrix(scale,scale), alpha=False)
                thumb = Image.frombytes('RGB', (pix.width,pix.height), pix.samples)
                x, y = (index % 4)*350, (index//4)*440
                sheet.paste(thumb,(x,y+25))
                draw.text((x+5,y+5), f'PDF page {n}',fill='black')
            image = self.output/f'overview_{self.serial+1:03d}.png'
            sheet.save(image)
            self.image_count += 1
            result = {'pages':pages, 'image_path': str(image.resolve()),
                      'image_sha256': digest(image),'dimensions':list(sheet.size),
                      'scope':'thumbnail overview, not detailed reading'}
        return self._record(result, tool, source)
