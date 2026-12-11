"""`agent/train.py` 的"能不能发车"判定。"""

from types import SimpleNamespace

import train
from rect import DEFAULT_HIT_BOX


def _ctx():
    """记录命中预算复位，断言命中与未命中的副作用。"""
    calls = []
    return SimpleNamespace(clear_hit_count=lambda name: calls.append(name)), calls


def test_acceptable_when_any_free(monkeypatch):
    """有一条不是 busy 就能发车，并复位 TrainInfoMover 的命中预算。"""
    ctx, calls = _ctx()
    monkeypatch.setattr(
        train,
        "_train_list",
        [SimpleNamespace(stutus="busy"), SimpleNamespace(stutus="rewardable")],
    )

    assert (
        train.TrainBranchAcceptableReco().analyze(
            ctx, SimpleNamespace(node_name="TrainLoopAcceptable")
        )
        is DEFAULT_HIT_BOX
    )
    assert calls == ["TrainInfoMover"]


def test_not_acceptable_when_all_busy(monkeypatch):
    ctx, calls = _ctx()
    monkeypatch.setattr(train, "_train_list", [SimpleNamespace(stutus="busy")])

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
