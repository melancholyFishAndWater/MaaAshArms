"""纯逻辑自检：不写文件、不连设备、不 import matplotlib。"""

from __future__ import annotations

import json
from pathlib import Path

from . import chart_args, cost, roi_metrics


def _assert_value_error(call, needle: str) -> None:
    """调用必须抛 ValueError，且错误消息包含 needle。"""
    try:
        call()
    except ValueError as exc:
        assert needle in str(exc), f"错误消息缺少 {needle!r}：{exc}"
    else:
        raise AssertionError(f"应抛 ValueError：{call}")


def run() -> int:
    checks = 0

    assert roi_metrics.wh("feature-default-128x720") == (128, 720)
    checks += 1

    assert roi_metrics.det_input(1280, 720) == 960 * 544
    assert roi_metrics.det_input(960, 540) == 960 * 544
    assert roi_metrics.det_input(172, 59) == 192 * 64
    checks += 3

    merged = roi_metrics.median_by_x([(1.0, 2.0), (1.0, 4.0), (2.0, 5.0)])
    assert merged == [(1.0, 3.0), (2.0, 5.0)]
    checks += 1

    assert abs(roi_metrics.MAX_ROI_AREA - 92.16) < 1e-9
    checks += 1

    assert cost.parse_roi("1280x720") == (1280, 720)
    assert cost.parse_roi("1280*720") == (1280, 720)
    assert cost.parse_roi(" 1280 × 720 ") == (1280, 720)
    checks += 3

    assert cost.resolve_roi("1280x720") == [cost.RoiInput(1280, 720)]
    checks += 1

    candidates = cost._path_candidates("foo")
    assert candidates[0] == Path("foo")
    assert candidates[-1] == cost.IMAGE_ROOT / "foo"
    assert len(candidates) == len({p.resolve() for p in candidates})
    checks += 1

    assert cost._path_candidates("Base/HelpButton.png")[-1] == cost.IMAGE_ROOT / "Base/HelpButton.png"
    assert cost._path_candidates("images/Base")[-1] == cost.IMAGE_ROOT / "Base"
    checks += 2

    assert cost.resolve_type("TM") == "tm"
    assert cost.resolve_type("tmpl") == "tm"
    assert cost.resolve_type("only_rec") == "onlyrec"
    assert cost.resolve_type("FM") == "feature"
    assert cost.resolve_type("sift") == "feature"
    assert cost.resolve_type("feature-orb") == "feature-orb"
    assert cost.resolve_type("AKAZE") == "feature-akaze"
    assert cost.resolve_type("NeuralNetworkClassify") == "nn-classify"
    assert cost.resolve_type("NeuralNetworkDetect") == "nn-detect"
    checks += 9

    assert cost.det_input(1280, 720) == roi_metrics.det_input(1280, 720)
    assert cost.det_input(172, 59) == roi_metrics.det_input(172, 59)
    checks += 2

    tm = cost.estimate("tm", 1280, 720)[0]
    assert 100 <= tm.ms <= 120
    checks += 1

    tm_small = cost.estimate("tm", 146, 44)[0]
    assert tm_small.ms == 0.0 and "1 ms" in tm_small.note
    checks += 1

    tm_many = cost.estimate("tm", 512, 512, templates=4)[0]
    assert 130 <= tm_many.ms <= 170
    checks += 1

    ocr = cost.estimate("ocr", 1280, 720, 1)[0]
    assert 1050 <= ocr.ms <= 1200
    checks += 1

    ocr_many = cost.estimate("ocr", 1280, 720, lines=3)[0]
    assert ocr_many.ms > ocr.ms + 35
    checks += 1

    onlyrec = cost.estimate("onlyrec", 1280, 96)[0]
    assert 35 <= onlyrec.ms <= 45
    checks += 1

    color = cost.estimate("color", 1280, 720)[0]
    assert 10 <= color.ms <= 14
    checks += 1

    feature = cost.estimate("feature", 100, 100)[0]
    assert 1500 <= feature.ms <= 1700
    checks += 1

    for kind, detector in (("feature-orb", "ORB"), ("feature-brisk", "BRISK"),
                           ("feature-kaze", "KAZE"), ("feature-akaze", "AKAZE")):
        result = cost.estimate(kind, 100, 100)[0]
        assert result.ms > 0
        assert detector in result.label
    checks += 1

    nn = cost.estimate("nn", 64, 64)
    assert len(nn) == 2
    checks += 1

    # 错误分支：非法 ROI / 未知类型 / 选项只对特定识别类型有效
    _assert_value_error(lambda: cost.parse_roi("not-a-size"), "宽x高")
    _assert_value_error(lambda: cost.parse_roi("1280x0"), "正整数")
    _assert_value_error(lambda: cost.resolve_type("bogus"), "未知识别类型")
    _assert_value_error(lambda: cost.resolve_roi(""), "ROI 不能为空")
    _assert_value_error(lambda: cost.resolve_roi("   "), "ROI 不能为空")
    checks += 5

    _assert_value_error(lambda: cost.validate_options("tm", 2, None), "--lines")
    _assert_value_error(lambda: cost.validate_options("ocr", None, 2), "--templates")
    cost.validate_options("ocr", 2, None)
    cost.validate_options("tm", None, 2)
    checks += 2

    # charts 参数校验：空 --only / 未知组 / 重复组 / 数据目录与快照完整性
    groups = {"lines": "lib.plot_lines", "counts": "lib.plot_counts"}
    assert chart_args.parse_only("lines, counts", groups) == ["lines", "counts"]
    assert chart_args.parse_only("lines,lines,counts", groups) == ["lines", "counts"]
    _assert_value_error(lambda: chart_args.parse_only("", groups), "--only")
    _assert_value_error(lambda: chart_args.parse_only("lines,bogus", groups), "未知图表组")
    checks += 4

    assert set(chart_args.DATA_FILES) == {"lines", "compare", "counts", "color", "feature", "nn"}
    chart_args.check_data_dir(cost.DATA, list(chart_args.DATA_FILES))
    _assert_value_error(
        lambda: chart_args.check_data_dir(Path("no-such-dir-xyz"), ["lines"]), "不存在")
    _assert_value_error(
        lambda: chart_args.check_data_dir(Path(__file__).resolve().parent, ["lines"]), "缺少")
    checks += 4

    # --json 输出对象：字段齐全、ROI 面积正确、可序列化
    payload = cost.estimate_to_dict(tm, source="1280x720")
    assert payload["kind"] == "tm"
    assert payload["roi"] == {"width": 1280, "height": 720, "area_px": 921600,
                              "source": "1280x720"}
    assert isinstance(payload["ms"], float)
    assert json.loads(json.dumps(payload, ensure_ascii=False))["label"] == "TemplateMatch"
    checks += 4

    print(f"selftest ok: {checks} checks")
    return 0
