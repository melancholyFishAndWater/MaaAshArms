"""
快速识别模块

目前只有 ocr
"""

from typing import Optional
from maa.context import Context, JRecognitionType, OCRResult
from maa.pipeline import JOCR
from numpy import ndarray

from agentlog import log


def ocr(context: Context, jocr: JOCR, image: ndarray) -> Optional[OCRResult]:
    # ocr识别
    detail = context.run_recognition_direct(JRecognitionType.OCR, jocr, image)
    if detail is None or not detail.hit:
        log.debug(f"OCR失败")
        return None
    best = detail.best_result
    assert type(best) == OCRResult
    return best
