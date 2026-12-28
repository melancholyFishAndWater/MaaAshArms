"""自动代理次数状态。"""

from types import SimpleNamespace

import pytest

import battle_replays
from rect import DEFAULT_HIT_BOX


def _argv(node_name="ReplaysInit", custom_action_param=None):
    return SimpleNamespace(
        node_name=node_name,
        custom_action_param=custom_action_param,
    )


def test_init_resets_counts_and_sets_limit(monkeypatch):
    state = battle_replays.values
    monkeypatch.setattr(state, "finish_count", 7)
    monkeypatch.setattr(state, "max_count", 3)

    assert (
        battle_replays.ReplaysInitAct().run(
            None, _argv(custom_action_param='{"times": 2}')
        )
        is True
    )

    assert state.finish_count == 0
    assert state.max_count == 2


def test_init_failure_keeps_unlimited_default(monkeypatch):
    state = battle_replays.values
    monkeypatch.setattr(state, "finish_count", 7)
    monkeypatch.setattr(state, "max_count", 3)

    assert battle_replays.ReplaysInitAct().run(None, _argv()) is True

    assert state.finish_count == 0
    assert state.max_count == 0


@pytest.mark.parametrize(
    ("max_count", "finish_count", "hit"),
    [(0, 99, False), (2, 1, False), (2, 2, True)],
)
def test_stop_times_uses_state_counts(monkeypatch, max_count, finish_count, hit):
    state = battle_replays.values
    monkeypatch.setattr(state, "max_count", max_count)
    monkeypatch.setattr(state, "finish_count", finish_count)

    result = battle_replays.ReplaysStopTimesReco().analyze(
        None, _argv("ReplaysStopTimes")
    )

    assert (result is DEFAULT_HIT_BOX) is hit


def test_update_default_end_increments_finish_count(monkeypatch):
    state = battle_replays.values
    monkeypatch.setattr(state, "finish_count", 2)

    assert (
        battle_replays.ReplaysUpdateDefaultEndAct().run(
            None, _argv("ReplaysUpdateDefaultEnd")
        )
        is True
    )
    assert state.finish_count == 3
