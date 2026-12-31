"""#228: the parallel CI policy, driven against a controlled fake CI provider.

Review overlaps with the checks; approval needs a clean review *and* a CI pass
of the same SHA, decided by one deterministic wait in the runtime. `strict`
stays the original flow.
"""

from __future__ import annotations

import contextlib
from dataclasses import replace
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import ci_gate as gate  # noqa: E402
import cycle_history as ch  # noqa: E402
import cycle_journal as cj  # noqa: E402
import cycle_plan  # noqa: E402
import cycle_review_gate  # noqa: E402
import cycle_session  # noqa: E402
import cycle_status  # noqa: E402
import grants  # noqa: E402
import review_contract as contract  # noqa: E402
import run_cycle as rc  # noqa: E402
import telemetry as tm  # noqa: E402
import verification_plan as vp  # noqa: E402
from test_run_cycle import RunCycleTestCase, Talker, block  # noqa: E402
from test_executors import git, git_repo  # noqa: E402

HEAD = "a" * 40
FIX = "b" * 40
OTHER = "c" * 40
LATER = "d" * 40
AWAITING = tm.AWAITING_CI_STATUS
ATTEMPT = re.compile(r"Runtime attempt_id: ([^. ]+)\.")
ROLE_OF = {"cc-implement-issue": "implement", "cc-initial-review": "review",
           "cc-resolve-comments": "resolve", "cc-rereview": "rereview"}
FINDING = {"id": "REV-001", "severity": "high", "status": "open", "disposition": "-",
           "blocks_approval": True}


def check(name: str = "build", state: str = gate.SUCCESS, order: int = 1) -> gate.Check:
    return gate.Check(name, "github-actions", state, order, 15368)


PENDING = (check(state=gate.PENDING),)
PASSED = (check(),)
FAILED = (check(state=gate.FAILED),)


class Clock:
    """Time that only moves when the CI gate or a fake stage moves it."""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []
        self.on_sleep = None

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds
        if self.on_sleep is not None:
            self.on_sleep(self.now)


class FakeGitHub:
    """One pull request in memory: its head, its comments and its checks.

    It is the controlled fake CI provider of #228. Each SHA's checks follow a
    script, one entry per read, the last repeating; nothing changes unless the
    test or a fake stage changes it. `log` keeps the order in which stages were
    dispatched and checks were read, with the CI state each one saw.
    """

    def __init__(self, head: str = HEAD, clock: Clock | None = None) -> None:
        self.head = head
        self.state = "OPEN"
        self.items: list[contract.ProviderComment] = []
        self.scripts: dict[str, list[tuple]] = {}
        self.finishes: dict[str, tuple[float, tuple]] = {}
        self.required_checks: tuple = ()
        self.log: list[tuple] = []
        self.unreadable: str | None = None
        self.branch_protection_403 = False
        self.clock = clock

    def set_checks(self, sha: str, *reads: tuple) -> None:
        self.scripts[sha] = list(reads)

    def finish_at(self, sha: str, when: float, checks: tuple = PASSED) -> None:
        """Checks of `sha` that run until `when` on the clock, then conclude."""
        self.finishes[sha] = (when, checks)

    def current(self, sha: str) -> tuple:
        if sha in self.finishes:
            when, checks = self.finishes[sha]
            return checks if self.clock() >= when else PENDING
        return (self.scripts.get(sha) or [PENDING])[0]

    def ci_state(self, sha: str) -> str:
        states = {item.state for item in self.current(sha)}
        return (gate.FAILED if gate.FAILED in states
                else gate.PENDING if gate.PENDING in states or not states else gate.SUCCESS)

    # -- the CheckProvider the gate reads ---------------------------------
    def pull(self, repo, number):
        if self.unreadable:
            raise gate.CheckReadError(self.unreadable)
        return gate.PullState(self.state, self.head, "main")

    def required(self, repo, base_ref):
        if self.branch_protection_403:
            raise gate.PlanRestrictedChecks("private repository branch-protection API returned HTTP 403")
        return self.required_checks

    def checks(self, repo, sha):
        if self.unreadable:
            raise gate.CheckReadError(self.unreadable)
        self.log.append(("ci_read", sha, self.ci_state(sha)))
        if sha in self.finishes:
            return self.current(sha)
        reads = self.scripts.setdefault(sha, [PENDING])
        return reads.pop(0) if len(reads) > 1 else reads[0]

    # -- the HistoryRemote the cycle publishes through --------------------
    def probe(self, repo, number):
        latest = max((item.updated_at for item in self.items if item.updated_at), default=None)
        return ch.RemoteMark(self.head, len(self.items), latest)

    def comments(self, repo, number, since=None):
        if self.unreadable:
            raise rc.CycleDriverError(self.unreadable)
        return [item for item in self.items
                if since is None or (item.updated_at and item.updated_at >= since)]

    def publish(self, body: str, author: str = "reviewer") -> None:
        number = len(self.items) + 1
        self.items.append(contract.ProviderComment(
            author=author, body=body, id=str(100 + number),
            updated_at=f"2026-10-13T10:{number // 60:02d}:{number % 60:02d}Z",
            url=f"https://github.com/owner/api/pull/4#issuecomment-{100 + number}"))


def receipt(stage: str, attempt: str, status: str, head: str, *, number: str = "4") -> str:
    return "<!-- code-cycle-stage " + json.dumps({
        "schema": 2, "repo": "owner/api", "change_request_id": number, "stage": stage,
        "attempt_id": attempt, "head_sha": head, "status": status,
        "finding_outcomes": []}) + " -->"


def published(stage: str, status: str, head: str, attempt: str, run: int,
              findings=()) -> str:
    """A stage comment the way the skills publish one: run line, findings, receipt."""
    if stage == "resolve":
        line = (f"#### [CCT-20261013-{run:03d}] · cheap_coder · openai/luna→? · high · "
                f"triaged:{head} · schema:2")
    else:
        line = (f"#### [CCR-20261013-{run:03d}] · senior_reviewer · "
                "anthropic/sonnet-5→? · high · schema:2")
    headers = [f"#### [{item.get('id')}] · {item.get('severity', 'high')} · "
               f"{'open' if item.get('status') in {'open', 'still_open'} else item.get('status')} · "
               f"{item.get('disposition', '-')} · "
               f"blocks:{'yes' if item.get('blocks_approval') else 'no'} — Leak"
               for item in findings]
    return "\n".join(["Summary.", line, *headers, receipt(stage, attempt, status, head)])


class Stage(Talker):
    """A fake stage answering from a script and publishing like a real one.

    Each answer is `(status, fields)`. `push` moves the change request's head
    before the stage reports; `publish=False` leaves no comment; every other
    comment-publishing stage leaves its schema-2 receipt. With `wait_for_ci`,
    the stage honours the strict contract and waits for its head's checks.
    """

    def __init__(self, name: str, github: FakeGitHub, clock: Clock | None = None, *,
                 wait_for_ci: bool = False, duration: float = 0, **scripts) -> None:
        super().__init__(name)
        self.github = github
        self.clock = clock
        self.wait_for_ci = wait_for_ci
        self.duration = duration
        self.scripts = {role: list(answers) for role, answers in scripts.items()}
        self.prompts: dict[str, list[str]] = {}
        self.runs = 0

    def spoken(self, task: str) -> str:
        skill = next(name for name in ROLE_OF if name in task)
        role = ROLE_OF[skill]
        self.prompts.setdefault(role, []).append(task)
        github = self.github
        github.log.append(("dispatch", role, github.ci_state(github.head),
                           self.clock() if self.clock else None))
        default = {"implement": ("IMPLEMENTED", {}), "review": (AWAITING, {}),
                   "resolve": ("RESOLVED", {"push": FIX}), "rereview": (AWAITING, {})}[role]
        status, fields = (self.scripts[role].pop(0) if self.scripts.get(role) else default)
        fields = dict(fields)
        push = fields.pop("push", None)
        publish = fields.pop("publish", True)
        author = fields.pop("author", "reviewer")
        if push:
            github.head = push
        if self.clock is not None:
            self.clock.now += self.duration
            if self.wait_for_ci and role in {"implement", "resolve"}:
                # The strict contract: the stage itself waits for its head.
                while github.ci_state(github.head) == gate.PENDING:
                    github.checks("owner/api", github.head)
                    self.clock.now += 30
        fields.setdefault("head_sha", github.head)
        if role in {"review", "rereview"}:
            fields.setdefault("reviewed_head_sha", github.head)
            blocking = [item["id"] for key in ("findings", "verified_findings", "new_findings")
                        for item in fields.get(key, [])
                        if item.get("status") in {"open", "still_open"}
                        and item.get("blocks_approval")]
            fields.setdefault("blocking_findings", blocking)
            fields.setdefault("findings" if role == "review" else "verified_findings", [])
        match = ATTEMPT.search(task)
        if publish and match and role != "implement":
            self.runs += 1
            findings = [*fields.get("findings", []), *fields.get("verified_findings", []),
                        *fields.get("new_findings", [])]
            github.publish(published(role, status, github.head, match.group(1), self.runs,
                                     findings), author=author)
        return block(status, **fields)


