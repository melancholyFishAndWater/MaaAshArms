"""纯逻辑自检：不写文件、不连设备。"""

from __future__ import annotations

from . import plot_lines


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

    print(f"selftest ok: {checks} checks")
    return 0
