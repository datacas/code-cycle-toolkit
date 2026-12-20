from __future__ import annotations

import json
import sys
import sqlite3
import tempfile
import unittest
import unittest.mock
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import executors as ex  # noqa: E402
import harness  # noqa: E402
import router  # noqa: E402
import telemetry as tm  # noqa: E402


class TelemetryTestCase(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = Path(temporary.name)
        self.store = tm.Telemetry(self.dir / "telemetry.sqlite")

    def cycle(self, task, implementer="cheap_coder", review_status="CHANGES_REQUESTED"):
        self.store.record_stage("repo", task, "implement", profile=implementer,
                                status="IMPLEMENTED")
        self.store.record_stage("repo", task, "review", profile="senior_reviewer",
                                status=review_status)


class StorageTests(TelemetryTestCase):
    def test_it_lives_outside_any_repository(self) -> None:
        self.assertFalse(str(tm.default_database_path()).startswith(str(ROOT)))

    def test_a_stage_needs_its_identifiers(self) -> None:
        for args in (("", "t", "implement"), ("r", "", "implement"), ("r", "t", "")):
            with self.subTest(args=args):
                with self.assertRaises(tm.TelemetryError):
                    self.store.record_stage(*args)

    def test_allowed_payload_fields_are_kept(self) -> None:
        self.store.record_stage("repo", "t1", "implement",
                                profile="cheap_coder", tokens_in=1234, findings_high=2)

        row = self.store.rows("repo")[0]

        self.assertEqual("cheap_coder", row["profile"])
        self.assertEqual(1234, row["payload"]["tokens_in"])
        self.assertEqual(2, row["payload"]["findings_high"])

    def test_a_credential_cannot_be_persisted(self) -> None:
        """The no-secrets promise is enforced, not asserted in a docstring."""
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "t1", "implement", credential="TOP-SECRET")

        self.assertEqual([], self.store.rows())

    def test_prose_cannot_be_persisted(self) -> None:
        for field in ("transcript", "prompt", "summary", "diff", "reason"):
            with self.subTest(field=field):
                with self.assertRaises(tm.TelemetryError):
                    self.store.record_stage("repo", "t1", "implement", **{field: "some prose"})

    def test_an_unknown_field_is_refused_by_name_not_dropped(self) -> None:
        """Dropping silently would lose an observation the caller believed it
        had recorded; refusing says which field and where to add it."""
        with self.assertRaises(tm.TelemetryError) as raised:
            self.store.record_stage("repo", "t1", "implement", whatever=1)

        self.assertIn("whatever", str(raised.exception))
        self.assertIn("FIELD_SPECS", str(raised.exception))

    def test_a_short_secret_in_a_numeric_field_is_refused(self) -> None:
        """A string is not safe because it is short: TOP-SECRET is ten characters."""
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "t1", "implement", tokens_in="TOP-SECRET")

        self.assertEqual([], self.store.rows())

    def test_a_container_under_an_allowed_key_is_refused(self) -> None:
        """An approved key does not make its contents approved; prose just
        moves one level down."""
        for value in ({"transcript": "private prose"}, ["prose"], ("prose",), b"prose"):
            with self.subTest(value=type(value).__name__):
                with self.assertRaises(tm.TelemetryError):
                    self.store.record_stage("repo", "t1", "implement", cost_usd=value)

    def test_a_token_field_is_a_closed_vocabulary_not_short_text(self) -> None:
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "t1", "implement", security_gate_half="secret")

        self.store.record_stage("repo", "t1", "implement", security_gate_half="deterministic")
        self.assertEqual("deterministic", self.store.rows()[0]["payload"]["security_gate_half"])

    def test_runtime_owned_verification_stage_can_be_recorded(self) -> None:
        self.store.record_stage(
            "repo", "t1", "review", profile="runtime", status="IMPLEMENTED"
        )

        row = self.store.rows("repo")[0]
        self.assertEqual("runtime", row["profile"])
        self.assertEqual("IMPLEMENTED", row["status"])


    def test_local_resolution_stop_reasons_are_recordable(self) -> None:
        reasons = (
            "local_prepared",
            "candidate_mismatch",
            "candidate_state_missing",
            "publication_reconciliation",
        )
        for index, reason in enumerate(reasons):
            self.store.record_stage(
                "repo", f"local-resolution-{index}", "resolve", stop_reason=reason
            )

        rows = self.store.rows("repo")
        self.assertEqual(reasons, tuple(row["payload"]["stop_reason"] for row in rows))

    def test_each_kind_accepts_only_its_own_shape(self) -> None:
        bad = {"findings_high": 1.5, "cost_usd": "0.10", "security_audit_ran": 1,
               "iterations": True}
        for key, value in bad.items():
            with self.subTest(key=key):
                with self.assertRaises(tm.TelemetryError):
                    self.store.record_stage("repo", "t1", "implement", **{key: value})

    def test_the_well_formed_values_are_kept(self) -> None:
        self.store.record_stage("repo", "t1", "implement", tokens_in=1234, cost_usd=0.1,
                                security_audit_ran=True, security_gate_half="both")

        payload = self.store.rows()[0]["payload"]

        self.assertEqual(1234, payload["tokens_in"])
        self.assertEqual(0.1, payload["cost_usd"])
        self.assertIs(True, payload["security_audit_ran"])
        self.assertEqual("both", payload["security_gate_half"])

    def test_forecasts_are_typed_bounded_outcomes_and_never_pre_routing_signals(self) -> None:
        fields = {
            "forecast_changed_files_count": 4,
            "forecast_changed_lines_estimate": 180,
            "forecast_has_tests": True,
            "forecast_touches_dependencies": False,
            "forecast_touches_database": False,
            "forecast_touches_auth": False,
            "forecast_touches_api": True,
            "forecast_touches_migrations": False,
            "forecast_touches_ci": False,
        }
        self.store.record_stage("repo", "forecast", "implement", record_kind="verdict", **fields)
        payload = self.store.rows()[0]["payload"]

        self.assertEqual(fields, {key: payload[key] for key in fields})
        self.assertTrue(set(fields) <= tm.OUTCOME_FIELDS["verdict"])
        self.assertTrue(set(fields).isdisjoint(
            set().union(*tm.PRE_ROUTING_SIGNALS.values())))
        for bad in ("four", tm._UPPER_COUNT + 1):
            with self.subTest(value=bad), self.assertRaises(tm.TelemetryError):
                self.store.record_stage("repo", "bad-forecast", "implement",
                                        forecast_changed_files_count=bad)

    def test_none_is_allowed_as_an_absent_measurement(self) -> None:
        self.store.record_stage("repo", "t1", "implement", cost_usd=None)

        self.assertIsNone(self.store.rows()[0]["payload"]["cost_usd"])

    def test_routing_reasons_are_reduced_to_a_count(self) -> None:
        """The reasons are prose and belong in the published comment."""
        target = router.parse_target("codex:openai/gpt-6-luna high")
        decision = router.RoutingDecision(
            "cheap_coder", target, router.RoutingMode.PRODUCTION,
            reasons=("difficulty below 3", "codex is ready"),
        )
        result = ex.DispatchResult(ex.DispatchOutcome.SUCCEEDED, "codex", target)

        self.store.record_dispatch("repo", "t1", "implement", decision, result)
        payload = self.store.rows()[0]["payload"]

        self.assertEqual(2, payload["routing_reason_count"])
        self.assertNotIn("routing_reasons", payload)
        self.assertNotIn("difficulty below 3", json.dumps(payload))

    def test_every_row_carries_its_schema_version(self) -> None:
        self.store.record_stage("repo", "t1", "implement")

        self.assertEqual(tm.SCHEMA_VERSION, self.store.rows()[0]["schema_version"])

    def test_schema_17_validates_resolve_escalation_and_reads_legacy_defaults(self) -> None:
        self.store.record_stage(
            "repo", "resolve", "resolve", record_kind="dispatch",
            escalated=True, escalation_finding_ids=["REV-001"],
            escalation_acceptance="accepted",
        )
        payload = self.store.rows()[0]["payload"]
        self.assertEqual(["REV-001"], payload["escalation_finding_ids"])
        self.assertEqual("accepted", payload["escalation_acceptance"])

        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage(
                "repo", "bad", "resolve", escalation_finding_ids=["REV-001", "REV-001"])
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage(
                "repo", "bad", "resolve", escalation_finding_ids=["private prose"])

        with unittest.mock.patch.object(tm, "SCHEMA_VERSION", 16):
            self.store.record_stage("repo", "legacy", "resolve", record_kind="dispatch")
        legacy = self.store.rows()[1]
        self.assertEqual(16, legacy["schema_version"])
        self.assertFalse(legacy["payload"]["escalated"])
        self.assertEqual([], legacy["payload"]["escalation_finding_ids"])

    def test_quota_exhaustion_is_scoped_expires_and_clears_by_model(self) -> None:
        expiry = self.store.record_quota_exhaustion(
            "repo", "codex", "gpt-6.1-sol", "quota exhausted; reset at 9:46 PM",
        )
        self.assertTrue(expiry)
        self.store.record_quota_exhaustion("other-repo", "codex", "gpt-6.1-sol")
        self.store.record_quota_exhaustion("repo", "codex", "gpt-6.1-sol-mini")

        active = self.store.active_quota_exhaustions("repo")
        self.assertEqual({"gpt-6.1-sol", "gpt-6.1-sol-mini"},
                         {row["model"] for row in active})
        self.assertEqual(1, next(row["reset_reported"] for row in active
                                 if row["model"] == "gpt-6.1-sol"))
        self.store.clear_quota_exhaustion("repo", "codex", "gpt-6.1-sol")
        self.assertEqual({"gpt-6.1-sol-mini"},
                         {row["model"] for row in self.store.active_quota_exhaustions("repo")})

    def test_quota_without_a_reported_reset_uses_a_fallback_window(self) -> None:
        from datetime import datetime, timezone

        now = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)
        expiry, reported = tm.Telemetry.quota_expiry("quota exceeded", now)
        self.assertFalse(reported)
        self.assertEqual("2026-10-27T12:30:00+00:00", expiry)

        compact_expiry, compact_reported = tm.Telemetry.quota_expiry(
            "quota exceeded; reset at 9:46PM", now,
        )
        self.assertTrue(compact_reported)
        self.assertNotEqual("2026-10-27T12:30:00+00:00", compact_expiry)

    def test_expired_quota_record_makes_the_target_eligible_again(self) -> None:
        self.store.record_quota_exhaustion("repo", "codex", "gpt-6-luna")
        connection = sqlite3.connect(self.store.path)
        try:
            with connection:
                connection.execute(
                    "UPDATE quota_exhaustions SET expires_at=? WHERE repo_id=?",
                    ("2000-01-01T00:00:00+00:00", "repo"),
                )
        finally:
            connection.close()

        self.assertEqual([], self.store.active_quota_exhaustions("repo"))

    def test_it_reopens_without_losing_rows(self) -> None:
        self.store.record_stage("repo", "t1", "implement")

        reopened = tm.Telemetry(self.dir / "telemetry.sqlite")

        self.assertEqual(1, len(reopened.rows()))

    def test_rows_filter_by_repository_and_task(self) -> None:
        self.store.record_stage("a", "t1", "implement")
        self.store.record_stage("b", "t2", "implement")

        self.assertEqual(1, len(self.store.rows("a")))
        self.assertEqual(1, len(self.store.rows(task_id="t2")))
        self.assertEqual(2, len(self.store.rows()))


