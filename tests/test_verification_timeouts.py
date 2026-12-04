"""Per-project and per-check verification timeouts (#377).

Three limits stay distinct: the command timeout of a configured check, the
agent's Bash-call timeout derived from it, and the stage deadline that must
hold every check of the stage.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import run_cycle as rc  # noqa: E402
import stage_permissions as sp  # noqa: E402
from verification_plan import Check, CheckResult, Criteria, VerificationPlan  # noqa: E402

TEST = "python3 -m unittest"
VERIFY = "basedpyright"


def config(**allowed) -> dict:
    return {"code_cycle": {"allowed_commands": {"test": TEST, "verify": [VERIFY], **allowed}}}


def policy(**fields) -> sp.StagePolicy:
    return sp.StagePolicy(**{"role": "implement", "repo": "owner/repo", "change_request_id": "7",
                             "test_command": TEST, "verify_prefixes": (VERIFY,), **fields})


def decide(command: str, timeout, stage_policy: sp.StagePolicy) -> sp.Decision:
    tool_input = {"command": command}
    if timeout is not None:
        tool_input["timeout"] = timeout
    return sp.check_bash_tool_input(tool_input, stage_policy)


class DefaultTests(unittest.TestCase):
    """AC-1: with no new configuration nothing changes."""

    def test_no_configuration_keeps_the_600_second_limits(self) -> None:
        for source in ({}, {"code_cycle": {}}, config()):
            with self.subTest(source=source):
                self.assertEqual((600, ()), rc.verification_timeouts_of(source))
        self.assertEqual(600_000, sp.CLAUDE_VERIFICATION_TIMEOUT_MS)
        self.assertEqual(600_000, policy().bash_timeout_ms)
        self.assertEqual(600_000, policy().check_timeout_ms("configured-test"))

    def test_the_hook_decision_is_the_one_it_always_was(self) -> None:
        for command in (TEST, f"{VERIFY} --outputjson"):
            with self.subTest(command=command):
                self.assertFalse(decide(command, 599_999, policy()).allowed)
                self.assertEqual("verification_timeout", decide(command, 599_999, policy()).rule)
                self.assertTrue(decide(command, 600_000, policy()).allowed)
                self.assertTrue(decide(command, None, policy()).allowed)

    def test_the_policy_round_trips_through_the_hook_file(self) -> None:
        original = policy(verification_timeout_seconds=900, check_timeouts=(("configured-test", 2400),))
        restored = sp.StagePolicy.from_json(original.to_json())
        self.assertEqual(original, restored)
        self.assertEqual(sp.StagePolicy.from_json(policy().to_json()), policy())


class ProjectTimeoutTests(unittest.TestCase):
    """AC-2: a project timeout above 600 s reaches the environment and the hook."""

    def test_a_longer_project_timeout_is_resolved(self) -> None:
        self.assertEqual((1800, ()), rc.verification_timeouts_of(config(timeout_seconds=1800)))

    def test_it_sets_the_bash_environment_limit_and_the_hook_minimum(self) -> None:
        longer = policy(verification_timeout_seconds=1800)
        self.assertEqual(1_800_000, longer.bash_timeout_ms)
        for command in (TEST, VERIFY):
            with self.subTest(command=command):
                self.assertTrue(decide(command, 1_800_000, longer).allowed)
                self.assertFalse(decide(command, 1_799_999, longer).allowed)
                self.assertFalse(decide(command, 600_000, longer).allowed)


class CheckTimeoutTests(unittest.TestCase):
    """AC-3: a per-check timeout overrides the project value for that check only."""

    def test_the_override_is_keyed_by_check_id_or_exact_command(self) -> None:
        for key in ("configured-test", TEST, f"verify:{VERIFY}", VERIFY):
            with self.subTest(key=key):
                check_id = "configured-test" if key in {"configured-test", TEST} else f"verify:{VERIFY}"
                self.assertEqual((900, ((check_id, 3600),)), rc.verification_timeouts_of(
                    config(timeout_seconds=900, check_timeouts={key: 3600})))

    def test_only_that_check_changes(self) -> None:
        stage = policy(verification_timeout_seconds=900,
                       check_timeouts=((f"verify:{VERIFY}", 3600),))
        self.assertEqual(900_000, stage.check_timeout_ms("configured-test"))
        self.assertEqual(3_600_000, stage.check_timeout_ms(f"verify:{VERIFY}"))
        # The environment lets the longest check finish; the hook asks each check for its own.
        self.assertEqual(3_600_000, stage.bash_timeout_ms)
        self.assertTrue(decide(TEST, 900_000, stage).allowed)
        self.assertFalse(decide(TEST, 899_999, stage).allowed)
        self.assertTrue(decide(VERIFY, 3_600_000, stage).allowed)
        self.assertFalse(decide(VERIFY, 900_000, stage).allowed)

    def test_a_shorter_override_never_raises_the_environment_above_the_project_value(self) -> None:
        stage = policy(verification_timeout_seconds=900, check_timeouts=(("configured-test", 60),))
        self.assertEqual(900_000, stage.bash_timeout_ms)
        self.assertEqual(60_000, stage.check_timeout_ms("configured-test"))

    def test_a_key_naming_no_configured_check_is_refused(self) -> None:
        with self.assertRaisesRegex(rc.CycleDriverError, r"check_timeouts\['pytest'\] names no configured check"):
            rc.verification_timeouts_of(config(check_timeouts={"pytest": 60}))
        with self.assertRaisesRegex(rc.CycleDriverError, "configured-test.*names no configured check"):
            rc.verification_timeouts_of({"code_cycle": {"allowed_commands": {
                "verify": [VERIFY], "check_timeouts": {"configured-test": 60}}}})

    def test_the_same_check_cannot_be_given_two_timeouts(self) -> None:
        with self.assertRaisesRegex(rc.CycleDriverError, "repeats the timeout of check configured-test"):
            rc.verification_timeouts_of(config(check_timeouts={"configured-test": 60, TEST: 90}))


class DeadlineTests(unittest.TestCase):
    """AC-4: a configuration that cannot fit the stage deadline fails validation."""

    def test_a_check_longer_than_the_deadline_is_named(self) -> None:
        with self.assertRaisesRegex(rc.CycleDriverError, r"check verify:basedpyright \(7200 s\).*deadline of 3600 s"):
            rc.verification_timeouts_of(config(check_timeouts={VERIFY: 7200}), stage_deadline=3600)

    def test_the_checks_of_one_stage_must_fit_together(self) -> None:
        with self.assertRaisesRegex(rc.CycleDriverError, "check verify:basedpyright .*3600 s together"):
            rc.verification_timeouts_of(config(timeout_seconds=1800), stage_deadline=3600 - 1)
        self.assertEqual((1800, ()), rc.verification_timeouts_of(
            config(timeout_seconds=1800), stage_deadline=3600))

    def test_the_default_deadline_is_the_executors(self) -> None:
        deadline = rc.DEFAULT_DISPATCH_TIMEOUT_SECONDS
        with self.assertRaisesRegex(rc.CycleDriverError, "configured-test"):
            rc.verification_timeouts_of(config(timeout_seconds=deadline + 1))

    def test_without_configuration_a_short_deadline_is_not_a_new_refusal(self) -> None:
        self.assertEqual((600, ()), rc.verification_timeouts_of(config(), stage_deadline=60))

    def test_load_config_refuses_it_with_the_file_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".code-cycle.yml"
            path.write_text("code_cycle:\n  allowed_commands:\n    test: python3 -m unittest\n"
                            "    timeout_seconds: 999999\n", encoding="utf-8")
            with self.assertRaisesRegex(rc.CycleDriverError, r"\.code-cycle\.yml: .*configured-test"):
                rc.load_config(path)


class InvalidTimeoutTests(unittest.TestCase):
    """AC-7: only a positive integer number of seconds is a timeout."""

    def test_project_timeout_must_be_a_positive_integer(self) -> None:
        for value in (0, -1, 1.5, "600", True, None, [600]):
            with self.subTest(value=value), self.assertRaisesRegex(
                    rc.CycleDriverError, "timeout_seconds must be a positive integer"):
                rc.verification_timeouts_of(config(timeout_seconds=value))

    def test_check_timeout_must_be_a_positive_integer(self) -> None:
        for value in (0, -30, 2.5, "10m", False):
            with self.subTest(value=value), self.assertRaisesRegex(
                    rc.CycleDriverError, r"check_timeouts\['configured-test'\] must be a positive integer"):
                rc.verification_timeouts_of(config(check_timeouts={"configured-test": value}))

    def test_check_timeouts_must_be_a_mapping(self) -> None:
        with self.assertRaisesRegex(rc.CycleDriverError, "check_timeouts must be a mapping"):
            rc.verification_timeouts_of(config(check_timeouts=[60]))

    def test_load_config_refuses_invalid_values_and_unknown_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".code-cycle.yml"
            for text, message in (
                    ("    timeout_seconds: 0\n", "timeout_seconds must be a positive integer"),
                    ("    timeout_seconds: ten\n", "timeout_seconds must be a positive integer"),
                    ("    timeouts: {}\n", "unknown key under code_cycle.allowed_commands: timeouts")):
                with self.subTest(text=text):
                    path.write_text("code_cycle:\n  allowed_commands:\n    test: python3 -m unittest\n"
                                    + text, encoding="utf-8")
                    with self.assertRaisesRegex(rc.CycleDriverError, message):
                        rc.load_config(path)
            path.write_text("code_cycle:\n  allowed_commands:\n    test: python3 -m unittest\n"
                            "    verify: [basedpyright]\n    timeout_seconds: 1800\n"
                            "    check_timeouts:\n      basedpyright: 3600\n", encoding="utf-8")
            loaded = rc.load_config(path)
            self.assertEqual((1800, ((f"verify:{VERIFY}", 3600),)), rc.verification_timeouts_of(loaded))


class PromptTests(unittest.TestCase):
    """The stage is told the limit the hook enforces."""

    def test_the_default_wording_is_unchanged(self) -> None:
        self.assertIn("do not set a timeout below 10 minutes; if verification cannot finish within "
                      "that limit, return an explicit `BLOCKED` result", sp.prompt_note(policy()))

    def test_configured_limits_are_named_per_check(self) -> None:
        note = sp.prompt_note(policy(verification_timeout_seconds=1800,
                                     check_timeouts=((f"verify:{VERIFY}", 3600),)))
        self.assertIn("`basedpyright` 60 minutes", note)
        self.assertIn("every other configured check 30 minutes", note)
        self.assertNotIn("below 10 minutes", note)
        self.assertIn("90 seconds", sp.prompt_note(policy(verification_timeout_seconds=90)))


class DocumentedExampleTests(unittest.TestCase):
    """The example in docs/configuration.md loads and resolves as written."""

    def test_the_documented_configuration(self) -> None:
        text = ("code_cycle:\n  allowed_commands:\n"
                "    test: python3 -m unittest discover -s tests\n"
                "    verify: [basedpyright]\n    timeout_seconds: 900\n    check_timeouts:\n"
                "      python3 -m unittest discover -s tests: 2400\n      basedpyright: 1200\n")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".code-cycle.yml"
            path.write_text(text, encoding="utf-8")
            loaded = rc.load_config(path)
        self.assertEqual((900, (("configured-test", 2400), ("verify:basedpyright", 1200))),
                         rc.verification_timeouts_of(loaded, 3600))
        with self.assertRaisesRegex(rc.CycleDriverError, "check verify:basedpyright .*deadline of 3000 s"):
            rc.verification_timeouts_of(loaded, 3000)


class HookBoundaryTests(unittest.TestCase):
    """AC-6: an explicit Bash timeout below the resolved one is refused; other commands are not."""

    def test_a_lower_explicit_timeout_is_refused_for_a_configured_check(self) -> None:
        stage = policy(check_timeouts=(("configured-test", 2_400),))
        refused = decide(TEST, 2_399_999, stage)
        self.assertFalse(refused.allowed)
        self.assertEqual("verification_timeout", refused.rule)
        self.assertIn("2400000 ms", refused.reason)

    def test_a_non_verification_command_is_unaffected(self) -> None:
        stage = policy(verification_timeout_seconds=3600)
        for command in ("git status", "gh pr view 7 --json state"):
            with self.subTest(command=command):
                self.assertTrue(decide(command, 1_000, stage).allowed)
                self.assertTrue(decide(command, None, stage).allowed)

    def test_background_commands_stay_refused(self) -> None:
        refused = sp.check_bash_tool_input({"command": TEST, "run_in_background": True}, policy())
        self.assertEqual("foreground_policy", refused.rule)


class TimeoutIsNeverAPassTests(unittest.TestCase):
    """AC-5: a required check that hit its timeout is unverified and caps the conclusion."""

    def test_a_time_limit_overrun_caps_the_conclusion_at_not_verified(self) -> None:
        head = "a" * 40
        check = Check("configured-test", TEST, "codex", "deep_coder", "project", True, ("AC-1",))
        plan = VerificationPlan(Criteria("github", "b" * 64, "evaluable", ("works",)), (check,))
        plan = plan.record(CheckResult(
            check.id, head, "unverified", cause="time_limit",
            evidence=({"command": TEST, "limit_seconds": 21600, "check_timeout_seconds": 2400,
                       "exit_code": None, "executed": None},)))
        self.assertEqual("unverified", plan.current(check.id, head))
        self.assertEqual("not_verified", plan.cap("verified", head))
        self.assertEqual("not_verified", plan.cap("verified_with_reservations", head))


if __name__ == "__main__":
    unittest.main()
