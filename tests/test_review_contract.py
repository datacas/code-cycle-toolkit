from __future__ import annotations

import json
import sys
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import review_contract as contract  # noqa: E402


LEGACY_HEADER = "#### [REV-004] · medium · open · blocks:yes — Short title"
CURRENT_HEADER = (
    "#### [REV-004] · medium · resolved · valid · blocks:yes — Short title"
)
REVIEW_RUN = (
    "#### [CCR-20260918-001] · senior_reviewer · "
    "anthropic/sonnet-5→sonnet-5 · high · schema:1"
)
MANUAL_REVIEW_RUN = (
    "#### [CCR-20260924-003] · manual · "
    "openai/gpt-6-sol→? · high · schema:1"
)
PRE_EDIT_SHA = "0123456789abcdef0123456789abcdef01234567"
POST_EDIT_SHA = "89abcdef0123456789abcdef0123456789abcdef"
TRIAGE_RUN = (
    "#### [CCT-20260918-001] · cheap_coder · openai/luna-high→luna-high"
    f" · high · triaged:{PRE_EDIT_SHA} · schema:1"
)


def receipt_line(attempt: str = "attempt-a", **extra: object) -> str:
    return "<!-- code-cycle-stage " + json.dumps({
        "schema": 2, "repo": "owner/api", "change_request_id": "4", "stage": "review",
        "attempt_id": attempt, "head_sha": PRE_EDIT_SHA, "status": "APPROVED",
        "finding_outcomes": [], **extra}) + " -->"


class PerReceiptReadingTests(unittest.TestCase):
    """#438: a receipt that fails the contract does not hide the valid ones."""

    def test_plan_aliases_are_normalized_and_preserved_next_to_canonical_values(self) -> None:
        raw = receipt_line("attempt-alias", plan_id="p", plan_revision=1,
                           plan_digest="f" * 64, objective="merge_ready")

        receipts, problems = contract.read_stage_evidence(raw)

        self.assertEqual([], problems)
        self.assertEqual(1, receipts[0]["revision"])
        self.assertEqual("f" * 64, receipts[0]["digest"])
        self.assertEqual(1, receipts[0]["normalization"]["original"]["plan_revision"])
        self.assertEqual("f" * 64,
                         receipts[0]["normalization"]["original"]["plan_digest"])
        self.assertNotIn("objective", receipts[0])
        self.assertEqual("merge_ready", receipts[0]["normalization"]["original"]["objective"])
        self.assertEqual(receipts[0], contract._check_receipt(receipts[0]))

    def test_plan_alias_conflict_is_rejected_with_the_field_name(self) -> None:
        raw = receipt_line("attempt-conflict", plan_id="p", revision=2,
                           plan_revision=1, digest="f" * 64)

        receipts, (problem,) = contract.read_stage_evidence(raw)

        self.assertEqual([], receipts)
        self.assertIn("conflicting revision and plan_revision", problem.reason)

    def test_receipt_digest_keeps_leading_zero_and_rejects_truncation(self) -> None:
        leading_zero = "0" + "f" * 63
        self.assertEqual(64, len(leading_zero))
        valid = receipt_line("attempt-leading-zero", plan_id="p", revision=1,
                             digest=leading_zero)
        receipts, problems = contract.read_stage_evidence(valid)
        self.assertEqual([], problems)
        self.assertEqual(leading_zero, receipts[0]["digest"])

        truncated = receipt_line("attempt-truncated", plan_id="p", revision=1,
                                 digest=leading_zero[1:])
        receipts, (problem,) = contract.read_stage_evidence(truncated)
        self.assertEqual([], receipts)
        self.assertIn("invalid digest", problem.reason)

    def test_valid_receipts_survive_a_malformed_one_and_it_is_reported(self) -> None:
        bad = receipt_line("attempt-bad", plan_id="p", revision=2,
                           plan_revision=1, digest="f" * 64)
        good = receipt_line("attempt-good")

        receipts, problems = contract.read_stage_evidence(f"{good}\n{bad}\n{good}")

        self.assertEqual(["attempt-good", "attempt-good"],
                         [item["attempt_id"] for item in receipts])
        (problem,) = problems
        self.assertEqual("attempt-bad", problem.attempt_id)
        self.assertIn("conflicting revision and plan_revision", problem.reason)

    def test_the_attempt_of_an_unparseable_receipt_is_still_recovered(self) -> None:
        _, (problem,) = contract.read_stage_evidence(
            '<!-- code-cycle-stage {"attempt_id": "attempt-x", oops} -->')

        self.assertEqual("attempt-x", problem.attempt_id)

    def test_a_malformed_receipt_does_not_inherit_the_previous_one(self) -> None:
        text = receipt_line("attempt-good") + "\n<!-- code-cycle-stage {nothing} -->"

        _, (problem,) = contract.read_stage_evidence(text)

        self.assertIsNone(problem.attempt_id)

    def test_the_strict_reader_still_raises_on_the_first_malformed_receipt(self) -> None:
        text = receipt_line("attempt-good") + "\n" + receipt_line(
            "attempt-bad", plan_id="p", revision=0, digest="f" * 64)

        with self.assertRaisesRegex(contract.ContractError, "invalid revision"):
            contract.stage_evidence(text)

    def test_digest_questions_are_runtime_contract_failures_not_user_decisions(self) -> None:
        truncated = "0" + "a" * 62
        self.assertEqual(63, len(truncated))
        payload = {"questions": [{
            "id": "Q-001",
            "prompt": (f"The execution-plan digest {truncated} has 63 characters. "
                       "What is the correct 64-character digest?"),
            "options": ["Use the correct digest", "Enter it manually"],
        }]}

        failure = contract.plan_digest_contract_failure(payload, {})
        self.assertIsNotNone(failure)
        assert failure is not None
        self.assertEqual("BLOCKED", failure["status"])
        self.assertIn("runtime contract failure", failure["reason"])
        self.assertNotIn("questions", failure)

    def test_digest_guard_preserves_independent_questions(self) -> None:
        receipt = {"plan_id": "plan-123", "digest": "a" * 64}
        unrelated = [
            {"prompt": "Should the deployment plan pin the image digest, or provide a floating tag?"},
            {"prompt": "Should a plan digest mismatch be rejected or auto-corrected?"},
            {"prompt": "Is the explanation of the incorrect digest centered on the cause?"},
            {"prompt": "Should we reject an invalid execution-plan digest?", "options": ["Correct", "Retry"]},
            {"prompt": "Provide the digest of the image in the deployment plan."},
            {"prompt": "The execution-plan digest is invalid. Provide the digest of the image."},
            {"prompt": "What is the execution-plan digest policy?"},
        ]
        self.assertIsNone(contract.plan_digest_contract_failure({"questions": unrelated}, receipt))
        for prompt in ("Proporciona el digest del plan de ejecución",
                       "What is the SHA-256 of the execution plan?",
                       "Provide the digest for plan-123.",
                       "Enter the plan_digest."):
            with self.subTest(prompt=prompt):
                payload = {"questions": [unrelated[0], {"prompt": prompt}, *unrelated[1:]]}
                failure = contract.plan_digest_contract_failure(payload, receipt)
                assert failure is not None
                self.assertEqual(unrelated, failure["questions"])
                self.assertEqual(len(unrelated) + 1, len(payload["questions"]))


