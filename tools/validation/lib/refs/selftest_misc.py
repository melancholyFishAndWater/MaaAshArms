"""--self-test 的后半段用例：A17–A30、A23 临时文件、B7、C6/C7、A2 解析失败守卫。
接收前半段的 checks 列表原地追加；临时目录用完自删。
"""

from __future__ import annotations

import re
from pathlib import Path

from .model import Ctx, Node, Option, Reg
from .rules_misc import (
    check_agent, check_agent_templates, check_custom_params, check_images,
    check_option_shape,
    collect_template_refs,
    dynamic_image_patterns,
    runtime_templates_in_source, template_calls_in_source,
)
from .rules_pipeline_a import (
    _is_inverse_guard,
    check_a17_guard_in_next,
    check_a2_custom,
    check_a4_shadowed,
)
from .rules_pipeline_b import (
    check_a19_desc_markers,
    check_a20_jp_self_loop,
    check_a21_self_loop_max_hit,
    check_a22_error_next_first,
    check_a23_section_comment,
    check_a25_ensure_banned,
    check_a26_single_consumer_probe,
    check_a27_click_ok,
    check_a28_next_list_cap,
    check_a29_and_box_index,
    check_a30_and_inline_sub,
    check_a31_unreferenced_node,
    check_a33_confirm_template,
)
from .selftest_pipeline import synth_ctx

