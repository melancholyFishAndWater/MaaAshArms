"""pipeline 规则 A1–A18：引用完整性、自定义名、可达性陷阱、命名规范与识别预算。
只读 ctx.nodes（节点定义）与 ctx.regs（注册名），不写文件、不调 report；每条规则
自己决定级别并把 Finding 交给 ctx.add，输出顺序由 report 统一决定。
"""

from __future__ import annotations

import re
from pathlib import Path

from .model import (
    BOUNDED_QUANTIFIER_RE,
    CLASS_SUFFIXES,
    CLICK_SYNONYMS,
    CONFIRM_NODE_NAMES,
    CONFIRM_WORDS,
    Ctx,
    DYNAMIC_NODES,
    FOCUS_KEYS,
    GENERIC_ERROR_BRANCH,
    LEGACY_PREFIXES,
    Node,
    VERBS,
    _TAG_RE,
    action_parts,
    complement_of,
    find_line,
    hits_always,
    iter_custom_refs,
    leading_word,
    parse_ref,
    recognition_parts,
    ref_lists,
    to_list,
    walk_key,
    word_suffixes,
)

# --------------------------------------------------------------------------
# A. pipeline
# --------------------------------------------------------------------------


def check_a1_dangling(ctx: Ctx) -> None:
    """A1：next / on_error 里引用的节点必须已定义（含框架动态注入名）。"""
    known = set(ctx.nodes) | set(DYNAMIC_NODES)
    for node in ctx.nodes.values():
        for key, items in ref_lists(node.data):
            for item in items:
                name, _jump, _enabled = parse_ref(item)
                if not name:
                    continue
                if name not in known:
                    ctx.add(
                        "A1-dangling-node",
                        "error",
                        node.file,
                        find_line(node.file, node.name),
                        f"{node.name}.{key} 引用了未定义节点 {name!r}",
                    )


def check_a2_custom(ctx: Ctx) -> None:
    """A2：custom_* 引用的注册名必须存在且种类对；反过来报没被任何节点引用的注册名。"""
    used: set[str] = set()
    for node in ctx.nodes.values():
        for key, name in iter_custom_refs(node.data):
            used.add(name)
            reg = ctx.regs.get(name)
            if reg is None:
                ctx.add(
                    "A2-unknown-custom",
                    "error",
                    node.file,
                    find_line(node.file, node.name),
                    f"{node.name}.{key} = {name!r}，agent 侧没有这个注册名（静默不命中）",
                )
                continue
            want = "recognition" if key == "custom_recognition" else "action"
            if reg.kind != want:
                ctx.add(
                    "A2-unknown-custom",
                    "error",
                    node.file,
                    find_line(node.file, node.name),
                    f"{node.name}.{key} = {name!r}，但它注册的是 {reg.kind}（{reg.file}:{reg.line}）",
                )
    # 模块专用 Base 实现常只出现在 interface / option 的 pipeline_override 中。
    # 这些引用同样使注册生效，不能仅因基础 pipeline 未引用就报 unused。
    override_sources = [ctx.interface, *(opt.data for opt in ctx.options.values()),
                        *(preset for _file, preset in ctx.presets)]
    for source in override_sources:
        used.update(name for _key, name in iter_custom_refs(source))
    if ctx.regs:
        if any(f.id == "A0-parse-error" for f in ctx.findings):
            # 有 pipeline 文件解析不出来时，"引用集"是不完整的，不能下"没被引用"的结论
            # （2026-11-06：factory_fast.json 的末尾逗号被当语法错误，两个注册名误报 unused）
            return
        for name, reg in ctx.regs.items():
            if name not in used:
                ctx.add(
                    "A2-unused-registration",
                    "warn",
                    reg.file,
                    reg.line,
                    f"注册名 {name!r} 没有被任何 pipeline 节点引用",
                )


