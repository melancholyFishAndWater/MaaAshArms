"""训练所任务状态与每日门控共享的状态。"""

from types import SimpleNamespace

import battle_training
import store


def test_init_resets_run_state(monkeypatch):
    state = battle_training.values
    monkeypatch.setattr(state, "battle_targets", {"旧关卡": "六"})
    monkeypatch.setattr(state, "done_targets", {"旧关卡"})
    monkeypatch.setattr(state, "selected_level_name", "旧关卡")
    ctx = SimpleNamespace(
        get_node_data=lambda name: {
            "attach": {"战斗演习": "一", "狩猎行动": "不进行"}
        },
        override_pipeline=lambda patch: True,
    )

    assert (
        battle_training.TrainingInitAct().run(
            ctx, SimpleNamespace(node_name="TrainingInit")
        )
        is True
    )

    assert state.battle_targets == {"战斗演习": "一"}
    assert state.done_targets == set()
    assert state.selected_level_name == ""


def test_update_battle_win_uses_selected_level(monkeypatch):
    state = battle_training.values
    monkeypatch.setattr(state, "selected_level_name", "战斗演习")
    monkeypatch.setattr(state, "done_targets", set())

    assert (
        battle_training.TrainingUpdateBattleWinAct().run(
            None, SimpleNamespace(node_name="TrainingUpdateBattleWin")
        )
        is True
    )
    assert state.done_targets == {"战斗演习"}


def test_move_action_reads_direction_from_values(monkeypatch):
    state = battle_training.values
    monkeypatch.setattr(state, "move", "BaseMoveDown")
    called = []
    ctx = SimpleNamespace(
        get_hit_count=lambda name: 0,
        run_action=lambda name: called.append(name) or SimpleNamespace(success=True),
    )

    assert (
        battle_training.TrainingMoveDifficultyAct().run(
            ctx, SimpleNamespace(node_name="TrainingMoveDifficulty")
        )
        is True
    )
    assert called == ["BaseMoveDown"]


def test_daily_gate_updates_battle_targets_state(monkeypatch):
    state = battle_training.values
    monkeypatch.setattr(state, "battle_targets", {})
    seen = []
    monkeypatch.setattr(
        store,
        "_training",
        SimpleNamespace(
            reco=lambda context, argv, func=None: seen.append(
                func(["战斗演习"])
            )
        ),
    )
    ctx = SimpleNamespace(
        get_node_data=lambda name: {
            "attach": {"战斗演习": "一", "资源筹备": "不进行"}
        }
    )

    assert (
        store.TrainingStopDailyReco().analyze(
            ctx, SimpleNamespace(node_name="TrainingStopDaily")
        )
        is None
    )

    assert state.battle_targets == {"战斗演习": "一"}
    assert seen == [True]