class ParallelTestCase(RunCycleTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.clock = Clock()
        self.github = FakeGitHub(clock=self.clock)

    def stages(self, **scripts):
        implement = {role: answers for role, answers in scripts.items()
                     if role in {"implement", "resolve"}}
        review = {role: answers for role, answers in scripts.items()
                  if role in {"review", "rereview"}}
        self.implementer = Stage("codex", self.github, self.clock, **implement)
        self.reviewer = Stage("claude", self.github, self.clock, **review)
        return self.implementer, self.reviewer

    def parallel(self, **kw):
        implementer, reviewer = (kw.pop("implementer", None), kw.pop("reviewer", None))
        if implementer is None:
            implementer, reviewer = self.implementer, self.reviewer
        kw.setdefault("ci_policy", "parallel")
        kw.setdefault("ci_checks", self.github)
        kw.setdefault("history_remote", self.github)
        kw.setdefault("trusted_authors", ("reviewer",))
        kw.setdefault("code_host", "github")
        kw.setdefault("ci_clock", self.clock)
        kw.setdefault("ci_sleep", self.clock.sleep)
        kw.setdefault("ci_timeout", 300)
        return self.run_cycle(implementer, reviewer, **kw)

    def events(self) -> list[tuple]:
        return [entry[:3] for entry in self.github.log]

    def dispatched(self, role: str | None = None) -> list[tuple]:
        return [entry for entry in self.github.log if entry[0] == "dispatch"
                and (role is None or entry[1] == role)]

    def rows(self, kind: str | None = None) -> list[dict]:
        rows = self.store.rows("owner/api")
        return [row for row in rows if kind is None or row["payload"].get("record_kind") == kind]

    def closing(self) -> dict:
        return self.rows("cycle")[-1]["payload"]


class KeyCaseTests(ParallelTestCase):
    """The two cases #228 names, plus the dispatch ordering behind them."""

    def test_the_review_is_dispatched_while_the_implementation_checks_are_pending(self) -> None:
        self.stages()
        self.github.set_checks(HEAD, PENDING, PENDING, PASSED)

        report = self.parallel(ci_policy_source="--ci-policy")

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual([("dispatch", "implement", gate.PENDING),
                          ("dispatch", "review", gate.PENDING),
                          ("ci_read", HEAD, gate.PENDING), ("ci_read", HEAD, gate.PENDING),
                          ("ci_read", HEAD, gate.SUCCESS)], self.events())
        (implement,) = self.implementer.prompts["implement"]
        self.assertIn(rc.PARALLEL_IMPLEMENT, implement)
        (review,) = self.reviewer.prompts["review"]
        self.assertIn(rc.PARALLEL_REVIEW, review)

    def test_resolution_receives_the_recovered_review_boundary(self) -> None:
        self.stages(review=[("CHANGES_REQUESTED", {"findings": [FINDING]})])
        self.github.set_checks(HEAD, PENDING)
        self.github.set_checks(FIX, PASSED)
        with mock.patch.object(rc, "resolve_delta_base", return_value=HEAD) as recover:
            self.parallel()
        self.assertEqual("4", recover.call_args.args[2])
        self.assertIn(f"receipt: {HEAD}", self.implementer.prompts["resolve"][0])
        self.assertIn(rc.PARALLEL_RESOLVE, self.implementer.prompts["resolve"][0])

    def test_changes_requested_starts_resolution_before_pending_ci_completes(self) -> None:
        self.stages(review=[("CHANGES_REQUESTED", {"findings": [FINDING]})],
                    rereview=[(AWAITING, {"verified_findings": [
                        {**FINDING, "status": "resolved"}]})])
        # The implementation's checks never complete; the fix's pass at once.
        self.github.set_checks(HEAD, PENDING)
        self.github.set_checks(FIX, PASSED)

        report = self.parallel(ci_policy_source="--ci-policy")

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual([("dispatch", "implement", gate.PENDING),
                          ("dispatch", "review", gate.PENDING),
                          # One read of the reviewed head, never a wait.
                          ("ci_read", HEAD, gate.PENDING),
                          ("dispatch", "resolve", gate.PENDING),
                          ("dispatch", "rereview", gate.SUCCESS),
                          ("ci_read", FIX, gate.SUCCESS)], self.events())
        self.assertTrue(any(f"CI_PASSED on {FIX[:12]}" in line
                            for _, line in report.notes), report.notes)
        self.assertEqual([], self.clock.slept)
        for role, prompt in (("review", self.reviewer.prompts["review"][0]),
                             ("resolve", self.implementer.prompts["resolve"][0]),
                             ("rereview", self.reviewer.prompts["rereview"][0])):
            with self.subTest(role=role):
                self.assertIn("Effective CI policy for this run: `parallel`", prompt)
                self.assertIn("source: `--ci-policy`", prompt)
        (snapshot, wait) = [row["payload"] for row in self.rows("ci")]
        self.assertEqual(("once", gate.CI_PENDING, HEAD),
                         (snapshot["ci_mode"], snapshot["ci_status"], snapshot["ci_head_sha"]))
        self.assertEqual(("wait", gate.CI_PASSED, FIX),
                         (wait["ci_mode"], wait["ci_status"], wait["ci_head_sha"]))

    def test_a_clean_review_awaits_ci_without_approval_and_without_another_review(self) -> None:
        self.stages()
        self.github.set_checks(HEAD, PENDING, PENDING, PASSED)
        closed_while_waiting = []
        self.clock.on_sleep = lambda now: closed_while_waiting.append(bool(self.rows("cycle")))

        report = self.parallel()

        # Pending: no approval, no closing row, no second review.
        self.assertEqual([False, False], closed_while_waiting)
        self.assertEqual(1, len(self.dispatched("review")))
        self.assertEqual([], self.dispatched("rereview"))
        # Then CI passes on the same SHA, and only then is the cycle approved.
        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual("approved", report.stop_reason)
        self.assertTrue(report.approved)
        self.assertEqual(AWAITING, report.verdict)
        (review,) = [row for row in self.rows("verdict") if row["role"] == "review"]
        self.assertEqual((AWAITING, HEAD),
                         (review["status"], review["payload"]["reviewed_head_sha"]))
        (wait,) = [row["payload"] for row in self.rows("ci")]
        self.assertEqual((gate.CI_PASSED, HEAD, 3, 60000),
                         (wait["ci_status"], wait["ci_head_sha"], wait["ci_polls"],
                          wait["ci_wait_ms"]))
        closing = self.closing()
        self.assertEqual("parallel", closing["ci_policy"])
        self.assertEqual(gate.CI_PASSED, closing["final_ci_status"])
        self.assertTrue(closing["first_pass_approved"])
        self.assertTrue(closing["final_approved"])
        self.assertEqual(0, closing["redundant_reviews"])
        self.assertEqual((3, 60000), (closing["ci_polls"], closing["ci_wait_ms"]))


class NeverApprovedTests(ParallelTestCase):
    """Failed, skipped, missing, stale, absent or unreadable checks never approve."""

    def assert_not_approved(self, report, status: str, stop_reason: str) -> None:
        self.assertNotEqual(rc.APPROVED_END, report.status)
        self.assertFalse(report.approved)
        self.assertEqual(status, report.status)
        self.assertEqual(stop_reason, report.stop_reason)
        self.assertNotEqual(True, self.closing().get("final_approved"))

    def test_checks_that_stay_pending_time_out_and_keep_the_clean_review(self) -> None:
        self.stages()

        report = self.parallel(ci_timeout=90)

        self.assert_not_approved(report, "BLOCKED", "ci_timeout")
        self.assertIn("stays valid", report.stopped_because)
        self.assertIn("--from rereview --pr 4", report.stopped_because)
        self.assertEqual(1, len(self.dispatched("review")))
        self.assertEqual(gate.CI_TIMEOUT, self.closing()["final_ci_status"])
        self.assertNotIn("first_pass_approved", self.closing())

    def test_a_missing_required_check_is_never_a_pass(self) -> None:
        self.stages()
        self.github.required_checks = (gate.RequiredCheck("build", 15368),
                                       gate.RequiredCheck("e2e"))
        self.github.set_checks(HEAD, PASSED)

        report = self.parallel(ci_timeout=60)

        self.assert_not_approved(report, "BLOCKED", "ci_timeout")
        self.assertIn("1 missing (e2e)", report.stopped_because)

    def test_skipped_or_absent_checks_stop_for_a_person(self) -> None:
        for checks in ((check(state=gate.SKIPPED),), ()):
            with self.subTest(checks=checks):
                self.setUp()
                self.stages()
                self.github.set_checks(HEAD, checks)

                report = self.parallel()

                self.assert_not_approved(report, rc.UNRESOLVED_END, "ci_not_passing")
                expected = gate.CI_SKIPPED if checks else gate.NO_CI_CHECKS_FOUND
                self.assertEqual(expected, self.closing()["final_ci_status"])

    def test_unreadable_checks_block(self) -> None:
        self.stages()
        original = self.github.checks

        def broken(repo, sha):
            raise gate.CheckReadError("gh api exited 1")

        self.github.checks = broken
        self.addCleanup(setattr, self.github, "checks", original)

        report = self.parallel()

        self.assert_not_approved(report, "BLOCKED", "ci_unreadable")
        self.assertIn("gh api exited 1", report.stopped_because)

    def test_a_failure_goes_to_resolution_and_never_approves_that_sha(self) -> None:
        self.stages(resolve=[("RESOLVED", {"push": FIX})],
                    rereview=[(AWAITING, {})])
        self.github.set_checks(HEAD, FAILED)
        self.github.set_checks(FIX, PASSED)

        report = self.parallel()

        self.assertEqual(rc.APPROVED_END, report.status)
        (resolve,) = self.implementer.prompts["resolve"]
        self.assertIn("Resolve the failed checks of the reviewed head.", resolve)
        self.assertIn(f"Required checks failed on head {HEAD}", resolve)
        self.assertNotIn("build", resolve.split("Required checks failed")[1].split(".")[0])
        waits = [(row["payload"]["ci_head_sha"], row["payload"]["ci_status"])
                 for row in self.rows("ci")]
        self.assertEqual([(HEAD, gate.CI_FAILED), (FIX, gate.CI_PASSED)], waits)
        closing = self.closing()
        self.assertFalse(closing["first_pass_approved"])
        self.assertTrue(closing["final_approved"])
        self.assertEqual(1, closing["iterations"])

    def test_a_resolution_that_leaves_the_failed_head_unchanged_stops(self) -> None:
        self.stages(resolve=[("RESOLVED", {})])
        self.github.set_checks(HEAD, FAILED)

        report = self.parallel()

        self.assertEqual("no_progress", report.stop_reason)
        self.assertEqual([], self.dispatched("rereview"))

    def test_failed_checks_with_no_budget_left_end_at_the_iteration_limit(self) -> None:
        self.stages()
        self.github.set_checks(HEAD, FAILED)

        report = self.parallel(max_iterations=0)

        self.assertEqual("iteration_limit", report.stop_reason)
        self.assertIn("failed after its clean review", report.stopped_because)
        self.assertEqual([], self.dispatched("resolve"))


class HeadMovedTests(ParallelTestCase):
    def test_a_moved_head_invalidates_the_clean_review_and_is_re_reviewed_once(self) -> None:
        self.stages()
        self.github.set_checks(HEAD, PENDING)
        self.github.set_checks(OTHER, PASSED)

        def push(now):
            self.github.head = OTHER

        self.clock.on_sleep = push

        report = self.parallel()

        self.assertEqual(rc.APPROVED_END, report.status)
        (rereview,) = self.reviewer.prompts["rereview"]
        self.assertIn(f"moved from {HEAD} to {OTHER}", rereview)
        waits = [(row["payload"]["ci_head_sha"], row["payload"]["ci_status"])
                 for row in self.rows("ci")]
        self.assertEqual([(HEAD, gate.CI_HEAD_MOVED), (OTHER, gate.CI_PASSED)], waits)
        self.assertEqual(1, report.iterations)
        # The finding history of the old head stays available: nothing was reset.
        self.assertEqual(2, len(self.github.items))

    def test_the_new_head_is_synchronized_and_recorded_before_rereview(self) -> None:
        self.stages()
        self.github.set_checks(HEAD, PENDING)
        self.github.set_checks(OTHER, PASSED)

        worktree = git_repo(self)
        origin = worktree.parent / "origin.git"
        subprocess.run(["git", "init", "--bare", str(origin)], check=True,
                       capture_output=True, text=True)
        git(worktree, "remote", "add", "origin", str(origin))

        def push(now):
            self.github.head = OTHER

        self.clock.on_sleep = push
        with mock.patch.object(rc, "probe_change_request",
                               return_value=mock.Mock(head_sha=OTHER)), mock.patch.object(
                rc, "synchronize_worktree", return_value=(HEAD, OTHER)) as sync:
            report = self.parallel(cwd=str(worktree))

        self.assertTrue(sync.called, report.explain())
        sync.assert_called_once_with("4", str(worktree), target_head=OTHER)
        self.assertTrue(any(HEAD in line and OTHER in line for _, line in report.notes))
        sync_events = cj.events(self.store.path, "owner/api", task_id="API-7",
                                kinds=("stage_result",))
        self.assertTrue(any(event["correlation"] == {
            "old_head_sha": HEAD, "new_head_sha": OTHER,
        } for event in sync_events))
        self.assertEqual(rc.APPROVED_END, report.status)

        self.assertTrue(any(event["role"] == "rereview" and event["stage_seq"] == 3
                            for event in sync_events))

    def test_a_second_move_stops_for_a_person(self) -> None:
        self.stages()
        heads = iter([OTHER, LATER])

        def push(now):
            self.github.head = next(heads, self.github.head)

        self.clock.on_sleep = push

        report = self.parallel()

        self.assertEqual(rc.UNRESOLVED_END, report.status)
        self.assertEqual("head_moved", report.stop_reason)
        self.assertIn("moved again", report.stopped_because)


class ConcurrentFailureTests(ParallelTestCase):
    def test_review_findings_and_a_ci_failure_both_reach_the_resolution(self) -> None:
        self.stages(review=[("CHANGES_REQUESTED", {"findings": [FINDING]})],
                    rereview=[(AWAITING, {"verified_findings": [
                        {**FINDING, "status": "resolved"}]})])
        self.github.set_checks(HEAD, FAILED)
        self.github.set_checks(FIX, PASSED)

        report = self.parallel()

        self.assertEqual(rc.APPROVED_END, report.status)
        (resolve,) = self.implementer.prompts["resolve"]
        self.assertIn("Resolve the findings from the review.", resolve)
        self.assertIn(f"Required checks failed on head {HEAD}", resolve)
        self.assertIn("neither resolves, replaces nor hides the other", resolve)
        # Separately visible: the review's verdict and the CI read, each with its SHA.
        (review,) = [row for row in self.rows("verdict") if row["role"] == "review"]
        self.assertEqual(("CHANGES_REQUESTED", 1, HEAD),
                         (review["status"], review["findings_blocking"],
                          review["payload"]["reviewed_head_sha"]))
        snapshot = self.rows("ci")[0]["payload"]
        self.assertEqual((gate.CI_FAILED, "once", HEAD, 1),
                         (snapshot["ci_status"], snapshot["ci_mode"],
                          snapshot["ci_head_sha"], snapshot["checks_failed"]))

    def test_several_resolution_rounds_end_on_one_ci_wait(self) -> None:
        second = {**FINDING, "id": "REV-002"}
        self.stages(review=[("CHANGES_REQUESTED", {"findings": [FINDING]})],
                    resolve=[("RESOLVED", {"push": FIX}), ("RESOLVED", {"push": OTHER})],
                    rereview=[("CHANGES_REQUESTED", {"verified_findings": [
                                  {**FINDING, "status": "resolved"}],
                                  "new_findings": [second]}),
                              (AWAITING, {"verified_findings": [
                                  {**FINDING, "status": "resolved"},
                                  {**second, "status": "resolved"}]})])
        self.github.set_checks(OTHER, PENDING, PASSED)

        report = self.parallel()

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual(2, report.iterations)
        modes = [(row["payload"]["ci_mode"], row["payload"]["ci_head_sha"])
                 for row in self.rows("ci")]
        self.assertEqual([("once", HEAD), ("once", FIX), ("wait", OTHER)], modes)


class AccumulatingCommentTests(unittest.TestCase):
    """#438: one malformed receipt never hides the valid ones in the same comment."""

    ATTEMPT = "attempt-gated"
    OLD = "attempt-old"

    def invented(self, attempt: str) -> str:
        """A receipt with conflicting canonical and alias values is malformed."""
        return ("<!-- code-cycle-stage " + json.dumps({
            "schema": 2, "repo": "owner/api", "change_request_id": "4", "stage": "review",
            "attempt_id": attempt, "head_sha": HEAD, "status": "APPROVED",
            "finding_outcomes": [], "plan_id": "plan-x", "revision": 4, "plan_revision": 5,
            "plan_digest": "f" * 64}) + " -->")

    def problem(self, body: str):
        session = mock.Mock(spec=["pull_number", "api", "remote", "trusted_authors",
                                  "repo_id", "report"])
        session.pull_number.return_value = "4"
        session.api = rc
        session.trusted_authors = ("reviewer",)
        session.repo_id = "owner/api"
        session.remote.comments.return_value = [
            contract.ProviderComment(body=body, author="reviewer", id="1",
                                     url="https://github.com/owner/api/pull/4#issuecomment-1")]
        session.report = rc.CycleReport(repo_id="owner/api", task_id="t")
        result = cycle_review_gate.ReviewGate.receipt_problem(
            session, "review", HEAD, {self.ATTEMPT})
        return result, session.report

    def test_a_malformed_receipt_of_another_attempt_is_a_warning(self) -> None:
        body = "\n".join([self.invented(self.OLD),
                          receipt("review", self.ATTEMPT, "APPROVED", HEAD)])

        result, report = self.problem(body)

        self.assertIsNone(result)
        (note,) = [text for _, text in report.notes]
        self.assertIn("warning", note)
        self.assertIn(self.OLD, note)
        self.assertIn("conflicting revision and plan_revision", note)

    def test_a_malformed_receipt_of_the_gated_attempt_stops_naming_the_key(self) -> None:
        body = "\n".join([receipt("review", self.ATTEMPT, "APPROVED", HEAD),
                          self.invented(self.ATTEMPT)])

        result, report = self.problem(body)

        self.assertIn("rejected receipt", str(result))
        self.assertIn("conflicting revision and plan_revision", str(result))
        self.assertIn("comment_id=1", str(result))
        self.assertIn("https://github.com/owner/api/pull/4#issuecomment-1", str(result))
        self.assertIn(f"attempt_id={self.ATTEMPT}", str(result))
        self.assertEqual([], report.notes)

    def test_an_unattributable_malformed_receipt_naming_the_attempt_stops(self) -> None:
        body = receipt("review", self.ATTEMPT, "APPROVED", HEAD) + (
            f"\n<!-- code-cycle-stage {{not json {self.ATTEMPT} -->")

        result, _ = self.problem(body)

        self.assertIsNone(result)

    def test_an_unattributable_malformed_receipt_of_nobody_is_a_warning(self) -> None:
        body = "<!-- code-cycle-stage {not json} -->\n" + receipt(
            "review", self.ATTEMPT, "APPROVED", HEAD)

        result, report = self.problem(body)

        self.assertIsNone(result)
        self.assertIn("attempt_id=unknown", report.notes[0][1])


class PublicationOrderTests(unittest.TestCase):
    """Repeated receipts in accumulating comments retain publication order."""

    GATED = "attempt-gated"
    EARLIER = "attempt-earlier"
    LATER = "attempt-later"

    def problem(self, bodies: list[str]) -> str | None:
        session = mock.Mock(spec=["pull_number", "api", "remote", "trusted_authors",
                                  "repo_id", "report"])
        session.pull_number.return_value = "4"
        session.api = rc
        session.trusted_authors = ("reviewer",)
        session.repo_id = "owner/api"
        session.remote.comments.return_value = [
            contract.ProviderComment(body=body, author="reviewer", id=str(index),
                                     url=f"https://github.com/owner/api/pull/4#issuecomment-{index}")
            for index, body in enumerate(bodies, start=1)]
        session.report = rc.CycleReport(repo_id="owner/api", task_id="t")
        return cycle_review_gate.ReviewGate.receipt_problem(
            session, "review", HEAD, {self.GATED})

    def test_repeated_earlier_receipts_after_gated_receipt_are_historical(self) -> None:
        body = "\n".join((receipt("review", self.GATED, "APPROVED", HEAD),
                           receipt("implement", self.EARLIER, "IMPLEMENTED", HEAD)))

        self.assertIsNone(self.problem([body]))

    def test_receipt_published_in_a_newer_comment_still_blocks(self) -> None:
        self.assertIn("another stage published after it", self.problem([
            receipt("review", self.GATED, "APPROVED", HEAD),
            receipt("resolve", self.LATER, "RESOLVED", HEAD),
        ]))

    def test_new_attempt_first_in_accumulating_comment_still_blocks(self) -> None:
        body = "\n".join((receipt("resolve", self.LATER, "RESOLVED", HEAD),
                           receipt("review", self.GATED, "APPROVED", HEAD),
                           receipt("implement", self.EARLIER, "IMPLEMENTED", HEAD)))

        self.assertIn("another stage published after it", self.problem([body]))


class StopCauseTests(unittest.TestCase):
    def test_independent_stop_causes_are_unique_entries_in_stable_order(self) -> None:
        entries = cycle_session.stop_cause_entries(
            "rejected receipt: invalid revision\nrejected receipt: invalid revision",
            ["refused by claude_permission: command B", "refused by hook_bash: command A",
             "refused by hook_bash: command A"],
        )

        self.assertEqual([
            "rejected receipt: invalid revision",
            "refused by claude_permission: command B",
            "refused by hook_bash: command A",
        ], entries)


class ReceiptTests(ParallelTestCase):
    """The PR comment receipt is the record of a clean review awaiting CI."""

    def test_a_clean_review_without_its_receipt_is_never_waited_on(self) -> None:
        cases = (
            ({"publish": False}, "no trusted comment carries its receipt"),
            ({"author": "someone-else"}, "no trusted comment carries its receipt"),
        )
        for fields, fragment in cases:
            with self.subTest(fields=fields):
                self.setUp()
                self.stages(review=[(AWAITING, fields)])
                self.github.set_checks(HEAD, PASSED)

                report = self.parallel()

                self.assertEqual("BLOCKED", report.status)
                self.assertIn(fragment, report.stopped_because)
                self.assertEqual([], [entry for entry in self.github.log
                                      if entry[0] == "ci_read"])

    def test_a_receipt_for_another_head_or_status_does_not_vouch(self) -> None:
        self.stages(review=[(AWAITING, {})])
        self.github.set_checks(HEAD, PASSED)
        original = self.github.publish

        def misreport(body, author="reviewer"):
            original(body.replace(f'"head_sha": "{HEAD}"', f'"head_sha": "{OTHER}"'), author)

        self.github.publish = misreport

        report = self.parallel()

        self.assertEqual("BLOCKED", report.status)
        self.assertIn("names another stage, head or status", report.stopped_because)

    def test_a_publication_during_the_wait_blocks_the_approval(self) -> None:
        self.stages()
        self.github.set_checks(HEAD, PENDING, PASSED)

        def interfere(now):
            self.github.publish(receipt("review", "attempt-elsewhere", "APPROVED", HEAD))

        self.clock.on_sleep = interfere

        report = self.parallel()

        self.assertEqual("BLOCKED", report.status)
        self.assertIn("receipt no longer holds", report.stopped_because)
        self.assertIn("another stage published after it", report.stopped_because)

    def test_an_invalid_clean_result_is_a_stage_that_did_not_complete(self) -> None:
        cases = (
            ({"reviewed_head_sha": HEAD[:12]}, "no full reviewed_head_sha"),
            ({"reviewed_head_sha": OTHER}, "is not its head_sha"),
            ({"findings": [FINDING], "blocking_findings": []}, "an open finding blocks approval"),
            ({"blocking_findings": ["REV-001"]}, "lists blocking findings"),
            ({"blocking_findings": None}, "no blocking_findings list"),
            ({"findings": [{"id": "REV-001", "status": "weird"}]}, "cannot be read"),
        )
        for fields, fragment in cases:
            with self.subTest(fields=fields):
                self.setUp()
                self.stages(review=[(AWAITING, fields)])

                report = self.parallel()

                self.assertEqual("stage_not_completed", report.stop_reason)
                self.assertIn(fragment, report.stopped_because)
                self.assertEqual([], [entry for entry in self.github.log
                                      if entry[0] == "ci_read"])


class StrictPolicyTests(ParallelTestCase):
    """`strict`, the default, is the original serial flow."""

    def test_strict_never_reads_checks_or_tells_a_stage_not_to_wait(self) -> None:
        self.stages(review=[("APPROVED", {})])

        report = self.parallel(ci_policy="strict")

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual([], [entry for entry in self.github.log if entry[0] == "ci_read"])
        prompts = [*self.implementer.prompts["implement"], *self.reviewer.prompts["review"]]
        self.assertTrue(all("Effective CI policy for this run: `strict`" in prompt
                            and "source: `run_cycle argument`" in prompt for prompt in prompts))
        self.assertEqual([], self.rows("ci"))
        self.assertEqual("strict", self.closing()["ci_policy"])

    def test_strict_refuses_an_awaiting_review(self) -> None:
        self.stages()

        report = self.parallel(ci_policy="strict", ci_policy_source="--ci-policy")

        self.assertEqual("stage_not_completed", report.stop_reason)
        self.assertIn("only the parallel CI policy accepts", report.stopped_because)
        self.assertIn("effective policy is strict", report.stopped_because)
        self.assertIn("--from review --pr 4 --ci-policy strict", report.stopped_because)

    def test_only_parallel_resolution_gets_the_non_waiting_delta_contract(self) -> None:
        prompts = {}
        for policy in rc.CI_POLICIES:
            prompts[policy] = rc.compose("resolve", "owner/api", "API-7",
                                         "Resolve the findings from the review.",
                                         change_request_id="4", ci_policy=policy)
        self.assertIn("Effective CI policy for this run: `strict`", prompts["strict"])
        self.assertIn("source: `runtime default`", prompts["strict"])
        self.assertIn("never report `REVIEW_PASSED_AWAITING_CI`", prompts["strict"])
        self.assertIn("Effective CI policy for this run: `parallel`", prompts["parallel"])
        self.assertIn(rc.PARALLEL_RESOLVE, prompts["parallel"])
        self.assertIn("review the accumulated diff", prompts["parallel"])
        self.assertNotIn(rc.PARALLEL_RESOLVE, rc.compose(
            "resolve", "owner/api", "API-7", ci_policy="parallel", local_only=True))
        local_prompt = rc.compose("implement", "owner/api", "API-7",
                                  ci_policy="parallel", ci_policy_source="--ci-policy",
                                  local_only=True)
        self.assertIn("Effective CI policy for this run: `parallel`", local_prompt)
        self.assertIn("source: `--ci-policy`", local_prompt)
        self.assertNotIn(rc.PARALLEL_IMPLEMENT, local_prompt)

    def test_retry_and_resume_prompts_keep_the_same_effective_policy_and_source(self) -> None:
        self.stages(rereview=[(AWAITING, {"verified_findings": []})])
        self.github.set_checks(HEAD, PENDING, PASSED)

        report = self.parallel(ci_policy="parallel", ci_policy_source="--ci-policy",
                               start_from="rereview", change_request_id="4")

        self.assertEqual(rc.APPROVED_END, report.status)
        (prompt,) = self.reviewer.prompts["rereview"]
        self.assertIn("Effective CI policy for this run: `parallel`", prompt)
        self.assertIn("source: `--ci-policy`", prompt)
        self.assertIn(rc.PARALLEL_REVIEW, prompt)

    def test_parallel_needs_a_github_code_host(self) -> None:
        self.stages()
        with self.assertRaises(rc.CycleDriverError):
            self.parallel(code_host="bitbucket")
        with self.assertRaises(rc.CycleDriverError):
            rc.check_ci_policy("eager", "github")
        rc.check_ci_policy("strict", "bitbucket")

    def test_private_repository_protection_403_does_not_change_effective_policy(self) -> None:
        self.stages()
        self.github.branch_protection_403 = True
        self.github.set_checks(HEAD, PASSED)

        report = self.parallel(ci_policy="parallel", ci_policy_source="--ci-policy")

        self.assertEqual(rc.APPROVED_END, report.status)
        (review,) = self.reviewer.prompts["review"]
        self.assertIn("Effective CI policy for this run: `parallel`", review)
        self.assertIn("source: `--ci-policy`", review)
        self.assertIn(rc.PARALLEL_REVIEW, review)
        self.assertIn(("ci_read", HEAD, gate.SUCCESS), self.events())


class ResolveDeltaTests(unittest.TestCase):
    def test_delta_boundary_uses_real_git_ancestry_and_rejects_rewritten_history(self):
        repo = git_repo(self)
        reviewed = git(repo, "rev-parse", "HEAD")
        git(repo, "commit", "--allow-empty", "-qm", "fix")
        comments = [self.comment(head=reviewed)]
        self.assertEqual(reviewed, rc.resolve_delta_base(
            comments, "owner/api", "4", ("reviewer",), str(repo)))
        git(repo, "checkout", "--orphan", "rewritten")
        git(repo, "commit", "-qm", "different history")
        self.assertIsNone(rc.resolve_delta_base(
            comments, "owner/api", "4", ("reviewer",), str(repo)))

    def comment(self, stage="review", head=HEAD, author="reviewer", **kw):
        return contract.ProviderComment(
            body=receipt(stage, "attempt-test", "CHANGES_REQUESTED", head, **kw),
            author=author)

    def base(self, comments):
        return rc.resolve_delta_base(comments, "owner/api", "4", ("reviewer",), None)

    def test_latest_trusted_review_ignores_resolution_and_other_scopes(self):
        comments = [self.comment(), self.comment(stage="rereview", head=FIX),
                    self.comment(stage="resolve", head=OTHER),
                    self.comment(head=OTHER, author="outsider"),
                    self.comment(head=OTHER, number="9")]
        with mock.patch.object(rc.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(FIX, self.base(comments))
            self.assertEqual(["git", "merge-base", "--is-ancestor", FIX, "HEAD"],
                             run.call_args.args[0])
        prompt = rc.compose("resolve", "owner/api", "7", ci_policy="parallel",
                            resolve_review_base=FIX)
        self.assertIn(f"receipt: {FIX}", prompt)
        self.assertIn("ancestor of the new head", prompt)

    def test_missing_malformed_and_untrusted_evidence_widens_review(self):
        for comments in ([], [self.comment(author="outsider")],
                         [contract.ProviderComment(body='<!-- code-cycle-stage {bad} -->',
                                                   author="reviewer")]):
            with self.subTest(comments=comments):
                self.assertIsNone(self.base(comments))

    def test_non_ancestor_missing_commit_and_git_failure_widen_review(self):
        for code in (1, 128):
            with self.subTest(code=code), mock.patch.object(rc.subprocess, "run") as run:
                run.return_value.returncode = code
                self.assertIsNone(self.base([self.comment()]))
        with mock.patch.object(rc.subprocess, "run", side_effect=OSError("git unavailable")):
            self.assertIsNone(self.base([self.comment()]))

    def test_blocked_latest_review_does_not_reuse_an_older_boundary(self):
        blocked = contract.ProviderComment(
            body=receipt("rereview", "attempt-blocked", "BLOCKED", FIX), author="reviewer")
        self.assertIsNone(self.base([self.comment(), blocked]))


class ResumeTests(ParallelTestCase):
    """A resume while awaiting CI reuses the clean review its receipt records."""

    def clean_history(self, head: str = HEAD, status: str = AWAITING) -> None:
        self.github.publish(published("review", status, head, "attempt-earlier", 1))

    def rejected_history(self, attempt: str = "attempt-earlier") -> None:
        body = published("review", AWAITING, HEAD, attempt, 1)
        body = body.replace('"finding_outcomes": []',
                            '"plan_id": "p", "revision": 4, "plan_revision": 5, '
                            '"plan_digest": "' + "f" * 64 + '", "finding_outcomes": []')
        self.github.publish(body)

    def journal_attempt(self, attempt: str = "attempt-earlier"):
        return [{"change_request_id": "4", "role": "review", "attempt_id": attempt,
                 "correlation": {"head_sha": HEAD}}]

    def resume(self, **kw):
        kw.setdefault("start_from", "rereview")
        kw.setdefault("change_request_id", "4")
        return self.parallel(**kw)

    def test_the_clean_review_of_the_current_head_is_reused_without_a_review(self) -> None:
        self.stages()
        self.clean_history()
        self.github.set_checks(HEAD, PENDING, PASSED)

        report = self.resume()

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual([], self.dispatched())
        self.assertIn("reused the clean review", report.explain())
        closing = self.closing()
        self.assertTrue(closing["review_reused"])
        self.assertEqual(gate.CI_PASSED, closing["final_ci_status"])

    def test_runtime_continuation_sends_a_clean_same_head_review_to_the_ci_gate(self) -> None:
        self.stages()
        self.clean_history()
        self.github.set_checks(HEAD, PASSED)

        report = self.parallel(continue_work=True,
                               published_change_request=lambda: "4")

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual([], self.dispatched("review"))
        self.assertEqual([], self.dispatched("rereview"))
        closing = self.closing()
        self.assertTrue(closing["review_reused"])
        self.assertEqual(gate.CI_PASSED, closing["final_ci_status"])

    def test_runtime_continuation_records_no_progress_for_a_completed_same_head_review(self) -> None:
        self.stages()
        self.clean_history(status="CHANGES_REQUESTED")

        report = self.parallel(continue_work=True,
                               published_change_request=lambda: "4")

        self.assertEqual("no_progress", report.stop_reason)
        self.assertEqual(rc.UNRESOLVED_END, report.status)
        self.assertIn(HEAD, report.stopped_because)
        self.assertIn("duplicate review dispatch", report.stopped_because)
        self.assertEqual([], self.dispatched("review"))
        self.assertEqual([], self.dispatched("rereview"))

    def test_automatic_resume_sends_a_clean_same_head_review_to_the_ci_gate(self) -> None:
        self.stages()
        self.clean_history()
        self.github.set_checks(HEAD, PASSED)

        report = self.resume(automatic_resume=True)

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual([], self.dispatched("rereview"))
        closing = self.closing()
        self.assertTrue(closing["review_reused"])
        self.assertEqual(gate.CI_PASSED, closing["final_ci_status"])

    def test_failed_same_head_review_receipt_does_not_seed_no_progress(self) -> None:
        self.stages()
        self.clean_history(status="FAILED")
        self.github.set_checks(HEAD, PASSED)

        report = self.parallel(continue_work=True,
                               published_change_request=lambda: "4")

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual(1, len(self.dispatched("review")))
        self.assertFalse(self.closing()["review_reused"])

    def test_automatic_rereview_resume_stops_on_a_completed_same_head_receipt(self) -> None:
        self.stages()
        self.clean_history(status="CHANGES_REQUESTED")

        report = self.resume(automatic_resume=True)

        self.assertEqual("no_progress", report.stop_reason)
        self.assertIn(HEAD, report.stopped_because)
        self.assertIn("duplicate rereview dispatch", report.stopped_because)
        self.assertEqual([], self.dispatched("rereview"))

    def test_rejected_receipt_without_a_journal_attempt_warns_and_dispatches_review(self) -> None:
        self.stages(rereview=[(AWAITING, {})])
        self.rejected_history()
        self.github.set_checks(HEAD, PASSED)

        report = self.resume()

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual(1, len(self.dispatched("rereview")))
        warning = "\n".join(text for _, text in report.notes)
        self.assertIn("warning: rejected receipt", warning)
        self.assertIn("comment_id=101", warning)
        self.assertIn("https://github.com/owner/api/pull/4#issuecomment-101", warning)
        self.assertIn("attempt_id=attempt-earlier", warning)

    def test_rejected_receipt_of_the_journaled_attempt_stops_with_diagnosis(self) -> None:
        self.rejected_history()
        session = mock.Mock()
        session.pull_number.return_value = "4"
        session.remote = self.github
        session.checks_provider.pull.return_value = gate.PullState("OPEN", HEAD, "main")
        session.repo_id = "owner/api"
        session.state.change_request_id = "4"
        session.api = rc
        session.trusted_authors = ("reviewer",)
        session.telemetry.path = "/tmp/journal.sqlite"
        session.task_id = "API-7"
        session.parallel = True
        session.report = rc.CycleReport(repo_id="owner/api", task_id="API-7")
        session.recorder.review_reused = False
        session.start_from = "rereview"
        session.automatic_resume = True
        session.stop.return_value = ("stopped", "diagnostic")
        with mock.patch.object(cycle_review_gate, "journal_events",
                               return_value=self.journal_attempt()):
            result, stopped = cycle_review_gate.ReviewGate.reusable_review(session)

        self.assertIsNone(result)
        self.assertEqual(("stopped", "diagnostic"), stopped)
        reason = session.stop.call_args.args[0]
        self.assertIn("rejected receipt", reason)
        self.assertIn("comment_id=101", reason)
        self.assertIn("https://github.com/owner/api/pull/4#issuecomment-101", reason)
        self.assertIn("attempt_id=attempt-earlier", reason)

    def test_explicit_review_resume_supersedes_a_rejected_journaled_receipt(self) -> None:
        self.stages(review=[(AWAITING, {})])
        self.rejected_history()
        self.github.set_checks(HEAD, PASSED)
        with mock.patch.object(cycle_review_gate, "journal_events",
                               return_value=self.journal_attempt()):
            report = self.resume(start_from="review")

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual(1, len(self.dispatched("review")))
        warning = "\n".join(text for _, text in report.notes)
        self.assertIn("warning: rejected receipt", warning)
        self.assertIn("comment_id=101", warning)
        self.assertIn("https://github.com/owner/api/pull/4#issuecomment-101", warning)
        self.assertIn("attempt_id=attempt-earlier", warning)

    def test_newer_clean_review_supersedes_an_older_rejected_receipt(self) -> None:
        self.stages()
        self.rejected_history(attempt="attempt-earlier")
        self.github.publish(published("review", AWAITING, HEAD, "attempt-later", 2))
        self.github.set_checks(HEAD, PASSED)
        with mock.patch.object(cycle_review_gate, "journal_events",
                               return_value=self.journal_attempt("attempt-later")):
            report = self.resume(automatic_resume=True)

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual([], self.dispatched("rereview"), report.explain())
        self.assertTrue(self.closing()["review_reused"])
        self.assertIn("warning: rejected receipt", "\n".join(text for _, text in report.notes))

    def test_automatic_resume_after_comment_only_resolution_runs_rereview(self) -> None:
        self.stages()
        self.clean_history(status="CHANGES_REQUESTED")
        self.github.publish(published("resolve", "RESOLVED", HEAD, "attempt-fix", 2))
        self.github.set_checks(HEAD, PASSED)

        report = self.resume(automatic_resume=True)

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual(1, len(self.dispatched("rereview")))
        self.assertFalse(self.closing()["review_reused"])

    def test_strict_runtime_resume_records_no_progress_for_a_completed_same_head_review(self) -> None:
        self.stages()
        self.clean_history(status="CHANGES_REQUESTED")

        report = self.parallel(ci_policy="strict", continue_work=True,
                               published_change_request=lambda: "4")

        self.assertEqual("no_progress", report.stop_reason)
        self.assertIn("duplicate review dispatch", report.stopped_because)
        self.assertEqual([], self.dispatched("review"))

    def capped(self, *, stop_reason: str = "verification_unverified", resume=True,
               before=lambda: None, **kw):
        """A cycle whose local verification stops it before the CI gate."""
        def barrier(session, *_args, **_kw):
            before()
            return session.stop("required local verification check is pending",
                                stop_reason=stop_reason,
                                local_cap=stop_reason != "verification_unverified")

        with mock.patch.object(cycle_plan.PlanRuntime, "verification_barrier",
                               autospec=True, side_effect=barrier):
            return self.resume(**kw) if resume else self.parallel(**kw)

    def reads(self) -> list[tuple]:
        return [event for event in self.github.log if event[0] == "ci_read"]

    def test_a_verification_cap_reads_the_reviewed_sha_once_and_stays_capped(self) -> None:
        for name, checks, status in (("passed", PASSED, gate.CI_PASSED),
                                     ("pending", PENDING, gate.CI_PENDING),
                                     ("failed", FAILED, gate.CI_FAILED)):
            with self.subTest(case=name):
                self.setUp()
                self.stages()
                self.clean_history()
                self.github.set_checks(HEAD, checks)

                report = self.capped()

                self.assertEqual("verification_unverified", report.stop_reason)
                self.assertFalse(report.approved)
                self.assertEqual(1, len(self.reads()))
                self.assertEqual([], self.clock.slept)
                self.assertEqual(status, report.gates["ci"]["status"])
                self.assertEqual(HEAD, report.gates["reviewed_head_sha"])
                self.assertEqual("not_verified", report.gates["local_verification"])
                self.assertEqual("not_ready", report.gates["readiness"])
                self.assertIn(f"gates:   ci={status} on {HEAD[:12]} · "
                              "local_verification=not_verified", report.explain())
                self.assertNotIn("final_ci_status", self.closing())

    def test_local_results_keep_their_own_outcome_beside_ci(self) -> None:
        """The real barrier: a local pass approves, anything else stays capped."""
        command = "python3 -m unittest discover -s tests"
        for result, status, reason in (("pass", rc.APPROVED_END, "approved"),
                                       ("fail", "HUMAN_INTERVENTION", "stage_not_completed"),
                                       ("unverified", "HUMAN_INTERVENTION",
                                        "verification_unverified")):
            with self.subTest(local=result):
                self.setUp()
                spec = replace(vp.configured_check(command, "codex", "cheap_coder"),
                               criteria=("AC-1",))
                tests = {"version": 2,
                         "conclusion": {"pass": "verified", "fail": "failed",
                                        "unverified": "not_verified"}[result],
                         "checks": [{**spec.to_dict(), "head_sha": HEAD, "result": result,
                                     "cause": "" if result == "pass" else "defect",
                                     "evidence": ([{"command": command, "exit_code": 0,
                                                    "executed": 3}] if result == "pass" else [])}]}
                self.stages(implement=[("IMPLEMENTED", {"tests": tests,
                                                        "change_request_id": "4"})])
                self.github.set_checks(HEAD, PASSED)

                report = self.parallel(allowed_test_command=command,
                                       work_item_provider="github",
                                       work_item_repository="owner/api")

                self.assertEqual((status, reason), (report.status, report.stop_reason),
                                 report.explain())
                self.assertEqual(1, len(self.reads()), report.explain())
                if result == "pass":
                    self.assertIsNone(report.gates)
                else:
                    # A failed check leaves nothing pending; the record still has both.
                    self.assertEqual(report.gates, report.decisions_record()["gates"])
                    self.assertEqual(gate.CI_PASSED, report.gates["ci"]["status"])
                    self.assertEqual(["configured-test"], report.gates["unresolved_checks"])
                    self.assertEqual("failed" if result == "fail" else "not_verified",
                                     report.gates["local_verification"])

    def test_an_in_cycle_clean_review_exposes_ci_under_the_verification_cap(self) -> None:
        self.stages()
        self.github.set_checks(HEAD, PASSED)

        report = self.capped(resume=False)

        self.assertEqual(["implement", "review"], [event[1] for event in self.dispatched()])
        self.assertEqual(gate.CI_PASSED, report.gates["ci"]["status"])
        self.assertEqual(1, len(self.reads()))
        (status,) = (self.store.path.parent / "status").glob("*.json")
        snapshot = json.loads(status.read_text())
        self.assertEqual(report.gates, snapshot["gates"])
        line = cycle_status.format_progress_line(snapshot)
        self.assertIn("CI CI_PASSED on " + HEAD[:12], line)
        self.assertIn("local verification not_verified", line)
        self.assertIn("not_ready", line)

    def test_a_failed_local_check_stays_the_cause_beside_the_ci_state(self) -> None:
        self.stages()
        self.clean_history()
        self.github.set_checks(HEAD, FAILED)

        report = self.capped(stop_reason="stage_not_completed")

        self.assertEqual("stage_not_completed", report.stop_reason)
        self.assertEqual("required local verification check is pending",
                         report.stopped_because)
        self.assertEqual(gate.CI_FAILED, report.gates["ci"]["status"])

    def test_a_head_that_moved_under_the_cap_is_explicit(self) -> None:
        self.stages()
        self.clean_history()
        self.github.set_checks(FIX, PASSED)

        report = self.capped(before=lambda: setattr(self.github, "head", FIX))

        self.assertEqual(gate.CI_HEAD_MOVED, report.gates["ci"]["status"])
        self.assertEqual(HEAD, report.gates["reviewed_head_sha"])
        self.assertIn(f"(head is now {FIX[:12]})", report.explain())
        self.assertEqual([], self.reads())

    def test_unavailable_ci_under_the_cap_is_explicit(self) -> None:
        self.stages()
        self.clean_history()

        def broken(repo, sha):
            raise gate.CheckReadError("gh api exited 1")

        self.github.checks = broken

        report = self.capped()

        self.assertEqual(gate.CI_UNREADABLE, report.gates["ci"]["status"])
        self.assertIn("gh api exited 1", report.gates["ci"]["reason"])
        self.assertFalse(report.approved)

    def test_a_cap_without_a_clean_review_or_runtime_gate_says_why_ci_was_not_read(self) -> None:
        cases = {
            "no clean review": (
                "CHANGES_REQUESTED", [(AWAITING, {"publish": False})], {},
                "not a clean review"),
            "strict": (AWAITING, [("APPROVED", {})], {"ci_policy": "strict"},
                       "strict CI policy"),
        }
        for name, (recorded, rereview, options, reason) in cases.items():
            with self.subTest(case=name):
                self.setUp()
                self.stages(rereview=rereview)
                self.clean_history(status=recorded)

                report = self.capped(**options)

                self.assertEqual("not_read", report.gates["ci"]["status"])
                self.assertIn(reason, report.gates["ci"]["reason"])
                self.assertEqual([], self.reads())

    def test_a_timeout_can_be_resumed_again(self) -> None:
        self.stages()
        self.clean_history()

        first = self.resume(ci_timeout=60)
        self.assertEqual("ci_timeout", first.stop_reason)
        self.github.set_checks(HEAD, PASSED)
        second = self.resume()

        self.assertEqual(rc.APPROVED_END, second.status)
        self.assertEqual([], self.dispatched())

    def test_anything_but_a_clean_review_of_the_current_head_is_reviewed(self) -> None:
        cases = {
            "head moved": lambda: (self.clean_history(), setattr(self.github, "head", FIX)),
            "later resolution": lambda: (self.clean_history(), self.github.publish(
                published("resolve", "RESOLVED", HEAD, "attempt-fix", 2))),
            "changes requested": lambda: self.clean_history(status="CHANGES_REQUESTED"),
            "malformed receipt": lambda: (self.clean_history(), self.github.publish(
                "<!-- code-cycle-stage {not json} -->")),
            "blocking finding": lambda: self.github.publish(published(
                "review", AWAITING, HEAD, "attempt-earlier", 1, findings=[FINDING])),
            "no receipt": lambda: None,
        }
        for name, prepare in cases.items():
            with self.subTest(case=name):
                self.setUp()
                self.stages(rereview=[(AWAITING, {})])
                prepare()
                self.github.set_checks(self.github.head, PASSED)

                report = self.resume()

                self.assertEqual(1, len(self.dispatched("rereview")))
                self.assertEqual(rc.APPROVED_END, report.status)
                self.assertFalse(self.closing()["review_reused"])

    def test_an_unreadable_awaiting_state_stops_with_its_reason(self) -> None:
        self.stages()
        self.clean_history()
        original = self.github.pull

        def broken(repo, number):
            raise gate.CheckReadError("gh api exited 1")

        self.github.pull = broken
        self.addCleanup(setattr, self.github, "pull", original)

        report = self.resume()

        self.assertEqual("BLOCKED", report.status)
        self.assertEqual("ci_unreadable", report.stop_reason)
        self.assertIn("gh api exited 1", report.stopped_because)
        self.assertEqual([], self.dispatched())

    def test_a_closed_change_request_is_not_resumed(self) -> None:
        self.stages()
        self.clean_history()
        self.github.state = "CLOSED"

        report = self.resume()

        self.assertEqual("BLOCKED", report.status)
        self.assertIn("is closed, not open", report.stopped_because)
        self.assertEqual([], self.dispatched())

    def test_an_explicit_initial_review_is_always_dispatched(self) -> None:
        self.stages()
        self.clean_history()
        self.github.set_checks(HEAD, PASSED)

        self.resume(start_from="review")

        self.assertEqual(1, len(self.dispatched("review")))


class ReviewRefusalTests(ParallelTestCase):
    """#577. Supply observed refusals independently of today's command table."""

    def run_review(self, status, command, *, role="rereview", policy="parallel", seed=None, **fields):
        commands = command if isinstance(command, list) else [command]
        class Reviewer(Stage):
            def dispatch(self, target, task, **kw):
                result = super().dispatch(target, task, **kw)
                return replace(result, artifacts={**result.artifacts, "command_refusals": [
                    {"tool": "Bash", "input": {"command": read}, "rule": "command_table"}
                    if isinstance(read, str) else read
                    for read in commands]})

        self.github = RuntimeReviewResumeTests.Remote(clock=self.clock)
        self.github.set_checks(HEAD, PASSED)
        if seed:
            run = contract.RunLine("CCR-" + "a" * 32, "reviewer",
                                   contract.ModelSpec("openai", "model", None), "high")
            _, body = contract.prepare_runtime_review(
                contract.ReviewRecord(), {"findings": [seed]},
                dict(schema=2, repo="owner/api", change_request_id="4", stage="review",
                     attempt_id="attempt-earlier", head_sha=HEAD, status="CHANGES_REQUESTED"), run)
            self.github.publish(body)
        self.stages()
        self.reviewer = Reviewer("claude", self.github, **{
            role: [(status, {"publish": False, "change_request_id": "4",
                            "tests": {"passed": True, "conclusion": "verified", "checks": [
                                {"id": "configured-test", "command": "python3 scripts/run_tests.py",
                                 "head_sha": HEAD, "result": "pass", "required": True,
                                 "evidence": {"exit_code": 0, "executed": 2916}}]},
                            **({"new_findings": []} if role == "rereview" else {}), **fields})]})
        broker = grants.ConsentBroker("owner/api", platform="linux",
                                      store=grants.ConsentStore(self.home / "consents.json"))
        return self.parallel(start_from=role, change_request_id="4", consent=broker, ci_policy=policy,
                             allowed_verify_commands=("python3 -m unittest",))

    def test_574_blocked_rereview_reaches_ci(self):
        command = "gh pr view 574 --json comments --jq '.comments[-1].url'"
        report = self.run_review("BLOCKED", command, checks={
            "head_sha": HEAD, "passed": 7, "pending": 0, "failed": 0})
        self.assertEqual(rc.APPROVED_END, report.status, report.explain())
        self.assertEqual(AWAITING, report.verdict)
        self.assertIn(("ci_read", HEAD, gate.SUCCESS), self.events())
        self.assertIn(command, report.explain())
        self.assertIn("Effective verdict " + AWAITING + " (inferred)", self.github.items[-1].body)
        self.assertEqual(AWAITING, contract.stage_evidence(self.github.items[-1].body)[0]["status"])
        self.assertFalse(report.permission_requests)
        self.assertFalse([item for item in cj.decisions(self.store.path, "owner/api", "API-7")
                          if item["component"] == "unattended_denial"])

    def test_optional_read_recovers_temporary_ids_before_publication(self):
        for role, key, local_id in (("review", "findings", "T1"),
                                    ("rereview", "new_findings", "REV_1")):
            with self.subTest(role=role):
                candidate = dict(FINDING, id=local_id, title="Missing test", path="app.py",
                                 description="Evidence", blocks_approval=False)
                report = self.run_review("BLOCKED", "pwd", role=role, **{key: [candidate]})
                self.assertEqual(AWAITING, report.verdict, report.explain())
                self.assertFalse(report.permission_requests)
                receipt, = contract.stage_evidence(self.github.items[-1].body)
                self.assertEqual(AWAITING, receipt["status"])
                self.assertEqual([dict(id="REV-001", status="open")], receipt["finding_outcomes"])

    def test_677_optional_read_recovers_new_id_that_repeats_a_verified_one(self):
        # A temporary ID is local to one response, so it may equal a prior ID.
        prior = dict(FINDING, id="T1", title="Leak", path="src/code.py", description="Evidence")
        verified = dict(prior, id="REV-001", status="resolved", reason="Fixed")
        new = dict(FINDING, id="REV-001", title="Missing test", path="app.py",
                   description="Evidence", blocks_approval=False)
        report = self.run_review("BLOCKED", "pwd", seed=prior,
                                 verified_findings=[verified], new_findings=[new])

        self.assertEqual(AWAITING, report.verdict, report.explain())
        receipt, = contract.stage_evidence(self.github.items[-1].body)
        self.assertEqual([("REV-001", "resolved"), ("REV-002", "open")],
                         sorted((item["id"], item["status"]) for item in receipt["finding_outcomes"]))

    def test_677_optional_read_cannot_recover_duplicates_within_one_list(self):
        prior = dict(FINDING, id="T1", title="Leak", path="src/code.py", description="Evidence")
        verified = dict(prior, id="REV-001", status="resolved", reason="Fixed")
        new = dict(FINDING, id="REV-001", title="Missing test", path="app.py", blocks_approval=False)
        for fields in ({"verified_findings": [verified, verified], "new_findings": []},
                       {"verified_findings": [verified],
                        "new_findings": [new, dict(new, title="Another")]}):
            with self.subTest(fields=fields):
                report = self.run_review("BLOCKED", "pwd", seed=prior, **fields)
                self.assertFalse(report.approved, report.explain())
                self.assertIn("reported BLOCKED", report.stopped_because)
                self.assertEqual(1, len(self.github.items))

    def test_optional_read_cannot_recover_invalid_candidates_or_temporary_verified_ids(self):
        candidate = dict(FINDING, id="T1", title="Missing test", path="app.py", blocks_approval=False)
        for fields in ({"new_findings": [dict(candidate, id=" ")]},
                       {"new_findings": [dict(candidate, path=None)]},
                       {"new_findings": [candidate, dict(candidate, title="Another")]},
                       {"verified_findings": [candidate]}):
            with self.subTest(fields=fields):
                report = self.run_review("BLOCKED", "pwd", **fields)
                self.assertFalse(report.approved, report.explain())
                self.assertIn("reported BLOCKED", report.stopped_because)
                self.assertFalse(self.github.items)
                self.assertFalse(self.rows("ci"))

    def test_608_failed_review_honours_explicit_approval(self):
        report = self.run_review("failed", "git grep 'receipt' docs", role="review",
                                 completed_status="APPROVED")
        self.assertEqual(rc.APPROVED_END, report.status, report.explain())
        self.assertEqual("APPROVED", report.verdict)
        self.assertIn("Reported failed. Effective verdict APPROVED (explicit)", self.github.items[-1].body)

    def test_strict_infers_approval_for_complete_review(self):
        report = self.run_review("FAILED", "git grep 'receipt' docs", role="review", policy="strict",
                                 checks={"head_sha": HEAD, "passed": 7, "pending": 0, "failed": 0})
        self.assertEqual(rc.APPROVED_END, report.status, report.explain())
        self.assertEqual("APPROVED", report.verdict)
        self.assertFalse(self.rows("ci"))

    def test_strict_requires_passing_ci_for_both_inferred_and_explicit_approval(self):
        passed = {"head_sha": HEAD, "passed": 6, "pending": 0, "failed": 0}
        for checks in (None, {**passed, "pending": 1}, {**passed, "failed": 1},
                       {**passed, "head_sha": OTHER}, {**passed, "passed": 0},
                       {**passed, "skipped": 1}, {**passed, "missing": 1},
                       {"head_sha": HEAD, "passed": 6, "failed": 0}):
            for claim in ({}, {"completed_status": "APPROVED"}):
                with self.subTest(checks=checks, claim=claim):
                    report = self.run_review("BLOCKED", "pwd", role="review", policy="strict",
                                             checks=checks, **claim)
                    self.assertFalse(report.approved)
                    self.assertFalse(self.github.items)
                    self.assertFalse(self.rows("ci"))

    def test_other_stops_and_empty_results_do_not_prove_completion(self):
        for fields in ({"reason": "unreadable diff"}, {"error": "missing history"},
                       {"summary": "review interrupted"}, {"blocking_reason": "diff unreadable"},
                       {"tests": {}},
                       {"tests": {"passed": True, "conclusion": "verified"}},
                       {"tests": {"passed": True, "conclusion": "verified", "checks": [
                           {"id": "configured-test", "result": "pass", "head_sha": OTHER,
                            "evidence": {"exit_code": 0}}]}},
                       {"tests": {"passed": True, "conclusion": "verified", "checks": [
                           {"id": "configured-test", "result": "pass", "head_sha": HEAD}]}}):
            with self.subTest(fields=fields):
                report = self.run_review("BLOCKED", "pwd", **fields)
                self.assertFalse(report.approved)
                self.assertFalse(self.github.items)
                self.assertFalse(self.rows("ci"))

    def test_completed_review_keeps_findings_after_refused_verify_variant(self):
        finding = {**FINDING, "title": "Missing test", "path": "app.py"}
        report = self.run_review("CHANGES_REQUESTED", "python3 -m unittest tests.test_ci_policy",
                                 role="review", findings=[finding])
        self.assertTrue(self.github.items, report.explain())
        self.assertIn("CHANGES_REQUESTED", self.github.items[0].body)
        self.assertIn("REV-001", self.github.items[0].body)
        self.assertFalse(report.permission_requests)

    def test_optional_native_read_and_inherited_mcp_reach_ci(self):
        events = [{"tool": "Read", "input": {"file_path": "docs/README.md"}},
                  {"tool": "mcp__docs__lookup", "input": {}}]
        report = self.run_review("BLOCKED", events)
        self.assertEqual(rc.APPROVED_END, report.status, report.explain())
        self.assertIn(("ci_read", HEAD, gate.SUCCESS), self.events())
        self.assertIn("Read docs/README.md", self.github.items[-1].body)
        self.assertIn("mcp__docs__lookup", self.github.items[-1].body)
        self.assertFalse(report.permission_requests)

    def test_completed_awaiting_review_keeps_ci_gate_after_refused_variant(self):
        report = self.run_review(AWAITING, "python3 -m unittest tests.test_ci_policy")
        self.assertEqual(rc.APPROVED_END, report.status, report.explain())
        self.assertIn(("ci_read", HEAD, gate.SUCCESS), self.events())
        self.assertFalse(report.permission_requests)

    def test_essential_native_read_still_stops(self):
        command = "Read docs/README.md"
        report = self.run_review("BLOCKED", {"tool": "Read", "input": {"file_path": "docs/README.md"}},
                                 permission_effects=[{"command": command, "essential": True}])
        self.assertEqual("permission_required", report.stop_reason, report.explain())
        self.assertIn(command, report.stopped_because)
        self.assertFalse(self.github.items)

    def test_executing_and_writing_commands_are_not_optional_reads(self):
        for command in ("env python3 scripts/run_tests.py", "env git push", "sort -o file",
                        "sort -rofile", "sort --output=file", "rg --pre cmd", "rg --pre=cmd",
                        "pwd; rtk proxy env git push"):
            with self.subTest(command=command):
                report = self.run_review("BLOCKED", command, role="review")
                self.assertFalse(report.approved)
                self.assertFalse(self.github.items)
                self.assertFalse(self.rows("ci"))

    def test_ambiguous_results_do_not_reach_ci(self):
        for fields in ({"completed_status": "CHANGES_REQUESTED"}, {"blocking_findings": ["REV-001"]},
                       {"verified_findings": [{"id": "REV-001", "status": "invalid"}]},
                       {"reviewed_head_sha": OTHER},
                       {"tests": {"conclusion": "not_verified"}}, {"questions": [{"id": "Q-001"}]}):
            with self.subTest(fields=fields):
                report = self.run_review("BLOCKED", "pwd", **fields)
                self.assertFalse(report.approved)
                self.assertFalse(self.rows("ci"))
                self.assertFalse(self.github.items)

    def test_574_required_read_still_stops(self):
        command = "git grep 'receipt' docs"
        report = self.run_review("BLOCKED", ["pwd", command], tests={"checks": [
            {"id": "docs-ac5", "required": True, "command": command, "result": "unverified"}]})
        self.assertEqual("permission_required", report.stop_reason, report.explain())
        self.assertIn(command, report.stopped_because)
        self.assertFalse(self.rows("ci"))
        self.assertFalse(self.github.items)


class RuntimeReviewResumeTests(ParallelTestCase):
    """Resume decisions with the runtime-owned publication path enabled."""

    class Remote(FakeGitHub):
        def publish_review(self, repo, number, body):
            self.publish(body)

    def setUp(self) -> None:
        super().setUp()
        self.github = self.Remote(clock=self.clock)
        # A dispatched stage stops without publishing, so the test observes
        # which stage was chosen without changing the prior review record.
        stop = ("BLOCKED", {"publish": False})
        self.stages(review=[stop], rereview=[stop], resolve=[stop])

    def seed_review(self, status: str) -> None:
        findings = []
        if status == "CHANGES_REQUESTED":
            findings = [{**FINDING, "title": "Leak", "path": "src/code.py",
                         "description": "Evidence"}]
        run = contract.RunLine("CCR-" + "a" * 32, "reviewer",
                               contract.ModelSpec("openai", "model", None), "high")
        _, body = contract.prepare_runtime_review(
            contract.ReviewRecord(), {"findings": findings},
            dict(schema=2, repo="owner/api", change_request_id="4", stage="review",
                 attempt_id="attempt-earlier", head_sha=HEAD, status=status), run)
        self.github.publish_review("owner/api", "4", body)

    def resume(self, start_from="review", **kwargs):
        return self.parallel(start_from=start_from, change_request_id="4", **kwargs)

    def test_explicit_review_reuses_clean_runtime_review_under_parallel(self):
        self.seed_review(AWAITING)
        self.github.set_checks(HEAD, PASSED)

        report = self.resume()

        self.assertEqual(rc.APPROVED_END, report.status, report.explain())
        self.assertEqual([], self.dispatched())
        self.assertTrue(self.closing()["review_reused"])
        self.assertEqual(1, len(self.github.items))

    def test_explicit_review_reuses_active_changes_requested(self):
        self.seed_review("CHANGES_REQUESTED")

        report = self.resume()

        self.assertEqual(["resolve"], [stage.role for stage in report.stages], report.explain())
        self.assertTrue(self.closing()["review_reused"])
        self.assertEqual(1, len(self.github.items))

    def test_runtime_continuation_does_not_reuse_active_changes_requested(self):
        self.seed_review("CHANGES_REQUESTED")

        report = self.parallel(continue_work=True, published_change_request=lambda: "4")

        self.assertEqual("no_progress", report.stop_reason, report.explain())
        self.assertEqual([], self.dispatched("resolve"))
        self.assertEqual([], self.dispatched("review"))
        self.assertFalse(self.closing()["review_reused"])

    def test_automatic_review_resume_keeps_no_progress_stop(self):
        self.seed_review("CHANGES_REQUESTED")

        report = self.resume(automatic_resume=True)

        self.assertEqual("no_progress", report.stop_reason, report.explain())
        self.assertEqual([], self.dispatched())
        self.assertFalse(self.closing()["review_reused"])

    def test_explicit_rereview_dispatches_when_changes_requested(self):
        self.seed_review("CHANGES_REQUESTED")

        report = self.resume(start_from="rereview")

        self.assertEqual(["rereview"], [stage.role for stage in report.stages], report.explain())
        self.assertFalse(self.closing()["review_reused"])

    def test_explicit_review_dispatches_when_head_moves(self):
        self.seed_review("CHANGES_REQUESTED")
        self.github.head = FIX

        report = self.resume()

        self.assertEqual(["review"], [stage.role for stage in report.stages], report.explain())
        self.assertFalse(self.closing()["review_reused"])

    def test_explicit_review_dispatches_after_rejected_receipt(self):
        self.seed_review(AWAITING)
        self.github.publish(receipt("review", "attempt-rejected", AWAITING, HEAD).replace(
            '"finding_outcomes": []', '"plan_revision": 5, "finding_outcomes": []'))

        report = self.resume()

        self.assertEqual(["review"], [stage.role for stage in report.stages], report.explain())
        self.assertFalse(self.closing()["review_reused"])
        self.assertIn("warning: rejected receipt", report.explain())


class PollingOwnershipTests(ParallelTestCase):
    """One deterministic wait owns the checks; no stage and no model polls."""

    def test_no_stage_runs_while_the_gate_waits_and_it_waits_once(self) -> None:
        self.stages()
        self.github.set_checks(HEAD, PENDING, PENDING, PENDING, PASSED)
        dispatches_during_wait = []
        self.clock.on_sleep = lambda now: dispatches_during_wait.append(
            len(self.dispatched()))

        self.parallel()

        self.assertEqual([2, 2, 2], dispatches_during_wait)
        self.assertEqual([30, 30, 30], self.clock.slept)
        self.assertEqual(1, len([row for row in self.rows("ci")
                                 if row["payload"]["ci_mode"] == "wait"]))
        for prompt in (*self.implementer.prompts["implement"],
                       *self.reviewer.prompts["review"]):
            self.assertIn("Do not wait for", prompt)

    def test_the_wait_is_shown_in_the_status_and_the_report(self) -> None:
        self.stages()
        self.github.set_checks(HEAD, PENDING, PASSED)
        states = []

        def observe(now):
            status = next((self.store.path.parent / "status").glob("*.json"))
            states.append(json.loads(status.read_text()).get("ci", {}).get("state"))

        self.clock.on_sleep = observe

        report = self.parallel()

        self.assertEqual(["waiting"], states)
        self.assertIn(f"ci       {gate.CI_PASSED} on {HEAD[:12]} after 2 reads", report.explain())


class BenchmarkTests(ParallelTestCase):
    """A repeatable measurement of what `parallel` removes, against `strict`.

    The fake CI takes `CI` seconds, a review takes `REVIEW`; a strict stage
    honours its contract and waits for its own head's checks. Simulated time,
    so the comparison is deterministic.
    """

    CI, REVIEW = 240, 180

    def measure(self, policy: str) -> dict:
        self.setUp()
        self.github.finish_at(HEAD, self.CI)
        implementer = Stage("codex", self.github, self.clock, wait_for_ci=policy == "strict")
        reviewer = Stage("claude", self.github, self.clock, duration=self.REVIEW,
                         review=[("APPROVED" if policy == "strict" else AWAITING, {})])
        report = self.parallel(implementer=implementer, reviewer=reviewer, ci_policy=policy)
        self.assertEqual(rc.APPROVED_END, report.status)
        dispatch = {entry[1]: entry[3] for entry in self.github.log if entry[0] == "dispatch"}
        in_stage_polls = sum(1 for entry in self.github.log if entry[0] == "ci_read") - sum(
            row["payload"]["ci_polls"] for row in self.rows("ci"))
        return {
            "implementation_to_review": dispatch["review"] - dispatch["implement"],
            "idle_ci_wait": self.closing().get("ci_wait_ms", 0) / 1000,
            "model_polls": in_stage_polls,
            "redundant_reviews": self.closing()["redundant_reviews"],
            "wall": self.clock.now,
        }

    def test_parallel_removes_the_ci_wait_before_review_and_the_model_polling(self) -> None:
        strict, parallel = self.measure("strict"), self.measure("parallel")

        self.assertEqual(self.CI, strict["implementation_to_review"])
        self.assertEqual(0, parallel["implementation_to_review"])
        self.assertEqual(self.CI // 30, strict["model_polls"])
        self.assertEqual(0, parallel["model_polls"])
        # The review already used most of the CI time; only the rest is waited.
        self.assertEqual(self.CI - self.REVIEW, parallel["idle_ci_wait"])
        self.assertEqual((0, 0), (strict["redundant_reviews"], parallel["redundant_reviews"]))
        self.assertLess(parallel["wall"], strict["wall"])


class ConfigurationTests(unittest.TestCase):
    def write(self, text: str) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / ".code-cycle.yml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_the_policy_and_timeout_are_read_and_the_command_line_wins(self) -> None:
        config = rc.load_config(self.write(
            "code_cycle:\n  ci:\n    policy: parallel\n    timeout: 120\n"))

        self.assertEqual("parallel", rc.ci_policy_of(config))
        self.assertEqual("strict", rc.ci_policy_of(config, "strict"))
        self.assertEqual(120, rc.ci_timeout_of(config))
        self.assertEqual(30, rc.ci_timeout_of(config, 30))
        self.assertEqual(("strict", gate.DEFAULT_TIMEOUT),
                         (rc.ci_policy_of({}), rc.ci_timeout_of({})))

    def test_required_checks_accept_names_and_optional_app_ids(self) -> None:
        config = rc.load_config(self.write(
            "code_cycle:\n  ci:\n    required_checks:\n"
            "      - build\n      - name: lint\n        app: 15368\n"))

        self.assertEqual((gate.RequiredCheck("build"), gate.RequiredCheck("lint", 15368)),
                         rc.ci_required_checks_of(config))

    def test_required_checks_reject_malformed_declarations(self) -> None:
        for value in ("build", "- 12", "- name: ''", "- name: build\n  app: true",
                      "- name: build\n  unknown: value"):
            with self.subTest(value=value):
                with self.assertRaises(rc.CycleDriverError):
                    rc.load_config(self.write("code_cycle:\n  ci:\n    required_checks:\n"
                                              f"      {value.replace(chr(10), chr(10) + '      ')}\n"))

    def test_a_ci_block_nobody_declared_is_refused_by_name(self) -> None:
        for text, fragment in (
                ("code_cycle:\n  ci:\n    polcy: parallel\n", "unknown key under code_cycle.ci"),
                ("code_cycle:\n  ci:\n    policy: eager\n", "code_cycle.ci.policy must be one of"),
                ("code_cycle:\n  ci:\n    timeout: 0\n", "code_cycle.ci.timeout"),
                ("code_cycle:\n  ci:\n    timeout: soon\n", "code_cycle.ci.timeout"),
                ("code_cycle:\n  ci: parallel\n", "code_cycle.ci must be a mapping")):
            with self.subTest(text=text):
                with self.assertRaises(rc.CycleDriverError) as raised:
                    rc.load_config(self.write(text))
                self.assertIn(fragment, str(raised.exception))

    def test_main_passes_the_effective_policy_to_the_cycle(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / ".code-cycle.yml").write_text(
            "code_cycle:\n  code_host: github\n  ci:\n    policy: parallel\n"
            "    timeout: 600\n    required_checks:\n      - build\n"
            "      - name: lint\n        app: 15368\n", encoding="utf-8")
        cases = (([], ("parallel", 600, "code_cycle.ci.policy in .code-cycle.yml")),
                 (["--ci-policy", "strict", "--ci-timeout", "60"],
                  ("strict", 60, "--ci-policy")))
        for extra, expected in cases:
            with self.subTest(extra=extra):
                report = rc.CycleReport("owner/api", "API-7", status=rc.APPROVED_END)
                with mock.patch.object(rc, "run_cycle", return_value=report) as run, \
                        mock.patch.object(rc, "select_workspace",
                                          return_value=(str(root), None)), \
                        mock.patch.object(rc, "save_decisions"), \
                        contextlib.redirect_stdout(io.StringIO()):
                    code = rc.main(["--task", "API-7", "--repo", "owner/api", "--cwd",
                                    str(root), "--database", str(root / "t.sqlite"),
                                    "--workspace", "current", *extra])
                self.assertEqual(0, code)
                kwargs = run.call_args.kwargs
                self.assertEqual(expected, (kwargs["ci_policy"], kwargs["ci_timeout"],
                                            kwargs["ci_policy_source"]))
                self.assertEqual((gate.RequiredCheck("build"), gate.RequiredCheck("lint", 15368)),
                                 kwargs["ci_required_checks"])

    def test_cli_parallel_overrides_strict_configuration_and_absence_uses_default(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / ".code-cycle.yml").write_text(
            "code_cycle:\n  code_host: github\n  ci:\n    policy: strict\n",
            encoding="utf-8")
        report = rc.CycleReport("owner/api", "API-7", status=rc.APPROVED_END)
        with mock.patch.object(rc, "run_cycle", return_value=report) as run, \
                mock.patch.object(rc, "select_workspace", return_value=(str(root), None)), \
                mock.patch.object(rc, "save_decisions"), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, rc.main(["--task", "API-7", "--repo", "owner/api", "--cwd",
                                         str(root), "--database", str(root / "t.sqlite"),
                                         "--workspace", "current", "--ci-policy", "parallel"]))
        self.assertEqual(("parallel", "--ci-policy"),
                         (run.call_args.kwargs["ci_policy"],
                          run.call_args.kwargs["ci_policy_source"]))

        (root / ".code-cycle.yml").write_text("code_cycle:\n  code_host: github\n", encoding="utf-8")
        with mock.patch.object(rc, "run_cycle", return_value=report) as run, \
                mock.patch.object(rc, "select_workspace", return_value=(str(root), None)), \
                mock.patch.object(rc, "save_decisions"), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, rc.main(["--task", "API-7", "--repo", "owner/api", "--cwd",
                                         str(root), "--database", str(root / "default.sqlite"),
                                         "--workspace", "current"]))
        self.assertEqual(("strict", "built-in default"),
                         (run.call_args.kwargs["ci_policy"],
                          run.call_args.kwargs["ci_policy_source"]))

    def test_main_refuses_parallel_on_another_code_host(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / ".code-cycle.yml").write_text("code_cycle:\n  code_host: bitbucket\n",
                                              encoding="utf-8")
        with mock.patch.object(rc, "run_cycle") as run, \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit):
                rc.main(["--task", "API-7", "--repo", "owner/api", "--cwd", str(root),
                         "--ci-policy", "parallel"])
        run.assert_not_called()
        self.assertIn("parallel CI policy reads GitHub checks", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
