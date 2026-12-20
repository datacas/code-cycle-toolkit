"""Run the stage hook in-process, and as a real process once per key (#635).

Spawning `python stage_permissions.py hook` for every case made the hook
tests the slowest of the suite. `answer` asks `hook_main` directly and, for
the first event of each key, also runs the real command line and requires the
same exit status and output, so the process path keeps its coverage.
"""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import types
import unittest
from pathlib import Path


def answer(test: unittest.TestCase, sp, path, event: dict, key, *, cwd=None):
    """The hook's answer to one event, as `subprocess.run` would return it."""
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(stderr):
        code = sp.hook_main([str(path)], stdin=io.StringIO(json.dumps(event)), stdout=stdout)
    result = types.SimpleNamespace(returncode=code, stdout=stdout.getvalue(), stderr=stderr.getvalue())
    if callable(key):
        key = key(result)
    seen = test.__dict__.setdefault("_real_hook_keys", set())
    if key in seen:
        return result
    seen.add(key)
    completed = subprocess.run([sys.executable, str(Path(sp.__file__)), "hook", str(path)], cwd=cwd,
                               input=json.dumps(event), capture_output=True, text=True, timeout=30)
    test.assertEqual((completed.returncode, completed.stdout), (code, result.stdout), completed.stderr)
    return completed