class ColumnBoundaryTests(TelemetryTestCase):
    """A promoted column is not safer than a payload key; it is another door.

    This boundary was breached three times, and every time the fix covered the
    door that had just been pointed out.
    """

    def test_a_secret_cannot_arrive_through_a_promoted_column(self) -> None:
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "task", "review", status="TOP-SECRET")

        self.assertEqual([], self.store.rows())

    def test_prose_cannot_arrive_through_a_promoted_column(self) -> None:
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "task", "review", skill="private prose here")

    def test_a_key_shaped_value_cannot_arrive_as_a_profile(self) -> None:
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "task", "review", profile="sk-live-abc123")

    def test_an_over_long_value_cannot_arrive_through_a_column(self) -> None:
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "task", "review", effort="y" * 300)

    def test_an_identifier_with_whitespace_is_refused(self) -> None:
        """A reference has no spaces; prose does."""
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "my secret token here", "review")

    def test_an_over_long_identifier_is_refused(self) -> None:
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "t" * 300, "review")

    def test_every_column_is_covered_by_the_same_table(self) -> None:
        """No column may be exempt, which is how the last three breaches happened."""
        uncovered = sorted(set(tm._COLUMNS) - set(tm.FIELD_SPECS))

        self.assertEqual([], uncovered)

    def test_well_formed_values_still_pass(self) -> None:
        self.store.record_stage("repo", "task-1", "review", status="APPROVED",
                                profile="senior_reviewer", skill="cc-initial-review",
                                executor="claude", provider="anthropic", effort="high",
                                model_requested="claude-opus-5-5")

        row = self.store.rows()[0]

        self.assertEqual("APPROVED", row["status"])
        self.assertEqual("claude-opus-5-5", row["model_requested"])


