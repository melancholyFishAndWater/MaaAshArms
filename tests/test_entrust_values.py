"""委派运行状态与章节识别缓存的归属。"""

from types import SimpleNamespace

from maa.context import OrRecognitionResult

import entrust


def test_init_writes_current_run_state(monkeypatch):
    state = entrust.values
    monkeypatch.setattr(state, "target_chapter", "铁幕残照")
    monkeypatch.setattr(state, "stage_name", "旧关卡")
    monkeypatch.setattr(state, "level", 99)
    monkeypatch.setattr(state, "times", 9)
    monkeypatch.setattr(state, "number", 4)
    monkeypatch.setattr(state, "max", 5)
    monkeypatch.setattr(state, "move", "BaseMoveLeft")
    monkeypatch.setattr(
        entrust,
        "parse_attach",
        lambda *_: {"stage_name": "结晶废墟", "level": 5, "times": 2},
    )

    assert (
        entrust.EntrustInitAct().run(
            None, SimpleNamespace(node_name="EntrustInit")
        )
        is True
    )

    assert state.target_chapter == "边境巡回篇·上"
    assert state.stage_name == "结晶废墟"
    assert state.level == 5
    assert state.times == 2
    assert state.number == 0
    assert state.max == 0
    assert state.move == "BaseMoveRight"


def test_chapter_reco_updates_values_state(monkeypatch):
    state = entrust.values
    monkeypatch.setattr(state, "current_chapter_name", "边境巡回篇·上")
    monkeypatch.setattr(state, "target_chapter", "废都残响篇")
    monkeypatch.setattr(state, "last_click_next", False)
    results = iter(
        [
            SimpleNamespace(
                hit=True,
                best_result=OrRecognitionResult(
                    [
                        SimpleNamespace(
                            hit=True,
                            name="边境巡回篇·下",
                        )
                    ]
                ),
            ),
            SimpleNamespace(hit=True),
        ]
    )
    context = SimpleNamespace(
        run_recognition_direct=lambda *args, **kwargs: next(results)
    )

    result = entrust.EntrustClickSwitchChapterReco().analyze(
        context, SimpleNamespace(node_name="EntrustClickSwitchChapter", image=None)
    )

    assert result == [1247, 280, 1, 1]
    assert state.current_chapter_name == "边境巡回篇·下"
    assert state.last_click_next is True