def check_a3_custom_mapping(ctx: Ctx) -> None:
    """node-naming.md §7：节点名 + Reco/Act，或模块前缀 + Base 节点名 + 后缀。

    BaseMoveUp/Down 可共用 <模块>BaseMoveReco/Act；只豁免明确的方向对，
    不按任意子串放宽。内联子识别及已有多节点共用注册的行为保持不变。
    """
    def custom_refs(data: dict) -> list[tuple[str, str, str]]:
        """`(字段路径, 注册名, 后缀)`；同时认 v1 平铺字段与 v2 `{type, param}`。"""
        refs: list[tuple[str, str, str]] = []
        for key, suffix in (("custom_recognition", "Reco"), ("custom_action", "Act")):
            value = data.get(key)
            if isinstance(value, str):
                refs.append((key, value, suffix))
        rtype, rparams = recognition_parts(data)
        value = rparams.get("custom_recognition")
        if rtype == "Custom" and isinstance(value, str):
            refs.append(("recognition.param.custom_recognition", value, "Reco"))
        atype, aparams = action_parts(data)
        value = aparams.get("custom_action")
        if atype == "Custom" and isinstance(value, str):
            refs.append(("action.param.custom_action", value, "Act"))
        return refs

    users: dict[str, list[str]] = {}
    for node in ctx.nodes.values():
        for _key, value, _suffix in custom_refs(node.data):
            users.setdefault(value, []).append(node.name)

    for node in ctx.nodes.values():
        for key, value, suffix in custom_refs(node.data):
            want = node.name + suffix
            if value == want:
                continue
            # End 汇总同一主干的两种对立终态；不能因此混同 Success 与 Failed。
            if node.name.endswith("End") and len(node.name) > len("End"):
                stem = node.name[:-len("End")]
                if value in (stem + "Success" + suffix, stem + "Failed" + suffix):
                    continue
            if node.name.startswith("Base"):
                base_names = [node.name]
                if node.name in ("BaseMoveUp", "BaseMoveDown"):
                    base_names.append("BaseMove")
                if any(re.fullmatch(r"[A-Z][A-Za-z0-9]*" + re.escape(base + suffix), value)
                       for base in base_names):
                    continue
            if len(users.get(value, [])) > 1:
                continue
            ctx.add(
                "A3-custom-name-mapping",
                "warn",
                node.file,
                find_line(node.file, node.name),
                f"{node.name}.{key} = {value!r}，按 node-naming.md §7 应为 {want!r}"
                + ("，或模块前缀 + Base 节点名 + 后缀（BaseMoveUp/Down 可共用模块前缀 + BaseMove + 后缀）"
                   if node.name.startswith("Base") else ""),
            )


def check_a4_shadowed(ctx: Ctx) -> None:
    """`next` 里"必然命中且没有退路"的候选会把后面的候选永远挡住（pipeline-structure.md §八）。

    只报**没有 `max_hit`** 的那种：它每一轮都命中，后面那几项永远轮不到。

    两种不报的情况（v3.4 / v3.7）：

    - **带 `max_hit`**：额度用尽即让位，是显式的"先做一次/几次再继续"契约。
      `[jp]` / `[once]` 的一次性动作（`EntrustDelegatingReward`）与 `*Init` 都是这个写法，
      排在 `next` 前段是设计意图（例如 `EntrustBranchDelegating.next[0]`）。
    - **名字以 `Init` 结尾**：真初始化（写全局变量 / 读参数 / 清计数），本质单次必须执行、
      基本不需要 `reco`，规范本来就要求它放前段配 `max_hit: 1`（见结构文档「`Init` 的两类」）。
    """
    for node in ctx.nodes.values():
        for key, items in ref_lists(node.data):
            for idx, item in enumerate(items):
                name, _jump, enabled = parse_ref(item)
                if not name or not enabled:
                    continue
                target = ctx.nodes.get(name)
                if not hits_always(target):
                    continue
                if idx == len(items) - 1:
                    continue
                if name.endswith("Init") or target.data.get("max_hit") is not None:
                    continue
                ctx.add(
                    "A4-shadowed-candidate",
                    "error",
                    node.file,
                    find_line(node.file, node.name),
                    f"{node.name}.{key} 第 {idx + 1} 项 {name!r} 必然命中且没有 max_hit："
                    f"每一轮都会命中，其后 {len(items) - idx - 1} 项永远轮不到",
                )