class IdentifierBoundaryTests(TelemetryTestCase):
    """A model name and a credential have the same shape."""

    def test_a_credential_prefix_is_refused_in_any_identifier(self) -> None:
        for value in ("sk-live-abc123", "ghp_abc123", "AKIAIOSFODNN7", "xoxb-1-2",
                      "glpat-abc", "-----BEGIN RSA"):
            with self.subTest(value=value):
                with self.assertRaises(tm.TelemetryError):
                    self.store.record_stage(value, "task", "implement")

    def test_a_credential_shaped_model_is_refused(self) -> None:
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "task", "implement",
                                    model_requested="sk-live-abc123")

        self.assertEqual([], self.store.rows())

    def test_a_model_must_be_one_this_toolkit_knows(self) -> None:
        """The closed set is the only real guarantee: no grammar separates
        gpt-6-luna from sk-live-abc123."""
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "task", "implement",
                                    model_requested="some-unknown-model")

    def test_the_known_models_come_from_the_router_profiles(self) -> None:
        self.assertIn("gpt-6-luna", tm.known_models())
        self.assertIn("claude-opus-5-5", tm.known_models())

    def test_the_model_check_survives_a_package_qualified_import(self) -> None:
        """A guarantee that depends on import topology is not a guarantee."""
        import importlib, subprocess, sys

        script = (
            "import sys, tempfile; sys.path.insert(0, %r)\n"
            "from pathlib import Path\n"
            "from scripts.telemetry import Telemetry, TelemetryError\n"
            "with tempfile.TemporaryDirectory() as d:\n"
            "    t = Telemetry(Path(d)/'t.sqlite')\n"
            "    try:\n"
            "        t.record_stage('repo','task','implement', model_requested='some-unknown-model')\n"
            "        print('ACCEPTED')\n"
            "    except TelemetryError:\n"
            "        print('REFUSED')\n"
        ) % str(ROOT)

        out = subprocess.run([sys.executable, "-c", script], capture_output=True,
                             text=True, cwd=str(ROOT))

        self.assertEqual("REFUSED", out.stdout.strip(), out.stderr)

    def test_an_unavailable_model_set_refuses_rather_than_waves_through(self) -> None:
        """A check that switches itself off when it cannot run is not a check."""
        original = tm._KNOWN_MODELS_CACHE
        broken = [lambda: (_ for _ in ()).throw(RuntimeError("no router"))]
        self.addCleanup(setattr, tm, "_KNOWN_MODELS_CACHE", original)
        tm._KNOWN_MODELS_CACHE = None

        with unittest.mock.patch.object(tm, "_router_flat", broken[0]), \
             unittest.mock.patch.object(tm, "_router_packaged", broken[0]):
            with self.assertRaises(tm.TelemetryError):
                self.store.record_stage("repo", "task", "implement",
                                        model_requested="gpt-6-luna")

    def test_a_reference_grammar_rejects_what_a_selector_never_contains(self) -> None:
        for value in ("has space", "tab\there", "new\nline", "quote'inside", "<angle>"):
            with self.subTest(value=value):
                with self.assertRaises(tm.TelemetryError):
                    self.store.record_stage(value, "task", "implement")

    def test_real_selectors_still_pass(self) -> None:
        for repo, task in (("owner/api", "API-055"),
                           ("org-name/service", "156"),
                           ("workspace/repo", "ENG-123")):
            with self.subTest(repo=repo):
                self.store.record_stage(repo, task, "implement",
                                        model_requested="gpt-6-luna")

        self.assertEqual(3, len(self.store.rows()))

    def test_configured_models_are_scoped_to_the_telemetry_instance(self) -> None:
        first = tm.Telemetry(self.dir / "first.sqlite",
                             known_models={"gpt-repository-one"})
        second = tm.Telemetry(self.dir / "second.sqlite",
                              known_models={"gpt-repository-two"})

        first.record_stage("repo-one", "task", "implement",
                           model_requested="gpt-repository-one")
        second.record_stage("repo-two", "task", "implement",
                            model_requested="gpt-repository-two")

        with self.assertRaises(tm.TelemetryError):
            first.record_stage("repo-one", "other", "implement",
                               model_requested="gpt-repository-two")
        with self.assertRaises(tm.TelemetryError):
            second.record_stage("repo-two", "other", "implement",
                               model_requested="gpt-repository-one")

    def test_repository_model_additions_are_scoped_on_a_shared_store(self) -> None:
        self.store.add_known_models("repo-one", {"gpt-repository-one"})

        self.store.record_stage("repo-one", "task", "implement",
                                model_requested="gpt-repository-one")

        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo-two", "task", "implement",
                                    model_requested="gpt-repository-one")

    def test_validate_reference_accepts_an_injected_model_set(self) -> None:
        self.assertEqual(
            "gpt-repository-one",
            tm.validate_reference(
                "model_requested", "gpt-repository-one",
                model_names={"gpt-repository-one"},
            ),
        )


