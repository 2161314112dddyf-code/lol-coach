"""Contract for the public-privacy gate and the local-path resolver."""
import json
import os
from pathlib import Path

import pytest

from lol_coach import local_paths
from scripts.check_public_privacy import ALLOWED_ACCOUNTS, find_violations, scan


@pytest.mark.parametrize("line", [
    r"C:\Users\alice\Documents\League of Legends\Replays\HN1-1.rofl",  # privacy-gate: allow
    "C:/Users/someone/AppData/Local/x",  # privacy-gate: allow
    r"source = Path(r'C:\Users\nobody\Desktop\a.rofl')",  # privacy-gate: allow
])
def test_gate_detects_real_account_paths(line):
    assert find_violations(line)


@pytest.mark.parametrize("line", [
    r"C:\Users\<user>\Documents\League of Legends\Replays\a.rofl",
    "C:/Users/<user>/AppData/Local/x",
    r"C:\Users\Student\secret.rofl",
    "C:/Users/example",
    "no path here",
])
def test_gate_allows_documented_placeholders(line):
    assert find_violations(line) == []


def test_gate_repository_is_clean():
    root = Path(__file__).resolve().parents[1]
    assert scan(root) == []


def test_local_paths_use_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("LOL_REPLAY_DIR", str(tmp_path / "replays"))
    monkeypatch.setenv("LOL_GAME_DIR", str(tmp_path / "game"))
    import importlib
    importlib.reload(local_paths)
    assert local_paths.REPLAY_DIR == tmp_path / "replays"
    assert local_paths.GAME_DIR == tmp_path / "game"
    monkeypatch.undo()
    importlib.reload(local_paths)


def test_local_paths_are_absolute_by_default():
    assert local_paths.REPLAY_DIR.is_absolute()
    assert local_paths.GAME_DIR.is_absolute()


def test_explicit_marker_suppresses_a_known_test_fixture():
    assert find_violations(r"C:\Users\alice\x  # privacy-gate: allow") == []
