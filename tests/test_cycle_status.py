from __future__ import annotations

import contextlib
import io
import json
import subprocess
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

import sys
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import cycle_status  # noqa: E402


class CycleStatusTests(unittest.TestCase):
    def test_progress_line_uses_snapshot_time_and_reports_cycle_end(self) -> None:
        updated_at = "2026-09-30T12:34:00.123456+00:00"
        local_time = cycle_status._parse_timestamp(updated_at).astimezone().strftime("%H:%M")
        line = cycle_status.format_progress_line({
            "updated_at": updated_at,
            "finished": True,
            "status": "READY_FOR_MANUAL_MERGE",
            "stage": {"role": "initial-review", "finished": True},
        })

        self.assertEqual(
            f"✅ 🔍 [{local_time}] cycle done · done · READY_FOR_MANUAL_MERGE · initial-review · "
            "unknown unknown unknown · total unknown · "
            "cwd unknown · repo unknown · branch unknown · unknown",
            line,
        )

    def test_progress_line_has_the_fixed_fields_on_one_line(self) -> None:
        line = cycle_status.format_progress_line({
            "total_elapsed_seconds": 3600,
            "workspace": {
                "cwd": "/tmp/asgard-issue230",
                "repo_root": "/srv/asgard",
                "branch": "fix/230-audittable-recovery",
                "kind": "linked worktree",
                "temporary": True,
            },
            "stage": {
                "role": "implement",
                "executor": "codex",
                "provider": "openai",
                "model": "gpt-6-luna",
                "effort": "max",
                "elapsed_seconds": 720,
                "activity": "running the\ntest suite",
                "finished": False,
            },
        })

        self.assertRegex(
            line,
            r"^🛠️ \[\d{2}:\d{2}\] implement · running · codex openai/gpt-6-luna max · "
            r"total 1h00m · stage 12m00s · cwd /tmp/asgard-issue230 · repo /srv/asgard · "
            r"branch fix/230-audittable-recovery · temporary linked worktree · "
            r"running the test suite$",
        )
        self.assertNotIn("\n", line)

        done = cycle_status.format_progress_line({
            "stage": {
                "role": "implement",
                "executor": "codex",
                "provider": "openai",
                "model": "gpt-6-luna",
                "effort": "max",
                "duration_seconds": 720,
                "activity": "opening the pull request",
                "status": "IMPLEMENTED",
                "finished": True,
            },
        })
        self.assertIn("✅ 🛠️", done)
        self.assertIn("implement · done", done)
        self.assertIn("IMPLEMENTED: opening the pull request", done)
        self.assertNotIn("\n", done)

    def test_result_icons_distinguish_review_changes_and_errors(self) -> None:
        review = cycle_status.format_progress_line({
            "updated_at": "2026-09-30T12:34:00Z",
            "stage": {
                "role": "review",
                "status": "CHANGES_REQUESTED",
                "outcome": "succeeded",
                "finished": True,
            },
        })
        failed = cycle_status.format_progress_line({
            "updated_at": "2026-09-30T12:34:00Z",
            "finished": True,
            "status": "FAILED",
            "stage": {"role": "implement", "finished": True},
        })

        self.assertIn("⚠️ 🔍", review)
        self.assertIn("❌ 🛠️", failed)
        self.assertEqual("⛔", cycle_status._result_icon("HUMAN_INTERVENTION"))
        self.assertEqual("⛔", cycle_status._result_icon("interrupted"))
        self.assertEqual("✅", cycle_status._result_icon("RESOLVED"))

        blocked_cycle = cycle_status.format_progress_line({
            "finished": True,
            "status": "HUMAN_INTERVENTION",
            "stage": {"role": "implement"},
        })
        interrupted = cycle_status.format_progress_line({
            "stage": {"role": "implement", "outcome": "interrupted", "finished": True},
        })
        resolved = cycle_status.format_progress_line({
            "stage": {"role": "resolve", "status": "RESOLVED", "finished": True},
        })
        self.assertIn("⛔ 🛠️", blocked_cycle)
        self.assertIn("⛔ 🛠️", interrupted)
        self.assertIn("✅ 🩹", resolved)

    def test_heartbeat_schedule_uses_one_two_and_five_minute_bands(self) -> None:
        cases = (
            (0, 60),
            (60, 60),
            (4 * 60, 60),
            (5 * 60 - 1, 1),
            (5 * 60, 120),
            (6 * 60, 60),
            (14 * 60, 60),
            (15 * 60 - 1, 1),
            (15 * 60, 300),
            (20 * 60 - 1, 1),
            (20 * 60, 300),
        )
        for elapsed, expected in cases:
            with self.subTest(elapsed=elapsed):
                self.assertEqual(
                    expected,
                    cycle_status._next_heartbeat_delay(elapsed, 60),
                )
        self.assertEqual(30, cycle_status._next_heartbeat_delay(0, 30))

    def test_finished_stop_line_includes_reason_and_first_pending_question(self) -> None:
        line = cycle_status.format_progress_line({
            "finished": True,
            "status": "HUMAN_INTERVENTION",
            "stop_reason": "readiness_unconfirmed",
            "reason": "The issue needs a scope decision.",
            "decision_count": 2,
            "question": {
                "id": "Q-001",
                "prompt": "Which scope should apply? " + "x" * 490,
                "options": ["Current issue", "Expand scope"],
                "recommended": "Current issue",
            },
            "total_elapsed_seconds": 4320,
            "stage": {
                "role": "issue-review",
                "parent_stage": "resolve",
                "substage": "security",
                "delegated": True,
                "iteration": 2,
                "executor": "codex",
                "provider": "openai",
                "model": "gpt-6-luna",
                "effort": "high",
                "duration_seconds": 480,
                "finished": True,
                "status": "BLOCKED",
                "workspace": {
                    "cwd": "/work/task",
                    "repo_root": "/repo",
                    "branch": "issue-140",
                    "kind": "linked worktree",
                },
            },
        })
        self.assertIn("⛔ 🩹", line)
        self.assertIn("resolve › security (delegated)", line)
        self.assertIn("blocked", line)
        self.assertIn("total 1h12m", line)
        self.assertIn("stage 8m00s", line)
        self.assertIn("round 2", line)
        self.assertIn("readiness_unconfirmed", line)
        self.assertIn("requires decision (1/2)", line)
        self.assertIn("Which scope should apply?", line)
        self.assertIn("x" * 174, line)
        self.assertNotIn("x" * 175, line)
        self.assertIn("Current issue | Expand scope", line)
        self.assertIn("recommended: Current issue", line)
        self.assertNotIn("\n", line)

    def test_workspace_snapshot_identifies_git_location_and_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            root.mkdir()
            subprocess.run(["git", "-C", str(root), "init"], check=True,
                           capture_output=True, text=True)
            subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"],
                           check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(root), "config", "user.email",
                            "test@example.com"], check=True, capture_output=True, text=True)
            (root / "README.md").write_text("test\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "README.md"],
                           check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(root), "commit", "-m", "initial"],
                           check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(root), "branch", "-M", "issue-137"],
                           check=True, capture_output=True, text=True)

            writer = cycle_status.CycleStatusWriter(
                Path(temporary) / "telemetry.sqlite", "workspace-test", "owner/repo",
                "ISSUE-137", workspace=root,
            )
            current = writer._status["workspace"]
            self.assertEqual(str(root.resolve()), current["repo_root"])
            self.assertEqual("issue-137", current["branch"])
            self.assertEqual("regular checkout", current["kind"])
            self.assertTrue(current["temporary"])
            nested = root / "scripts"
            nested.mkdir()
            self.assertEqual(
                "regular checkout", cycle_status._workspace_snapshot(nested)["kind"]
            )

            subprocess.run(["git", "-C", str(root), "switch", "-c", "feature"],
                           check=True, capture_output=True, text=True)
            self.assertTrue(writer._refresh_workspace(force=True))
            self.assertEqual("feature", writer._status["workspace"]["branch"])
            self.assertIn("branch feature", cycle_status.format_progress_line(writer._status))

            outside = Path(temporary) / "outside-git"
            outside.mkdir()
            untracked = cycle_status._workspace_snapshot(outside)
            self.assertEqual("outside Git", untracked["kind"])
            self.assertEqual("unknown", untracked["branch"])

    def test_workspace_snapshot_identifies_linked_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            root.mkdir()
            subprocess.run(["git", "-C", str(root), "init"], check=True,
                           capture_output=True, text=True)
            subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"],
                           check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(root), "config", "user.email",
                            "test@example.com"], check=True, capture_output=True, text=True)
            (root / "README.md").write_text("test\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "README.md"],
                           check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(root), "commit", "-m", "initial"],
                           check=True, capture_output=True, text=True)
            worktree = Path(temporary) / "linked-worktree"
            subprocess.run(["git", "-C", str(root), "worktree", "add", "-b",
                            "feature", str(worktree)], check=True,
                           capture_output=True, text=True)

            snapshot = cycle_status._workspace_snapshot(worktree)

            self.assertEqual("linked worktree", snapshot["kind"])
            self.assertEqual("feature", snapshot["branch"])
            self.assertTrue(snapshot["temporary"])

    def test_workspace_observation_replaces_unknown_stage_context(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            writer = cycle_status.CycleStatusWriter(
                Path(temporary) / "telemetry.sqlite", "workspace-observed", "owner/repo",
                "ISSUE-137", workspace=ROOT,
            )
            writer._status["stage"] = {
                "role": "implement",
                "executor": "codex",
                "provider": "openai",
                "model": "gpt-6-luna",
                "effort": "high",
                "elapsed_seconds": 0,
                "finished": False,
                "workspace": {
                    "cwd": "unknown", "repo_root": None, "branch": "unknown",
                    "kind": "unknown", "temporary": False,
                },
            }

            self.assertTrue(writer.workspace_observed(ROOT / "scripts"))
            expected = cycle_status._workspace_snapshot(ROOT / "scripts")
            self.assertEqual(expected, writer._status["stage"]["workspace"])
            self.assertEqual(expected, writer._status["workspace"])

    def test_heartbeat_does_not_repeat_a_workspace_notice(self) -> None:
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as temporary:
            writer = cycle_status.CycleStatusWriter(
                Path(temporary) / "telemetry.sqlite", "workspace-notice", "owner/repo",
                "ISSUE-137", workspace=ROOT, verbose=True, stream=output,
            )
            decision = SimpleNamespace(
                profile="implementer", used_fallback=False,
                target=SimpleNamespace(executor="codex", provider="openai",
                                       model="gpt-6-luna", effort="high"),
            )
            writer.stage_started("implement", decision)
            self.assertTrue(writer.workspace_observed(ROOT))
            printed = output.getvalue().count("implement ·")

            # The next heartbeat sees the same elapsed bucket, tools, activity,
            # and workspace the notice already showed, so it stays silent.
            with writer._lock:
                stage = dict(writer._status["stage"])
            self.assertFalse(writer._mark_progress(stage))
            self.assertEqual(2, printed)

    def test_stale_workspace_refresh_cannot_overwrite_new_worker_location(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace_a = root / "worker-a"
            workspace_b = root / "worker-b"
            writer = cycle_status.CycleStatusWriter(
                root / "telemetry.sqlite", "workspace-race", "owner/repo", "ISSUE-137",
                workspace=root,
            )
            writer._status["stage"] = {
                "role": "implement", "finished": False,
                "workspace": {"cwd": "unknown"},
            }
            writer._stage_workspace_cwd = str(workspace_a)
            snapshot_a = {"cwd": str(workspace_a), "branch": "stale"}
            snapshot_b = {"cwd": str(workspace_b), "branch": "current"}
            snapshot_started = threading.Event()
            release_snapshot = threading.Event()

            def fake_snapshot(path):
                if str(path) == str(workspace_a):
                    snapshot_started.set()
                    if not release_snapshot.wait(timeout=3):
                        raise TimeoutError("test did not release the stale snapshot")
                    return snapshot_a
                if str(path) == str(workspace_b):
                    return snapshot_b
                self.fail(f"unexpected workspace snapshot: {path}")

            with patch.object(cycle_status, "_workspace_snapshot", side_effect=fake_snapshot):
                stale_refresh = threading.Thread(
                    target=lambda: writer._refresh_workspace(force=True),
                )
                stale_refresh.start()
                self.assertTrue(snapshot_started.wait(timeout=2))

                new_observation = threading.Thread(
                    target=writer.workspace_observed, args=(workspace_b,),
                )
                new_observation.start()
                deadline = time.monotonic() + 2
                while (writer._stage_workspace_cwd != str(workspace_b)
                       and time.monotonic() < deadline):
                    time.sleep(0.005)
                self.assertEqual(str(workspace_b), writer._stage_workspace_cwd)
                release_snapshot.set()
                stale_refresh.join(timeout=2)
                new_observation.join(timeout=2)

            self.assertFalse(stale_refresh.is_alive())
            self.assertFalse(new_observation.is_alive())
            self.assertEqual(snapshot_b, writer._status["stage"]["workspace"])
            self.assertEqual(snapshot_b, writer._status["workspace"])

    def test_temporary_detection_uses_roots_not_directory_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project_tmp = Path(temporary) / "project" / "tmp"
            project_tmp.mkdir(parents=True)
            with patch.object(cycle_status, "_is_within", return_value=False):
                snapshot = cycle_status._workspace_snapshot(project_tmp)
            self.assertFalse(snapshot["temporary"])

        temporary_root = Path("/tmp").resolve()
        candidate = temporary_root / "cycle-status-known-temp-root"
        alternate_root = temporary_root.parent / "cycle-status-alternate-temp-root"
        with patch.object(cycle_status.tempfile, "gettempdir", return_value=str(alternate_root)):
            snapshot = cycle_status._workspace_snapshot(candidate)
        self.assertTrue(snapshot["temporary"])

    def test_line_mode_only_prints_statuses_newer_than_since(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            statuses = [
                {
                    "cycle_id": "old",
                    "updated_at": "2026-09-30T11:00:00.000000+00:00",
                    "stage": {"role": "old-stage", "executor": "codex",
                              "provider": "openai", "model": "old-model",
                              "effort": "low", "elapsed_seconds": 60,
                              "activity": "old activity", "finished": False},
                },
                {
                    "cycle_id": "new",
                    "updated_at": "2026-09-30T12:00:00.200000+00:00",
                    "stage": {"role": "new-stage", "executor": "claude",
                              "provider": "anthropic", "model": "new-model",
                              "effort": "high", "elapsed_seconds": 60,
                              "activity": "new activity", "finished": False},
                },
            ]
            for status in statuses:
                (directory / f"{status['cycle_id']}.json").write_text(
                    json.dumps(status), encoding="utf-8"
                )
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "cycle_status.py"),
                 "--line", "--since", "2026-09-30T12:00:00.100000Z",
                 "--status-dir", str(directory)],
                capture_output=True, text=True, check=False,
            )

        self.assertEqual(0, result.returncode, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(1, len(lines))
        self.assertIn("new-stage", lines[0])
        self.assertNotIn("old-stage", result.stdout)

    def test_cycle_selector_limits_line_feed_to_its_final_status(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            selected = {
                "cycle_id": "cycle-selected",
                "finished": True,
                "status": "implemented",
                "updated_at": "2026-09-30T12:00:00+00:00",
                "stage": {"role": "implement", "finished": True, "status": "pass"},
            }
            unrelated = {
                "cycle_id": "cycle-other",
                "finished": False,
                "updated_at": "2026-09-30T12:00:01+00:00",
                "stage": {"role": "review", "finished": False, "activity": "unrelated"},
            }
            for status in (selected, unrelated):
                (directory / f"{status['cycle_id']}.json").write_text(
                    json.dumps(status), encoding="utf-8"
                )
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "cycle_status.py"),
                 "--line", "--cycle", "cycle-selected", "--status-dir", str(directory)],
                capture_output=True, text=True, check=False,
            )

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(1, len(result.stdout.splitlines()))
        self.assertIn("cycle done", result.stdout)
        self.assertNotIn("cycle-other", result.stdout)
        self.assertNotIn("unrelated", result.stdout)

    def test_line_help_names_cycle_scope_and_unselected_mode_covers_every_cycle(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for cycle_id in ("cycle-one", "cycle-two"):
                (directory / f"{cycle_id}.json").write_text(
                    json.dumps({"cycle_id": cycle_id, "finished": False,
                                "stage": {"role": cycle_id, "finished": False}}),
                    encoding="utf-8",
                )
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "cycle_status.py"),
                 "--line", "--status-dir", str(directory)],
                capture_output=True, text=True, check=False,
            )
            help_result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "cycle_status.py"), "--help"],
                capture_output=True, text=True, check=False,
            )
            scoped_results = {
                cycle_id: subprocess.run(
                    [sys.executable, str(ROOT / "scripts" / "cycle_status.py"),
                     "--line", "--cycle", cycle_id, "--status-dir", str(directory)],
                    capture_output=True, text=True, check=False,
                )
                for cycle_id in ("cycle-one", "cycle-two")
            }

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("cycle-one", result.stdout)
        self.assertIn("cycle-two", result.stdout)
        self.assertIn("--cycle", help_result.stdout)
        self.assertIn("every cycle", help_result.stdout)
        for document in ("docs/workflows.md", "docs/instrumentation.md"):
            self.assertIn("--cycle", (ROOT / document).read_text(encoding="utf-8"))
        for selected, other in (("cycle-one", "cycle-two"), ("cycle-two", "cycle-one")):
            with self.subTest(selected=selected):
                scoped = scoped_results[selected]
                self.assertEqual(0, scoped.returncode, scoped.stderr)
                self.assertIn(selected, scoped.stdout)
                self.assertNotIn(other, scoped.stdout)

    def test_repository_selector_limits_line_feed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            statuses = (
                {"cycle_id": "cycle-in-repo", "repo": "owner/repository",
                 "finished": False, "stage": {"role": "selected", "finished": False}},
                {"cycle_id": "cycle-other-repo", "repo": "owner/other",
                 "finished": False, "stage": {"role": "unrelated", "finished": False}},
            )
            for status in statuses:
                (directory / f"{status['cycle_id']}.json").write_text(
                    json.dumps(status), encoding="utf-8"
                )
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "cycle_status.py"),
                 "--line", "--repo", "owner/repository", "--status-dir", str(directory)],
                capture_output=True, text=True, check=False,
            )

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("selected", result.stdout)
        self.assertNotIn("unrelated", result.stdout)

    def _write_cursor_status(self, directory: Path, cycle_id: str, revision: int,
                             *, finished: bool = False, activity: str = "working") -> None:
        (directory / f"{cycle_id}.json").write_text(json.dumps({
            "cycle_id": cycle_id,
            "revision": revision,
            "updated_at": "2026-09-30T12:00:00.000000+00:00",
            "finished": finished,
            "status": "RUNNING",
            "stage": {"role": "implement", "executor": "codex", "provider": "openai",
                      "model": "test-model", "effort": "high", "elapsed_seconds": 1,
                      "activity": activity, "finished": finished},
        }), encoding="utf-8")

    def _run_cursor_cli(self, directory: Path, cursor: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "cycle_status.py"), "--line",
             "--cursor-file", str(cursor), "--status-dir", str(directory)],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )

    def test_cursor_resumes_across_invocations_and_identical_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, cursor = root / "status", root / "cursor.json"
            directory.mkdir()
            self._write_cursor_status(directory, "finished", 1, finished=True,
                                      activity="old-finished")
            self._write_cursor_status(directory, "active", 2, activity="active-work")

            first = self._run_cursor_cli(directory, cursor)
            self.assertEqual(0, first.returncode, first.stderr)
            self.assertIn("active-work", first.stdout)
            self.assertNotIn("old-finished", first.stdout)
            self.assertEqual(2, json.loads(cursor.read_text())["revision"])

            self._write_cursor_status(directory, "active", 3, activity="updated")
            self._write_cursor_status(directory, "later", 4, activity="later-work")
            second = self._run_cursor_cli(directory, cursor)
            self.assertEqual(0, second.returncode, second.stderr)
            self.assertIn("updated", second.stdout)
            self.assertIn("later-work", second.stdout)
            self.assertEqual(2, len(second.stdout.splitlines()))
            self.assertEqual(4, json.loads(cursor.read_text())["revision"])

            restarted = self._run_cursor_cli(directory, cursor)
            self.assertEqual(0, restarted.returncode, restarted.stderr)
            self.assertEqual("", restarted.stdout)

    def test_missing_cursor_emits_only_current_unfinished_cycles(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, cursor = root / "status", root / "cursor.json"
            directory.mkdir()
            self._write_cursor_status(directory, "old-finished", 6, finished=True)
            self._write_cursor_status(directory, "running", 7)

            result = self._run_cursor_cli(directory, cursor)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn("working", result.stdout)
            self.assertNotIn("old-finished", result.stdout)
            self.assertEqual(7, json.loads(cursor.read_text())["revision"])

    def test_corrupt_cursor_is_an_error_and_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, cursor = root / "status", root / "cursor.json"
            directory.mkdir()
            cursor.write_text("{broken", encoding="utf-8")
            result = self._run_cursor_cli(directory, cursor)
            self.assertEqual(2, result.returncode)
            self.assertIn("corrupt cursor file", result.stderr)
            self.assertEqual("{broken", cursor.read_text(encoding="utf-8"))

    def test_cursor_file_cannot_be_combined_with_since(self) -> None:
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "cycle_status.py"), "--line",
             "--cursor-file", "cursor.json", "--since", "2026-09-30T12:00:00Z"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(2, result.returncode)
        self.assertIn("cannot be combined with --since", result.stderr)

    def test_cursor_write_failure_leaves_the_previous_cursor_intact(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, cursor = root / "status", root / "cursor.json"
            directory.mkdir()
            self._write_cursor_status(directory, "active", 2)
            cursor.write_text('{"version": 1, "revision": 1}\n', encoding="utf-8")
            previous = cursor.read_text(encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()), patch.object(
                    cycle_status.os, "replace", side_effect=OSError("interrupted write")):
                with self.assertRaisesRegex(OSError, "interrupted write"):
                    cycle_status.main(["--line", "--cursor-file", str(cursor),
                                       "--status-dir", str(directory)])
            self.assertEqual(previous, cursor.read_text(encoding="utf-8"))

    def test_concurrent_status_writes_get_unique_monotonic_revisions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "telemetry.sqlite"
            writers = [cycle_status.CycleStatusWriter(
                database, f"cycle-{index}", "repo", str(index), workspace=temporary,
            ) for index in range(8)]
            threads = [threading.Thread(target=writer._write) for writer in writers]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            statuses = cycle_status.read_statuses(Path(temporary) / "status")
            revisions = [status["revision"] for status in statuses]

        self.assertEqual(list(range(1, 9)), sorted(revisions))

    def test_status_write_waits_for_revision_lock_held_by_another_process(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "status"
            directory.mkdir()
            database = root / "telemetry.sqlite"
            worker = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import cycle_status

mode, directory = sys.argv[2], Path(sys.argv[3])
if mode == "hold":
    with cycle_status._revision_file_lock(directory):
        print("locked", flush=True)
        sys.stdin.readline()
else:
    print("started", flush=True)
    cycle_status.CycleStatusWriter(
        Path(sys.argv[4]), "child", "repo", "247", workspace=sys.argv[5],
    )._write()
"""
            holder = subprocess.Popen(
                [sys.executable, "-c", worker, str(ROOT / "scripts"), "hold",
                 str(directory), str(database), temporary],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8",
            )
            writer = None
            try:
                self.assertEqual("locked", holder.stdout.readline().strip())
                writer = subprocess.Popen(
                    [sys.executable, "-c", worker, str(ROOT / "scripts"), "write",
                     str(directory), str(database), temporary],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8",
                )
                self.assertEqual("started", writer.stdout.readline().strip())
                time.sleep(0.1)
                self.assertIsNone(writer.poll(), "writer did not wait for the revision lock")
                holder.stdin.write("\n")
                holder.stdin.flush()
                _, holder_error = holder.communicate(timeout=10)
                _, writer_error = writer.communicate(timeout=10)
                self.assertEqual(0, holder.returncode, holder_error)
                self.assertEqual(0, writer.returncode, writer_error)

                statuses = cycle_status.read_statuses(directory)
                self.assertEqual(1, len(statuses))
                self.assertEqual(1, statuses[0]["revision"])
            finally:
                if holder.poll() is None:
                    holder.kill()
                    holder.communicate()
                if writer is not None and writer.poll() is None:
                    writer.kill()
                    writer.communicate()

    def test_invalid_revision_file_recovers_from_visible_status_revision(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "telemetry.sqlite"
            writer = cycle_status.CycleStatusWriter(
                database, "cycle", "repo", "247", workspace=temporary,
            )
            writer._write()
            revision_path = root / "status" / ".revision"
            for invalid in ("garbage", "-1"):
                revision_path.write_text(invalid, encoding="ascii")
                writer._write()
                statuses = cycle_status.read_statuses(root / "status")
                self.assertEqual(1, len(statuses))
                self.assertEqual(int(invalid == "-1") + 2, statuses[0]["revision"])
                self.assertEqual(str(statuses[0]["revision"]), revision_path.read_text().strip())

    def test_cursor_ahead_of_status_revisions_resets_to_current_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, cursor = root / "status", root / "cursor.json"
            directory.mkdir()
            self._write_cursor_status(directory, "active", 1, activity="current-work")
            (directory / ".revision").write_text("1\n", encoding="ascii")
            cursor.write_text('{"version": 1, "revision": 50}\n', encoding="utf-8")

            result = self._run_cursor_cli(directory, cursor)

            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn("current-work", result.stdout)
            self.assertEqual(1, json.loads(cursor.read_text())["revision"])

    def test_cursor_monitor_falls_back_without_skipping_an_unpublished_revision(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, cursor = root / "status", root / "cursor.json"
            directory.mkdir()
            self._write_cursor_status(directory, "active", 1, activity="current-work")
            (directory / ".revision").write_text("2\n", encoding="ascii")
            cursor.write_text('{"version": 1, "revision": 2}\n', encoding="utf-8")

            first_output = io.StringIO()
            with patch.object(cycle_status, "_revision_file_lock",
                              side_effect=PermissionError("read-only status directory")), \
                    contextlib.redirect_stdout(first_output):
                result = cycle_status.main([
                    "--line", "--cursor-file", str(cursor), "--status-dir", str(directory),
                ])

            self.assertEqual(0, result)
            self.assertIn("current-work", first_output.getvalue())
            self.assertEqual(1, json.loads(cursor.read_text())["revision"])

            self._write_cursor_status(directory, "active", 2, activity="published-work")
            (directory / ".revision").write_text("2\n", encoding="ascii")
            second_output = io.StringIO()
            with patch.object(cycle_status, "_revision_file_lock",
                              side_effect=PermissionError("read-only status directory")), \
                    contextlib.redirect_stdout(second_output):
                result = cycle_status.main([
                    "--line", "--cursor-file", str(cursor), "--status-dir", str(directory),
                ])

            self.assertEqual(0, result)
            self.assertIn("published-work", second_output.getvalue())
            self.assertEqual(2, json.loads(cursor.read_text())["revision"])

    def test_cursor_monitor_does_not_create_a_missing_status_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, cursor = root / "missing-status", root / "cursor.json"
            result = self._run_cursor_cli(directory, cursor)

            self.assertEqual(0, result.returncode, result.stderr)
            self.assertFalse(directory.exists())
            self.assertEqual(0, json.loads(cursor.read_text())["revision"])

    def test_since_requires_timezone_aware_iso_timestamp(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stderr(output), self.assertRaises(SystemExit):
            cycle_status.main(["--line", "--since", "2026-09-30T11:30:00"])
        self.assertIn("timestamp must include a timezone", output.getvalue())

    def test_heartbeat_suppresses_unchanged_progress_but_reports_activity_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = io.StringIO()
            writer = cycle_status.CycleStatusWriter(
                Path(temporary) / "telemetry.sqlite", "heartbeat-test", "owner/repo", "ISSUE-7",
                progress_interval=10, verbose=True, stream=output,
            )

            class Target:
                executor = "codex"
                provider = "openai"
                model = "gpt-6-luna"
                effort = "max"

            class Decision:
                target = Target()
                profile = "deep_coder"
                used_fallback = False

            writer.stage_started("implement", Decision())
            writer._stage_started = 10.0
            waits = iter((None, "tool", "activity", "stop"))

            def wait(_timeout: float) -> bool:
                tick = next(waits)
                if tick == "tool":
                    writer.activity(tool=True)
                elif tick == "activity":
                    writer.activity(text="reading source")
                return tick == "stop"

            with patch.object(writer._stop, "wait", side_effect=wait), \
                    patch.object(cycle_status.time, "monotonic", return_value=10.1):
                writer._heartbeat()

            lines = output.getvalue().splitlines()
            progress = [line for line in lines if "implement ·" in line]
            self.assertEqual(3, len(progress))  # start plus the two changed heartbeats
            self.assertIn("1 tools", progress[1])
            self.assertIn("1 tools", progress[2])
            self.assertIn("reading source", progress[-1])
            self.assertFalse(any("└" in line for line in lines))

    def test_delegated_activity_updates_and_clears_the_stage_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = io.StringIO()
            writer = cycle_status.CycleStatusWriter(
                Path(temporary) / "telemetry.sqlite", "delegated-test", "owner/repo", "ISSUE-7",
                verbose=True, stream=output,
            )

            class Target:
                executor = "codex"
                provider = "openai"
                model = "gpt-6-luna"
                effort = "high"

            class Decision:
                target = Target()
                profile = "cheap_coder"
                used_fallback = False

            writer.stage_started("resolve", Decision())
            writer.activity(
                text="delegated security started",
                tool=True,
                delegation_id="agent-1",
                delegated_stage="security",
                delegated_model="gpt-6-sol",
                delegated_effort="high",
            )
            active = json.loads(writer.path.read_text(encoding="utf-8"))["stage"]
            self.assertEqual("resolve", active["parent_stage"])
            self.assertEqual("security", active["substage"])
            self.assertTrue(active["delegated"])
            line = cycle_status.format_progress_line({"stage": active})
            self.assertIn("resolve › security (delegated)", line)
            self.assertIn("unknown/gpt-6-sol high", line)
            self.assertNotIn("openai/gpt-6-luna", line)
            delegated_line = output.getvalue().splitlines()[-1]
            self.assertIn("resolve › security (delegated)", delegated_line)
            self.assertIn("unknown/gpt-6-sol high", delegated_line)
            self.assertNotIn("openai/gpt-6-luna", delegated_line)

            writer.activity(
                text="delegated stage finished",
                delegation_id="agent-1",
                delegation_finished=True,
            )
            finished = json.loads(writer.path.read_text(encoding="utf-8"))["stage"]
            self.assertNotIn("parent_stage", finished)
            self.assertNotIn("substage", finished)
            self.assertNotIn("delegated", finished)
            self.assertNotIn("delegated_model", finished)
            self.assertNotIn("delegated_provider", finished)
            self.assertNotIn("delegated_effort", finished)
            self.assertIn("resolve · running", cycle_status.format_progress_line(
                {"stage": finished},
            ))

    def test_finished_status_keeps_usage_summary(self) -> None:
        rendered = cycle_status.format_status({
            "cycle_id": "usage-test",
            "finished": True,
            "status": "APPROVED",
            "stage": {
                "role": "review",
                "finished": True,
                "status": "APPROVED",
                "usage": "in 10k (25% cached) / out 1k",
                "workspace": {},
            },
        })

        self.assertIn("in 10k (25% cached) / out 1k", rendered)

    def test_writer_persists_stop_reason_and_first_readiness_question(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            writer = cycle_status.CycleStatusWriter(
                Path(temporary) / "telemetry.sqlite", "blocked-test", "owner/repo", "ISSUE-7",
            )
            readiness = SimpleNamespace(
                valid=True,
                decisions=2,
                questions=[{
                    "id": "Q-001",
                    "prompt": "Which scope should apply?",
                    "options": ["Current issue", "Expand scope"],
                    "recommended": "Current issue",
                }],
            )
            writer.finish(
                "HUMAN_INTERVENTION",
                stop_reason="readiness_unconfirmed",
                reason="The issue needs a scope decision.",
                readiness=readiness,
            )

            saved = json.loads(writer.path.read_text(encoding="utf-8"))
            line = cycle_status.format_progress_line(saved)
            self.assertEqual("readiness_unconfirmed", saved["stop_reason"])
            self.assertEqual(2, saved["decision_count"])
            self.assertEqual("Q-001", saved["question"]["id"])
            self.assertIn("requires decision (1/2)", line)
            self.assertIn("Which scope should apply?", line)
            self.assertIn("Current issue | Expand scope", line)

    def test_follow_suppresses_unchanged_status_lines(self) -> None:
        status = {
            "cycle_id": "unchanged-test",
            "started_at": "2026-10-03T10:00:00+00:00",
            "updated_at": "2026-10-03T10:00:00+00:00",
            "total_elapsed_seconds": 60,
            "finished": False,
            "stage": {"role": "implement", "executor": "codex", "model": "gpt-6-luna"},
        }
        output = io.StringIO()
        with patch.object(cycle_status, "read_statuses", side_effect=[[status], [status]]), \
                patch.object(cycle_status.time, "sleep", side_effect=[None, KeyboardInterrupt]), \
                contextlib.redirect_stdout(output):
            result = cycle_status.main(["--follow", "--line", "--status-dir", "."])
        self.assertEqual(0, result)
        self.assertEqual(1, len(output.getvalue().splitlines()))

    def test_status_is_written_atomically_and_reader_shows_start_and_finish(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "telemetry.sqlite"
            done_output = io.StringIO()
            writer = cycle_status.CycleStatusWriter(
                database, "cycle-test", "owner/repo", "ISSUE-7",
                progress_interval=10, verbose=True, stream=done_output,
            )
            writer.start()
            initial = json.loads(writer.path.read_text(encoding="utf-8"))
            self.assertFalse(initial["finished"])
            self.assertEqual("RUNNING", initial["status"])
            self.assertRegex(
                initial["updated_at"],
                r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}[+-]\d{2}:\d{2}$",
            )

            class Target:
                executor = "codex"
                provider = "openai"
                model = "gpt-6-luna"
                effort = "max"

            class Decision:
                target = Target()
                profile = "deep_coder"
                used_fallback = True

            writer.stage_started("implement", Decision())
            writer.activity(text="working\x00 on issue", tool=True)
            active = json.loads(writer.path.read_text(encoding="utf-8"))
            self.assertEqual("working on issue", active["stage"]["activity"])
            self.assertEqual(1, active["stage"]["tool_count"])
            self.assertIn("openai/gpt-6-luna", cycle_status.format_status(active))
            self.assertIn("fallback", cycle_status.format_status(active))
            active_output = io.StringIO()
            with contextlib.redirect_stdout(active_output):
                cycle_status.main(["--status-dir", str(writer.path.parent)])
            self.assertIn("cycle-test", active_output.getvalue())
            self.assertNotIn("cycle finished", active_output.getvalue())

            class Result:
                class Outcome:
                    value = "succeeded"
                outcome = Outcome()

            writer.stage_finished(
                Result(), "IMPLEMENTED",
                findings="findings: 1 open (1 high)",
                warnings=["review clone left a warning"],
            )
            writer.finish("READY_FOR_MANUAL_MERGE")
            completed = json.loads(writer.path.read_text(encoding="utf-8"))
            self.assertTrue(completed["finished"])
            self.assertTrue(completed["stage"]["finished"])
            self.assertEqual("IMPLEMENTED", completed["stage"]["status"])
            self.assertEqual("findings: 1 open (1 high)", completed["stage"]["findings"])
            self.assertEqual(["review clone left a warning"], completed["stage"]["warnings"])
            self.assertIn("findings: 1 open (1 high)", done_output.getvalue())
            self.assertIn("warning: review clone left a warning", done_output.getvalue())

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = cycle_status.main(["--status-dir", str(writer.path.parent)])
            self.assertEqual(0, result)
            self.assertIn("cycle finished · READY_FOR_MANUAL_MERGE", output.getvalue())

    def test_activity_is_single_line_and_bounded(self) -> None:
        text = cycle_status._clean_activity("first\nsecond\x00")
        self.assertEqual("first second", text)
        self.assertLessEqual(len(cycle_status._clean_activity("x" * 1000)),
                             cycle_status.ACTIVITY_LIMIT)

    def test_usage_summary_reads_codex_and_claude_final_events(self) -> None:
        class Result:
            def __init__(self, stdout, executor):
                self.artifacts = {"stdout": stdout}
                self.executor = executor

        codex = Result(json.dumps({"type": "turn.completed", "usage": {
            "input_tokens": 3_100_000, "cached_input_tokens": 2_945_000,
            "output_tokens": 61_000,
        }}), "codex")
        claude = Result(json.dumps({"type": "result", "modelUsage": {
            "claude-sonnet-5": {"inputTokens": 10, "cacheReadInputTokens": 90,
                                "outputTokens": 2_000},
        }}), "claude")

        self.assertEqual("in 3.1M / cached 2.9M / out 61k",
                         cycle_status._usage_summary(codex))
        self.assertEqual("in 10 / cache read 90 / out 2k",
                         cycle_status._usage_summary(claude))

    def test_structured_usage_summary_never_invents_missing_categories(self) -> None:
        result = SimpleNamespace(usage_observations=(
            {"category": "input_total", "amount": 100},
            {"category": "cached_input", "amount": 25},
        ))
        only_input = SimpleNamespace(usage_observations=(
            {"category": "input_total", "amount": 17},
        ))

        self.assertEqual("in 100 / cached 25", cycle_status._usage_summary(result))
        self.assertEqual("in 17", cycle_status._usage_summary(only_input))


if __name__ == "__main__":
    unittest.main()