class FirstPassRateTests(TelemetryTestCase):
    """The number router.estimate_cost currently guesses at 0.0."""

    def test_too_few_observations_is_not_a_rate(self) -> None:
        for i in range(3):
            self.cycle(f"t{i}", review_status="APPROVED")

        rate = self.store.first_pass_rate("repo")

        self.assertFalse(rate.known)
        self.assertIsNone(rate.value)
        self.assertEqual(3, rate.observations)
        self.assertIn("fewer than", rate.explain())

    def test_unknown_and_zero_do_not_look_alike(self) -> None:
        """A silent hardening from three runs into a routing constant is worse
        than the honest constant it replaces."""
        few = self.store.first_pass_rate("repo")
        for i in range(10):
            self.cycle(f"t{i}", review_status="CHANGES_REQUESTED")
        measured = self.store.first_pass_rate("repo")

        self.assertIsNone(few.value)
        self.assertEqual(0.0, measured.value)
        self.assertTrue(measured.known)

    def test_a_measured_rate_counts_first_reviews(self) -> None:
        for i in range(6):
            self.cycle(f"t{i}", review_status="APPROVED")
        for i in range(6, 10):
            self.cycle(f"t{i}", review_status="CHANGES_REQUESTED")

        rate = self.store.first_pass_rate("repo")

        self.assertEqual(0.6, rate.value)
        self.assertEqual(10, rate.observations)

    def test_only_the_first_review_of_a_task_counts(self) -> None:
        for i in range(10):
            self.cycle(f"t{i}", review_status="CHANGES_REQUESTED")
        # later iterations approving does not turn a first failure into a pass
        for i in range(10):
            self.store.record_stage("repo", f"t{i}", "review", iteration=1,
                                    profile="senior_reviewer", status="APPROVED")

        self.assertEqual(0.0, self.store.first_pass_rate("repo").value)

    def test_a_resumed_cycle_is_not_a_first_pass(self) -> None:
        """A cycle that resumed a change request reviews an earlier run's
        work, so its review is not that implementation's first pass."""
        for i in range(10):
            self.store.record_stage("repo", f"t{i}", "implement", profile="cheap_coder")
            self.store.record_stage("repo", f"t{i}", "review", profile="senior_reviewer",
                                    status="APPROVED", started_from="review")
        self.assertEqual(0, self.store.first_pass_rate("repo").observations)

        for i in range(10):
            self.store.record_stage("repo", f"t{i}", "review", profile="senior_reviewer",
                                    status="CHANGES_REQUESTED", started_from="implement")
        self.assertEqual(0.0, self.store.first_pass_rate("repo").value)

    def test_started_from_is_a_closed_vocabulary(self) -> None:
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "t1", "review", started_from="deploy")

    def test_a_review_without_a_verdict_is_not_a_failed_first_pass(self) -> None:
        """An append-only API makes recording before the verdict ordinary, and
        counting that as a failure would poison the cost model."""
        for i in range(10):
            self.store.record_stage("repo", f"t{i}", "implement", profile="cheap_coder")
            self.store.record_stage("repo", f"t{i}", "review")           # no status yet
            self.store.record_stage("repo", f"t{i}", "review", iteration=1, status="APPROVED")

        rate = self.store.first_pass_rate("repo")

        self.assertEqual(1.0, rate.value)
        self.assertEqual(10, rate.observations)

    def test_a_pending_review_leaves_the_rate_unknown(self) -> None:
        for i in range(10):
            self.store.record_stage("repo", f"t{i}", "implement", profile="cheap_coder")
            self.store.record_stage("repo", f"t{i}", "review", status="IN_PROGRESS")

        rate = self.store.first_pass_rate("repo")

        self.assertFalse(rate.known)
        self.assertEqual(0, rate.observations)

    def test_an_unrecognised_status_cannot_be_recorded_at_all(self) -> None:
        """With a closed vocabulary the question moves earlier: an invented
        status is refused at write time rather than mis-counted at read time."""
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "t1", "review", status="SOMETHING_ELSE")

    def test_an_unreviewed_implementation_is_not_counted(self) -> None:
        """Nobody reviewed it, so it is not evidence that it would have passed."""
        for i in range(10):
            self.cycle(f"t{i}", review_status="APPROVED")
        self.store.record_stage("repo", "unreviewed", "implement", profile="cheap_coder")

        self.assertEqual(10, self.store.first_pass_rate("repo").observations)

    def test_a_review_without_an_implementation_is_not_counted_either(self) -> None:
        for i in range(10):
            self.cycle(f"t{i}", review_status="APPROVED")
        self.store.record_stage("repo", "orphan", "review", status="APPROVED")

        self.assertEqual(10, self.store.first_pass_rate("repo").observations)

    def parallel_first_pass(self, task: str, gate: str | None, *,
                            status: str = tm.AWAITING_CI_STATUS, head: str = "a" * 40,
                            gate_head: str | None = None) -> None:
        """#228: a clean first review whose CI gate on `gate_head` said `gate`."""
        cycle = f"cycle-{task}"
        self.store.record_stage("repo", task, "implement", profile="cheap_coder",
                                cycle_id=cycle)
        self.store.record_stage("repo", task, "review", status=status, cycle_id=cycle,
                                record_kind="verdict", reviewed_head_sha=head)
        if gate is not None:
            self.store.record_stage("repo", task, "coordinate", cycle_id=cycle,
                                    record_kind="ci", ci_mode="wait", ci_status=gate,
                                    ci_head_sha=gate_head or head)
        # A later rereview never counts as the first pass, whatever it says.
        self.store.record_stage("repo", task, "review", iteration=1, status="APPROVED",
                                cycle_id=cycle, record_kind="verdict")

    def test_a_clean_review_awaiting_ci_passes_on_the_ci_gate_of_its_own_sha(self) -> None:
        for i in range(6):
            self.parallel_first_pass(f"p{i}", tm.CI_PASSED)
        for i in range(4):
            self.parallel_first_pass(f"f{i}", (tm.CI_FAILED, tm.CI_SKIPPED,
                                               tm.NO_CI_CHECKS_FOUND)[i % 3])

        rate = self.store.first_pass_rate("repo")

        self.assertEqual(0.6, rate.value)
        self.assertEqual(10, rate.observations)

    def test_an_undecided_ci_gate_consumes_the_task_without_counting_it(self) -> None:
        for i, gate in enumerate((None, tm.CI_TIMEOUT, tm.CI_UNREADABLE, tm.CI_HEAD_MOVED)):
            self.parallel_first_pass(f"u{i}", gate)
        # A pass of another SHA says nothing about the reviewed one.
        self.parallel_first_pass("other", tm.CI_PASSED, gate_head="b" * 40)

        self.assertEqual(0, self.store.first_pass_rate("repo").observations)

    def test_an_approval_the_ci_gate_later_ruled_out_is_not_a_first_pass(self) -> None:
        for i in range(10):
            self.parallel_first_pass(f"a{i}", tm.CI_FAILED if i < 5 else None,
                                     status="APPROVED")

        self.assertEqual(0.5, self.store.first_pass_rate("repo").value)

    def test_the_ci_vocabulary_is_closed(self) -> None:
        for field, value in (("ci_status", "GREEN"), ("ci_mode", "poll"),
                             ("ci_policy", "eager"), ("ci_required_source", "guessed"),
                             ("final_ci_status", "OK"), ("record_kind", "checks")):
            with self.subTest(field=field):
                with self.assertRaises(tm.TelemetryError):
                    self.store.record_stage("repo", "t1", "coordinate", **{field: value})
        self.store.record_stage("repo", "t1", "review", status=tm.AWAITING_CI_STATUS,
                                reviewed_head_sha="a" * 40, checks_head_sha="a" * 40)
        with self.assertRaises(tm.TelemetryError):
            self.store.record_stage("repo", "t1", "review", reviewed_head_sha="a sha")

    def test_the_filter_names_the_implementer_not_the_reviewer(self) -> None:
        for i in range(10):
            self.cycle(f"cheap{i}", implementer="cheap_coder", review_status="CHANGES_REQUESTED")
        for i in range(10):
            self.cycle(f"deep{i}", implementer="deep_coder", review_status="APPROVED")

        self.assertEqual(0.0, self.store.first_pass_rate("repo", "cheap_coder").value)
        self.assertEqual(1.0, self.store.first_pass_rate("repo", "deep_coder").value)

    def test_repositories_are_measured_separately(self) -> None:
        for i in range(10):
            self.store.record_stage("a", f"t{i}", "implement", profile="cheap_coder")
            self.store.record_stage("a", f"t{i}", "review", status="APPROVED")
            self.store.record_stage("b", f"t{i}", "implement", profile="cheap_coder")
            self.store.record_stage("b", f"t{i}", "review", status="CHANGES_REQUESTED")

        self.assertEqual(1.0, self.store.first_pass_rate("a").value)
        self.assertEqual(0.0, self.store.first_pass_rate("b").value)

    def test_it_feeds_the_router_cost_model(self) -> None:
        for i in range(6):
            self.cycle(f"t{i}", review_status="APPROVED")
        for i in range(6, 10):
            self.cycle(f"t{i}", review_status="CHANGES_REQUESTED")
        rate = self.store.first_pass_rate("repo")

        measured = router.estimate_cost("cheap_coder", "senior_reviewer",
                                        first_pass_rate=rate.value)
        assumed = router.estimate_cost("cheap_coder", "senior_reviewer")

        self.assertLess(measured.total, assumed.total)


class DispatchRecordingTests(TelemetryTestCase):
    def decision_and_result(self, blocked_capability=None, used_fallback=False, read_only_mode=None):
        target = router.parse_target("codex:openai/gpt-6-luna high")
        decision = router.RoutingDecision(
            "cheap_coder", target, router.RoutingMode.PRODUCTION,
            used_fallback=used_fallback, reasons=("difficulty below 3",),
        )
        if blocked_capability:
            result = ex.DispatchResult(
                ex.DispatchOutcome.BLOCKED, "codex", target,
                missing_capability=blocked_capability,
                readiness_policy=ex.ReadinessPolicy.ATTEMPT,
                dispatched_from=ex.Availability.AUTHENTICATED,
            )
        else:
            result = ex.DispatchResult(
                ex.DispatchOutcome.SUCCEEDED, "codex", target,
                model_resolved="gpt-6-luna",
                readiness_policy=ex.ReadinessPolicy.ATTEMPT,
                dispatched_from=ex.Availability.AUTHENTICATED,
                artifacts=({"read_only_mode": read_only_mode} if read_only_mode else {}),
            )
        return decision, result

    def test_a_dispatch_is_recorded_from_the_objects_not_by_hand(self) -> None:
        decision, result = self.decision_and_result()

        self.store.record_dispatch("repo", "t1", "implement", decision, result)
        row = self.store.rows()[0]

        self.assertEqual("cheap_coder", row["profile"])
        self.assertEqual("codex", row["executor"])
        self.assertEqual("gpt-6-luna", row["model_requested"])
        self.assertEqual("gpt-6-luna", row["model_resolved"])
        self.assertEqual("succeeded", row["outcome"])
        self.assertEqual("attempt", row["readiness_policy"])
        self.assertEqual("authenticated", row["dispatched_from"])
        self.assertEqual(1, row["payload"]["routing_reason_count"])

    def test_read_only_mode_is_recorded_in_dispatch_payload(self) -> None:
        decision, result = self.decision_and_result(read_only_mode="detected")

        self.store.record_dispatch("repo", "t-review", "review", decision, result)

        self.assertEqual("detected", self.store.rows()[0]["payload"]["read_only_mode"])

    def test_a_fallback_is_visible_in_the_row(self) -> None:
        decision, result = self.decision_and_result(used_fallback=True)

        self.store.record_dispatch("repo", "t1", "implement", decision, result)

        self.assertEqual(1, self.store.rows()[0]["used_fallback"])

    def test_blocked_capabilities_are_counted_by_name(self) -> None:
        """One exhausted window read as evidence about a model cost a campaign."""
        for capability in ("operating_quota", "operating_quota", "folder_trust"):
            decision, result = self.decision_and_result(blocked_capability=capability)
            self.store.record_dispatch("repo", f"t-{capability}-{id(result)}",
                                       "implement", decision, result)

        self.assertEqual({"operating_quota": 2, "folder_trust": 1},
                         self.store.dispatch_failures("repo"))


