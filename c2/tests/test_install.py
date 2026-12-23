"""scripts/install.py on a clean machine: the transformer that belongs to this checkout, the packages in .venv, the protobuf bindings."""
import runpy
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "install.py"


@pytest.fixture
def install(tmp_path, monkeypatch):
    """The script with its commands recorded instead of run."""
    ran = []
    monkeypatch.setattr(subprocess, "run", lambda command, **kw: ran.append(([str(part) for part in command], kw)))
    (tmp_path / "requirements.txt").write_text("")
    module = runpy.run_path(str(SCRIPT))
    module["main"].__globals__["ROOT"] = tmp_path
    return module["main"], ran, tmp_path


def test_it_fetches_the_transformer_then_the_packages_then_builds_the_bindings(install):
    main, ran, root = install
    main()
    lines = [" ".join(command) for command, _ in ran]
    order = [next(i for i, line in enumerate(lines) if text in line) for text in ("submodule update --init", "-m venv", "pip install", "generate_protobuf.py")]
    assert order == sorted(order), lines
    assert all(options["check"] and options["cwd"] == root for _, options in ran), "a step that fails must stop the installation"


def test_the_packages_go_into_venv_and_never_into_the_system(install):
    main, ran, root = install
    main()
    for command, _ in ran:
        if "pip" in command or any("generate_protobuf" in part for part in command):
            assert command[0].startswith(str(root / ".venv")), command


def test_an_existing_venv_is_kept(install):
    main, ran, root = install
    (root / ".venv").mkdir()
    main()
    assert not any("venv" in command for command, _ in ran)


def test_the_plain_folder_of_an_older_version_is_moved_away_and_not_deleted(install):
    main, ran, root = install
    (root / "transformer").mkdir()
    (root / "transformer" / "mine.py").write_text("x")
    main()
    assert [p.read_text() for p in root.glob("transformer.old-*/mine.py")] == ["x"]


def test_a_transformer_that_is_already_the_submodule_stays(install):
    main, ran, root = install
    (root / "transformer").mkdir()
    (root / "transformer" / ".git").write_text("gitdir: x")
    main()
    assert (root / "transformer" / ".git").is_file()


def test_the_empty_folder_of_a_plain_clone_stays_for_git(install):
    main, ran, root = install
    (root / "transformer").mkdir()
    main()
    assert not list(root.glob("transformer.old-*"))
