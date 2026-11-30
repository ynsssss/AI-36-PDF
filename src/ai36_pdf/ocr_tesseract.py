"""Local full-page OCR adapter preserving Tesseract word geometry."""
import subprocess
from PIL import Image
from .ocr_refinement import parse_tesseract_tsv


class TesseractOCRAdapter:
    def recognize(self, image_path, *, page, config):
        languages = config.get('languages', 'rus+eng')
        psm = config.get('psm', 3)
        with Image.open(image_path) as image:
            if image.width > image.height:
                psm = config.get('landscape_psm', psm)
        if languages not in {'rus+eng', 'rus', 'eng'} or type(psm) is not int or psm not in {3, 6, 11, 12}:
            raise ValueError('Unsupported Tesseract OCR configuration')
        result = subprocess.run(['tesseract', str(image_path), 'stdout', '-l', languages,
                                 '--psm', str(psm), 'tsv'],
                                capture_output=True, text=True, check=True, timeout=120)
        return parse_tesseract_tsv(result.stdout)