def check_a5_spin_trap(ctx: Ctx) -> None:
    """A5：被 [JumpBack] 引用、必然命中且没有 next / max_hit 的节点会永久空转。"""
    jump_targets: set[str] = set()
    for node in ctx.nodes.values():
        for _key, items in ref_lists(node.data):
            for item in items:
                name, jump, _enabled = parse_ref(item)
                if jump and name:
                    jump_targets.add(name)
    for name in sorted(jump_targets):
        node = ctx.nodes.get(name)
        if not hits_always(node):
            continue
        if node.data.get("next"):
            continue
        if node.data.get("max_hit") is not None:
            continue
        ctx.add(
            "A5-spin-trap",
            "error",
            node.file,
            find_line(node.file, name),
            f"{name} 是 [JumpBack] 候选、必然命中、没有 next 也没有 max_hit：弹回重扫时会再次命中自己，永久空转",
        )


def check_a6_complement(ctx: Ctx) -> None:
    """A6：一对互补守卫排在候选表里时，后面的候选永远轮不到（按 cut 位置报）。"""
    for node in ctx.nodes.values():
        for key, items in ref_lists(node.data):
            parsed = []
            for idx, item in enumerate(items):
                name, jump, enabled = parse_ref(item)
                parsed.append((idx, name, jump, enabled))
            reported = False
            for idx, name, jump, enabled in parsed:
                if reported or not name or not enabled:
                    continue
                target = ctx.nodes.get(name)
                if target is None or target.data.get("enabled") is False:
                    continue
                pair = complement_of(target.data)
                if pair is None:
                    continue
                for jdx, jname, jjump, jenabled in parsed:
                    if reported:
                        break
                    if jname != pair or not jenabled or jump or jjump:
                        continue
                    cut = max(idx, jdx)
                    if cut < len(parsed) - 1:
                        rest = [n for _, n, _, _ in parsed[cut + 1 :]]
                        ctx.add(
                            "A6-complement-unreachable",
                            "warn",
                            node.file,
                            find_line(node.file, node.name),
                            f"{node.name}.{key} 里 {name!r}(第 {idx + 1} 项) 与 {pair!r}(第 {jdx + 1} 项) 严格互补，"
                            f"其后的 {rest} 不可达",
                        )
                    reported = True


def jumpback_descendants(
    root: str, nodes: dict[str, "Node"], limit: int = 64
) -> set[str]:
    """从 `root` 出发、沿不带 `[JumpBack]` 的 next 引用能到达的节点集合（含 root）。

    这些节点是从 `root` 往下栈住的"后代"：若某节点能通过它们再 `[JumpBack]` 回到
    `root`，那 `root` 就是它的祖先，弹回层次会绕圈。
    """
    seen: set[str] = set()
    stack = [root]
    while stack and len(seen) < limit:
        cur = stack.pop()
        if cur in seen:
            continue  # 出栈时判：环上的节点仍要能再次入栈，否则祖先判定会漏掉自己
        seen.add(cur)
        node = nodes.get(cur)
        if node is None:
            continue
        for _key, items in ref_lists(node.data):
            for item in items:
                name, jump, enabled = parse_ref(item)
                if name and enabled and not jump:
                    stack.append(name)
    return seen


def jumpback_parents(
    node: "Node", nodes: dict[str, "Node"], limit: int = 64
) -> set[str]:
    """`node` 用 `[JumpBack]` 指向的那些"祖先节点"。

    判定：某 `[JumpBack]` 目标 `L` 是祖先，当且仅当 `node` 能从 `L` 沿不带
    `[JumpBack]` 的引用到达（拓扑上的"后代"）。按引用拓扑判断，不依赖节点类别名。
    """
    parents: set[str] = set()
    for _key, items in ref_lists(node.data):
        for item in items:
            name, jump, _enabled = parse_ref(item)
            if not jump or not name:
                continue
            if node.name in jumpback_descendants(name, nodes, limit):
                parents.add(name)
    return parents


