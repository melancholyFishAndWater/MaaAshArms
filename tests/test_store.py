"""第一层：持久化与日期门控的业务契约，不断言框架调用时机。"""
import inspect
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import store


class Clock(datetime):
    current = datetime(2026, 11, 16, 4, 59)

    @classmethod
    def now(cls, tz=None):
        return cls.current


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(store.Store, "data_dir", property(lambda self: tmp_path))
    return tmp_path


@pytest.fixture
def clock(monkeypatch):
    Clock.current = datetime(2026, 11, 16, 4, 59)
    monkeypatch.setattr(store, "datetime", Clock)
    return Clock


def _argv():
    return SimpleNamespace(custom_recognition_param=None, node_name="GiftStopDaily")


def test_data_dir_is_store_under_log_dir():
    repo_root = Path(__file__).resolve().parents[1]
    value = store.Store[bool]("data_dir_probe.json", lambda: False)
    assert value.data_dir == repo_root / "debug" / "store"


def test_store_default_roundtrip_and_invalid_state(data_dir):
    default = []
    value = store.Store[list]("state.json", lambda: default)
    assert value.value == []
    value.value.append(1)
    assert default == []
    value.set([1])
    assert store.Store[list]("state.json", lambda: default).value == [1]
    assert list(data_dir.glob("*.tmp")) == []

    (data_dir / "bad.json").write_text('"wrong type"', encoding="utf-8")
    fallback = store.Store[list]("bad.json", lambda: default)
    assert fallback.value == []
    fallback.value.append(2)
    assert default == []


def test_store_failed_replace_restores_value_and_cleans_temp(data_dir, monkeypatch):
    value = store.Store[bool]("state.json", lambda: False)
    value.set(True)

    def fail(*args):
        raise OSError("test replace failure")

    monkeypatch.setattr(store.os, "replace", fail)
    value.set(False)
    assert value.value is True
    assert store.Store[bool]("state.json", lambda: False).value is True
    assert list(data_dir.glob("*.tmp")) == []


def test_date_is_abstract_base(data_dir):
    assert inspect.isabstract(store.Date)
    with pytest.raises(TypeError):
        store.Date[bool]("date.json", False, "测试")


def test_date_roundtrip_and_daily_cross_day_reset(data_dir, clock):
    daily = store.Daily[bool]("daily.json", False, "每日赠礼")
    assert daily.get_now() == datetime(2026, 11, 15, 23, 59)
    assert daily.get_value() is False
    assert daily.act(_argv(), True)
    assert store.Daily[bool]("daily.json", False, "每日赠礼").get_value() is True
    clock.current = datetime(2026, 11, 16, 5, 0)
    assert daily.get_value() is False


def test_weekly_and_monthly_period_reset(data_dir, clock):
    clock.current = datetime(2026, 11, 16, 12, 0)
    weekly = store.Weekly[bool]("weekly.json", False, "每周")
    monthly = store.Monthly[bool]("monthly.json", False, "每月")
    weekly.act(_argv(), True)
    monthly.act(_argv(), True)

    clock.current = datetime(2026, 11, 22, 12, 0)
    assert weekly.get_value() is True
    clock.current = datetime(2026, 11, 23, 12, 0)
    assert weekly.get_value() is False
    clock.current = datetime(2026, 12, 1, 12, 0)
    assert monthly.get_value() is False


@pytest.mark.parametrize("params,done,expected_hit", [
    (None, False, False),
    (None, True, True),
    ('{"enable": false}', True, False),
])
def test_daily_gate_business_contract(data_dir, params, done, expected_hit):
    """只约束是否跳过业务任务，不约束通过哪次框架调用优化扫描。"""
    daily = store.Daily[bool]("t.json", False, "每日赠礼")
    if done:
        daily.act(_argv(), True)
    argv = _argv()
    argv.custom_recognition_param = params
    ctx = SimpleNamespace(override_pipeline=lambda patch: True)
    result = daily.reco(ctx, argv)
    assert (result is not None) == expected_hit


def test_daily_gate_uses_custom_completion_policy(data_dir):
    daily = store.Daily[int]("count.json", 0, "订单工厂")
    ctx = SimpleNamespace(override_pipeline=lambda patch: True)
    daily.act(_argv(), 2)
    assert daily.reco(ctx, _argv(), func=lambda value: value >= 3) is None
    daily.act(_argv(), 3)
    assert daily.reco(ctx, _argv(), func=lambda value: value >= 3) is not None


def test_factory_gate_uses_current_count(data_dir, monkeypatch):
    daily = store.Daily[int]("factory.json", 0, "订单工厂")
    monkeypatch.setattr(store, "_factory", daily)
    monkeypatch.setattr(store.factory.values, "built_times", 0)
    argv = SimpleNamespace(node_name="FactoryStopDailyReco", custom_recognition_param=None)
    daily.act(argv, 2)
    ctx = SimpleNamespace(override_pipeline=lambda patch: True)
    assert store.FactoryStopDailyReco().analyze(ctx, argv) is None
    assert store.factory.values.built_times == 2