def _checks_rest(checks: list[tuple]) -> None:
    confirm = {"recognition": "TemplateMatch", "template": "Base/Confirm.png", "method": 10001, "roi": [10, 20, 100, 50]}
    confirm_ctx = synth_ctx({
        "GoodConfirm": confirm,
        "NestedConfirm": {"recognition": {"type": "TemplateMatch", "param": {k: v for k, v in confirm.items() if k != "recognition"}}},
        "WrappedConfirm": {"recognition": "And", "all_of": ["GoodConfirm", "LogConfirm"], "action": "Click"},
        "InlineConfirm": {"recognition": "And", "all_of": [confirm]},
        "LogConfirm": {"recognition": "Custom"},
        "OtherNode": {"recognition": "OCR"},
        "OcrConfirm": {"recognition": "OCR", "expected": "确认"},
        "NoMethodConfirm": {k: v for k, v in confirm.items() if k != "method"},
        "NoRoiConfirm": {k: v for k, v in confirm.items() if k != "roi"},
        "WrongTemplateConfirm": {**confirm, "template": "Other.png"},
        "BadRoiConfirm": {**confirm, "roi": [0, 0, 0, 50]},
        "InverseConfirm": {**confirm, "inverse": True},
        "OrConfirm": {"recognition": "Or", "any_of": ["GoodConfirm", "OtherNode"]},
        "CycleConfirm": {"recognition": "And", "all_of": ["CycleConfirm"]},
        "CustomClickConfirm": {"recognition": "Custom", "action": "Click"},
    })
    check_a33_confirm_template(confirm_ctx)
    confirm_hits = {f.message.split(" ")[0] for f in confirm_ctx.findings}
    for name in ("GoodConfirm", "NestedConfirm", "WrappedConfirm", "InlineConfirm", "LogConfirm", "OtherNode"):
        checks.append((name not in confirm_hits, f"Confirm 合法配置或非按钮不误报：{name}"))
    for name in ("OcrConfirm", "NoMethodConfirm", "NoRoiConfirm", "WrongTemplateConfirm", "BadRoiConfirm", "InverseConfirm", "OrConfirm", "CycleConfirm", "CustomClickConfirm"):
        checks.append((name in confirm_hits, f"Confirm 不安全配置报错：{name}"))

    param_ctx = synth_ctx({
        "TaskFactory": {},
        "FactoryProbeDaily": {"recognition": "Custom"},
        "ActionCustom": {"action": "Custom", "custom_action_param": {}},
        "BadRecognition": {"recognition": "OCR", "custom_recognition_param": {}},
        "BadAction": {"action": "Click", "custom_action_param": {}},
        "NestedValid": {"recognition": {"type": "Custom", "param": {"custom_recognition_param": {}}}},
    })
    param_ctx.options = {"factory_daily": Option("factory_daily", {"cases": [
        {"name": "No", "pipeline_override": {"TaskFactory": {"custom_recognition_param": {"enable": False}}}},
        {"name": "Yes", "pipeline_override": {"FactoryProbeDaily": {"custom_recognition_param": {"enable": True}}}},
        {"name": "Override", "pipeline_override": {"TaskFactory": {"recognition": "Custom", "custom_recognition_param": {}}}},
        {"name": "NestedOverride", "pipeline_override": {"FactoryProbeDaily": {"recognition": {"param": {"custom_recognition_param": {}}}}}},
    ]}, Path("factory.json"))}
    check_custom_params(param_ctx, pipeline=True, interface=True, tasks=True)
    param_findings = [f for f in param_ctx.findings if f.id in ("A32-custom-param-type", "B9-custom-param-type")]
    checks += [
        (len(param_findings) == 3, "自定义参数仅错误类型报错，覆盖继承及显式 Custom 有效"),
        (any("TaskFactory.custom_recognition_param" in f.message and f.id == "B9-custom-param-type" for f in param_findings), "工厂开关注入错误节点时报警"),
        (any("BadAction.custom_action_param" in f.message for f in param_findings), "自定义动作参数检查 action 而非 recognition"),
    ]

    # A17：守卫探针在 next 里重复（pipeline-structure.md §10）
    """后半段用例：A17–A30、A23 临时文件、B7、C6/C7、A2-parse 守卫，追加到 checks。"""
    guard_ctx = synth_ctx(
        {
            "XProbeHome": {"recognition": "OCR"},
            "XProbeOther": {"recognition": "OCR"},
            "XEnsureDup": {
                "recognition": "And",
                "all_of": ["XProbeHome"],
                "inverse": True,
                "next": ["XProbeHome", "XProbeOther"],
            },
            "XEnsureNoDup": {
                "recognition": "And",
                "all_of": ["XProbeHome"],
                "inverse": True,
                "next": ["XProbeOther"],
            },
        }
    )
    check_a17_guard_in_next(guard_ctx)
    checks += [
        (
            any(
                f.id == "A17-guard-in-next" and "XEnsureDup" in f.message
                for f in guard_ctx.findings
            ),
            "next 里重复守卫探针 → 报 A17（info）",
        ),
        (
            not any("XEnsureNoDup" in f.message for f in guard_ctx.findings),
            "next 里没有守卫探针 → 不报 A17",
        ),
    ]

    # A4：必然命中挡住后面；`*Init` 与带 `max_hit` 的例外（v3.4 / v3.7）
    shadow_ctx = synth_ctx(
        {
            "XPlainShadow": {"action": "Custom"},
            "XDoInit": {"action": "Custom", "max_hit": 1},
            "XMaxShadow": {"action": "Custom", "max_hit": 3},
            "XTarget": {"recognition": "OCR"},
            "XBranchList": {
                "recognition": "OCR",
                "next": ["XPlainShadow", "XTarget"],
            },
            "XBranchInit": {"recognition": "OCR", "next": ["XDoInit", "XTarget"]},
            "XBranchMax": {"recognition": "OCR", "next": ["XMaxShadow", "XTarget"]},
        }
    )
    check_a4_shadowed(shadow_ctx)
    shadow_hits = {
        f.message.split(".")[0]: f.severity for f in shadow_ctx.findings
    }
    checks += [
        (
            shadow_hits.get("XBranchList") == "error",
            "必然命中且没有 max_hit、挡住后面 → 报 A4（error）",
        ),
        (
            "XBranchInit" not in shadow_hits,
            "`*Init` 必然命中 → 不报 A4（v3.4：单次初始化）",
        ),
        (
            "XBranchMax" not in shadow_hits,
            "必然命中但带 max_hit → 不报 A4（v3.7：用尽即让位）",
        ),
    ]

    # A28：推荐最多 7 项，不计 BaseBranchError / BaseErrorNext。
    cap_ctx = synth_ctx(
        {
            "XSeven": {"recognition": "OCR", "next": [f"P{i}" for i in range(1, 8)]},
            "XEight": {"recognition": "OCR", "next": [f"P{i}" for i in range(1, 9)]},
            "XSevenFallback": {
                "recognition": "OCR",
                "next": [*[f"P{i}" for i in range(1, 8)], "BaseErrorNext", "[JumpBack]BaseBranchError"],
            },
            "TaskNine": {"next": [f"P{i}" for i in range(1, 10)]},
        }
    )
    check_a28_next_list_cap(cap_ctx)
    cap_hit = {f.message.split(".")[0] for f in cap_ctx.findings}
    checks += [
        ("XSeven" not in cap_hit, "非入口 7 项 → 不报 A28"),
        ("XEight" in cap_hit, "非入口 8 项 → 报 A28"),
        (
            "XSevenFallback" not in cap_hit,
            "7 项 + BaseErrorNext + BaseBranchError → 不计入、不报 A28",
        ),
        ("TaskNine" not in cap_hit, "任务入口不报 A28（A18 同样跳过入口）"),
        (
            any(
                f.id == "A28-next-list-cap" and f.severity == "warn"
                and "复核阈值 7" in f.message and "数量不等于耗时" in f.message
                and "不要求仅为项数拆分" in f.message
                for f in cap_ctx.findings
            ),
            "A28 保留 warn 与阈值，提示实测成本而非强制拆分",
        ),
    ]

    # A29：And 组合多个子识别要写 box_index（v3.5；v3.6 起只管有 action 的节点）
    box_ctx = synth_ctx(
        {
            "XAndTwo": {
                "recognition": "And",
                "all_of": ["XOcrA", "XOcrB"],
                "action": "Click",
            },
            "XAndTwoBox": {
                "recognition": "And",
                "all_of": ["XOcrA", "XOcrB"],
                "action": "Click",
                "box_index": 1,
            },
            "XAndOne": {
                "recognition": "And",
                "all_of": ["XOcrA"],
                "action": "Click",
            },
            "XAndNoAct": {"recognition": "And", "all_of": ["XOcrA", "XOcrB"]},
            "XOcrA": {"recognition": "OCR"},
            "XOcrB": {"recognition": "OCR"},
        }
    )
    check_a29_and_box_index(box_ctx)
    box_hit = {f.message.split(" ")[0] for f in box_ctx.findings}
    checks += [
        ("XAndTwo" in box_hit, "And 组合 2 个子识别、有 action、没写 box_index → 报 A29"),
        ("XAndTwoBox" not in box_hit, "And 写了 box_index → 不报 A29"),
        ("XAndOne" not in box_hit, "And 只有 1 个子识别 → 不报 A29"),
        ("XAndNoAct" not in box_hit, "And 组合多项但没有 action → 不报 A29（v3.6）"),
    ]

    # A30：多条件 And 的子识别写成内联对象（v3.3）
    sub_ctx = synth_ctx(
        {
            "XAndInline": {
                "recognition": "And",
                "all_of": ["XOcrA", {"recognition": "OCR", "expected": "x"}],
            },
            "XAndNamed": {"recognition": "And", "all_of": ["XOcrA", "XOcrB"]},
            "XAndSingleInline": {
                "recognition": "And",
                "all_of": [{"recognition": "OCR", "expected": "y"}],
            },
            "XOcrA": {"recognition": "OCR"},
            "XOcrB": {"recognition": "OCR"},
        }
    )
    check_a30_and_inline_sub(sub_ctx)
    sub_hit = {f.message.split(" ")[0] for f in sub_ctx.findings}
    checks += [
        ("XAndInline" in sub_hit, "多条件 And 里写内联子识别 → 报 A30"),
        ("XAndNamed" not in sub_hit, "多条件 And 全用命名引用 → 不报 A30"),
        ("XAndSingleInline" not in sub_hit, "单探针包装内联（all_of 一项）→ 不报 A30"),
    ]

    # A19：desc 的方括号标记。左边是四条该报的，右边是三条合规的不该报
    marker_ctx = synth_ctx(
        {
            "XTagUnknown": {"desc": "[ends] 写错的标记"},
            "XTagMax": {"desc": "[max] 限次点击", "action": "Click"},
            "XTagOnce": {"desc": "[once] 每日一次", "max_hit": 2},
            "XTagWork": {"desc": "[Loop] 标在工作节点上", "action": "Click"},
            "XTagEndLoose": {"desc": "[end] 其实还要往下", "next": ["XTagMax"]},
            "XTagMaxOk": {"desc": "[max] 限次点击", "max_hit": 3, "action": "Click"},
            "XTagOnceOk": {"desc": "[once] 每日一次", "max_hit": 1},
            "XTagWorkLoop": {"desc": "[Loop] 工作循环", "next": ["XTagMaxOk"]},
            "XTagEndOk": {"desc": "[end] 收尾", "next": ["BaseTaskStop"]},
            "XTagPlain": {"desc": "没有标记", "action": "Click"},
            "XTagProse": {"desc": "点击[确认]按钮", "action": "Click"},
        }
    )
    check_a19_desc_markers(marker_ctx)
    marker_ids = {f.id for f in marker_ctx.findings}
    checks += [
        ("A19-desc-marker-unknown" in marker_ids, "[ends] 这种自造标记会被拦"),
        (
            any(
                f.id == "A19-desc-marker-mismatch" and "XTagMax" in f.message
                for f in marker_ctx.findings
            ),
            "[max] 没有 max_hit 会被拦",
        ),
        (
            any(
                f.id == "A19-desc-marker-mismatch" and "XTagOnce" in f.message
                for f in marker_ctx.findings
            ),
            "[once] 的 max_hit 不是 1 会被拦",
        ),
        (
            any(
                f.id == "A19-desc-marker-unknown" and "XTagWork" in f.message
                for f in marker_ctx.findings
            ),
            "[Loop] 标在名字不含 Loop 的节点上会被拦",
        ),
        (
            any(
                f.id == "A19-desc-marker-end" and "XTagEndLoose" in f.message
                for f in marker_ctx.findings
            ),
            "[end] 带非终点 next 会被拦",
        ),
        (
            not any(
                f.id.startswith("A19") and tag in f.message
                for f in marker_ctx.findings
                for tag in (
                    "XTagMaxOk",
                    "XTagOnceOk",
                    "XTagEndOk",
                    "XTagPlain",
                    "XTagProse",
                )
            ),
            "合规的标记（含 [end] 收在 BaseTaskStop 上）不报 A19",
        ),
    ]

    # v4.0：自环有限 max_hit，与是否保留 BaseErrorNext 无关。
    loop_ctx = synth_ctx({
        "XJpLoop": {"desc": "[jp] 单步", "next": ["XJpLoop"]},
        "XMissing": {"next": ["XMissing"]},
        "XOld": {"next": ["BaseErrorNext", "XOld"]},
        "XGood": {"max_hit": 10, "next": ["XGood"]},
        "XOldGood": {"max_hit": 2, "next": ["BaseErrorNext", "XOldGood"]},
        "XErrNotFirst": {"next": ["XGood", "BaseErrorNext"]},
        "XJpLeaf": {"desc": "[jp] 单步"},
        **{f"XBad{i}": {"max_hit": value, "next": [f"XBad{i}"]}
           for i, value in enumerate((True, 0, -1, 1.5, "10", 0xFFFFFFFF))},
        "XMaxFinite": {"max_hit": 0xFFFFFFFE, "next": ["XMaxFinite"]},
    })
    check_a20_jp_self_loop(loop_ctx)
    check_a21_self_loop_max_hit(loop_ctx)
    check_a22_error_next_first(loop_ctx)
    ids = {(f.id, f.message.split(".")[0]) for f in loop_ctx.findings}
    checks += [
        (not any(i == "A20-jp-self-loop" for i, _ in ids), "desc 带 jp 的普通自环合法"),
        (all(("A21-self-loop-without-max-hit", n) in ids
             for n in ("XMissing", "XOld", *(f"XBad{i}" for i in range(6)))),
         "缺失或无效有限预算报 A21，旧 BEN 不豁免"),
        (not any(i == "A21-self-loop-without-max-hit" and n in
                 ("XGood", "XOldGood", "XMaxFinite", "XJpLeaf") for i, n in ids),
         "有限自环预算通过，不要求 jp 叶子预算"),
        (("A22-error-next-not-first", "XErrNotFirst") in ids, "保留 BEN 位置检查"),
    ]

    # A20：检查实际 JumpBack 引用，不按 desc 标记否定普通自环。
    jp_ctx = synth_ctx({
        "External": {"next": ["[JumpBack]Plain"]},
        "Plain": {"desc": "[jp] 子流程", "next": ["Plain", "Leaf"]},
        "Leaf": {},
        "Direct": {"next": ["[JumpBack]Direct"]},
        "Root": {"next": ["[JumpBack]Child"]},
        "Child": {"next": ["Grandchild"]},
        "Grandchild": {"next": [{"name": "Root", "jump_back": True}]},
        "Object": {"next": [{"name": "[JumpBack]Object"}]},
        "Disabled": {"next": [{"name": "Disabled", "jump_back": True, "enabled": False}]},
        "ErrorRoot": {"on_error": ["ErrorChild"]},
        "ErrorChild": {"next": ["[JumpBack]ErrorRoot"]},
        "CycleA": {"next": ["CycleB"]},
        "CycleB": {"next": ["CycleA", "Missing"]},
    })
    check_a20_jp_self_loop(jp_ctx)
    jp_roots = {f.message.split(".")[0] for f in jp_ctx.findings}
    checks += [
        (not jp_roots.intersection({"External", "Plain", "Leaf", "Disabled", "CycleA", "CycleB"}),
         "外部 jp 调用、普通自环/多节点环和禁用 jp 不误报"),
        ({"Direct", "Root", "Child", "Object", "ErrorRoot"} <= jp_roots,
         "无 desc 标记的直接/多层 jp 回到自身、对象引用及错误分支均报错"),
        (any("Root -> Child -> Grandchild -> [JumpBack]Root" in f.message
             for f in jp_ctx.findings), "嵌套 jp 报错包含完整路径"),
        (len(jp_ctx.findings) == len(jp_roots), "每个起点只报告一次"),
    ]

    # A25：Ensure 存量节点只报 warn（v3.1 类别停用，节点待删）
    banned_ctx = synth_ctx(
        {
            "XEnsureHome": {"next": ["XProbeHome"]},
            "XProbeHome": {"recognition": "OCR"},
            "XEnterHome": {"action": "Click"},
        }
    )
    check_a25_ensure_banned(banned_ctx)
    checks += [
        (
            any(
                f.id == "A25-ensure-banned"
                and f.severity == "warn"
                and "XEnsureHome" in f.message
                for f in banned_ctx.findings
            ),
            "Ensure 节点报 A25（warn，迁移期不能用 error）",
        ),
        (
            not any(
                "XProbeHome" in f.message or "XEnterHome" in f.message
                for f in banned_ctx.findings
            ),
            "非 Ensure 节点不报 A25",
        ),
    ]

    # _is_inverse_guard：按结构判，不再看 Ensure 名字
    checks += [
        (_is_inverse_guard({"inverse": True}), "顶层 inverse → 取反守卫"),
        (
            _is_inverse_guard({"recognition": {"type": "And", "inverse": True}}),
            "识别配置里带 inverse → 取反守卫",
        ),
        (
            not _is_inverse_guard({"recognition": "And", "all_of": ["Z"]}),
            "没有 inverse 的节点不算取反守卫（不再看 Ensure 名字）",
        ),
    ]

    # A26：只被一处引用的探针（node-naming.md v3.1「单探针内联」）
    probe_ctx = synth_ctx(
        {
            "XProbeWrap": {"recognition": "OCR", "expected": "主页"},
            "XBranchWrap": {
                "recognition": "And",
                "all_of": ["XProbeWrap"],
                "next": ["XClickDo"],
            },
            "XProbeMulti": {"recognition": "OCR"},
            "XClickMultiA": {"action": "Click", "next": ["XProbeMulti"]},
            "XClickMultiB": {"action": "Click", "next": ["XProbeMulti"]},
            "XProbeCustom": {
                "recognition": "Custom",
                "custom_recognition": "XProbeCustomReco",
            },
            "XBranchCustom": {
                "recognition": "And",
                "all_of": ["XProbeCustom"],
                "next": ["XClickDo"],
            },
            "XProbeJump": {"recognition": "OCR"},
            "XClickJump": {"next": ["[JumpBack]XProbeJump"]},
            "XProbeEnsure": {"recognition": "OCR"},
            "XEnsureWrap": {
                "recognition": "And",
                "all_of": ["XProbeEnsure"],
                "next": ["XClickDo"],
            },
            "XProbeRoi": {"recognition": "OCR"},
            "XClickRoi": {
                "action": "Click",
                "roi": "XProbeRoi",
                "next": ["XClickDo"],
            },
            "XProbeExternal": {"recognition": "OCR"},
            "XClickExternal": {"next": ["XProbeExternal"]},
            "XClickDo": {"action": "Click"},
        }
    )
    probe_ctx.interface = {"next": ["XProbeExternal"]}
    check_a26_single_consumer_probe(probe_ctx)
    probe_ids = {(f.id, f.message.split(" ")[0]) for f in probe_ctx.findings}
    checks += [
        (
            ("A26-single-consumer-probe", "XProbeWrap") in probe_ids,
            "只被一处 And all_of 包装引用的探针 → 报 A26（info）",
        ),
        (
            not any(
                name
                in (
                    "XProbeMulti",
                    "XProbeCustom",
                    "XProbeJump",
                    "XProbeEnsure",
                    "XProbeRoi",
                    "XProbeExternal",
                )
                for _id, name in probe_ids
            ),
            "多消费者 / 自定义 / JumpBack / Ensure 引用方 / roi 引用 / 外部引用都不报 A26",
        ),
    ]

    # A27：确认按钮统一 *Confirm、禁 ClickOk（v3.2）
    click_ctx = synth_ctx(
        {
            "XClickOk": {"action": "Click"},
            "XClickConfirm": {"action": "Click"},
        }
    )
    check_a27_click_ok(click_ctx)
    checks += [
        (
            any(
                f.id == "A27-click-ok-banned" and "XClickOk" in f.message
                for f in click_ctx.findings
            ),
            "节点名以 Ok 结尾 → 报 A27（error）",
        ),
        (
            not any("XClickConfirm" in f.message for f in click_ctx.findings),
            "Confirm 结尾的节点不报 A27",
        ),
    ]

    # A23：分节注释下面不许紧跟非通用 Probe（要读文件内容，所以写一个临时文件）
    # 不用 tempfile.TemporaryDirectory：它在建目录后会 chmod 0o700，受限沙箱下报
    # PermissionError（本机实测），而这份自检要在本机跑得通。手工建/删即可。
    tmp_dir = Path(__file__).resolve().parents[4] / "temp" / "selftest-a23"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        section = tmp_dir / "sec.json"
        section.write_text(
            "{\n"
            "    /* -------------------- 探测 -------------------- */\n"
            '    "XProbeTop": {"desc": "[end] 顶在分节开头", "recognition": "OCR"},\n'
            "    /* -------------------- 通用探测 -------------------- */\n"
            '    "XProbeGeneric": {"desc": "[end] 通用探针", "recognition": "OCR"},\n'
            "    /* -------------------- 工作 -------------------- */\n"
            '    "XClickWork": {"desc": "干活", "action": "Click"},\n'
            "    // 纯辅助节点：没有 next，不要求注释\n"
            '    "XHelper": {"desc": "[jp] 补一刀", "action": "Click"},\n'
            "    // 主干节点没注释（下面这个）\n"
            '    "XTrunkNoComment": {"desc": "分支", "recognition": "OCR", "next": ["XClickWork"]},\n'
            '    "XTrunkNoComment2": {"desc": "分支2", "recognition": "OCR", "next": ["XClickWork"]}\n'
            "}\n",
            encoding="utf-8",
        )
        sec_ctx = synth_ctx(
            {
                "XProbeTop": {"desc": "[end] 顶在分节开头", "recognition": "OCR"},
                "XProbeGeneric": {"desc": "[end] 通用探针", "recognition": "OCR"},
                "XClickWork": {"desc": "干活", "action": "Click"},
                "XHelper": {"desc": "[jp] 补一刀", "action": "Click"},
                "XTrunkNoComment": {
                    "desc": "分支",
                    "recognition": "OCR",
                    "next": ["XClickWork"],
                },
                "XTrunkNoComment2": {
                    "desc": "分支2",
                    "recognition": "OCR",
                    "next": ["XClickWork"],
                },
            },
            files=("sec.json",),
        )
        sec_ctx.pipeline_files = [section]
        check_a23_section_comment(sec_ctx)
        sec_msgs = [f.message for f in sec_ctx.findings]
        checks += [
            (
                any("XProbeTop" in m for m in sec_msgs),
                "分节注释下紧跟非通用 Probe 会被拦（A23）",
            ),
            (
                not any("XProbeGeneric" in m for m in sec_msgs),
                "「通用探测」段下面放 Probe 不报 A23",
            ),
            (
                not any("XClickWork" in m for m in sec_msgs),
                "分节注释下面是动作节点不报 A23",
            ),
            (
                any("XTrunkNoComment2" in m for m in sec_msgs),
                "主干节点（有 next）没注释会被拦（A24）",
            ),
            (
                not any("XHelper" in m for m in sec_msgs),
                "纯辅助节点（没有 next）不要求注释，不报 A24",
            ),
            (
                not any("XTrunkNoComment（" in m for m in sec_msgs),
                "注释紧挨着的主干节点不报 A24",
            ),
        ]
    finally:
        section.unlink(missing_ok=True)
        tmp_dir.rmdir()

    for pattern in (".+", "确认", "[0-9]+", "^abc", "abc$", "^abc$"):
        verify_ctx = synth_ctx({})
        data = {"type": "input", "inputs": [{"name": "value", "verify": pattern}]}
        verify_ctx.options = {"input_option": Option("input_option", data, Path("inputs.json"))}
        verify_ctx.interface_file = Path("interface.json")
        verify_ctx.interface = {"option": {"root_input": data}}
        check_option_shape(verify_ctx)
        checks.append((not verify_ctx.findings, f"合法 verify 不因缺少锚点报警：{pattern}"))

    # B7：checkbox 的 default_case 是数组，不应再按标量比较误报
    opt_ok = Ctx(repo_root=Path("."))
    opt_ok.options = {
        "reward": Option(
            "reward",
            {
                "type": "checkbox",
                "default_case": ["siku_reward_switch"],
                "cases": [
                    {"name": "siku_reward_switch", "label": "司库部奖励"},
                    {"name": "shop", "label": "采购中心"},
                ],
            },
            Path("assets/resource/tasks/option/reward.json"),
        )
    }
    check_option_shape(opt_ok)
    checks += [
        (
            not any(
                f.id == "B7-default-case" and "reward" in f.message
                for f in opt_ok.findings
            ),
            "checkbox 的数组 default_case 含 cases[0] → 不报 B7-default-case",
        ),
    ]

    opt_bad = Ctx(repo_root=Path("."))
    opt_bad.options = {
        "reward_bad": Option(
            "reward_bad",
            {
                "type": "checkbox",
                "default_case": ["other"],
                "cases": [{"name": "siku_reward_switch", "label": "司库部奖励"}],
            },
            Path("p.json"),
        )
    }
    check_option_shape(opt_bad)
    checks += [
        (
            any(f.id == "B7-default-case" for f in opt_bad.findings),
            "checkbox 的 default_case 不含 cases[0] → 仍报 B7-default-case",
        ),
    ]

    # C6/C7：agent 里 JTemplateMatch 的模板实参（字面量才查图片；变量 / f-string 只提示）
    agent_src = (
        "class XReco(CustomRecognition):\n"
        "    def analyze(self, context, argv):\n"
        "        context.run_recognition_direct(\n"
        "            JRecognitionType.TemplateMatch,\n"
        '            JTemplateMatch(["Train/ArrowDart.png", "Train/ArrowLocked.png"]),\n'
        "            argv.image,\n"
        "        )\n"
        "        probe = JTemplateMatch(template=[name], roi=(0, 0, 1, 1))\n"
        '        ignored = JOCR(["Train/NotATemplate.png"])\n'
    )
    template_calls = template_calls_in_source(agent_src)
    template_values_list = [values for _s, _e, _o, values in template_calls]
    checks += [
        (len(template_calls) == 2, "agent 模板调用只认 JTemplateMatch"),
        (
            ["Train/ArrowDart.png", "Train/ArrowLocked.png"] in template_values_list,
            "agent 模板字面量逐个取出",
        ),
        ([None] in template_values_list, "agent 模板变量记 None"),
        (
            any(owner == "XReco.analyze" for _s, _e, owner, _v in template_calls),
            "agent 模板归属到方法",
        ),
    ]

    # C6：运行期图片只在同一函数、同一接收对象且注册之后可用。
    runtime_cases = [
        ('context.override_image("temp", image)\ncontext.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)', True, "顺序注册"),
        ('if not context.override_image("temp", image):\n    return True\nfor image in images:\n    context.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)', True, "失败提前返回后循环使用"),
        ('context.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)\ncontext.override_image("temp", image)', False, "注册在后不豁免"),
        ('other.override_image("temp", image)\ncontext.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)', False, "不同对象不豁免"),
        ('if flag:\n    context.override_image("temp", image)\ncontext.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)', False, "单分支注册不泄漏"),
        ('if not context.override_image("temp", image):\n    log.warning("failed")\ncontext.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)', False, "失败分支未退出不豁免"),
        ('def nested():\n    context.override_image("temp", image)\ncontext.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)', False, "嵌套函数不泄漏"),
        ('context.override_image("temp", image)\ncontext.run_recognition_direct(kind, other.run_recognition_direct(kind, JTemplateMatch(["temp"]), image), image)', False, "嵌套其他对象调用不豁免"),
        ('context.override_image("temp", image)\ncontext.run_recognition_direct(kind, JTemplateMatch(["temp"]), image); other.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)', False, "同行多个调用保守不豁免"),
        ('context.override_image("temp", image)\ncontext = other\ncontext.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)', False, "接收对象重绑定后失效"),
        ('context.override_image("other", image)\ncontext.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)', False, "其他名称不豁免"),
    ]
    for body, expected, label in runtime_cases:
        source = "def run(context, image):\n" + "\n".join("    " + line for line in body.splitlines())
        calls = template_calls_in_source(source)
        available = runtime_templates_in_source(source)
        checks.append((any("temp" in available.get(line, set()) for line, _e, _o, _v in calls) == expected,
                       f"运行期模板：{label}"))
    loop_source = ('def run(context, images):\n'
                   '    for image in images:\n'
                   '        if not context.override_image("temp", image):\n'
                   '            continue\n'
                   '        context.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)\n'
                   '    context.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)\n')
    loop_calls = template_calls_in_source(loop_source)
    loop_available = runtime_templates_in_source(loop_source)
    checks += [
        ("temp" in loop_available.get(loop_calls[0][0], set()), "运行期模板：循环内 continue 保护"),
        ("temp" not in loop_available.get(loop_calls[1][0], set()), "运行期模板：循环注册不泄漏到循环外"),
    ]
    separate = ('def register(context):\n    context.override_image("temp", image)\n'
                'def run(context):\n    context.run_recognition_direct(kind, JTemplateMatch(["temp"]), image)\n')
    checks.append((not any(runtime_templates_in_source(separate).values()), "运行期模板：跨函数不豁免"))

    template_dir = Path(__file__).resolve().parents[4] / "temp" / "selftest-runtime-template"
    template_dir.mkdir(parents=True, exist_ok=True)
    template_file = template_dir / "runtime_agent.py"
    try:
        template_file.write_text(
            'def run(context, image, dynamic):\n'
            '    if not context.override_image("runtime.png", image):\n'
            '        return True\n'
            '    context.run_recognition_direct(kind, JTemplateMatch(["runtime.png", "missing.png", dynamic]), image)\n',
            encoding="utf-8",
        )
        template_ctx = Ctx(repo_root=template_dir)
        template_ctx.agent_files = [template_file]
        template_ctx.image_roots = [template_dir]
        check_agent_templates(template_ctx)
        errors = [f for f in template_ctx.findings if f.id == "C6-agent-template-missing"]
        checks += [
            (len(errors) == 1 and "missing.png" in errors[0].message, "运行期模板：C6仍报告普通磁盘缺图"),
            (any(f.id == "C7-agent-template-dynamic" for f in template_ctx.findings), "运行期模板：混合变量保留C7"),
            (not any(value == "runtime.png" for _p, _o, value, _l, _c in collect_template_refs(template_ctx)),
             "运行期模板：注册名和消费名均不计磁盘引用"),
        ]
    finally:
        template_file.unlink(missing_ok=True)
        template_dir.rmdir()

    # C2：agent 侧动态拼出的图片路径按静态片段通配，间接使用不再报 unused。
    dynamic_source = (
        'def probe(context, name):\n'
        '    a = JTemplateMatch([f"Factory/ChooseBuild/{name}.png"])\n'
        '    b = {"recognition": "TemplateMatch", "template": [f"Entrust/Chapters/{name}.png"]}\n'
        '    c = JTemplateMatch(["Concat/" + name + ".png"])\n'
        '    d = JTemplateMatch(["Format/{}.png".format(name)])\n'
        '    e = JTemplateMatch(["Literal/Direct.png"])\n'
        '    return f"日志 {name}.png"\n'
    )
    dynamic_patterns = dynamic_image_patterns(dynamic_source)
    checks += [
        (
            any(re.fullmatch(p, "Factory/ChooseBuild/NeedChoose.png") for p in dynamic_patterns),
            "C2 动态模板：f-string 命中同目录图片",
        ),
        (
            any(re.fullmatch(p, "Entrust/Chapters/0_边境巡回篇·上.png") for p in dynamic_patterns),
            "C2 动态模板：字典 template 的 f-string 命中中文文件名",
        ),
        (
            any(re.fullmatch(p, "Concat/One.png") for p in dynamic_patterns)
            and any(re.fullmatch(p, "Format/One.png") for p in dynamic_patterns),
            "C2 动态模板：+ 拼接与 str.format 也生成模式",
        ),
        (
            not any(re.fullmatch(p, "Factory/ChooseBuild/sub/NeedChoose.png") for p in dynamic_patterns),
            "C2 动态模板：占位符不跨目录",
        ),
        (
            not any(re.fullmatch(p, "Literal/Direct.png") for p in dynamic_patterns),
            "C2 动态模板：静态字面量不生成动态模式",
        ),
    ]

    c2_dir = Path(__file__).resolve().parents[4] / "temp" / "selftest-c2-dynamic"
    c2_image = c2_dir / "image"
    c2_agent = c2_dir / "agent.py"
    try:
        for rel in (
            "Factory/ChooseBuild/NeedChoose.png",
            "Entrust/Chapters/0_边境巡回篇·上.png",
            "Entrust/Chapters/6_红帷幕·下.png",
            "Entrust/Chapters/红帷幕·下.png",
            "Entrust/Chapters/6_红帷幕_下.png",
            "Entrust/Chapters/6_RedCurtainLower.png",
            "Other/Unused.png",
        ):
            path = c2_image / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
        (c2_image / "notes.txt").write_text("not an image", encoding="utf-8")
        c2_agent.write_text(
            'def probe(context, name):\n'
            '    a = JTemplateMatch([f"Factory/ChooseBuild/{name}.png"])\n'
            '    b = {"recognition": "TemplateMatch", "template": [f"Entrust/Chapters/{name}.png"]}\n',
            encoding="utf-8",
        )
        c2_ctx = Ctx(repo_root=c2_dir)
        c2_ctx.agent_files = [c2_agent]
        c2_ctx.image_roots = [c2_image]
        check_images(c2_ctx)
        c2_unused = [f for f in c2_ctx.findings if f.id == "C2-unused-image"]
        c2_c5 = [f for f in c2_ctx.findings if f.id == "C5-image-name"]
        c2_c3 = [f for f in c2_ctx.findings if f.id == "C3-non-png"]
        checks += [
            (
                not any("NeedChoose" in f.message or "边境巡回篇" in f.message for f in c2_unused),
                "C2 动态模板：间接使用的图片不报 unused",
            ),
            (
                any("Unused.png" in f.message for f in c2_unused),
                "C2 动态模板：模式之外仍报 unused",
            ),
            (
                not any(
                    name in f.message
                    for f in c2_c5
                    for name in (
                        "0_边境巡回篇·上.png",
                        "6_红帷幕·下.png",
                        "红帷幕·下.png",
                    )
                ),
                "C5：中文元素名（可带数字索引前缀）不报",
            ),
            (
                any("6_红帷幕_下.png" in f.message for f in c2_c5)
                and any("6_RedCurtainLower.png" in f.message for f in c2_c5),
                "C5：中文内部下划线、数字前缀英文仍报",
            ),
            (
                not any(f.id == "C1-missing-template" for f in c2_ctx.findings),
                "C2 动态模板：不按动态模式报模板缺失",
            ),
            (
                any("notes.txt" in f.message for f in c2_c3)
                and not any("notes.txt" in f.message for f in c2_unused + c2_c5),
                "C2/C5：非图片文件只报 C3",
            ),
        ]
    finally:
        for path in sorted(c2_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_file():
                path.unlink()
            else:
                path.rmdir()
        c2_dir.rmdir()

    # D1：只有带 `@AgentServer.custom_*` 的模块才要求被 main 导入
    # （实测 `agent/shared/direct.py` 只是还没用上的工具模块，没有装饰器，报 D1 是假红）
    d1_dir = Path(__file__).resolve().parents[4] / "temp" / "selftest-d1" / "agent"
    d1_shared = d1_dir / "shared"
    d1_shared.mkdir(parents=True, exist_ok=True)
    try:
        (d1_dir / "main.py").write_text("import shared.used\n", encoding="utf-8")
        (d1_shared / "used.py").write_text("VALUE = 1\n", encoding="utf-8")
        (d1_shared / "plain.py").write_text("VALUE = 2\n", encoding="utf-8")
        (d1_shared / "registered.py").write_text(
            "from maa.agent.agent_server import AgentServer\n"
            "\n"
            '@AgentServer.custom_action("XLostAct")\n'
            "class XLostAct:\n"
            "    pass\n",
            encoding="utf-8",
        )
        d1_ctx = Ctx(repo_root=Path("."))
        d1_ctx.agent_files = [
            d1_dir / "main.py",
            d1_shared / "used.py",
            d1_shared / "plain.py",
            d1_shared / "registered.py",
        ]
        check_agent(d1_ctx)
        checks += [
            (
                any(
                    f.id == "D1-unimported-module"
                    and "registered.py" in str(f.file)
                    for f in d1_ctx.findings
                ),
                "没被 main 导入、但带 @AgentServer.custom_* 的模块报 D1",
            ),
            (
                not any(
                    "plain.py" in str(f.file) or "used.py" in str(f.file)
                    for f in d1_ctx.findings
                ),
                "没有装饰器的工具模块不报 D1（还没用上不算错）",
            ),
        ]
    finally:
        for path in sorted(d1_shared.glob("*.py")) + [d1_dir / "main.py"]:
            path.unlink(missing_ok=True)
        for folder in (d1_shared, d1_dir, d1_dir.parent):
            folder.rmdir() if folder.exists() else None
    broken_ctx = Ctx(repo_root=Path("."))
    broken_ctx.regs = {"XReco": Reg("XReco", "recognition", "XReco", Path("x.py"), 1)}
    broken_ctx.add("A0-parse-error", "error", Path("p.json"), None, "坏文件")
    check_a2_custom(broken_ctx)
    checks += [
        (
            not any(f.id == "A2-unused-registration" for f in broken_ctx.findings),
            "pipeline 解析失败时不报 A2-unused",
        )
    ]

    # A31：没有任何引用、也没被 interface / agent 提到的节点
    #   非 base.json：探针 warn、动作/分支 error；base.json 一律 warn；自引用不算引用
    a31_ctx = Ctx(repo_root=Path("."))
    a31_base = Path("base.json")
    a31_misc = Path("gift.json")

    def a31_node(name: str, data: dict, path: Path = a31_misc) -> None:
        a31_ctx.nodes[name] = Node(name, data, path)

    a31_node(
        "XClickDead",
        {"action": "Click", "target": [1, 2]},
    )
    a31_node(
        "XBranchDead",
        {"recognition": "OCR", "next": ["BaseErrorNext"]},
    )
    a31_node("XProbeDead", {"recognition": "OCR", "expected": "x"})
    a31_node(
        "XClickUsed",
        {"action": "Click"},
    )
    a31_node(
        "XSelfOnly",
        {"action": "Click", "next": ["XSelfOnly", "BaseErrorNext"]},
    )
    a31_node("XBaseDead", {"action": "Click"}, a31_base)
    a31_node(
        "TaskGiftEntry",
        {"recognition": "OCR", "next": ["XClickUsed"]},
    )
    check_a31_unreferenced_node(a31_ctx)
    a31 = {(f.message.split(" ")[0], f.severity) for f in a31_ctx.findings if f.id == "A31-unreferenced-node"}
    checks += [
        (("XClickDead", "error") in a31, "A31：没人调用的动作节点报 error"),
        (("XBranchDead", "error") in a31, "A31：没人调用的分支节点报 error"),
        (("XProbeDead", "warn") in a31, "A31：没人引用的探针只报 warn"),
        (("XBaseDead", "warn") in a31, "A31：base.json 里无引用只报 warn"),
        (("XSelfOnly", "error") in a31, "A31：只被自己 next 引用的同样算没人用"),
        (
            not any(name in {"XClickUsed", "TaskGiftEntry"} for name, _lv in a31),
            "A31：被别的节点 next 引用、或自己是入口时不报",
        ),
    ]
