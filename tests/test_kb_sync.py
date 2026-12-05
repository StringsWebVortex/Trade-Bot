"""Tests for the repository knowledge-base indexer.

The index is a deterministic derived artifact: path discovery, hashing, symbol
extraction, incremental reuse, stale detection, and all CLI modes are exercised
without invoking a real Git process.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import tools.kb_sync as kb_sync

SCRIPT = Path(kb_sync.__file__).resolve()


def test_sh_returns_stdout_and_uses_checked_text_capture(monkeypatch):
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(stdout="git output\n")

    monkeypatch.setattr(kb_sync.subprocess, "run", fake_run)
    assert kb_sync.sh("git", "status") == "git output\n"
    assert calls == [
        (
            ("git", "status"),
            {"capture_output": True, "text": True, "check": True},
        )
    ]


def test_wanted_requires_existing_non_ignored_repository_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    names = (
        "src/good.py",
        "node_modules/pkg/index.js",
        "dist/app.js",
        "build/generated.py",
        ".kb/index.json",
        "image.png",
        "archive.zip",
        "lockfile.lock",
    )
    for name in names:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("content", encoding="utf-8")

    assert kb_sync.wanted("src/good.py")
    assert not kb_sync.wanted("missing.py")
    assert not kb_sync.wanted("node_modules/pkg/index.js")
    assert not kb_sync.wanted("dist/app.js")
    assert not kb_sync.wanted("build/generated.py")
    assert not kb_sync.wanted(".kb/index.json")
    assert not kb_sync.wanted("image.png")
    assert not kb_sync.wanted("archive.zip")
    assert not kb_sync.wanted("lockfile.lock")


def test_tracked_filters_git_output_through_wanted(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "pkg.js").write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        kb_sync,
        "sh",
        lambda *args: "src/a.py\nnode_modules/pkg.js\nmissing.py\nimage.png\n",
    )
    assert kb_sync.tracked() == {"src/a.py"}


def test_digest_uses_the_legacy_non_security_sha1_fingerprint(tmp_path):
    path = tmp_path / "source.py"
    path.write_bytes(b"legacy index fingerprint")
    expected = hashlib.sha1(b"legacy index fingerprint", usedforsecurity=False).hexdigest()
    assert kb_sync.digest(path) == expected


def test_python_symbols_include_functions_classes_and_async_functions(tmp_path):
    path = tmp_path / "symbols.py"
    path.write_text(
        "class Box:\n    pass\n\ndef build():\n    return Box()\n\nasync def load():\n    return 1\n",
        encoding="utf-8",
    )
    symbols = kb_sync.symbols(path)
    assert {(item["name"], item["kind"]) for item in symbols} == {
        ("Box", "ClassDef"),
        ("build", "FunctionDef"),
        ("load", "AsyncFunctionDef"),
    }
    assert all(item["line"] <= item["end"] for item in symbols)


def test_python_syntax_errors_are_recorded_without_aborting_indexing(tmp_path):
    path = tmp_path / "broken.py"
    path.write_text("def broken(:\n", encoding="utf-8")
    assert kb_sync.symbols(path) == [{"error": "syntax"}]


def test_javascript_symbols_include_functions_classes_and_const_arrows(tmp_path):
    path = tmp_path / "symbols.ts"
    path.write_text(
        "export async function load() {}\nclass Box {}\nconst build = async () => {};\n",
        encoding="utf-8",
    )
    found = kb_sync.symbols(path)
    assert {item["name"] for item in found} == {"load", "Box", "build"}
    assert all(item["line"] > 0 for item in found)


def test_non_source_files_have_no_symbols(tmp_path):
    path = tmp_path / "README.md"
    path.write_text("# docs\n", encoding="utf-8")
    assert kb_sync.symbols(path) == []


def test_entry_and_load_support_missing_and_existing_indexes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "source.py"
    source.write_text("def f():\n    return 1\n", encoding="utf-8")
    monkeypatch.setattr(kb_sync, "IDX", tmp_path / ".kb" / "index.json")

    assert kb_sync.load() == {"files": {}}
    made = kb_sync.entry("source.py")
    assert made["hash"] == kb_sync.digest("source.py")
    assert made["symbols"][0]["name"] == "f"

    kb_sync.IDX.parent.mkdir()
    kb_sync.IDX.write_text(json.dumps({"files": {"source.py": made}}), encoding="utf-8")
    assert kb_sync.load() == {"files": {"source.py": made}}


def test_build_reuses_unchanged_entries_and_rebuilds_changed_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "same.py").write_text("def same(): pass\n", encoding="utf-8")
    (tmp_path / "changed.py").write_text("def changed(): pass\n", encoding="utf-8")
    reused = {"hash": kb_sync.digest("same.py"), "symbols": [{"name": "kept"}]}
    old = {
        "files": {
            "same.py": reused,
            "changed.py": {"hash": "stale", "symbols": []},
            "orphan.py": {"hash": "orphan", "symbols": []},
        }
    }
    monkeypatch.setattr(kb_sync, "tracked", lambda: {"same.py", "changed.py"})
    new = kb_sync.build(old)
    assert new["files"]["same.py"] is reused
    assert new["files"]["changed.py"] == kb_sync.entry("changed.py")
    assert set(new["files"]) == {"same.py", "changed.py"}


def test_check_reports_orphans_stale_hashes_and_unindexed_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("same.py", "stale.py", "new.py"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    monkeypatch.setattr(kb_sync, "tracked", lambda: {"same.py", "stale.py", "new.py"})
    index = {
        "files": {
            "same.py": {"hash": kb_sync.digest("same.py")},
            "stale.py": {"hash": "old"},
            "orphan.py": {"hash": "gone"},
        }
    }
    assert kb_sync.check(index) == [
        "STALE stale.py",
        "ORPHAN orphan.py",
        "UNINDEXED new.py",
    ]


def _run_cli(monkeypatch, tmp_path, argv, git_files=""):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), *argv])
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=git_files),
    )
    output = io.StringIO()
    with contextlib.redirect_stdout(output), pytest.raises(SystemExit) as excinfo:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    return excinfo.value.code, output.getvalue()


def test_cli_check_succeeds_for_a_current_index(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_text("value = 1\n", encoding="utf-8")
    digest = hashlib.sha1(source.read_bytes(), usedforsecurity=False).hexdigest()
    index = tmp_path / ".kb" / "index.json"
    index.parent.mkdir()
    index.write_text(
        json.dumps({"files": {"source.py": {"hash": digest, "symbols": []}}}),
        encoding="utf-8",
    )
    code, output = _run_cli(monkeypatch, tmp_path, ["--check"], "source.py\n")
    assert code == 0
    assert output.strip() == "KB OK"


def test_cli_check_fails_for_a_stale_index(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_text("value = 2\n", encoding="utf-8")
    index = tmp_path / ".kb" / "index.json"
    index.parent.mkdir()
    index.write_text(
        json.dumps({"files": {"source.py": {"hash": "old", "symbols": []}}}),
        encoding="utf-8",
    )
    code, output = _run_cli(monkeypatch, tmp_path, ["--check"], "source.py\n")
    assert code == 1
    assert "STALE source.py" in output


def test_cli_file_mode_updates_an_existing_source(tmp_path, monkeypatch):
    (tmp_path / "source.py").write_text("def f(): pass\n", encoding="utf-8")
    index = tmp_path / ".kb" / "index.json"
    index.parent.mkdir()
    index.write_text('{"files": {}}', encoding="utf-8")
    code, output = _run_cli(monkeypatch, tmp_path, ["--file", "source.py"])
    saved = json.loads(index.read_text(encoding="utf-8"))
    assert code == 0
    assert "indexed 1 files" in output
    assert saved["files"]["source.py"]["symbols"][0]["name"] == "f"


def test_cli_file_mode_removes_missing_or_excluded_sources(tmp_path, monkeypatch):
    index = tmp_path / ".kb" / "index.json"
    index.parent.mkdir()
    index.write_text(
        json.dumps({"files": {"missing.py": {"hash": "old", "symbols": []}}}),
        encoding="utf-8",
    )
    code, output = _run_cli(monkeypatch, tmp_path, ["--file", "missing.py"])
    assert code == 0
    assert "indexed 0 files" in output
    assert json.loads(index.read_text(encoding="utf-8")) == {"files": {}}


def test_cli_full_mode_rebuilds_the_index(tmp_path, monkeypatch):
    (tmp_path / "source.py").write_text("class Source: pass\n", encoding="utf-8")
    code, output = _run_cli(monkeypatch, tmp_path, [], "source.py\n")
    saved = json.loads((tmp_path / ".kb" / "index.json").read_text(encoding="utf-8"))
    assert code == 0
    assert "indexed 1 files" in output
    assert saved["files"]["source.py"]["symbols"][0]["name"] == "Source"


def test_cli_file_mode_removes_an_existing_but_excluded_source(tmp_path, monkeypatch):
    (tmp_path / "image.png").write_bytes(b"image")
    index = tmp_path / ".kb" / "index.json"
    index.parent.mkdir()
    index.write_text(
        json.dumps({"files": {"image.png": {"hash": "old", "symbols": []}}}),
        encoding="utf-8",
    )
    code, output = _run_cli(monkeypatch, tmp_path, ["--file", "image.png"])
    assert code == 0
    assert "indexed 0 files" in output
    assert json.loads(index.read_text(encoding="utf-8")) == {"files": {}}