class ModelDriftTests(TelemetryTestCase):
    def test_a_different_model_is_reported(self) -> None:
        self.store.record_stage("repo", "t1", "implement",
                                model_requested="gpt-6-luna", model_resolved="claude-sonnet-5")

        drift = self.store.model_drift("repo")

        self.assertEqual(1, len(drift))
        self.assertEqual("claude-sonnet-5", drift[0]["resolved"])

    def test_a_match_is_not_drift(self) -> None:
        self.store.record_stage("repo", "t1", "implement",
                                model_requested="gpt-6-luna", model_resolved="gpt-6-luna")

        self.assertEqual([], self.store.model_drift("repo"))

    def test_silence_is_not_counted_as_agreement(self) -> None:
        """Codex reports no model at all; calling that a match hides the point."""
        self.store.record_stage("repo", "t1", "implement",
                                model_requested="gpt-6-luna", model_resolved=None)

        self.assertEqual([], self.store.model_drift("repo"))

    def test_an_unrecognised_model_is_drift_without_persisting_its_name(self) -> None:
        self.store.record_stage("repo", "t1", "implement",
                                model_requested="gpt-6-luna",
                                model_resolved="gpt-fictional-9")

        row = self.store.rows("repo")[0]
        drift = self.store.model_drift("repo")

        self.assertIsNone(row["model_resolved"])
        self.assertEqual("mismatch_unrecognized",
                         row["payload"]["model_resolution"])
        self.assertNotIn("gpt-fictional-9", json.dumps(row))
        self.assertEqual(1, len(drift))
        self.assertIsNone(drift[0]["resolved"])
        self.assertEqual(1, self.store.summary("repo")["model_drift"])

    def test_legacy_rows_without_a_resolution_token_still_report_drift(self) -> None:
        self.store.record_stage(
            "repo", "legacy", "implement",
            model_requested="gpt-6-luna",
            model_resolved="claude-sonnet-5",
        )
        row_id = self.store.rows("repo")[0]["id"]
        with closing(self.store._connect()) as connection:
            connection.execute(
                "UPDATE stages SET payload = ? WHERE id = ?", ("{}", row_id)
            )

        drift = self.store.model_drift("repo")

        self.assertEqual(1, len(drift))
        self.assertEqual("claude-sonnet-5", drift[0]["resolved"])


class ModelResolutionTests(TelemetryTestCase):
    """The dispatch receipt maps to a closed observation token."""

    def record(self, resolved):
        target = router.parse_target("codex:openai/gpt-6-luna high")
        decision = router.RoutingDecision(
            "cheap_coder", target, router.RoutingMode.PRODUCTION,
        )
        outcome = (ex.DispatchOutcome.SUCCEEDED
                   if resolved in (None, target.model)
                   else ex.DispatchOutcome.CONTRACT_VIOLATION)
        result = ex.DispatchResult(outcome, "codex", target,
                                   model_resolved=resolved)
        self.store.record_dispatch("repo", "task", "implement", decision, result)
        return self.store.rows("repo")[0]

    def test_unreported_resolution(self) -> None:
        row = self.record(None)

        self.assertIsNone(row["model_resolved"])
        self.assertEqual("unreported", row["payload"]["model_resolution"])

    def test_omitting_the_resolved_model_records_unreported(self) -> None:
        self.store.record_stage(
            "repo", "task", "implement", model_requested="gpt-6-luna"
        )

        row = self.store.rows("repo")[0]

        self.assertEqual("unreported", row["payload"]["model_resolution"])

    def test_matched_resolution(self) -> None:
        row = self.record("gpt-6-luna")

        self.assertEqual("gpt-6-luna", row["model_resolved"])
        self.assertEqual("matched", row["payload"]["model_resolution"])

    def test_known_mismatch_resolution(self) -> None:
        row = self.record("claude-sonnet-5")

        self.assertEqual("claude-sonnet-5", row["model_resolved"])
        self.assertEqual("mismatch_known", row["payload"]["model_resolution"])
        self.assertEqual("contract_violation", row["outcome"])

    def test_unrecognised_mismatch_resolution_keeps_the_row(self) -> None:
        row = self.record("gpt-fictional-9")

        self.assertIsNone(row["model_resolved"])
        self.assertEqual("mismatch_unrecognized",
                         row["payload"]["model_resolution"])
        self.assertEqual("contract_violation", row["outcome"])
        self.assertNotIn("gpt-fictional-9", json.dumps(row))


class SummaryTests(TelemetryTestCase):
    def test_the_summary_says_what_is_not_known_yet(self) -> None:
        self.cycle("t1", review_status="APPROVED")

        summary = self.store.summary("repo")

        self.assertEqual(2, summary["stages"])
        self.assertEqual(1, summary["tasks"])
        self.assertIn("unknown", summary["first_pass_rate"])