def check_a7_jumpback(ctx: Ctx) -> None:
    """`[JumpBack]` 的落点规则（结构文档 §4）。

    - 指向自己：那是自循环候选，不该带 `[JumpBack]` → error。
    - 子流程允许，不额外报告；回跳祖先节点 → error。
    """
    for node in ctx.nodes.values():
        for key, items in ref_lists(node.data):
            for item in items:
                name, jump, _enabled = parse_ref(item)
                if not jump or not name:
                    continue
                if name == node.name:
                    ctx.add(
                        "A7-jumpback-target",
                        "error",
                        node.file,
                        find_line(node.file, node.name),
                        f"{node.name}.{key} 用 [JumpBack] 指向自己；自循环应写成普通候选（结构文档 §4）",
                    )
                elif name in jumpback_parents(node, ctx.nodes):
                    ctx.add(
                        "A7-jumpback-target",
                        "error",
                        node.file,
                        find_line(node.file, node.name),
                        f"{node.name}.{key} 用 [JumpBack] 指向祖先节点 {name}（结构文档 §4）",
                    )


def check_a11_expected(ctx: Ctx) -> None:
    """A11：expected 里的正则必须能编译；带界的量词给 info（可能漏匹配）。"""
    for node in ctx.nodes.values():
        for _path, value in walk_key(node.data, "expected"):
            for pattern in to_list(value):
                if not isinstance(pattern, str):
                    continue
                try:
                    re.compile(pattern)
                except re.error as e:
                    ctx.add(
                        "A11-bad-regex",
                        "error",
                        node.file,
                        find_line(node.file, node.name),
                        f"{node.name}.expected 正则无法编译：{pattern!r}（{e}）",
                    )
                else:
                    if BOUNDED_QUANTIFIER_RE.search(pattern):
                        ctx.add(
                            "A11-bounded-quantifier",
                            "info",
                            node.file,
                            find_line(node.file, node.name),
                            f"{node.name}.expected 用了有上限的量化：{pattern!r}（值域扩大后会漏配）",
                        )


def check_a12_focus(ctx: Ctx) -> None:
    """A12：focus 的键必须是框架认的消息类型（schema 的 FocusTemplateMap）。"""
    for node in ctx.nodes.values():
        for _path, value in walk_key(node.data, "focus"):
            if not isinstance(value, dict):
                continue
            for k in value:
                if k not in FOCUS_KEYS:
                    ctx.add(
                        "A12-bad-focus-key",
                        "error",
                        node.file,
                        find_line(node.file, node.name),
                        f"{node.name}.focus 的键 {k!r} 不是合法的消息类型（schema 的 FocusTemplateMap）",
                    )


def _action_name_requires_action(name: str) -> bool:
    """只认角色位置的完整 CamelCase 动词，不把 Probe/Branch 的宾语当动作。"""
    if name.startswith("Task") or name.endswith(("DailyUpdate", "Success", "Failed", "End")):
        return False
    # StartUp 是任务前缀，不把 StartUpProbeHome 的 Start 当作动作。
    body = name[len("StartUp") :] if name.startswith("StartUp") else name
    roles = ("Probe", "Branch", *VERBS)
    for suffix in [body, *word_suffixes(body)]:
        for role in roles:
            if suffix == role or (
                suffix.startswith(role) and suffix[len(role) : len(role) + 1].isupper()
            ):
                return role in VERBS
    return False


