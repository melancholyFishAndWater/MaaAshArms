"""订单工厂状态对象的写入与初始化边界。"""

from types import SimpleNamespace

import factory
from rect import offset


def test_init_resets_run_state_but_keeps_built_times(monkeypatch):
    state = factory.values
    monkeypatch.setattr(state, "build_number", 7)
    monkeypatch.setattr(state, "built_times", 3)
    monkeypatch.setattr(state, "global_build_items", [object()])
    monkeypatch.setattr(state, "will_be_rewarded_item", object())
    monkeypatch.setattr(state, "choose_number_hit_box", (1, 2, 3, 4))

    assert (
        factory.FactoryInitAct().run(
            None, SimpleNamespace(node_name="FactoryInit")
        )
        is True
    )

    assert state.build_number == 1
    assert state.built_times == 3
    assert state.global_build_items == []
    assert state.will_be_rewarded_item is None
    assert state.choose_number_hit_box is None


def test_choose_start_success_increments_built_times(monkeypatch):
    state = factory.values
    monkeypatch.setattr(state, "built_times", 2)

    assert (
        factory.FactoryChooseStartSuccessAct().run(
            None, SimpleNamespace(node_name="FactoryChooseStartSuccess")
        )
        is True
    )
    assert state.built_times == 3


def test_choose_number_writes_current_choice_to_values(monkeypatch):
    state = factory.values
    monkeypatch.setattr(state, "build_number", 1)
    monkeypatch.setattr(state, "choose_number_hit_box", None)
    build_item = SimpleNamespace(
        box=(100, 200, 50, 40),
        get_state=lambda context: "choose_number",
    )
    monkeypatch.setattr(
        factory,
        "_get_build_items_now",
        lambda context, image: [build_item],
    )
    argv = SimpleNamespace(
        node_name="FactoryChooseNumber",
        image=None,
        custom_recognition_param='{"once_build_number": 5}',
    )

    result = factory.FactoryChooseNumberReco().analyze(None, argv)

    expected = offset(build_item.box, ((5 - 1) * 75 - 900, 150, -13, -15))
    assert result == expected
    assert state.build_number == 5
    assert state.choose_number_hit_box == expected


def test_reward_end_removes_selected_item_from_values(monkeypatch):
    state = factory.values
    first = object()
    second = object()
    monkeypatch.setattr(state, "global_build_items", [first, second])
    monkeypatch.setattr(state, "will_be_rewarded_item", first)

    assert (
        factory.FactoryClickRewardEndAct().run(
            None, SimpleNamespace(node_name="FactoryClickRewardEnd")
        )
        is True
    )
    assert state.global_build_items == [second]
    assert state.will_be_rewarded_item is None