class DispatchAttemptTests(TelemetryTestCase):
    def snapshot(self, profile="deep_coder", executor="codex"):
        return harness.build_harness_snapshot(
            role="implement", skill="cc-implement-issue", profile=profile,
            routing_strategy="fixed", readiness_policy="attempt", executor=executor,
            probe=None, profiles=None, root=ROOT,
        )

    def create_attempt(self, *, parent=None, relationship=None, executor="codex",
                       provider="openai", model_requested="gpt-6-luna", effort="max"):
        return self.store.create_dispatch_attempt(
            "repo", "task-119", "cycle-test", 1, "implement",
            executor=executor, provider=provider, model_requested=model_requested,
            effort=effort, profile="deep_coder", harness_snapshot=self.snapshot(executor=executor),
            parent_attempt_id=parent, relationship=relationship,
        )

    def test_schema_13_stage_rows_remain_unmeasured_after_schema_14(self) -> None:
        with unittest.mock.patch.object(tm, "SCHEMA_VERSION", 13):
            self.store.record_stage("repo", "old-task", "implement", cycle_id="old-cycle", stage_seq=1)

        self.assertEqual(13, self.store.rows("repo")[0]["schema_version"])
        self.assertEqual([], self.store.dispatch_attempts("repo", cycle_id="old-cycle"))
        self.assertEqual([], self.store.usage_totals("repo", cycle_id="old-cycle"))

    def test_harness_fingerprint_is_stable_and_changes_with_effective_fallback(self) -> None:
        base_profiles = router.load_profiles()
        changed_profiles = router.load_profiles({"code_cycle": {"profiles": {
            "deep_coder": {"fallback": "claude:anthropic/claude-sonnet-5 medium"},
        }}})
        snapshot_args = {
            "role": "implement", "skill": "cc-implement-issue",
            "profile": "deep_coder", "routing_strategy": "fixed",
            "readiness_policy": "attempt", "executor": "codex",
            "probe": None, "root": ROOT,
        }

        first = harness.build_harness_snapshot(
            profiles=base_profiles, **snapshot_args,
        )
        same = harness.build_harness_snapshot(
            profiles=base_profiles, **snapshot_args,
        )
        changed = harness.build_harness_snapshot(
            profiles=changed_profiles, **snapshot_args,
        )

        self.assertEqual(
            str(base_profiles["deep_coder"].primary),
            str(changed_profiles["deep_coder"].primary),
        )
        self.assertNotEqual(
            str(base_profiles["deep_coder"].fallback),
            str(changed_profiles["deep_coder"].fallback),
        )
        self.assertIsNotNone(first["components"]["profile_config_sha256"])
        self.assertEqual(first["fingerprint"], same["fingerprint"])
        self.assertNotEqual(
            first["components"]["profile_config_sha256"],
            changed["components"]["profile_config_sha256"],
        )
        self.assertNotEqual(first["fingerprint"], changed["fingerprint"])

    def test_harness_fingerprint_supports_telemetry_model_identifiers(self) -> None:
        snapshot_args = {
            "role": "implement", "skill": "cc-implement-issue",
            "profile": "deep_coder", "routing_strategy": "fixed",
            "readiness_policy": "attempt", "executor": "codex",
            "probe": None, "root": ROOT,
        }
        models = (
            "vendor/model",
            "vendor:model",
            "vendor@region",
            "vendor#revision",
            "m" * 200,
        )
        profile_hashes = []

        for model in models:
            profiles = router.load_profiles({"code_cycle": {"profiles": {
                "deep_coder": {
                    "primary": f"codex:openai/{model} high",
                },
            }}})
            snapshot = harness.build_harness_snapshot(
                profiles=profiles, **snapshot_args,
            )
            profile_hash = snapshot["components"]["profile_config_sha256"]
            self.assertIsNotNone(profile_hash)
            self.assertNotIn(model, repr(snapshot))
            profile_hashes.append(profile_hash)

        self.assertEqual(len(models), len(set(profile_hashes)))

    def test_harness_snapshot_normalizes_string_probe_versions(self) -> None:
        snapshot = harness.build_harness_snapshot(
            role="implement", skill="cc-implement-issue", profile="deep_coder",
            routing_strategy="fixed", readiness_policy="attempt", executor="codex",
            probe=unittest.mock.Mock(
                version="codex-cli 1.2.3-AKIAIOSFODNN7EXAMPLE",
            ),
            profiles=router.load_profiles(), root=ROOT,
        )

        self.assertEqual("1.2.3", snapshot["components"]["executor_version"])
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", repr(snapshot))

    def test_installed_harness_uses_runtime_identity_and_project_or_global_skill(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        project = base / "project"
        home = base / "home"
        project.mkdir()
        home.mkdir()

        cases = (
            ("project", project, project / ".claude" / "skills" / "project-skill" / "SKILL.md"),
            ("global", home, home / ".config" / "opencode" / "skills"
             / "global-skill" / "SKILL.md"),
        )
        for label, install_root, skill_file in cases:
            with self.subTest(scope=label):
                runtime = install_root / ".code-cycle" / "runtime"
                runtime.mkdir(parents=True)
                (runtime / "toolkit.identity").write_text(
                    "version=9.8.7\ncommit=" + "a" * 40 + "\n", encoding="utf-8",
                )
                expected = {}
                for name, contents in {
                    "runtime.manifest": "cycle.py\n",
                    "router.py": "routing policy fixture\n",
                    "run_cycle.py": "run prompt fixture\n",
                    "cycle.py": "cycle prompt fixture\n",
                    "review_contract.py": "review contract fixture\n",
                }.items():
                    path = runtime / name
                    path.write_text(contents, encoding="utf-8")
                    expected[name] = harness._file_hash(path)
                skill_file.parent.mkdir(parents=True, exist_ok=True)
                skill_file.write_text(f"{label} skill contents\n", encoding="utf-8")
                skill = "project-skill" if label == "project" else "global-skill"

                with (unittest.mock.patch.object(harness, "__file__", str(runtime / "harness.py")),
                      unittest.mock.patch.object(Path, "home", return_value=home),
                      unittest.mock.patch.object(
                          harness.subprocess, "run",
                          side_effect=AssertionError("installed identity must not use target git"),
                      )):
                    snapshot = harness.build_harness_snapshot(
                        role="implement", skill=skill, profile="deep_coder",
                        routing_strategy="fixed", readiness_policy="attempt",
                        executor="codex", probe=None, profiles=None,
                        project_root=project,
                    )

                components = snapshot["components"]
                self.assertEqual("9.8.7", components["toolkit_release"])
                self.assertEqual("a" * 40, components["toolkit_commit"])
                self.assertEqual(expected["runtime.manifest"],
                                 components["runtime_manifest_sha256"])
                self.assertEqual(expected["router.py"], components["routing_policy_sha256"])
                self.assertIsNotNone(components["prompt_template_sha256"])
                self.assertEqual(harness._file_hash(skill_file), components["skill_sha256"])
                self.assertNotIn(str(project), repr(snapshot))
                self.assertNotIn(str(home), repr(snapshot))

    def test_cost_decimal_rejects_unbounded_length_and_exponent(self) -> None:
        with self.assertRaisesRegex(tm.TelemetryError, "outside the supported"):
            self.store._decimal("1e-1000000000", "amount")
        with self.assertRaisesRegex(tm.TelemetryError, "outside the supported"):
            self.store._decimal("0" * 129, "amount")
        attempt = self.create_attempt()
        with self.assertRaisesRegex(tm.TelemetryError, "outside the supported"):
            self.store.update_dispatch_attempt(
                attempt,
                {"cost_measures": [{
                    "measure_id": "cost-expanded-decimal", "basis": "unknown",
                    "component": "reported_cli_cost", "source": "codex", "unit": "USD",
                    "amount": None, "reported_amount": "1e-128",
                }]},
                update_id="update-expanded-decimal",
            )

    def test_claude_small_exponent_cost_is_omitted_at_persistence_boundary(self) -> None:
        attempt = self.create_attempt(
            executor="claude", provider="anthropic", model_requested="claude-sonnet-5",
            effort="high",
        )
        target = router.parse_target("claude:anthropic/claude-sonnet-5 high")
        stdout = json.dumps({"type": "result", "modelUsage": {
            "claude-sonnet-5": {"inputTokens": 17, "costUSD": "1e-128"},
        }})
        result = ex.ClaudeAdapter().dispatch(
            target, "work",
            runner=lambda *_args, **_kwargs: unittest.mock.Mock(
                returncode=0, stdout=stdout, stderr="",
            ),
            dispatch_attempt_id=attempt,
        )

        self.assertEqual("completed", result.lifecycle_state)
        self.assertEqual((), result.cost_measures)
        self.assertEqual(1, len(result.usage_observations))
        saved = self.store.update_dispatch_attempt(
            attempt,
            {"lifecycle_state": "completed", "outcome": "succeeded",
             "usage_observations": list(result.usage_observations),
             "cost_measures": list(result.cost_measures)},
            update_id="update-small-exponent-cost",
        )

        self.assertEqual([], saved["conflicts"])
        self.assertEqual(17, self.store.usage_totals("repo", cycle_id="cycle-test")[0]["amount"])
        self.assertEqual([], self.store.cost_totals("repo", cycle_id="cycle-test"))

    def test_repeated_observations_ignore_receipt_time_and_report_real_conflicts(self) -> None:
        attempt = self.create_attempt()
        usage = {"observation_id": "usage-repeat", "source": "codex",
                 "source_event": "turn.completed", "event_ordinal": 0,
                 "category": "input_total", "amount": 17}
        cost = {"measure_id": "cost-repeat", "basis": "unknown",
                "component": "reported_cli_cost", "source": "codex", "unit": "USD",
                "amount": None, "reported_amount": "0.01"}
        first = self.store.update_dispatch_attempt(
            attempt, {"usage_observations": [usage], "cost_measures": [cost]},
            update_id="update-repeat-first", observed_at="2026-10-02T00:00:01Z",
        )
        repeated = self.store.update_dispatch_attempt(
            attempt, {"usage_observations": [usage], "cost_measures": [cost]},
            update_id="update-repeat-again", observed_at="2026-10-02T00:00:02Z",
        )

        self.assertEqual([], first["conflicts"])
        self.assertEqual([], repeated["conflicts"])
        with closing(self.store._connect()) as connection:
            usage_row = connection.execute(
                "SELECT observed_at FROM usage_observations WHERE observation_id=?", ("usage-repeat",),
            ).fetchone()
            cost_row = connection.execute(
                "SELECT observed_at FROM cost_measures WHERE measure_id=?", ("cost-repeat",),
            ).fetchone()
            self.assertEqual(0, connection.execute("SELECT COUNT(*) FROM dispatch_conflicts").fetchone()[0])
        self.assertEqual("2026-10-02T00:00:01+00:00", usage_row["observed_at"])
        self.assertEqual("2026-10-02T00:00:01+00:00", cost_row["observed_at"])

        changed = self.store.update_dispatch_attempt(
            attempt,
            {"usage_observations": [{**usage, "amount": 18}],
             "cost_measures": [{**cost, "reported_amount": "0.02"}]},
            update_id="update-repeat-conflict", observed_at="2026-10-02T00:00:03Z",
        )

        self.assertEqual(["usage_observations", "cost_measures"], changed["conflicts"])
        self.assertEqual(17, self.store.usage_totals("repo", cycle_id="cycle-test")[0]["amount"])
        self.assertEqual("0.01", self.store.cost_totals("repo", cycle_id="cycle-test")[0]["reported_amount"])
        with closing(self.store._connect()) as connection:
            self.assertEqual(2, connection.execute("SELECT COUNT(*) FROM dispatch_conflicts").fetchone()[0])

    def test_attempts_correlate_retries_and_aggregate_reported_usage_once(self) -> None:
        first = self.create_attempt()
        second = self.create_attempt(parent=first, relationship="retry")
        first_usage = [
            {"observation_id": "usage-first-input", "source": "codex",
             "source_event": "turn.completed", "event_ordinal": 0,
             "source_model": "/var/private/model", "category": "input_total", "amount": 1200},
            {"observation_id": "usage-first-cache", "source": "codex",
             "source_event": "turn.completed", "event_ordinal": 0,
             "category": "cached_input", "amount": 300},
        ]
        second_usage = [
            {"observation_id": "usage-second-output", "source": "codex",
             "source_event": "turn.completed", "event_ordinal": 0,
             "category": "output_total", "amount": 50},
        ]
        self.store.update_dispatch_attempt(
            first, {"lifecycle_state": "failed", "outcome": "failed",
                    "usage_observations": first_usage},
            update_id="update-first-failed",
        )
        completed = {
            "lifecycle_state": "completed", "outcome": "succeeded",
            "model_resolved": "gpt-6-luna", "duration_ms": 250,
            "usage_observations": second_usage,
            "cost_measures": [{
                "measure_id": "cost-reported", "basis": "unknown",
                "component": "reported_cli_cost", "source": "codex", "unit": "USD",
                "amount": None, "reported_amount": "0.02",
            }],
        }

        result = self.store.update_dispatch_attempt(
            second, completed, update_id="update-final", source="runtime",
        )
        duplicate = self.store.update_dispatch_attempt(
            second, completed, update_id="update-final", source="runtime",
        )

        self.assertEqual([], result["conflicts"])
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(
            {"input_total": 1200, "cached_input": 300, "output_total": 50},
            {row["category"]: row["amount"] for row in self.store.usage_totals("repo", cycle_id="cycle-test")},
        )
        attempt = self.store.attempt(second)
        self.assertEqual("completed", attempt["lifecycle_state"])
        self.assertEqual(first, attempt["parent_attempt_id"])
        self.assertEqual("retry", attempt["relationship"])
        self.assertEqual("gpt-6-luna", self.store.execution_variant(attempt["execution_variant_id"])["model_resolved"])
        snapshot = self.store.harness_snapshot(attempt["harness_snapshot_id"])
        self.assertEqual(snapshot["fingerprint"], self.snapshot()["fingerprint"])
        self.assertNotIn("path", json.dumps(snapshot["components"]).lower())
        cost = self.store.cost_totals("repo", cycle_id="cycle-test")[0]
        self.assertEqual("unknown", cost["basis"])
        self.assertIsNone(cost["amount"])
        self.assertEqual("0.02", cost["reported_amount"])
        self.assertNotIn("/var/private/model", json.dumps(self.store.dispatch_attempts("repo", cycle_id="cycle-test")))

    def test_out_of_order_terminal_updates_conflict_and_corrections_keep_history(self) -> None:
        attempt = self.create_attempt()
        self.store.update_dispatch_attempt(
            attempt, {"lifecycle_state": "running", "external_dispatch_id": "orca-job-119"},
            update_id="update-launched", source="orca",
        )
        completed = {"lifecycle_state": "completed", "outcome": "succeeded"}
        self.store.update_dispatch_attempt(attempt, completed, update_id="update-completed")
        conflict = self.store.update_dispatch_attempt(
            attempt, {"lifecycle_state": "failed", "outcome": "failed"},
            update_id="update-late-failure",
        )
        self.assertIn("lifecycle_state", conflict["conflicts"])
        self.assertEqual("completed", self.store.attempt(attempt)["lifecycle_state"])

        self.store.update_dispatch_attempt(
            attempt, {"lifecycle_state": "failed", "outcome": "failed"},
            update_id="update-correction", correction_reason="operator_correction",
            source="operator",
        )

        self.assertEqual("failed", self.store.attempt(attempt)["lifecycle_state"])
        history = self.store.attempt_updates(attempt)
        self.assertEqual(4, len(history))
        self.assertEqual("operator_correction", history[-1]["correction_reason"])
        self.assertEqual(attempt, self.store.attempt_by_external_dispatch_id("orca-job-119")["attempt_id"])

    def test_actual_billed_cost_takes_precedence_over_estimate_for_same_component(self) -> None:
        attempt = self.create_attempt()
        self.store.update_dispatch_attempt(
            attempt,
            {"cost_measures": [
                {"measure_id": "cost-api-estimate", "basis": "api_equivalent_estimated",
                 "attribution_key": "provider-charge-1",
                 "component": "provider_charge", "source": "provider", "unit": "USD",
                 "amount": "0.004", "pricing_snapshot_id": "pricing-2026-q4",
                 "pricing_date": "2026-10-01"},
                {"measure_id": "cost-actual", "basis": "actual_billed",
                 "attribution_key": "provider-charge-1",
                 "component": "provider_charge", "source": "provider", "unit": "USD",
                 "amount": "0.005"},
            ]},
            update_id="update-costs",
        )

        totals = self.store.cost_totals("repo", cycle_id="cycle-test")

        self.assertEqual(1, len(totals))
        self.assertEqual("actual_billed", totals[0]["basis"])
        self.assertEqual("0.005", totals[0]["amount"])

    def test_usage_correction_supersedes_without_losing_the_original_observation(self) -> None:
        attempt = self.create_attempt()
        original = {"observation_id": "usage-before-correction", "source": "codex",
                    "source_event": "turn.completed", "event_ordinal": 0,
                    "category": "input_total", "amount": 100}
        self.store.update_dispatch_attempt(
            attempt, {"usage_observations": [original]}, update_id="update-original-usage",
        )
        correction = {"observation_id": "usage-after-correction", "source": "codex",
                      "source_event": "turn.completed", "event_ordinal": 0,
                      "category": "input_total", "amount": 90,
                      "supersedes_id": "usage-before-correction"}

        first = self.store.update_dispatch_attempt(
            attempt, {"usage_observations": [correction]}, update_id="update-corrected-usage",
            correction_reason="parser_correction", source="codex",
        )
        replay = self.store.update_dispatch_attempt(
            attempt, {"usage_observations": [correction]}, update_id="update-corrected-usage",
            correction_reason="parser_correction", source="codex",
        )

        self.assertEqual([], first["conflicts"])
        self.assertTrue(replay["duplicate"])
        self.assertEqual(90, self.store.usage_totals("repo", cycle_id="cycle-test")[0]["amount"])
        with closing(self.store._connect()) as connection:
            rows = connection.execute(
                "SELECT observation_id, superseded_by_id, correction_reason "
                "FROM usage_observations ORDER BY observation_id",
            ).fetchall()
        self.assertEqual(2, len(rows))
        by_id = {row["observation_id"]: row for row in rows}
        self.assertEqual("usage-after-correction", by_id["usage-before-correction"]["superseded_by_id"])
        self.assertEqual("parser_correction", by_id["usage-after-correction"]["correction_reason"])


    def test_repeated_corrected_observations_with_fresh_update_ids_are_idempotent(self) -> None:
        attempt = self.create_attempt()
        original_usage = {
            "observation_id": "usage-correction-original", "source": "codex",
            "source_event": "turn.completed", "event_ordinal": 0,
            "category": "input_total", "amount": 100,
        }
        original_cost = {
            "measure_id": "cost-correction-original", "basis": "unknown",
            "component": "reported_cli_cost", "source": "codex", "unit": "USD",
            "amount": None, "reported_amount": "0.10",
        }
        self.store.update_dispatch_attempt(
            attempt,
            {"usage_observations": [original_usage], "cost_measures": [original_cost]},
            update_id="update-original-observations",
        )
        corrected_usage = {
            "observation_id": "usage-correction-fixed", "source": "codex",
            "source_event": "turn.completed", "event_ordinal": 0,
            "category": "input_total", "amount": 90,
            "supersedes_id": "usage-correction-original",
        }
        corrected_cost = {
            "measure_id": "cost-correction-fixed", "basis": "unknown",
            "component": "reported_cli_cost", "source": "codex", "unit": "USD",
            "amount": None, "reported_amount": "0.09",
            "supersedes_id": "cost-correction-original",
        }
        first = self.store.update_dispatch_attempt(
            attempt,
            {"usage_observations": [corrected_usage], "cost_measures": [corrected_cost]},
            update_id="update-correction-first",
            correction_reason="parser_correction", source="codex",
        )
        usage_repeat = self.store.update_dispatch_attempt(
            attempt,
            {"duration_ms": 42, "usage_observations": [corrected_usage]},
            update_id="update-correction-usage-repeat",
            correction_reason="parser_correction", source="codex",
        )
        cost_repeat = self.store.update_dispatch_attempt(
            attempt,
            {"external_dispatch_id": "worker-correction-119",
             "cost_measures": [corrected_cost]},
            update_id="update-correction-cost-repeat",
            correction_reason="parser_correction", source="codex",
        )

        self.assertEqual([], first["conflicts"])
        self.assertEqual([], usage_repeat["conflicts"])
        self.assertFalse(usage_repeat["duplicate"])
        self.assertEqual([], cost_repeat["conflicts"])
        self.assertFalse(cost_repeat["duplicate"])
        self.assertEqual(42, self.store.attempt(attempt)["duration_ms"])
        self.assertEqual(
            "worker-correction-119", self.store.attempt(attempt)["external_dispatch_id"],
        )
        self.assertEqual(
            90, self.store.usage_totals("repo", cycle_id="cycle-test")[0]["amount"],
        )
        cost_totals = self.store.cost_totals("repo", cycle_id="cycle-test")
        self.assertEqual("0.09", cost_totals[0]["reported_amount"])

        changed_usage = self.store.update_dispatch_attempt(
            attempt,
            {"usage_observations": [{**corrected_usage, "amount": 91}]},
            update_id="update-correction-usage-conflict",
            correction_reason="parser_correction", source="codex",
        )
        changed_cost = self.store.update_dispatch_attempt(
            attempt,
            {"cost_measures": [{**corrected_cost, "reported_amount": "0.10"}]},
            update_id="update-correction-cost-conflict",
            correction_reason="parser_correction", source="codex",
        )
        self.assertEqual(["usage_observations"], changed_usage["conflicts"])
        self.assertEqual(["cost_measures"], changed_cost["conflicts"])
        self.assertEqual(
            90, self.store.usage_totals("repo", cycle_id="cycle-test")[0]["amount"],
        )
        self.assertEqual(
            "0.09", self.store.cost_totals("repo", cycle_id="cycle-test")[0]["reported_amount"],
        )
        with closing(self.store._connect()) as connection:
            self.assertEqual(
                2, connection.execute("SELECT COUNT(*) FROM dispatch_conflicts").fetchone()[0],
            )

        with self.assertRaisesRegex(tm.TelemetryError, "active observation"):
            self.store.update_dispatch_attempt(
                attempt,
                {"usage_observations": [{
                    **corrected_usage, "observation_id": "usage-second-successor",
                    "amount": 90,
                }]},
                update_id="update-correction-usage-second-successor",
                correction_reason="parser_correction", source="codex",
            )
        with self.assertRaisesRegex(tm.TelemetryError, "active and belong"):
            self.store.update_dispatch_attempt(
                attempt,
                {"cost_measures": [{
                    **corrected_cost, "measure_id": "cost-second-successor",
                    "reported_amount": "0.09",
                }]},
                update_id="update-correction-cost-second-successor",
                correction_reason="parser_correction", source="codex",
            )


if __name__ == "__main__":
    unittest.main()
