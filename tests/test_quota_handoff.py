"""#525 absorbed into #503: a quota stop of a writing stage hands its worktree
to the configured fallback once, in the same stage, from a complete checkpoint."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycle as cy  # noqa: E402
import executors as ex  # noqa: E402
import grants  # noqa: E402
import recovery_checkpoints as rc  # noqa: E402
import router  # noqa: E402
from cycle_journal import Journal  # noqa: E402
from telemetry import Telemetry  # noqa: E402
from test_cycle import ScriptedAdapter  # noqa: E402

TOKEN = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0" * 2


class QuotaHandoffCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cwd = self.root / "checkout"
        self.cwd.mkdir()
        self.git("init", "-b", "task-503")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "user.name", "Fixture")
        self.git("config", "commit.gpgsign", "false")
        for name in ("one.py", "two.py"):
            (self.cwd / name).write_bytes(b"initial\n")
        self.git("add", ".")
        self.git("commit", "-m", "fixture")
        self.head = self.git("rev-parse", "HEAD")
        self.store = Telemetry(self.root / "telemetry.sqlite")
        self.remote = "same"
        snapshots = patch("cycle.effect_snapshot", side_effect=self.snapshot)
        snapshots.start()
        self.addCleanup(snapshots.stop)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.cwd, capture_output=True,
                              text=True, check=True).stdout.strip()

    def snapshot(self, *args, **kwargs):
        # The publication boundary is fixed by the fixture: no push, no PR edit.
        return {"dirty": bool(self.git("status", "--porcelain", "--untracked-files=all")),
                "workspace": ex._workspace_fingerprint(str(self.cwd)), "remote": self.remote,
                "pulls": [], "observed_pulls": {}, "comments": []}

    def recorder(self, adapters, *, change_request_id=None, availability=None, **kw):
        recorder = cy.CycleRecorder(
            self.store, "owner/repo", "503", router.TaskSignals(difficulty=3),
            availability={**{a.name: ex.Availability.READY for a in adapters}, **(availability or {})},
            registry=ex.Registry(adapters), change_request_id=change_request_id, **kw)
        recorder.journal = Journal(self.store.path, "owner/repo", "503", recorder.cycle_id,
                                   change_request_id=change_request_id)
        return recorder

    def rows(self, table):
        with closing(sqlite3.connect(self.store.path)) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]

    def events(self, status=None):
        return [row for row in self.rows("journal_events")
                if row["component"] == "recovery" and (status is None or row["status"] == status)]

    def commit_and_edit(self):
        (self.cwd / "one.py").write_bytes(b"committed by the primary\n")
        self.git("commit", "-qam", "local work")
        (self.cwd / "two.py").write_bytes(b"staged by the primary\n")
        self.git("add", "two.py")
        (self.cwd / "two.py").write_bytes(b"unstaged after staged\n")
        (self.cwd / "three.py").write_bytes(b"untracked\x00bytes\n")

    def exhausted(self, name, edit=None, message="quota exceeded; resets 2026-12-01 10:00 UTC"):
        class Exhausted(ScriptedAdapter):
            def dispatch(self, target, task, **kw):
                self.dispatched.append(task)
                if edit is not None:
                    edit()
                return ex.DispatchResult(ex.DispatchOutcome.FAILED, self.name, target,
                                         error_code="quota", start_state="started",
                                         process_exited=True, detail=message)
        return Exhausted(name)

    def continuing(self, name, seen):
        fixture = self

        class Continuing(ScriptedAdapter):
            def dispatch(self, target, task, **kw):
                seen.update(cwd=kw.get("cwd"), head=fixture.git("rev-parse", "HEAD"),
                            fingerprint=(ex._workspace_fingerprint(str(fixture.cwd)) or {}).get("fingerprint"),
                            two=(fixture.cwd / "two.py").read_bytes(),
                            staged=fixture.git("diff", "--cached", "--name-only"))
                return super().dispatch(target, task, **kw)
        return Continuing(name)


class AutomaticHandoffTests(QuotaHandoffCase):
    def assert_handoff(self, role, change_request_id):
        seen: dict = {}
        primary = self.exhausted("codex", self.commit_and_edit)
        fallback = self.continuing("claude", seen)
        recorder = self.recorder([primary, fallback], change_request_id=change_request_id)
        outcome = recorder.stage(role, "work", cwd=str(self.cwd))
        self.assertTrue(outcome.succeeded, outcome.result and outcome.result.detail)
        self.assertTrue(outcome.rerouted)
        self.assertEqual(1, len(primary.dispatched))
        self.assertEqual(1, len(fallback.dispatched))
        # The same worktree, with the primary's commit and edits intact.
        self.assertEqual(str(self.cwd), seen["cwd"])
        self.assertNotEqual(self.head, seen["head"])
        self.assertEqual(b"unstaged after staged\n", seen["two"])
        self.assertEqual("two.py", seen["staged"])
        handoff = self.events("quota_handoff")
        self.assertEqual(1, len(handoff))
        correlation = json.loads(handoff[0]["correlation"])
        # The journal keeps correlation values as bounded text.
        self.assertEqual(("codex", "claude", "1", seen["fingerprint"], self.head, seen["head"]),
                         (correlation["original_executor"], correlation["destination_executor"],
                          correlation["local_commits"], correlation["fingerprint"],
                          correlation["start_head"], correlation["head"]))
        self.assertEqual("2026-12-01T10:00:00+00:00", correlation["exhausted_until"])
        checkpoint = rc.Checkpoints(self.store.path).get(correlation["checkpoint_id"])
        assert checkpoint is not None
        self.assertEqual(("complete", "quota_handoff", seen["fingerprint"]),
                         (checkpoint["status"], checkpoint["kind"], checkpoint["fingerprint"]))
        self.assertIn(checkpoint["ref"], self.git("for-each-ref", "refs/code-cycle/"))
        self.assertIn("Quota checkpoint handoff", fallback.dispatched[0])
        self.assertIn(checkpoint["id"], fallback.dispatched[0])
        self.assertIn("not functional verification", fallback.dispatched[0])
        attempts = self.rows("dispatch_attempts")
        self.assertEqual([("codex", None), ("claude", "fallback")],
                         [(row["executor"], row["relationship"]) for row in attempts])
        self.assertIn("checkpoint_handoff", json.dumps([
            row for table in self.tables() for row in self.rows(table)
            if table not in {"journal_events"}]))
        # A completed stage consumes what protected it.
        self.assertTrue(all(row["lifecycle"] == "consumed"
                            for row in self.rows("recovery_checkpoints")
                            if row["status"] == "complete"))
        return outcome

    def tables(self):
        with closing(sqlite3.connect(self.store.path)) as connection:
            return [row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]

    def _has(self, table):
        with closing(sqlite3.connect(self.store.path)) as connection:
            return connection.execute("SELECT 1 FROM sqlite_master WHERE name=?",
                                      (table,)).fetchone() is not None

    def test_ac1_implement_with_local_commits_and_uncommitted_edits(self):
        self.assert_handoff("implement", None)

    def test_ac2_resolve_with_unpushed_local_commits(self):
        self.assert_handoff("resolve", "384")

    def test_permission_rerun_checks_fallback_effects_only(self):
        primary = self.exhausted("codex")
        blocker = {
            "kind": "sandbox_local_access", "command": "docker info",
            "error": "sandbox denied access to /var/run/docker.sock",
            "attempted": ["checked socket availability"], "requires_human": False,
        }

        class RestrictedOnce(ScriptedAdapter):
            def dispatch(self, target, task, **kw):
                result = super().dispatch(target, task, **kw)
                if len(self.dispatched) == 1:
                    return ex.DispatchResult(
                        result.outcome, self.name, target, start_state="started",
                        process_exited=True,
                        agent_output="ORCHESTRATION_RESULT\n" + json.dumps(
                            {"status": "BLOCKED", "environment_blocker": blocker})
                        + "\nEND_ORCHESTRATION_RESULT")
                return result

        fallback = RestrictedOnce("claude")
        consent = grants.ConsentBroker(
            "owner/repo", platform="linux", store=grants.ConsentStore(self.root / "consents.json"),
            prompt=lambda question: "cycle",
        )
        recorder = self.recorder([primary, fallback], consent=consent)
        with patch.object(rc.Checkpoints, "verify", autospec=True,
                          side_effect=rc.Checkpoints.verify) as verify:
            outcome = recorder.stage("implement", "work", cwd=str(self.cwd))
        self.assertTrue(outcome.succeeded, outcome.result and outcome.result.detail)
        self.assertEqual((1, 2), (len(primary.dispatched), len(fallback.dispatched)))
        self.assertEqual(1, verify.call_count)
        self.assertEqual("quota_handoff", verify.call_args.args[2]["kind"])
        self.assertEqual(["codex", "claude", "claude"],
                         [row["executor"] for row in self.rows("dispatch_attempts")])

    def test_ac3_both_executors_exhausted_stop_names_both_resets(self):
        primary = self.exhausted("codex", self.commit_and_edit,
                                 "quota exceeded; resets 2026-12-01 10:00 UTC")
        fallback = self.exhausted("claude", None, "usage limit; resets 2026-12-02 11:30 UTC")
        outcome = self.recorder([primary, fallback]).stage("implement", "work", cwd=str(self.cwd))
        self.assertFalse(outcome.succeeded)
        self.assertEqual((1, 1), (len(primary.dispatched), len(fallback.dispatched)))
        assert outcome.result is not None
        detail = outcome.result.detail
        self.assertIn("every executor of this stage is out of quota", detail)
        self.assertIn("2026-12-01T10:00:00+00:00", detail)
        self.assertIn("2026-12-02T11:30:00+00:00", detail)
        # The driver reports it BLOCKED rather than asking a person to intervene.
        import run_cycle
        from cycle_dispatch import StageDispatch
        dispatch: Any = object.__new__(StageDispatch)
        dispatch.api = run_cycle
        dispatch.consent = None
        dispatch.orca_context = None
        dispatch.plan_head = self.git("rev-parse", "HEAD")
        dispatch.stop = Mock(side_effect=lambda because, **kw: SimpleNamespace(
            status=kw["status"], stopped_because=because, stop_reason=kw["stop_reason"]))
        report: Any = dispatch.unfinished(outcome, run_cycle.Reported(), None)
        self.assertEqual("BLOCKED", report.status)
        self.assertEqual("dispatch_failed", report.stop_reason)
        self.assertIn("2026-12-01T10:00:00+00:00", report.stopped_because)
        self.assertIn("2026-12-02T11:30:00+00:00", report.stopped_because)
        # The worktree is kept, never reset.
        self.assertEqual(b"unstaged after staged\n", (self.cwd / "two.py").read_bytes())

    def test_a_single_exhaustion_is_not_reported_as_everywhere(self):
        from cycle_dispatch import quota_exhausted_everywhere
        primary = self.exhausted("codex", self.commit_and_edit)
        outcome = self.recorder([primary, ScriptedAdapter("claude")],
                                availability={"claude": ex.Availability.INSTALLED}).stage(
            "implement", "work", cwd=str(self.cwd))
        self.assertFalse(outcome.succeeded)
        self.assertFalse(quota_exhausted_everywhere(outcome))

    def test_ac4_one_automatic_reroute_per_stage(self):
        primary = self.exhausted("codex", self.commit_and_edit)
        fallback = self.exhausted("claude")
        outcome = self.recorder([primary, fallback]).stage("implement", "work", cwd=str(self.cwd))
        self.assertEqual(2, len(outcome.attempts))
        self.assertEqual(1, len(self.events("quota_handoff")))
        self.assertEqual(2, len(self.rows("quota_history")))

    def test_pushed_work_is_not_handed_over(self):
        def edit_and_push():
            self.commit_and_edit()
            self.remote = "moved"
        primary, fallback = self.exhausted("codex", edit_and_push), ScriptedAdapter("claude")
        outcome = self.recorder([primary, fallback], change_request_id="384").stage(
            "resolve", "work", cwd=str(self.cwd))
        self.assertFalse(outcome.succeeded)
        self.assertEqual([], fallback.dispatched)
        assert outcome.result is not None
        self.assertIn("remote_changed", outcome.result.detail)
        self.assertIn("recovery checkpoint", outcome.result.detail)

    def test_secret_in_the_worktree_makes_the_checkpoint_incomplete(self):
        def edit_with_secret():
            self.commit_and_edit()
            (self.cwd / "config.py").write_bytes(f"TOKEN = '{TOKEN}'\n".encode())
        primary, fallback = self.exhausted("codex", edit_with_secret), ScriptedAdapter("claude")
        outcome = self.recorder([primary, fallback]).stage("implement", "work", cwd=str(self.cwd))
        self.assertFalse(outcome.succeeded)
        self.assertEqual([], fallback.dispatched)
        assert outcome.result is not None
        self.assertIn("checkpoint_incomplete", outcome.result.detail)
        self.assertEqual(f"TOKEN = '{TOKEN}'\n".encode(), (self.cwd / "config.py").read_bytes())
        self.assertNotIn(TOKEN, json.dumps(self.rows("journal_events")))

    def test_edit_between_checkpoint_and_fallback_blocks_the_fallback(self):
        primary, fallback = self.exhausted("codex", self.commit_and_edit), ScriptedAdapter("claude")
        capture = rc.Checkpoints.capture

        def capture_then_external_edit(store, cwd, **kw):
            row = capture(store, cwd, **kw)
            if kw.get("kind") == "quota_handoff":
                (self.cwd / "two.py").write_bytes(b"an external editor\n")
            return row
        with patch.object(rc.Checkpoints, "capture", capture_then_external_edit):
            outcome = self.recorder([primary, fallback]).stage("implement", "work", cwd=str(self.cwd))
        self.assertFalse(outcome.succeeded)
        self.assertEqual([], fallback.dispatched)
        self.assertTrue(outcome.decision.blocked)
        self.assertIn("is not the quota checkpoint", outcome.decision.explain())
        self.assertEqual(b"an external editor\n", (self.cwd / "two.py").read_bytes())
        lock = rc.WriterLock(str(self.cwd), {}).acquire()
        lock.release()

    def test_without_a_worktree_the_reconciliation_is_unchanged(self):
        primary = self.exhausted("codex")
        outcome = self.recorder([primary, ScriptedAdapter("claude")]).stage("implement", "work")
        self.assertEqual([], self.rows("recovery_checkpoints") if self._has("recovery_checkpoints") else [])
        self.assertTrue(outcome.rerouted)


class WriterAndAdoptionTests(QuotaHandoffCase):
    def test_clean_local_commit_adoption_is_consumed_for_both_stages(self):
        for role in ("implement", "resolve"):
            with self.subTest(role=role):
                store = rc.Checkpoints(self.store.path)
                baseline = store.capture(str(self.cwd), repo="owner/repo", task="503",
                                         cycle=f"baseline-{role}", stage=role, kind="baseline",
                                         change_request="384")
                (self.cwd / "two.py").write_bytes(f"operator inspected {role}\n".encode())
                self.git("commit", "-qam", "local work")
                workspace = ex._workspace_fingerprint(str(self.cwd))
                assert workspace is not None
                store.adopt(str(self.cwd), baseline["id"], confirm_fingerprint=workspace["fingerprint"],
                            operator="operator-login", operator_source="code_host_login",
                            cycle=f"operator-{role}", stage=role)
                primary, fallback = ScriptedAdapter("codex"), ScriptedAdapter("claude")
                outcome = self.recorder([primary, fallback], started_from=role,
                                        change_request_id="384").stage(role, "resume", cwd=str(self.cwd))
                self.assertTrue(outcome.succeeded, outcome.decision.explain())
                self.assertIn("operator_adopted", primary.dispatched[0])
                self.assertTrue(all(row["consumed_at"] for row in self.rows("recovery_adoptions")))

    def test_implement_adoption_is_consumed_and_released_for_retention(self):
        store = rc.Checkpoints(self.store.path)
        baseline = store.capture(str(self.cwd), repo="owner/repo", task="503", cycle="cycle-0",
                                 stage="implement", kind="baseline")
        (self.cwd / "two.py").write_bytes(b"operator inspected this edit\n")
        workspace = ex._workspace_fingerprint(str(self.cwd))
        assert workspace is not None
        store.adopt(str(self.cwd), baseline["id"], confirm_fingerprint=workspace["fingerprint"],
                    operator="operator-login", operator_source="code_host_login",
                    cycle="operator-1", stage="implement")
        primary, fallback = ScriptedAdapter("codex"), ScriptedAdapter("claude")
        outcome = self.recorder([primary, fallback], started_from="implement").stage(
            "implement", "resume", cwd=str(self.cwd))
        self.assertTrue(outcome.succeeded, outcome.decision.explain())
        self.assertIn("operator_adopted", primary.dispatched[0])
        self.assertEqual(1, len(self.events("adoption_consumed")))
        store.mark_cycle_terminal("cycle-0")
        store.mark_cycle_terminal("operator-1")
        self.assertIn(baseline["id"], {row["id"] for row in store.prunable()})

    def test_failed_adoption_lookup_never_blocks_an_implement_resume(self):
        primary, fallback = ScriptedAdapter("codex"), ScriptedAdapter("claude")
        with patch.object(rc.Checkpoints, "match_adoption",
                          side_effect=sqlite3.OperationalError("database is locked")):
            outcome = self.recorder([primary, fallback], started_from="implement").stage(
                "implement", "resume", cwd=str(self.cwd))
        self.assertTrue(outcome.succeeded, outcome.decision.explain())
        self.assertEqual(1, len(primary.dispatched))
        failure = self.events("adoption_lookup_failed")
        self.assertEqual(1, len(failure))
        self.assertIn("database is locked", failure[0]["detail"])

    def test_lock_release_failure_is_journaled_not_raised(self):
        primary, fallback = ScriptedAdapter("codex"), ScriptedAdapter("claude")
        with patch.object(rc.WriterLock, "release",
                          side_effect=rc.ConcurrentWriter("guard busy")):
            outcome = self.recorder([primary, fallback]).stage("implement", "work", cwd=str(self.cwd))
        self.assertTrue(outcome.succeeded, outcome.decision.explain())
        failure = self.events("lock_release_failed")
        self.assertEqual(1, len(failure))
        self.assertIn("guard busy", failure[0]["detail"])

    def test_resolve_cannot_consume_an_implement_adoption(self):
        store = rc.Checkpoints(self.store.path)
        baseline = store.capture(str(self.cwd), repo="owner/repo", task="503", cycle="cycle-0",
                                 stage="implement", kind="baseline", change_request="384")
        (self.cwd / "two.py").write_bytes(b"operator inspected this edit\n")
        workspace = ex._workspace_fingerprint(str(self.cwd))
        assert workspace is not None
        store.adopt(str(self.cwd), baseline["id"], confirm_fingerprint=workspace["fingerprint"],
                    operator="operator-login", operator_source="code_host_login",
                    cycle="operator-1", stage="implement")
        primary, fallback = ScriptedAdapter("codex"), ScriptedAdapter("claude")
        outcome = self.recorder([primary, fallback], change_request_id="384",
                                started_from="resolve").stage("resolve", "resume", cwd=str(self.cwd))
        self.assertTrue(outcome.decision.blocked)
        self.assertEqual([], primary.dispatched)
        self.assertIsNone(self.rows("recovery_adoptions")[0]["consumed_at"])

    def test_concurrent_toolkit_writer_is_refused_before_dispatch(self):
        holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        lock = rc.WriterLock(str(self.cwd), {})
        with open(lock.path, "w", encoding="utf-8") as handle:
            json.dump({"pid": holder.pid, "host": lock.owner["host"], "cycle": "other"}, handle)
        primary = ScriptedAdapter("codex")
        outcome = self.recorder([primary, ScriptedAdapter("claude")]).stage(
            "implement", "work", cwd=str(self.cwd))
        self.assertTrue(outcome.decision.blocked)
        self.assertIn("another toolkit writer", outcome.decision.explain())
        self.assertIn("cannot attribute edits", outcome.decision.explain())
        self.assertEqual([], primary.dispatched)

    def test_lock_is_released_after_the_stage(self):
        outcome = self.recorder([ScriptedAdapter("codex"), ScriptedAdapter("claude")]).stage(
            "implement", "work", cwd=str(self.cwd))
        self.assertTrue(outcome.succeeded)
        self.assertIsNone(rc.WriterLock(str(self.cwd), {}).holder())

    def test_operator_adoption_resumes_ambiguous_edits_once(self):
        store = rc.Checkpoints(self.store.path)
        baseline = store.capture(str(self.cwd), repo="owner/repo", task="503", cycle="cycle-0",
                                 stage="resolve", kind="baseline", change_request="384")
        (self.cwd / "two.py").write_bytes(b"left by a killed stage\n")
        workspace = ex._workspace_fingerprint(str(self.cwd))
        assert workspace is not None
        refused = self.recorder([ScriptedAdapter("codex"), ScriptedAdapter("claude")],
                                change_request_id="384", started_from="resolve").stage(
            "resolve", "resume", cwd=str(self.cwd))
        self.assertTrue(refused.decision.blocked)
        self.assertIn("no quota worktree provenance", refused.decision.explain())
        store.adopt(str(self.cwd), baseline["id"], confirm_fingerprint=workspace["fingerprint"],
                    operator="operator-login", operator_source="code_host_login",
                    cycle="operator-1", stage="resolve")
        primary, fallback = ScriptedAdapter("codex"), ScriptedAdapter("claude")
        resumed = self.recorder([primary, fallback], change_request_id="384",
                                started_from="resolve").stage("resolve", "resume", cwd=str(self.cwd))
        self.assertTrue(resumed.succeeded, resumed.decision.explain())
        task = (primary.dispatched or fallback.dispatched)[0]
        self.assertIn("operator_adopted", task)
        self.assertIn("not executor authorship", task)
        self.assertEqual(1, len(self.events("adoption_consumed")))
        again = self.recorder([ScriptedAdapter("codex"), ScriptedAdapter("claude")],
                              change_request_id="384", started_from="resolve").stage(
            "resolve", "resume", cwd=str(self.cwd))
        self.assertTrue(again.decision.blocked)


if __name__ == "__main__":
    unittest.main()