def check_a13_naming(ctx: Ctx) -> None:
    """A13：命名规范（动词、层级、参数键、文件命名）与旧前缀/同义词检查。"""
    generic = ctx.generic_nodes
    # 每个文件接受的"任务前缀"：出现 ≥2 次的第一个 CamelCase 词
    # （不看 entry 名，因为一个文件可能有 BattleAuto / TaskReplay 这类入口名）
    prefixes: dict[Path, set[str]] = {}
    by_file: dict[Path, list[str]] = {}
    for name, info in ctx.nodes.items():
        by_file.setdefault(info.file, []).append(name)
    for file, names in by_file.items():
        counts: dict[str, int] = {}
        for name in names:
            word = leading_word(name)
            counts[word] = counts.get(word, 0) + 1
        prefixes[file] = {p for p, c in counts.items() if c >= 2}

    for name, info in ctx.nodes.items():
        data = info.data
        line = find_line(info.file, name)
        # 旧前缀：所有文件（含 base.json）
        for legacy in LEGACY_PREFIXES:
            if re.match(legacy + r"[A-Z]", name):
                ctx.add(
                    "A13-legacy-prefix",
                    "warn",
                    info.file,
                    line,
                    f"{name} 用了旧前缀 {legacy}（node-naming.md §3：并入 Probe + 状态词）",
                )
                break
        if "action" not in data and _action_name_requires_action(name):
            ctx.add(
                "A13-action-missing",
                "error",
                info.file,
                line,
                f"{name} 按 node-naming.md §4 动词表命名为动作节点，必须显式包含 action 字段",
            )
        if info.file.name == "base.json" or name in generic:
            continue
        pset = prefixes.get(info.file, set())
        suffixes = word_suffixes(name)
        verb_after_prefix = any(s.startswith(v) for s in suffixes for v in VERBS)
        prefixed = name.startswith("Task") or any(name.startswith(p) for p in pset)
        legacy_hit = (
            re.match(r"(?:" + "|".join(LEGACY_PREFIXES) + r")[A-Z]", name) is not None
        )
        if pset and not prefixed and not verb_after_prefix and not legacy_hit:
            ctx.add(
                "A13-missing-prefix",
                "warn",
                info.file,
                line,
                f"{name} 既不带本任务前缀（{', '.join(sorted(pset))}）也不符合 <动词><宾语> 形状，node-naming.md §1/§4",
            )
        has_action = "action" in data
        is_probe = name.startswith("Probe") or "Probe" in name
        if is_probe:
            if has_action:
                ctx.add(
                    "A13-probe-action",
                    "warn",
                    info.file,
                    line,
                    f"{name} 是探测节点却有 action（node-naming.md §3：探测只探，动作拆出去）",
                )
            if to_list(data.get("next")):
                ctx.add(
                    "A13-probe-next",
                    "warn",
                    info.file,
                    line,
                    f"{name} 是探测节点却有 next（node-naming.md §3：探测不做行为，是终点节点）",
                )
            continue
        is_branch = "Branch" in name
        if is_branch:
            if has_action:
                ctx.add(
                    "A13-branch-action",
                    "warn",
                    info.file,
                    line,
                    f"{name} 是分支节点却带 action（node-naming.md §3：分支只路由，不做动作）",
                )
            if not data.get("recognition"):
                ctx.add(
                    "A13-branch-recognition",
                    "warn",
                    info.file,
                    line,
                    f"{name} 是分支节点却没有 recognition（那等于无条件跳转，把 next 写在上一个节点里即可）",
                )
            if not to_list(data.get("next")):
                ctx.add(
                    "A13-branch-next",
                    "warn",
                    info.file,
                    line,
                    f"{name} 是分支节点却没有 next（没有可交出去的候选）",
                )
            continue
        for synonym in CLICK_SYNONYMS:
            if synonym in name:
                ctx.add(
                    "A13-click-synonym",
                    "warn",
                    info.file,
                    line,
                    f"{name} 用了同义写法 {synonym}（node-naming.md §6：统一 ClickConfirm / BaseClickCancel / ClickFinish）",
                )
                break
        if name.startswith(CLASS_SUFFIXES) or name.endswith(CLASS_SUFFIXES):
            continue
        if has_action and not verb_after_prefix:
            ctx.add(
                "A13-verb",
                "warn",
                info.file,
                line,
                f"{name} 是动作节点但名字里没有动词表里的词（node-naming.md §4），候选写法：<前缀><动词><宾语>",
            )


