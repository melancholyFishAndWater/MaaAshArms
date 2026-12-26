"""`agent/train.py` 的"能不能发车"判定。"""

from types import SimpleNamespace

import pytest

import train
from rect import DEFAULT_HIT_BOX


def _ctx():
    """记录命中预算复位，断言命中与未命中的副作用。"""
    calls = []
    return SimpleNamespace(clear_hit_count=lambda name: calls.append(name)), calls


def _record_priority_targets(monkeypatch, attach):
    """只执行 TrainProbeStatus 的优先路线解析，随后在识别派遣数处返回。"""
    monkeypatch.setattr(train, "_targets", {})
    monkeypatch.setattr(train, "parse_attach", lambda *_: attach)
    monkeypatch.setattr(train, "_get_train_status_number", lambda *_: None)
    arg = SimpleNamespace(node_name="TrainProbeStatus", image=None)

    assert train.TrainProbeStatusReco().analyze(None, arg) is None
    return train._targets


def test_priority_slots_empty_by_default(monkeypatch):
    """四个槽位都未设置时，不产生任何目标路线。"""
    attach = {
        "level_one": "",
        "level_one_number": 99,
        "level_two": "",
        "level_two_number": 99,
        "level_three": "",
        "level_three_number": 99,
        "level_four": "",
        "level_four_number": 99,
    }

    assert _record_priority_targets(monkeypatch, attach) == {}


@pytest.mark.parametrize("slot", ["one", "two", "three", "four"])
@pytest.mark.parametrize(
    ("route", "number"),
    [("荒原", 1), ("荒原", 7), ("沙漠", 1), ("新大陆", 6)],
)
def test_priority_slot_accepts_station_bounds(monkeypatch, slot, route, number):
    """四个槽位都接受所属路线的站号上下界。"""
    attach = {f"level_{slot}": route, f"level_{slot}_number": number}

    assert _record_priority_targets(monkeypatch, attach) == {route: [number]}


@pytest.mark.parametrize("slot", ["one", "two", "three", "four"])
@pytest.mark.parametrize(
    ("route", "number"),
    [("荒原", 0), ("荒原", 8), ("沙漠", 0), ("沙漠", 7), ("不存在", 1)],
)
def test_invalid_priority_slot_is_skipped(monkeypatch, slot, route, number):
    """路线不存在或站号越界时只跳过该槽位。"""
    attach = {f"level_{slot}": route, f"level_{slot}_number": number}

    assert _record_priority_targets(monkeypatch, attach) == {}


def test_invalid_priority_slots_do_not_drop_other_slots(monkeypatch):
    """第三、第四槽位非法时，第一和第四的合法配置仍保留。"""
    attach = {
        "level_one": "荒原",
        "level_one_number": 7,
        "level_two": "沙漠",
        "level_two_number": 7,
        "level_three": "不存在",
        "level_three_number": 1,
        "level_four": "冰原",
        "level_four_number": 6,
    }

    assert _record_priority_targets(monkeypatch, attach) == {
        "荒原": [7],
        "冰原": [6],
    }


def test_same_route_across_priority_slots_keeps_slot_order(monkeypatch):
    """同一路线填在多个槽位时，站号按一、二、三、四的顺序追加。"""
    attach = {
        "level_one": "荒原",
        "level_one_number": 1,
        "level_two": "荒原",
        "level_two_number": 3,
        "level_three": "沙漠",
        "level_three_number": 2,
        "level_four": "荒原",
        "level_four_number": 7,
    }

    targets = _record_priority_targets(monkeypatch, attach)
    assert targets == {"荒原": [1, 3, 7], "沙漠": [2]}
    assert list(targets) == ["荒原", "沙漠"]


def test_acceptable_when_any_free(monkeypatch):
    """有一条不是 busy 就能发车，并复位 TrainInfoMover 的命中预算。"""
    ctx, calls = _ctx()
    monkeypatch.setattr(train, "_current_info_name", "荒原")
    monkeypatch.setattr(
        train,
        "_train_list",
        [SimpleNamespace(status="busy"), SimpleNamespace(status="rewardable")],
    )

    assert (
        train.TrainBranchAcceptableReco().analyze(
            ctx, SimpleNamespace(node_name="TrainLoopAcceptable")
        )
        is DEFAULT_HIT_BOX
    )
    assert calls == ["TrainInfoMover"]
    assert train._current_info_name == ""


