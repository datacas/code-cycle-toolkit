"""Which layer refused a Claude stage's command, and completed work survives it (#550).

The reported refusals came from the toolkit's stage hook. Claude also lists a
hook's `deny` in its `permission_denials`, so each was recorded a second time as
`claude_permission`, without the hook's rule, operation or intent. That second
record kept a finished implementation `BLOCKED`.
"""
from __future__ import annotations

import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import command_permissions as cp
import executors as ex
import grants
import router
import run_cycle as rc
import stage_permissions as sp
from test_command_permissions import SHA, published
from test_run_cycle import RunCycleTestCase, Talker, block

#: The refusals reported from the #486 cycle (PR #549) and the #503 cycle
#: (PR #554), with the repository and the change request made generic.
REPORTED_486 = (
    'git grep -n "def require_security" -- scripts',
    'git grep -n -F "prefix=\\"diff-" -- scripts',
    'git grep -n -e tool-results -e "tasks/" -e "def test" -- tests/test_read_parity.py',
    "git diff --output=$TMPDIR/wip.diff",
    "gh pr view 549 --repo owner/repo --json headRefOid,statusCheckRollup,body --jq '.headRefOid'",
    'grep -n "def \\(stage\\|require_security\\|complete\\|mark\\)" scripts/plan_service.py',
    'grep -rn "exactly one attributable" scripts/stage_evidence.py',
    'git grep -n "def receipt_problem" -- scripts',
    'gh pr view 549 --repo owner/repo --json comments --jq ".comments[-1].url"',
)
REPORTED_503 = (
    "git grep -n -A3 receipt -- scripts",
    "git grep -n -B2 receipt -- scripts",
    "git grep -n -o receipt -- scripts",
    'git grep -n -i -E "receipt|attempt" -- scripts',
    'grep -n "import yaml" tests/test_cycle.py',
    "git ls-files scripts | head -200; wc -l scripts/cycle.py",
    "git --version",
    "printenv CODE_CYCLE_STAGE_ROLE",
    "gh pr view 549 --json headRefOid,body --jq .headRefOid",
)
#: The stage's own publication, before the cycle records its change request.
OWN_PUBLICATION = (
    "gh pr edit 549 --repo owner/repo --body-file $TMPDIR/report.md",
    "gh pr comment 549 --body-file $TMPDIR/pr-comment.md",
)
#: #524: these stay free of consent; everything else above keeps asking.
CONSENT_FREE = frozenset({
    "git grep -n -A3 receipt -- scripts", "git grep -n -B2 receipt -- scripts",
    "git grep -n -o receipt -- scripts",
    "gh pr view 549 --json headRefOid,body --jq .headRefOid",
})


def claude_admits(command: str, patterns: list[str]) -> bool:
    """Whether an `--allowedTools` entry admits every segment of `command`.

    A model of Claude Code's rule matching: `Bash(prefix:*)` by word prefix and
    `Bash(glob)` by pattern, each pipeline or list segment on its own. The
    native run in docs/native-parity-runs.md checks Claude Code itself.
    """
    lexer = shlex.shlex(command, posix=True, punctuation_chars="|;&")
    lexer.whitespace_split = True
    segments, current = [], []
    for token in lexer:
        if token in {"|", ";", "&&", "||"}:
            segments.append(current)
            current = []
        else:
            current.append(token)
    segments.append(current)
    texts = [part.strip() for part in command.replace("&&", ";").replace("||", ";")
             .replace("|", ";").split(";")]
    for words, text in zip(segments, texts):
        admitted = False
        for pattern in patterns:
            if not (pattern.startswith("Bash(") and pattern.endswith(")")):
                continue
            body = pattern[len("Bash("):-1]
            if body.endswith(":*"):
                prefix = body[:-2].split()
                admitted = words[:len(prefix)] == prefix
            else:
                admitted = fnmatchcase(text, body)
            if admitted:
                break
        if not admitted:
            return False
    return True


