"""测试公共装置：让 agent 模块按顶层名可见，并在用例间重置任务状态。

按 `agent/main.py:9-12` 的做法把 `agent/shared` 与 `agent` 都插进 sys.path——
两边都按顶层名互相 import（`from rect import ...`），只加 `agent` 不够。
"""

import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parents[1] / "agent"
for _path in (AGENT_DIR / "shared", AGENT_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))


@pytest.fixture(autouse=True)
def _reset_module_state(monkeypatch):
    """各任务 values 对象的状态在用例之间必须互不影响。

    用 monkeypatch 而不是手工赋值：它在用例结束时自动还原原始对象。
    """
    import battle_replays
    import battle_training
    import entrust
    import factory
    import feidu_gift
    import train

    replays = battle_replays.values
    monkeypatch.setattr(replays, "finish_count", 0)
    monkeypatch.setattr(replays, "max_count", 0)

    gift = feidu_gift.values
    monkeypatch.setattr(gift, "diff_gift_count", {})
    monkeypatch.setattr(gift, "org_gift_count", {})
    monkeypatch.setattr(gift, "current_task_id", None)

    training = battle_training.values
    monkeypatch.setattr(training, "battle_targets", {})
    monkeypatch.setattr(training, "done_targets", set())
    monkeypatch.setattr(training, "selected_level_name", "")
    monkeypatch.setattr(training, "move", "BaseMoveUp")

    factory_values = factory.values
    monkeypatch.setattr(factory_values, "build_number", 1)
    monkeypatch.setattr(factory_values, "built_times", 0)
    monkeypatch.setattr(factory_values, "global_build_items", [])
    monkeypatch.setattr(factory_values, "will_be_rewarded_item", None)
    monkeypatch.setattr(factory_values, "choose_number_hit_box", None)

    entrust_values = entrust.values
    monkeypatch.setattr(entrust_values, "target_chapter", entrust.CHAPTER_NAMES[0])
    monkeypatch.setattr(entrust_values, "stage_name", "结晶废墟")
    monkeypatch.setattr(entrust_values, "level", 10)
    monkeypatch.setattr(entrust_values, "times", 0)
    monkeypatch.setattr(entrust_values, "number", 0)
    monkeypatch.setattr(entrust_values, "max", 0)
    monkeypatch.setattr(entrust_values, "move", "BaseMoveRight")
    monkeypatch.setattr(
        entrust_values, "current_chapter_name", entrust.CHAPTER_NAMES[0]
    )
    monkeypatch.setattr(entrust_values, "last_click_next", False)

    state = train.train
    monkeypatch.setattr(state, "train_list", [])
    monkeypatch.setattr(state, "current_info_name", "")
    monkeypatch.setattr(state, "targets", {})
    monkeypatch.setattr(state, "can_not_enter_number", None)
    monkeypatch.setattr(state, "move_up", True)
    monkeypatch.setattr(state, "route_status", {})
    monkeypatch.setattr(state, "route_status_task_id", -1)
