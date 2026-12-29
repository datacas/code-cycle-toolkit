"""Required verification decisions use journal state, never plan policy."""
import json
import hashlib
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from cycle_plan import PlanRuntime
from cycle_journal import Journal, events
from cycle_history import CycleHistoryStore, plan_projection, restore_plan, plan_digest
from execution_profiles import ExecutionSettings, PlanSignals, build_plan, resolve_execution
from verification_plan import Check, CheckResult, Criteria, VerificationPlan, normalize_tests
import cycle_status
import telemetry
import stats


class VerificationDecisionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "journal.sqlite"
        self.head = "a" * 40
        self.check = Check("required", "python3 -m unittest", "codex", "deep_coder", "project", True, ("AC-1",))
        self.plan = VerificationPlan(Criteria("github", "b" * 64, "evaluable", ("works",)), (self.check,))
        self.plan = self.plan.record(CheckResult(self.check.id, self.head, "unverified", cause="environment"))

    def session(self, plan=None, timeout=600, answers=None):
        runtime = PlanRuntime()
        runtime.api = SimpleNamespace(_git_line=Mock(return_value=self.head),
                                      subprocess=SimpleNamespace(SubprocessError=Exception))
        runtime.state = SimpleNamespace(verification_plan=plan or self.plan)
        runtime.execution_plan = replace(build_plan(resolve_execution(ExecutionSettings(), ExecutionSettings()),
            repository="owner/repo", work_item="414", signals=PlanSignals()), verification=runtime.state.verification_plan)
        runtime.telemetry = SimpleNamespace(path=self.path)
        runtime.repo_id, runtime.task_id = "owner/repo", "414"
        runtime.timeout = timeout
        runtime.user_tool_choices = None
        runtime.consent_scopes = None
        runtime.verification_answers = answers or {}
        runtime.verification_resume = False
        runtime.verification_retry = False
        runtime.authorized_bindings = lambda: (self.check.command,)
        runtime.report = SimpleNamespace(pending_verification=[], verification_questions=[], verdict="APPROVED")
        runtime.journal = Journal(self.path, "owner/repo", "414", "cycle-test")
        runtime.stop = Mock(return_value="stopped")
        return runtime

    def test_two_resumes_do_not_repeat_question_or_dispatch(self):
        for _ in range(3):
            session = self.session()
            self.assertEqual(session.verification_decision(self.head), "stopped")
            session.verification_resume = True
            session.verification_barrier = lambda: session.verification_decision(self.head)
            self.assertEqual(session.verify_pending(), "stopped")
        asked = events(self.path, "owner/repo", task_id="414", kinds=("decision_asked",))
        self.assertEqual(len(asked), 1)

    def test_all_pending_keys_in_one_stop_and_partial_resume(self):
        plan = self.plan
        for index in range(6):
            check = replace(self.check, id=f"extra-{index}", command=f"manual:extra-{index}")
            plan = plan.extend((check,)).record(CheckResult(check.id, self.head, "unverified", cause="manual"))
        session = self.session(plan)
        session.cwd = "/cycle/workspace"
        self.assertEqual(session.verification_decision(self.head), "stopped")
        session.stop.assert_called_once()
        questions = session.report.verification_questions
        keys = [question["id"] for question in questions]
        self.assertEqual(len(set(keys)), 7)
        self.assertEqual([q["blocks"][0] for q in questions], [check.id for check in plan.checks])
        self.assertEqual([item["decision_key"] for item in session.report.pending_verification], keys)
        message = session.stop.call_args.args[0]
        for key in keys:
            self.assertIn(f"--verification-answer {key}=accept", message)
        self.assertIn(f"{keys[0]}=outside", message)
        self.assertNotIn(f"{keys[1]}=outside", message)
        resumed = self.session(plan, answers={key: "accept" for key in keys[1::2]})
        resumed.cwd = session.cwd
        self.assertEqual(resumed.verification_decision(self.head), "stopped")
        self.assertEqual([q["id"] for q in resumed.report.verification_questions], keys[::2])
        self.assertNotIn("no longer matches", resumed.stop.call_args.args[0])
        accepted = self.session(plan, answers={key: "accept" for key in keys[::2]})
        self.assertIsNone(accepted.verification_decision(self.head))
        self.assertEqual([item["decision"] for item in accepted.report.pending_verification], ["accept"] * 7)
        asked = events(self.path, "owner/repo", task_id="414", kinds=("decision_asked",))
        self.assertEqual(len(asked), 7)

    def test_outside_answers_run_once_before_remaining_questions(self):
        plan = self.plan.extend((replace(self.check, id="second"), replace(self.check, id="third")))
        session = self.session(plan)
        session.cwd = "/cycle/workspace"
        session.verification_decision(self.head)
        first, second, third = [question["id"] for question in session.report.verification_questions]
        resumed = self.session(plan, answers={first: "outside", second: "outside"})
        resumed.cwd = session.cwd
        resumed.plan_conclusion = "not_verified"
        resumed.run_outside_verification = Mock(return_value=None)
        self.assertEqual(resumed.verification_decision(self.head), "stopped")
        self.assertEqual([call.args[3] for call in resumed.run_outside_verification.call_args_list],
                         [first, second])
        self.assertEqual([q["id"] for q in resumed.report.verification_questions], [third])
        self.assertNotIn("no longer matches", resumed.stop.call_args.args[0])

    def test_acceptance_persists_without_changing_verification_or_plan(self):
        session = self.session()
        before = session.execution_plan.to_dict()
        session.verification_decision(self.head)
        key = session.report.verification_questions[0]["id"]
        session = self.session(answers={key: "accept"})
        self.assertIsNone(session.verification_decision(self.head))
        self.assertEqual(session.state.verification_plan.current(self.check.id, self.head), "unverified")
        self.assertEqual(session.execution_plan.to_dict(), before)
        resumed = self.session()
        self.assertIsNone(resumed.verification_decision(self.head))
        self.assertEqual(resumed.report.pending_verification[0]["decision"], "accept")
        rows = events(self.path, "owner/repo", task_id="414", kinds=("decision_answered",))
        self.assertEqual(rows[0]["correlation"]["head_sha"], self.head)
        self.assertEqual(rows[0]["correlation"]["check"], self.check.id)
        self.assertIn("conditions", rows[0]["correlation"])

    def test_final_approved_rereview_retains_matching_accept_when_no_checks_are_pending(self):
        session = self.session()
        session.verification_decision(self.head)
        key = session.report.verification_questions[0]["id"]
        accepted = self.session(answers={key: "accept"})
        self.assertIsNone(accepted.verification_decision(self.head))

        # A later reconstructed criterion map can leave the plan incomplete
        # even though its current check list has no unverified result. The
        # final approval barrier must retain the matching accepted decision.
        coverage_gap = VerificationPlan(
            Criteria("github", "b" * 64, "evaluable", ("works", "missing")),
            (self.check,),
            (CheckResult(self.check.id, self.head, "pass", ({"exit_code": 0, "executed": 1},)),),
        )
        accepted.state.verification_plan = coverage_gap
        accepted.execution_plan = replace(accepted.execution_plan, verification=coverage_gap)
        self.assertIsNone(accepted.verification_decision(self.head, final_approval=True))
        self.assertEqual(accepted.report.pending_verification[0]["decision"], "accept")
        self.assertEqual(accepted.report.pending_verification[0]["head_sha"], self.head)

    def test_barrier_recomputes_stale_not_verified_conclusion_from_current_head_passes(self):
        passed = VerificationPlan(
            self.plan.criteria, (self.check,),
            (CheckResult(self.check.id, self.head, "pass", ({"exit_code": 0, "executed": 1},)),),
        )
        session = self.session(passed)
        session.plan_conclusion = "not_verified"
        session.plan_conclusion_reset = True
        session.plan_head = self.head
        session.execution_plan = replace(session.execution_plan, verification=passed)

        self.assertIsNone(session.verification_barrier())
        session.stop.assert_not_called()

    def test_barrier_does_not_infer_a_legacy_reset_from_prior_head_results(self):
        prior_head = "c" * 40
        passed = VerificationPlan(
            self.plan.criteria, (self.check,),
            (CheckResult(self.check.id, prior_head, "pass", ({"exit_code": 0, "executed": 1},)),
             CheckResult(self.check.id, self.head, "pass", ({"exit_code": 0, "executed": 1},))),
        )
        session = self.session(passed)
        session.plan_conclusion = "not_verified"
        session.plan_conclusion_reset = False
        session.plan_head = self.head
        session.execution_plan = replace(session.execution_plan, verification=passed)

        self.assertEqual("stopped", session.verification_barrier())
        self.assertEqual("not_verified", session.plan_conclusion)

    def test_rereview_resume_with_stale_reset_metadata_converges_on_the_same_head(self):
        passed = VerificationPlan(
            self.plan.criteria, (self.check,),
            (CheckResult(self.check.id, self.head, "pass", ({"exit_code": 0, "executed": 1},)),),
        )
        session = self.session(passed)
        session.start_from = "rereview"
        session.continue_work = False
        session.plan_head = self.head
        session.plan_managed = False
        session.allowed_test_command = None
        session.policy_provider = None
        session.work_item_repository = None
        session.state.change_request_id = "74"
        telemetry.Telemetry(self.path)
        session.execution_plan = replace(session.execution_plan, plan_id="stale-reset",
            head_sha=self.head, verification=passed,
            metadata={"verification_conclusion": "not_verified",
                      "verification_conclusion_reset": True})
        session.plan_store = CycleHistoryStore(self.path)
        session.plan_store.save_plan(session.execution_plan, cycle_id="before-resume",
            change_request_id="74", provenance="stopped", stop_reason="verification_unverified")
        session.api.RESUMES = {"review", "resolve", "rereview"}
        session.plan_receipt_matches = lambda _record: True
        session.save_plan = Mock()

        session.prepare_plan()

        self.assertTrue(session.verification_resume)
        self.assertEqual("not_verified", session.plan_conclusion)
        self.assertTrue(session.plan_conclusion_reset)
        self.assertEqual((self.check.id,), tuple(check.id for check in session.state.verification_plan.checks))
        self.assertEqual("pass", session.state.verification_plan.current(self.check.id, self.head))
        self.assertEqual("verified", session.state.verification_plan.cap("verified", self.head))
        self.assertIsNone(session.verification_barrier(self.head), session.stop.call_args)
        self.assertEqual("verified", session.plan_conclusion)
        session.stop.assert_not_called()

    def test_legacy_rereview_plan_keeps_agent_not_verified_despite_prior_head_results(self):
        prior_head = "c" * 40
        passed = VerificationPlan(
            self.plan.criteria, (self.check,),
            (CheckResult(self.check.id, prior_head, "pass", ({"exit_code": 0, "executed": 1},)),
             CheckResult(self.check.id, self.head, "pass", ({"exit_code": 0, "executed": 1},))),
        )
        session = self.session(passed)
        session.start_from = "rereview"
        session.continue_work = False
        session.plan_head = self.head
        session.plan_managed = False
        session.allowed_test_command = None
        session.policy_provider = None
        session.work_item_repository = None
        session.state.change_request_id = "74"
        history_path = Path(self.temp.name) / "legacy.sqlite"
        telemetry.Telemetry(history_path)
        session.execution_plan = replace(session.execution_plan, plan_id="legacy-not-verified",
            head_sha=self.head, verification=passed,
            metadata={"verification_conclusion": "not_verified"})
        session.plan_store = CycleHistoryStore(history_path)
        session.plan_store.save_plan(session.execution_plan, cycle_id="legacy-before-resume",
            change_request_id="74", provenance="stopped", stop_reason="verification_unverified")
        session.telemetry = SimpleNamespace(path=history_path)
        session.journal = Journal(history_path, "owner/repo", "414", "legacy-resume")
        session.api.RESUMES = {"review", "resolve", "rereview"}
        session.plan_receipt_matches = lambda _record: True
        session.save_plan = Mock()

        session.prepare_plan()

        self.assertTrue(session.verification_resume)
        self.assertFalse(session.plan_conclusion_reset)
        self.assertEqual("not_verified", session.plan_conclusion)
        self.assertEqual("stopped", session.verification_barrier(self.head))
        self.assertEqual("not_verified", session.plan_conclusion)
        self.assertTrue(session.report.verification_questions[0]["options"])

    def test_verification_incomplete_stop_always_offers_an_action(self):
        session = self.session()

        self.assertEqual("stopped", session.stop_verification_incomplete(
            "the required security audit was omitted", "Run the required security audit"))
        self.assertIn("omitted", session.stop.call_args.args[0])
        self.assertTrue(session.report.verification_questions[0]["options"])

    def test_barrier_names_uncovered_criterion_and_offers_an_answer(self):
        coverage_gap = VerificationPlan(
            Criteria("github", "b" * 64, "evaluable", ("works", "missing")),
            (self.check,),
            (CheckResult(self.check.id, self.head, "pass", ({"exit_code": 0, "executed": 1},)),),
        )
        session = self.session(coverage_gap)
        session.plan_conclusion = "not_verified"
        session.plan_head = self.head
        session.execution_plan = replace(session.execution_plan, verification=coverage_gap)

        self.assertEqual("stopped", session.verification_barrier())
        self.assertIn("AC-2", session.stop.call_args.args[0])
        self.assertEqual("verification_unverified", session.stop.call_args.kwargs["stop_reason"])
        self.assertTrue(session.report.verification_questions)
        self.assertTrue(session.report.verification_questions[0]["options"])

    def test_barrier_keeps_current_head_unverified_and_failed_checks_blocking(self):
        for result, expected_reason in (("unverified", "verification_unverified"),
                                        ("fail", "stage_not_completed")):
            with self.subTest(result=result):
                plan = VerificationPlan(self.plan.criteria, (self.check,),
                    (CheckResult(self.check.id, self.head, result, cause="environment"),))
                session = self.session(plan)
                session.plan_conclusion = "not_verified"
                session.plan_head = self.head
                session.execution_plan = replace(session.execution_plan, verification=plan)

                self.assertEqual("stopped", session.verification_barrier())
                self.assertEqual(expected_reason, session.stop.call_args.kwargs["stop_reason"])
                if result == "unverified":
                    self.assertIn("environment", session.stop.call_args.args[0])
                    self.assertTrue(session.report.verification_questions[0]["options"])

    def test_changed_head_or_check_invalidates_answer(self):
        session = self.session()
        session.verification_decision(self.head)
        key = session.report.verification_questions[0]["id"]
        self.session(answers={key: "accept"}).verification_decision(self.head)
        changed = replace(self.plan, checks=(replace(self.check, command="python3 -m unittest tests"),))
        for plan, head in ((changed, self.head), (self.plan, "c" * 40)):
            self.assertEqual(self.session(plan).verification_decision(head), "stopped")

    def test_changed_conditions_permit_one_retry(self):
        self.session().verification_decision(self.head)
        session = self.session(timeout=1200)
        session.verification_resume = True
        self.assertIsNone(session.verification_decision(self.head))
        self.assertTrue(session.verification_retry)
        resumed = self.session(timeout=1200)
        resumed.verification_resume = True
        self.assertEqual(resumed.verification_decision(self.head), "stopped")
        self.assertFalse(resumed.verification_retry)

    def test_decision_key_is_stable_when_only_history_changes(self):
        # #644: restored journal bindings and consent timestamps are history,
        # not conditions; the same check, head and policy keep one key.
        first = self.session()
        first.allowed_test_command, first.allowed_verify_commands = "python3 -m unittest", ()
        first.consent_scopes = {"network: github": "2026-12-20T10:00:00Z"}
        first.verification_decision(self.head)
        key = first.report.verification_questions[0]["id"]
        later = self.session(answers={key: "accept"})
        later.allowed_test_command, later.allowed_verify_commands = "python3 -m unittest", ()
        later.consent_scopes = {"network: github": "2026-12-20T16:00:00Z"}
        later.authorized_bindings = lambda: (self.check.command, "python3 -m unittest tests.extra")
        self.assertIsNone(later.verification_decision(self.head))
        self.assertEqual(later.report.pending_verification[0]["decision"], "accept")
        self.assertEqual(later.report.pending_verification[0]["decision_key"], key)

    def test_stale_answer_is_reported_with_the_current_key(self):
        self.session().verification_decision(self.head)
        session = self.session(timeout=1200, answers={"verification:stale": "accept"})
        self.assertEqual(session.verification_decision(self.head), "stopped")
        message = session.stop.call_args.args[0]
        self.assertIn("verification:stale no longer matches", message)
        self.assertIn(session.report.verification_questions[0]["id"], message)

    def test_622_same_check_across_review_dispatches_keeps_its_key(self):
        check = replace(self.check, id="configured-test", executor="runtime", profile="runtime")
        plan = VerificationPlan(self.plan.criteria, (check,))
        first = self.session(plan)
        first.verification_decision(self.head)
        key = first.report.verification_questions[0]["id"]
        for role in ("review", "rereview"):
            plan = plan.record(CheckResult(check.id, self.head, "unverified", cause="omitted",
                                           dispatch={"role": role, "attempt_id": f"attempt-{role}"}))
            later = self.session(plan)
            later.user_tool_choices = {"tools": (), "commands": ()}
            later.consent_scopes = {}
            later.verification_decision(self.head)
            self.assertEqual(later.report.verification_questions[0]["id"], key)
        resumed = self.session(plan, answers={key: "accept"})
        self.assertIsNone(resumed.verification_decision(self.head))
        asked = events(self.path, "owner/repo", task_id="414", kinds=("decision_asked",))
        self.assertEqual(len(asked), 1)

    def test_622_stale_answer_names_changed_conditions(self):
        first = self.session()
        first.verification_decision(self.head)
        key = first.report.verification_questions[0]["id"]
        changed = self.plan.record(CheckResult(self.check.id, self.head, "unverified", cause="omitted"))
        resumed = self.session(changed, answers={key: "accept"})
        resumed.verification_resume = True
        resumed.verification_timeout_seconds = 900
        resumed.consent_scopes = {"network: github": "now"}
        self.assertEqual(resumed.verification_decision(self.head), "stopped")
        message = resumed.stop.call_args.args[0]
        self.assertIn("cause, check timeout, permission scopes changed", message)
        self.assertIn(key, message)
        self.assertIn(resumed.report.verification_questions[0]["id"], message)
        self.assertNotIn("network: github", message)

    def test_622_existing_question_survives_empty_policy_normalization(self):
        first = self.session()
        stored = plan_projection(first.execution_plan)["plan"]["verification"]
        conditions = {"timeout": 600, "commands": [], "choices": None, "consents": None}
        payload = {"check": stored["checks"][0], "head": self.head, "cause": "environment",
                   "conditions": conditions}
        key = "verification:" + hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        first.journal.record("decision_asked", component="verification", decision_key=key,
                             detail=json.dumps(conditions), correlation={"head_sha": self.head,
                                                                         "check": self.check.id})
        resumed = self.session(answers={key: "accept"})
        resumed.user_tool_choices = {"commands": ()}
        resumed.consent_scopes = {}
        self.assertIsNone(resumed.verification_decision(self.head))
        self.assertEqual(resumed.report.pending_verification[0]["decision_key"], key)

    def test_runtime_owned_check_is_asked_again_never_routed(self):
        # #644: a retry of a runtime-owned check would dispatch a verify stage
        # frozen to runtime/runtime, which no profile can route.
        check = Check("configured-test", "python3 -m unittest", "runtime", "runtime", "project", True, ("AC-1",))
        plan = VerificationPlan(self.plan.criteria, (check,)).record(
            CheckResult(check.id, self.head, "unverified", cause="omitted"))
        self.session(plan).verification_decision(self.head)
        session = self.session(plan, timeout=1200)
        session.verification_resume = True
        self.assertEqual(session.verification_decision(self.head), "stopped")
        self.assertFalse(session.verification_retry)
        key = session.report.verification_questions[0]["id"]
        accepted = self.session(plan, timeout=1200, answers={key: "accept"})
        accepted.verification_resume = True
        self.assertIsNone(accepted.verification_decision(self.head))
        self.assertEqual(accepted.report.pending_verification[0]["decision"], "accept")

    def test_outside_option_is_unavailable_and_never_executes(self):
        session = self.session()
        session.verification_decision(self.head)
        key = session.report.verification_questions[0]["id"]
        self.assertEqual(session.report.verification_questions[0]["options"], ["Accept as not_verified"])
        session = self.session(answers={key: "outside"})
        self.assertEqual(session.verification_decision(self.head), "stopped")
        self.assertIn("outside-stage verification is unavailable", session.stop.call_args.args[0])

    def test_outside_option_is_offered_when_cycle_workspace_is_available(self):
        session = self.session()
        session.cwd = "/cycle/workspace"
        session.verification_decision(self.head)
        self.assertEqual(session.report.verification_questions[0]["options"],
                         ["Accept as not_verified", "Run the frozen check"])

    def test_outside_answer_runs_frozen_check_and_records_result(self):
        session = self.session()
        session.cwd = "/cycle/workspace"
        session.run_outside_verification = Mock(return_value=None)
        session.verification_barrier = Mock(return_value=None)
        session.verification_decision(self.head)
        key = session.report.verification_questions[0]["id"]
        session = self.session(answers={key: "outside"})
        session.cwd = "/cycle/workspace"
        session.run_outside_verification = Mock(return_value=None)
        session.verification_barrier = Mock(return_value=None)
        self.assertIsNone(session.verification_decision(self.head))
        session.run_outside_verification.assert_called_once()
        args = session.run_outside_verification.call_args.args
        self.assertEqual((args[0].id, args[1], args[3]), (self.check.id, self.head, key))

    def test_outside_answer_is_invalidated_by_head_or_check_change(self):
        session = self.session()
        session.cwd = "/cycle/workspace"
        session.verification_decision(self.head)
        key = session.report.verification_questions[0]["id"]
        self.session(answers={key: "outside"}).verification_decision(self.head)
        changed = replace(self.plan, checks=(replace(self.check, command="python3 -m unittest tests"),))
        for plan, head in ((changed, self.head), (self.plan, "c" * 40)):
            runtime = self.session(plan)
            runtime.cwd = "/cycle/workspace"
            runtime.verification_answers = {key: "outside"}
            runtime.run_outside_verification = Mock()
            runtime.verification_decision(head)
            runtime.run_outside_verification.assert_not_called()

    def test_outside_execution_records_exit_status_and_failure_output(self):
        for returncode, expected in ((0, "pass"), (1, "fail")):
            with self.subTest(returncode=returncode):
                session = self.session()
                session.cwd = "/cycle/workspace"
                outside = Path(self.temp.name) / f"outside-{returncode}"
                outside.mkdir()
                session.api = SimpleNamespace(
                    _git_line=Mock(return_value=self.head),
                    tempfile=SimpleNamespace(mkdtemp=Mock(return_value=str(outside))),
                    Path=Path,
                    subprocess=SimpleNamespace(
                        run=Mock(return_value=SimpleNamespace(returncode=returncode,
                            stdout="test output", stderr="detail")),
                        SubprocessError=Exception),
                    _remove_workspace=Mock())
                session.plan_head = self.head
                session.save_plan = Mock()
                with patch("executors._git_output", side_effect=lambda _cwd, *args, **_kwargs:
                           self.head if args[:2] == ("rev-parse", "HEAD") else ""):
                    result = session.run_outside_verification(
                        self.check, self.head, "environment", "verification:key", {})
                self.assertIsNone(result, session.stop.call_args)
                result = session.state.verification_plan.results[-1]
                self.assertEqual(result.result, expected)
                self.assertEqual(result.evidence[0]["exit_code"], returncode)
                self.assertEqual(result.evidence[0]["output"], "test outputdetail")
                session.api.subprocess.run.assert_called_once_with(
                    ["python3", "-m", "unittest"], cwd=unittest.mock.ANY,
                    capture_output=True, text=True, timeout=600, check=False)

    def test_stage_report_cannot_claim_the_outside_run(self):
        entry = {**self.check.to_dict(), "head_sha": self.head, "result": "pass",
                 "cause": "outside_execution", "evidence": [{"exit_code": 0, "executed": 1}]}
        for reported in ({"checks": [entry]},
                         {"checks": [{**entry, "cause": "", "history": [entry]}]}):
            _, updated = normalize_tests({"version": 2, **reported}, self.head, plan=self.plan)
            self.assertEqual(updated.current(self.check.id, self.head), "pass")
            self.assertEqual(updated.outside_record(), [])

    def test_timeout_records_command_limit_and_evidence(self):
        session = self.session()
        session.allowed_test_command = None
        session.plan_head = self.head
        session.save_plan = Mock()
        session.verification_barrier = Mock(return_value="stopped")
        outcome = SimpleNamespace(result=SimpleNamespace(failure_summary=lambda: "partial output; process reaped"))
        self.assertEqual(session.verification_timeout(outcome), "stopped")
        result = session.state.verification_plan.results[-1]
        self.assertEqual((result.result, result.cause), ("unverified", "time_limit"))
        self.assertEqual(result.evidence[0]["command"], self.check.command)
        self.assertEqual(result.evidence[0]["limit_seconds"], 600)
        # #377: the check's own command timeout is recorded beside the stage limit.
        self.assertEqual(result.evidence[0]["check_timeout_seconds"], 600)
        self.assertIn("process reaped", result.attempts[0]["evidence"])
        projected = plan_projection(replace(session.execution_plan, verification=session.state.verification_plan))
        record = {"payload": projected, "digest": plan_digest(projected)}
        restored = restore_plan(record, (self.check.command,))
        self.assertEqual(restored.verification.results[-1].cause, "time_limit")
        self.assertEqual(restored.verification.results[-1].evidence[0]["limit_seconds"], 600)

    def test_projection_ignores_prose_evidence_entries(self):
        entry = {"command": self.check.command, "exit_code": 1, "executed": 1}
        payload = {"verification": {"results": [
            {"id": "x", "evidence": ["reviewer prose", entry, 3]},
            {"id": "y", "evidence": "plain text"}]}}
        projected = plan_projection(SimpleNamespace(to_dict=lambda: payload))
        results = projected["plan"]["verification"]["results"]
        self.assertEqual(len(results[0]["evidence"]), 1)
        self.assertEqual(results[0]["evidence"][0]["exit_code"], 1)
        self.assertEqual(results[1]["evidence"], [])
        malformed = {"criteria": {"items": 3}, "x": {"items": ["a", "b"]}}
        projected = plan_projection(SimpleNamespace(to_dict=lambda: malformed))["plan"]
        self.assertEqual((projected["criteria"]["items"], projected["x"]["items"]),
                         ([], ["AC-1", "AC-2"]))

    def test_projection_drops_raw_normalized_attempts(self):
        raw = {"type": "array", "value": [{"command": "pytest", "evidence": "raw output"}]}
        payload = {"verification": {"results": [{"id": "x", "attempts": [{"note": "n"}],
                                                 "attempts_normalized": raw}]}}
        result = plan_projection(SimpleNamespace(to_dict=lambda: payload)
                                 )["plan"]["verification"]["results"][0]
        self.assertEqual((result["attempts"], result["attempts_normalized"]), ([], {}))

    def test_terminal_status_is_non_successful_and_serializable(self):
        self.assertEqual(telemetry.SCHEMA_VERSION, 29)
        self.assertEqual(cycle_status._result_icon("VERIFICATION_INCOMPLETE"), "⚠️")
        self.assertNotIn("VERIFICATION_INCOMPLETE", cycle_status._SUCCESS_RESULTS)
        from run_cycle import CycleReport
        report = CycleReport("owner/repo", "414", status="VERIFICATION_INCOMPLETE")
        self.assertFalse(report.approved)
        self.assertEqual(json.loads(json.dumps(report.__dict__))["status"], "VERIFICATION_INCOMPLETE")

    def test_verification_documentation_states_each_decision_outcome(self):
        documentation = (Path(__file__).resolve().parents[1] / "docs" / "verification.md").read_text()
        self.assertIn("**`accept`**", documentation)
        self.assertIn("**`outside`**", documentation)
        self.assertIn("**deny**", documentation)
        self.assertIn("that reset is recomputed\nfrom evidence for the current head", documentation)
        self.assertIn("Older plans without the reset marker keep\ntheir `not_verified` conclusion", documentation)
        self.assertIn("`HUMAN_INTERVENTION` with `stop_reason=verification_unverified`", documentation)
        self.assertGreaterEqual(documentation.count(
            "`VERIFICATION_INCOMPLETE` with `stop_reason=verification_unverified`"), 2)


if __name__ == "__main__":
    unittest.main()
