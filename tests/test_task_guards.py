from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import entrust
import escort
import factory_fast


@pytest.mark.parametrize("state", [None, False, True])
def test_fast_factory_propagates_result(monkeypatch, state):
    error = Mock()
    monkeypatch.setattr(factory_fast.log, "error", error)
    detail = None if state is None else SimpleNamespace(status=SimpleNamespace(succeeded=state))
    ctx = SimpleNamespace(run_task=Mock(return_value=detail))
    arg = SimpleNamespace(node_name="FastStartOrgTask", task_detail=SimpleNamespace(entry="TaskAuto"))
    assert factory_fast.FastStartOrgTaskAct().run(ctx, arg) is (state is True)
    ctx.run_task.assert_called_once_with("TaskAuto")
    assert error.call_count == (0 if state else 1)


def test_entrust_init_resets_previous_direction(monkeypatch):
    state = entrust.values
    for name in ("stage_name", "target_chapter", "level", "move"):
        monkeypatch.setattr(state, name, getattr(state, name))
    monkeypatch.setattr(entrust, "parse_attach", lambda *_: dict(stage_name="结晶废墟", level=5, times=1))
    monkeypatch.setattr(state, "move", "BaseMoveLeft")
    assert entrust.EntrustInitAct().run(None, SimpleNamespace(node_name="EntrustInit"))
    assert state.move == "BaseMoveRight"


@pytest.mark.parametrize("empty_x", [None, 666, 782, 898, 1014])
def test_escort_required_slots(empty_x):
    plus = SimpleNamespace(hit=empty_x is not None, box=[empty_x, 196, 98, 99])
    ctx = SimpleNamespace(run_recognition=Mock(return_value=plus))
    result = escort.EscortProbeRequiredSlotsReco().analyze(ctx, SimpleNamespace(image=None))
    assert (result is not None) is (empty_x is None)
    ctx.run_recognition.assert_called_once_with("EscortProbeEmptySlot", None)


def test_escort_probe_failure_does_not_confirm():
    ctx = SimpleNamespace(run_recognition=Mock(return_value=None))
    assert escort.EscortProbeRequiredSlotsReco().analyze(ctx, SimpleNamespace(image=None)) is None
