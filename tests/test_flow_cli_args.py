"""flow 的 --vision / --on-error 只吃各自的值，不吞位置参数 log。"""

from tools.drawing.lib.flowlog.cli import create_argument_parser


def _parse(*argv: str):
    return create_argument_parser("flow").parse_args(list(argv))


def test_vision_before_log_keeps_positional_log():
    args = _parse("--vision", "DIR", "LOG")
    assert args.log == "LOG"
    assert args.vision == ["DIR"]
    assert args.on_error is None


def test_on_error_after_log_keeps_positional_log():
    args = _parse("LOG", "--on-error", "ERR")
    assert args.log == "LOG"
    assert args.vision is None
    assert args.on_error == ["ERR"]


def test_repeated_vision_and_on_error_append_in_order():
    args = _parse(
        "LOG",
        "--vision", "V1",
        "--on-error", "E1",
        "--vision", "V2",
        "--on-error", "E2",
    )
    assert args.log == "LOG"
    assert args.vision == ["V1", "V2"]
    assert args.on_error == ["E1", "E2"]
