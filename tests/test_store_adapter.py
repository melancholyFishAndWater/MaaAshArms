"""第二层：Daily 到 MaaFW 的接线策略；策略改变时仅复核这一层。"""
from types import SimpleNamespace

import pytest

import store
from rect import DEFAULT_HIT_BOX


def make_daily(tmp_path, monkeypatch):
    monkeypatch.setattr(store.Store, "data_dir", property(lambda self: tmp_path))
    return store.Daily[bool]("adapter.json", False, "每日赠礼")


def test_completed_gate_returns_framework_box_without_disabling(tmp_path, monkeypatch):
    daily = make_daily(tmp_path, monkeypatch)
    argv = SimpleNamespace(node_name="CallerGate", custom_recognition_param=None)
    daily.act(argv, True)
    calls = []
    context = SimpleNamespace(override_pipeline=lambda patch: calls.append(patch) or True)
    assert daily.reco(context, argv) == DEFAULT_HIT_BOX
    assert calls == []


@pytest.mark.parametrize("params,done,override_result", [
    (None, False, True),
    ('{"enable": false}', True, False),
])
def test_nonmatching_gate_disables_current_node(tmp_path, monkeypatch, params, done, override_result):
    daily = make_daily(tmp_path, monkeypatch)
    argv = SimpleNamespace(node_name="AnotherDailyGate", custom_recognition_param=params)
    if done:
        daily.act(argv, True)
    calls = []
    context = SimpleNamespace(override_pipeline=lambda patch: calls.append(patch) or override_result)
    assert daily.reco(context, argv) is None
    assert calls == [{"AnotherDailyGate": {"enabled": False}}]
