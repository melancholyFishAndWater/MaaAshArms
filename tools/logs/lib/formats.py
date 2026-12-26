"""MaaFramework 原生日志格式；供日志检索与绘图共用，不依赖消费者。"""
import re

LINE_RE = re.compile(
    r"^\[(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3,6})\]"
    r"\[(?P<lvl>[A-Z]{3})\]"
    r"\[(?P<px>Px\d+)\]\[(?P<tx>Tx\d+)\]"
    r"\[(?P<src>[^\]]+)\]\[L\d+\]\[(?P<func>[^\]]*)\]\s?(?P<msg>.*)$"
)
NODE_DONE_RE = re.compile(
    r"PipelineTask node done \[result=(\{.*\})\] \[task_id_=(\d+)\]\s*$"
)
TASK_START_RE = re.compile(r"task start: \[cb_detail=(\{.*\})\]\s*$")
TASK_END_RE = re.compile(r"task end: \[cb_detail=(\{.*\})\] \[ret=(\w+)\]\s*$")
# MaaFW 5.x 的事件总线任务起止：没有 `task start:` / `PipelineTask node done` 时，
# 任务清单仍要从这里建；`details` 里带 entry / task_id，和旧消息字段同名。
TASKER_TASK_RE = re.compile(
    r"\[msg=Tasker\.Task\.(?P<kind>Starting|Succeeded|Failed)\]\s*"
    r"\[details=(?P<details>\{.*\})\]\s*$"
)
# 事件总线里的节点终态（完成 / 失败）。只匹配 EventDispatcher 的 `!!!OnEventNotify!!!`
# 行：AgentClient 的 `tasker_event_sink` 副本用 `[message=...] [details_json=...]`，
# 不会被这个 `[msg=...]` 模式匹配，避免同一节点事件被计两次。
NODE_EVENT_RE = re.compile(
    r"\[msg=Node\.PipelineNode\.(?P<kind>Succeeded|Failed)\]\s*"
    r"\[details=(?P<details>\{.*\})\]\s*$"
)
