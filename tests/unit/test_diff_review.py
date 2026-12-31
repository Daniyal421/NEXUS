"""Coding mode: edits show a diff in the approval, and per-project build/test commands run unasked."""
from __future__ import annotations

from pathlib import Path

from nexus.security.policy import RiskLevel
from nexus.tools.filesystem import CreateFile, EditFile
from nexus.tools.terminal import RunCommand, project_approved
from tests.helpers import FakeProvider, make_services


def test_edit_preview_is_a_unified_diff(tmp_path):
    f = tmp_path / "app.py"
    f.write_text("a = 1\nb = 2\nc = 3\n")
    s = make_services(FakeProvider([]), security__allowed_roots=[str(tmp_path)])
    tool = EditFile()
    diff = tool.preview(tool.Args(path=str(f), old_text="b = 2", new_text="b = 20"), s)
    assert "--- a/app.py" in diff and "-b = 2\n" in diff and "+b = 20\n" in diff
    new = CreateFile().preview(CreateFile.Args(path=str(tmp_path / "n.txt"), content="hi\n"), s)
    assert "+hi" in new


def test_project_commands(tmp_path):
    proj = tmp_path / "site"
    (proj / "src").mkdir(parents=True)
    approved = {str(proj): ["npm test", "make"]}
    assert project_approved(["npm", "test"], proj / "src", approved)
    assert project_approved(["make", "-j4"], proj, approved)
    assert not project_approved(["npm", "install"], proj, approved)
    assert not project_approved(["npm", "test"], tmp_path, approved)  # outside the project


def test_run_command_uses_project_approval_but_never_for_destructive(tmp_path, monkeypatch):
    proj = tmp_path / "site"
    proj.mkdir()
    s = make_services(FakeProvider([]), security__allowed_roots=[str(tmp_path)])
    s.config.coding.project_commands = {str(proj): ["make", "rm"]}
    monkeypatch.setattr("nexus.tools.terminal.shutil.which", lambda p: "/usr/bin/" + p)
    t = RunCommand()
    assert t.assess(t.Args(command="make", cwd=str(proj)), s).level == RiskLevel.REVERSIBLE
    assert t.assess(t.Args(command="rm -rf build", cwd=str(proj)), s).level == RiskLevel.DESTRUCTIVE


def test_tilde_is_expanded_like_a_shell_would():
    import os

    from nexus.tools.terminal import parse_command

    assert parse_command("cat ~/notes.txt") == ["cat", os.path.expanduser("~/notes.txt")]
    assert parse_command("echo ~user") == ["echo", "~user"]


def test_write_code_refuses_plain_text(tmp_path):
    import asyncio

    from nexus.tools.base import ToolContext
    from nexus.tools.coding import WriteCode

    s = make_services(FakeProvider([]), security__allowed_roots=[str(tmp_path)])
    t = WriteCode()
    res = asyncio.run(t.run(t.Args(path=str(tmp_path / "a.txt"), instructions="say hi"), ToolContext(services=s)))
    assert not res.ok and "create_file" in res.summary
