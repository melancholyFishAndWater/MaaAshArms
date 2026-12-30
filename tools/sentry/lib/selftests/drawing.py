"""流程图渲染用例：没有节点记录时的诊断、概览卡（概览卡只给文字/现场图）版面、证据包的版本门控与失败 task 定位。

只放用例：断言助手在 `asserts.py`，固定输入在 `fixtures.py`，入口在 `cli.py`。
"""

from __future__ import annotations

import sys


from .asserts import CheckFailure, _eq, _contains, _note_text


def check_flow_diagnostics() -> list[str]:
    """流程图解析的诊断行为：每种"画不出来/画得不全"的输入都要有自己的说法。

    这几条都是真实踩过的：Explore 导出的 CSV 时间戳会回跳（原来的提前 break 会把窗口内
    的记录整段丢掉）、Sentry 导出的日志只有识别事件没有 `PipelineTask node done`、
    导出按字节裁剪会把行尾切掉一半、路径写错与"窗口内没有记录"原来报同一句话。
    只解析不画图，不依赖 Pillow。
    """
    import json as json_module
    import sys
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.drawing.lib.flow_from_log import (
        FlowOptions,
        build_notes,
        describe_empty_window,
        parse_log,
        render_flow,
        round_steps,
    )
    from tools.drawing.lib.flowlog.stale import check_stale_nodes

    def raw(ts: str, msg: str, px: str = "Px1") -> str:
        return (
            f"[2026-10-14 {ts}][INF][{px}][Tx1][PipelineTask.cpp][L1][MaaNS::T] {msg}"
        )

    def done(ts: str, name: str, tid: int = 100, px: str = "Px1") -> str:
        return raw(
            ts,
            f'PipelineTask node done [result={{"name":"{name}","node_id":1,'
            f'"reco_id":1,"completed":true}}] [task_id_={tid}]',
            px=px,
        )

    def reco(ts: str, name: str, box: str = "[1,2,3,4]") -> str:
        return raw(
            ts,
            f'reco [result={{"name":"{name}","algorithm":"OCR","box":{box},'
            f'"reco_id":1,"detail":{{}}}}]',
        )

    def detail_reco(
        ts: str,
        name: str,
        algorithm: str,
        detail,
        *,
        px: str = "Px1",
        box: str = "null",
        rid: int = 1,
    ) -> str:
        """指定 detail 的识别记录；detail 用 json_module 生成，避免手写嵌套 JSON 出错。"""
        payload = {
            "name": name,
            "algorithm": algorithm,
            "box": None if box == "null" else json_module.loads(box),
            "reco_id": rid,
            "detail": detail,
        }
        return raw(
            ts,
            "reco [result=" + json_module.dumps(payload, ensure_ascii=False) + "]",
            px=px,
        )

    def event_reco(
        ts: str,
        status: str,
        details: dict,
        *,
        px: str = "Px1",
        ctx: bool = False,
    ) -> str:
        """构造一条终态 `Node.Recognition.*` 事件（OnEventNotify 或 ctx_event_sink）。"""
        payload = json_module.dumps(details, ensure_ascii=False)
        if ctx:
            msg = (
                f"ctx_event_sink [message=Node.Recognition.{status}] "
                f"[details_json={payload}] [trans_arg=true]"
            )
        else:
            msg = (
                f"!!!OnEventNotify!!! [handle=true] "
                f"[msg=Node.Recognition.{status}] [details={payload}]"
            )
        return raw(ts, msg, px=px)

    out: list[str] = []

    # 1) 时间戳回跳：行要按时间重排，两条都要在
    shuffled = "\n".join(
        [done("00:30:02.000", "Second"), done("00:30:01.000", "First")]
    )
    parsed = parse_log(shuffled, None, None, None, False)
    _eq(parsed.stats.out_of_order, 1, "回跳行数")
    _eq([s.name for s in parsed.steps], ["First", "Second"], "回跳后按时间重排的顺序")
    _contains(
        _note_text(build_notes(parsed, FlowOptions())), "已按时间重排", "回跳注记"
    )

    # 2) 只有识别事件：用识别记录合成步骤，不再抛"没有解析到任何节点执行记录"
    only_events = "\n".join(
        [reco("00:31:01.000", "EntrustChooseLevel", box="null")] * 4
    )
    parsed = parse_log(only_events, None, None, None, False)
    _eq(parsed.derived_from, "attempts", "仅事件模式的来源")
    _eq(len(parsed.steps), 4, "合成出的步骤数")
    _eq(len(round_steps(parsed, FlowOptions(collapse=3))), 1, "--collapse 3 折成一格")
    _eq(len(round_steps(parsed, FlowOptions(collapse=1))), 4, "--collapse 1 每次一格")
    _contains(
        _note_text(build_notes(parsed, FlowOptions())),
        "由识别记录还原",
        "仅事件模式注记",
    )

    # 3) 行尾被截断的 Task timeout：仍要出现，并标明数字不全
    truncated = raw(
        "00:32:00.000",
        "Task timeout [pretask.name=EntrustMoveToFind] " "[duration_since(start_",
    )
    parsed = parse_log(truncated, None, None, None, False)
    _eq(
        [e.name for e in parsed.events],
        ["识别超时 EntrustMoveToFind"],
        "截断超时事件",
    )
    _contains(parsed.events[0].action, "行尾被截断", "截断超时的说明")
    _eq(parsed.stats.truncated_kept, 1, "截断但保留的条数")

    # 4) 行尾被截断的 reco：读不出就计数，不能抛
    parsed = parse_log(
        raw("00:33:00.000", 'reco [result={"name":"A","box":null'),
        None,
        None,
        None,
        False,
    )
    _eq(parsed.stats.truncated_skipped, 1, "截断被跳过的条数")

    # 5) 路径写错：必须是"没有这个文件"，不能混进"窗口内没有记录"
    opts = FlowOptions()
    missing = "no/such/dir/vision"
    message = describe_empty_window(
        parse_log(missing, None, None, None, False), opts, missing
    )
    _contains(message, "磁盘上没有这个文件", "路径写错的说法")
    _contains(message, "日志正文", "路径写错的说法")

    # 6) 窗口落在日志时间范围外：报出日志自己的时间范围
    elsewhere = done("00:34:00.000", "Only")
    from datetime import datetime as _dt

    opts = FlowOptions(t_from=_dt(2030, 1, 1), t_to=_dt(2030, 1, 2))
    message = describe_empty_window(
        parse_log(elsewhere, opts.t_from, opts.t_to, None, False), opts, elsewhere
    )
    _contains(message, "2026-10-14 00:34:00.000", "空窗口时的日志时间范围")

    # 7) --task-id 严格过滤：别的任务的失败收尾不能进图，框架级事件要留
    mixed = "\n".join(
        [
            done("00:35:00.000", "Mine", tid=100),
            raw(
                "00:35:01.000",
                'task end: [cb_detail={"entry":"Other","task_id":999}] [ret=false]',
            ),
            raw("00:35:02.000", "invalid node id, handle error [node.name=Mine]"),
        ]
    )
    parsed = parse_log(mixed, None, None, 100, False)
    _eq(
        [e.name for e in parsed.events], ["invalid node id"], "别的任务的失败收尾被排掉"
    )
    _eq(parsed.stats.events_dropped, 1, "被排掉的失败事件数")
    _contains(
        _note_text(build_notes(parsed, FlowOptions(task_id=100))),
        "已排除其他 task",
        "排掉事件的注记",
    )

    # 8) 窗口内全是别的 task：说法要指向 task_id，而不是"窗口内没有记录"
    other = done("00:36:00.000", "Theirs", tid=999)
    opts = FlowOptions(task_id=100)
    message = describe_empty_window(
        parse_log(other, None, None, 100, False), opts, other
    )
    _contains(message, "其他 task_id", "全是别人的 task 时的说法")

    # 9) 任务判定窗口：框架级事件没有 task_id，"下一个别的任务的第一步"之外的那些要排掉
    #    （实测：一份装了多次运行的导出把 23:59 那趟训练的 node not completed 画进了 13:11 的图上）
    span_log = "\n".join(
        [
            done("00:40:00.000", "Mine", tid=100),
            done("00:40:05.000", "Mine", tid=100),
            raw(
                "00:40:06.000", "invalid node id, handle error [node.name=Mine]"
            ),  # 自己的失败标记：留
            done("01:10:00.000", "Theirs", tid=200),  # 别的任务开始了：右界
            raw(
                "01:10:05.000", "node not completed, handle error [node.name=Theirs]"
            ),  # 别的运行的：排掉
        ]
    )
    parsed = parse_log(span_log, None, None, 100, False)
    _eq(
        [e.name for e in parsed.events],
        ["invalid node id"],
        "自己的失败标记留、别的运行的排掉",
    )
    _eq(parsed.stats.events_dropped, 1, "窗口外被排掉的事件数")
    _eq(parsed.span is not None, True, "选中任务的判定窗口")
    _eq(len(parsed.steps), 2, "窗口只影响事件与未命中聚合，不动步骤")

    # 10) 有 task end 时右端就是它自己：别的任务连步骤都没有也不能漏进来
    #     （实测 200000054 的图里混进过同一运行里 200000062 的 Task timeout 与 invalid node id）
    ended_log = "\n".join(
        [
            done("00:50:00.000", "Mine", tid=100),
            raw(
                "00:50:09.000",
                'task end: [cb_detail={"entry":"TaskMine","task_id":100}] [ret=false]',
            ),
            raw("00:50:37.000", "invalid node id, handle error [node.name=Later]"),
        ]
    )
    parsed = parse_log(ended_log, None, None, 100, False)
    _eq(
        [e.name for e in parsed.events],
        ["任务结束 TaskMine 失败"],
        "自己的 task end 之外的框架事件被排掉",
    )
    _eq(parsed.stats.events_dropped, 1, "task end 之外被排掉的事件数")

    # 11) 连 reco 行都没有、只剩事件总线时：按该 task 的 Node.NextList 派发记录还原成一条链
    #     （实测 PYTHON-31 的包在失败的那 95 秒里只有 `Node.*` 事件）
    def nextlist(
        ts: str, kind: str, name: str, candidates: list[str], tid: int = 100
    ) -> str:
        details = {
            "focus": {"name": name},
            "list": [{"name": c, "jump_back": False} for c in candidates],
            "name": name,
            "task_id": tid,
        }
        return raw(
            f"{ts}",
            f"[msg=Node.NextList.{kind}] [details={json_module.dumps(details)}]",
        )

    chain_log = "\n".join(
        [
            nextlist("00:41:00.000", "Starting", "TaskMine", ["TaskMine"]),
            nextlist("00:41:00.100", "Succeeded", "TaskMine", ["TaskMine"]),
            nextlist(
                "00:41:01.000", "Starting", "MineLoop", ["MineStep", "BaseBranchError"]
            ),
            nextlist(
                "00:41:01.100", "Failed", "MineLoop", ["MineStep", "BaseBranchError"]
            ),
        ]
    )
    parsed = parse_log(chain_log, None, None, 100, False)
    _eq(parsed.derived_from, "nextlist", "派发链模式的来源")
    _eq([s.name for s in parsed.steps], ["TaskMine", "MineLoop"], "一个派发者一步")
    _eq(parsed.steps[1].dispatcher, "TaskMine", "父节点按链上前一步")
    _eq(parsed.steps[1].parent_source, "chain", "父节点来源 = chain")
    _eq(parsed.stats.parent_derived, 1, "chain 来源单独记账")
    _eq(parsed.steps[1].completed, False, "候选表一次都没成功 → 未完成")
    _eq(parsed.steps[1].kind, "miss", "未完成的派发者画成未命中框")
    _contains(
        _note_text(build_notes(parsed, FlowOptions(task_id=100))),
        "由 NextList 派发记录还原",
        "派发链模式的注记",
    )

    bounded_log = "\n".join(
        [
            nextlist("00:41:00.000", "Starting", "TaskMine", ["Mine"], 100),
            nextlist("00:41:10.000", "Failed", "Mine", ["Mine"], 100),
            raw(
                "00:41:10.200",
                '[msg=Node.PipelineNode.Failed] [details={"name":"Mine","node_id":123,"task_id":100}]',
            ),
            raw("00:41:10.300", '[msg=Tasker.Task.Failed] [details={"task_id":100}]'),
            raw("00:42:00.000", "invalid node id, handle error [node.name=Other]"),
        ]
    )
    bounded = parse_log(bounded_log, None, None, 100, False)
    _eq(bounded.span is not None, True, "仅事件日志也有任务窗口")
    _eq(
        [e.name for e in bounded.events if e.kind == "event"],
        ["节点失败（原因未知） Mine"],
        "排除后续任务失败",
    )
    _eq(
        [e.task_id for e in bounded.events if e.kind == "event"],
        [100],
        "终止失败保留 task_id",
    )

    # 12) 日志里只有别的 task 的记录（`Node.NextList` 带 task_id 却不是它）：
    #     不能把整段识别记录当成这个 task 的步骤，否则同一次运行的每个 issue 都画出同一张混合图
    #     （实测 PYTHON-33/35/36 的包只留了 MFA 面板行）
    foreign_log = "\n".join(
        [
            nextlist("00:42:00.000", "Succeeded", "TaskOther", ["TaskOther"], tid=200),
            reco("00:42:01.000", "SomeNode"),
            reco("00:42:02.000", "SomeNode"),
        ]
    )
    parsed = parse_log(foreign_log, None, None, 100, False)
    _eq(parsed.steps, [], "只有别的 task 时不合成步骤")
    _eq(parsed.derived_from, "", "不标成仅事件模式")

    # 13) 运行期覆写建出来的节点：`BaseErrorNextReco` 会 override 出 `<父节点>ErrorNext`，
    #     它不在 pipeline JSON 里，「疑似过时」不能报成"已改名/删除"（实测 PYTHON-3C：
    #     `EscortEnterAcceptErrorNext` 既是失败节点，也被记进 missing）
    override_log = "\n".join(
        [
            done("00:43:00.000", "EscortEnterAccept", 300),
            done("00:43:01.000", "EscortEnterAcceptErrorNext", 300),
            raw(
                "00:43:00.500",
                'handle_context_override_pipeline [req={"_ContextOverridePipelineReverseRequest":1,'
                '"pipeline_override":{"EscortEnterAccept":{"next":["EscortEnterAcceptErrorNext"]},'
                '"EscortEnterAcceptErrorNext":{"action":"Custom",'
                '"custom_action":"BaseTaskStopErrorAct","recognition":"DirectHit"}}}] ',
            ),
            # 内部识别/动作是 MFA 自己建的，不是 pipeline 节点：不该进这份名字集合
            raw(
                "00:43:00.600",
                "Context::override_pipeline [pipeline_override={"
                '"recognition/OCR/0dd7369e-4f37-4128-b174-58468dac622b":{"recognition":"OCR"},'
                '"action/Swipe/bf1bbf9e-1dbd-4c81-8e71-a49d9f779661":{"action":"Swipe"}}] ',
            ),
        ]
    )
    parsed = parse_log(override_log, None, None, 300, False)
    _eq(
        parsed.override_nodes,
        {"EscortEnterAccept", "EscortEnterAcceptErrorNext"},
        "覆写建出来的节点名进 override_nodes（内部识别/动作不算）",
    )
    check = check_stale_nodes(
        root,
        {s.name for s in parsed.steps},
        "v1.0.0-beta.71",
        "cli",
        override_nodes=parsed.override_nodes,
    )
    _eq(check.synthesized, ["EscortEnterAcceptErrorNext"], "覆写节点记成「合成」")
    _eq(check.missing, [], "覆写节点不再被报成已找不到")
    _eq(
        "EscortEnterAcceptErrorNext" in {n.name for n in check.nodes},
        False,
        "覆写节点不标疑似过时；真实节点可随资源更新而过时",
    )
    _contains(
        _note_text(build_notes(parsed, FlowOptions(task_id=300, stale=check))),
        "由运行期覆写合成",
        "合成节点有独立注记",
    )

    # 13b) MXU 没有 MFA 面板日志 / 「资源版本」行：从同装 interface.json 的 version 取；
    #      interface 的 mtime 晚于日志末尾时说明安装是事后更新的，不能拿来当那次运行的版本。
    import os
    import shutil
    import time
    from datetime import datetime as _datetime

    from tools.drawing.lib.flowlog.stale import _log_version_of

    scratch = root / "temp" / "_selftest_mxu_install"
    try:
        (scratch / "debug").mkdir(parents=True, exist_ok=True)
        interface = scratch / "interface.json"
        interface.write_text('{"version": "1.0.0-beta.110"}', encoding="utf-8")
        log_file = scratch / "debug" / "maafw.log"
        log_file.write_text("synthetic\n", encoding="utf-8")
        before = time.mktime(_datetime(2026, 12, 21, 9, 0).timetuple())
        after = time.mktime(_datetime(2026, 12, 21, 11, 0).timetuple())
        os.utime(interface, (before, before))
        _eq(
            _log_version_of(str(log_file), None),
            ("v1.0.0-beta.110", "interface.json"),
            "MXU 安装根 interface.json 的版本兜底",
        )
        os.utime(interface, (after, after))
        _eq(
            _log_version_of(
                log_file, _datetime(2026, 12, 21, 10, 0, 0)
            ),
            None,
            "interface.json mtime 晚于日志末尾时不用",
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    # 14) 识别记录时间线：OCR 的 best 与 all 不能混配、TemplateMatch best=null 取 all 最高分、
    #     ColorMatch 用 count、Custom 原样显示、And/Or 递归子算法、--pid 过滤、--task-id 窗口、
    #     被裁断的 reco 末尾提示。
    reco_log = "\n".join(
        [
            detail_reco(
                "00:39:59.000",
                "OutsideBefore",
                "OCR",
                {"best": {"score": 0.1, "text": "outside"}, "all": [], "filtered": []},
                rid=1,
            ),
            detail_reco(
                "00:40:01.000",
                "EntryReco",
                "OCR",
                {"best": {"score": 0.1, "text": "entry"}, "all": [], "filtered": []},
                rid=2,
            ),
            raw(
                "00:40:00.500",
                'task start: [cb_detail={"entry":"TaskA","hash":"h",'
                '"task_id":100,"uuid":"u"}]',
            ),
            done("00:40:02.000", "TaskA", 100, "Px1"),
            detail_reco(
                "00:40:03.000",
                "ActivityClickGoto",
                "OCR",
                {
                    "best": {"box": [1, 2, 3, 4], "score": 0.844447, "text": ">>>>前往攻略"},
                    "all": [
                        {"score": 0.996939, "text": "EP01"},
                        {"score": 0.999367, "text": "EP02"},
                    ],
                    "filtered": [],
                },
                rid=3,
            ),
            detail_reco(
                "00:40:04.000",
                "BaseProbeConfirm",
                "TemplateMatch",
                {
                    "best": None,
                    "all": [{"box": [5, 6, 7, 8], "score": 0.623608}],
                    "filtered": [],
                },
                rid=4,
            ),
            detail_reco(
                "00:40:05.000",
                "ActivityBranchGotoSuccess",
                "ColorMatch",
                {
                    "best": {"box": [9, 10, 11, 12], "count": 2220},
                    "all": [{"box": [9, 10, 11, 12], "count": 2220}],
                    "filtered": [],
                },
                rid=5,
            ),
            detail_reco(
                "00:40:06.000",
                "CustomNode",
                "Custom",
                None,
                rid=6,
            ),
            detail_reco(
                "00:40:06.500",
                "EmptyDetail",
                "TemplateMatch",
                {"best": None, "all": [], "filtered": []},
                rid=13,
            ),
            detail_reco(
                "00:40:06.700",
                "CustomText",
                "Custom",
                {"detail": "custom text"},
                rid=14,
            ),
            detail_reco(
                "00:40:07.000",
                "BaseBranchError",
                "Or",
                [
                    {
                        "name": "BaseClickErrorConfirm",
                        "algorithm": "And",
                        "box": None,
                        "reco_id": 7,
                        "detail": [
                            {
                                "name": "BaseProbeConfirm",
                                "algorithm": "TemplateMatch",
                                "box": [13, 14, 15, 16],
                                "reco_id": 8,
                                "detail": {
                                    "best": None,
                                    "all": [{"score": 0.7, "box": [13, 14, 15, 16]}],
                                    "filtered": [],
                                },
                            }
                        ],
                    },
                    {
                        "name": "ActivityStopEnd",
                        "algorithm": "OCR",
                        "box": None,
                        "reco_id": 9,
                        "detail": {
                            "best": {"score": 0.2, "text": "stop"},
                            "all": [{"score": 0.9, "text": "unrelated"}],
                            "filtered": [],
                        },
                    },
                ],
                rid=10,
            ),
            detail_reco(
                "00:40:08.000",
                "OtherPxNode",
                "ColorMatch",
                {"best": {"count": 1}, "all": [{"count": 1}], "filtered": []},
                px="Px2",
                rid=3,
            ),
            raw("00:40:08.500", "reco [result={not-json}]", "Px1"),
            done("00:40:09.000", "OtherTask", 200, "Px2"),
            detail_reco(
                "00:40:10.000",
                "OutsideAfter2",
                "OCR",
                {"best": {"score": 0.1, "text": "outside2"}, "all": [], "filtered": []},
                rid=12,
            ),
        ]
    )
    reco_text = render_flow(
        reco_log,
        options=FlowOptions(task_id=100, px="Px1"),
        list_reco=True,
    )
    assert isinstance(reco_text, str)
    _contains(reco_text, "ActivityClickGoto", "list-reco 有 OCR 命中记录")
    _contains(reco_text, "score=0.844447", "list-reco OCR 用 best 的分数")
    _contains(reco_text, "text=>>>>前往攻略", "list-reco OCR 用 best 的文本")
    _eq("EP01" in reco_text, False, "list-reco 不拿 all 里更高分的无关文本配 best")
    _contains(reco_text, "BaseProbeConfirm", "list-reco 有 TemplateMatch 记录")
    _contains(reco_text, "score=0.623608", "list-reco TemplateMatch best=null 取 all 最高分")
    _contains(reco_text, "ActivityBranchGotoSuccess", "list-reco 有 ColorMatch 记录")
    _contains(reco_text, "count=2220", "list-reco ColorMatch 用 count")
    _contains(reco_text, "CustomNode", "list-reco 有 Custom 记录")
    _contains(reco_text, "detail=null", "list-reco Custom 按实际显示 detail=null")
    _contains(reco_text, "EmptyDetail", "list-reco 有 all/filtered 都为空的记录")
    _contains(reco_text, "(空)", "list-reco 空 detail 显示 (空)")
    _eq("detail={'all'" in reco_text, False, "list-reco 不再打印空的 detail 字典")
    _contains(reco_text, "CustomText", "list-reco 有 Custom 字符串 detail")
    _contains(reco_text, "text=custom text", "list-reco Custom 非空字符串 detail 作文本")
    _contains(reco_text, "BaseBranchError", "list-reco 有 And/Or 顶层记录")
    _contains(reco_text, "BaseClickErrorConfirm", "list-reco 递归展开 And/Or 子算法")
    _contains(reco_text, "BaseProbeConfirm", "list-reco 递归展开到叶子")
    _eq("OutsideBefore" in reco_text, False, "list-reco --task-id 排除窗口前的记录")
    _contains(
        reco_text,
        "EntryReco",
        "list-reco 包含 task start 与第一条 node-done 之间的入口识别",
    )
    _eq("OutsideAfter2" in reco_text, False, "list-reco --task-id 排除窗口后的记录")
    _eq("OtherPxNode" in reco_text, False, "list-reco --pid 过滤别的进程的 reco")
    _eq(reco_text.count("reco=3 "), 1, "list-reco 多进程复用 reco_id 时按 Px 只留一条")
    _contains(reco_text, "条识别记录被裁断未列出", "list-reco 末尾提示被裁断的 reco")
    _contains(reco_text, "共 ", "list-reco 末尾给出记录数")
    no_window = render_flow(
        detail_reco(
            "00:41:00.000",
            "LonelyReco",
            "OCR",
            {"best": {"score": 0.1, "text": "x"}, "all": [], "filtered": []},
        ),
        options=FlowOptions(task_id=999, px="Px1"),
        list_reco=True,
    )
    assert isinstance(no_window, str)
    _contains(no_window, "无法归属", "list-reco 没有任务窗口时明确提示，不混整份日志")
    _eq("LonelyReco" in no_window, False, "list-reco 无法归属时不列识别记录")

    only_event = "\n".join(
        [
            detail_reco(
                "00:41:00.000",
                "EventBefore",
                "OCR",
                {"best": {"score": 0.1, "text": "before"}, "all": [], "filtered": []},
                rid=20,
            ),
            raw(
                "00:41:01.000",
                'task start: [cb_detail={"entry":"TaskA","hash":"h",'
                '"task_id":100,"uuid":"u"}]',
            ),
            detail_reco(
                "00:41:02.000",
                "EventInside",
                "OCR",
                {"best": {"score": 0.2, "text": "inside"}, "all": [], "filtered": []},
                rid=21,
            ),
            raw(
                "00:41:03.000",
                'task end: [cb_detail={"entry":"TaskA","hash":"h",'
                '"task_id":100,"uuid":"u"}] [ret=true] ',
            ),
            detail_reco(
                "00:41:04.000",
                "EventAfter",
                "OCR",
                {"best": {"score": 0.3, "text": "after"}, "all": [], "filtered": []},
                rid=22,
            ),
        ]
    )
    event_text = render_flow(
        only_event,
        options=FlowOptions(task_id=100, px="Px1"),
        list_reco=True,
    )
    assert isinstance(event_text, str)
    _contains(event_text, "EventInside", "仅事件模式 list-reco 列出窗口内识别")
    _eq("EventBefore" in event_text, False, "仅事件模式 list-reco 排除窗口前识别")
    _eq("EventAfter" in event_text, False, "仅事件模式 list-reco 排除窗口后识别")
    _contains(event_text, "顶层识别记录", "list-reco 末尾给顶层记录数")
    _contains(event_text, "展开后", "list-reco 末尾给展开后的行数")

    ambiguous = "\n".join(
        [
            raw(
                "00:41:59.000",
                'task start: [cb_detail={"entry":"TaskA","hash":"h",'
                '"task_id":100,"uuid":"u"}]',
                "Px2",
            ),
            detail_reco(
                "00:42:00.500",
                "BeforePx1Step",
                "OCR",
                {"best": {"score": 0.1, "text": "before"}, "all": [], "filtered": []},
                px="Px1",
            ),
            done("00:42:01.000", "TaskA", 100, "Px1"),
            detail_reco(
                "00:42:02.000",
                "Px1Reco",
                "OCR",
                {"best": {"score": 0.1, "text": "p1"}, "all": [], "filtered": []},
                px="Px1",
            ),
            done("00:42:03.000", "TaskA", 100, "Px2"),
            detail_reco(
                "00:42:04.000",
                "Px2Reco",
                "OCR",
                {"best": {"score": 0.2, "text": "p2"}, "all": [], "filtered": []},
                px="Px2",
            ),
        ]
    )
    ambiguous_text = render_flow(
        ambiguous,
        options=FlowOptions(task_id=100),
        list_reco=True,
    )
    assert isinstance(ambiguous_text, str)
    _contains(
        ambiguous_text,
        "无法唯一归属",
        "list-reco --task-id 跨多个 Px 时要求 --pid",
    )
    _eq(
        "Px1Reco" in ambiguous_text or "Px2Reco" in ambiguous_text,
        False,
        "list-reco 无法唯一归属时不列记录",
    )
    only_px1 = render_flow(
        ambiguous,
        options=FlowOptions(task_id=100, px="Px1"),
        list_reco=True,
    )
    assert isinstance(only_px1, str)
    _contains(only_px1, "Px1Reco", "list-reco 给定 --pid 时列出该进程记录")
    _eq("Px2Reco" in only_px1, False, "list-reco 给定 --pid 时不列别的进程记录")
    _eq(
        "BeforePx1Step" in only_px1,
        False,
        "list-reco 指定 --pid 时不用别的进程 task start 拉早窗口",
    )

    # 事件总线 fallback：没有 reco 时读 Node.Recognition.Succeeded/Failed；OnEventNotify 与
    # ctx_event_sink 同 (Px, reco_id) 只留 On 版本；--keep-internal 才保留内部识别。
    event_log = "\n".join(
        [
            event_reco(
                "00:50:01.000",
                "Failed",
                {
                    "focus": None,
                    "name": "FactoryChooseNumber",
                    "reco_id": 9001,
                    "task_id": 100,
                    "reco_details": {
                        "algorithm": "Custom",
                        "box": None,
                        "detail": {
                            "all": [{"box": [0, 0, 0, 0], "detail": ""}],
                            "best": None,
                            "filtered": [],
                        },
                        "name": "FactoryChooseNumber",
                        "reco_id": 9001,
                    },
                },
            ),
            event_reco(
                "00:50:02.000",
                "Succeeded",
                {
                    "focus": None,
                    "name": "CustomSucceeded",
                    "reco_id": 9002,
                    "task_id": 100,
                    "reco_details": {
                        "algorithm": "Custom",
                        "box": None,
                        "detail": {"detail": "ok"},
                        "name": "CustomSucceeded",
                        "reco_id": 9002,
                    },
                },
            ),
            event_reco(
                "00:50:01.000",
                "Failed",
                {
                    "focus": None,
                    "name": "CtxDuplicate",
                    "reco_id": 9001,
                    "task_id": 100,
                    "reco_details": {
                        "algorithm": "Custom",
                        "box": None,
                        "detail": None,
                        "name": "CtxDuplicate",
                        "reco_id": 9001,
                    },
                },
                ctx=True,
            ),
            event_reco(
                "00:50:03.000",
                "Failed",
                {
                    "focus": None,
                    "name": "recognition/OCR/abc",
                    "reco_id": 9003,
                    "task_id": 100,
                    "reco_details": {
                        "algorithm": "OCR",
                        "box": None,
                        "detail": {"all": [], "best": None, "filtered": []},
                        "name": "recognition/OCR/abc",
                        "reco_id": 9003,
                    },
                },
            ),
            event_reco(
                "00:50:04.000",
                "Failed",
                {
                    "focus": None,
                    "name": "OtherPxEvent",
                    "reco_id": 9004,
                    "task_id": 100,
                    "reco_details": {
                        "algorithm": "Custom",
                        "box": None,
                        "detail": None,
                        "name": "OtherPxEvent",
                        "reco_id": 9004,
                    },
                },
                px="Px2",
            ),
        ]
    )
    event_fallback = render_flow(
        event_log,
        options=FlowOptions(task_id=100, px="Px1"),
        list_reco=True,
    )
    assert isinstance(event_fallback, str)
    _contains(
        event_fallback,
        "由 Node.Recognition.* 事件还原",
        "list-reco 无 reco 时回退事件总线",
    )
    _contains(event_fallback, "FactoryChooseNumber", "事件 fallback 列出 Failure")
    _contains(event_fallback, "Custom", "事件 fallback 保留 Custom 算法")
    _contains(event_fallback, "(空)", "事件 fallback 的 Custom 空 detail 显示 (空)")
    _contains(event_fallback, "task_id=100", "事件 fallback 标注 task_id")
    _eq("CtxDuplicate" in event_fallback, False, "OnEventNotify 与 ctx 同 reco_id 只留一条")
    _eq(
        "recognition/OCR/abc" in event_fallback,
        False,
        "事件 fallback 默认过滤内部识别",
    )
    _eq("OtherPxEvent" in event_fallback, False, "事件 fallback --pid 过滤别的进程")
    keep_internal_events = render_flow(
        event_log,
        options=FlowOptions(task_id=100, px="Px1", keep_internal=True),
        list_reco=True,
    )
    assert isinstance(keep_internal_events, str)
    _contains(
        keep_internal_events,
        "recognition/OCR/abc",
        "事件 fallback --keep-internal 保留内部识别",
    )

    bad_reco = raw("00:51:00.000", "reco [result={truncated", "Px2")
    filtered_trunc = render_flow(
        bad_reco, options=FlowOptions(px="Px1"), list_reco=True
    )
    assert isinstance(filtered_trunc, str)
    _eq("裁断未列出" in filtered_trunc, False, "--pid 不串别的进程的 reco 截断统计")
    own_trunc = render_flow(
        bad_reco, options=FlowOptions(px="Px2"), list_reco=True
    )
    assert isinstance(own_trunc, str)
    _contains(own_trunc, "裁断未列出", "本进程的 reco 截断仍提示")

    # 14) 界面任务名：issue 里的任务名 / 日志 task start 的入口 → interface.json 的 label（entry）
    from tools.drawing.lib.flowlog.ui_task import (
        describe_tokens,
        display_token,
        header_ui_text,
    )

    _eq(display_token("Entrust"), "委派（TaskEntrust）", "issue 任务名翻成界面任务")
    _eq(display_token("TaskGift"), "每日赠礼（TaskGift）", "入口名翻成界面任务")
    _eq(
        describe_tokens(["TaskTrain", "TaskEntrust", "TaskTrain"]),
        "武装押运（TaskTrain）、委派（TaskEntrust）",
        "多任务按顺序去重",
    )
    start_line = raw(
        "00:52:00.000",
        'task start: [cb_detail={"entry":"TaskEntrust","hash":"h",'
        '"task_id":100,"uuid":"u"}]',
    )
    parsed_ui = parse_log(start_line, None, None, 100, False)
    _eq(
        header_ui_text(parsed_ui, FlowOptions(task_id=100)),
        "委派（TaskEntrust）",
        "日志 task start 的入口也翻成界面任务",
    )

    out.append(
        "  回跳重排 / 仅事件模式（4 条识别合成步骤）/ 派发链模式（只剩 Node.NextList）/ "
        "别的 task 的日志不硬画 / 截断行 / 三类空窗口 / 严格 task 过滤 / 任务区间 / "
        "运行期覆写合成的节点不算已删除 / 识别记录时间线（best/all/And/Or/窗口/截断） 各自有说法"
    )
    return out


def check_overview_render() -> list[str]:
    """遥测 issue 的概览卡渲染 + 文件名碰撞（`--telemetry-bulk` 没命中日志包时的降级产物）。"""
    import os as _os
    import shutil as _shutil
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.drawing.lib.flow_from_log import Note, render_overview
    from tools.drawing.lib.flow_cases import (
        clear_artifacts,
        overview_filename,
        prune_artifacts,
        save_manifest,
    )
    from tools.drawing.lib.flowlog.paths import (
        DEFAULT_OUTDIR,
        is_default_outdir,
        reconcile_outdir,
        should_reconcile_default_outdir,
    )
    from tools.sentry.lib import telemetry_index as ti

    tmp = _os.path.join(str(root), "temp", "flow", "_selftest_overview")
    _shutil.rmtree(tmp, ignore_errors=True)
    _os.makedirs(tmp, exist_ok=True)
    try:
        # 1) 文件名：空闲 → 基础名；被不同指纹占用 → 追加哈希；同指纹 → 不追加
        manifest: dict = {"schema": 1, "cases": {}}
        fp_a = {
            "short_id": "PYTHON-Z",
            "last_seen": "2026-11-03T00:50:57Z",
            "release": "MFA@v2.16.1+MaaAshArms@v1.0.0-beta.55",
            "images": 0,
            "renderer": 20,
        }
        _eq(
            overview_filename("PYTHON-Z", tmp, manifest, fp_a),
            "PYTHON-Z.png",
            "空闲文件名",
        )
        # 被**别的产物**占着（单包流程图的记录没有 short_id）→ 让路，追加哈希
        manifest["cases"]["PYTHON-Z.png"] = {"fingerprint": {"log": "deadbeef"}}
        taken = overview_filename("PYTHON-Z", tmp, manifest, fp_a)
        _eq(
            taken != "PYTHON-Z.png"
            and taken.startswith("PYTHON-Z_")
            and taken.endswith(".png"),
            True,
            "被别的产物占用时追加哈希",
        )
        # 同一个 issue 的旧记录不算占用：last_seen 变了也沿用原名（否则每来一次新事件就换名）
        manifest["cases"]["PYTHON-Z.png"] = {
            "fingerprint": dict(fp_a, last_seen="OTHER")
        }
        _eq(
            overview_filename("PYTHON-Z", tmp, manifest, fp_a),
            "PYTHON-Z.png",
            "同一 issue 的旧记录复用原名（增量清理不来回改名）",
        )
        manifest["cases"]["PYTHON-Z.png"]["fingerprint"] = fp_a
        _eq(
            overview_filename("PYTHON-Z", tmp, manifest, fp_a),
            "PYTHON-Z.png",
            "同指纹不算占用（幂等跳过）",
        )
        # 记录丢了但磁盘上还有同名文件（改名 / 旧版本留下的）：名字是本工具的批量形状就
        # 复用它（覆盖旧图），不再追加哈希——否则旧卡永远占着名字、新卡只能叫哈希名
        manifest["cases"].pop("PYTHON-Z.png", None)
        with open(_os.path.join(tmp, "PYTHON-Z.png"), "wb") as handle:
            handle.write(b"stale")
        _eq(
            overview_filename("PYTHON-Z", tmp, manifest, fp_a),
            "PYTHON-Z.png",
            "没有记录的同名旧图直接覆盖，不写哈希名",
        )
        # 问题名进名字：`PYTHON-3B_Reward.png`（读图的人不用回查标题）
        _eq(
            overview_filename("PYTHON-Z", tmp, manifest, fp_a, label="Reward"),
            "PYTHON-Z_Reward.png",
            "问题名跟在问题号后面",
        )

        # 2) 渲染：合成卡片 → 一张非空 PNG（+ --mermaid 时的 .mmd），来源标记为 overview
        card = ti.IssueCard(
            "PYTHON-Z",
            "Maa task failed: Entrust (EntrustBranchChapter/recognition)",
            count=12,
            status="unresolved",
            last_seen="2026-11-03T00:50:57Z",
            received="2026-11-03T00:50:57Z",
            release="MFA@v2.16.1+MaaAshArms@v1.0.0-beta.55",
            failure_task_id=200001359,
            failure_node_id=1001,
            permalink="https://example.sentry.io/PYTHON-Z",
        )
        notes = [Note(t, k) for t, k in ti.card_notes(card, [])]
        out = _os.path.join(tmp, "PYTHON-Z.png")
        res = render_overview(
            out,
            title="遥测问题 PYTHON-Z",
            subtitle="12 次 · unresolved",
            fields=[("问题号", "PYTHON-Z"), ("标题", card.title)],
            images=[],
            notes=notes,
            mermaid=True,
        )
        _eq(
            _os.path.isfile(res.path) and _os.path.getsize(res.path) > 0,
            True,
            "概览卡 PNG 产出且非空",
        )
        _eq(
            res.mermaid is not None and _os.path.isfile(res.mermaid),
            True,
            "--mermaid 产出 .mmd",
        )
        _eq(res.derived_from, "overview", "概览卡来源标记")
        _contains(notes[0].text, "beta.55", "注记带资源版本")

        # 3) 批量出图前的清理：删 png/mmd/manifest，不动 explore-csv 的 .log 与子目录
        save_manifest(tmp, manifest)
        keep_log = _os.path.join(tmp, "Explore_2026.log")
        with open(keep_log, "w", encoding="utf-8") as handle:
            handle.write("x\n")
        keep_dir = _os.path.join(tmp, "_sub")
        _os.makedirs(keep_dir, exist_ok=True)
        _eq(clear_artifacts(tmp), 3, "清掉 png + mmd + manifest")
        _eq(_os.path.isfile(keep_log), True, "清理不动 .log")
        _eq(_os.path.isdir(keep_dir), True, "清理不动子目录")
        _eq(clear_artifacts(tmp), 0, "再清一次没有可删的")
        _eq(is_default_outdir(None), True, "默认目录判定：没给按默认")
        _eq(is_default_outdir(DEFAULT_OUTDIR), True, "默认目录判定：绝对路径命中")
        _eq(is_default_outdir(tmp), False, "默认目录判定：子目录不算默认")
        _eq(should_reconcile_default_outdir(None), True, "默认目录对账：没给按默认")
        _eq(
            should_reconcile_default_outdir(DEFAULT_OUTDIR),
            True,
            "默认目录对账：绝对路径命中",
        )
        _eq(
            should_reconcile_default_outdir(tmp), False, "默认目录对账：别的目录不清"
        )
        _eq(
            should_reconcile_default_outdir(DEFAULT_OUTDIR, keep_old=True),
            False,
            "默认目录对账：--no-prune 保留旧产物时不清",
        )

        # 3b) 默认目录画完后的对账清理：保留本轮产物/输入/manifest/现场图，其余全删
        rdir = _os.path.join(tmp, "reconcile")
        _os.makedirs(_os.path.join(rdir, "images"))
        _os.makedirs(_os.path.join(rdir, "junk", "nested"))
        for name in (
            "PYTHON-K.png",
            "PYTHON-K.mmd",
            "PYTHON-OLD.png",
            "PYTHON-OLD.mmd",
            "unused.log",
            "junk/nested/x.txt",
            "images/PYTHON-K_20261109.png",
            "images/PYTHON-S_1.png",
            "images/PYTHON-OLD.png",
            "images/stray.txt",
        ):
            path = _os.path.join(rdir, name)
            _os.makedirs(_os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(b"x")
        input_path = _os.path.join(rdir, "Explore_keep.log")
        with open(input_path, "w", encoding="utf-8") as handle:
            handle.write("x\n")
        rmanifest: dict = {
            "schema": 2,
            "cases": {
                "PYTHON-K.png": {
                    "issue": "PYTHON-K",
                    "mermaid": _os.path.join(rdir, "PYTHON-K.mmd"),
                },
                "PYTHON-OLD.png": {"issue": "PYTHON-OLD"},
            },
            "images": {
                "PYTHON-K_20261109.png": {"issue": "PYTHON-K"},
                "PYTHON-OLD.png": {"issue": "PYTHON-OLD"},
            },
        }
        save_manifest(rdir, rmanifest)
        cleaned = reconcile_outdir(
            rdir,
            keep_files={"PYTHON-K.png", "PYTHON-K.mmd"},
            keep_images={"PYTHON-K_20261109.png"},
            keep_stems={"PYTHON-S"},
            keep_paths=[input_path],
            manifest=rmanifest,
        )
        _eq((cleaned.files, cleaned.dirs), (6, 2), "对账清理计数（文件/目录）")
        _eq(
            _os.path.isfile(_os.path.join(rdir, "PYTHON-K.png")),
            True,
            "对账保留本轮产物",
        )
        _eq(
            _os.path.isfile(_os.path.join(rdir, "PYTHON-OLD.png")),
            False,
            "对账删掉旧产物",
        )
        _eq(_os.path.isfile(input_path), True, "对账保留位于输出目录内的输入")
        _eq(
            _os.path.isfile(_os.path.join(rdir, "manifest.json")),
            True,
            "对账保留 manifest.json",
        )
        _eq(
            _os.path.isfile(
                _os.path.join(rdir, "images", "PYTHON-K_20261109.png")
            ),
            True,
            "对账保留本轮确认的现场图",
        )
        _eq(
            _os.path.isfile(_os.path.join(rdir, "images", "PYTHON-S_1.png")),
            True,
            "对账按 keep_stems 保留现场图",
        )
        _eq(
            _os.path.isfile(_os.path.join(rdir, "images", "PYTHON-OLD.png")),
            False,
            "对账删掉旧现场图",
        )
        _eq(
            _os.path.isdir(_os.path.join(rdir, "junk")),
            False,
            "对账递归删掉未知子目录",
        )
        _eq(
            "PYTHON-OLD.png" in rmanifest["cases"],
            False,
            "对账同步删掉被清理产物的 manifest 记录",
        )
        _eq(
            "PYTHON-OLD.png" in rmanifest["images"],
            False,
            "对账同步删掉被清理现场图的 manifest 记录",
        )

        # 4) 增量清理：只动 manifest 里记着的产物，按 issue 归属与"本次是否保留"判定
        pdir = _os.path.join(tmp, "prune")
        _os.makedirs(pdir, exist_ok=True)

        def add(record_name: str, **extra) -> None:
            for suffix in (".png", ".mmd"):
                with open(
                    _os.path.join(pdir, _os.path.splitext(record_name)[0] + suffix),
                    "wb",
                ) as handle:
                    handle.write(b"x")
            prune_manifest["cases"][record_name] = {
                "path": _os.path.join(pdir, record_name),
                **extra,
            }

        prune_manifest: dict = {"schema": 2, "cases": {}}
        kept = {"PYTHON-FF.png"}
        add("PYTHON-FF.png", issue="PYTHON-FF", origin="bulk")  # 本次保留
        add("PYTHON-AA.png", issue="PYTHON-AA", origin="bulk")  # 在集合里但被取代
        add("PYTHON-BB.png", origin="bulk")  # 归属靠文件名前缀，不在集合里
        add("PYTHON-CC_task1.png", origin="case")  # 单包画的，issue 在集合里
        add("PYTHON-DD.png", issue="PYTHON-DD", origin="bulk")  # 本次画失败
        add("Entrust_20261001.png", origin="case")  # 认不出问题号
        # 单包画的、记录里带 issue（`run_case` 一定会写）：名字虽是 `_task<id>` 也绝不能被
        # 当成批量形状删掉（实测 `PYTHON-3J_task200000005.png` 被批量清理误删）
        add("PYTHON-JJ_task9.png", issue="PYTHON-JJ", origin="case")
        # 老记录没有 origin：只能退回看名字形状，规范名（批量形状）照删
        add("PYTHON-KK.png", issue="PYTHON-KK")
        prune_manifest["cases"]["PYTHON-EE.png"] = {"issue": "PYTHON-EE"}  # 文件已不在
        prune_manifest["cases"]["..\\evil.png"] = {"issue": "PYTHON-ZZ"}  # 坏 manifest
        removed = prune_artifacts(
            pdir,
            prune_manifest,
            kept,
            issues={
                "PYTHON-AA",
                "PYTHON-CC",
                "PYTHON-FF",
                "PYTHON-JJ",
                "PYTHON-KK",
            },
            failed_issues={"PYTHON-DD"},
        )
        _eq(removed, 3, "清理：集合外一个 + 被取代的批量一个 + 无 origin 的规范名一个")
        for gone, name in (
            ("PYTHON-AA.png", "被本次重画取代的批量产物"),
            ("PYTHON-AA.mmd", "同干的 .mmd"),
            ("PYTHON-BB.png", "不在本次 issue 集合里的产物"),
            ("PYTHON-KK.png", "没有 origin 记录的规范名（只能按形状判）"),
        ):
            _eq(_os.path.isfile(_os.path.join(pdir, gone)), False, f"{name} 删掉")
        for stays, name in (
            ("PYTHON-CC_task1.png", "issue 仍在集合里的单包产物"),
            ("PYTHON-JJ_task9.png", "带 issue 记录的单包产物（不能被当成批量形状）"),
            ("PYTHON-DD.png", "本次画失败的 issue 的旧图"),
            ("PYTHON-FF.png", "本次保留的产物"),
            ("Entrust_20261001.png", "认不出问题号的产物"),
        ):
            _eq(_os.path.isfile(_os.path.join(pdir, stays)), True, f"{name} 保留")
        _eq("PYTHON-EE.png" in prune_manifest["cases"], False, "文件已不在的记录被清掉")
        _eq(
            "..\\evil.png" in prune_manifest["cases"],
            True,
            "文件名带路径分隔符的记录不动",
        )

        # 4b) 没有 manifest 记录、但名字是本工具批量形状的旧产物：也按归属清
        for unrecorded in (
            "PYTHON-GG.png",
            "PYTHON-GG.mmd",
            "PYTHON-HH.png",
            "PYTHON-II.png",
            "Entrust_20261001_old.png",
        ):
            with open(_os.path.join(pdir, unrecorded), "wb") as handle:
                handle.write(b"x")
        # HH 本次是画成 `_task1` 的：规范名上的无记录旧图属于"被本次取代"
        removed_unrecorded = prune_artifacts(
            pdir,
            prune_manifest,
            {"PYTHON-FF.png", "PYTHON-HH_task1.png"},
            issues={
                "PYTHON-AA",
                "PYTHON-CC",
                "PYTHON-FF",
                "PYTHON-HH",
                "PYTHON-II",
                "PYTHON-JJ",
            },
            failed_issues={"PYTHON-DD"},
        )
        _eq(removed_unrecorded, 2, "无记录旧产物：集合外一个 + 被取代一个")
        _eq(
            _os.path.isfile(_os.path.join(pdir, "PYTHON-GG.png")),
            False,
            "无记录、不在本次集合 → 删",
        )
        _eq(
            _os.path.isfile(_os.path.join(pdir, "PYTHON-GG.mmd")),
            False,
            "同干 .mmd 跟着删",
        )
        _eq(
            _os.path.isfile(_os.path.join(pdir, "PYTHON-HH.png")),
            False,
            "无记录、本次换了名字画 → 删（否则旧图永远占着规范名）",
        )
        _eq(
            _os.path.isfile(_os.path.join(pdir, "PYTHON-II.png")),
            True,
            "无记录、本次该画但没画出来 → 留着",
        )
        _eq(
            _os.path.isfile(_os.path.join(pdir, "Entrust_20261001_old.png")),
            True,
            "无记录、认不出问题号 → 不碰",
        )

        # 4c) 名字里带问题名（`PYTHON-JJ_Reward.png`）：认得出就照同一套规则清
        ndir = _os.path.join(tmp, "named")
        _os.makedirs(ndir, exist_ok=True)
        for unrecorded in (
            "PYTHON-JJ_Reward.png",
            "PYTHON-JJ_Reward_已修复待发版_疑似过时.png",
            "PYTHON-KK_Other.png",
        ):
            with open(_os.path.join(ndir, unrecorded), "wb") as handle:
                handle.write(b"x")
        removed_named = prune_artifacts(
            ndir,
            {"schema": 2, "cases": {}},
            set(),
            issues={"PYTHON-II"},
            failed_issues=set(),
            labels={"PYTHON-JJ": "Reward", "PYTHON-KK": "Reward"},
        )
        _eq(
            removed_named,
            2,
            "带问题名的旧产物：label 对得上的删、对不上的不碰",
        )
        _eq(
            _os.path.isfile(_os.path.join(ndir, "PYTHON-JJ_Reward.png")),
            False,
            "问题名 + 集合外 → 删",
        )
        _eq(
            _os.path.isfile(
                _os.path.join(ndir, "PYTHON-JJ_Reward_已修复待发版_疑似过时.png")
            ),
            False,
            "问题名 + 标记 + 疑似过时也认得出来",
        )
        _eq(
            _os.path.isfile(_os.path.join(ndir, "PYTHON-KK_Other.png")),
            True,
            "问题名对不上 → 当成别的来路，不碰",
        )

        # 5) 「已修复待发版」只是改名：后缀、去标记、改名搬文件、清理认得它
        from tools.drawing.lib.flow_cases import (
            RELEASE_MARK,
            artifact_issue,
            mark_suffix,
            rename_artifact,
            unmarked_name,
        )

        marked = frozenset({"PYTHON-3D"})
        _eq(mark_suffix("PYTHON-3D", marked), f"_{RELEASE_MARK}", "命中的 issue 加后缀")
        _eq(mark_suffix("PYTHON-3A", marked), "", "没命中的不加")
        _eq(mark_suffix("", marked), "", "没有 issue 身份时不加")
        _eq(
            mark_suffix("python-3d", marked),
            f"_{RELEASE_MARK}",
            "大小写归一（Sentry 编号可能小写）",
        )
        _eq(
            unmarked_name(f"PYTHON-3D_{RELEASE_MARK}.png"),
            "PYTHON-3D.png",
            "去掉标记",
        )
        _eq(
            unmarked_name(f"PYTHON-3D_{RELEASE_MARK}_疑似过时.png"),
            "PYTHON-3D_疑似过时.png",
            "去掉标记时保留「疑似过时」",
        )
        _eq(unmarked_name("PYTHON-3D.png"), "PYTHON-3D.png", "没有标记就原样返回")
        _eq(
            artifact_issue(f"PYTHON-3D_{RELEASE_MARK}.png"),
            ("PYTHON-3D", RELEASE_MARK),
            "归属仍按第一个下划线切，带标记不影响 issue 身份",
        )

        rdir = _os.path.join(tmp, "rename")
        _os.makedirs(rdir, exist_ok=True)
        rmap: dict = {"schema": 2, "cases": {}}
        old = "PYTHON-3D_疑似过时.png"
        new = f"PYTHON-3D_{RELEASE_MARK}_疑似过时.png"
        for suffix in (".png", ".mmd"):
            with open(
                _os.path.join(rdir, _os.path.splitext(old)[0] + suffix), "wb"
            ) as fh:
                fh.write(b"x")
        rmap["cases"][old] = {"issue": "PYTHON-3D", "path": _os.path.join(rdir, old)}
        _eq(rename_artifact(rdir, rmap, old, new), True, "改名成功")
        _eq(_os.path.isfile(_os.path.join(rdir, new)), True, "png 落到新名字")
        _eq(
            _os.path.isfile(_os.path.join(rdir, _os.path.splitext(new)[0] + ".mmd")),
            True,
            "同干的 .mmd 跟着改",
        )
        _eq(_os.path.isfile(_os.path.join(rdir, old)), False, "旧名字不再占着")
        _eq(
            new in rmap["cases"] and old not in rmap["cases"],
            True,
            "manifest 记录搬到新名字",
        )
        _eq(
            rename_artifact(rdir, rmap, "PYTHON-ZZ.png", "PYTHON-ZZ_new.png"),
            False,
            "旧文件不在时返回 False（让调用方照常重画）",
        )
    finally:
        _shutil.rmtree(tmp, ignore_errors=True)

    return [
        "概览卡渲染（PNG + .mmd）/ 文件名占用判据（同 issue 稳定）/ 来源标记 / "
        "整目录清理 / 按 issue 归属的增量清理 / 「已修复待发版」只改名不重画 各自有断言"
    ]


def check_tasker_observations() -> list[str]:
    """概览卡的 Tasker 观察：合成边界 + 三个现有证据包的真实校验。"""
    import json as _json
    import shutil as _shutil
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.drawing.lib.cases.pack import load_case
    from tools.drawing.lib.cases.tasker_observations import tasker_observations
    from tools.sentry.lib.telemetry_index import IssueCard

    tmp = root / "temp" / "flow" / "_selftest_tasker_observations"
    _shutil.rmtree(tmp, ignore_errors=True)
    debug = tmp / "PYTHON-SYN" / "debug"
    debug.mkdir(parents=True)
    event_id = "event-synthetic"
    (tmp / "PYTHON-SYN" / "evidence.json").write_text(
        _json.dumps(
            {
                "event": {"id": event_id, "received": "2026-11-13T11:30:20.236000Z"},
                "trace": {"markers": ["2026-11-13 19:30:19.903 TaskExplore"]},
            }
        ),
        encoding="utf-8",
    )

    def raw(stamp: str, process: str, thread: str, message: str) -> str:
        return f"[{stamp}][ERR][{process}][{thread}][Tasker.cpp][L1][MaaNS::Tasker::post_task] {message}"

    (debug / "maafw.log").write_text(
        "\n".join(
            [
                raw("2026-11-13 19:30:19.900", "Px1", "Tx1", "[entry=TaskExplore]"),
                raw("2026-11-13 19:30:19.901", "Px1", "Tx1", "Tasker not inited"),
                raw("2026-11-13 19:30:19.902", "Px2", "Tx2", "screencap failed"),
                raw("2026-11-13 19:30:19.903", "Px1", "Tx1", "re-connect failed [i=0]"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    card = IssueCard(
        "PYTHON-SYN",
        "Maa task failed: Explore",
        event_id=event_id,
        received="2026-11-13T11:30:20.236000Z",
    )
    synthetic = tasker_observations(load_case([str(debug)]), card)
    _eq(len(synthetic), 3, "合成日志保留 Tasker 与同线程重连观察")
    _contains(synthetic[0][0], "TaskExplore", "合成日志绑定同进程同线程入口")
    _contains(synthetic[0][0], "Tasker not inited", "保留框架错误")
    _contains(synthetic[1][0], "事件归属尚未确认", "不将时间相近断言为事件归属")
    _contains(synthetic[2][0], "重连失败", "只陈述同线程重连观察")
    _eq(
        tasker_observations(
            load_case([str(debug)]),
            IssueCard(
                "PYTHON-SYN",
                "Maa task failed: Explore",
                event_id="wrong",
                received=card.received,
            ),
        ),
        [],
        "event.id 不等于 card.event_id 时不产出观察",
    )
    original = (debug / "maafw.log").read_text(encoding="utf-8")
    (debug / "maafw.log").write_text(
        original
        + raw("2026-11-13 19:30:20.000", "Px1", "Tx1", "[entry=TaskExplore]")
        + "\n"
        + raw("2026-11-13 19:30:20.001", "Px1", "Tx1", "Tasker not inited")
        + "\n",
        encoding="utf-8",
    )
    ambiguous = tasker_observations(load_case([str(debug)]), card)
    _contains(ambiguous[0][0], "多个投递候选", "重复投递时不猜")
    _eq(ambiguous[0][1], "info", "重复投递为中性观察")
    _shutil.rmtree(tmp, ignore_errors=True)

    return ["事件 ID 闸门、日志 marker、跨进程隔离与重复投递均有断言"]


def check_evidence_pack_gate() -> list[str]:
    """证据包的版本门控与失败 task 定位（`--telemetry-version` 下老证据包怎么处理）。

    两条都来自实测：
    - 老包的 `evidence.json` 没有 `event.release`，版本只能从日志的「资源版本：」行取
      （PYTHON-2P 的包是 beta.61，筛的是 >=beta.68，不能拿它画流程）；
    - Sentry 只留日志尾部时，失败 task 的 `node done` 行会被截掉，`scan_tasks()` 列不出它，
      但清单里的 `failure_task_id` 仍要用来 `--task-id` 定范围（PYTHON-2P 的包只剩 5 个
      task、清单写的是 200000058）。
    """
    import json as _json
    import shutil as _shutil
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.drawing.lib.cases.version_filter import VersionFilter
    from tools.drawing.lib.flow_cases import (
        _evidence_task_id,
        _pack_version,
        _usable_evidence_case,
        load_case,
    )
    from tools.drawing.lib.cases.pack import _pick_log
    from tools.sentry.lib.telemetry_index import IssueCard

    tmp = root / "temp" / "flow" / "_selftest_pack"
    _shutil.rmtree(tmp, ignore_errors=True)
    pack = tmp / "PYTHON-ZZ"
    (pack / "debug").mkdir(parents=True)

    def raw(ts: str, msg: str) -> str:
        return f"[2026-11-08 {ts}][INF][Px1][Tx1][PipelineTask.cpp][L1][MaaNS::T] {msg}"

    def done(ts: str, name: str, tid: int) -> str:
        return raw(
            ts,
            f'PipelineTask node done [result={{"name":"{name}","node_id":1,'
            f'"reco_id":1,"completed":true}}] [task_id_={tid}]',
        )

    def nextlist(ts: str, name: str, tid: int) -> str:
        details = {
            "focus": {"name": name},
            "list": [{"name": name}],
            "name": name,
            "task_id": tid,
        }
        return raw(ts, f"[msg=Node.NextList.Starting] [details={_json.dumps(details)}]")

    def reco(ts: str, name: str) -> str:
        return raw(
            ts,
            f'reco [result={{"name":"{name}","algorithm":"OCR","box":null,'
            f'"reco_id":1,"detail":{{}}}}]',
        )

    log_lines = [
        raw("08:00:00.000", "资源版本：v1.0.0-beta.60"),
        done("08:00:01.000", "TaskMine", 200000001),
        done("08:00:02.000", "TaskOther", 200000002),
    ]
    (pack / "debug" / "maafw.log").write_text(
        "\n".join(log_lines) + "\n", encoding="utf-8"
    )
    manifest = {
        "schema": 1,
        "kind": "sentry-evidence",
        "event": {
            "id": "evt-selftest",
            # 老包没有 release：版本要从日志的「资源版本」行取
            "release": "",
            # 这个 task 不在日志的任务列表里（尾部被截断），仍要用来 --task-id 定范围
            "failure_task_id": 200000099,
        },
    }
    (pack / "evidence.json").write_text(
        _json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    try:
        case = load_case([str(pack / "debug")])
        card = IssueCard("PYTHON-ZZ")
        _eq(
            _pack_version(case),
            "v1.0.0-beta.60",
            "清单没 release 时取日志的「资源版本」行",
        )
        _eq(
            _evidence_task_id(case, card),
            (200000099, 2),
            "清单的 failure_task_id 不在任务列表里也要用来定范围",
        )

        # PYTHON-6M：MaaFwApp 事件把 failure_task_id 留成 null，但 events[].task_id 有；
        # 日志没有 node done / task start，只有 task end 的 entry 能认任务。
        zw = tmp / "PYTHON-ZW"
        (zw / "debug").mkdir(parents=True)
        (zw / "debug" / "maafw.log").write_text(
            "\n".join(
                [
                    raw(
                        "08:00:03.000",
                        'task end: [cb_detail={"entry":"TaskFactory","hash":"h",'
                        '"task_id":200000072,"uuid":"u"}] [ret=false]',
                    ),
                    raw(
                        "08:00:03.004",
                        'task start: [cb_detail={"entry":"TaskTrain","hash":"h",'
                        '"task_id":200000302,"uuid":"u"}]',
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        zw_manifest = {
            "schema": 1,
            "kind": "sentry-evidence",
            "event": {"id": "evt-zw", "received": "2026-11-08T00:00:03Z"},
            "events": [
                {"event_id": "evt-zw", "task_id": 200000072},
                {"event_id": "evt-older", "task_id": 200000001},
            ],
        }
        (zw / "evidence.json").write_text(
            _json.dumps(zw_manifest, ensure_ascii=False), encoding="utf-8"
        )
        zw_case = load_case([str(zw / "debug")])
        zw_card = IssueCard(
            "PYTHON-ZW",
            "Maa task failed: Factory at FactoryChooseNumber (recognition)",
        )
        _eq(
            _evidence_task_id(zw_case, zw_card),
            (200000072, 2),
            "failure_task_id=null 时按事件 task_id 认任务",
        )
        # 没有 events[].task_id 时仍能靠 task end 的 entry（同一条日志）。
        zw_manifest["events"] = []
        (zw / "evidence.json").write_text(
            _json.dumps(zw_manifest, ensure_ascii=False), encoding="utf-8"
        )
        _eq(
            _evidence_task_id(zw_case, zw_card),
            (200000072, 2),
            "仅有 task end 时按 entry 认任务",
        )
        _eq(
            _usable_evidence_case(
                card, case, VersionFilter.parse([">=v1.0.0-beta.68"]), allow_fetch=False
            ),
            None,
            "版本不符且不许重拉时不用这个包",
        )
        _eq(
            _usable_evidence_case(
                card, case, VersionFilter.parse(["<=v1.0.0-beta.61"]), allow_fetch=False
            ),
            case,
            "版本相符时照用",
        )
        # 清单里有 release 时优先用它（比日志的「资源版本」更贴那次事件）
        manifest["event"]["release"] = "MFA@v2.16.1+MaaAshArms@v1.0.0-beta.70"
        (pack / "evidence.json").write_text(
            _json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )
        _eq(_pack_version(case), "v1.0.0-beta.70", "清单的 event.release 优先")
        _eq(
            _usable_evidence_case(
                card, case, VersionFilter.parse([">=v1.0.0-beta.68"]), allow_fetch=False
            ),
            case,
            "清单 release 落入范围时照用",
        )

        # MXU 2.12.3 的点号 beta（v1.0.0.beta.112）就是 -beta.112：既不能当正式版，
        # 也不能因为解析不了被判成不在 >=beta.110 的范围里。
        manifest["event"]["release"] = "MXU@2.12.3+MaaAshArms@v1.0.0.beta.112"
        (pack / "evidence.json").write_text(
            _json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )
        _eq(_pack_version(case), "v1.0.0-beta.112", "MXU 点号 beta 归一为 -beta.112")
        _eq(
            _usable_evidence_case(
                card,
                case,
                VersionFilter.parse([">=v1.0.0-beta.110"]),
                allow_fetch=False,
            ),
            case,
            "点号 beta.112 命中 >=beta.110，不退概览卡",
        )
        _eq(
            _usable_evidence_case(
                card,
                case,
                VersionFilter.parse([">=v1.0.0-beta.113"]),
                allow_fetch=False,
            ),
            None,
            "点号 beta.112 不算正式版、也不落入 beta.113 之后",
        )

        # 0 字节 maafw.log 不算可用日志：批量侧才会发现"没日志"并重新取证。
        zero_pack = tmp / "PYTHON-ZERO"
        (zero_pack / "debug").mkdir(parents=True)
        (zero_pack / "debug" / "maafw.log").write_bytes(b"")
        _eq(
            _pick_log(str(zero_pack / "debug")),
            None,
            "0 字节 maafw.log 不算可用日志",
        )

        # 任务级失败（标题没有 `(节点/阶段)`，如 `Maa task failed: Replays`）：靠 `Task<label>`
        # 认任务；同一入口在日志里跑过多遍时，要挑清单里那次失败时刻附近的那一遍
        from datetime import timedelta

        from tools.drawing.lib.cases.pack import _local_time

        plain = IssueCard("PYTHON-ZY", "Maa task failed: Replays")
        _eq(plain.label, "Replays", "任务级失败的 label")
        _eq(plain.node_name, "", "任务级失败没有节点名")

        base = _local_time("2026-11-08T00:00:05Z")
        assert base is not None

        def stamp(offset_seconds: int) -> str:
            return (base + timedelta(seconds=offset_seconds)).strftime("%H:%M:%S.%f")[
                :-3
            ]

        zy = tmp / "PYTHON-ZY"
        (zy / "debug").mkdir(parents=True)
        (zy / "debug" / "maafw.log").write_text(
            "\n".join(
                [
                    nextlist(stamp(-15), "TaskReplays", 200000098),
                    reco(stamp(-5), "ReplaysBranchFormation"),
                    nextlist(stamp(2), "ReplaysBranchFormation", 200000098),
                    # 同一入口 10 分钟后又跑了一遍（重开一局）：不该被当成这次失败
                    nextlist(stamp(600), "TaskReplays", 200000097),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (zy / "evidence.json").write_text(
            _json.dumps(
                {
                    "schema": 1,
                    "kind": "sentry-evidence",
                    "event": {"id": "evt-zy", "received": "2026-11-08T00:00:05Z"},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        _eq(
            _evidence_task_id(load_case([str(zy / "debug")]), plain),
            (200000098, 2),
            "任务级失败按 Task<label> 认任务，且挑失败时刻附近那次",
        )
    finally:
        _shutil.rmtree(tmp, ignore_errors=True)

    return [
        "老包版本取日志「资源版本」/ 清单 release 优先 / 版本不符退包 / 截断包的失败 task 靠清单定位 / "
        "failure_task_id=null 时按 events[].task_id 与 task end entry 定位 / "
        "任务级失败按 Task<label> 与失败时刻认任务 各有断言"
    ]


def check_local_release_assist() -> list[str]:
    """本地 release 辅助只按**内容**认同一次运行（不按时间、不按文件名）。

    实测的坑：本地轮转日志的文件名是"轮转时刻"不是内容区间，同一小时里两份日志都可能盖住
    同一个时刻——按时间挑就会挑错。这里把"同一时刻、同 task 号、不同内容"的两份日志摆在一起，
    断言只会挑内容逐字对得上的那份；两份都对得上时认不出就不猜（返回 None）。
    """
    import os as _os
    import shutil as _shutil
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.drawing.lib.cases.local_release import LocalRelease
    from tools.drawing.lib.cases.pack import load_case

    tmp = root / "temp" / "flow" / "_selftest_local"
    _shutil.rmtree(tmp, ignore_errors=True)
    pack_dir = tmp / "pack" / "PYTHON-ZZ" / "debug"
    release_debug = tmp / "release" / "debug"
    pack_dir.mkdir(parents=True)
    release_debug.mkdir(parents=True)
    (release_debug / "vision").mkdir()
    (release_debug / "on_error").mkdir()

    def raw(ts: str, msg: str, px: str = "Px1") -> str:
        return (
            f"[2026-11-09 {ts}][INF][{px}][Tx1][PipelineTask.cpp][L1][MaaNS::T] {msg}"
        )

    def done(ts: str, name: str, tid: int, px: str = "Px1") -> str:
        return raw(
            ts,
            f'PipelineTask node done [result={{"name":"{name}","node_id":1,'
            f'"reco_id":1,"completed":true}}] [task_id_={tid}]',
            px=px,
        )

    def timeout(ts: str, node: str) -> str:
        return raw(
            ts,
            f"Task timeout [pretask.name={node}] [duration_since(start_clock)=21140ms]",
        )

    pack_lines = [
        done("10:00:10.000", "TaskMine", 200000001),
        done("10:00:20.000", "MineStep", 200000001),
        timeout("10:00:30.000", "NodeX"),
    ]
    (pack_dir / "maafw.log").write_text("\n".join(pack_lines) + "\n", encoding="utf-8")
    # 同一时刻、同 task 号，但内容不是这次运行：名字/内容都不同
    (release_debug / "maafw.log").write_text(
        "\n".join(
            [
                done("10:00:10.000", "TaskOther", 200000001),
                done("10:00:20.000", "OtherStep", 200000001),
                timeout("10:00:30.000", "NodeY"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    # 内容逐字相同的那份：文件名看起来更旧，也必须是它
    true_log = release_debug / "maafw.bak.2026.11.09-11.00.00.000.log"
    true_log.write_text(
        "\n".join(pack_lines + [done("10:00:40.000", "MineEnd", 200000001)]) + "\n",
        encoding="utf-8",
    )
    # 本机面板日志：只有产生这个事件的那台机器会打这一行
    event_id = "0123456789abcdef0123456789abcdef"
    panel = tmp / "release" / "logs"
    panel.mkdir()
    (panel / "log-20261109.log").write_text(
        "[2026-11-09 10:00:30.000][INF] [cfg=Default][inst=配置 1/default][src=Worker]"
        f" [op=ExecuteTaskQueue] [Telemetry] 失败事件已加入发送队列：event_id={event_id}\n",
        encoding="utf-8",
    )
    try:
        local = LocalRelease.discover(str(tmp / "release"))
        _eq(local is not None, True, "本地 release 可发现")
        if local is None:
            raise CheckFailure("本地 release 没被发现")
        _eq(
            local.panel_event(event_id) is not None,
            True,
            "面板日志能按 event_id 查到这条失败",
        )
        pack = load_case([str(pack_dir)])
        run = local.find(pack, 200000001)
        _eq(run is not None, True, "内容对得上就认出来")
        if run is not None:
            _eq(
                _os.path.basename(run.log_path),
                true_log.name,
                "挑内容逐字相同的那份，不按文件名/时间",
            )
            _eq(bool(run.vision_dir), True, "同目录的 vision 一并带上")

        # 给了本机事件号也照样按内容认：不因为事件号就跳过对账
        with_event = local.find(pack, 200000001, event_id=event_id)
        _eq(
            with_event is not None
            and _os.path.basename(with_event.log_path) == true_log.name,
            True,
            "事件号 + 内容都对上 → 认同一份",
        )

        # 只有时间与 task 号相同、内容不同的包：不许认（另一个用户同一时刻的运行）
        other_pack = tmp / "pack2" / "PYTHON-YY" / "debug"
        other_pack.mkdir(parents=True)
        (other_pack / "maafw.log").write_text(
            "\n".join(
                [
                    done("10:00:11.000", "TaskNope", 200000001),
                    done("10:00:21.000", "NopeStep", 200000001),
                    timeout("10:00:31.000", "NodeNope"),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        _eq(
            local.find(load_case([str(other_pack)]), 200000001),
            None,
            "时间和 task 号相同、行对不上 → 不参与",
        )
        _eq(
            local.find(load_case([str(other_pack)]), 200000001, event_id=event_id),
            None,
            "事件号在本机但行对不上 → 也不参与",
        )

        # 两份本地日志都与包里逐字相同 → 认不出是哪一次，返回 None（不猜）
        (release_debug / "maafw.bak.2026.11.09-12.00.00.000.log").write_text(
            "\n".join(pack_lines) + "\n", encoding="utf-8"
        )
        ambiguous = LocalRelease.discover(str(tmp / "release"))
        assert ambiguous is not None
        _eq(ambiguous.find(pack, 200000001), None, "两份都对得上时不猜")

        # 共享 trace：包的失败行属于另一个任务，目标任务只在更早轮转掉的那份里
        shared_pack = tmp / "shared" / "PYTHON-SH" / "debug"
        shared_pack.mkdir(parents=True)
        other_task_lines = [
            done("10:10:10.000", "TaskA", 200000002),
            done("10:10:20.000", "AStep", 200000002),
            timeout("10:10:30.000", "NodeA"),
        ]
        (shared_pack / "maafw.log").write_text(
            "\n".join(other_task_lines) + "\n", encoding="utf-8"
        )
        release2 = tmp / "release2" / "debug"
        release2.mkdir(parents=True)
        (release2 / "maafw.log").write_text(
            "\n".join(other_task_lines) + "\n", encoding="utf-8"
        )
        rotated = release2 / "maafw.bak.2026.11.09-10.20.00.000.log"
        rotated.write_text(
            "\n".join(
                [
                    other_task_lines[0],
                    other_task_lines[1],
                    done("10:10:40.000", "BStep", 200000099),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        local2 = LocalRelease.discover(str(tmp / "release2"))
        assert local2 is not None
        shared_case = load_case([str(shared_pack)])
        by_task = local2.find(shared_case, 200000099)
        _eq(by_task is not None, True, "给了 task 就只认含这个 task 的日志")
        if by_task is not None:
            _eq(
                _os.path.basename(by_task.log_path),
                rotated.name,
                "失败行属于别的任务时按 task 归属挑，不按失败行锚定",
            )
        whole_pack = local2.find(shared_case)
        _eq(
            whole_pack is not None
            and _os.path.basename(whole_pack.log_path) == "maafw.log",
            True,
            "没给 task 时仍按失败行锚定（旧行为不变）",
        )

        # 多个根一起用（`--local-release` 可重复，默认根叠加）：根之间不分先后，仍只按内容认
        from tools.drawing.lib.cases.local_release import LocalReleases

        release3 = tmp / "release3" / "debug"
        release3.mkdir(parents=True)
        (release3 / "maafw.log").write_text(
            "\n".join([done("12:00:00.000", "TaskOther", 200000777)]) + "\n",
            encoding="utf-8",
        )
        both = LocalReleases.discover([str(tmp / "release2"), str(tmp / "release3")])
        _eq(both is not None, True, "多个本地 release 根可以一起参与")
        if both is not None:
            _eq(
                [entry.root for entry in both.releases],
                [
                    _os.path.abspath(str(tmp / "release2")),
                    _os.path.abspath(str(tmp / "release3")),
                ],
                "给的根都记下来了（叠加，不是替换）",
            )
            multi = both.find(shared_case, 200000099)
            _eq(
                multi is not None and _os.path.basename(multi.log_path) == rotated.name,
                True,
                "多根时仍按内容认，不按根的顺序",
            )
            _eq(len(both.logs()) >= 3, True, "多根的日志合并参与对账")
            # 同一份运行被两个根各存一份：算同一次，不判歧义
            (release3 / rotated.name).write_text(
                rotated.read_text(encoding="utf-8"), encoding="utf-8"
            )
            copied = LocalReleases.discover(
                [str(tmp / "release2"), str(tmp / "release3")]
            )
            assert copied is not None
            again = copied.find(shared_case, 200000099)
            _eq(
                again is not None and _os.path.basename(again.log_path) == rotated.name,
                True,
                "两个根装着同一份日志时照用，不判成歧义",
            )

        # PYTHON-57：task_id 跨任务复用。同一天 08:23 的 TaskMaintenance 与 20:59 的
        # TaskFeidu 都是 200000004；只按 task 号会选中维修会那份旧日志。
        reuse = tmp / "reuse" / "debug"
        reuse.mkdir(parents=True)
        (tmp / "reuse" / "logs").mkdir()
        event57 = "1380b7666fd349ac8ae19a1ed1e0774c"
        (tmp / "reuse" / "logs" / "log-20261201.log").write_text(
            "[2026-12-01 21:10:57.933][INF] [Telemetry] 失败事件已加入发送队列："
            f"event_id={event57}\n",
            encoding="utf-8",
        )
        generic = "[2026-12-01 09:00:00.000][INF][Px1][Tx1][Controller.cpp][L1] controller create ok"

        def task_start(ts: str, entry_name: str, tid: int, px: str) -> str:
            return raw(
                ts,
                f'task start: [cb_detail={{"entry":"{entry_name}","hash":"h",'
                f'"task_id":{tid},"uuid":"u"}}]',
                px=px,
            )

        reuse_pack = tmp / "pack3" / "PYTHON-57" / "debug"
        reuse_pack.mkdir(parents=True)
        shared = done("21:10:57.000", "BaseProbeHome", 200000004, "Px8")
        feidu_lines = [
            task_start("20:59:12.668", "TaskFeidu", 200000004, "Px9"),
            generic,
            shared,
            done("21:10:57.500", "FeiduBranchHome", 200000004, "Px9"),
        ]
        (reuse_pack / "maafw.log").write_text(
            "\n".join(feidu_lines) + "\n", encoding="utf-8"
        )
        wrong = reuse / "maafw.bak.2026.12.01-20.59.12.445.log"
        wrong.write_text(
            "\n".join(
                [
                    task_start("08:23:53.430", "TaskMaintenance", 200000004, "Px8"),
                    generic,
                    shared,
                    done("08:24:00.000", "MaintenanceClickFinish", 200000004, "Px8"),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (reuse / "maafw.log").write_text(
            "\n".join(feidu_lines) + "\n", encoding="utf-8"
        )
        reuse_local = LocalRelease.discover(str(tmp / "reuse"))
        assert reuse_local is not None
        reuse_case = load_case([str(reuse_pack)])
        picked = reuse_local.find(
            reuse_case, 200000004, entry="TaskFeidu", event_id=event57
        )
        _eq(
            picked is not None and _os.path.basename(picked.log_path) == "maafw.log",
            True,
            "同 task_id 跨任务复用时按入口挑对日志（PYTHON-57）",
        )
        other_entry = reuse_local.find(
            reuse_case, 200000004, entry="TaskMaintenance", event_id=event57
        )
        _eq(
            other_entry is not None
            and _os.path.basename(other_entry.log_path) == wrong.name,
            True,
            "入口不同会选中另一份，证明不是只按 task 号",
        )
    finally:
        _shutil.rmtree(tmp, ignore_errors=True)

    return [
        "本地 release 按内容认运行 / 同时间同 task 不同内容不算 / 两份都对得上不猜 / "
        "共享 trace 时按 task 归属而不是失败行锚定 / 同 task 号跨任务按入口分辨 各有断言"
    ]


def check_incremental_trace() -> list[str]:
    """增量绘制的分步摘要：代码摘要只认代码、数据步只认数据、理由要点到是哪一步。

    判据来自实测需求：改绘图脚本时"哪些图要重画"不能靠人判。这里只验纯逻辑
    （不渲染、不联网、不读真实 temp）：

    - 代码摘要按规范化 AST 算，改注释 / docstring 不算改代码；
    - 时间窗、注记要进 `options` 摘要（旧的 manifest 指纹把这两项漏掉了，改了不重画）；
    - 实现步变了不算"数据变了"，注记变了才算，且理由点到那一步。
    """
    import os as _os
    import shutil as _shutil
    from datetime import datetime as _datetime
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.drawing.lib.flow_cases import (
        module_digest,
        parse_signature,
        raster_signature,
    )
    from tools.drawing.lib.flow_from_log import FlowOptions, Note
    from tools.drawing.lib.flowlog.trace import (
        STAGE_ORDER,
        canonical,
        notes_payload,
        options_payload,
        reason_of,
        same_data,
        stage_digest,
        trace_of,
    )

    tmp = _os.path.join(str(root), "temp", "flow", "_selftest_trace")
    _shutil.rmtree(tmp, ignore_errors=True)
    _os.makedirs(tmp, exist_ok=True)
    try:

        def write(name: str, text: str) -> str:
            path = _os.path.join(tmp, name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            return path

        plain = write("plain.py", "def f(x):\n    return x + 1\n")
        documented = write(
            "documented.py",
            '"""模块说明。"""\n\n\ndef f(x):\n    """函数说明。"""\n    return x + 1  # 尾注释\n',
        )
        changed = write("changed.py", "def f(x):\n    return x + 2\n")
        _eq(
            module_digest(plain) == module_digest(documented),
            True,
            "只差注释/docstring 的源码摘要相同",
        )
        _eq(
            module_digest(plain) != module_digest(changed), True, "改一个字面量摘要就变"
        )
        broken = write("broken.py", "def f(:\n")
        _eq(
            module_digest(broken) == module_digest(broken),
            True,
            "语法不完整的文件不抛异常、摘要稳定",
        )
        _eq(parse_signature() != raster_signature(), True, "读取实现与绘制实现分别记账")

        base = FlowOptions(task_id=200000001)
        window = FlowOptions(task_id=200000001, t_from=_datetime(2026, 11, 1, 8, 0, 0))
        annotated = FlowOptions(task_id=200000001, extra_notes=[("提示", "info")])
        _eq(
            stage_digest(options_payload(base))
            != stage_digest(options_payload(window)),
            True,
            "时间窗变化改 options 摘要",
        )
        _eq(
            stage_digest(options_payload(base))
            != stage_digest(options_payload(annotated)),
            True,
            "注记变化改 options 摘要",
        )
        _eq(
            notes_payload([Note("a", "fail")]),
            [["a", "fail"]],
            "注记载荷是 (文本, 颜色)",
        )
        _eq(
            canonical({"b": 1, "a": (2, [3])}),
            {"a": [2, [3]], "b": 1},
            "规范化：键排序、元组转列表",
        )

        full = {name: f"v-{name}" for name in STAGE_ORDER}
        _eq(
            same_data(full, dict(full, parse_impl="x", raster_impl="y")),
            True,
            "实现步变了不算数据变",
        )
        _eq(same_data(full, dict(full, notes="x")), False, "注记变了算数据变")
        _eq(
            same_data(full, dict(full, repo="x")),
            True,
            "仓库状态变了不算数据变（只多读一遍日志核对标记）",
        )
        _eq(reason_of(full, dict(full, notes="x")), "注记变了", "理由点到那一步")
        _eq(
            reason_of(full, dict(full, repo="x")),
            "仓库状态变了（只影响「疑似过时」标记）",
            "只改了仓库状态时理由说清是它",
        )
        _eq(
            reason_of(full, dict(full, raster_impl="x")),
            "绘制实现变了",
            "绘制实现变了优先报",
        )
        _eq(reason_of({}, full), "没有旧记录", "没有旧记录")
        _eq(trace_of(full) == trace_of(dict(full)), True, "合成 sha 稳定")
        _eq(
            trace_of(full) != trace_of(dict(full, notes="x")),
            True,
            "任一阶段变了合成 sha 就变",
        )
    finally:
        _shutil.rmtree(tmp, ignore_errors=True)

    return [
        "代码摘要去注释 / 时间窗与注记进 options / 数据步判定 / 理由与合成 sha 各自有断言"
    ]


def check_scene_images() -> list[str]:
    """现场图导出：名字带问题名、日志包来源加后缀、按失败时刻挑图、清理只动自己的记录。

    需求是"遥测拉下来的现场图别散在 `temp/evidence/<ID>/debug/on_error/<run_id>/` 里，
    在 flow 产出目录留一份稳定名字的副本；遥测没图时用补充日志包里的命中图兜底"。
    这里只用合成目录（不读真实 `temp/evidence`、不渲染、不联网）。
    """
    import os as _os
    import shutil as _shutil
    import time as _time
    from datetime import datetime as _datetime
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.drawing.lib.cases.scene import (
        export_scene,
        export_local_scene,
        local_scene_filename,
        prune_scene,
        scene_dir,
        scene_entries,
        scene_filename,
        select_scene,
    )
    from tools.drawing.lib.flow_from_log import FlowResult, MediaEntry
    from tools.drawing.lib.flowlog.media import export_scene_images

    tmp = root / "temp" / "flow" / "_selftest_scene"
    _shutil.rmtree(tmp, ignore_errors=True)
    on_error = tmp / "pack" / "PYTHON-ZZ" / "debug" / "on_error"
    on_error.mkdir(parents=True)
    # 同一个 issue 的两次失败：10:00:05 那次两个节点同秒抓图，11:00:00 另一次
    for name, blob in (
        ("2026.11.09-10.00.05.100_NodeA.png", b"a" * 16),
        ("2026.11.09-10.00.05.900_NodeB.png", b"b" * 16),
        ("2026.11.09-11.00.00.000_NodeC.png", b"c" * 16),
    ):
        (on_error / name).write_bytes(blob)

    _eq(scene_filename("PYTHON-3B", "Reward"), "PYTHON-3B_Reward.png", "遥测来的图名")
    _eq(
        scene_filename("PYTHON-3B", "Reward", from_pack=True),
        "PYTHON-3B_Reward_日志包.png",
        "日志包来的图加 _日志包",
    )
    _eq(
        scene_filename("PYTHON-1E", "Gift", from_pack=True, clock="20261109-173719"),
        "PYTHON-1E_Gift_日志包_20261109-173719.png",
        "多张时追加抓图时刻",
    )

    entries = scene_entries(str(on_error))
    _eq(
        [name for _ts, name, _entry in entries],
        ["NodeA", "NodeB", "NodeC"],
        "按时刻枚举",
    )
    when = _datetime(2026, 11, 9, 10, 0, 6)
    picked = select_scene(entries, when, "NodeB")
    _eq(
        [entry.member.rsplit("_", 1)[-1] for entry in picked],
        ["NodeB.png", "NodeA.png"],
        "同批两张都取、失败节点排第一；另一小时的失败不跟进来",
    )
    _eq(
        len(select_scene(entries, _datetime(2026, 11, 9, 10, 0, 0))),
        2,
        "用失败时刻夹住批次",
    )
    _eq(
        select_scene(entries, None)[0].member.endswith("NodeC.png"),
        True,
        "不知道失败时刻时只取最新那张",
    )
    _eq(
        select_scene(entries, _datetime(2026, 11, 9, 10, 0, 6), "NodeB", max_gap=60)[
            0
        ].member.rsplit("_", 1)[-1],
        "NodeB.png",
        "15 分钟以内的图照常挑",
    )
    _eq(
        select_scene(entries, _datetime(2026, 11, 9, 22, 0, 0), max_gap=900),
        [],
        "画的可能是历史那一次：离失败时刻太远的图不采用（宁可不导）",
    )

    manifest: dict = {}
    written = export_scene(
        str(tmp),
        manifest,
        issue="PYTHON-ZZ",
        label="Mine",
        entries=[(entry, True) for entry in picked],
    )
    _eq(
        written,
        [
            "PYTHON-ZZ_Mine_日志包_20261109-100005.png",
            "PYTHON-ZZ_Mine_日志包_20261109-100005-2.png",
        ],
        "同秒两张按序号区分，节点名优先的那张拿不带序号的名字",
    )
    _eq(
        (manifest["images"][written[0]]["from"] or "").endswith("NodeB.png"),
        True,
        "记录里的 from 是来源成员名",
    )
    _eq(
        _os.path.isfile(_os.path.join(scene_dir(str(tmp)), written[0])),
        True,
        "图真的落到 images/ 下",
    )
    first = _os.path.join(scene_dir(str(tmp)), written[0])
    before = _os.path.getmtime(first)
    _time.sleep(0.01)
    again = export_scene(
        str(tmp),
        manifest,
        issue="PYTHON-ZZ",
        label="Mine",
        entries=[(entry, True) for entry in picked],
    )
    _eq(again, written, "重导得到同一组名字")
    _eq(_os.path.getmtime(first) == before, True, "内容一样就不重写（mtime 不动）")
    _eq(
        {rec["source"] for rec in manifest["images"].values()},
        {"pack"},
        "记录里标了来源是日志包",
    )

    # 单包（origin=case）导出的图：issue 在集合里、这一轮导的是别的图名，也**不动**
    # （与产物清理同一取舍：用户按某次运行单独导的那张删了就找不回来）
    solo_name = "PYTHON-ZZ_Mine_case.png"
    solo = _os.path.join(scene_dir(str(tmp)), solo_name)
    with open(solo, "wb") as handle:
        handle.write(b"s" * 8)
    manifest["images"][solo_name] = {
        "issue": "PYTHON-ZZ",
        "label": "Mine",
        "source": "pack",
        "origin": "case",
        "sha256": "0" * 64,
        "size": 8,
        "from": "manual",
    }
    _eq(
        prune_scene(
            str(tmp), manifest, set(again), issues={"PYTHON-ZZ"}, keep_issues=set()
        ),
        0,
        "单包导出的现场图不因批量这一轮换了图名就被删",
    )
    _eq(_os.path.isfile(solo), True, "单包那张还在")
    # 后面的"全删"断言按批量那两张算：把这条单包记录清掉再继续
    _os.remove(solo)
    manifest["images"].pop(solo_name, None)

    # 没有记录、但名字正好是本工具现场图命名的旧文件（manifest 被另一轮覆盖过）：按归属删；
    # 用户自己放的别的文件不碰
    stray = _os.path.join(scene_dir(str(tmp)), "PYTHON-ZZ_Mine.png")
    with open(stray, "wb") as handle:
        handle.write(b"z" * 8)
    with open(_os.path.join(scene_dir(str(tmp)), "note.txt"), "wb") as handle:
        handle.write(b"n")
    _eq(
        prune_scene(
            str(tmp), manifest, set(again), issues={"PYTHON-ZZ"}, keep_issues=set()
        ),
        1,
        "没有记录、但名字是本工具现场图命名的旧文件也按归属删",
    )
    _eq(
        prune_scene(str(tmp), manifest, set(), issues={"PYTHON-ZZ"}, keep_issues=set()),
        0,
        "这一轮没导出图就保住上一轮的那几张",
    )
    _eq(
        prune_scene(str(tmp), manifest, set(again), issues=set(), keep_issues=set()),
        len(again),
        "issue 不在本次集合就删",
    )
    _eq(
        [
            name
            for name in _os.listdir(scene_dir(str(tmp)))
            if name.lower().endswith(".png")
        ],
        [],
        "图删干净",
    )
    _eq(manifest["images"], {}, "记录一起清掉")

    # 本地任务失败现场图：名字跟流程图产物的 stem 一致（不拼问题号、不带 _日志包），
    # 多张追加抓图时刻、同秒加序号；manifest 记 issue/label 为空并补 task_id/px/entry。
    from tools.drawing.lib.cases.cli import (
        BATCH_START_CONFIRM_THRESHOLD,
        _mismatch_refetch_allowed,
        batch_confirm_required,
        start_groups,
        task_window,
    )
    from tools.drawing.lib.flowlog.logparse import TaskRef
    from tools.drawing.lib.cases.pack import Case as _Case
    from types import SimpleNamespace as _SimpleNamespace

    _eq(
        local_scene_filename("TaskFactory_task200000004_px26132_命中日志"),
        "TaskFactory_task200000004_px26132_命中日志.png",
        "本地现场图名跟流程图 stem",
    )
    _eq(
        local_scene_filename(
            "TaskFactory_task200000004_px26132_命中日志", "20261109-173719"
        ),
        "TaskFactory_task200000004_px26132_命中日志_20261109-173719.png",
        "本地多张时追加抓图时刻",
    )
    local_root = tmp / "local"
    local_manifest: dict = {}
    local_written = export_local_scene(
        str(local_root),
        local_manifest,
        stem="TaskFactory_task200000004_px26132_命中日志",
        entries=picked,
        task_id=200000004,
        px="Px26132",
        entry="TaskFactory",
    )
    _eq(
        local_written,
        [
            "TaskFactory_task200000004_px26132_命中日志_20261109-100005.png",
            "TaskFactory_task200000004_px26132_命中日志_20261109-100005-2.png",
        ],
        "本地同秒两张按序号区分",
    )
    local_record = local_manifest["images"][local_written[0]]
    _eq(
        (
            local_record["issue"],
            local_record["label"],
            local_record["source"],
            local_record["origin"],
            local_record["task_id"],
            local_record["px"],
            local_record["entry"],
        ),
        ("", "", "pack", "case", 200000004, "Px26132", "TaskFactory"),
        "本地现场图记录带 task_id/px/entry，issue/label 为空",
    )
    local_first = _os.path.join(scene_dir(str(local_root)), local_written[0])
    local_before = _os.path.getmtime(local_first)
    _time.sleep(0.01)
    local_again = export_local_scene(
        str(local_root),
        local_manifest,
        stem="TaskFactory_task200000004_px26132_命中日志",
        entries=picked,
        task_id=200000004,
        px="Px26132",
        entry="TaskFactory",
    )
    _eq(local_again, local_written, "本地图重导得到同一组名字")
    _eq(
        _os.path.getmtime(local_first) == local_before,
        True,
        "本地图内容一样就不重写（mtime 不动）",
    )

    # flow 的现场图复制：单张 `<stem>.png`；多张按抓图时刻加 `_YYYYMMDD-HHMMSS`，同秒 `-2`；
    # 同名同 sha 不重写，内容不同直接覆盖（flow 没有 manifest，不为别的输入让路）。
    flow_images = tmp / "flow-images"
    flow_single = export_scene_images(str(flow_images), "FlowStem", [picked[0]])
    _eq(flow_single, ["FlowStem.png"], "flow 单张现场图名")
    flow_path = _os.path.join(scene_dir(str(flow_images)), flow_single[0])
    flow_before = _os.path.getmtime(flow_path)
    _time.sleep(0.01)
    _eq(
        export_scene_images(str(flow_images), "FlowStem", [picked[0]]),
        flow_single,
        "flow 重导同一组名字",
    )
    _eq(
        _os.path.getmtime(flow_path) == flow_before,
        True,
        "flow 同名同 sha 不重写（mtime 不动）",
    )
    _eq(
        export_scene_images(str(flow_images), "FlowMulti", picked),
        [
            "FlowMulti_20261109-100005.png",
            "FlowMulti_20261109-100005-2.png",
        ],
        "flow 多张同秒加序号",
    )
    replacement = MediaEntry(
        member="2026.11.09-11.00.00.000_NodeC.png", data=b"c" * 16
    )
    _eq(
        export_scene_images(str(flow_images), "FlowStem", [replacement]),
        ["FlowStem.png"],
        "flow 内容不同沿用同名覆盖",
    )
    _eq(
        open(flow_path, "rb").read() == b"c" * 16,
        True,
        "flow 内容不同确实覆盖",
    )
    _eq(
        FlowResult(
            path="x",
            mermaid=None,
            width=0,
            height=0,
            steps=0,
            boxes=0,
            rounds=0,
        ).scene_images,
        [],
        "FlowResult.scene_images 默认空",
    )

    _eq(BATCH_START_CONFIRM_THRESHOLD, 3, "常规 CI 启动数阈值是 3")
    _eq(batch_confirm_required(3), False, "3 次启动不打断")
    _eq(batch_confirm_required(4), True, "超过 3 次启动要求确认")
    groups = start_groups(
        [
            TaskRef(
                "Px2",
                2,
                first_ts=_datetime(2026, 1, 1, 0, 10),
                last_ts=_datetime(2026, 1, 1, 0, 20),
            ),
            TaskRef(
                "Px1",
                1,
                first_ts=_datetime(2026, 1, 1, 0, 1),
                last_ts=_datetime(2026, 1, 1, 0, 2),
            ),
            TaskRef(
                "Px1",
                3,
                first_ts=_datetime(2026, 1, 1, 0, 3),
                last_ts=_datetime(2026, 1, 1, 0, 4),
            ),
        ]
    )
    _eq(
        groups,
        [
            ("Px1", _datetime(2026, 1, 1, 0, 1), _datetime(2026, 1, 1, 0, 4), 2),
            ("Px2", _datetime(2026, 1, 1, 0, 10), _datetime(2026, 1, 1, 0, 20), 1),
        ],
        "按 px 归并启动数并算时间范围",
    )
    window_tasks = [
        TaskRef(
            "Px1",
            1,
            first_ts=_datetime(2026, 1, 1, 0, 1),
            last_ts=_datetime(2026, 1, 1, 0, 2),
        ),
        TaskRef(
            "Px1",
            2,
            first_ts=_datetime(2026, 1, 1, 0, 3),
            last_ts=_datetime(2026, 1, 1, 0, 4),
        ),
    ]
    _eq(
        task_window(window_tasks[0], window_tasks),
        (_datetime(2026, 1, 1, 0, 1), _datetime(2026, 1, 1, 0, 3)),
        "本地任务失败判定窗口到同进程下一个任务开始",
    )

    # 错配重拉的门槛：只有默认 temp/evidence 根 + 在线 + 允许拉取 + 本轮没拉过才重拉；
    # 其它组合都拒绝并给出原因。`_in_default_evidence_root` 只比较路径前缀，目录不必真实存在。
    _eq(
        _mismatch_refetch_allowed(
            _SimpleNamespace(short_id="PYTHON-T"),
            _Case(
                label="T",
                root=str(root / "temp" / "evidence" / "PYTHON-T" / "debug"),
            ),
            fetch_evidence=True,
            telemetry_offline=False,
            sentry_down=False,
            fetched=set(),
        ),
        (True, ""),
        "错配重拉：默认根允许",
    )
    allowed, reason = _mismatch_refetch_allowed(
        _SimpleNamespace(short_id="PYTHON-T"),
        _Case(
            label="T",
            root=str(root / "temp" / "elsewhere" / "PYTHON-T" / "debug"),
        ),
        fetch_evidence=True,
        telemetry_offline=False,
        sentry_down=False,
        fetched=set(),
    )
    _eq(
        (allowed, bool(reason), "--evidence-dir" in reason),
        (False, True, True),
        "错配重拉：非默认根拒绝并说明改不到它",
    )
    for overrides, label in (
        ({"fetch_evidence": False}, "没开 --fetch-evidence"),
        ({"telemetry_offline": True}, "离线"),
        ({"sentry_down": True}, "Sentry 不可用"),
        ({"fetched": {"PYTHON-T"}}, "本轮已拉过"),
    ):
        options = dict(
            fetch_evidence=True,
            telemetry_offline=False,
            sentry_down=False,
            fetched=set(),
        )
        options.update(overrides)
        allowed, reason = _mismatch_refetch_allowed(
            _SimpleNamespace(short_id="PYTHON-T"),
            _Case(
                label="T",
                root=str(root / "temp" / "evidence" / "PYTHON-T" / "debug"),
            ),
            **options,
        )
        _eq((allowed, bool(reason)), (False, True), f"错配重拉：{label} 拒绝并给原因")

    _shutil.rmtree(tmp, ignore_errors=True)

    return [
        "名字带问题名 / 日志包来源加后缀 / 按失败时刻挑同批图 / 同秒加序号 / "
        "内容没变不重写 / 清理按归属且保住没导出的那几张 / "
        "本地任务现场图命名与记录 / 多次启动确认阈值 / 错配重拉的门槛 各有断言"
        " / flow 的现场图复制（单张/多张/同秒/幂等/覆盖） 各有断言"
    ]


def check_latest_selection() -> list[str]:
    """`latest` 的本地任务选择：任务收尾、失败判定、任务名匹配、最近一次/整条任务链。

    只测纯选择逻辑，不渲染图片。合成日志里不放真实 `temp/` 数据；现场图只建文件名，
    用来覆盖“日志没有 task end 时按任务窗口内的 on_error 判断失败”这条兜底。
    """
    import shutil as _shutil
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.drawing.lib.flowlog.logparse import scan_tasks
    from tools.drawing.lib.cases.pack import load_case, task_name_of
    from tools.drawing.lib.flow_from_log import FlowOptions
    from tools.drawing.lib.latest import (
        collect_candidates,
        discover_logs,
        pick_candidates,
        task_matches,
    )

    tmp = root / "temp" / "flow" / "_selftest_latest"
    _shutil.rmtree(tmp, ignore_errors=True)
    debug = tmp / "debug"
    (debug / "on_error").mkdir(parents=True)

    def raw(ts: str, msg: str, px: str = "Px1") -> str:
        return f"[2026-01-01 {ts}][INF][{px}][Tx1][PipelineTask.cpp][L1][MaaNS::T] {msg}"

    def start(ts: str, entry_name: str, tid: int, px: str = "Px1") -> str:
        return raw(
            ts,
            f'task start: [cb_detail={{"entry":"{entry_name}","hash":"h",'
            f'"task_id":{tid},"uuid":"u"}}]',
            px,
        )

    def done(ts: str, name: str, tid: int, px: str = "Px1") -> str:
        return raw(
            ts,
            f'PipelineTask node done [result={{"name":"{name}","node_id":1,'
            f'"reco_id":1,"completed":true}}] [task_id_={tid}]',
            px,
        )

    def end(ts: str, entry_name: str, tid: int, ret: bool, px: str = "Px1") -> str:
        return raw(
            ts,
            f'task end: [cb_detail={{"entry":"{entry_name}","hash":"h",'
            f'"task_id":{tid},"uuid":"u"}}] [ret={str(ret).lower()}]',
            px,
        )

    main_log = debug / "maafw.log"
    main_log.write_text(
        "\n".join(
            [
                start("09:00:00.000", "TaskGift", 1),
                done("09:00:01.000", "GiftClick", 1),
                end("09:00:02.000", "TaskGift", 1, True),
                start("09:30:00.000", "TaskTrain", 2),
                done("09:30:01.000", "TrainClick", 2),
                end("09:30:02.000", "TaskTrain", 2, False),
                start("10:00:00.000", "TaskEscort", 3, "Px2"),
                done("10:00:01.000", "EscortClick", 3, "Px2"),
                end("10:00:02.000", "TaskEscort", 3, True, "Px2"),
                start("10:40:00.000", "TaskGift", 4),
                done("10:40:30.000", "GiftClick", 4),
                # 0 步的停止指令与只有 Tasker.Task.Failed、没有 node done 的任务：
                # 都不可绘制，`--list-tasks` 不应列出来。
                start("06:00:00.000", "MaaTaskerPostStop", 6),
                raw(
                    "06:00:01.000",
                    '[msg=Tasker.Task.Failed] [details={"entry":"TaskFactory","task_id":7}]',
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (debug / "on_error" / "2026.01.01-10.41.00.000_Node.png").write_bytes(b"x")

    older_log = debug / "maafw.bak.2026.01.01-08.00.00.000.log"
    older_log.write_text(
        "\n".join(
            [
                start("07:50:00.000", "TaskFactory", 5),
                done("07:50:01.000", "FactoryClick", 5),
                raw(
                    "07:50:02.000",
                    '[msg=Tasker.Task.Failed] [details={"entry":"TaskFactory","task_id":5}]',
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    refs = {task.task_id: task for task in scan_tasks(str(main_log))}
    _eq(refs[1].ret, True, "task end ret=true")
    _eq(
        (refs[2].ret, refs[2].failure),
        (False, "任务结束失败"),
        "task end ret=false 是失败",
    )
    older_refs = {task.task_id: task for task in scan_tasks(str(older_log))}
    _eq(
        (older_refs[5].ret, older_refs[5].failure),
        (None, "Tasker 报告失败"),
        "没有 task end 时 Tasker.Task.Failed 也记为失败",
    )
    _eq(6 in refs, False, "只有 task start 的 0 步停止指令不列")
    _eq(7 in refs, False, "只有 Tasker.Task.Failed、没有 node done 的任务不列")

    # 时间窗只切执行行；任务入口是静态属性，`--from` 切掉 task start 后仍应补回。
    from datetime import datetime as _datetime

    windowed = scan_tasks(
        str(main_log),
        _datetime(2026, 1, 1, 10, 40, 1),
        _datetime(2026, 1, 1, 10, 40, 31),
    )
    _eq([task.task_id for task in windowed], [4], "时间窗内只有任务的 node done 时仍列出")
    _eq(windowed[0].entry, "TaskGift", "task start 在窗口外时仍补回入口名")

    # 同一 task_id 在不同进程下是两次任务，不能合并成一行。
    dupe_log = tmp / "dupe" / "maafw.log"
    dupe_log.parent.mkdir(parents=True)
    dupe_log.write_text(
        "\n".join(
            [
                start("11:00:00.000", "TaskDup", 8, "Px3"),
                done("11:00:01.000", "DupClick", 8, "Px3"),
                start("11:10:00.000", "TaskDup", 8, "Px4"),
                done("11:10:01.000", "DupClick", 8, "Px4"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    _eq(
        [(task.px, task.task_id) for task in scan_tasks(str(dupe_log))],
        [("Px3", 8), ("Px4", 8)],
        "同一 task_id 跨进程是两行",
    )
    same_px_log = tmp / "same_px_restart" / "maafw.log"
    same_px_log.parent.mkdir(parents=True)
    same_px_log.write_text(
        "\n".join(
            [
                start("11:30:00.000", "TaskDup", 8),
                done("11:30:01.000", "DupClick", 8),
                end("11:30:02.000", "TaskDup", 8, True),
                start("11:40:00.000", "TaskDup", 8),
                done("11:40:01.000", "DupClick", 8),
                end("11:40:02.000", "TaskDup", 8, False),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    same_px_refs = scan_tasks(str(same_px_log))
    _eq(
        [(task.instance, task.steps) for task in same_px_refs],
        [(1, 1), (2, 1)],
        "同一 Px 重启后复用 task_id 拆成两个实例",
    )
    _eq(
        [task.ret for task in same_px_refs],
        [True, False],
        "同号两实例的收尾结果各自保留",
    )
    event_log = tmp / "event_only" / "maafw.log"
    event_log.parent.mkdir(parents=True)
    event_log.write_text(
        "\n".join(
            [
                raw(
                    "11:50:00.000",
                    '!!!OnEventNotify!!! [handle=true] [msg=Tasker.Task.Starting] '
                    '[details={"entry":"TaskEvent","task_id":9}]',
                ),
                raw(
                    "11:50:01.000",
                    '!!!OnEventNotify!!! [handle=true] [msg=Node.PipelineNode.Succeeded] '
                    '[details={"name":"EventClick","node_id":1,"task_id":9}]',
                ),
                raw(
                    "11:50:02.000",
                    '!!!OnEventNotify!!! [handle=true] [msg=Tasker.Task.Succeeded] '
                    '[details={"entry":"TaskEvent","task_id":9}]',
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    event_refs = scan_tasks(str(event_log))
    _eq(
        [(task.steps, task.entry) for task in event_refs],
        [(1, "TaskEvent")],
        "只有事件总线的日志也能扫出任务节点终态",
    )
    import io as _io
    from contextlib import redirect_stdout as _redirect_stdout

    from tools.drawing.lib.flowlog import cli as _flow_cli

    def _list_task_rows(argv: list[str]) -> tuple[int, list[str]]:
        buf = _io.StringIO()
        with _redirect_stdout(buf):
            code = _flow_cli.main(argv + ["--log-file", "none"])
        return code, [line for line in buf.getvalue().splitlines() if line.startswith("Px")]

    code, rows = _list_task_rows([str(dupe_log), "--list-tasks", "--pid", "Px4"])
    _eq((code, len(rows)), (0, 1), "--list-tasks --pid 只列该进程")
    _eq(rows[0].split()[1], "8", "--list-tasks --pid 行里的 task_id")

    _eq(task_matches(refs[1], "每日赠礼"), True, "面板 label 匹配")
    _eq(task_matches(refs[1], "Gift"), True, "接口 name 匹配")
    _eq(task_matches(refs[1], "TaskGift"), True, "entry 匹配")
    _eq(task_matches(refs[1], "防卫局"), False, "不相关任务不匹配")

    logs = discover_logs([str(debug)], days=0)
    _eq(len(logs), 2, "debug 目录的两份日志都发现")
    candidates = collect_candidates([str(main_log)], days=0)
    _eq(
        [candidate.task.task_id for candidate in candidates],
        [1, 2, 3, 4],
        "候选按任务开始时间排序",
    )
    _eq(
        pick_candidates(candidates)[0].task.task_id,
        4,
        "默认选最近一次任务",
    )
    _eq(
        pick_candidates(candidates, failed=True)[0].task.task_id,
        4,
        "最近一次失败（按任务窗口内的现场图兜底）",
    )
    _eq(
        [candidate.task.task_id for candidate in pick_candidates(candidates, run=True)],
        [1, 2, 4],
        "最近一次任务所在 Px 的整条任务链",
    )
    _eq(
        [
            candidate.task.task_id
            for candidate in pick_candidates(candidates, failed=True, run=True)
        ],
        [1, 2, 4],
        "以最近一次失败为基准时仍画整条链",
    )
    gift = collect_candidates([str(main_log)], "每日赠礼", days=0)
    _eq([candidate.task.task_id for candidate in gift], [1, 4], "按任务名筛出每次运行")

    # 同一份日志里两个 Px 复用 task_id：产物名必须按 px 取对应入口，不能拿另一进程的
    # 第一个同名 task_id（实测 Px15492 的 200000005 被写成 TaskFactory，图内是 TaskTrain）。
    dupe = tmp / "dupe" / "debug"
    dupe.mkdir(parents=True)
    (dupe / "maafw.log").write_text(
        "\n".join(
            [
                start("11:00:00.000", "TaskFactory", 9, "Px1"),
                done("11:00:01.000", "TaskFactory", 9, "Px1"),
                start("11:10:00.000", "TaskGift", 9, "Px2"),
                done("11:10:01.000", "TaskGift", 9, "Px2"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    dupe_case = load_case([str(dupe / "maafw.log")])
    _eq(
        task_name_of(dupe_case, FlowOptions(task_id=9, px="Px1")),
        "TaskFactory",
        "task_name_of 按 px 取复用 task_id 的入口（Px1）",
    )
    _eq(
        task_name_of(dupe_case, FlowOptions(task_id=9, px="Px2")),
        "TaskGift",
        "task_name_of 按 px 取复用 task_id 的入口（Px2）",
    )

    _shutil.rmtree(tmp, ignore_errors=True)
    return [
        "task end ret / Tasker 失败兜底 / label-name-entry 匹配 / "
        "最近一次任务 / 最近一次失败 / 整条任务链 / 按任务名筛全部运行 / "
        "task_name_of 按 px 区分复用 task_id 各有断言"
    ]
