"""清理工具的回归：链接不跟随、坏配置不崩、只读项与 dry-run 计划一致。"""

import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

from tools.cleanup import cli
from tools.cleanup.lib import config, fs, pytest_cache, temp_clean


def _old(path: Path, days: int = 10) -> None:
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))


def test_config_non_object_falls_back(tmp_path, monkeypatch):
    bad = tmp_path / "config.json"
    bad.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATH", bad)
    assert config.load_config() == (config.DEFAULT_DAYS, list(config.DEFAULT_IGNORE))


def test_config_boolean_days_falls_back(tmp_path, monkeypatch):
    bad = tmp_path / "config.json"
    bad.write_text('{"days": true, "ignore": ["custom"]}', encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATH", bad)
    assert config.load_config() == (config.DEFAULT_DAYS, ["custom"])


def test_empty_root_is_rejected(capsys):
    assert cli.main(["temp", "--root", "", "--dry-run"]) == 2
    assert "--root 不能为空" in capsys.readouterr().out


def test_ignore_and_cache_names_are_case_insensitive(tmp_path):
    root = tmp_path / "temp"
    ignored = root / "Flow"
    ignored.mkdir(parents=True)
    old = ignored / "old.txt"
    old.write_text("old", encoding="utf-8")
    _old(old)

    report = temp_clean.clean(root, 7, {"flow"}, dry_run=False)
    assert report.failed == []
    assert old.exists()
    assert pytest_cache.is_pytest_cache_name(".PYTEST_CACHE")
    assert pytest_cache.is_pytest_cache_name("Pytest-Cache-Files-abc")


def test_cleanup_ignore_file_skips_files_and_directories(tmp_path):
    root = tmp_path / "temp"
    root.mkdir()
    (root / ".cleanupignore").write_text(
        "# keep these\nkeep.txt\nprotected/\n*.log\nsub/secret.bin\n",
        encoding="utf-8",
    )
    kept = [
        root / "sub" / "keep.txt",
        root / "protected" / "old.bin",
        root / "x.log",
        root / "sub" / "y.log",
        root / "sub" / "secret.bin",
    ]
    for path in kept:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("keep", encoding="utf-8")
        _old(path)
    removed = root / "old.bin"
    removed.write_text("remove", encoding="utf-8")
    _old(removed)

    assert cli.main(["temp", "--root", str(root), "--allow-any-root"]) == 0
    assert all(path.exists() for path in kept)
    assert not removed.exists()
    assert (root / ".cleanupignore").exists()


def test_ignore_file_missing_is_argument_error(tmp_path, capsys):
    root = tmp_path / "temp"
    root.mkdir()
    assert (
        cli.main(
            [
                "temp",
                "--root",
                str(root),
                "--allow-any-root",
                "--ignore-file",
                str(tmp_path / "missing.cleanupignore"),
                "--dry-run",
            ]
        )
        == 2
    )
    assert "--ignore-file 不存在" in capsys.readouterr().out


@pytest.mark.skipif(os.name != "nt", reason="Windows junction-specific regression")
def test_remove_tree_does_not_follow_junction(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_text("keep", encoding="utf-8")
    link = tmp_path / "cache"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
        check=True,
        capture_output=True,
    )

    errors = []
    assert fs.remove_tree(link, errors) is True
    assert not link.exists()
    assert sentinel.read_text(encoding="utf-8") == "keep"
    assert errors == []


def test_temp_clean_removes_read_only_file(tmp_path):
    root = tmp_path / "temp"
    root.mkdir()
    old = root / "old.txt"
    old.write_text("old", encoding="utf-8")
    _old(old)
    old.chmod(stat.S_IREAD)

    report = temp_clean.clean(root, 7, set(), dry_run=False)
    assert report.failed == []
    assert not old.exists()


def test_dry_run_reports_directories_emptied_by_planned_files(tmp_path):
    root = tmp_path / "temp"
    old = root / "old"
    nested = old / "deep" / "empty"
    nested.mkdir(parents=True)
    (old / "a.txt").write_text("a", encoding="utf-8")
    (old / "deep" / "b.txt").write_text("b", encoding="utf-8")
    _old(old / "a.txt")
    _old(old / "deep" / "b.txt")

    dry = temp_clean.clean(root, 7, set(), dry_run=True, now=time.time())
    assert {p.as_posix() for p in dry.removed_files} == {"old/a.txt", "old/deep/b.txt"}
    assert {p.as_posix() for p in dry.removed_dirs} == {
        "old",
        "old/deep",
        "old/deep/empty",
    }
    assert (old / "a.txt").exists()

    real = temp_clean.clean(root, 7, set(), dry_run=False, now=time.time())
    assert {p.as_posix() for p in real.removed_dirs} == {
        p.as_posix() for p in dry.removed_dirs
    }
    assert not old.exists()