class StageFixture(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="code-cycle-tmp-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.cwd = self.root / "checkout"
        self.cwd.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "fix/550-claude"], cwd=self.cwd, check=True)
        self.tmpdir = self.root / "dispatch"
        self.tmpdir.mkdir()

    def policy(self, role="implement", **changes):
        return replace(sp.StagePolicy(role, repo="owner/repo", work_item_id="486",
                                      base_branch="main", tmpdir=str(self.tmpdir)), **changes)

    def broker(self):
        return grants.ConsentBroker("owner/repo", platform="linux",
                                    store=grants.ConsentStore(self.root / "consents.json"))

    def hook_reason(self, policy, command):
        """What the stage hook says to Claude about `command`, or None when allowed."""
        path = self.root / "policy.json"
        path.write_text(policy.to_json())
        output = io.StringIO()
        sp.hook_main([str(path)], io.StringIO(json.dumps({
            "tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.cwd)})), output)
        if not output.getvalue():
            return None
        return json.loads(output.getvalue())["hookSpecificOutput"]["permissionDecisionReason"]


def stream(*events) -> str:
    return "\n".join(json.dumps(event) for event in events)


def tool_call(identifier, name, tool_input):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": identifier, "name": name, "input": tool_input}]}}


def tool_error(identifier, text):
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": identifier, "is_error": True, "content": text}]}}


def denied(identifier, name, tool_input):
    return {"tool_name": name, "tool_use_id": identifier, "tool_input": tool_input}


@unittest.skipIf(os.name == "nt", "POSIX command forms")
class ReportedCommandTests(StageFixture):
    """AC-1/AC-4: each reported command runs or asks; none is refused silently."""

    def test_each_reported_command_runs_or_asks_and_claude_admits_it_once_decided(self):
        for role in ("implement", "review"):
            commands = REPORTED_486 + REPORTED_503 + (OWN_PUBLICATION if role == "implement" else ())
            policy = self.policy(role, change_request_id="549")
            for command in commands:
                with self.subTest(role=role, command=command):
                    decision = sp.check(command, policy, cwd=str(self.cwd))
                    current = policy
                    if not decision.allowed:
                        broker = self.broker()
                        request = cp.refused_operation([command], policy, broker, "claude", str(self.cwd))
                        self.assertIsNotNone(request, decision.reason)  # asked, never silent
                        assert request is not None
                        grant = broker.operations[request["resource"]]
                        broker.apply_answer(grant, grant.scopes[0], "cycle")
                        current = replace(policy, command_permissions=tuple(
                            broker.command_entries("claude", role)))
                        self.assertTrue(sp.check(command, current, cwd=str(self.cwd)).allowed)
                    # What the hook lets through, Claude's own layer must not refuse.
                    self.assertTrue(claude_admits(command, sp.allowed_tool_patterns(current)),
                                    sp.allowed_tool_patterns(current))

    def test_524_consent_boundaries_are_kept(self):
        policy = self.policy(change_request_id="549")
        for command in REPORTED_486 + REPORTED_503:
            with self.subTest(command=command):
                self.assertEqual(command in CONSENT_FREE,
                                 sp.check(command, policy, cwd=str(self.cwd)).allowed)

    def test_the_refusals_come_from_the_toolkit_hook(self):
        policy = self.policy(change_request_id="549")
        for command in sorted(set(REPORTED_486 + REPORTED_503) - CONSENT_FREE):
            with self.subTest(command=command):
                reason = self.hook_reason(policy, command)
                assert reason is not None
                self.assertIn("[layer=toolkit_hook]", reason)
                self.assertIn("COMMAND_PERMISSION_ID=", reason)


@unittest.skipIf(os.name == "nt", "POSIX command forms")
class OwnChangeRequestTests(StageFixture):
    """The stage may name its own branch's pull request before the cycle records it."""

    def lookup(self, value):
        return mock.patch.object(sp, "GITHUB_FIELD", lambda path, jq, **_: (
            value if path == "repos/owner/repo/pulls/549" else None))

    def test_the_branch_pull_request_can_be_named(self):
        policy = self.policy()
        with self.lookup("open owner/repo fix/550-claude"):
            for command in OWN_PUBLICATION:
                with self.subTest(command=command):
                    self.assertTrue(sp.check(command, policy, cwd=str(self.cwd)).allowed)

    def test_any_doubt_keeps_the_refusal(self):
        policy = self.policy()
        for value in ("closed owner/repo fix/550-claude", "open fork/repo fix/550-claude",
                      "open owner/repo main", "open owner/repo", None):
            with self.subTest(value=value), self.lookup(value):
                for command in OWN_PUBLICATION + ("gh pr edit 550 --body-file $TMPDIR/report.md",):
                    decision = sp.check(command, policy, cwd=str(self.cwd))
                    self.assertFalse(decision.allowed)
                    self.assertIn("current branch's change request", decision.reason)

    def test_the_runtime_branch_wins_over_the_call_directory(self):
        with self.lookup("open owner/repo fix/550-claude"):
            for field in ("head_ref", "checkout_branch"):
                with self.subTest(field=field):
                    other = self.policy(**{field: "task-other"})
                    self.assertFalse(sp.check(OWN_PUBLICATION[0], other, cwd=str(self.cwd)).allowed)
                    same = self.policy(**{field: "fix/550-claude"})
                    self.assertTrue(sp.check(OWN_PUBLICATION[0], same, cwd=str(self.root)).allowed)

    def test_a_checkout_without_a_branch_keeps_the_refusal(self):
        detached = self.root / "plain"
        detached.mkdir()
        with self.lookup("open owner/repo fix/550-claude"):
            self.assertFalse(sp.check(OWN_PUBLICATION[0], self.policy(), cwd=str(detached)).allowed)

    def test_a_recorded_change_request_is_still_exact(self):
        policy = self.policy(change_request_id="548")
        with self.lookup("open owner/repo fix/550-claude"):
            self.assertFalse(sp.check(OWN_PUBLICATION[0], policy, cwd=str(self.cwd)).allowed)
        self.assertTrue(sp.check("gh pr edit --body-file $TMPDIR/report.md", self.policy(),
                                 cwd=str(self.cwd)).allowed)


@unittest.skipIf(os.name == "nt", "POSIX command forms")
class AttributionTests(StageFixture):
    """AC-3: the layer that refused is the layer recorded, once."""

    def test_a_hook_denial_is_not_recorded_again_as_claude_permission(self):
        command = 'git grep -n "def require_security" -- scripts'
        reason = self.hook_reason(self.policy(), command)
        artifacts = ex.ClaudeAdapter().extra_artifacts(stream(
            tool_call("t1", "Bash", {"command": command}), tool_error("t1", reason),
            {"type": "result", "permission_denials": [denied("t1", "Bash", {"command": command})]}))
        self.assertEqual([command], artifacts["permission_denials"])
        self.assertNotIn("claude_permission_denials", artifacts)
        records = cp.denial_records(artifacts["command_refusals"], self.policy(), "claude", str(self.cwd))
        self.assertEqual(["toolkit_hook"], [record["layer"] for record in records])
        self.assertEqual("command_table", records[0]["rule"])

    def test_a_refusal_without_a_hook_answer_stays_claude_permission(self):
        command = "git status"
        artifacts = ex.ClaudeAdapter().extra_artifacts(stream(
            tool_call("t1", "Bash", {"command": command}),
            tool_error("t1", "Claude requested permissions to use Bash, but you haven't granted it yet."),
            {"type": "result", "permission_denials": [denied("t1", "Bash", {"command": command})]}))
        self.assertEqual(["t1"], [item["tool_use_id"] for item in artifacts["claude_permission_denials"]])
        records = cp.denial_records(artifacts["command_refusals"], self.policy(), "claude", str(self.cwd))
        self.assertEqual(["claude_permission"], [record["layer"] for record in records])

    def test_an_inherited_mcp_refusal_is_a_host_limit_and_never_a_question(self):
        tool, data = "mcp__serena__find_symbol", {"name_path_pattern": "require_security"}
        artifacts = ex.ClaudeAdapter().extra_artifacts(stream(
            tool_call("t1", tool, data),
            {"type": "result", "permission_denials": [denied("t1", tool, data)]}))
        self.assertEqual([tool], [item["tool"] for item in artifacts["claude_permission_denials"]])
        refusals = artifacts["command_refusals"]
        self.assertIsNone(cp.refused_operation(refusals, self.policy(), self.broker(), "claude",
                                               str(self.cwd)))
        records = cp.classify_denials(
            cp.denial_records(refusals, self.policy(), "claude", str(self.cwd)), {})
        self.assertEqual([("claude_permission", cp.AUXILIARY_DENIAL)],
                         [(record["layer"], record["class"]) for record in records])


class StreamingClaude(Talker):
    """A Claude implementer whose refusals pass through the real hook and parser."""

    def __init__(self, fixture, calls, status="BLOCKED", review=None):
        super().__init__("claude")
        self.fixture, self.calls, self.status = fixture, calls, status
        #: `(calls, status)` for the review stage; only inherited tools here.
        self.review = review

    def dispatch(self, target, task, **kwargs):
        self.dispatched.append(task)
        policy = kwargs.get("command_policy")
        if policy is not None and policy.role == "review" and self.review is not None:
            calls, status = self.review
            events = [tool_call(f"r{index}", tool, data) for index, (tool, data) in enumerate(calls)]
            events.append({"type": "result", "permission_denials": [
                denied(f"r{index}", tool, data) for index, (tool, data) in enumerate(calls)]})
            return ex.DispatchResult(ex.DispatchOutcome.SUCCEEDED, "claude", target,
                start_state="started", process_exited=True,
                agent_output=block(status, head_sha=SHA, security_audit_ran=True),
                artifacts=ex.ClaudeAdapter().extra_artifacts(stream(*events)))
        if policy is None or policy.role != "implement":
            return ex.DispatchResult(ex.DispatchOutcome.SUCCEEDED, "claude", target,
                start_state="started", process_exited=True, agent_output=block("APPROVED"))
        # The fixture cycle has no GitHub command table, so the hook answers
        # with the implement stage's table for this repository.
        policy = self.fixture.policy(repo="owner/api", work_item_id="435")
        events, denials = [], []
        for index, (tool, data) in enumerate(self.calls):
            identifier = f"t{index}"
            events.append(tool_call(identifier, tool, data))
            if tool == "Bash":
                reason = self.fixture.hook_reason(policy, data["command"])
                self.fixture.assertIsNotNone(reason, data["command"])
                events.append(tool_error(identifier, reason))
            denials.append(denied(identifier, tool, data))
        events.append({"type": "result", "permission_denials": denials})
        spoken = block(self.status, head_sha=SHA, change_request_id="442",
                       work_units=[{"id": "WU-1", "commit_sha": SHA, "rollback": "independent"}],
                       tests={"ran": True, "passed": True, "checks": []})
        return ex.DispatchResult(ex.DispatchOutcome.SUCCEEDED, "claude", target,
            start_state="started", process_exited=True, agent_output=spoken,
            artifacts=ex.ClaudeAdapter().extra_artifacts(stream(*events)))


class ClaudeCycle(RunCycleTestCase):
    """A whole cycle whose Claude stages stream refusals through the real parser."""

    def setUp(self):
        super().setUp()
        self.fixture = StageFixture()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def cycle(self, calls, status="BLOCKED", review=None, observer=published):
        claude = StreamingClaude(self.fixture, calls, status, review)
        broker = grants.ConsentBroker("owner/api", platform="linux",
                                      store=grants.ConsentStore(self.home / "consents.json"))
        profiles = router.load_profiles({"code_cycle": {"profiles": {
            "deep_coder": {"primary": "claude:anthropic/claude-opus-5-5 high"},
            "reviewer": {"primary": "claude:anthropic/claude-sonnet-5 high"}}}})
        report = rc.run_cycle("owner/api", "435", router.TaskSignals(), self.store,
            registry=ex.Registry([claude]), availability={"claude": ex.Availability.READY},
            profiles=profiles, issue_review="off", consent=broker,
            publication_observer=lambda *_: observer(), trusted_authors=("reviewer",))
        return report, claude

    def journal(self, component):
        from cycle_journal import events
        return [row for row in events(self.store.path, "owner/api") if row["component"] == component]


@unittest.skipIf(os.name == "nt", "POSIX command forms")
class CompletedStageTests(ClaudeCycle):
    """AC-2: an optional refusal never turns a published implementation into BLOCKED."""

    def assert_completed(self, report, claude):
        self.assertEqual(rc.APPROVED_END, report.status, report.stopped_because)
        self.assertEqual("IMPLEMENTED", report.stage_details[0].status)
        self.assertEqual(2, len(claude.dispatched))  # implement, then review: no retry
        self.assertFalse(report.permission_requests)

    def test_a_published_stage_after_a_refused_optional_command_is_implemented(self):
        body = self.fixture.tmpdir / "report.md"
        body.write_text("Closes #435\n")
        report, claude = self.cycle([
            ("Bash", {"command": 'git grep -n "def require_security" -- scripts'}),
            ("Bash", {"command": "gh pr edit 442 --repo owner/api --body-file $TMPDIR/report.md"})])
        self.assert_completed(report, claude)
        self.assertEqual(["reconciled"], [row["status"] for row in self.journal("reconciliation")])
        self.assertFalse(self.journal("claude_permission"))  # the hook refused, not Claude
        classified = self.journal("denial_classification")
        self.assertEqual({"toolkit_hook"}, {row["correlation"]["layer"] for row in classified})
        self.assertEqual(2, len(classified))

    def test_a_published_stage_after_a_refused_inherited_mcp_tool_is_implemented(self):
        report, claude = self.cycle([("mcp__serena__find_symbol", {"name_path_pattern": "x"})])
        self.assert_completed(report, claude)
        self.assertEqual(["reconciled"], [row["status"] for row in self.journal("reconciliation")])
        refused = self.journal("claude_permission")
        self.assertEqual(["mcp__serena__find_symbol"], [row["command"] for row in refused])

    def test_a_stage_that_reports_implemented_stays_implemented(self):
        report, claude = self.cycle([
            ("Bash", {"command": "printenv CODE_CYCLE_STAGE_ROLE"}),
            ("mcp__serena__find_symbol", {"name_path_pattern": "x"})], status="IMPLEMENTED")
        self.assert_completed(report, claude)


@unittest.skipIf(os.name == "nt", "POSIX command forms")
class UnattendedHostLimitTests(ClaudeCycle):
    """REV-001: with no one to ask, an inherited MCP denial raises no consent question.

    The toolkit cannot grant an inherited MCP tool (#486), so an allow/deny
    question about one could never be answered usefully. The refusal is still
    journaled as `claude_permission` and classified as a host limit.
    """

    MCP = ("mcp__serena__find_symbol", {"name_path_pattern": "x"})

    def unattended(self):
        return [row["command"] for row in self.journal("unattended_denial")]

    def test_an_unreconciled_blocked_stage_asks_only_about_its_grantable_refusal(self):
        command = 'git grep -n "def require_security" -- scripts'
        self.cycle([("Bash", {"command": command}), self.MCP], observer=lambda: None)
        self.assertEqual([command], self.unattended())
        refused = self.journal("claude_permission")
        self.assertEqual(["mcp__serena__find_symbol"], [row["command"] for row in refused])
        classified = {row["command"]: row["status"] for row in self.journal("denial_classification")}
        self.assertEqual(cp.AUXILIARY_DENIAL, classified["mcp__serena__find_symbol"])

    def test_a_review_awaiting_ci_asks_nothing_about_an_mcp_refusal(self):
        self.cycle([], status="IMPLEMENTED", review=([self.MCP], "REVIEW_PASSED_AWAITING_CI"))
        self.assertEqual([], self.unattended())
        refused = self.journal("claude_permission")
        self.assertEqual(["mcp__serena__find_symbol"], [row["command"] for row in refused])
        self.assertEqual(["review"], [row["role"] for row in self.journal("denial_classification")])


if __name__ == "__main__":
    unittest.main()