def check_a13_references(ctx: Ctx) -> None:
    """片段文件名与参数键的写法（node-naming.md §7/§8）。

    这几条都是**今天一条都不报**的护栏：写它们是为了以后别写错，不是为了现在挑错。
    判定只看结构，不看语义，所以规则本身也有限——见 README「功能取舍」。
    """

    # §7 参数键用 snake_case（键名进 agent，改名要动两处，所以越早拦住越省事）
    def custom_keys(data, where: str) -> None:
        if isinstance(data, dict):
            for key, value in data.items():
                if key in (
                    "custom_recognition_param",
                    "custom_action_param",
                ) and isinstance(value, dict):
                    for k in value:
                        if not re.fullmatch(r"[a-z][a-z0-9_]*", k):
                            ctx.add(
                                "A13-key-case",
                                "warn",
                                where,
                                find_line(Path(where), k),
                                f"{k} 不是 snake_case（node-naming.md §7：参数键用 snake_case）",
                            )
                custom_keys(value, where)
        elif isinstance(data, list):
            for item in data:
                custom_keys(item, where)

    for _name, info in ctx.nodes.items():
        custom_keys(info.data, str(info.file))
    for _name, opt in ctx.options.items():
        custom_keys(opt.data, str(opt.file))

    # §8 pipeline 片段文件名：任务名全小写 snake_case
    for path in ctx.pipeline_files:
        if path.name == "base.json":
            continue
        if not re.fullmatch(r"[a-z][a-z0-9_]*\.json", path.name):
            ctx.add(
                "A13-file-case",
                "warn",
                path,
                None,
                f"pipeline 片段文件名 {path.name} 不是小写 snake_case（node-naming.md §8）",
            )


def _resolve_candidate(item, nodes: dict[str, Node]) -> tuple[str, dict] | None:
    """next/on_error 的一项 → (节点名, 节点数据)。

    `enabled: false`、内联定义（没有节点名）、定义不存在的候选都返回 None——它们不参与 §9 的位次判定。
    """
    name, _jump, enabled = parse_ref(item)
    if not enabled or not name:
        return None
    target = nodes.get(name)
    return (name, target.data) if target else None


def _has_confirm_mark(name: str | None, data: dict) -> bool:
    """识别自身的确认标记；不要求通过 A33，配置不完整仍可能抢点。"""
    if name in CONFIRM_NODE_NAMES or (name is not None and name.endswith("Confirm")):
        return True
    recognition = data.get("recognition")
    params = recognition.get("param", {}) if isinstance(recognition, dict) else data
    if not isinstance(params, dict):
        return False
    if "Base/Confirm.png" in to_list(params.get("template")):
        return True
    return any(
        isinstance(pattern, str) and any(word in pattern for word in CONFIRM_WORDS)
        for pattern in to_list(params.get("expected"))
    )


def _is_inverse_guard(data: dict) -> bool:
    """全取反守卫：按结构判，不看名字。

    两种写法都算：顶层 `inverse: true` 的节点（含取反的终点探针），以及识别配置写成对象、
    在对象里带 `inverse: true` 的探针。v3.1 起 `Ensure` 类别停用，不能再按 `Ensure` 名前缀判。
    """
    if data.get("inverse") is True:
        return True
    recognition = data.get("recognition")
    return isinstance(recognition, dict) and recognition.get("inverse") is True


def _clicks_confirm(name: str | None, data: dict, nodes: dict[str, Node]) -> bool:
    """外层候选有动作且自身/子识别含确认标记；子探针不要求动作，引用按路径防环。"""
    if "action" not in data:
        return False

    def contains_confirm(
        current_name: str | None, current: dict, seen: frozenset[str]
    ) -> bool:
        if _has_confirm_mark(current_name, current):
            return True
        recognition = current.get("recognition")
        typ = recognition.get("type") if isinstance(recognition, dict) else recognition
        params = (
            recognition.get("param", {}) if isinstance(recognition, dict) else current
        )
        if typ not in ("And", "Or") or not isinstance(params, dict):
            return False
        key = "all_of" if typ == "And" else "any_of"
        for item in to_list(params.get(key)):
            if isinstance(item, dict):
                if contains_confirm(None, item, seen):
                    return True
            elif isinstance(item, str):
                sub = _resolve_candidate(item, nodes)
                if (
                    sub
                    and sub[0] not in seen
                    and contains_confirm(sub[0], sub[1], seen | {sub[0]})
                ):
                    return True
        return False

    return contains_confirm(name, data, frozenset({name}) if name else frozenset())


