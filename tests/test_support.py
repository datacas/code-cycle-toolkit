"""Shared helpers for tests that must not inherit the developer's agent host."""

from __future__ import annotations

import os
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


def isolate_current_directory(case: unittest.TestCase, parent: Path) -> None:
    """Run one test in a repository of its own, under the temporary `parent`.

    A dispatch without `cwd` uses the current directory, and read-only stages
    fingerprint it. Modules run in parallel against one checkout, so a driver
    test left there fails whenever anything else writes to it.
    """
    checkout = parent / "current"
    checkout.mkdir()
    for args in (("init", "-q", "-b", "main"),
                 ("-c", "user.name=Test", "-c", "user.email=t@example.com",
                  "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "base"),
                 ("remote", "add", "origin", "https://github.com/owner/api.git")):
        subprocess.run(["git", "-C", str(checkout), *args], check=True, capture_output=True)
    # Cleanups run last-in first-out: leave the directory before it is removed.
    case.addCleanup(os.chdir, os.getcwd())
    os.chdir(checkout)


_HOST_PREFIXES = ("HERDR_", "CODEX_", "CLAUDE_", "ORCA_")
_HOST_SETTINGS = {"CODE_CYCLE_HOME", "CODE_CYCLE_STAGE_EXECUTOR", "XDG_CONFIG_HOME", "APPDATA"}


def isolate_host_environment():
    """Clear host-specific settings for a test module and return a restore hook.

    Tests that exercise a host integration set its variables explicitly in the
    test body, where the dependency is visible and scoped to that test.
    """
    removed = {
        key: value for key, value in os.environ.items()
        if key in _HOST_SETTINGS or key.startswith(_HOST_PREFIXES)
    }
    for key in removed:
        os.environ.pop(key, None)
    isolated_codex_home = tempfile.TemporaryDirectory(prefix="cycle-codex-home-")
    os.environ["CODEX_HOME"] = isolated_codex_home.name
    # Unit/native-wrapper fixtures exercise their own fake executables, not
    # the developer's tool installer or OS sandbox. Recovery/probe tests opt
    # into their own explicit dependency fakes instead.
    module = sys.modules.get("native_prerequisites")
    patchers = [] if module is None else [
        patch.object(module, "observe", return_value={
            "probes": [], "missing": [], "status": "observed", "functional_check": "not_run"}),
        patch.object(module, "isolation_probe", return_value=(True, "fixture isolation")),
    ]
    for patcher in patchers:
        patcher.start()

    def restore() -> None:
        for patcher in reversed(patchers):
            patcher.stop()
        for key in _HOST_SETTINGS:
            os.environ.pop(key, None)
        for key in tuple(os.environ):
            if key.startswith(_HOST_PREFIXES):
                os.environ.pop(key, None)
        os.environ.update(removed)
        isolated_codex_home.cleanup()

    return restore
