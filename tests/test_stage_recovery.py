"""Recovery crosses the real process boundary against a disposable Git/gh fixture."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_run_cycle import RunCycleTestCase, Talker, block
import run_cycle as rc
import review_contract as contract
import telemetry as tm


class Worker(Talker):
    def __init__(self, name, callback):
        super().__init__(name)
        self.callback = callback

    def spoken(self, task):
        return self.callback(task)


@unittest.skipIf(os.name == "nt", "the gh fixture is a shebang script Windows cannot launch")
class StageRecoveryTests(RunCycleTestCase):
    def setUp(self):
        super().setUp()
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        for args in (["init", "-b", "task-174"], ["-c", "user.name=Test", "-c",
                     "user.email=test@example.invalid", "commit", "--allow-empty", "-m", "fixture"]):
            subprocess.run(["git", *args], cwd=self.checkout, check=True, capture_output=True)
        self.head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.checkout, text=True).strip()
        self.fixture = self.root / "provider.json"
        self.comments = []
        self.fail_pr_view = False
        self.save()
        binary = self.root / "gh"
        binary.write_text(
            "#!" + sys.executable + "\nimport json,os,sys\n"
            "d=json.load(open(os.environ['RECOVERY_FIXTURE']))\n"
            "a=sys.argv[1:]\n"
            "if a[:2]==['pr','list']: print(json.dumps([{'number':4}]))\n"
            "elif a[:2]==['pr','view']:\n"
            " if d.get('fail_pr_view'): sys.exit(1)\n"
            " print(json.dumps({'number':4,'state':'OPEN','headRefOid':d['head']}))\n"
            "elif a[:2]==['api','graphql']:\n"
            " if d.get('fail_pr_view'): sys.exit(1)\n"
            " print(json.dumps({'data':{'repository':{'pullRequest':"
            "{'headRefOid':d['head'],'comments':{'totalCount':len(d['comments']),'nodes':[]}}}}}))\n"
            "elif a[0]=='api': print(json.dumps([d['comments']]))\n"
            # The runtime publishes a completed review itself (#565).
            "elif a[:2]==['pr','comment']:\n"
            " d['comments'].append({'id':len(d['comments'])+1,'user':{'login':'trusted'},"
            "'body':sys.stdin.read()})\n"
            " json.dump(d,open(os.environ['RECOVERY_FIXTURE'],'w'))\n"
            "else: sys.exit(2)\n"
        )
        binary.chmod(0o755)
        patch = mock.patch.dict(os.environ, {"PATH": str(self.root) + os.pathsep + os.environ['PATH'],
                                           "RECOVERY_FIXTURE": str(self.fixture)})
        patch.start()
        self.addCleanup(patch.stop)
        self.receipt = None

    def save(self):
        self.fixture.write_text(json.dumps({"head": self.head, "comments": self.comments,
                                           "fail_pr_view": self.fail_pr_view}))

    def publish(self, task, role, **changes):
        attempt = re.search(r"Runtime attempt_id: ([^. ]+)\.", task).group(1)
        value = {"schema": 2, "repo": "owner/api", "change_request_id": "4", "stage": role,
                 "attempt_id": attempt, "head_sha": self.head,
                 "status": "IMPLEMENTED" if role == "implement" else "RESOLVED",
                 "finding_outcomes": [{"id": "REV-001", "status": "resolved"}] if role == "resolve" else []}
        value.update(changes)
        self.receipt = value
        self.comments.append({"id": len(self.comments) + 1, "user": {"login": "trusted"},
                              "body": '<!-- code-cycle-stage ' + json.dumps(value) + ' -->'})
        self.save()
        return "Work published; structured result omitted."

    def execute(self, coder, reviewer=None, worker_type=Worker, **kwargs):
        class Checks:
            def pull(self, *_):
                return rc.ci_gate.PullState(
                    "OPEN", self_outer.head, "main", "task-174", True, "clean")

        self_outer = self
        kwargs.setdefault("ci_checks", Checks())
        kwargs.setdefault("change_bases", ("HEAD",))
        return self.run_cycle(worker_type("codex", coder), Worker("claude", reviewer or (
            lambda task: block("APPROVED", head_sha=self.head, reviewed_head_sha=self.head,
                               change_request_id="4", findings=[], blocking_findings=[],
                               verified_findings=[]))),
            cwd=str(self.checkout), code_host="github", trusted_authors=("trusted",), **kwargs)

    def test_completed_resolve_survives_refused_sandbox_preflight(self):
        before = self.head
        bare = self.root / "remote.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", str(bare)],
                       cwd=self.checkout, check=True, capture_output=True)
        subprocess.run(["git", "push", "-u", "origin", "task-174"],
                       cwd=self.checkout, check=True, capture_output=True)
        subprocess.run(["git", "--git-dir", str(bare), "symbolic-ref", "HEAD",
                        "refs/heads/task-174"], check=True, capture_output=True)

        class RefusedPreflightWorker(Worker):
            def dispatch(inner, target, task, **kw):
                result = super().dispatch(target, task, **kw)
                if "cc-resolve-comments" not in task:
                    return result
                return replace(result, artifacts={**result.artifacts, "publication_transport": [{
                    "action": "preflight", "status": "refused", "refused_commands": [
                        "gh pr view 4 --json headRefOid", "gh run view 17", "grep -n match | head"]
                }]})

        def resolver(task):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                            "commit", "--allow-empty", "-m", "resolve fix"],
                           cwd=self.checkout, check=True, capture_output=True)
            subprocess.run(["git", "push", "origin", "task-174"],
                           cwd=self.checkout, check=True, capture_output=True)
            self.head = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=self.checkout, text=True).strip()
            self.publish(task, "resolve")
            return block("RESOLVED", head_sha=self.head,
                         finding_outcomes=[{"id": "REV-001", "status": "resolved"}])

        report = self.execute(
            resolver,
            lambda task: block("APPROVED", head_sha=self.head,
                               verified_findings=[{"id": "REV-001", "status": "resolved"}]),
            worker_type=RefusedPreflightWorker, start_from="resolve", change_request_id="4")
        self.assertEqual(rc.APPROVED_END, report.status, report.stopped_because)
        self.assertEqual("RESOLVED", report.stage_details[0].status)
        self.assertNotEqual(before, self.head)
        self.assertEqual(self.head, subprocess.check_output(
            ["git", "rev-parse", "refs/heads/task-174"], cwd=bare, text=True).strip())
        self.assertEqual(self.head, self.receipt["head_sha"])
        self.assertIn(self.receipt["attempt_id"], self.comments[-1]["body"])

    def test_failed_runtime_pr_probe_reports_unavailable_head(self):
        bare = self.root / "remote.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", str(bare)],
                       cwd=self.checkout, check=True, capture_output=True)
        subprocess.run(["git", "push", "-u", "origin", "task-174"],
                       cwd=self.checkout, check=True, capture_output=True)
        subprocess.run(["git", "--git-dir", str(bare), "symbolic-ref", "HEAD",
                        "refs/heads/task-174"], check=True, capture_output=True)

        def resolver(task):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                            "commit", "--allow-empty", "-m", "resolve fix"],
                           cwd=self.checkout, check=True, capture_output=True)
            subprocess.run(["git", "push", "origin", "task-174"],
                           cwd=self.checkout, check=True, capture_output=True)
            self.head = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=self.checkout, text=True).strip()
            self.publish(task, "resolve")
            self.fail_pr_view = True
            self.save()
            return block("RESOLVED", head_sha=self.head,
                         finding_outcomes=[{"id": "REV-001", "status": "resolved"}])

        report = self.execute(
            resolver,
            lambda task: block("APPROVED", head_sha=self.head,
                               verified_findings=[{"id": "REV-001", "status": "resolved"}]),
            start_from="resolve", change_request_id="4")
        self.assertNotEqual(rc.APPROVED_END, report.status)
        self.assertEqual("the resolve reported BLOCKED", report.stopped_because)
        failed_probe = subprocess.run(["gh", "api", "graphql"], cwd=self.checkout,
                                      check=False, capture_output=True, text=True)
        self.assertEqual(1, failed_probe.returncode)

    def test_missing_implementation_advances_only_to_structured_review(self):
        report = self.execute(lambda task: self.publish(task, "implement"))
        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual("recovered_pending_verification", report.stage_details[0].status)
        attempt = self.receipt['attempt_id']
        self.assertEqual("failed", self.store.attempt(attempt)['outcome'])
        row = self.store.recoveries(attempt)[0]
        self.assertEqual(tm.SCHEMA_VERSION, row['schema_version'])
        self.assertEqual(self.head, row['head_sha'])
        with self.store._connect() as connection:
            for sql in ("DELETE FROM stage_recoveries", "UPDATE stage_recoveries SET comment_id='9'"):
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(sql)

    def test_comment_only_resolution_is_verified_without_push(self):
        report = self.execute(lambda task: self.publish(task, "resolve"), lambda task: block(
            "APPROVED", head_sha=self.head, verified_findings=[{'id': 'REV-001', 'status': 'resolved'}]),
            start_from="resolve", change_request_id="4")
        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual(["resolve", "rereview"], [s.role for s in report.stages])

    def test_reopened_claim_enters_another_resolution_and_survivals_ladder(self):
        rounds = []
        prompts = []
        def coder(task):
            prompts.append(task)
            if not rounds:
                return self.publish(task, "resolve")
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                            "commit", "--allow-empty", "-m", "resolve again"],
                           cwd=self.checkout, check=True, capture_output=True)
            self.head = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=self.checkout, text=True).strip()
            self.publish(task, "resolve")
            return block("RESOLVED", head_sha=self.head,
                         finding_outcomes=[{'id': 'REV-001', 'status': 'resolved'}])
        def reviewer(task):
            rounds.append(task)
            return block("CHANGES_REQUESTED" if len(rounds) == 1 else "APPROVED", head_sha=self.head,
                         verified_findings=[{'id': 'REV-001', 'status': 'still_open' if len(rounds) == 1 else 'resolved'}])
        report = self.execute(coder, reviewer, start_from="resolve", change_request_id="4")
        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual(2, len(prompts))
        self.assertIn("survived a claimed fix", prompts[1])

    def test_recovered_review_is_not_redispatched(self):
        calls = []
        def review(task):
            calls.append(task)
            if len(calls) == 1:
                return self.publish(task, "review", status="APPROVED")
            return block("APPROVED", head_sha=self.head)
        with mock.patch.object(rc, "synchronize_worktree", return_value=None) as sync:
            report = self.execute(lambda task: block("IMPLEMENTED"), review)
        self.assertEqual(rc.APPROVED_END, report.status, report.stopped_because)
        self.assertEqual(1, len(calls))
        sync.assert_called_once_with("4", str(self.checkout), target_head=self.head)

    def test_recovery_sync_failure_keeps_its_blocked_stop_reason(self):
        calls = []
        def review(task):
            calls.append(task)
            return self.publish(task, "review", status="APPROVED")
        error = getattr(rc, "WorktreeSyncError")("local worktree has modifications", "worktree_dirty")
        with mock.patch.object(rc, "synchronize_worktree", side_effect=error):
            report = self.execute(lambda task: block("IMPLEMENTED"), review)
        self.assertEqual("BLOCKED", report.status)
        self.assertEqual("worktree_dirty", report.stop_reason)
        self.assertEqual(1, len(calls))

    def test_recovery_creates_no_verdict_retry_or_publication(self):
        calls = []
        def review(task):
            calls.append(task)
            if len(calls) == 1:
                return self.publish(task, "review", status="APPROVED")
            return block("APPROVED", head_sha=self.head)
        self.execute(lambda task: block("IMPLEMENTED"), review)
        self.assertEqual(1, len(calls))

    def test_recovered_changes_requested_stops_without_relaunch(self):
        calls = []
        def review(task):
            calls.append(task)
            if len(calls) == 1:
                return self.publish(task, "rereview", status="CHANGES_REQUESTED")
            return block("APPROVED", head_sha=self.head)
        report = self.execute(lambda task: block("RESOLVED"), review,
                              start_from="rereview", change_request_id="4")
        self.assertEqual(rc.UNRESOLVED_END, report.status)
        self.assertEqual("no_progress", report.stop_reason)
        self.assertEqual(1, len(calls))

    def test_clean_unstructured_review_needs_no_verdict_retry(self):
        calls = []
        def review(task):
            calls.append(task)
            return self.publish(task, "review", status="APPROVED")
        report = self.execute(lambda task: block("IMPLEMENTED"), review)
        self.assertEqual(rc.APPROVED_END, report.status, report.stopped_because)
        self.assertEqual(1, len(calls))

    def test_two_clean_receipts_stop_with_named_no_progress(self):
        calls = []
        def review(task):
            calls.append(task)
            self.publish(task, "review", status="APPROVED")
            return self.publish(task, "review", status="APPROVED")
        report = self.execute(lambda task: block("IMPLEMENTED"), review)
        self.assertEqual("no_progress", report.stop_reason)
        self.assertEqual(1, len(calls))

    def test_receipt_recovery_with_pending_security_never_approves(self):
        from unittest.mock import patch
        from cycle_review_gate import ReviewGate
        # Exercise the real process recovery first; only the required security
        # obligation is injected at the recovery boundary.
        original = ReviewGate.recover_review
        calls = []
        from plan_service import require_security
        def required_plan(session, receipt):
            session.plan_managed = True
            session.execution_plan = require_security(session.execution_plan, "fixture requires audit")
            return original(session, receipt)
        def review(task):
            calls.append(task)
            return self.publish(task, "review", status="APPROVED")
        with patch.object(ReviewGate, "recover_review", required_plan):
            report = self.execute(lambda task: block("IMPLEMENTED"), review)
        self.assertNotEqual(rc.APPROVED_END, report.status)
        self.assertEqual("verification_unverified", report.stop_reason)
        self.assertIn("security audit", report.stopped_because)
        self.assertEqual(1, len(calls))

    def test_host_denial_after_a_clean_receipt_reaches_the_ci_gate(self):
        # #486 AC-3/AC-6: a host refusal of an inherited MCP tool, or of a read
        # on a path unique to this dispatch, never discards a valid receipt nor
        # relaunches the review; the denial is recorded as a host limit.
        import executors as ex
        import cycle_journal as cj
        refusals = {
            "mcp": {"tool_name": "mcp__plugin_context-mode_context-mode__ctx_execute_file",
                    "tool_input": {"path": "report.json"}, "tool_use_id": "denied-1"},
            "dispatch_unique": {"tool_name": "Bash", "tool_input": {"command": (
                "timeout 240 tail -f /tmp/code-cycle-tmp-abc123/claude-1000/p/s/tasks/t.output"
                " | grep -m1 Ran")}, "tool_use_id": "denied-2"},
        }
        outer = self
        for name, refusal in refusals.items():
            with self.subTest(refusal=name):
                self.comments.clear()
                self.save()
                calls = []
                artifacts = ex.ClaudeAdapter().extra_artifacts(json.dumps(
                    {"type": "result", "permission_denials": [refusal]}))

                class Refused(Worker):
                    def dispatch(self, target, task, **kw):
                        result = super().dispatch(target, task, **kw)
                        result.artifacts.update(artifacts)
                        return result

                def review(task):
                    calls.append(task)
                    return outer.publish(task, "review", status="APPROVED")
                report = self.run_cycle(
                    Worker("codex", lambda task: block("IMPLEMENTED")), Refused("claude", review),
                    cwd=str(self.checkout), code_host="github", trusted_authors=("trusted",),
                    change_bases=("HEAD",), ci_checks=type("Checks", (), {"pull": lambda _s, *_a:
                        rc.ci_gate.PullState("OPEN", outer.head, "main", "task-174", True, "clean")})())
                self.assertEqual(rc.APPROVED_END, report.status, report.stopped_because)
                self.assertEqual(1, len(calls))
                self.assertNotIn("claude_permission", report.stopped_because or "")
                rows = cj.events(self.store.path, "owner/api")
                denied = [row for row in rows if row["kind"] == "refusal"
                          and row["component"] == "claude_permission"]
                self.assertTrue(denied, [row["kind"] for row in rows])

    def test_scope_and_blocked_rejections(self):
        for field, value in (("head_sha", "f" * 40), ("attempt_id", "attempt-other"),
                             ("repo", "other/repo"), ("change_request_id", "5"),
                             ("stage", "resolve"), ("status", "BLOCKED")):
            with self.subTest(field=field):
                self.comments = []
                report = self.execute(lambda task: self.publish(task, "implement", **{field: value}))
                self.assertEqual(rc.UNRESOLVED_END, report.status)
                self.assertIn("recovery rejected", report.stopped_because)
                self.assertEqual(1, len(report.stages))

    def test_untrusted_and_tokenless_evidence_is_rejected(self):
        def coder(task):
            self.publish(task, "implement")
            self.comments[0]['user']['login'] = "untrusted"
            self.save()
            return "published"
        report = self.execute(coder)
        self.assertEqual(rc.UNRESOLVED_END, report.status)
        self.comments = []
        report = self.execute(lambda task: "fix pushed and comment published")
        self.assertEqual(rc.UNRESOLVED_END, report.status)

    def test_wrong_verifier_head_or_missing_claim_stops(self):
        for payload in ({'head_sha': 'f' * 40, 'verified_findings': [{'id': 'REV-001', 'status': 'resolved'}]},
                        {'head_sha': self.head, 'verified_findings': []},
                        {'head_sha': self.head, 'verified_findings': [{'id': 'REV-001', 'status': 'still_open'}]}):
            with self.subTest(payload=payload):
                self.comments = []
                report = self.execute(lambda task: self.publish(task, "resolve"),
                                      lambda task: block("APPROVED", **payload),
                                      start_from="resolve", change_request_id="4")
                self.assertEqual(rc.UNRESOLVED_END, report.status)
                self.assertIn("verifier did not confirm", report.stopped_because)

    def test_schema_fifteen_upgrade_keeps_failed_attempts(self):
        report = self.execute(lambda task: self.publish(task, "implement"))
        self.assertEqual(rc.APPROVED_END, report.status)
        attempt_id = self.receipt['attempt_id']
        original = self.store.attempt(attempt_id)
        with self.store._connect() as connection:
            connection.execute("DROP TABLE stage_recoveries")
        upgraded = tm.Telemetry(self.store.path)
        self.assertEqual(original, upgraded.attempt(attempt_id))
        self.assertEqual([], upgraded.recoveries(attempt_id))
        upgraded.record_recovery(attempt_id, change_request_id="4", head_sha=self.head, comment_id="1")
        self.assertEqual("failed", upgraded.attempt(attempt_id)['outcome'])

    def test_duplicate_receipts_and_published_blocked_result_veto_recovery(self):
        for duplicate in (True, False):
            with self.subTest(duplicate=duplicate):
                self.comments = []
                def coder(task):
                    self.publish(task, "implement")
                    if duplicate:
                        self.comments.append(dict(self.comments[0], id=2))
                    else:
                        self.comments[0]['body'] += '\n' + block("BLOCKED")
                    self.save()
                    return "published"
                report = self.execute(coder)
                self.assertEqual(rc.UNRESOLVED_END, report.status)
                self.assertIn("recovery rejected", report.stopped_because)

    def test_explicit_blocked_stage_is_never_recovered(self):
        def coder(task):
            self.publish(task, "implement")
            return block("BLOCKED")
        report = self.execute(coder)
        self.assertEqual(rc.UNRESOLVED_END, report.status)
        self.assertEqual([], self.store.recoveries(self.receipt['attempt_id']))

    def test_remote_head_change_during_verification_stops(self):
        def review(task):
            payload = block("APPROVED", head_sha=self.head)
            self.head = 'f' * 40
            self.save()
            return payload
        report = self.execute(lambda task: self.publish(task, "implement"), review)
        self.assertEqual(rc.UNRESOLVED_END, report.status)
        self.assertIn("recovered stage not completed", report.stopped_because)

    def test_provider_nonzero_exit_reports_recovery_reason(self):
        (self.root / "gh").write_text("#!" + sys.executable + "\nimport sys\nsys.exit(1)\n")
        report = self.execute(lambda task: self.publish(task, "implement"))
        self.assertEqual(rc.UNRESOLVED_END, report.status)
        self.assertIn("could not read GitHub evidence", report.stopped_because)


class StageEvidenceParserTests(unittest.TestCase):
    def test_parser_rejects_malformed_and_header_only_claims(self):
        self.assertEqual([], contract.stage_evidence("#### [REV-001] · low · resolved · valid · blocks:no"))
        for raw in ('{}', 'null', '{"schema":1}', 'broken'):
            with self.assertRaises(contract.ContractError):
                contract.stage_evidence('<!-- code-cycle-stage ' + raw + ' -->')
