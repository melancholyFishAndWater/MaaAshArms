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
    """
    快速 ocr 识别

    Args:
        context (Context): 上下文
        jocr (JOCR): JOCR 对象
        image (ndarray): 图片

    Returns:
        Optional[OCRResult]: ocr 识别结果，若识别失败则返回 None
    """
    detail = context.run_recognition_direct(JRecognitionType.OCR, jocr, image)
    if detail is None or not detail.hit:
        log.debug(f"OCR失败")
        return None
    best = detail.best_result
    assert type(best) == OCRResult
    return best