class LegacyFindingHeaderTests(unittest.TestCase):
    def test_legacy_header_still_parses(self) -> None:
        finding = contract.parse_finding_header(LEGACY_HEADER)

        self.assertIsNotNone(finding)
        assert finding is not None
        self.assertEqual("REV-004", finding.id)
        self.assertEqual("medium", finding.severity)
        self.assertEqual("open", finding.status)
        self.assertTrue(finding.blocks_approval)
        self.assertEqual("Short title", finding.title)

    def test_legacy_header_means_untriaged(self) -> None:
        finding = contract.parse_finding_header(LEGACY_HEADER)

        assert finding is not None
        self.assertEqual(contract.UNTRIAGED, finding.disposition)
        self.assertFalse(finding.triaged)
        self.assertTrue(finding.legacy)

    def test_legacy_change_request_is_not_blocked_by_the_migration(self) -> None:
        comment = "\n".join(
            [
                "## Revisión",
                "",
                LEGACY_HEADER,
                "Algo que arreglar.",
                "#### [REV-005] · low · resolved · blocks:no — Otro",
            ]
        )

        record = contract.parse_comment(comment)

        self.assertEqual(["REV-004", "REV-005"], [item.id for item in record.findings])
        self.assertTrue(all(item.legacy for item in record.findings))

    def test_republishing_a_legacy_finding_is_lossless(self) -> None:
        finding = contract.parse_finding_header(LEGACY_HEADER)

        assert finding is not None
        republished = contract.format_finding_header(finding)

        self.assertIn(f"· {contract.UNTRIAGED} ·", republished)
        self.assertEqual(finding.id, contract.parse_finding_header(republished).id)


class CurrentFindingHeaderTests(unittest.TestCase):
    def test_every_field_parses(self) -> None:
        finding = contract.parse_finding_header(CURRENT_HEADER)

        assert finding is not None
        self.assertEqual("REV-004", finding.id)
        self.assertEqual("medium", finding.severity)
        self.assertEqual("resolved", finding.status)
        self.assertEqual("valid", finding.disposition)
        self.assertTrue(finding.blocks_approval)
        self.assertEqual("Short title", finding.title)
        self.assertFalse(finding.legacy)

    def test_round_trips(self) -> None:
        finding = contract.parse_finding_header(CURRENT_HEADER)

        assert finding is not None
        self.assertEqual(CURRENT_HEADER, contract.format_finding_header(finding))

    def test_blocks_no_parses(self) -> None:
        finding = contract.parse_finding_header(
            "#### [REV-001] · low · open · debatable · blocks:no — T"
        )

        assert finding is not None
        self.assertFalse(finding.blocks_approval)

    def test_a_non_finding_heading_is_not_a_finding(self) -> None:
        self.assertIsNone(contract.parse_finding_header("## Change-request comment"))


class EnumTests(unittest.TestCase):
    def test_every_allowed_disposition_parses(self) -> None:
        for disposition in contract.DISPOSITIONS + (contract.UNTRIAGED,):
            header = (
                f"#### [REV-001] · high · open · {disposition} · blocks:yes — T"
            )
            with self.subTest(disposition=disposition):
                finding = contract.parse_finding_header(header)
                assert finding is not None
                self.assertEqual(disposition, finding.disposition)

    def test_unknown_disposition_is_rejected(self) -> None:
        header = "#### [REV-001] · high · open · probably · blocks:yes — T"

        with self.assertRaises(contract.ContractError):
            contract.parse_finding_header(header)

    def test_unknown_severity_is_rejected(self) -> None:
        header = "#### [REV-001] · urgent · open · valid · blocks:yes — T"

        with self.assertRaises(contract.ContractError):
            contract.parse_finding_header(header)

    def test_unknown_status_is_rejected(self) -> None:
        header = "#### [REV-001] · high · fixed · valid · blocks:yes — T"

        with self.assertRaises(contract.ContractError):
            contract.parse_finding_header(header)

    def test_missing_blocks_token_is_rejected(self) -> None:
        header = "#### [REV-001] · high · open · valid · yes — T"

        with self.assertRaises(contract.ContractError):
            contract.parse_finding_header(header)

    def test_status_and_disposition_are_independent(self) -> None:
        combinations = [
            ("resolved", "valid"),
            ("not_applicable", "incorrect"),
            ("open", "debatable"),
            ("resolved", "obsolete"),
            ("open", "needs_clarification"),
        ]
        for status, disposition in combinations:
            header = (
                f"#### [REV-001] · high · {status} · {disposition} "
                "· blocks:no — T"
            )
            with self.subTest(status=status, disposition=disposition):
                finding = contract.parse_finding_header(header)
                assert finding is not None
                self.assertEqual(status, finding.status)
                self.assertEqual(disposition, finding.disposition)


class DispositionImmutabilityTests(unittest.TestCase):
    def test_first_disposition_wins(self) -> None:
        self.assertEqual("valid", contract.merge_disposition("valid", "incorrect"))

    def test_untriaged_accepts_the_first_real_disposition(self) -> None:
        self.assertEqual(
            "incorrect", contract.merge_disposition(contract.UNTRIAGED, "incorrect")
        )
        self.assertEqual("valid", contract.merge_disposition(None, "valid"))

    def test_a_rereview_never_resets_it_to_untriaged(self) -> None:
        self.assertEqual(
            "valid", contract.merge_disposition("valid", contract.UNTRIAGED)
        )

    def test_it_survives_a_status_change_on_republication(self) -> None:
        previous = contract.parse_finding_header(
            "#### [REV-001] · high · open · valid · blocks:yes — T"
        )
        rereviewed = contract.parse_finding_header(
            "#### [REV-001] · high · resolved · obsolete · blocks:no — T"
        )

        assert previous is not None and rereviewed is not None
        merged = contract.merge_finding(previous, rereviewed)

        self.assertEqual("resolved", merged.status)
        self.assertFalse(merged.blocks_approval)
        self.assertEqual("valid", merged.disposition)

    def test_an_attempted_overwrite_is_reported_as_audit_data(self) -> None:
        previous = [
            contract.Finding("REV-001", "high", "open", True, disposition="valid")
        ]
        incoming = [
            contract.Finding("REV-001", "high", "resolved", False, disposition="incorrect")
        ]

        conflicts = contract.disposition_conflicts(previous, incoming)

        self.assertEqual(1, len(conflicts))
        self.assertIn("REV-001", conflicts[0])
        self.assertIn("frozen", conflicts[0])

    def test_no_conflict_when_the_disposition_is_unchanged(self) -> None:
        previous = [
            contract.Finding("REV-001", "high", "open", True, disposition="valid")
        ]
        incoming = [
            contract.Finding("REV-001", "high", "resolved", False, disposition="valid")
        ]

        self.assertEqual([], contract.disposition_conflicts(previous, incoming))


