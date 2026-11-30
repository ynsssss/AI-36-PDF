"""Source/render/crop verification for explicit plan association records."""
from pathlib import Path
import hashlib
from .source_locator import source_path


def verify_plan_crop(extracted, page, record):
    """Fail closed: byte hashes plus pixel equality, never trust a crop hash alone."""
    from PIL import Image
    try:
        source = Path(source_path(extracted['document']))
        render = Path(page['render']['path'])
        crop = Path(record['crop_path'])
        if hashlib.sha256(source.read_bytes()).hexdigest() != extracted['document']['sha256']:
            return False
        if hashlib.sha256(render.read_bytes()).hexdigest() != record['render_sha256']:
            return False
        if hashlib.sha256(crop.read_bytes()).hexdigest() != record['crop_sha256']:
            return False
        box = record['crop_bbox_px']
        if (len(box) != 4 or any(type(v) is not int for v in box)
                or box[0] < 0 or box[1] < 0 or box[2] <= box[0] or box[3] <= box[1]):
            return False
        with Image.open(render) as image, Image.open(crop) as bounded:
            if box[2] > image.width or box[3] > image.height:
                return False
            expected = image.crop(tuple(box)).convert('RGB')
            actual = bounded.convert('RGB')
            if expected.size != actual.size or expected.tobytes() != actual.tobytes():
                return False
        for evidence in record['evidence']:
            x0,y0,x1,y1 = evidence['bbox_px']
            if not (box[0] <= x0 < x1 <= box[2] and box[1] <= y0 < y1 <= box[3]):
                return False
        return True
    except (KeyError, TypeError, ValueError, OSError):
        return False
