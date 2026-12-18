"""
快速识别模块

目前只有 ocr
"""

from typing import Optional
from maa.context import Context, JRecognitionType, OCRResult, TemplateMatchResult
from maa.pipeline import JOCR, JTemplateMatch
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
        Optional[OCRResult]: 最佳识别结果，若识别失败则返回 None
    """
    detail = context.run_recognition_direct(JRecognitionType.OCR, jocr, image)
    if detail is None or not detail.hit:
        log.debug(f"OCR失败")
        return None
    best = detail.best_result
    assert type(best) == OCRResult
    return best


def template(
    context: Context, jtm: JTemplateMatch, image: ndarray
) -> Optional[TemplateMatchResult]:
    """
    快速模板匹配识别

    Args:
        context (Context): 上下文
        jtm (JTemplateMatch): JTemplateMatch 对象
        image (ndarray): 图片

    Returns:
        Optional[TemplateMatchResult]: 最佳识别结果，若识别失败则返回 None
    """
    detail = context.run_recognition_direct(JRecognitionType.TemplateMatch, jtm, image)
    if detail is None or not detail.hit:
        log.debug(f"模板匹配失败")
        return None
    best = detail.best_result
    assert type(best) == TemplateMatchResult
    return best
