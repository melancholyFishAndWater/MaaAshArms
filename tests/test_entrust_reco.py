"""委派链的纯决策识别：领奖窗口与"剩余次数是否已满"。"""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import entrust
from rect import DEFAULT_HIT_BOX


@pytest.fixture(autouse=True)
def _reward_window(tmp_path, monkeypatch):
    """每个用例一份落在 tmp_path 的领奖窗口 Store，不写真实 debug 目录。"""
    import store

    monkeypatch.setattr(store.Store, "data_dir", property(lambda self: tmp_path))
    monkeypatch.setattr(
        entrust,
        "_rewardable_by_timestamp",
        store.Store[str]("entrust_rewardable_by_timestamp", lambda: "0"),
    )


def _set_window(timestamp: datetime) -> None:
    entrust._rewardable_by_timestamp.set(str(timestamp.timestamp()))


def test_get_reward_reco_without_window():
    """没有窗口就不命中——本轮任务链没成功委派，没记下可领取时间。"""
    assert entrust.EntrustRewardableNowReco().analyze(None, None) is None


def test_get_reward_reco_waits_before_due():
    """没到可领取时间就不命中：委派刚发出去，还在跑。"""
    _set_window(datetime.now() + timedelta(seconds=10))

    assert entrust.EntrustRewardableNowReco().analyze(None, None) is None
    assert not entrust._rewardable_by_timestamp.is_default()


def test_get_reward_reco_hits_when_due():
    """命中不代表已领取。"""
    _set_window(datetime.now() - timedelta(seconds=1))

    assert entrust.EntrustRewardableNowReco().analyze(None, None) is DEFAULT_HIT_BOX
    assert not entrust._rewardable_by_timestamp.is_default()


def test_training_reward_reco_keeps_window():
    """训练所允许提前等待，仍然保留时间点。"""
    _set_window(datetime.now() + timedelta(seconds=10))

    assert entrust.EntrustRewardableLateReco().analyze(None, None) is DEFAULT_HIT_BOX
    assert not entrust._rewardable_by_timestamp.is_default()


def test_reward_timeout_then_late_confirm():
    """领取超时不清时间点；训练所那条不看时间还能再命中；结算确认后才清。"""
    _set_window(datetime.now() - timedelta(seconds=1))
    arg = SimpleNamespace(node_name="EntrustStopRewardTimeout")
    assert entrust.EntrustStopRewardTimeoutAct().run(None, arg)
    assert not entrust._rewardable_by_timestamp.is_default()
    assert entrust.EntrustRewardableLateReco().analyze(None, arg) is DEFAULT_HIT_BOX
    assert entrust.EntrustUpdateRewardAct().run(None, arg)
    assert entrust._rewardable_by_timestamp.is_default()
    assert entrust.EntrustRewardableLateReco().analyze(None, arg) is None
    assert entrust.EntrustRewardableNowReco().analyze(None, arg) is None


def test_new_dispatch_moves_window_forward():
    """新的出击成功把窗口推后；命中不消耗任何计数。"""
    _set_window(datetime.now() - timedelta(hours=1))
    assert entrust.EntrustClickStartSuccessAct().run(None, None)
    assert not entrust._rewardable_by_timestamp.is_default()
    assert float(entrust._rewardable_by_timestamp.value) > datetime.now().timestamp()
    assert entrust.EntrustRewardableNowReco().analyze(None, None) is None
    assert entrust.EntrustRewardableLateReco().analyze(None, None) is DEFAULT_HIT_BOX


class _FakeCtx:
    """`EntrustProbeTouchMaxReco` 用到的两个入口：`run_action` 与 `override_pipeline`。

    用真类而不是 `SimpleNamespace`：`number == 0` 那条分支走 `override_pipeline`
    （把本节点的 `next` 覆写成 `BaseTaskStopError`），`SimpleNamespace` 没有这个方法，
    用例会假红（`AttributeError: 'types.SimpleNamespace' object has no attribute
    'override_pipeline'`）。
    """

    def __init__(self) -> None:
        self.actions: list[str] = []
        self.overrides: list[dict] = []

    def run_action(self, name: str) -> None:
        self.actions.append(name)

    def override_pipeline(self, pipeline: dict) -> bool:
        self.overrides.append(pipeline)
        return True


def _touch_max_ctx() -> _FakeCtx:
    return _FakeCtx()


def _patch_ocr(monkeypatch, text="5"):
    monkeypatch.setattr(
        entrust, "get_ocr_level_times", lambda context, argv: SimpleNamespace(text=text)
    )


def test_touch_max_reco_stops_on_zero(monkeypatch):
    """实际委派数为 0 属不该出现的状态：覆写本节点 next 指向 BaseTaskStopError，命中一次收口。"""
    ctx = _touch_max_ctx()
    _patch_ocr(monkeypatch)
    monkeypatch.setattr(entrust.values, "number", 0)

    assert (
        entrust.EntrustProbeTouchMaxReco().analyze(
            ctx, SimpleNamespace(node_name="EntrustBranchTouchMax")
        )
        is DEFAULT_HIT_BOX
    )
    assert ctx.overrides == [{"EntrustBranchTouchMax": {"next": ["BaseTaskStopError"]}}]
    assert ctx.actions == []


def test_touch_max_reco_hits_when_full(monkeypatch):
    ctx = _touch_max_ctx()
    _patch_ocr(monkeypatch)
    monkeypatch.setattr(entrust.values, "number", 5)
    monkeypatch.setattr(entrust.values, "max", 20)
    monkeypatch.setattr(entrust.values, "times", 20)

    assert (
        entrust.EntrustProbeTouchMaxReco().analyze(
            ctx, SimpleNamespace(node_name="EntrustBranchTouchMax")
        )
        is DEFAULT_HIT_BOX
    )
    assert ctx.actions == []
    assert ctx.overrides == []


def test_touch_max_reco_waits_when_not_full(monkeypatch):
    ctx = _touch_max_ctx()
    _patch_ocr(monkeypatch)
    monkeypatch.setattr(entrust.values, "number", 5)
    monkeypatch.setattr(entrust.values, "max", 20)
    monkeypatch.setattr(entrust.values, "times", 10)

    assert (
        entrust.EntrustProbeTouchMaxReco().analyze(
            ctx, SimpleNamespace(node_name="EntrustBranchTouchMax")
        )
        is None
    )
    assert ctx.actions == []
    assert ctx.overrides == []