def check_a15_error_branch(ctx: Ctx) -> None:
    """通用错误分支的引用写法与位次（pipeline-structure.md §9）。

    引用缺少 `[JumpBack]` 报 warn；前面存在取反候选时提示潜在遮蔽，不推断
    实际弹窗会使哪个识别失败、候选额度何时耗尽或业务终态优先级。
    排在自己会点「确认」的候选之前仍按 A15-error-branch-conflict 报 error。
    只判同一个 next/on_error 列表内的结构与先后，不替代截图和日志复核。
    """
    for node in ctx.nodes.values():
        for key, items in ref_lists(node.data):
            resolved = [(item, _resolve_candidate(item, ctx.nodes)) for item in items]
            slots = [
                i
                for i, (_item, cand) in enumerate(resolved)
                if cand is not None and cand[0] == GENERIC_ERROR_BRANCH
            ]
            line = find_line(node.file, node.name)
            for item, cand in resolved:
                if cand is None or cand[0] != GENERIC_ERROR_BRANCH:
                    continue
                if not parse_ref(item)[1]:
                    ctx.add(
                        "A15-error-branch-jumpback",
                        "warn",
                        node.file,
                        line,
                        f"{node.name}.{key} 引用了通用错误分支 {GENERIC_ERROR_BRANCH} 却没带 [JumpBack]"
                        f"（结构文档 §9：候选位）",
                    )
            if not slots:
                continue
            first = slots[0]
            for _item, cand in resolved[:first]:
                if cand is None:
                    continue
                if _is_inverse_guard(cand[1]):
                    ctx.add(
                        "A15-error-branch-shadowed",
                        "warn",
                        node.file,
                        line,
                        f"{node.name}.{key} 里 {GENERIC_ERROR_BRANCH} 前存在取反候选 {cand[0]}："
                        f"遮挡使原识别失败时，该候选可能先命中；请结合截图/日志核对候选额度与业务优先级，"
                        f"不要仅凭位次调整顺序（结构文档 §9）",
                    )
                    break
            for _item, cand in resolved[first + 1 :]:
                if cand is None:
                    continue
                if _clicks_confirm(cand[0], cand[1], ctx.nodes):
                    ctx.add(
                        "A15-error-branch-conflict",
                        "error",
                        node.file,
                        line,
                        f"{node.name}.{key} 里 {GENERIC_ERROR_BRANCH} 排在自己会点「确认」的候选 {cand[0]} 之前："
                        f"同一个确认会被当成错误弹窗点掉（结构文档 §9）",
                    )
                    break


def guard_probes(node: dict) -> set[str]:
    """本节点 `recognition` 直接引用到的探针名（`And` / `Or` 的字符串子项）。

    只取一层：`And[Probe]` 与 `Or[A, B]` 都算，内联对象子项跳过（拿不到名字）。
    """
    rtype, params = recognition_parts(node)
    if rtype not in ("And", "Or"):
        return set()
    subs = params.get("all_of") if rtype == "And" else params.get("any_of")
    if not isinstance(subs, list):
        return set()
    return {
        _TAG_RE.sub("", s).strip()
        for s in subs
        if isinstance(s, str) and _TAG_RE.sub("", s).strip()
    }


def check_a17_guard_in_next(ctx: Ctx) -> None:
    """守卫探针在 `next` 里重复（pipeline-structure.md §10）。

    `next` 首项常常是守卫里那个探针（"刚说不在，再问一遍"），救回率高的该留、
    低的该删。这里只报"同一轮会问两遍"这个事实，留删由人按实测救回率定。
    """
    for node in ctx.nodes.values():
        probes = guard_probes(node.data)
        if not probes:
            continue
        for key, items in ref_lists(node.data):
            hits = []
            for item in items:
                name = parse_ref(item)[0]
                if name and name in probes:
                    hits.append(name)
            if not hits:
                continue
            ctx.add(
                "A17-guard-in-next",
                "info",
                node.file,
                find_line(node.file, node.name),
                f"{node.name}.{key} 含守卫已用过的探针 {', '.join(hits)}："
                f"同一轮会识别两遍；救回率 <25% 时删掉它（结构文档 §10）",
            )