class RunLineTests(unittest.TestCase):
    def test_every_field_parses(self) -> None:
        run = contract.parse_run_line(REVIEW_RUN)

        assert run is not None
        self.assertEqual("CCR-20260918-001", run.id)
        self.assertEqual("review", run.kind)
        self.assertEqual("senior_reviewer", run.profile)
        self.assertEqual("anthropic", run.model.provider)
        self.assertEqual("sonnet-5", run.model.requested)
        self.assertEqual("sonnet-5", run.model.resolved)
        self.assertEqual("high", run.effort)
        self.assertEqual(1, run.schema_version)
        self.assertFalse(run.model.drifted)

    def test_round_trips(self) -> None:
        run = contract.parse_run_line(REVIEW_RUN)

        assert run is not None
        self.assertEqual(REVIEW_RUN, contract.format_run_line(run))

    def test_manual_run_round_trips_with_host_configured_model(self) -> None:
        run = contract.parse_run_line(MANUAL_REVIEW_RUN)

        assert run is not None
        self.assertEqual("manual", run.profile)
        self.assertEqual("openai", run.model.provider)
        self.assertEqual("gpt-6-sol", run.model.requested)
        self.assertIsNone(run.model.resolved)
        self.assertEqual("high", run.effort)
        self.assertEqual(MANUAL_REVIEW_RUN, contract.format_run_line(run))

    def test_routed_run_line_keeps_runtime_values_verbatim(self) -> None:
        run = contract.parse_run_line(REVIEW_RUN)

        assert run is not None
        self.assertNotEqual("manual", run.profile)
        self.assertEqual(REVIEW_RUN, contract.format_run_line(run))

    def test_manual_run_allows_unknown_host_configuration_tokens(self) -> None:
        line = MANUAL_REVIEW_RUN.replace(
            "openai/gpt-6-sol", "unknown/unknown"
        ).replace(" · high ·", " · unknown ·")

        run = contract.parse_run_line(line)

        assert run is not None
        self.assertEqual("unknown", run.model.provider)
        self.assertEqual("unknown", run.model.requested)
        self.assertEqual("unknown", run.effort)
        self.assertEqual(line, contract.format_run_line(run))

    def test_manual_triage_run_round_trips_with_unknown_host_values(self) -> None:
        line = (
            "#### [CCT-20260924-004] · manual · unknown/unknown→? · unknown "
            "· triaged:0123456789abcdef0123456789abcdef01234567 · schema:1"
        )

        run = contract.parse_run_line(line)

        assert run is not None
        self.assertEqual("triage", run.kind)
        self.assertEqual("manual", run.profile)
        self.assertEqual("unknown", run.model.provider)
        self.assertEqual("unknown", run.model.requested)
        self.assertEqual("unknown", run.effort)
        self.assertEqual(line, contract.format_run_line(run))

    def test_consecutive_reviews_of_one_change_request_get_distinct_ids(self) -> None:
        comment = "\n".join(
            [
                REVIEW_RUN,
                CURRENT_HEADER,
                REVIEW_RUN.replace("CCR-20260918-001", "CCR-20260918-002"),
            ]
        )

        record = contract.parse_comment(comment)
        ids = [run.id for run in record.review_runs]

        self.assertEqual(2, len(ids))
        self.assertEqual(len(ids), len(set(ids)))

    def test_a_run_line_without_schema_is_rejected(self) -> None:
        line = (
            "#### [CCR-20260918-001] · senior_reviewer · "
            "anthropic/sonnet-5→sonnet-5 · high"
        )

        with self.assertRaises(contract.ContractError):
            contract.parse_run_line(line)

    def test_a_review_run_must_not_claim_a_triage_anchor(self) -> None:
        line = REVIEW_RUN.replace(
            "· schema:1", f"· triaged:{PRE_EDIT_SHA} · schema:1"
        )

        with self.assertRaises(contract.ContractError):
            contract.parse_run_line(line)

    def test_a_triage_run_carries_the_commit_it_judged(self) -> None:
        run = contract.parse_run_line(TRIAGE_RUN)

        assert run is not None
        self.assertEqual("triage", run.kind)
        self.assertEqual(PRE_EDIT_SHA, run.triaged_sha)
        self.assertEqual("cheap_coder", run.profile)

    def test_a_triage_run_without_an_anchor_is_rejected(self) -> None:
        line = TRIAGE_RUN.replace(f" · triaged:{PRE_EDIT_SHA}", "")

        with self.assertRaises(contract.ContractError):
            contract.parse_run_line(line)

    def test_staged_comment_validator_reports_the_missing_anchor_and_fix(self) -> None:
        line = TRIAGE_RUN.replace(f" · triaged:{PRE_EDIT_SHA}", "")

        with self.assertRaises(contract.ContractError) as caught:
            contract.validate_triage_comment(f"text before\n{line}")

        self.assertIn("line 2", str(caught.exception))
        self.assertIn("missing triaged:<sha>", str(caught.exception))
        self.assertIn("using the commit the findings were judged against",
                      str(caught.exception))

    def test_staged_comment_validator_accepts_free_text_and_valid_triage(self) -> None:
        contract.validate_triage_comment(
            f"Ordinary prose is allowed.\n{TRIAGE_RUN}\n"
            "#### [REV-001] · high · resolved · valid · blocks:yes")

    def test_staged_comment_validator_reports_an_invalid_anchor_format(self) -> None:
        line = TRIAGE_RUN.replace(PRE_EDIT_SHA, "not-a-sha")

        with self.assertRaises(contract.ContractError) as caught:
            contract.validate_triage_comment(line)

        self.assertIn("line 1", str(caught.exception))
        self.assertIn("invalid token 'triaged:not-a-sha'", str(caught.exception))
        self.assertIn("triaged:<40-hex commit SHA>", str(caught.exception))

    def test_staged_comment_validator_diagnoses_a_leading_duplicate_stage_token(self) -> None:
        line = ("#### [CCT-20261019-002] · resolve · cheap_coder · "
                "openai/gpt-6-luna→? · high · schema:2")

        with self.assertRaises(contract.ContractError) as caught:
            contract.validate_triage_comment(line)

        self.assertIn("rejected token 'high'", str(caught.exception))
        self.assertIn("extra stage token 'resolve'", str(caught.exception))
        self.assertIn("remove the leading stage token", str(caught.exception))


