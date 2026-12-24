"""StopTask 可直接退出 run_next，没有 PipelineTask node done。"""

from tools.drawing.lib.flowlog.logparse import parse_log


def _parse(*messages):
    text = "".join(
        f"[2026-12-25 00:16:22.{i:03}][INF][Px1][Tx2][PipelineTask.cpp][L1][run_next] {msg}\n"
        for i, msg in enumerate(messages)
    )
    return parse_log(text, None, None, 28, False, "Px1")


FIRST = 'PipelineTask node done [result={"name":"First","completed":true,"action_id":1}] [task_id_=28]'
RAW = 'reco [result={"name":"Last","algorithm":"Or","box":null,"reco_id":42}]'
HIT = (
    '[msg=Node.Recognition.Succeeded] [details={"task_id":28,"name":"Last","reco_id":42,'
    '"reco_details":{"algorithm":"Or","box":[0,0,0,0]}}]'
)
STOP = (
    '[msg=Node.Action.Succeeded] [details={"task_id":28,"name":"Last","action_id":2,'
    '"action_details":{"action":"StopTask","success":true}}]'
)


def test_stop_after_inverse_without_done():
    parsed = _parse(
        FIRST,
        RAW,
        HIT,
        '[msg=Node.NextList.Succeeded] [details={"task_id":28,"name":"Parent","list":[{"name":"Last"}]}]',
        STOP,
        STOP.replace("msg=", "message=").replace("details=", "details_json="),
        "need_to_stop [hit_name=Last] [task_id_=28]",
    )
    assert [s.name for s in parsed.steps] == ["First", "Last"]
    last = parsed.steps[-1]
    assert (last.dispatcher, last.reco_id, last.action) == ("Parent", 42, "StopTask")
    assert last.completed and last.action_ok and last.box == [0, 0, 0, 0]
    assert parsed.attempts[-1].kind == "hit"


def test_stop_is_scoped_and_does_not_duplicate_done():
    done = 'PipelineTask node done [result={"name":"Last","completed":true,"action_id":2,"node_id":7}] [task_id_=28]'
    assert [s.node_id for s in _parse(STOP, done).steps] == [7]
    assert (
        len(
            _parse(
                FIRST,
                STOP.replace(":28", ":29"),
                STOP.replace("StopTask", "Click"),
                "need_to_stop [hit_name=Last] [task_id_=28]",
            ).steps
        )
        == 1
    )


def test_stop_preserves_recognition_only_prefix():
    parsed = _parse(
        'reco [result={"name":"First","box":[1,2,3,4],"reco_id":41}]', RAW, HIT, STOP
    )
    assert [s.name for s in parsed.steps] == ["First", "Last"]
    assert parsed.steps[-1].action == "StopTask"
