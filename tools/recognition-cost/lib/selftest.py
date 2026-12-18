"""纯逻辑自检：不写文件、不连设备。"""

from __future__ import annotations

from pathlib import Path

from . import cost, plot_lines


def run() -> int:
    checks = 0

    assert plot_lines.wh("feature-default-128x720") == (128, 720)
    checks += 1

    assert plot_lines.det_input(1280, 720) == 960 * 544
    assert plot_lines.det_input(960, 540) == 960 * 544
    assert plot_lines.det_input(172, 59) == 192 * 64
    checks += 3

    merged = plot_lines.median_by_x([(1.0, 2.0), (1.0, 4.0), (2.0, 5.0)])
    assert merged == [(1.0, 3.0), (2.0, 5.0)]
    checks += 1

    assert abs(plot_lines.MAX_ROI_AREA - 92.16) < 1e-9
    checks += 1

    assert cost.parse_roi("1280x720") == (1280, 720)
    assert cost.parse_roi("1280*720") == (1280, 720)
    assert cost.parse_roi(" 1280 × 720 ") == (1280, 720)
    checks += 3

    assert cost.resolve_roi("1280x720") == [cost.RoiInput(1280, 720)]
    checks += 1

    assert cost._path_candidates("foo") == [
        Path("foo"), cost.REPO_ROOT / "foo", cost.IMAGE_ROOT / "foo"
    ]
    checks += 1

    assert cost._path_candidates("Base/HelpButton.png")[-1] == cost.IMAGE_ROOT / "Base/HelpButton.png"
    assert cost._path_candidates("images/Base")[-1] == cost.IMAGE_ROOT / "Base"
    checks += 2

    assert cost.resolve_type("TM") == "tm"
    assert cost.resolve_type("tmpl") == "tm"
    assert cost.resolve_type("only_rec") == "onlyrec"
    assert cost.resolve_type("FM") == "feature"
    checks += 4

    assert cost.det_input(1280, 720) == plot_lines.det_input(1280, 720)
    assert cost.det_input(172, 59) == plot_lines.det_input(172, 59)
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
    assert 690 <= feature.ms <= 860
    checks += 1

    nn = cost.estimate("nn", 64, 64)
    assert len(nn) == 2
    checks += 1

    print(f"selftest ok: {checks} checks")
    return 0
