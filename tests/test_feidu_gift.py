"""每日赠礼完成识别的状态归属与任务切换清理。"""

from types import SimpleNamespace

from maa.context import OCRResult

import feidu_gift
from rect import DEFAULT_HIT_BOX


def _run(monkeypatch, task_id, current_text):
    recognition = SimpleNamespace(
        reco_id=11,
        box=[1, 2, 3, 4],
        best_result=OCRResult([1, 2, 3, 4], 1.0, "x5"),
    )
    context = SimpleNamespace(
        tasker=SimpleNamespace(
            get_latest_node=lambda name: SimpleNamespace(recognition=recognition)
        )
    )
    argv = SimpleNamespace(
        node_name="GiftBranchFinish",
        image=object(),
        task_detail=SimpleNamespace(task_id=task_id),
    )
    monkeypatch.setattr(
        feidu_gift,
        "ocr",
        lambda *args, **kwargs: SimpleNamespace(text=current_text),
    )
    return feidu_gift.GiftBranchFinishReco().analyze(context, argv)


def test_task_change_clears_state_and_records_original(monkeypatch):
    state = feidu_gift.values
    monkeypatch.setattr(state, "diff_gift_count", {99: 2})
    monkeypatch.setattr(state, "org_gift_count", {99: 8})
    monkeypatch.setattr(state, "current_task_id", 7)

    assert _run(monkeypatch, task_id=42, current_text="x4") is None

    assert state.current_task_id == 42
    assert state.diff_gift_count == {11: 1}
    assert state.org_gift_count == {11: 5}


def test_three_points_complete_gift_and_clear_task_owner(monkeypatch):
    state = feidu_gift.values
    monkeypatch.setattr(state, "diff_gift_count", {})
    monkeypatch.setattr(state, "org_gift_count", {})
    monkeypatch.setattr(state, "current_task_id", None)

    assert _run(monkeypatch, task_id=42, current_text="x4") is None
    assert _run(monkeypatch, task_id=42, current_text="x3") is None
    assert _run(monkeypatch, task_id=42, current_text="x2") is DEFAULT_HIT_BOX
    assert state.current_task_id is None