class TriageValidatorCliTests(unittest.TestCase):
    script = ROOT / "scripts" / "validate-triage-comment.py"

    def invoke(self, path: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(self.script), str(path)],
            capture_output=True, text=True, check=False,
        )

    def test_cli_accepts_prose_and_a_valid_triage_line(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            comment = Path(temporary) / "pr-comment.md"
            comment.write_text(f"Summary prose.\n{TRIAGE_RUN}\n", encoding="utf-8")

            result = self.invoke(comment)

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)

    def test_cli_reports_contract_errors_and_their_line(self) -> None:
        malformed = TRIAGE_RUN.replace(f" · triaged:{PRE_EDIT_SHA}", "")
        with tempfile.TemporaryDirectory() as temporary:
            comment = Path(temporary) / "pr-comment.md"
            comment.write_text(f"Summary prose.\n{malformed}\n", encoding="utf-8")

            result = self.invoke(comment)

        self.assertEqual(1, result.returncode)
        self.assertIn(str(comment), result.stderr)
        self.assertIn("line 2", result.stderr)
        self.assertIn("missing triaged:<sha>", result.stderr)

    def test_cli_accepts_a_receipt_with_documented_plan_aliases(self) -> None:
        invented = receipt_line(plan_id="plan-x", plan_revision=5, plan_digest="f" * 64)
        with tempfile.TemporaryDirectory() as temporary:
            comment = Path(temporary) / "pr-comment.md"
            comment.write_text(f"Summary prose.\n{invented}\n", encoding="utf-8")

            result = self.invoke(comment)

        self.assertEqual(0, result.returncode, result.stderr)

    def test_cli_accepts_a_receipt_with_the_contract_plan_keys(self) -> None:
        valid = receipt_line(plan_id="plan-x", revision=5, digest="f" * 64)
        with tempfile.TemporaryDirectory() as temporary:
            comment = Path(temporary) / "pr-comment.md"
            comment.write_text(f"Summary prose.\n{valid}\n", encoding="utf-8")

            result = self.invoke(comment)

        self.assertEqual(0, result.returncode, result.stderr)

    def test_cli_reports_an_unreadable_comment(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            comment = Path(temporary) / "missing.md"

            result = self.invoke(comment)

        self.assertEqual(1, result.returncode)
        self.assertIn(str(comment), result.stderr)


class ModelResolutionTests(unittest.TestCase):
    def test_unknown_resolved_model_is_valid(self) -> None:
        line = REVIEW_RUN.replace("→sonnet-5", "→?")

        run = contract.parse_run_line(line)

        assert run is not None
        self.assertEqual("sonnet-5", run.model.requested)
        self.assertIsNone(run.model.resolved)
        self.assertFalse(run.model.drifted)

    def test_unknown_resolved_model_round_trips(self) -> None:
        line = REVIEW_RUN.replace("→sonnet-5", "→?")

        run = contract.parse_run_line(line)

        assert run is not None
        self.assertEqual(line, contract.format_run_line(run))

    def test_both_sides_are_always_written(self) -> None:
        with self.assertRaises(contract.ContractError):
            contract.parse_model_spec("anthropic/sonnet-5")

    def test_drift_is_observable(self) -> None:
        spec = contract.parse_model_spec("anthropic/sonnet-5→sonnet-5-20261101")

        self.assertTrue(spec.drifted)

    def test_unknown_resolved_is_not_reported_as_drift(self) -> None:
        spec = contract.parse_model_spec("openai/luna-high→?")

        self.assertFalse(spec.drifted)
        self.assertEqual("openai/luna-high→?", str(spec))


class TriageFreezeTests(unittest.TestCase):
    def frozen_comment(self, *, anchor: str = PRE_EDIT_SHA) -> str:
        return "\n".join(
            [
                REVIEW_RUN,
                "",
                TRIAGE_RUN.replace(PRE_EDIT_SHA, anchor),
                "",
                "#### [REV-001] · high · resolved · valid · blocks:yes — A",
                "#### [REV-002] · low · not_applicable · incorrect · blocks:no — B",
            ]
        )

    def test_a_frozen_record_passes(self) -> None:
        record = contract.parse_comment(self.frozen_comment())

        self.assertEqual([], contract.verify_triage_freeze(record, pre_edit_sha=PRE_EDIT_SHA))

    def test_a_record_without_a_triage_anchor_fails(self) -> None:
        record = contract.parse_comment("\n".join([REVIEW_RUN, CURRENT_HEADER]))

        problems = contract.verify_triage_freeze(record)

        self.assertTrue(any("not anchored" in problem for problem in problems))

    def test_triaging_against_the_post_fix_commit_is_detected(self) -> None:
        record = contract.parse_comment(self.frozen_comment(anchor=POST_EDIT_SHA))

        problems = contract.verify_triage_freeze(record, pre_edit_sha=PRE_EDIT_SHA)

        self.assertTrue(any("pre-edit commit" in problem for problem in problems))

    def test_a_finding_that_reached_the_edit_step_untriaged_is_detected(self) -> None:
        comment = self.frozen_comment() + "\n" + LEGACY_HEADER

        problems = contract.verify_triage_freeze(
            contract.parse_comment(comment), pre_edit_sha=PRE_EDIT_SHA
        )

        self.assertTrue(any("REV-004" in problem for problem in problems))

    def test_two_triage_anchors_in_one_record_are_detected(self) -> None:
        comment = (
            self.frozen_comment()
            + "\n"
            + TRIAGE_RUN.replace(PRE_EDIT_SHA, POST_EDIT_SHA).replace(
                "CCT-20260918-001", "CCT-20260918-002"
            )
        )

        problems = contract.verify_triage_freeze(contract.parse_comment(comment))

        self.assertTrue(any("more than one commit" in problem for problem in problems))


class MirrorTests(unittest.TestCase):
    def test_finding_outcomes_are_derived_from_the_comment(self) -> None:
        comment = "\n".join(
            [
                REVIEW_RUN,
                TRIAGE_RUN,
                "#### [REV-001] · high · resolved · valid · blocks:yes — A",
                "#### [REV-002] · low · not_applicable · incorrect · blocks:no — B",
            ]
        )

        outcomes = contract.finding_outcomes(contract.parse_comment(comment))

        self.assertEqual(
            [
                {"id": "REV-001", "disposition": "valid", "status": "resolved"},
                {"id": "REV-002", "disposition": "incorrect", "status": "not_applicable"},
            ],
            outcomes,
        )

    def test_the_record_survives_without_any_orchestration_result(self) -> None:
        comment = "\n".join(
            [
                "## Revisión de la solicitud de cambios",
                "",
                REVIEW_RUN,
                "",
                "Resumen en el idioma del repositorio.",
                "",
                CURRENT_HEADER,
                "Descripción del hallazgo.",
            ]
        )

        record = contract.parse_comment(comment)

        self.assertEqual(1, len(record.review_runs))
        self.assertEqual(1, len(record.findings))
        self.assertEqual("valid", record.findings[0].disposition)


class CommentRecoveryTests(unittest.TestCase):
    def test_prose_around_the_contract_lines_is_ignored(self) -> None:
        comment = "\n".join(
            [
                "# Review",
                "Some prose with a · middot in it.",
                "#### Not a contract heading",
                REVIEW_RUN,
                CURRENT_HEADER,
            ]
        )

        record = contract.parse_comment(comment)

        self.assertEqual(1, len(record.runs))
        self.assertEqual(1, len(record.findings))

    def test_a_finding_is_recoverable_by_id(self) -> None:
        record = contract.parse_comment("\n".join([REVIEW_RUN, CURRENT_HEADER]))

        self.assertIsNotNone(record.finding("REV-004"))
        self.assertIsNone(record.finding("REV-999"))


class CommentHistoryRecoveryTests(unittest.TestCase):
    reviewer = "review-bot"

    def recover(self, *bodies: str) -> contract.ReviewRecord:
        return contract.recover_comment_history(
            [contract.ProviderComment(self.reviewer, body) for body in bodies],
            trusted_authors={self.reviewer},
        )

    def test_interrupted_and_repeated_reviews_reconcile_independent_ids(self) -> None:
        import json

        def review(number, status, titles):
            findings = [
                contract.Finding(f"REV-{i:03}", "low", "open", False, title)
                for i, title in enumerate(titles, 1)
            ]
            receipt = dict(schema=2, repo="owner/repo", change_request_id="554",
                           stage="review", attempt_id=f"attempt-{number}",
                           head_sha="a" * 40, status=status,
                           finding_outcomes=[dict(id=f.id, status=f.status) for f in findings])
            return "\n".join([
                f"#### [CCR-20261130-{number:03}] · reviewer · openai/model→? · high · schema:2",
                *(contract.format_finding_header(f) for f in findings),
                "<!-- code-cycle-stage " + json.dumps(receipt) + " -->",
            ])

        bodies = [
            review(1, "BLOCKED", ["Adoption stage", "Interrupted only"]),
            review(2, "REVIEW_PASSED_AWAITING_CI", ["Stale quota checkpoint"]),
            review(3, "REVIEW_PASSED_AWAITING_CI", ["Adoption stage", "Missing test"]),
            review(4, "REVIEW_PASSED_AWAITING_CI", ["Stale lock", "Adoption stage"]),
        ]
        recovered = self.recover(*bodies)
        titles = {f.title: f.id for f in recovered.findings}
        self.assertEqual(set(titles), {"Stale quota checkpoint", "Adoption stage",
                                      "Missing test", "Stale lock"})
        self.assertEqual(len(set(titles.values())), 4)
        self.assertEqual(recovered.findings, self.recover(*bodies).findings)
        self.assertTrue(all(f.status == "open" for f in recovered.findings))
        self.assertEqual("attempt-4", recovered.active_review)
        self.assertEqual(set(titles.values()), set(recovered.identities))
        self.assertTrue({"REV-001", "REV-002"}.isdisjoint(titles.values()))

    def test_runtime_snapshot_keeps_identity_and_unreported_open_findings(self):
        run = contract.RunLine("CCR-" + "a" * 32, "reviewer",
                               contract.ModelSpec("openai", "model", None), "high")

        def candidate(title, local_id="REV-001"):
            return dict(id=local_id, title=title, path="src/code.py", description="Evidence",
                        status="open", severity="low", blocks_approval=False)

        def publish(prior, attempt, candidates):
            receipt = dict(schema=2, repo="owner/repo", change_request_id="1",
                           stage="review", head_sha="a" * 40, attempt_id=attempt,
                           status="REVIEW_PASSED_AWAITING_CI")
            return contract.prepare_runtime_review(
                prior, dict(findings=candidates), receipt, run)

        _, first = publish(contract.ReviewRecord(), "first",
                           [candidate("A"), candidate("B", "REV-002")])
        prior = self.recover(first)
        _, second = publish(prior, "second", [candidate("A"), candidate("C", "REV-002")])
        final = self.recover(first, second, second)
        self.assertEqual(["REV-001", "REV-002", "REV-003"], [f.id for f in final.findings])
        self.assertEqual(["A", "B", "C"], [f.title for f in final.findings])
        self.assertEqual(prior.identities["REV-001"], final.identities["REV-001"])
        self.assertEqual("open", final.findings[1].status)
        self.assertEqual("second", final.active_review)
        with self.assertRaises(contract.FindingCollisionError):
            publish(prior, "third", [{**candidate("C"), "matches_id": "REV-001"}])

        # A same-title candidate in another file has a different identity.
        _, third = publish(final, "third", [{**candidate("A"), "path": "src/other.py"}])
        distinct = self.recover(first, second, third)
        self.assertEqual("REV-004", distinct.findings[-1].id)
        self.assertNotEqual(distinct.identities["REV-001"], distinct.identities["REV-004"])

    def test_runtime_rereview_maps_only_the_blocking_candidate_to_its_canonical_id(self):
        run = contract.RunLine("CCR-" + "b" * 32, "reviewer",
                               contract.ModelSpec("openai", "model", None), "high")
        receipt = dict(schema=2, repo="owner/repo", change_request_id="1",
                       stage="rereview", head_sha="a" * 40, attempt_id="second",
                       status="CHANGES_REQUESTED")
        prior = contract.ReviewRecord(reserved_ids={"REV-004"})
        candidate = dict(path="src/code.py", description="Evidence", status="open", severity="medium")
        payload = dict(new_findings=[
            dict(candidate, id="REV-TMP-1", title="Blocking", blocks_approval=True),
            dict(candidate, id="REV-TMP-2", title="Advisory", blocks_approval=False),
        ], verified_findings=[], blocking_findings=["REV-TMP-1"])
        normalized, body = contract.prepare_runtime_review(prior, payload, receipt, run)
        self.assertEqual("CHANGES_REQUESTED", normalized["status"])
        self.assertEqual(["REV-005"], normalized["blocking_findings"])
        self.assertEqual(["REV-005", "REV-006"], [f.id for f in self.recover(body).findings])
        self.assertNotIn("REV-TMP", body)

    def test_runtime_rereview_closes_only_with_a_reason_and_keeps_omitted_open(self):
        run = contract.RunLine("CCR-" + "b" * 32, "reviewer",
                               contract.ModelSpec("openai", "model", None), "high")

        def receipt(stage, attempt):
            return dict(schema=2, repo="owner/repo", change_request_id="1", stage=stage,
                        head_sha="a" * 40, attempt_id=attempt,
                        status="REVIEW_PASSED_AWAITING_CI")

        candidates = [dict(id=f"REV-{number:03}", title=title, path="src/code.py",
                           description="Evidence", status="open", severity="low",
                           blocks_approval=False)
                      for number, title in enumerate(("A", "B"), 1)]
        _, first = contract.prepare_runtime_review(
            contract.ReviewRecord(), dict(findings=candidates), receipt("review", "first"), run)
        prior = self.recover(first)

        def rereview(verified):
            return contract.prepare_runtime_review(
                prior, dict(new_findings=[], verified_findings=verified),
                receipt("rereview", "second"), replace(run, id="CCR-" + "c" * 32))

        with self.assertRaisesRegex(contract.ContractError, "requires a reason"):
            rereview([dict(id="REV-001", status="resolved")])
        with self.assertRaises(contract.FindingCollisionError):
            rereview([dict(id="REV-009", status="resolved", reason="Fixed")])

        normalized, second = rereview([dict(id="REV-001", status="resolved", reason="Fixed in abc")])
        self.assertIn("Fixed in abc", second)
        final = self.recover(first, second)
        self.assertEqual({"REV-001": "resolved", "REV-002": "open"},
                         {f.id: f.status for f in final.findings})
        self.assertEqual(prior.identities, final.identities)
        self.assertEqual({"REV-001": "resolved", "REV-002": "still_open"},
                         {f["id"]: f["status"] for f in normalized["verified_findings"]})

    def test_reconciliation_keeps_the_guard_for_real_ambiguities(self) -> None:
        import json

        def review(attempt, title, run_number, finding_id="REV-001"):
            receipt = dict(schema=2, repo="owner/repo", change_request_id="554",
                           stage="review", attempt_id=attempt, head_sha="a" * 40,
                           status="REVIEW_PASSED_AWAITING_CI",
                           finding_outcomes=[dict(id=finding_id, status="open")])
            return "\n".join([
                f"#### [CCR-20261130-{run_number:03}] · reviewer · openai/model→? · high · schema:2",
                f"#### [{finding_id}] · low · open · - · blocks:no — {title}",
                "<!-- code-cycle-stage " + json.dumps(receipt) + " -->",
            ])

        history = [review("attempt-1", "Stale quota checkpoint", 1),
                   review("attempt-2", "Stale lock", 2)]
        reconciled = self.recover(*history)
        self.assertEqual(2, len(reconciled.findings))

        # One attempt published two different reviews: nothing says which holds.
        with self.assertRaisesRegex(contract.FindingCollisionError, "incompatible publications"):
            self.recover(*history, review("attempt-2", "Another finding", 3))
        # A comment that is not an attempt-bound independent review cannot
        # rename a reconciled finding.
        clash = next(f for f in reconciled.findings if f.title == "Stale quota checkpoint")
        with self.assertRaisesRegex(contract.FindingCollisionError, clash.id):
            self.recover(*history,
                         f"#### [{clash.id}] · critical · resolved · - · blocks:no — README typo")
        # A review bound to another change request is never folded in.
        with self.assertRaisesRegex(contract.ContractError, "another change request"):
            contract.recover_comment_history(
                [contract.ProviderComment(self.reviewer, body) for body in history],
                trusted_authors={self.reviewer}, scope=("owner/repo", "555"))

    def test_an_omitted_finding_survives_a_later_comment(self) -> None:
        record = self.recover(
            "#### [REV-001] · high · open · - · blocks:yes — First",
            "#### [REV-002] · low · open · - · blocks:no — Second",
        )

        self.assertEqual(["REV-001", "REV-002"], [item.id for item in record.findings])
        self.assertEqual("open", record.finding("REV-001").status)

    def test_a_later_header_advances_status_but_keeps_disposition(self) -> None:
        record = self.recover(
            "#### [REV-001] · high · open · valid · blocks:yes — First",
            "#### [REV-001] · high · resolved · incorrect · blocks:no — First",
        )

        finding = record.finding("REV-001")
        assert finding is not None
        self.assertEqual("resolved", finding.status)
        self.assertEqual("valid", finding.disposition)
        self.assertFalse(finding.blocks_approval)

    def test_a_real_id_collision_in_one_comment_blocks_recovery(self) -> None:
        with self.assertRaisesRegex(contract.FindingCollisionError, "REV-001"):
            self.recover(
                "\n".join(
                    [
                        "#### [REV-001] · high · open · - · blocks:yes — First",
                        "#### [REV-001] · medium · open · - · blocks:yes — Different",
                    ]
                )
            )

    def test_a_real_id_collision_across_comments_blocks_recovery(self) -> None:
        with self.assertRaisesRegex(contract.FindingCollisionError, "REV-001"):
            self.recover(
                "#### [REV-001] · critical · open · - · blocks:yes — SQL injection",
                "#### [REV-001] · low · resolved · - · blocks:no — README typo",
            )

    def test_a_rescore_is_audit_data_not_a_collision(self) -> None:
        record = self.recover(
            "#### [REV-001] · high · open · - · blocks:yes — First",
            "#### [REV-001] · medium · resolved · - · blocks:no — First",
        )

        finding = record.finding("REV-001")
        assert finding is not None
        self.assertEqual("high", finding.severity)
        self.assertEqual("resolved", finding.status)
        self.assertTrue(any("severity" in note for note in record.recovery_notes))

    def test_trusted_author_matching_is_case_insensitive(self) -> None:
        record = contract.recover_comment_history(
            [contract.ProviderComment("review-bot", "#### [REV-001] · high · open · - · blocks:yes — First")],
            trusted_authors={"REVIEW-BOT"},
        )
        self.assertIsNotNone(record.finding("REV-001"))

    def test_missing_provider_author_metadata_blocks_recovery(self) -> None:
        with self.assertRaisesRegex(contract.ContractError, "author metadata"):
            contract.recover_comment_history(
                [contract.ProviderComment(None, "#### [REV-001] · high · open · - · blocks:yes — First")],
                trusted_authors={self.reviewer},
            )

    def test_ordinary_discussion_without_a_trusted_author_starts_an_empty_record(self) -> None:
        record = contract.recover_comment_history(
            [contract.ProviderComment("contributor", "Thanks for the PR, could you rebase?")],
            trusted_authors={self.reviewer},
        )
        self.assertEqual([], record.findings)
        self.assertTrue(any("ignored" in note for note in record.recovery_notes))

    def test_untrusted_contract_headings_without_a_trusted_author_block_recovery(self) -> None:
        with self.assertRaisesRegex(contract.ContractError, "contract headings only"):
            contract.recover_comment_history(
                [
                    contract.ProviderComment(
                        "someone-else",
                        "#### [REV-001] · high · open · - · blocks:yes — First",
                    )
                ],
                trusted_authors={self.reviewer},
            )

    def test_a_legacy_title_gap_is_not_treated_as_a_collision(self) -> None:
        record = self.recover(
            "#### [REV-001] · high · open · blocks:yes",
            "#### [REV-001] · high · resolved · valid · blocks:no — First",
        )

        finding = record.finding("REV-001")
        assert finding is not None
        self.assertEqual("First", finding.title)
        self.assertEqual("resolved", finding.status)

    def test_the_next_id_uses_the_historical_maximum_not_the_last_comment(self) -> None:
        record = self.recover(
            "#### [REV-007] · high · open · - · blocks:yes — First",
            "#### [REV-001] · low · open · - · blocks:no — Second",
        )

        self.assertEqual("REV-008", contract.next_finding_id(record))

    def test_an_untrusted_author_cannot_advance_a_finding(self) -> None:
        record = contract.recover_comment_history(
            [
                contract.ProviderComment(
                    self.reviewer,
                    "#### [REV-001] · critical · open · - · blocks:yes — SQL injection",
                ),
                contract.ProviderComment(
                    "drive-by",
                    "#### [REV-001] · critical · resolved · - · blocks:no — SQL injection",
                ),
            ],
            trusted_authors={self.reviewer},
        )

        finding = record.finding("REV-001")
        assert finding is not None
        self.assertEqual("open", finding.status)
        self.assertTrue(finding.blocks_approval)
        self.assertTrue(any("not trusted" in note for note in record.recovery_notes))

    def test_a_malformed_trusted_comment_is_skipped_and_reported(self) -> None:
        record = self.recover(
            "#### [REV-001] · high · open · - · blocks:yes — First",
            "#### [REV-002] · lets discuss this one",
        )

        self.assertIsNotNone(record.finding("REV-001"))
        self.assertTrue(any("skipped" in note for note in record.recovery_notes))

    def test_runs_and_attribution_are_recovered_once(self) -> None:
        comment = "\n".join([REVIEW_RUN, "- REV-001 ← CCR-20260918-001"])
        record = self.recover(comment, "\n".join([TRIAGE_RUN, comment]))

        self.assertEqual(["CCR-20260918-001"], [run.id for run in record.review_runs])
        self.assertEqual("CCR-20260918-001", record.attribution["REV-001"])

    def test_empty_and_non_numeric_history_start_at_rev_001(self) -> None:
        self.assertEqual("REV-001", contract.next_finding_id(self.recover()))
        record = self.recover("#### [REV-alpha] · low · open · - · blocks:no — Legacy")

        self.assertEqual("REV-001", contract.next_finding_id(record))


def _review(number: int) -> str:
    return (f"#### [CCR-20260920-{number:03d}] · senior_reviewer · "
            "anthropic/sonnet-5→sonnet-5 · high · schema:1")


def _triage(number: int) -> str:
    return (f"#### [CCT-20260920-{number:03d}] · cheap_coder · "
            f"openai/luna-high→luna-high · high · triaged:{PRE_EDIT_SHA} · schema:1")


def _comment(run: str, *headers: str) -> contract.ReviewRecord:
    """A comment built from contract lines only, the way #74's history reads."""
    return contract.parse_comment("\n".join(["Prose is ignored.", run, *headers]))


class ClaimedFixSurvivalTests(unittest.TestCase):
    """REV-001 on PR #74, and every sequence that must not count."""

    def test_the_pr_74_history_counts_two_survivals(self) -> None:
        history = [
            _comment(_review(1), "#### [REV-001] · high · open · - · blocks:yes — Leak"),
            _comment(_triage(1), "#### [REV-001] · high · open · valid · blocks:yes — Leak"),
            _comment(_review(2), "#### [REV-001] · high · open · valid · blocks:yes — Leak"),
            # The same run republishes REV-001 twice; only the last counts.
            _comment(_triage(2),
                     "#### [REV-001] · high · open · valid · blocks:yes — Leak",
                     "#### [REV-001] · high · resolved · valid · blocks:yes — Leak"),
            _comment(_review(3), "#### [REV-001] · high · open · valid · blocks:yes — Leak"),
            _comment(_triage(3),
                     "#### [REV-001] · high · not_applicable · valid · blocks:yes — Leak"),
            _comment(_review(4), "#### [REV-001] · high · open · valid · blocks:yes — Leak"),
        ]

        self.assertEqual({"REV-001": 2}, contract.claimed_fix_survivals(history))

    def assert_not_a_survival(self, *history: contract.ReviewRecord) -> None:
        self.assertEqual(0, contract.claimed_fix_survivals(history).get("REV-001", 0))

    def test_a_persisting_finding_the_resolver_never_claimed(self) -> None:
        self.assert_not_a_survival(
            _comment(_review(1), "#### [REV-001] · high · open · - · blocks:yes"),
            _comment(_triage(1), "#### [REV-001] · high · open · valid · blocks:yes"),
            _comment(_review(2), "#### [REV-001] · high · open · valid · blocks:yes"),
        )

    def test_a_confirmed_fix(self) -> None:
        self.assert_not_a_survival(
            _comment(_triage(1), "#### [REV-001] · high · resolved · valid · blocks:yes"),
            _comment(_review(2), "#### [REV-001] · high · resolved · valid · blocks:yes"),
        )

    def test_a_scope_the_reviewer_agreed_was_removed(self) -> None:
        self.assert_not_a_survival(
            _comment(_triage(1), "#### [REV-001] · high · resolved · valid · blocks:yes"),
            _comment(_review(2), "#### [REV-001] · high · not_applicable · valid · blocks:yes"),
        )

    def test_a_regression_with_no_claim_between_the_reviews(self) -> None:
        self.assert_not_a_survival(
            _comment(_review(1), "#### [REV-001] · high · resolved · valid · blocks:yes"),
            _comment(_review(2), "#### [REV-001] · high · open · valid · blocks:yes"),
        )

    def test_a_claim_whose_rereview_had_no_readable_result(self) -> None:
        self.assertEqual({}, contract.claimed_fix_survivals([
            contract.RunStatuses(contract.RESOLUTION_RUN, {"REV-001": "resolved"}),
            contract.RunStatuses(contract.REVIEW_RUN),
            contract.RunStatuses(contract.REVIEW_RUN, {"REV-001": "open"}),
        ]))

    def test_a_claim_is_judged_by_the_next_review_only(self) -> None:
        self.assertEqual({"REV-001": 1}, contract.claimed_fix_survivals([
            _comment(_triage(1), "#### [REV-001] · high · resolved · valid · blocks:yes"),
            _comment(_review(2), "#### [REV-001] · high · open · valid · blocks:yes"),
            _comment(_review(3), "#### [REV-001] · high · open · valid · blocks:yes"),
        ]))

    def test_open_with_a_valid_disposition_is_no_claim(self) -> None:
        self.assert_not_a_survival(
            _comment(_triage(1), "#### [REV-001] · high · open · valid · blocks:yes"),
            _comment(_review(2), "#### [REV-001] · high · open · valid · blocks:yes"),
        )

    def test_not_applicable_with_an_incorrect_disposition_is_a_claim(self) -> None:
        self.assertEqual({"REV-001": 1}, contract.claimed_fix_survivals([
            _comment(_triage(1),
                     "#### [REV-001] · high · not_applicable · incorrect · blocks:yes"),
            _comment(_review(2), "#### [REV-001] · high · open · incorrect · blocks:yes"),
        ]))

    def test_the_last_header_of_a_run_is_its_position(self) -> None:
        self.assert_not_a_survival(
            _comment(_triage(1),
                     "#### [REV-001] · high · resolved · valid · blocks:yes",
                     "#### [REV-001] · high · open · valid · blocks:yes"),
            _comment(_review(2), "#### [REV-001] · high · open · valid · blocks:yes"),
        )

    def test_legacy_headers_and_untriaged_dispositions_are_read(self) -> None:
        self.assertEqual({"REV-001": 1}, contract.claimed_fix_survivals([
            _comment(_triage(1), "#### [REV-001] · high · resolved · - · blocks:yes"),
            _comment(_review(2), "#### [REV-001] · high · open · blocks:yes"),
        ]))

    def test_a_comment_that_is_not_one_run_is_skipped(self) -> None:
        self.assertEqual({"REV-001": 1}, contract.claimed_fix_survivals([
            _comment(_triage(1), "#### [REV-001] · high · resolved · valid · blocks:yes"),
            contract.parse_comment("#### [REV-001] · high · open · valid · blocks:yes"),
            _comment(_review(2), "#### [REV-001] · high · open · valid · blocks:yes"),
        ]))

    def test_findings_are_counted_per_id(self) -> None:
        self.assertEqual({"REV-002": 1}, contract.claimed_fix_survivals([
            _comment(_triage(1),
                     "#### [REV-001] · high · resolved · valid · blocks:yes",
                     "#### [REV-002] · low · resolved · valid · blocks:no"),
            _comment(_review(2),
                     "#### [REV-001] · high · resolved · valid · blocks:yes",
                     "#### [REV-002] · low · open · valid · blocks:no"),
        ]))

    def test_the_pr_74_history_as_provider_comments_counts_two_survivals(self) -> None:
        """REV-003: real comments republish earlier run lines, and one run spans comments."""
        leak = "#### [REV-001] · high · {} · valid · blocks:yes — Leak"
        history = [
            _comment(_review(1), leak.format("open")),
            _comment(_triage(1), leak.format("open")),
            _comment("\n".join([_review(1), _triage(1), _review(2)]), leak.format("open")),
            _comment(_triage(2), leak.format("open")),
            # The same run's summary: no new run line, republishes the claim.
            _comment("\n".join([_review(1), _review(2), _triage(1), _triage(2)]),
                     leak.format("resolved")),
            _comment("\n".join([_review(1), _triage(1), _review(2), _triage(2),
                                 _review(3)]), leak.format("open")),
            _comment(_triage(3), leak.format("open")),
            _comment("\n".join([_review(1), _review(2), _review(3), _triage(1),
                                 _triage(2), _triage(3)]), leak.format("not_applicable")),
            _comment("\n".join([_review(1), _triage(1), _review(2), _triage(2),
                                 _review(3), _triage(3), _review(4)]), leak.format("open")),
            _comment(_triage(4), leak.format("not_applicable")),
            _comment("\n".join([_review(n) for n in range(1, 6)]
                                + [_triage(n) for n in range(1, 5)]),
                     leak.format("not_applicable")),
        ]

        # The last review accepted the disposition and cleared the contest.
        self.assertEqual({}, contract.claimed_fix_survivals(history))
        self.assertEqual(
            [("review", "open"), ("resolution", "open"), ("review", "open"),
             ("resolution", "resolved"), ("review", "open"),
             ("resolution", "not_applicable"), ("review", "open"),
             ("resolution", "not_applicable"), ("review", "not_applicable")],
            [(run.kind, run.statuses["REV-001"])
             for run in contract.comment_runs(history)])

    def test_new_run_lines_of_both_kinds_are_not_placed(self) -> None:
        self.assertEqual([], contract.comment_runs([
            _comment("\n".join([_review(1), _triage(1)]),
                     "#### [REV-001] · high · resolved · valid · blocks:yes"),
        ]))

    def test_mixed_inputs_are_refused(self) -> None:
        with self.assertRaises(contract.ContractError):
            contract.claimed_fix_survivals([
                _comment(_triage(1), "#### [REV-001] · high · resolved · valid · blocks:yes"),
                contract.RunStatuses(contract.REVIEW_RUN, {"REV-001": "open"}),
            ])

    def test_structured_runs_use_the_same_definition(self) -> None:
        self.assertEqual({"REV-001": 1}, contract.claimed_fix_survivals([
            contract.RunStatuses(contract.RESOLUTION_RUN, {"REV-001": "resolved"}),
            contract.RunStatuses(contract.REVIEW_RUN, {"REV-001": "open"}),
        ]))


class CommentRunHistoryTests(unittest.TestCase):
    """The history a resume seeds the ladder with, and why it can be unreadable."""

    def comment(self, body, *, author="reviewer", identifier="1"):
        return contract.ProviderComment(author=author, body=body, id=identifier)

    def history(self, *comments, trusted=("Reviewer",)):
        return contract.comment_run_history(comments, trusted_authors=trusted)

    def test_triage_cannot_reopen_a_reviewed_fix_without_a_failing_reproduction(self):
        reviewed = self.comment(_review(1) + "\n" + CURRENT_HEADER)
        triage = _triage(1) + "\n" + LEGACY_HEADER
        outcome = {"id": "REV-004", "status": "open"}
        for evidence, expected in ((None, "resolved"),
                                   ({"command": "test", "exit_code": 1,
                                     "observed": "assertion failed"}, "open")):
            with self.subTest(evidence=evidence):
                receipt = receipt_line(stage="resolve", status="PARTIALLY_RESOLVED",
                                       finding_outcomes=[dict(outcome, reproduction=evidence)])
                record = contract.recover_comment_history(
                    [reviewed, self.comment(triage + "\n" + receipt, identifier="2")],
                    trusted_authors=["reviewer"])
                self.assertEqual(expected, record.findings[0].status)

    def test_blocked_runtime_and_manual_legacy_duplicate_remain_separate(self) -> None:
        blocked = self.comment("\n".join([
            _review(2), receipt_line("attempt-blocked", status="BLOCKED")]))
        attribution = _review(2).split("[", 1)[1].split("]", 1)[0]
        manual_line = _review(2).replace("senior_reviewer", "manual")
        manual = self.comment("\n".join([
            manual_line, "#### [REV-001] · high · open · - · blocks:yes",
            f"- REV-001 ← {attribution}",
        ]), identifier="2")
        recovered = contract.recover_comment_history([blocked, manual], trusted_authors=["reviewer"])

        self.assertEqual([attribution, attribution], [run.id for run in recovered.review_runs])
        self.assertEqual({"REV-001": attribution}, recovered.attribution)
        self.assertIn(f"comment 2 published duplicate review run {attribution}",
                      recovered.recovery_notes)
        self.assertEqual([{}, {"REV-001": "open"}],
                         [run.statuses for run in self.history(blocked, manual)])

    def test_concurrent_manual_processes_allocate_distinct_ids(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        command = [sys.executable, str(ROOT / "scripts" / "review_run_id.py")]
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(
                lambda _: subprocess.check_output(command, text=True).strip(), range(16)))
        self.assertEqual(len(ids), len(set(ids)))
        for run_id in ids:
            self.assertRegex(run_id, r"^CCR-[0-9a-f]{32}$")

    def test_published_comments_fold_into_runs_with_untrusted_ones_ignored(self) -> None:
        runs = self.history(
            self.comment("\n".join([_review(1), "#### [REV-001] · high · open · - · blocks:yes"])),
            self.comment("Thanks!", identifier="2"),
            self.comment("\n".join([_review(9), "#### [REV-001] · high · resolved · - · blocks:yes"]),
                         author="bot", identifier="3"),
            self.comment("\n".join([_triage(1),
                                    "#### [REV-001] · high · resolved · valid · blocks:yes"]),
                         identifier="4"),
            self.comment("\n".join([_review(2), "#### [REV-001] · high · open · valid · blocks:yes"]),
                         identifier="5"),
        )

        self.assertEqual(
            [("review", "open"), ("resolution", "resolved"), ("review", "open")],
            [(run.kind, run.statuses["REV-001"]) for run in runs])
        self.assertEqual({"REV-001": 1}, contract.claimed_fix_survivals(runs))

    def test_no_contract_comment_is_an_empty_history(self) -> None:
        self.assertEqual([], self.history())
        self.assertEqual([], self.history(self.comment("Only prose.", author="bot")))

    def test_a_continuation_comment_updates_its_run(self) -> None:
        runs = self.history(
            self.comment("\n".join([_triage(1),
                                    "#### [REV-001] · high · open · valid · blocks:yes"])),
            self.comment("\n".join([_triage(1),
                                    "#### [REV-001] · high · resolved · valid · blocks:yes"]),
                         identifier="2"),
        )

        self.assertEqual([("resolution", "resolved")],
                         [(run.kind, run.statuses["REV-001"]) for run in runs])

    def test_a_legacy_comment_without_a_run_line_is_skipped(self) -> None:
        legacy = self.comment("#### [REV-001] · high · resolved · blocks:yes — Leak",
                              identifier="45")
        later = [self.comment("\n".join([_review(1),
                                         "#### [REV-001] · high · open · - · blocks:yes"]),
                              identifier="46")]

        self.assertEqual([], self.history(legacy))
        runs = self.history(legacy, *later)

        self.assertEqual([("review", "open")],
                         [(run.kind, run.statuses["REV-001"]) for run in runs])

    def test_every_unreadable_case_names_the_comment(self) -> None:
        orphan = "#### [REV-001] · high · resolved · valid · blocks:yes"
        both = "\n".join([_review(1), _triage(1), orphan])
        cases = {
            "no trusted author": ((self.comment("x"),), (), "trusted author"),
            "missing author": ((self.comment("x", author=None, identifier="42"),),
                               ("reviewer",), "comment 42 carries no author metadata"),
            "blank author": ((self.comment("x", author=" ", identifier="43"),),
                             ("reviewer",), "comment 43 carries no author metadata"),
            "malformed": ((self.comment("#### [CCR-1] · only", identifier="44"),),
                          ("reviewer",), "comment 44 from trusted author"),
            "both kinds": ((self.comment(both, identifier="46"),),
                           ("reviewer",), "comment 46 from trusted author 'reviewer' cannot be placed"),
            "no id": ((self.comment(both, identifier=None),),
                      ("reviewer",), "comment #1 from trusted author"),
        }
        for name, (comments, trusted, message) in cases.items():
            with self.subTest(name):
                with self.assertRaises(contract.ContractError) as caught:
                    contract.comment_run_history(comments, trusted_authors=trusted)
                self.assertIn(message, str(caught.exception))


class RoundDeltaCommentTests(unittest.TestCase):
    def test_round_delta_layout_is_in_every_template_and_the_owning_docs(self) -> None:
        paths = [
            ROOT / "skills/cc-resolve-comments/SKILL.md",
            ROOT / "skills/cc-rereview/SKILL.md",
            ROOT / "skills/cc-initial-review/SKILL.md",
            ROOT / "docs/review-cycle.md",
        ]
        for path in paths:
            with self.subTest(path=path.name):
                content = " ".join(path.read_text(encoding="utf-8").split())
                self.assertIn("latest", content)
                self.assertIn("run line", content)
                self.assertIn("cause, fix, and test", content)
                self.assertIn("count line", content)
                self.assertIn("<details>", content)
                self.assertIn("at or below 1,200 characters", content)
                if path in paths[1:]:
                    self.assertIn("review_run_id.py", content)

    def test_multi_round_collapsed_history_keeps_receipts_and_findings_parseable(self) -> None:
        review_receipt = receipt_line(
            "attempt-review", stage="review", status="CHANGES_REQUESTED",
            finding_outcomes=[{"id": "REV-001", "status": "open"}],
            plan_id="plan-cycle-test", revision=5, digest="a" * 64,
        )
        resolve_receipt = receipt_line(
            "attempt-resolve", stage="resolve", status="RESOLVED",
            finding_outcomes=[{"id": "REV-001", "status": "resolved"}],
            plan_id="plan-cycle-test", revision=5, digest="a" * 64,
        )
        first = "\n".join([
            _review(1),
            "#### [REV-001] · high · open · - · blocks:yes — Validate input",
            review_receipt,
        ])
        latest = "\n".join([
            _triage(1),
            "REV-001: cause: missing validation; fix: validate input; test: regression passes",
            "REV-002: unchanged; regression check passes",
            "<details>",
            "<summary>Full round history</summary>",
            _review(1),
            "#### [REV-001] · high · open · - · blocks:yes — Validate input",
            "#### [REV-002] · medium · open · valid · blocks:no — Clarify output",
            "#### [REV-001] · high · resolved · valid · blocks:yes — Validate input",
            resolve_receipt,
            "Verification table and environment details.",
            "</details>",
        ])
        comments = [
            contract.ProviderComment("review-bot", first, id="review-1"),
            contract.ProviderComment("review-bot", latest, id="resolve-1"),
        ]

        history = contract.comment_run_history(
            comments, trusted_authors={"review-bot"})
        findings = contract.recover_comment_history(
            comments, trusted_authors={"review-bot"})
        receipts, problems = contract.read_stage_evidence("\n".join([first, latest]))

        self.assertEqual(["review", "resolution"],
                         [run.kind for run in history])
        self.assertEqual("resolved", history[-1].statuses["REV-001"])
        finding = findings.finding("REV-001")
        assert finding is not None
        self.assertEqual("resolved", finding.status)
        self.assertEqual("valid", finding.disposition)
        self.assertEqual(["attempt-review", "attempt-resolve"],
                         [receipt["attempt_id"] for receipt in receipts])
        self.assertEqual([5, 5], [receipt["revision"] for receipt in receipts])
        self.assertEqual([], problems)

    def test_visible_budget_applies_to_staged_comments_not_legacy_history(self) -> None:
        comment = "\n".join([
            _triage(1),
            "RESOLVED · 1 finding changed",
            "REV-001: cause: missing validation; fix: validate input; test: regression passes",
            "REV-002–016: unchanged, regression check passes",
            "Security: no change",
            "CI: pending on the published head",
            "<details>",
            "Full verification and finding history.",
            "</details>",
        ])

        contract.validate_staged_triage_comment(comment)
        too_long = "x" * (contract.VISIBLE_COMMENT_CHARACTER_BUDGET + 1)
        with self.assertRaisesRegex(contract.ContractError, "visible comment"):
            contract.validate_staged_triage_comment("\n".join([_triage(1), too_long]))

        legacy = "\n".join([_triage(1), "x" * (contract.VISIBLE_COMMENT_CHARACTER_BUDGET + 1)])
        contract.validate_triage_comment(legacy)


if __name__ == "__main__":
    unittest.main()
