"""明确修复的 issue 不叠加疑似过时，状态切换参与渲染选项。"""
from types import SimpleNamespace

import pytest

from tools.drawing.lib.cases import runner
from tools.drawing.lib.cases.pack import Case
from tools.drawing.lib.flow_from_log import FlowOptions, FlowResult


@pytest.mark.parametrize("fixed", [True, False])
def test_fixed_issue_stale_priority(monkeypatch, fixed):
    monkeypatch.setattr(runner, "is_marked", lambda issue: fixed)
    monkeypatch.setattr(runner, "_version_from_evidence", lambda case: "v1.0.0-beta.96")
    monkeypatch.setattr(runner, "_evidence_event_note", lambda case: None)
    monkeypatch.setattr(runner, "out_filename", lambda *args, **kwargs: "PYTHON-X.png")
    monkeypatch.setattr(runner, "log_digest", lambda case: "digest")
    monkeypatch.setattr(runner, "find_existing", lambda *args: ("PYTHON-X_疑似过时.png", {}))
    monkeypatch.setattr(runner, "code_stages", lambda: {})
    monkeypatch.setattr(runner, "repo_state", lambda: "head")
    renamed = []
    monkeypatch.setattr(runner, "rename_artifact", lambda *args: renamed.append(args[-1]))
    captured = []

    def render(*args, **kwargs):
        captured.append(kwargs["options"])
        result = object.__new__(FlowResult)
        result.skipped = True
        result.skip_reason = "test"
        return result

    monkeypatch.setattr(runner, "render_flow", render)
    options = FlowOptions(issue="PYTHON-X", stale_check=True)
    case = Case(label="test", log_text="synthetic")
    runner.run_case(case, options, outdir="unused", mermaid=False, force=False, manifest={"cases": {}})
    assert captured[0].stale_check is not fixed
    assert options.stale_check is True
    if fixed:
        assert captured[0].stale is None
        assert any("v1.0.0-beta.96" in text for text, _kind in captured[0].extra_notes)
        assert renamed == ["PYTHON-X.png"]
    else:
        assert renamed == []
