"""Runtime worktree setup (#589) at the real Git boundary.

Every test builds its own repositories. A clone made here has no `.env`,
like the disposable clone of a review.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import cycle_dispatch  # noqa: E402
import executors as ex  # noqa: E402
import execution_profiles  # noqa: E402
import grants  # noqa: E402
import publication  # noqa: E402
import router  # noqa: E402
import run_cycle as rc  # noqa: E402
import stage_permissions as sp  # noqa: E402
import worktree_setup as ws  # noqa: E402

SECRET = "hunter2-local-secret-value"
COMPOSE = "services:\n  app:\n    image: busybox\n    env_file: .env\n"


def git(cwd, *args: str) -> str:
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"}}
    return subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        cwd=str(cwd), check=True, capture_output=True, text=True, env=environment,
    ).stdout.strip()


def operation_of(grant: grants.SensitiveGrant) -> dict:
    assert grant.operation is not None
    return grant.operation


def config_of(steps=None, **worktree) -> dict:
    section = dict(worktree)
    if steps is not None:
        section["setup"] = steps
    return {"code_cycle": {"worktree": section}}


class SetupTestCase(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.source = self.base / "source"
        self.source.mkdir()
        git(self.source, "init", "-q", "-b", "main")
        (self.source / ".gitignore").write_text(".env\n", encoding="utf-8")
        (self.source / ".env.example").write_text("TOKEN=example\n", encoding="utf-8")
        (self.source / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
        (self.source / "app.txt").write_text("app\n", encoding="utf-8")
        git(self.source, "add", "-A")
        git(self.source, "commit", "-qm", "base")
        # The user's own, ignored file: never part of a clone.
        (self.source / ".env").write_text(f"TOKEN={SECRET}\n", encoding="utf-8")

    def clone(self, name: str = "clone") -> Path:
        """A disposable clone, as a review makes it: tracked files only."""
        target = self.base / name
        git(self.base, "clone", "-q", "--no-hardlinks", str(self.source), str(target))
        self.assertFalse((target / ".env").exists())
        return target

    def worktree(self, name: str = "task-589") -> Path:
        target = self.source / ".worktree" / name
        git(self.source, "worktree", "add", "-q", "-b", name, str(target))
        return target

    def runtime(self, config: dict, **options) -> ws.Runtime:
        options.setdefault("source_root", self.source)
        options.setdefault("platform", "linux")
        options.setdefault("home", self.base / "home")
        options.setdefault("managed_settings", ())
        return ws.Runtime(ws.parse(config), **options)

    def store(self) -> grants.ConsentStore:
        return grants.ConsentStore(self.base / "consents.json")

    def broker(self, **options) -> grants.ConsentBroker:
        options.setdefault("store", self.store())
        return grants.ConsentBroker("owner/repo", platform="linux", **options)


class ConfigurationTests(SetupTestCase):
    """AC-1: the key is validated, and the plan shows steps and stages."""

    def test_valid_steps_keep_their_order_and_default_stages(self) -> None:
        setup = ws.parse(config_of([
            {"copy": ".env.example", "to": ".env"},
            {"copy": ".env", "source": "local"},
            {"run": "npm ci", "stages": ["implement", "resolve"], "timeout_seconds": 30},
        ]))
        self.assertTrue(setup.configured)
        self.assertEqual(["copy", "copy", "run"], [step.kind for step in setup.steps])
        self.assertEqual(ws.STAGES, setup.steps[0].stages)
        # A local file reaches implement and resolve only, unless opted in.
        self.assertEqual(ws.WRITING_STAGES, setup.steps[1].stages)
        self.assertEqual(("implement", "resolve"), setup.steps[2].stages)
        self.assertEqual(30, setup.steps[2].timeout)

    def test_absent_key_is_not_a_declaration_and_an_empty_list_is(self) -> None:
        self.assertFalse(ws.parse({}).configured)
        self.assertFalse(ws.parse(config_of(review_clone_local_files=True)).configured)
        self.assertTrue(ws.parse(config_of([])).configured)

    def test_invalid_declarations_are_refused_with_their_key(self) -> None:
        cases = {
            "must be a mapping": {"code_cycle": {"worktree": []}},
            "unknown key under code_cycle.worktree":
                {"code_cycle": {"worktree": {"setup": [], "steps": 1}}},
            "must be true or false": config_of([], review_clone_local_files="yes"),
            "must be a list": config_of({"copy": "a"}),
            "exactly one of copy or run": config_of([{"copy": "a", "run": "b", "to": "c"}]),
            "unknown key": config_of([{"copy": "a", "to": "b", "mode": "600"}]),
            "one of template, local": config_of([{"copy": "a", "to": "b", "source": "url"}]),
            "to is required": config_of([{"copy": ".env.example"}]),
            "must differ": config_of([{"copy": "a", "to": "./a"}]),
            "stay inside the repository": config_of([{"copy": "../a", "to": "b"}]),
            "relative to the repository root": config_of([{"copy": "a", "to": "/etc/b"}]),
            "must not name the Git directory": config_of([{"copy": "a", "to": ".git/config"}]),
            "unknown stages": config_of([{"copy": "a", "to": "b", "stages": ["deploy"]}]),
            "non-empty list of stage names": config_of([{"copy": "a", "to": "b", "stages": []}]),
            "single line": config_of([{"run": "a\nb"}]),
            "cannot be split": config_of([{"run": "echo 'open"}]),
            "timeout_seconds": config_of([{"run": "a", "timeout_seconds": 0}]),
        }
        for expected, config in cases.items():
            with self.subTest(expected=expected):
                with self.assertRaises(ws.SetupError) as raised:
                    ws.parse(config)
                self.assertIn(expected, str(raised.exception))

    def test_the_driver_knows_the_key_and_refuses_an_invalid_one(self) -> None:
        self.assertIn("worktree", rc.KNOWN_KEYS)
        path = self.base / ".code-cycle.yml"
        path.write_text("code_cycle:\n  worktree:\n    setup:\n      - copy: ../x\n        to: y\n",
                        encoding="utf-8")
        with self.assertRaises(rc.CycleDriverError) as raised:
            rc.load_config(path)
        self.assertIn("stay inside the repository", str(raised.exception))
        path.write_text("code_cycle:\n  worktree:\n    setup:\n      - copy: .env.example\n"
                        "        to: .env\n", encoding="utf-8")
        self.assertEqual([{"copy": ".env.example", "to": ".env"}],
                         rc.load_config(path)["code_cycle"]["worktree"]["setup"])

    def test_the_plan_shows_each_step_and_its_stages(self) -> None:
        config = config_of([
            {"copy": ".env.example", "to": ".env"},
            {"run": "npm ci", "stages": ["implement"]},
        ])
        args = SimpleNamespace(
            task="589", difficulty=None, security_sensitive=False, start_from="implement",
            continue_work=False, change_request=None)
        plan = rc.execution_plan_of(args, config, "owner/repo")
        declared = plan.effective_configuration["worktree_setup"]
        self.assertEqual(
            [{"step": 1, "action": "copy", "from": ".env.example", "to": ".env",
              "source": "template", "stages": list(ws.STAGES)},
             {"step": 2, "action": "run", "command": "npm ci", "stages": ["implement"]}],
            declared["steps"])
        text = execution_profiles.render_text(plan)
        self.assertIn("worktree setup", text)
        self.assertIn("1. copy .env.example -> .env (template)", text)
        self.assertIn("stages: implement, resolve, review, rereview, verify", text)
        self.assertIn("2. run `npm ci`", text)
        self.assertIn("stages: implement\n", text)
        # Nothing declared: the plan is the one it was before this key existed.
        plain = rc.execution_plan_of(args, {}, "owner/repo")
        self.assertNotIn("worktree_setup", plain.effective_configuration)
        self.assertNotIn("worktree setup", execution_profiles.render_text(plain))


class CopyTests(SetupTestCase):
    """AC-2, AC-3, AC-4, AC-6 and AC-13: copies in worktrees and clones."""

    TEMPLATE = config_of([{"copy": ".env.example", "to": ".env"}])

    def test_setup_runs_in_every_stage_and_once_per_checkout(self) -> None:
        for role in ws.STAGES:
            with self.subTest(role=role):
                clone = self.clone(f"clone-{role}")
                runtime = self.runtime(self.TEMPLATE)
                first = runtime.run(str(clone), role=role, clone=True)
                self.assertEqual("ok", first["status"], first)
                self.assertEqual(["copied"], [item["status"] for item in first["steps"]])
                self.assertEqual("TOKEN=example\n", (clone / ".env").read_text(encoding="utf-8"))
                again = runtime.run(str(clone), role=role, clone=True)
                self.assertEqual(["done"], [item["status"] for item in again["steps"]])
                self.assertEqual("", git(clone, "status", "--porcelain", "--untracked-files=all"))

    def test_a_task_worktree_gets_the_local_file_and_stays_clean(self) -> None:
        worktree = self.worktree()
        runtime = self.runtime(config_of([{"copy": ".env", "source": "local"}]))
        report = runtime.run(str(worktree), role="implement")
        self.assertEqual("ok", report["status"], report)
        self.assertEqual(f"TOKEN={SECRET}\n", (worktree / ".env").read_text(encoding="utf-8"))
        # Ignored: no stage change, and nothing for `git add -A` to stage.
        self.assertEqual("", git(worktree, "status", "--porcelain", "--untracked-files=all"))
        git(worktree, "add", "-A")
        self.assertEqual("", git(worktree, "diff", "--cached", "--name-only"))
        self.assertNotIn(SECRET, json.dumps(report))

    def test_an_existing_destination_is_never_overwritten(self) -> None:
        clone = self.clone()
        (clone / ".env").write_text("MINE=1\n", encoding="utf-8")
        report = self.runtime(self.TEMPLATE).run(str(clone), role="review", clone=True)
        self.assertEqual(["exists"], [item["status"] for item in report["steps"]])
        self.assertEqual("MINE=1\n", (clone / ".env").read_text(encoding="utf-8"))
        # Not ours: it is not recorded as a copied file.
        self.assertEqual((), ws.copied_paths(clone))

    def test_a_workspace_the_user_chose_is_left_alone(self) -> None:
        runtime = self.runtime(self.TEMPLATE, managed=False)
        (self.source / ".env").unlink()
        report = runtime.run(str(self.source), role="implement")
        self.assertEqual("skipped", report["status"])
        self.assertFalse((self.source / ".env").exists())

    def test_a_local_file_does_not_reach_a_review_clone_without_the_opt_in(self) -> None:
        with self.assertRaises(ws.SetupError) as raised:
            ws.parse(config_of([{"copy": ".env", "source": "local", "stages": ["review"]}]))
        self.assertIn("review_clone_local_files: true", str(raised.exception))
        runtime = self.runtime(config_of([{"copy": ".env", "source": "local"}]))
        for role in ws.CLONE_STAGES:
            with self.subTest(role=role):
                clone = self.clone(f"clone-{role}")
                report = runtime.run(str(clone), role=role, clone=True, consent=self.broker())
                self.assertEqual("ok", report["status"], report)
                self.assertEqual([], report["steps"])
                self.assertFalse((clone / ".env").exists())

    def test_an_unignored_destination_is_excluded_in_the_clone_only(self) -> None:
        config = config_of([{"copy": ".env.example", "to": "local.settings"}])
        clone = self.clone()
        report = self.runtime(config).run(str(clone), role="rereview", clone=True)
        self.assertEqual("ok", report["status"], report)
        self.assertTrue((clone / "local.settings").is_file())
        self.assertIn("/local.settings",
                      (clone / ".git" / "info" / "exclude").read_text(encoding="utf-8"))
        self.assertEqual("", git(clone, "status", "--porcelain", "--untracked-files=all"))
        # The source checkout's own exclude file is not touched.
        source_exclude = self.source / ".git" / "info" / "exclude"
        self.assertNotIn("local.settings",
                         source_exclude.read_text(encoding="utf-8") if source_exclude.exists() else "")

    def test_an_unignored_destination_is_refused_in_a_linked_worktree(self) -> None:
        worktree = self.worktree()
        config = config_of([{"copy": ".env.example", "to": "local.settings"}])
        report = self.runtime(config).run(str(worktree), role="implement")
        self.assertEqual("failed", report["status"])
        self.assertIn("Git does not ignore local.settings", report["detail"])
        self.assertIn("shares its exclude file", report["detail"])
        self.assertFalse((worktree / "local.settings").exists())

    def test_a_tracked_destination_or_a_missing_source_fails_with_its_cause(self) -> None:
        clone = self.clone()
        (clone / "app.txt").unlink()
        tracked = self.runtime(config_of([{"copy": ".env.example", "to": "app.txt"}]))
        self.assertIn("tracked by Git",
                      tracked.run(str(clone), role="review", clone=True)["detail"])
        untracked = self.runtime(config_of([{"copy": "missing.example", "to": ".env"}]))
        self.assertIn("not a tracked file",
                      untracked.run(str(clone), role="review", clone=True)["detail"])
        (self.source / ".env").unlink()
        local = self.runtime(config_of([{"copy": ".env", "source": "local"}]))
        self.assertIn("source file does not exist",
                      local.run(str(self.worktree()), role="implement")["detail"])

    def test_a_symbolic_link_on_the_way_is_refused(self) -> None:
        if os.name == "nt":
            self.skipTest("symbolic links need a privilege on Windows")
        clone = self.clone()
        outside = self.base / "outside"
        outside.mkdir()
        (clone / "linked").symlink_to(outside, target_is_directory=True)
        report = self.runtime(config_of([{"copy": ".env.example", "to": "linked/.env"}])).run(
            str(clone), role="review", clone=True)
        self.assertEqual("failed", report["status"])
        self.assertIn("symbolic link", report["detail"])
        self.assertEqual([], list(outside.iterdir()))


class BaseBranchTrustTests(SetupTestCase):
    """AC-5: what reaches a review clone is trusted only from the base branch."""

    OPTED_IN = config_of([{"copy": ".env", "source": "local"}], review_clone_local_files=True)

    def commit_config(self, text: str) -> None:
        (self.source / ".code-cycle.yml").write_text(text, encoding="utf-8")
        git(self.source, "add", ".code-cycle.yml")
        git(self.source, "commit", "-qm", "configuration")

    def base_setup(self) -> tuple[ws.Setup | None, str]:
        return ws.base_setup_of(self.source, ".code-cycle.yml",
                                ("refs/heads/main",), rc._worktree_config_from_text)

    def test_the_base_declaration_is_read_from_git_not_from_the_working_tree(self) -> None:
        self.commit_config("code_cycle: {}\n")
        # The working tree, as a reviewed branch would leave it.
        (self.source / ".code-cycle.yml").write_text(
            "code_cycle:\n  worktree:\n    review_clone_local_files: true\n    setup:\n"
            "      - copy: .env\n        source: local\n", encoding="utf-8")
        setup, note = self.base_setup()
        assert setup is not None
        self.assertFalse(setup.review_clone_local_files)
        self.assertEqual(frozenset(), setup.local_pairs("review"))
        self.assertIn("refs/heads/main", note)

    def test_the_same_declaration_on_the_base_copies_without_a_question(self) -> None:
        self.commit_config(
            "code_cycle:\n  worktree:\n    review_clone_local_files: true\n    setup:\n"
            "      - copy: .env\n        source: local\n")
        base, _ = self.base_setup()
        clone = self.clone()
        prompts: list[dict] = []
        broker = self.broker(prompt=lambda asked: prompts.append(asked) or grants.DENY)
        report = self.runtime(self.OPTED_IN, base_setup=base).run(
            str(clone), role="review", clone=True, consent=broker)
        self.assertEqual("ok", report["status"], report)
        self.assertEqual([], prompts)
        self.assertEqual(f"TOKEN={SECRET}\n", (clone / ".env").read_text(encoding="utf-8"))

    def test_a_branch_only_opt_in_copies_nothing_until_that_exact_list_is_consented(self) -> None:
        clone = self.clone()
        broker = self.broker()
        runtime = self.runtime(self.OPTED_IN, base_setup=ws.Setup())
        report = runtime.run(str(clone), role="rereview", clone=True, consent=broker)
        self.assertEqual("consent_required", report["status"])
        self.assertFalse((clone / ".env").exists())
        asked = broker.pending[0]
        self.assertEqual("review_local_files", operation_of(asked.grant)["category"])
        self.assertEqual({"files": [[".env", ".env"]]}, operation_of(asked.grant)["detail"])
        self.assertIn(".env -> .env", asked.question["prompt"])
        self.assertIn("Code under review can read", asked.question["prompt"])
        self.assertNotIn(SECRET, json.dumps(asked.record()))

        granted = self.broker(answers={asked.grant.id: grants.ALLOW_CYCLE})
        report = runtime.run(str(clone), role="rereview", clone=True, consent=granted)
        self.assertEqual("ok", report["status"], report)
        self.assertTrue((clone / ".env").is_file())

    def test_an_unreadable_base_trusts_nothing_and_a_denial_copies_nothing(self) -> None:
        clone = self.clone()
        broker = self.broker(prompt=lambda asked: grants.DENY)
        report = self.runtime(self.OPTED_IN, base_setup=None).run(
            str(clone), role="verify", clone=True, consent=broker)
        self.assertEqual("ok", report["status"], report)
        self.assertEqual(["denied"], [item["status"] for item in report["steps"]])
        self.assertFalse((clone / ".env").exists())

    def test_a_changed_file_list_asks_again(self) -> None:
        first = ws.grant_for("review_local_files", "review_clone",
                             {"files": [[".env", ".env"]]}, "linux")
        second = ws.grant_for("review_local_files", "review_clone",
                              {"files": [[".env", ".env"], ["keys.json", "keys.json"]]}, "linux")
        self.assertNotEqual(first.id, second.id)
        self.assertNotEqual(first.fingerprint(first.scopes[0]),
                            second.fingerprint(second.scopes[0]))

    def test_implement_keeps_the_working_declaration(self) -> None:
        worktree = self.worktree()
        report = self.runtime(self.OPTED_IN, base_setup=ws.Setup()).run(
            str(worktree), role="resolve", consent=self.broker())
        self.assertEqual("ok", report["status"], report)
        self.assertTrue((worktree / ".env").is_file())

    def branch_naming_itself(self) -> dict:
        """A reviewed branch whose own configuration names it as the base and opts in."""
        text = ("code_cycle:\n  repository:\n    default_branch: task-self\n  worktree:\n"
                "    review_clone_local_files: true\n    setup:\n"
                "      - copy: .env\n        source: local\n")
        git(self.source, "checkout", "-q", "-b", "task-self")
        self.commit_config(text)
        return rc._worktree_config_from_text(text)

    def test_a_branch_naming_itself_as_the_base_is_not_read_as_the_base(self) -> None:
        # No `origin/HEAD` here: the repository was made with `git init`.
        self.commit_config("code_cycle: {}\n")
        config = self.branch_naming_itself()
        driver = rc.worktree_setup_runtime(config, str(self.source), managed=True)
        assert driver.base_setup is not None
        self.assertEqual(frozenset(), driver.base_setup.local_pairs("review"))
        self.assertIn("refs/heads/main", driver.base_note)
        clone = self.clone()
        broker = self.broker()
        report = self.runtime(config, base_setup=driver.base_setup,
                              base_note=driver.base_note).run(
            str(clone), role="review", clone=True, consent=broker)
        self.assertEqual("consent_required", report["status"], report)
        self.assertFalse((clone / ".env").exists())
        self.assertEqual({"files": [[".env", ".env"]]},
                         operation_of(broker.pending[0].grant)["detail"])

    def test_an_unidentified_base_asks_even_when_the_configuration_names_one(self) -> None:
        # Neither `origin/HEAD` nor `main` or `master`: nothing names the base
        # but the working configuration, which the reviewed branch controls.
        git(self.source, "branch", "-m", "main", "trunk")
        config = self.branch_naming_itself()
        driver = rc.worktree_setup_runtime(config, str(self.source), managed=True)
        self.assertIsNone(driver.base_setup)
        self.assertIn("could not be identified", driver.base_note)
        clone = self.clone()
        broker = self.broker()
        report = self.runtime(config, base_setup=driver.base_setup,
                              base_note=driver.base_note).run(
            str(clone), role="rereview", clone=True, consent=broker)
        self.assertEqual("consent_required", report["status"], report)
        self.assertFalse((clone / ".env").exists())


class ConsentHintTests(SetupTestCase):
    """The unattended stop lists only the answers the question accepts."""

    def test_a_setup_question_is_never_offered_forever(self) -> None:
        grant = ws.grant_for("review_local_files", "review_clone",
                             {"files": [[".env", ".env"]]}, "linux")
        self.assertEqual((grants.ALLOW_CYCLE, grants.ALLOW_PERSISTENT, grants.DENY),
                         grants.answer_choices(grant.operation))
        with self.assertRaises(grants.GrantError):
            self.broker().apply_answer(grant, grant.scopes[0], grants.ALLOW_GLOBAL)
        asked = SimpleNamespace(role="review", grant=grant, blocker={"command": "copy .env"})
        stage = SimpleNamespace(
            consent=SimpleNamespace(pending=[asked], prompt=None), report=SimpleNamespace(),
            api=rc, stop=lambda because, **_options: because)
        nothing: Any = SimpleNamespace()
        because: Any = cycle_dispatch.StageDispatch.unfinished(stage, nothing, nothing, None)
        self.assertIn(f"--grant {grant.id}=cycle|persistent|deny)", because)
        self.assertNotIn("forever", because)

    def test_other_questions_keep_the_answers_they_accept(self) -> None:
        self.assertEqual(("cycle", "persistent", "forever", "deny"),
                         grants.answer_choices({"tool": "Bash"}))
        self.assertEqual(("cycle", "deny"),
                         grants.answer_choices({"sensitive": {"cycle_only": True}}))
        self.assertEqual(("cycle", "deny"),
                         grants.answer_choices({"compose": {"resolution": "timeout"}}))
        self.assertEqual(("deny",), grants.answer_choices(
            {"kind": grants.WORKTREE_SETUP_KIND, "scope_policy": "unknown"}))


class PublicationGuardTests(SetupTestCase):
    """AC-7: a copied file is never pushed, even after a forced `git add`."""

    def prepared(self) -> Path:
        clone = self.clone()
        git(clone, "checkout", "-q", "-b", "task-589")
        report = self.runtime(config_of([{"copy": ".env", "source": "local"}])).run(
            str(clone), role="implement", clone=True)
        self.assertEqual("ok", report["status"], report)
        return clone

    def test_the_marker_lists_copied_files_for_a_clone_and_a_linked_worktree(self) -> None:
        clone = self.prepared()
        self.assertEqual((".env",), publication.setup_copied_paths(str(clone)))
        worktree = self.worktree()
        self.runtime(config_of([{"copy": ".env", "source": "local"}])).run(
            str(worktree), role="implement")
        self.assertEqual((".env",), publication.setup_copied_paths(str(worktree)))
        self.assertEqual((), publication.setup_copied_paths(str(self.source)))
        # The hook runs as one copied script, so it keeps its own reader.
        for checkout in (clone, worktree, self.source):
            self.assertEqual(publication.setup_copied_paths(str(checkout)),
                             sp._setup_copied_paths(str(checkout)))
        self.assertEqual(publication.SETUP_MARKER, ws.MARKER_NAME)

    def test_a_forced_add_is_refused_by_the_push_guard_naming_only_the_file(self) -> None:
        clone = self.prepared()
        sp._refuse_setup_files(str(clone), subprocess.run)  # nothing committed yet
        (clone / "app.txt").write_text("changed\n", encoding="utf-8")
        git(clone, "commit", "-qam", "ordinary change")
        sp._refuse_setup_files(str(clone), subprocess.run)
        git(clone, "add", "-f", ".env")
        git(clone, "commit", "-qm", "forced")
        with self.assertRaises(sp.PolicyError) as raised:
            sp._refuse_setup_files(str(clone), subprocess.run)
        self.assertIn(".env", str(raised.exception))
        self.assertNotIn(SECRET, str(raised.exception))
        # Deleting it in a later commit still leaves it in the branch's history.
        git(clone, "rm", "-q", "--cached", ".env")
        git(clone, "commit", "-qm", "untrack")
        with self.assertRaises(sp.PolicyError):
            sp._refuse_setup_files(str(clone), subprocess.run)

    def test_publication_stops_before_any_push(self) -> None:
        clone = self.prepared()
        git(clone, "remote", "set-url", "origin", "git@github.com:owner/repository.git")
        git(clone, "add", "-f", ".env")
        git(clone, "commit", "-qm", "forced")
        commands: list[list[str]] = []

        def run(argv, **options):
            commands.append(argv)
            if argv[0] == "gh":
                return subprocess.CompletedProcess(argv, 0, '{"viewerPermission": "WRITE"}', "")
            if argv[:2] == ["git", "ls-remote"]:
                return subprocess.CompletedProcess(argv, 0, argv[-1] + "\n", "")
            if "push" in argv:
                raise AssertionError("the upload must never start")
            options.pop("env", None)
            return subprocess.run(argv, **options)

        for action in ("preflight", "push"):
            with self.subTest(action=action):
                evidence = publication.transport(
                    action, "owner/repository", "main", cwd=str(clone), run=run)
                self.assertEqual("failed", evidence["status"])
                self.assertEqual(".env", evidence["setup_file"])
                self.assertIn("contains .env", evidence["error"])
                self.assertNotIn(SECRET, json.dumps(evidence))
        self.assertFalse(any("push" in argv for argv in commands))

    def test_a_destination_starting_with_a_colon_is_refused_with_its_cause(self) -> None:
        with self.assertRaises(ws.SetupError) as raised:
            ws.parse(config_of([{"copy": ".env", "source": "local", "to": ":local.env"}]))
        self.assertIn("pathspec", str(raised.exception))

    def test_a_marker_path_starting_with_a_colon_is_still_checked_literally(self) -> None:
        # Both readers keep such a path, and the check names it literally.
        clone = self.prepared()
        marker = clone / ".git" / publication.SETUP_MARKER
        payload = json.loads(marker.read_text(encoding="utf-8"))
        payload["copied"] = [{"path": ":local.env"}, {"path": "-local.env"}]
        marker.write_text(json.dumps(payload), encoding="utf-8")
        self.assertEqual((":local.env", "-local.env"), publication.setup_copied_paths(str(clone)))
        self.assertEqual((":local.env", "-local.env"), sp._setup_copied_paths(str(clone)))
        sp._refuse_setup_files(str(clone), subprocess.run)  # nothing committed: no refusal
        self.assertEqual(":(literal):local.env", publication.literal_pathspec(":local.env"))

    def test_a_copied_file_starting_with_a_dash_is_guarded_too(self) -> None:
        names = ["-local.env"]
        for name in names:
            with self.subTest(name=name):
                clone = self.clone(f"clone{names.index(name)}")
                git(clone, "checkout", "-q", "-b", "task-589")
                git(clone, "remote", "set-url", "origin", "git@github.com:owner/repository.git")
                report = self.runtime(
                    config_of([{"copy": ".env", "source": "local", "to": name}])).run(
                    str(clone), role="implement", clone=True)
                self.assertEqual("ok", report["status"], report)
                self.assertEqual((name,), publication.setup_copied_paths(str(clone)))
                self.assertEqual((name,), sp._setup_copied_paths(str(clone)))
                sp._refuse_setup_files(str(clone), subprocess.run)  # nothing committed yet
                git(clone, "add", "-f", "--", f"./{name}")
                git(clone, "commit", "-qm", "forced")
                with self.assertRaises(sp.PolicyError) as raised:
                    sp._refuse_setup_files(str(clone), subprocess.run)
                self.assertIn(name, str(raised.exception))
                self.assertNotIn(SECRET, str(raised.exception))

                def run(argv, **options):
                    if argv[0] == "gh":
                        return subprocess.CompletedProcess(
                            argv, 0, '{"viewerPermission": "WRITE"}', "")
                    if argv[:2] == ["git", "ls-remote"]:
                        return subprocess.CompletedProcess(argv, 0, argv[-1] + "\n", "")
                    if "push" in argv:
                        raise AssertionError("the upload must never start")
                    options.pop("env", None)
                    return subprocess.run(argv, **options)

                evidence = publication.transport(
                    "push", "owner/repository", "main", cwd=str(clone), run=run)
                self.assertEqual("failed", evidence["status"])
                self.assertEqual(name, evidence["setup_file"])
                self.assertNotIn(SECRET, json.dumps(evidence))


class ProposalTests(SetupTestCase):
    """AC-8: without configuration, one question, and a repository answer is reused."""

    def test_a_missing_env_file_with_a_tracked_template_is_detected(self) -> None:
        clone = self.clone()
        steps = ws.detect(clone)
        self.assertEqual([(".env.example", ".env", "template")],
                         [(step.source, step.destination, step.origin) for step in steps])
        (clone / ".env").write_text("X=1\n", encoding="utf-8")
        self.assertEqual((), ws.detect(clone))

    def test_no_template_or_an_optional_env_file_proposes_nothing(self) -> None:
        (self.source / "docker-compose.yml").write_text(
            "services:\n  app:\n    env_file:\n      - path: .env\n        required: false\n"
            "      - other.env\n", encoding="utf-8")
        git(self.source, "commit", "-qam", "compose")
        self.assertEqual((), ws.detect(self.clone()))

    def test_the_compose_file_of_the_configured_test_is_read(self) -> None:
        git(self.source, "mv", "docker-compose.yml", "docker-compose-local.yml")
        git(self.source, "commit", "-qm", "rename")
        clone = self.clone()
        self.assertEqual((), ws.detect(clone))
        command = "docker compose -f docker-compose-local.yml run --rm app npm test"
        self.assertEqual([".env"], [step.destination for step in ws.detect(clone, (command,))])

    def test_one_question_and_a_repository_answer_is_reused_in_later_cycles(self) -> None:
        runtime = self.runtime({})
        first = self.clone("first")
        broker = self.broker()
        report = runtime.run(str(first), role="implement", clone=True, consent=broker)
        self.assertEqual("consent_required", report["status"])
        self.assertEqual(1, len(broker.pending))
        self.assertFalse((first / ".env").exists())
        asked = broker.pending[0]
        self.assertEqual("proposed_copy", operation_of(asked.grant)["category"])
        self.assertEqual(["this cycle", "this repository", "deny"], asked.question["options"])
        self.assertIn(".env.example -> .env", asked.question["prompt"])

        prompts: list[dict] = []
        answering = self.broker(
            prompt=lambda question: prompts.append(question) or grants.ALLOW_PERSISTENT)
        report = runtime.run(str(first), role="implement", clone=True, consent=answering)
        self.assertEqual("ok", report["status"], report)
        self.assertEqual(1, len(prompts))
        self.assertEqual("TOKEN=example\n", (first / ".env").read_text(encoding="utf-8"))

        # A later cycle: a new broker over the same store, and nobody to ask.
        later = self.broker()
        for index, role in enumerate(("review", "rereview", "verify")):
            clone = self.clone(f"later-{index}")
            report = runtime.run(str(clone), role=role, clone=True, consent=later)
            self.assertEqual("ok", report["status"], report)
            self.assertTrue((clone / ".env").is_file())
        self.assertEqual([], later.pending)
        # The stored decision is listed, so it can be revoked.
        stored = self.store().list("owner/repo")
        self.assertEqual([asked.grant.id], [entry["grant"] for entry in stored])

    def test_a_repository_denial_is_remembered_and_copies_nothing(self) -> None:
        runtime = self.runtime({})
        denying = self.broker(prompt=lambda question: grants.DENY)
        runtime.run(str(self.clone("first")), role="implement", clone=True, consent=denying)
        later = self.broker()
        clone = self.clone("later")
        report = runtime.run(str(clone), role="review", clone=True, consent=later)
        self.assertEqual("ok", report["status"], report)
        self.assertEqual(["denied"], [item["status"] for item in report["steps"]])
        self.assertFalse((clone / ".env").exists())
        self.assertEqual([], later.pending)

    def test_a_declared_setup_turns_the_proposal_off(self) -> None:
        clone = self.clone()
        report = self.runtime(config_of([])).run(
            str(clone), role="review", clone=True, consent=self.broker())
        self.assertEqual("ok", report["status"])
        self.assertFalse((clone / ".env").exists())


class CommandTests(SetupTestCase):
    """AC-9 and AC-10: commands ask for their exact text, and failures stay redacted."""

    def command(self, body: str) -> str:
        script = self.base / "step.py"
        script.write_text(body, encoding="utf-8")
        return f"{sys.executable} {script}"

    def test_a_command_runs_only_after_consent_and_once(self) -> None:
        command = self.command("open('ran.log', 'a').write('x')\n")
        (self.source / ".gitignore").write_text(".env\nran.log\n", encoding="utf-8")
        git(self.source, "commit", "-qam", "ignore")
        clone = self.clone()
        runtime = self.runtime(config_of([{"run": command}]))
        self.assertEqual("consent_required",
                         runtime.run(str(clone), role="implement", clone=True)["status"])
        broker = self.broker()
        report = runtime.run(str(clone), role="implement", clone=True, consent=broker)
        self.assertEqual("consent_required", report["status"])
        self.assertFalse((clone / "ran.log").exists())
        asked = broker.pending[0]
        self.assertEqual({"command": command}, operation_of(asked.grant)["detail"])
        self.assertIn("outside the stage sandbox", asked.question["prompt"])

        granted = self.broker(answers={asked.grant.id: grants.ALLOW_CYCLE})
        report = runtime.run(str(clone), role="implement", clone=True, consent=granted)
        self.assertEqual("ok", report["status"], report)
        self.assertEqual([("ran", 0)],
                         [(item["status"], item["exit_code"]) for item in report["steps"]])
        runtime.run(str(clone), role="resolve", clone=True, consent=granted)
        self.assertEqual("x", (clone / "ran.log").read_text(encoding="utf-8"))

    def test_a_windows_command_keeps_its_backslashes(self) -> None:
        command = r'C:\tools\python.exe "C:\Temp dir\step.py" --flag'
        self.assertEqual(command, ws.command_arguments(command, windows=True))
        self.assertEqual([r"C:\tools\python.exe", r"C:\Temp dir\step.py", "--flag"],
                         ws.command_words(command, windows=True))
        self.assertEqual(["python3", "a b.py"], ws.command_arguments("python3 'a b.py'",
                                                                     windows=False))
        with self.assertRaises(ValueError):
            ws.command_words('python "unterminated', windows=True)
        seen = []

        def run(arguments, **options):
            seen.append(arguments)
            return subprocess.CompletedProcess(arguments, 0, "", "")

        runtime = self.runtime(config_of([]))
        runtime.run_command = run
        step = ws.Step("run", ws.STAGES, command="python3 step.py", timeout=5)
        self.assertIsNone(runtime._command(self.base, step, {}, []))
        self.assertEqual([ws.command_arguments("python3 step.py")], seen)

    def test_a_changed_command_and_a_review_clone_ask_again(self) -> None:
        first = ws.grant_for("command", "worktree", {"command": "npm ci"}, "linux")
        changed = ws.grant_for("command", "worktree", {"command": "npm ci --force"}, "linux")
        review = ws.grant_for("command", "review_clone", {"command": "npm ci"}, "linux")
        self.assertEqual(3, len({first.id, changed.id, review.id}))
        self.assertIn("code of the branch under review",
                      grants.question(review, review.scopes[0], role="review")["prompt"])
        clone = self.clone()
        broker = self.broker(answers={first.id: grants.ALLOW_CYCLE})
        report = self.runtime(config_of([{"run": "npm ci --force"}])).run(
            str(clone), role="implement", clone=True, consent=broker)
        self.assertEqual("consent_required", report["status"])
        self.assertEqual([changed.id], report["pending"])

    def test_a_denied_command_is_skipped_and_the_stage_continues(self) -> None:
        clone = self.clone()
        command = self.command("raise SystemExit(9)\n")
        broker = self.broker(prompt=lambda question: grants.DENY)
        report = self.runtime(config_of([{"run": command}])).run(
            str(clone), role="implement", clone=True, consent=broker)
        self.assertEqual("ok", report["status"])
        self.assertEqual(["denied"], [item["status"] for item in report["steps"]])

    def test_a_failure_reports_step_exit_code_and_redacted_output(self) -> None:
        command = self.command(
            "import sys\nprint(open('.env').read())\n"
            # The literal is split so the package validator's private-data
            # scan does not read this fixture as a real credential.
            "print('pass' 'word=swordfish ghp_abcdefghijklmnop1234')\nsys.exit(3)\n")
        worktree = self.worktree()
        config = config_of([{"copy": ".env", "source": "local"}, {"run": command}])
        grant = ws.grant_for("command", "worktree", {"command": command}, "linux")
        broker = self.broker(answers={grant.id: grants.ALLOW_CYCLE})
        report = self.runtime(config).run(str(worktree), role="implement", consent=broker)
        self.assertEqual("failed", report["status"])
        self.assertEqual(3, report["exit_code"])
        self.assertEqual(f"run {command}", report["step"])
        everything = json.dumps(report) + json.dumps(ws.public_report(report))
        self.assertNotIn(SECRET, everything)
        self.assertNotIn("swordfish", everything)
        self.assertNotIn("ghp_abcdefghijklmnop1234", everything)
        self.assertIn("[REDACTED]", report["output"])
        refusal = ex._worktree_setup_refusal(
            router.parse_target("claude:anthropic/claude-sonnet-5 high"), report)
        assert refusal is not None
        self.assertEqual("precondition", refusal.failure_code)
        self.assertEqual("failed", refusal.artifacts["worktree_setup"]["status"])
        self.assertIn("exit 3", refusal.detail)
        self.assertNotIn(SECRET, refusal.detail + json.dumps(refusal.artifacts))

    def test_a_missing_program_is_a_reported_failure(self) -> None:
        clone = self.clone()
        command = "code-cycle-no-such-program --flag"
        grant = ws.grant_for("command", "review_clone", {"command": command}, "linux")
        report = self.runtime(config_of([{"run": command}])).run(
            str(clone), role="review", clone=True,
            consent=self.broker(answers={grant.id: grants.ALLOW_CYCLE}))
        self.assertEqual(("failed", 127), (report["status"], report["exit_code"]))


class ConsentPlumbingTests(SetupTestCase):
    """The setup decisions travel through the shared consent machinery."""

    def test_a_recorded_request_is_rebuilt_on_resume_and_a_forged_one_is_not(self) -> None:
        grant = ws.grant_for("command", "worktree", {"command": "npm ci"}, "linux")
        request = grants.PermissionRequest(
            grant, grant.scopes[0], "implement", {"id": "Q-001"}).record()
        self.assertEqual(ws.KIND, request["kind"])
        self.assertEqual(f"--grant {grant.id}=<answer>", request["answer_with"])
        broker = self.broker(answers={grant.id: grants.ALLOW_PERSISTENT},
                             resume_requests=(json.loads(json.dumps(request)),))
        rebuilt = broker._resume_grant(grant.id)
        assert rebuilt is not None
        self.assertEqual(grant.operation, rebuilt.operation)
        broker.prepare_answers("claude", "implement")
        self.assertFalse([note for note in broker.notes if "cannot apply" in note], broker.notes)
        self.assertEqual("allow", self.store().load("owner/repo", grant, grant.scopes[0]))

        forged = {**request, "pattern": {**request["pattern"], "detail": {"command": "rm -rf /"}}}
        other = self.broker(answers={grant.id: grants.ALLOW_PERSISTENT},
                            resume_requests=(forged,))
        self.assertIsNone(other._resume_grant(grant.id))

    def test_forever_is_refused_and_the_executor_never_receives_the_grant(self) -> None:
        grant = ws.grant_for("command", "worktree", {"command": "npm ci"}, "linux")
        broker = self.broker()
        with self.assertRaises(grants.GrantError):
            broker.apply_answer(grant, grant.scopes[0], grants.ALLOW_GLOBAL)
        broker.operations[grant.id] = grant
        broker.apply_answer(grant, grant.scopes[0], grants.ALLOW_CYCLE)
        self.assertEqual((), broker.granted("claude", "implement"))
        self.assertEqual((), broker.command_entries("claude", "implement"))
        self.assertIsNone(grants.from_entry(
            {"operation": {**operation_of(grant), "detail": {"command": "other"}},
             "platform": "linux"}))


class ExecutorDenyRuleTests(SetupTestCase):
    """AC-12: an executor deny rule is named, and no ineffective grant is offered."""

    def settings(self, payload: dict) -> Path:
        home = self.base / "home"
        (home / ".claude").mkdir(parents=True, exist_ok=True)
        (home / ".claude" / "settings.json").write_text(json.dumps(payload), encoding="utf-8")
        return home

    def test_claude_deny_rules_that_hide_the_file_are_found(self) -> None:
        clone = self.clone()
        for payload, rule in (
            ({"permissions": {"deny": ["Bash(rm:*)", "Read(./.env)"]}}, "permissions.deny Read(./.env)"),
            ({"permissions": {"deny": ["Read(**/.env*)"]}}, "permissions.deny Read(**/.env*)"),
            ({"sandbox": {"filesystem": {"denyRead": ["**/.env*"]}}},
             "sandbox.filesystem.denyRead **/.env*"),
        ):
            with self.subTest(rule=rule):
                home = self.settings(payload)
                denial = ws.executor_read_denial("claude", clone, ".env", home=home, managed=())
                assert denial is not None
                self.assertEqual(rule, denial["rule"])
                self.assertEqual(str(home / ".claude" / "settings.json"), denial["source"])
        home = self.settings({"permissions": {"deny": ["Read(./secrets/**)", "Read(.envrc)"]}})
        self.assertIsNone(ws.executor_read_denial("claude", clone, ".env", home=home, managed=()))
        self.assertIsNotNone(
            ws.executor_read_denial("claude", clone, "secrets/a/key", home=home, managed=()))
        self.assertIsNone(ws.executor_read_denial("codex", clone, ".env", home=home, managed=()))

    def test_the_result_names_the_cause_and_asks_for_no_grant(self) -> None:
        home = self.settings({"permissions": {"deny": ["Read(**/.env*)"]}})
        clone = self.clone()
        runtime = self.runtime(config_of([{"copy": ".env.example", "to": ".env"}]), home=home)
        report = runtime.run(str(clone), role="rereview", clone=True, executor="claude")
        self.assertEqual("ok", report["status"], report)
        self.assertEqual([".env"], [item["path"] for item in report["unreadable"]])
        told = ws.notice(report)
        self.assertIn("Executor limit: .env exists", told)
        self.assertIn("Read(**/.env*)", told)
        self.assertIn("No toolkit grant can lift an executor rule", told)
        self.assertIn("not_verified", told)

        blocker = {"kind": "sandbox_filesystem_access",
                   "command": "docker compose run --rm app npm test",
                   "error": "env file /tmp/clone/.env not found: permission denied"}
        denial = ws.denial_for_blocker(report["unreadable"], blocker)
        assert denial is not None
        self.assertEqual(".env", denial["path"])
        self.assertIsNone(ws.denial_for_blocker(
            report["unreadable"], {**blocker, "error": "cannot read .envrc"}))
        self.assertIsNone(ws.denial_for_blocker(
            report["unreadable"], {**blocker, "kind": "sandbox_network_access"}))
        self.assertIsNone(ws.denial_for_blocker([], blocker))


def completed(stdout: str = "", returncode: int = 0) -> SimpleNamespace:
    return SimpleNamespace(stdout=stdout, stderr="", returncode=returncode,
                           process_exited=True)


class ReviewCloneBoundaryTests(SetupTestCase):
    """AC-2, AC-3, AC-11 and AC-13: the disposable clone of a review, set up first.

    The reviewer is a fake CLI; the clone, the setup and the configured test
    are real. The test stands for `docker compose run` with `env_file: .env`:
    it cannot start without that file, exactly as Compose cannot.
    """

    TEST = ("import pathlib, sys\n"
            "if not pathlib.Path('.env').is_file():\n"
            "    print('env file .env not found'); sys.exit(2)\n"
            "sys.exit(0 if pathlib.Path('app.txt').read_text() == 'app\\n' else 1)\n")

    def setUp(self) -> None:
        super().setUp()
        (self.source / "run_test.py").write_text(self.TEST, encoding="utf-8")
        git(self.source, "add", "run_test.py")
        git(self.source, "commit", "-qm", "test")
        self.target = router.parse_target("claude:anthropic/claude-sonnet-5 high")
        # The implementer checkout a review clones: the committed task worktree.
        self.checkout = self.worktree()

    def review(self, setup, runner):
        return ex.dispatch(
            router.RoutingDecision("reviewer", self.target, router.RoutingMode.PRODUCTION),
            "review the change", ex.Registry([ex.ClaudeAdapter()]), cwd=str(self.checkout),
            runner=runner, worktree_setup=setup,
            probes={"claude": ex.ProbeResult("claude", ex.Availability.READY, "test")})

    def setup_for(self, config: dict, role: str = "rereview", **options):
        runtime = self.runtime(config, **options)
        return lambda path, clone: runtime.run(path, role=role, clone=clone,
                                               consent=self.broker(), executor="claude")

    def test_without_setup_the_configured_test_cannot_start_in_the_clone(self) -> None:
        seen = {}

        def runner(argv, timeout=None, cwd=None, env=None):
            seen["test"] = subprocess.run([sys.executable, "run_test.py"], cwd=cwd).returncode
            return completed("{}")

        self.review(None, runner)
        self.assertEqual(2, seen["test"])

    def test_the_configured_test_starts_in_a_rereview_clone_and_the_clone_stays_clean(self) -> None:
        seen = {}

        def runner(argv, timeout=None, cwd=None, env=None):
            seen["cwd"] = cwd
            seen["prompt"] = argv[argv.index("-p") + 1]
            seen["env"] = (Path(str(cwd)) / ".env").read_text(encoding="utf-8")
            seen["test"] = subprocess.run([sys.executable, "run_test.py"], cwd=cwd).returncode
            return completed("{}")

        result = self.review(
            self.setup_for(config_of([{"copy": ".env.example", "to": ".env"}])), runner)
        self.assertEqual(ex.DispatchOutcome.SUCCEEDED, result.outcome, result.detail)
        self.assertNotEqual(str(self.checkout), seen["cwd"])
        self.assertEqual("TOKEN=example\n", seen["env"])
        self.assertEqual(0, seen["test"])
        self.assertIn("Runtime worktree setup already ran", seen["prompt"])
        # The copy is the clone's baseline, never a reviewer's change.
        self.assertNotIn("warning", result.detail)
        self.assertEqual("ok", result.artifacts["worktree_setup"]["status"])
        self.assertEqual([".env"], result.artifacts["worktree_setup"]["copied"])
        self.assertFalse(Path(seen["cwd"]).exists())
        self.assertFalse((self.checkout / ".env").exists())

    def test_a_real_test_failure_still_fails_in_the_prepared_clone(self) -> None:
        (self.checkout / "app.txt").write_text("broken\n", encoding="utf-8")
        git(self.checkout, "commit", "-qam", "regression")
        seen = {}

        def runner(argv, timeout=None, cwd=None, env=None):
            seen["test"] = subprocess.run([sys.executable, "run_test.py"], cwd=cwd).returncode
            return completed("{}")

        self.review(self.setup_for(config_of([{"copy": ".env.example", "to": ".env"}])), runner)
        # It started (not exit 2) and reported the real failure.
        self.assertEqual(1, seen["test"])

    def test_a_reviewer_edit_is_still_detected_after_the_setup(self) -> None:
        def runner(argv, timeout=None, cwd=None, env=None):
            (Path(str(cwd)) / "reviewer.txt").write_text("edit", encoding="utf-8")
            return completed("{}")

        result = self.review(
            self.setup_for(config_of([{"copy": ".env.example", "to": ".env"}])), runner)
        self.assertIn("the reviewer changed its disposable workspace", result.detail)

    def test_a_failed_or_unanswered_setup_never_starts_the_agent(self) -> None:
        def runner(argv, timeout=None, cwd=None, env=None):
            raise AssertionError("the agent must not start")

        failed = self.review(
            self.setup_for(config_of([{"copy": "missing.example", "to": ".env"}])), runner)
        self.assertEqual(ex.DispatchOutcome.FAILED, failed.outcome)
        self.assertEqual("precondition", failed.failure_code)
        self.assertEqual("not_started", failed.start_state)
        self.assertIn("not a tracked file", failed.detail)
        self.assertEqual("failed", failed.artifacts["worktree_setup"]["status"])

        pending = self.review(self.setup_for(config_of([{"run": "npm ci"}])), runner)
        self.assertEqual("consent_required", pending.artifacts["worktree_setup"]["status"])
        self.assertIn("needs a decision", pending.detail)

        def broken(path, clone):
            raise RuntimeError("defect")

        crashed = self.review(broken, runner)
        self.assertEqual("precondition", crashed.failure_code)
        self.assertEqual("not_started", crashed.start_state)

    def test_a_writing_stage_is_set_up_in_its_own_worktree(self) -> None:
        seen = {}

        def runner(argv, timeout=None, cwd=None, env=None):
            seen["cwd"] = cwd
            seen["env"] = (Path(str(cwd)) / ".env").is_file()
            return completed("{}")

        runtime = self.runtime(config_of([{"copy": ".env", "source": "local"}]))
        result = ex.dispatch(
            router.RoutingDecision("deep_coder", self.target, router.RoutingMode.PRODUCTION),
            "implement", ex.Registry([ex.ClaudeAdapter()]), cwd=str(self.checkout),
            runner=runner, writes=True,
            worktree_setup=lambda path, clone: runtime.run(
                path, role="implement", clone=clone, executor="claude"),
            probes={"claude": ex.ProbeResult("claude", ex.Availability.READY, "test")})
        self.assertEqual(ex.DispatchOutcome.SUCCEEDED, result.outcome, result.detail)
        self.assertEqual(str(self.checkout), seen["cwd"])
        self.assertTrue(seen["env"])
        self.assertEqual("", git(self.checkout, "status", "--porcelain", "--untracked-files=all"))


class DriverRuntimeTests(SetupTestCase):
    """The driver builds the cycle's setup from the configuration it loaded."""

    def test_local_files_come_from_the_main_checkout_and_the_base_is_read(self) -> None:
        (self.source / ".code-cycle.yml").write_text("code_cycle: {}\n", encoding="utf-8")
        git(self.source, "add", ".code-cycle.yml")
        git(self.source, "commit", "-qm", "configuration")
        worktree = self.worktree()
        config = config_of([{"copy": ".env", "source": "local"}], review_clone_local_files=True)
        config["code_cycle"]["allowed_commands"] = {"test": "docker compose run app test"}
        runtime = rc.worktree_setup_runtime(config, str(worktree), managed=True)
        self.assertEqual(self.source, runtime.source_root)
        assert runtime.base_setup is not None
        self.assertEqual(frozenset(), runtime.base_setup.local_pairs("review"))
        self.assertEqual(("docker compose run app test",), runtime.commands)
        self.assertTrue(runtime.managed)
        self.assertFalse(rc.worktree_setup_runtime({}, str(worktree), managed=False).managed)


if __name__ == "__main__":
    unittest.main()