def test_not_acceptable_when_all_busy(monkeypatch):
    ctx, calls = _ctx()
    monkeypatch.setattr(train, "_train_list", [SimpleNamespace(status="busy")])

    assert (
        train.TrainBranchAcceptableReco().analyze(
            ctx, SimpleNamespace(node_name="TrainLoopAcceptable")
        )
        is None
    )
    assert calls == []


def test_not_acceptable_on_empty_list(monkeypatch):
    ctx, calls = _ctx()
    monkeypatch.setattr(train, "_train_list", [])

    assert (
        train.TrainBranchAcceptableReco().analyze(
            ctx, SimpleNamespace(node_name="TrainLoopAcceptable")
        )
        is None
    )
    assert calls == []


def test_status_resets_route_even_when_count_missing(monkeypatch):
    monkeypatch.setattr(train, "_current_info_name", "荒原")
    monkeypatch.setattr(train, "_targets", {})
    monkeypatch.setattr(train, "_move_up", False)
    monkeypatch.setattr(train, "_can_not_enter_number", 3)
    monkeypatch.setattr(train, "parse_attach", lambda *_: {})
    monkeypatch.setattr(train, "_get_train_status_number", lambda *_: None)
    arg = SimpleNamespace(node_name="TrainProbeStatus", image=None)
    assert train.TrainProbeStatusReco().analyze(None, arg) is None
    assert train._current_info_name == ""


@pytest.mark.parametrize("route", ["", "不存在"])
def test_invalid_route_stops_before_station_or_dispatch(monkeypatch, route):
    monkeypatch.setattr(train, "_current_info_name", route)
    monkeypatch.setattr(train, "_can_not_enter_number", 4)
    arg = SimpleNamespace(node_name="TrainEnterFormation")
    assert train.TrainEnterFormationReco().analyze(None, arg) is None
    assert train._can_not_enter_number is None
    assert train.TrainStopInvalidRouteReco().analyze(None, arg) is DEFAULT_HIT_BOX
    assert train.TrainClickGoButtonSuccessAct().run(None, arg) is False
    assert not train._train_list


@pytest.mark.parametrize("size", [0, 1, 2, 3])
def test_reward_recovery_only_adds_missing_train(monkeypatch, size):
    monkeypatch.setattr(train, "_current_info_name", "荒原")
    old = [train._Train("busy", "沙漠") for _ in range(size)]
    train._train_list.extend(old)
    arg = SimpleNamespace(node_name="TrainGetRewardSuccess")
    assert train.TrainGetRewardSuccessAct().run(None, arg) is (size < 2)
    assert len(train._train_list) == size + (size < 2)
    assert train._train_list[:size] == old
    if size < 2:
        added = train._train_list[-1]
        assert (added.status, added.route) == ("acceptable", "荒原")


def test_reward_only_updates_matching_route(monkeypatch):
    """先领取 B 路线时不能把 A 路线标成已经领取。"""
    monkeypatch.setattr(train, "_current_info_name", "冰原")
    route_a = train._Train("rewardable", "荒原")
    route_b = train._Train("rewardable", "冰原")
    train._train_list.extend([route_a, route_b])
    arg = SimpleNamespace(node_name="TrainGetRewardSuccess")
    assert train.TrainGetRewardSuccessAct().run(None, arg) is True
    assert route_a.status == "rewardable"
    assert route_b.status == "acceptable"


def test_reward_then_dispatch_at_capacity(monkeypatch):
    monkeypatch.setattr(train, "_current_info_name", "冰原")
    first = train._Train("rewardable", "冰原")
    train._train_list.extend([first, train._Train("busy", "沙漠")])
    arg = SimpleNamespace(node_name="TrainGetRewardSuccess")
    assert train.TrainGetRewardSuccessAct().run(None, arg) is True
    assert first.status == "acceptable"
    assert train.TrainStopInvalidRouteReco().analyze(None, arg) is None
    assert train.TrainClickGoButtonSuccessAct().run(None, arg) is True
    assert (first.status, first.route) == ("busy", "冰原")
    assert len(train._train_list) == 2
