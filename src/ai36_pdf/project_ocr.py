"""Local OCR adapter for full project runs (no downloads or provider calls)."""
import os
import subprocess

from .ocr_refinement import parse_tesseract_tsv


class ProjectTesseract:
    config = {'languages': 'rus+eng', 'psm': 11, 'adapter_revision': 1}

    def recognize(self, image_path, *, page, config):
        result = subprocess.run(
            ['tesseract', str(image_path), 'stdout', '-l', config['languages'],
             '--psm', str(config['psm']), 'tsv'],
            env={**os.environ, 'OMP_THREAD_LIMIT': '2'},
            capture_output=True, text=True, check=True, timeout=75,
        )
        return parse_tesseract_tsv(result.stdout)


def recognize_tiles(page, number, directory, dpi, cap, adapter, config):
    """OCR overlapping clips; emit only each tile's core detections in page pixels."""
    from math import isqrt
    import pymupdf

    side = isqrt(cap) - 2  # PyMuPDF rounds both pixmap bounds to integers.
    if side < 128:
        raise ValueError('OCR raster cap is below minimum tile size')
    halo = min(96, side // 8)
    step = side - 2 * halo
    scale = dpi / 72
    matrix = pymupdf.Matrix(scale, scale)
    bounds = (page.rect * matrix).irect
    if ((bounds.width + step - 1) // step) * ((bounds.height + step - 1) // step) > 256:
        raise ValueError('Page exceeds the OCR tile count limit')
    blocks = []
    for y in range(bounds.y0, bounds.y1, step):
        for x in range(bounds.x0, bounds.x1, step):
            clip = pymupdf.Rect((x-halo)/scale, (y-halo)/scale,
                               (x+step+halo)/scale, (y+step+halo)/scale) & page.rect
            if (clip * matrix).irect.get_area() > cap:
                raise ValueError('OCR tile exceeded raster budget')
            pix = page.get_pixmap(matrix=matrix, clip=clip, alpha=False)
            tile = directory / f'page_{number:04d}_{dpi}dpi_tile_{x}_{y}.png'
            pix.save(tile)
            dx, dy = pix.x, pix.y
            del pix
            for block in adapter.recognize(tile, page=number, config=config):
                x0, y0, x1, y1 = block['bbox_px']
                if x <= dx+(x0+x1)/2 < x+step and y <= dy+(y0+y1)/2 < y+step:
                    blocks.append({**block, 'bbox_px': [x0+dx, y0+dy, x1+dx, y1+dy]})
    return sorted(blocks, key=lambda b: (b['bbox_px'][1], b['bbox_px'][0]))
