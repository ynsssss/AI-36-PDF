"""Source-addressed material evidence; never compact or mix block namespaces."""
import math


def _box(value):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value):
        return None
    if value[0] < 0 or value[1] < 0 or value[2] <= value[0] or value[3] <= value[1]:
        return None
    return list(value)


def material_source_spans(page, source):
    """Return original-index keyed spans with validated pixel geometry."""
    if source not in {'ocr', 'native_text'}:
        return {}
    data = page.get(source) or {}
    spans = {}
    for index, block in enumerate(data.get('blocks') or []):
        config = dict(data.get('config') or {})
        config.update(evidence_source=source)
        if source == 'native_text':
            raw = _box(block.get('bbox_pt'))
            dpi = page.get('render', {}).get('dpi')
            if (raw is None or isinstance(dpi, bool) or not isinstance(dpi, (int, float))
                    or not math.isfinite(dpi) or dpi <= 0):
                continue
            box = _box([v * dpi / 72 for v in raw])
            config.update(native_block_index=index, bbox_pt=list(block['bbox_pt']),
                          transform={'from':'pt', 'to':'px', 'scale':dpi / 72, 'dpi':dpi})
            method, engine = 'direct_text', 'PyMuPDF'
        else:
            box = _box(block.get('bbox_px'))
            config.update(ocr_block_index=index, bbox_px=block.get('bbox_px'))
            method, engine = 'ocr', data.get('engine')
        if box is not None:
            spans[index] = {'text':str(block.get('text', '')), 'bbox_px':box,
                            'method':method, 'engine':engine, 'config':config,
                            'score':block.get('score')}
    return spans
