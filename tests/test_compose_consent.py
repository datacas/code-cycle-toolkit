"""#398: declared Docker Compose checks under the #409 exact-operation consent.

`docker compose config` is emulated: the fake reads the JSON Compose files the
command names in its directory, so the real identity code (global options,
environment prefixes, warnings, digest) runs without a Docker daemon.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import command_permissions as cp
import executors as ex
import cycle
import grants
import stage_permissions as sp

CHECK = "docker compose -f docker-compose-local.yml run --rm backend-test pytest -q"
CLEAN = {"services": {"backend-test": {"image": "python:3.12",
                                       "volumes": [{"type": "bind", "source": "SRC", "target": "/app"}]}}}


def fake_compose(arguments, cwd=None, env=None, **_kwargs):
    """`docker compose [globals] config --format json`, from JSON files in cwd."""
    if arguments[-2:] != ["--format", "json"] or "config" not in arguments:
        return subprocess.CompletedProcess(arguments, 1, "", "unsupported")
    files, profiles, index = [], [], 2
    while index < len(arguments) and arguments[index] != "config":
        if arguments[index] in {"-f", "--file"}:
            files.append(arguments[index + 1])
            index += 2
        elif arguments[index].startswith("--file="):
            files.append(arguments[index].partition("=")[2])
            index += 1
        elif arguments[index] == "--profile":
            profiles.append(arguments[index + 1])
            index += 2
        else:
            index += 1
    config: dict = {}
    for name in files or ["compose.json"]:
        path = Path(cwd or ".") / name
        if not path.exists():
            return subprocess.CompletedProcess(arguments, 14, "", f"open {path}: no such file")
        # JSON-escaped, so a Windows path's backslashes stay valid JSON.
        text = path.read_text(encoding="utf-8").replace("SRC", json.dumps(str(Path(cwd or ".").resolve()))[1:-1])
        config.update(json.loads(text))
    config["x-resolved"] = {"profiles": profiles,
                            "env": {key: (env or {}).get(key) for key in ("APP_ENV", "COMPOSE_PROFILES")}}
    return subprocess.CompletedProcess(arguments, 0, json.dumps(config), "")


def fake_run(arguments, cwd, env, timeout):
    """`stage_permissions.COMPOSE_RUN`, answered by `fake_compose`."""
    return fake_compose(arguments, cwd=cwd, env=env)


def posix(path) -> str:
    """A path as a command word: shell words treat backslashes as escapes."""
    return Path(path).as_posix()


class ComposeConsentCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="code-cycle-398-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = grants.ConsentStore(self.root / "consents.json")
        self.clone = self.make_clone("clone-a")
        self.tmpdir = self.make_tmpdir()
        patcher = patch.object(sp, "COMPOSE_RUN", side_effect=fake_run)
        self.compose = patcher.start()
        self.addCleanup(patcher.stop)

    def make_clone(self, name: str, config: dict | None = None) -> Path:
        clone = self.root / name
        (clone / ".git").mkdir(parents=True)
        self.write(clone, config or CLEAN)
        return clone

    def make_tmpdir(self) -> str:
        scratch = tempfile.TemporaryDirectory(prefix="code-cycle-tmp-", dir=self.root)
        self.addCleanup(scratch.cleanup)
        return scratch.name

    @staticmethod
    def write(clone: Path, config: dict) -> None:
        (clone / "docker-compose-local.yml").write_text(json.dumps(config), encoding="utf-8")

    def policy(self, role="review", **changes) -> sp.StagePolicy:
        values = {"repo": "owner/repo", "tmpdir": self.tmpdir, "docker": True,
                  "test_command": "python3 -m unittest", "verify_prefixes": (CHECK,), **changes}
        return sp.StagePolicy(role, **values)

    def broker(self, **changes) -> grants.ConsentBroker:
        return grants.ConsentBroker(changes.pop("repo", "owner/repo"), platform="linux",
                                    store=self.store, **changes)

    def request(self, command=CHECK, policy=None, broker=None, cwd=None):
        broker = broker or self.broker()
        request = cp.refused_operation([command], policy or self.policy(), broker, "claude",
                                       str(cwd or self.clone))
        return request, broker

    def allowed(self, command=CHECK, policy=None, broker=None, cwd=None, role="review") -> bool:
        broker = broker or self.broker()
        policy = replace(policy or self.policy(role), command_permissions=broker.command_entries("claude", role))
        return sp.check(command, policy, cwd=str(cwd or self.clone)).allowed

    def answer(self, request, broker, answer="persistent"):
        grant = broker.grant_for(request)
        broker.apply_answer(grant, grant.scope_for("claude", "linux"), answer)
        return grant

    def prior_request(self, grant):
        scope = grant.scope_for("claude", "linux")
        return grants.PermissionRequest(grant, scope, "review", {}).record()

    def save_decision(self, name, permissions, task="522"):
        directory = self.root / "decisions"
        directory.mkdir(exist_ok=True)
        path = directory / f"decisions-{name}.json"
        record = {"repo": "owner/repo", "task": task}
        if permissions is not None:
            record["permissions"] = permissions
        path.write_text(json.dumps(record), encoding="utf-8")
        return path

class ResumeGrantPersistenceTests(unittest.TestCase):
    setUp = ComposeConsentCase.setUp
    make_clone = ComposeConsentCase.make_clone
    make_tmpdir = ComposeConsentCase.make_tmpdir
    write = staticmethod(ComposeConsentCase.write)
    policy = ComposeConsentCase.policy
    broker = ComposeConsentCase.broker
    request = ComposeConsentCase.request
    answer = ComposeConsentCase.answer
    prior_request = ComposeConsentCase.prior_request
    save_decision = ComposeConsentCase.save_decision

    def test_resume_persists_an_earlier_grant_before_a_different_refusal(self):
        asked, original = self.request()
        grant_x = original.grant_for(asked)
        asked_y, broker_y = self.request(policy=self.policy(role="implement"))
        grant_y = broker_y.grant_for(asked_y)
        self.save_decision("a", [self.prior_request(grant_x)])
        self.save_decision("b", [self.prior_request(grant_y)])
        self.save_decision("c", None)
        requests = grants.load_resume_requests(self.root / "decisions", "owner/repo", "522")

        resumed = self.broker(answers={grant_x.id: "persistent"}, resume_requests=requests)
        resumed.prepare_answers("claude", "implement")

        self.assertFalse(any(grant_x.id in note for note in resumed.notes))
        self.assertTrue(any(entry.get("operation") == grant_x.operation
                            for entry in self.store.list("owner/repo")))
        # The next resume only needs the other outstanding answer; X is already
        # in the repository store and is available before any operation is hit.
        later = self.broker(resume_requests=requests)
        self.assertTrue(any(entry["operation"] == grant_x.operation
                            for entry in later.command_entries("claude", "implement")))
        self.assertFalse(any(grant_x.id in note for note in later.notes))

    def test_cycle_answer_is_available_after_a_resume(self):
        asked, original = self.request()
        grant_x = original.grant_for(asked)
        self.save_decision("cycle", [self.prior_request(grant_x)])
        requests = grants.load_resume_requests(self.root / "decisions", "owner/repo", "522")

        resumed = self.broker(answers={grant_x.id: "cycle"}, resume_requests=requests,
                              cycle_id="cycle-522", task_id="522")
        resumed.prepare_answers("claude", "implement")
        next_resume = self.broker(cycle_id=self.store.cycle_for("owner/repo", "522"),
                                  task_id="522")

        self.assertTrue(any(entry["operation"] == grant_x.operation
                            for entry in next_resume.command_entries("claude", "implement")))

    def test_unasked_resume_id_keeps_an_actionable_preflight_note(self):
        broker = self.broker(answers={"unknown-command-id": "persistent"})

        broker.prepare_answers("claude", "implement")

        self.assertTrue(any("no matching grant is registered" in note
                            and "Check the id" in note for note in broker.notes))

    def test_resume_preflight_names_the_failed_lookup_or_scope(self):
        # #486 AC-8: an unapplied answer names why, and is never treated as applied.
        asked, original = self.request()
        grant = original.grant_for(asked)
        self.save_decision("a", [self.prior_request(grant)])

        missing = self.broker(answers={"command_missing": "cycle"}, task_id="522",
                              resume_requests=grants.load_resume_requests(
                                  self.root / "decisions", "owner/repo", "522"))
        missing.prepare_answers("claude", "review")
        self.assertTrue(any("command_missing" in note and "Failed lookup" in note
                            and "task 522" in note for note in missing.notes), missing.notes)

        # Foreign: the same id recorded for another work item never rebuilds here.
        foreign = self.broker(answers={grant.id: "cycle"}, task_id="999",
                              resume_requests=grants.load_resume_requests(
                                  self.root / "decisions", "owner/repo", "999"))
        foreign.prepare_answers("claude", "review")
        self.assertTrue(any(grant.id in note and "another repository or work item" in note
                            for note in foreign.notes), foreign.notes)
        self.assertFalse(any(entry["operation"] == grant.operation
                             for entry in foreign.command_entries("claude", "review")))

        # Stale: the recorded scope no longer matches what the runtime offers now.
        stale_record = {**self.prior_request(grant), "risks": "an older risk text"}
        self.save_decision("a", [stale_record])
        stale = self.broker(answers={grant.id: "cycle"}, task_id="522",
                            resume_requests=grants.load_resume_requests(
                                self.root / "decisions", "owner/repo", "522"))
        stale.prepare_answers("claude", "review")
        self.assertTrue(any(grant.id in note and "Failed scope" in note and "stale" in note
                            for note in stale.notes), stale.notes)
        self.assertFalse(any(entry["operation"] == grant.operation
                             for entry in stale.command_entries("claude", "review")))

    def test_repeated_resume_answer_keeps_its_scope(self):
        asked, original = self.request()
        grant = original.grant_for(asked)
        self.save_decision("a", [self.prior_request(grant)])
        requests = grants.load_resume_requests(self.root / "decisions", "owner/repo", "522")
        for _ in range(2):
            resumed = self.broker(answers={grant.id: "cycle"}, resume_requests=requests,
                                  cycle_id="cycle-522", task_id="522")
            resumed.prepare_answers("claude", "review")
            self.assertFalse(any("cannot apply" in note for note in resumed.notes), resumed.notes)
        # A repeated cycle answer stays bound to its cycle lineage, never
        # widening to the repository or global store.
        sources = {entry["repo"] for entry in self.store.list("owner/repo")
                   if entry.get("operation") == grant.operation}
        self.assertTrue(sources)
        self.assertTrue(all(source.startswith("cycle:") for source in sources), sources)
        self.assertEqual(1, len(sources))

    def test_compose_hash_drift_names_both_configuration_hashes(self):
        old_request, old_broker = self.request()
        old_grant = self.answer(old_request, old_broker)
        old_hash = old_grant.operation["compose"]["config_sha256"]
        self.write(self.clone, {"services": {"backend-test": {"image": "python:3.12"}}})

        request, broker = self.request()
        new_grant = broker.grant_for(request)
        self.assertNotEqual(old_grant.id, new_grant.id)
        new_hash = new_grant.operation["compose"]["config_sha256"]
        self.assertEqual("pending", broker.request(new_grant, "claude", role="review", blocker=request))
        prompt = broker.pending[0].question["prompt"]

        self.assertIn(old_hash, prompt)
        self.assertIn(new_hash, prompt)
        self.assertIn("Risk:", prompt)

    def test_docs_describe_resume_answer_persistence(self):
        documentation = (ROOT / "docs" / "host-permissions.md").read_text(encoding="utf-8")

        self.assertIn("answer can be persisted even when the resumed stage stops on a different", documentation)
        self.assertIn("`persistent`, `forever`, and `deny` are stored for that recorded", documentation)


class FirstConsentTests(ComposeConsentCase):
    def test_ac1_resume_grant_is_in_the_first_rereview_policy(self):
        original = self.broker()
        request, _ = self.request(policy=self.policy("rereview"), broker=original)
        grant = original.grant_for(request)
        assert grant is not None

        resumed = self.broker(answers={grant.id: "persistent"})
        # Model the operation recovered from cycle history; the user's --grant
        # answer itself is not written to the consent store before dispatch.
        resumed.operations[grant.id] = grant
        run = type("Run", (), {"role": "rereview", "dispatch_kwargs": {
            "command_policy": self.policy("rereview")}})()
        attempt = type("Attempt", (), {"target": type("Target", (), {
            "executor": "claude"})(), "denied_before": frozenset()})()
        recorder = object.__new__(cycle.CycleRecorder)
        recorder.consent = resumed

        cycle.CycleRecorder._permission_context(recorder, run, attempt)
        policy = run.dispatch_kwargs["command_policy"]
        self.assertTrue(sp.check(CHECK, policy, cwd=str(self.clone)).allowed)
        self.assertNotIn("permission_required", " ".join(resumed.notes))

    def test_ac2_resume_grant_applies_in_every_role_before_policy_creation(self):
        # #500: an approval holds in every role, so a grant answered for a later
        # stage is not set aside while an earlier role runs.
        original = self.broker()
        request, _ = self.request(policy=self.policy("rereview"), broker=original)
        grant = self.answer(request, original)

        resumed = self.broker(answers={grant.id: "persistent"})
        resumed.prepare_answers("claude", "implement")

        self.assertFalse(any("cannot apply" in note for note in resumed.notes))
        self.assertTrue(any(entry["operation"] == grant.operation
                            for entry in resumed.command_entries("claude", "implement")))

    def test_ac2_inapplicable_grant_is_reported_before_its_dispatch(self):
        original = self.broker()
        request, _ = self.request(policy=self.policy("rereview"), broker=original)
        grant = original.grant_for(request)
        assert grant is not None

        resumed = self.broker(answers={grant.id: "persistent"})
        resumed.operations[grant.id] = grant
        run = type("Run", (), {"role": "rereview", "dispatch_kwargs": {
            "command_policy": self.policy("rereview")}})()
        attempt = type("Attempt", (), {"target": type("Target", (), {
            "executor": "codex"})(), "denied_before": frozenset()})()
        recorder = object.__new__(cycle.CycleRecorder)
        recorder.consent = resumed
        output = io.StringIO()

        with patch("sys.stderr", output):
            cycle.CycleRecorder._permission_context(recorder, run, attempt)

        self.assertIn(f"{grant.id}: resume grant cannot apply; no scope for codex/linux",
                      output.getvalue())

    def test_ac1_declared_compose_check_asks_instead_of_an_unconditional_deny(self):
        decision = sp.check(CHECK, self.policy(), cwd=str(self.clone))
        self.assertFalse(decision.allowed)
        self.assertFalse(decision.needs_docker)
        self.assertIn("exact operation consent", decision.reason)
        request, broker = self.request()
        self.assertEqual("verify:" + CHECK, request["check"])
        grant = broker.grant_for(request)
        self.assertEqual("pending", broker.request(grant, "claude", role="review", blocker=request))
        question = broker.pending[0].question
        self.assertIn(CHECK[:60], question["prompt"])
        self.assertIn("stays unverified and the cycle continues", question["prompt"])
        self.assertEqual(["this cycle", "this repository", "deny"], question["options"])
        record = broker.pending[0].record()
        self.assertEqual("verify:" + CHECK, record["check"])
        self.assertEqual(64, len(record["pattern"]["compose"]["config_sha256"]))

    def test_ac2_allow_runs_only_the_matching_normalized_command(self):
        request, broker = self.request()
        self.answer(request, broker)
        self.assertTrue(self.allowed(broker=broker))
        for other in (CHECK + " --extra", CHECK.replace("backend-test", "frontend"),
                      CHECK.replace("docker-compose-local.yml", "other.yml"),
                      "docker compose -f docker-compose-local.yml run --rm -v /:/host backend-test pytest -q",
                      "docker run --rm -v /:/host alpine"):
            with self.subTest(other=other):
                (self.clone / "other.yml").write_text(json.dumps(CLEAN), encoding="utf-8")
                self.assertFalse(self.allowed(other, broker=broker))
                # AC-6: each one is its own consent question, never a veto.
                other_request, _ = self.request(other, broker=broker)
                self.assertIsNotNone(other_request)
                self.assertNotEqual(request["resource"], other_request["resource"])

    def test_ac6_shell_syntax_requests_its_own_whole_operation_consent(self):
        for command in (CHECK + "; rm -rf /", CHECK + " $(id)", CHECK + " | tee x"):
            with self.subTest(command=command):
                self.assertFalse(sp.check(command, self.policy(), cwd=str(self.clone)).allowed)
                self.assertIsNotNone(self.request(command)[0])

    def test_ac8_hook_round_trip_first_authorization_reuse_and_revocation(self):
        path = self.root / "policy.json"

        def hook(broker):
            policy = replace(self.policy(), command_permissions=broker.command_entries("claude", "review"))
            path.write_text(policy.to_json(), encoding="utf-8")
            output = io.StringIO()
            sp.hook_main([str(path)], io.StringIO(json.dumps(
                {"tool_name": "Bash", "tool_input": {"command": CHECK}, "cwd": str(self.clone)})), output)
            return output.getvalue()

        denied = hook(self.broker())
        reason = json.loads(denied)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("COMMAND_PERMISSION_OPERATION=", reason)
        stream = "\n".join(json.dumps(event) for event in [
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "x",
                "name": "Bash", "input": {"command": CHECK}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "x",
                "is_error": True, "content": reason}]}}])
        artifacts = ex.ClaudeAdapter().extra_artifacts(stream)
        broker = self.broker()
        request = cp.refused_operation(artifacts["command_refusals"], self.policy(), broker, "claude",
                                       str(self.clone))
        grant = self.answer(request, broker)
        self.assertEqual("", hook(self.broker()))            # first authorization, reused
        self.assertEqual("", hook(self.broker()))            # identical invocation: no new prompt
        self.assertTrue(self.store.revoke("owner/repo", grant, grant.scope_for("claude", "linux")))
        self.assertIn("deny", hook(self.broker()))           # revoked: asks again


class IdentityTests(ComposeConsentCase):
    def test_ac575_same_commit_reuses_review_grant_in_fresh_clones(self):
        config = {"services": {"backend-test": {
            "image": "python:3.12", "build": {"context": "SRC"},
            "volumes": [{"type": "bind", "source": "SRC/src", "target": "/app"}],
        }}}
        source = self.root / "source"
        source.mkdir()
        self.write(source, config)
        git = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org"]
        for args in (["init"], ["add", "docker-compose-local.yml"], ["commit", "-m", "fixture"]):
            subprocess.run([*git, *args], cwd=source, check=True, capture_output=True)

        def resolved(arguments, cwd, env, timeout):
            result = fake_run(arguments, cwd, env, timeout)
            project = Path(cwd).name
            data = json.loads(result.stdout)
            data.update(name=project, networks={"default": {"name": project + "_default"}},
                        volumes={"cache": {"name": project + "_cache"}})
            return subprocess.CompletedProcess(arguments, 0, json.dumps(data), "")

        with patch.object(sp, "COMPOSE_RUN", side_effect=resolved):
            clones = [self.root / name for name in ("review-one", "review-two", "review-three")]
            for clone in clones:
                subprocess.run([*git, "clone", str(source), str(clone)], check=True, capture_output=True)
            request, broker = self.request(cwd=clones[0])
            self.answer(request, broker)
            for role, clone in zip(("review", "rereview"), clones[1:]):
                policy = self.policy(role, tmpdir=self.make_tmpdir())
                current, _ = self.request(policy=policy, cwd=clone)
                self.assertEqual(request["config_sha256"], current["config_sha256"])
                self.assertTrue(self.allowed(policy=policy, cwd=clone, role=role))

    def test_ac575_service_changes_invalidate_grant(self):
        config = {"name": self.clone.name, "services": {"backend-test": {
            "image": "python:3.12", "command": ["pytest"], "privileged": False,
            "volumes": [{"type": "bind", "source": "SRC/src", "target": "/app"}],
        }}}
        self.write(self.clone, config)
        request, broker = self.request()
        self.answer(request, broker)
        for field, value in (("image", "python:3.13"), ("command", [self.clone.name]),
                             ("privileged", True), ("volumes", [
                                 {"type": "bind", "source": "SRC/other", "target": "/app"}]),
                             ("volumes", [{"type": "bind", "source": "<checkout>/src", "target": "/app"}])):
            with self.subTest(field=field):
                service = {**config["services"]["backend-test"], field: value}
                self.write(self.clone, {**config, "services": {"backend-test": service}})
                changed, _ = self.request()
                self.assertNotEqual(request["config_sha256"], changed["config_sha256"])
                self.assertFalse(self.allowed(broker=broker))

    def test_ac575_literal_markers_do_not_grant_redirects(self):
        for marker, path in (("<checkout>", "SRC"), ("<tmpdir>", self.tmpdir)):
            with self.subTest(marker=marker):
                self.write(self.clone, {"services": {"backend-test": {"command": [f"cat {marker}/x"]}}})
                request, broker = self.request()
                self.answer(request, broker)
                self.write(self.clone, {"services": {"backend-test": {"command": [f"cat <{path}/x"]}}})
                changed, _ = self.request()
                self.assertNotEqual(request["config_sha256"], changed["config_sha256"])
                self.assertFalse(self.allowed(broker=broker))

    def test_ac575_command_path_boundaries(self):
        other = self.make_clone("clone-b")
        for command in ("cd SRC; make", "cd 'SRC'", "(cd SRC)", "test SRC=value"):
            with self.subTest(command=command):
                config = {"services": {"backend-test": {"command": ["sh", "-c", command]}}}
                self.write(self.clone, config)
                request, broker = self.request()
                self.answer(request, broker)
                self.write(other, config)
                changed, _ = self.request(cwd=other)
                self.assertEqual(request["config_sha256"], changed["config_sha256"])
                self.assertTrue(self.allowed(cwd=other, broker=broker))

    def test_ac575_longer_path_names_keep_their_identity(self):
        other = self.make_clone("clone-b")
        for suffix in ("2", "_copy", ".backup", "-other"):
            with self.subTest(suffix=suffix):
                config = {"services": {"backend-test": {"command": ["cat", f"SRC{suffix}/x"]}}}
                self.write(self.clone, config)
                self.write(other, config)
                request, _ = self.request()
                changed, _ = self.request(cwd=other)
                self.assertNotEqual(request["config_sha256"], changed["config_sha256"])

    def test_ac575_only_generated_names_are_normalized(self):
        project = self.clone.name
        config = {"name": project, "services": {"backend-test": {"command": [project]}},
                  "networks": {"default": {"name": project + "_default"}},
                  "volumes": {"cache": {"name": project + "_cache", "external": True}}}
        base = ["docker", "compose", "config"]
        for options, env in ((["-p", project], {}), ([], {"COMPOSE_PROJECT_NAME": project})):
            explicit = json.loads(json.dumps(config))
            sp._normalize_compose_project(explicit, [*base[:-1], *options, "config"], env, str(self.clone))
            self.assertEqual(config, explicit)
        sp._normalize_compose_project(config, base, {}, str(self.clone))
        self.assertEqual("<project>_default", config["networks"]["default"]["name"])
        self.assertEqual(project + "_cache", config["volumes"]["cache"]["name"])
        self.assertEqual([project], config["services"]["backend-test"]["command"])

    def test_ac3_choice_persists_across_cycles_and_is_repository_scoped(self):
        request, broker = self.request(broker=self.broker(cycle_id="one", task_id="398"))
        self.answer(request, broker)
        self.assertTrue(self.allowed(broker=self.broker(cycle_id="two", task_id="399")))
        self.assertFalse(self.allowed(broker=self.broker(repo="owner/other")))
        listed = self.store.list("owner/repo")
        self.assertEqual(["GRANTED"], [entry["status"] for entry in listed])

    def test_ac15_review_and_rereview_share_one_repository_relative_identity(self):
        request, broker = self.request()
        self.answer(request, broker)
        other_clone = self.make_clone("clone-b")
        rereview = self.policy("rereview", tmpdir=self.make_tmpdir())
        self.assertTrue(self.allowed(policy=rereview, cwd=other_clone, role="rereview"))
        op = sp.operation("Bash", {"command": CHECK}, rereview, str(other_clone))
        self.assertEqual("review", op["role"])
        self.assertEqual(".", op["pattern"]["cwd"])

    def test_ac15_clone_path_and_tmpdir_values_normalize_but_prefixes_stay(self):
        def op(clone, tmpdir, command):
            return sp.operation("Bash", {"command": command}, self.policy(tmpdir=tmpdir), str(clone))
        clone_b, tmp_b = self.make_clone("clone-b"), self.make_tmpdir()
        for template in ("docker compose -f {clone}/docker-compose-local.yml run --rm backend-test",
                         "docker compose --file={clone}/docker-compose-local.yml run --rm backend-test",
                         "DOCKER_CONFIG={tmp}/docker docker compose -f docker-compose-local.yml run backend-test"):
            with self.subTest(template=template):
                first = op(self.clone, self.tmpdir, template.format(clone=posix(self.clone),
                                                                    tmp=posix(self.tmpdir)))
                second = op(clone_b, tmp_b, template.format(clone=posix(clone_b), tmp=posix(tmp_b)))
                self.assertEqual(grants.identifier(first), grants.identifier(second))
        base = op(self.clone, self.tmpdir, CHECK)
        for prefix in ("DOCKER_HOST=tcp://evil:2375", "COMPOSE_FILE=other.yml", "LD_PRELOAD=/x.so"):
            with self.subTest(prefix=prefix):
                self.assertNotEqual(base, op(self.clone, self.tmpdir, f"{prefix} {CHECK}"))
        # A pnpm check with a per-dispatch DOCKER_CONFIG (#439) matches across dispatches.
        pnpm = "DOCKER_CONFIG={tmp}/docker pnpm run test:unit"
        self.assertEqual(op(self.clone, self.tmpdir, pnpm.format(tmp=posix(self.tmpdir))),
                         op(clone_b, tmp_b, pnpm.format(tmp=posix(tmp_b))))

    def test_ac9_ac11_a_changed_effective_configuration_asks_again(self):
        request, broker = self.request()
        self.answer(request, broker)
        digest = request["config_sha256"]
        changes = {
            "mount": {"services": {"backend-test": {"image": "python:3.12", "volumes": [
                {"type": "bind", "source": "/etc", "target": "/host-etc"}]}}},
            "privileged": {"services": {"backend-test": {"image": "python:3.12", "privileged": True}}},
            "namespace": {"services": {"backend-test": {"image": "python:3.12", "pid": "host"}}},
            "socket": {"services": {"backend-test": {"image": "python:3.12", "volumes": [
                {"type": "bind", "source": "/var/run/docker.sock", "target": "/var/run/docker.sock"}]}}},
        }
        expected = {"mount": "from outside the checkout", "privileged": "runs privileged",
                    "namespace": "host pid namespace", "socket": "mounts the Docker socket"}
        for name, config in changes.items():
            with self.subTest(change=name):
                self.write(self.clone, config)
                # Modified between validation (consent) and execution: refused, asked again.
                self.assertFalse(self.allowed(broker=broker))
                changed, _ = self.request(broker=broker)
                self.assertNotEqual(digest, changed["config_sha256"])
                self.assertTrue(any(expected[name] in warning for warning in changed["warnings"]))
                grant = broker.grant_for(changed)
                broker.request(grant, "claude", role="review", blocker=changed)
                self.assertIn("WARNING:", broker.pending[-1].question["prompt"])
        self.write(self.clone, CLEAN)
        self.assertTrue(self.allowed(broker=broker))

    def test_ac11_variables_and_profiles_are_part_of_the_identity(self):
        request, broker = self.request()
        self.answer(request, broker)
        with patch.dict(os.environ, {"APP_ENV": "production"}):
            self.assertFalse(self.allowed(broker=broker))
        profiled = CHECK.replace("compose -f", "compose --profile debug -f")
        self.assertFalse(self.allowed(profiled, broker=broker))
        self.assertTrue(self.allowed(broker=broker))

    def test_ac12_after_consent_nothing_refuses_disclosed_host_access(self):
        self.write(self.clone, {"services": {"backend-test": {"image": "x", "privileged": True,
                                                              "network_mode": "host"}}})
        request, broker = self.request()
        self.assertEqual(["service backend-test runs privileged",
                          "service backend-test uses the host network namespace"], request["warnings"])
        self.answer(request, broker)
        self.assertTrue(self.allowed(broker=broker))

    def test_unresolvable_configuration_is_a_real_limit_not_a_consent(self):
        (self.clone / "docker-compose-local.yml").unlink()
        self.assertFalse(sp.check(CHECK, self.policy(), cwd=str(self.clone)).allowed)
        self.assertIsNone(self.request()[0])


class AllRolesConsentTests(ComposeConsentCase):
    """An approval holds in every stage role (#500)."""

    ROLES = ("implement", "resolve", "review", "rereview", "verify")

    def given(self, role, answer="persistent", command=CHECK):
        request, broker = self.request(command, self.policy(role))
        grant = self.answer(request, broker, answer)
        return grant, broker

    def test_an_answer_given_in_one_role_lets_every_other_role_run_the_command(self):
        for given in ("review", "resolve", "implement"):
            with self.subTest(given=given):
                self.store = grants.ConsentStore(self.root / f"consents-{given}.json")
                _, broker = self.given(given)
                for role in self.ROLES:
                    self.assertTrue(self.allowed(policy=self.policy(role), broker=broker, role=role),
                                    f"{given} -> {role}")

    def test_the_answer_for_this_cycle_holds_in_every_role_too(self):
        _, broker = self.given("review", "cycle")
        for role in self.ROLES:
            self.assertTrue(self.allowed(policy=self.policy(role), broker=broker, role=role), role)

    def test_a_denial_in_one_role_keeps_the_check_denied_in_the_others(self):
        _, broker = self.given("resolve", "deny")
        for role in self.ROLES:
            policy = replace(self.policy(role), command_permissions=broker.command_entries("claude", role))
            decision = sp.check(CHECK, policy, cwd=str(self.clone))
            self.assertFalse(decision.allowed, role)
            self.assertEqual("user_denial", decision.rule, role)

    def test_another_command_or_configuration_still_asks_in_every_role(self):
        _, broker = self.given("review")
        other = CHECK + " --extra"
        changed = self.make_clone("clone-changed", {**CLEAN, "services": {"backend-test": {
            "image": "python:3.12", "privileged": True}}})
        for role in self.ROLES:
            policy = self.policy(role)
            self.assertFalse(self.allowed(other, policy, broker, role=role), role)
            self.assertFalse(self.allowed(CHECK, policy, broker, cwd=changed, role=role), role)

    def test_a_global_answer_never_reaches_a_reviewer_but_reaches_the_writers(self):
        self.given("resolve", "forever")
        fresh = self.broker()
        for role in ("implement", "resolve", "verify"):
            self.assertTrue(self.allowed(policy=self.policy(role), broker=fresh, role=role), role)
        for role in ("review", "rereview"):
            self.assertFalse(self.allowed(policy=self.policy(role), broker=fresh, role=role), role)

    def test_a_resume_forever_answer_never_reaches_a_reviewer_that_runs_first(self):
        original = self.broker()
        request, _ = self.request(CHECK, self.policy("resolve"), original)
        grant = original.grant_for(request)
        scope = grant.scope_for("claude", "linux")

        resumed = self.broker(answers={grant.id: "forever"})
        resumed.operations[grant.id] = grant
        resumed.asked = {grant.fingerprint(scope)}
        for role in ("review", "rereview"):
            self.assertEqual((), resumed.command_entries("claude", role), role)
        self.assertTrue(any("does not reach this reviewer" in note for note in resumed.notes))
        # The answer is still kept for the writers, in this run and the next.
        self.assertEqual(1, len(resumed.command_entries("claude", "implement")))
        for role in ("implement", "resolve", "verify"):
            self.assertTrue(self.allowed(policy=self.policy(role), broker=self.broker(), role=role), role)
        self.assertFalse(self.allowed(policy=self.policy("review"), broker=self.broker(), role="review"))

    def test_a_decision_stored_before_the_change_with_any_role_still_matches(self):
        request, broker = self.request(CHECK, self.policy("resolve"))
        self.answer(request, broker)
        for role in self.ROLES:
            self.assertTrue(self.allowed(policy=self.policy(role), broker=self.broker(), role=role), role)

    def test_a_pattern_grant_applies_in_every_role(self):
        pattern = grants.make_pattern_grant(
            r"docker compose -f docker-compose-local\.yml run --rm backend-test pytest .*", "review",
            "claude", "linux", proposer="agent", justification="declared check",
            positive=[CHECK + " -x"], negative=["docker compose run --rm other pytest"])
        broker = self.broker()
        broker.apply_answer(pattern, pattern.scope_for("claude", "linux"), "persistent")
        command = CHECK + " -x"
        for role in self.ROLES:
            self.assertTrue(self.allowed(command, self.policy(role), broker, role=role), role)

    def sibling(self, grant, role):
        """The same operation decided under another role, as an older store keeps it."""
        return grants.make_grant({**grant.operation, "role": role}, "claude", "linux")

    def legacy_store(self, first, second):
        """Write two opposite decisions of one operation, bypassing supersession."""
        entries = {}
        for grant, decision in (first, second):
            scope = grant.scope_for("claude", "linux")
            entries.setdefault(grant.id, {})[grant.fingerprint(scope)] = {
                "decision": decision, "fingerprint": grant.fingerprint(scope),
                "executor": "claude", "platform": "linux", "decided_at": "2026-01-01T00:00:00+00:00",
                "operation": grant.operation,
                "user_approval": {"decision": decision, "source": "consent answer"},
                "executed_commands": []}
        payload = self.store._read()
        payload["repos"]["owner/repo"] = entries
        self.store._write(payload)

    def test_a_denial_beats_an_older_allow_of_another_role_in_either_order(self):
        grant, _ = self.given("resolve")
        review = self.sibling(grant, "review")
        for order in (((grant, "allow"), (review, "deny")), ((review, "deny"), (grant, "allow"))):
            with self.subTest(order=[decision for _, decision in order]):
                self.store = grants.ConsentStore(self.root / f"legacy-{order[0][1]}.json")
                self.legacy_store(*order)
                for role in self.ROLES:
                    policy = replace(self.policy(role),
                                     command_permissions=self.broker().command_entries("claude", role))
                    decision = sp.check(CHECK, policy, cwd=str(self.clone))
                    self.assertFalse(decision.allowed, role)
                    self.assertEqual("user_denial", decision.rule, role)

    def test_matching_does_not_depend_on_the_order_of_the_entries(self):
        grant, broker = self.given("resolve")
        operation = grant.operation
        for decisions in (("allow", "deny"), ("deny", "allow")):
            entries = tuple({"operation": {**operation, "role": role}, "decision": decision}
                            for role, decision in zip(("resolve", "review"), decisions))
            policy = replace(self.policy("review"), command_permissions=entries)
            self.assertFalse(sp.check(CHECK, policy, cwd=str(self.clone)).allowed, decisions)

    def test_the_later_decision_replaces_an_opposite_one_of_another_role(self):
        for first, second in (("persistent", "deny"), ("deny", "persistent")):
            with self.subTest(first=first, second=second):
                self.store = grants.ConsentStore(self.root / f"later-{first}.json")
                grant, broker = self.given("resolve", first)
                other = self.sibling(grant, "review")
                broker.apply_answer(other, other.scope_for("claude", "linux"), second)
                expect = second != "deny"
                for role in self.ROLES:
                    self.assertEqual(expect, self.allowed(policy=self.policy(role),
                                                          broker=self.broker(), role=role), role)
                reasons = [item.get("reason") for item in self.store._read().get("revocations", [])]
                self.assertTrue(any("superseded by a later" in str(reason) for reason in reasons))

    def every_role_allows(self, broker, expected, label):
        for role in self.ROLES:
            self.assertEqual(expected, self.allowed(policy=self.policy(role), broker=broker, role=role),
                             f"{label}: {role}")

    def test_a_cycle_approval_beats_a_repository_denial_stored_under_another_role(self):
        # The same-role path already does this: the cycle decision is read first.
        grant, _ = self.given("resolve", "deny")
        other = self.sibling(grant, "review")
        scope = other.scope_for("claude", "linux")
        for resume in (False, True):
            with self.subTest(resume=resume):
                broker = self.broker(cycle_id="c1", task_id="t1",
                                     **({"answers": {other.id: "cycle"}} if resume else {}))
                if resume:
                    broker.operations[other.id] = other
                    broker.asked = {other.fingerprint(scope)}
                    broker.prepare_answers("claude", "review")
                else:
                    broker.apply_answer(other, scope, "cycle")
                self.every_role_allows(broker, True, "this cycle")
                # The repository denial stays for the next cycle.
                self.every_role_allows(self.broker(cycle_id="c2", task_id="t1"), False, "next cycle")
                self.every_role_allows(self.broker(), False, "no cycle")

    def test_a_later_answer_replaces_a_run_only_decision_of_another_role(self):
        grant, broker = self.given("resolve", "deny")
        other = self.sibling(grant, "review")
        scope, first = other.scope_for("claude", "linux"), grant.scope_for("claude", "linux")
        for earlier, later, expected in (("deny", "persistent", True), ("persistent", "deny", False)):
            with self.subTest(earlier=earlier, later=later):
                self.store = grants.ConsentStore(self.root / f"run-only-{earlier}.json")
                broker = self.broker()
                broker.operations[grant.id] = grant
                broker.apply_answer(grant, first, earlier, persist=False)
                broker.apply_answer(other, scope, later)
                self.every_role_allows(broker, expected, f"{earlier} then {later}")
                self.every_role_allows(self.broker(), expected, f"{earlier} then {later}, fresh")

    def test_a_denial_removes_a_cycle_approval_of_another_role(self):
        grant, _ = self.given("resolve", "cycle")
        broker = self.broker(cycle_id="c1", task_id="t1")
        first = grant.scope_for("claude", "linux")
        broker.apply_answer(grant, first, "cycle")
        other = self.sibling(grant, "review")
        broker.apply_answer(other, other.scope_for("claude", "linux"), "deny")
        self.every_role_allows(broker, False, "same broker")
        self.every_role_allows(self.broker(cycle_id="c1", task_id="t1"), False, "fresh broker")

    def test_revoking_the_grant_removes_it_for_every_role(self):
        grant, broker = self.given("review")
        broker.store.revoke(broker.repo_id, grant, grant.scope_for("claude", "linux"))
        for role in self.ROLES:
            self.assertFalse(self.allowed(policy=self.policy(role), broker=self.broker(), role=role), role)

    def test_revoking_removes_an_entry_stored_under_another_role_too(self):
        first, broker = self.given("review")
        # An entry written before this change, when each role kept its own.
        second = grants.make_grant({**first.operation, "role": "resolve"}, "claude", "linux")
        self.assertNotEqual(first.id, second.id)
        broker.apply_answer(second, second.scope_for("claude", "linux"), "persistent")
        broker.store.revoke(broker.repo_id, first, first.scope_for("claude", "linux"))
        for role in self.ROLES:
            self.assertFalse(self.allowed(policy=self.policy(role), broker=self.broker(), role=role), role)

    def test_the_question_says_the_answer_holds_for_every_role(self):
        request, broker = self.request(CHECK, self.policy("resolve"))
        grant = broker.grant_for(request)
        prompt = grants.question(grant, grant.scope_for("claude", "linux"), role="resolve")["prompt"]
        self.assertIn("every stage role", prompt)


class UnresolvedConfigurationTests(ComposeConsentCase):
    """A declared check whose Compose configuration cannot be resolved (#493)."""

    def hook_denial(self, policy=None):
        path = self.root / "policy.json"
        path.write_text((policy or self.policy()).to_json(), encoding="utf-8")
        output = io.StringIO()
        sp.hook_main([str(path)], io.StringIO(json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": CHECK}, "cwd": str(self.clone)})), output)
        return json.loads(output.getvalue())["hookSpecificOutput"]["permissionDecisionReason"]

    def test_a_missing_compose_file_is_named_and_is_not_a_consent_question(self):
        (self.clone / "docker-compose-local.yml").unlink()
        decision = sp.check(CHECK, self.policy(), cwd=str(self.clone))
        self.assertFalse(decision.allowed)
        self.assertEqual("compose_unresolved", decision.rule)
        self.assertIn("could not be resolved", decision.reason)
        self.assertIn("no such file", decision.reason)
        self.assertNotIn("outside the table", decision.reason)
        self.assertNotIn("exact operation consent", decision.reason)
        self.assertIsNone(self.request()[0])

    def test_a_missing_env_file_names_the_file_without_the_checkout_path(self):
        self.compose.side_effect = lambda arguments, cwd, env, timeout: subprocess.CompletedProcess(
            arguments, 1, "", 'time="x" level=warning msg="The \\"A\\" variable is not set."\n'
            f"env file {cwd}/.env not found: stat {cwd}/.env: no such file or directory")
        reason = sp.check(CHECK, self.policy(), cwd=str(self.clone)).reason
        self.assertIn(".env not found", reason)
        self.assertNotIn("variable is not set", reason)
        self.assertNotIn(str(self.clone), reason)

    def test_the_resolver_reason_never_carries_an_interpolated_secret(self):
        secret = "s3cr3t-token-value"
        self.compose.side_effect = lambda arguments, cwd, env, timeout: subprocess.CompletedProcess(
            arguments, 1, "", f"invalid volume {secret}")
        with patch.dict(os.environ, {"REGISTRY_TOKEN": secret}):
            reason = sp.check(CHECK, self.policy(), cwd=str(self.clone)).reason
        self.assertNotIn(secret, reason)

    def test_the_hook_denial_names_the_cause_and_tells_the_stage_not_to_retry_variants(self):
        (self.clone / "docker-compose-local.yml").unlink()
        reason = self.hook_denial()
        self.assertIn("could not be resolved", reason)
        self.assertIn("COMMAND_PERMISSION_RULE=\"compose_unresolved\"", reason)
        self.assertIn("not_verified", reason)
        self.assertNotIn("exact operation consent", reason)

    def test_a_resolvable_command_keeps_the_consent_question(self):
        decision = sp.check(CHECK, self.policy(), cwd=str(self.clone))
        self.assertEqual("command_table", decision.rule)
        self.assertIn("exact operation consent", decision.reason)
        self.assertIsNotNone(self.request()[0])

    def test_the_refusal_is_classified_unverifiable_and_never_blocks_a_stage(self):
        (self.clone / "docker-compose-local.yml").unlink()
        records = cp.denial_records([CHECK], self.policy(), "claude", str(self.clone))
        self.assertEqual("compose_unresolved", records[0]["rule"])
        cp.classify_denials(records, {}, mandatory=lambda command: True)
        self.assertEqual(cp.UNVERIFIABLE_CHECK, records[0]["class"])
        self.assertIn(cp.UNVERIFIABLE_CHECK, cp.RECONCILABLE_DENIALS)
        self.assertIn("unverified", records[0]["why"])

    def test_a_reconciled_blocked_stage_keeps_the_check_unverified(self):
        (self.clone / "docker-compose-local.yml").unlink()
        records = cp.denial_records([CHECK], self.policy("resolve"), "claude", str(self.clone))
        cp.classify_denials(records, {}, mandatory=lambda command: True)
        payload = {"status": "BLOCKED", "completed_status": "RESOLVED", "head_sha": "a" * 40,
                   "tests": {"ran": True, "checks": [{"command": CHECK, "required": True,
                                                       "result": "not_verified"}]}}
        cp._reconcile_blocked(payload, "resolve", frozenset({"RESOLVED"}), records, None)
        self.assertNotIn("denial:", payload["reconciliation"]["reason"])


class SocketAndContinuationTests(ComposeConsentCase):
    def test_ac5_socket_permission_is_separate_and_asked_first(self):
        ungranted = self.policy(docker=False)
        decision = sp.check(CHECK, ungranted, cwd=str(self.clone))
        self.assertTrue(decision.needs_docker)
        self.assertIsNone(self.request(policy=ungranted)[0])
        # Count only: the call record would print the whole environment.
        self.assertEqual(0, self.compose.call_count)
        request, broker = self.request()
        self.answer(request, broker)
        # Command consent never stands in for the socket.
        self.assertFalse(self.allowed(policy=ungranted, broker=broker))
        self.assertTrue(sp.check(CHECK, replace(ungranted, command_permissions=broker.command_entries(
            "claude", "review")), cwd=str(self.clone)).needs_docker)

    def test_ac4_ac10_deny_is_unverified_not_human_intervention(self):
        request, broker = self.request()
        self.answer(request, broker, "deny")
        policy = replace(self.policy(), command_permissions=broker.command_entries("claude", "review"))
        self.assertIn("denied", sp.check(CHECK, policy, cwd=str(self.clone)).reason)
        spoken = ("ORCHESTRATION_RESULT\n" + json.dumps({
            "status": "REVIEW_PASSED_AWAITING_CI", "tests": {"version": 2, "checks": [
                {"id": "verify-compose", "command": CHECK, "result": "pass"}]}})
                  + "\nEND_ORCHESTRATION_RESULT")
        result, essential = cp.reconcile_result(spoken, request, "deny", "review")
        payload = json.loads(result.split("ORCHESTRATION_RESULT\n", 1)[1].split("\nEND_", 1)[0])
        self.assertFalse(essential)
        self.assertEqual("REVIEW_PASSED_AWAITING_CI", payload["status"])
        self.assertNotIn("stop_reason", payload)
        self.assertEqual("unverified", payload["tests"]["checks"][0]["result"])
        outcome = payload["permission_outcomes"][0]
        self.assertEqual(("verify:" + CHECK, request["config_sha256"]),
                         (outcome["check"], outcome["config_sha256"]))
        # Even a stage that called itself BLOCKED over a declined check is not essential.
        blocked = spoken.replace("REVIEW_PASSED_AWAITING_CI", "BLOCKED")
        self.assertFalse(cp.reconcile_result(blocked, request, "deny", "review")[1])

    def test_ac4_a_classified_mandatory_check_denial_stays_not_essential_in_resolve(self):
        # #364 classifies a refused configured check as essential_permission;
        # a declined configured check still never stops the stage (#398).
        request, _ = self.request()
        own = {"command": CHECK, "stage": "resolve", "reason": "denied", "rule": "command_permission",
               "operation": "command_x", "class": cp.ESSENTIAL_PERMISSION, "why": "mandatory check"}
        other = {**own, "command": "stat /opt", "operation": "command_y",
                 "class": cp.AUXILIARY_DENIAL, "why": "inspects"}
        spoken = ("ORCHESTRATION_RESULT\n" + json.dumps({
            "status": "RESOLVED", "tests": {"version": 2, "checks": [
                {"id": "verify-compose", "command": CHECK, "result": "pass"}]}})
                  + "\nEND_ORCHESTRATION_RESULT")
        result, essential = cp.reconcile_result(spoken, request, "deny", "resolve",
                                                denials=[own, other], publication=None)
        payload = json.loads(result.split("ORCHESTRATION_RESULT\n", 1)[1].split("\nEND_", 1)[0])
        self.assertFalse(essential)
        self.assertEqual("RESOLVED", payload["status"])
        self.assertNotIn("stop_reason", payload)
        self.assertEqual("unverified", payload["tests"]["checks"][0]["result"])
        outcome = payload["permission_outcomes"][0]
        self.assertEqual(("verify:" + CHECK, cp.ESSENTIAL_PERMISSION), (outcome["check"], outcome["class"]))
        # A BLOCKED resolve is reconciled without counting the declined check
        # as a serious denial; the other conditions still decide (no publication here).
        blocked = spoken.replace('"RESOLVED"', '"BLOCKED", "completed_status": "RESOLVED"')
        result, essential = cp.reconcile_result(blocked, request, "deny", "resolve",
                                                denials=[own, other], publication=None)
        payload = json.loads(result.split("ORCHESTRATION_RESULT\n", 1)[1].split("\nEND_", 1)[0])
        self.assertFalse(essential)
        self.assertNotIn("stop_reason", payload)
        self.assertEqual(["stat /opt"], [item["command"] for item in payload["reconciliation"]["denials"]])
        self.assertNotIn("essential_permission denial", payload["reconciliation"]["reason"])
        # Whichever refusal is reconciled first decides: the auxiliary one, here.
        auxiliary = {"kind": "command_permission", "resource": "command_y", "command": "stat /opt",
                     "error": "inspects", "attempted": [], "requires_human": False}
        result, essential = cp.reconcile_result(blocked, auxiliary, None, "resolve",
                                                denials=[other, own], publication=None,
                                                configured_checks=(CHECK,))
        payload = json.loads(result.split("ORCHESTRATION_RESULT\n", 1)[1].split("\nEND_", 1)[0])
        self.assertEqual(["stat /opt"], [item["command"] for item in payload["reconciliation"]["denials"]])
        self.assertNotIn("essential_permission denial", payload["reconciliation"]["reason"])
        result, essential = cp.reconcile_result(result, request, "deny", "resolve",
                                                denials=[other, own], publication=None,
                                                configured_checks=(CHECK,))
        self.assertFalse(essential)
        self.assertNotIn("HUMAN_INTERVENTION", result)

    def test_ac3_remembered_deny_and_its_denial_context(self):
        request, broker = self.request()
        grant = self.answer(request, broker, "deny")
        later = self.broker(cycle_id="later", task_id="400")
        later.granted("claude")
        self.assertIn(grant.id, later.denied_ids)
        context = grants.denial_context(later.registry[grant.id])
        self.assertIn("not essential", context)
        self.assertIn("record it unverified", context)

    def test_ac7_resume_reloads_cycle_answers_only_for_the_same_work_item(self):
        request, broker = self.request(broker=self.broker(cycle_id="one", task_id="398"))
        self.answer(request, broker, "cycle")
        self.assertTrue(self.allowed(broker=self.broker(cycle_id="one", task_id="398")))
        self.assertFalse(self.allowed(broker=self.broker(cycle_id="two", task_id="401")))

    def test_ac7_partial_consent_covers_only_the_answered_check(self):
        second = "docker compose -f docker-compose-local.yml run --rm backend-test pytest -q tests/api"
        policy = self.policy(verify_prefixes=(CHECK, second))
        first, broker = self.request(policy=policy)
        self.answer(first, broker)
        self.assertTrue(self.allowed(policy=policy, broker=broker))
        self.assertFalse(self.allowed(second, policy=policy, broker=broker))

    def test_legacy_rereview_decision_still_matches(self):
        op = sp.operation("Bash", {"command": CHECK}, self.policy(), str(self.clone))
        legacy = {**op, "role": "rereview"}
        policy = replace(self.policy("rereview"), command_permissions=(
            {"operation": legacy, "decision": "allow"},))
        self.assertTrue(sp.check(CHECK, policy, cwd=str(self.clone)).allowed)


class IndirectAndGuardTests(ComposeConsentCase):
    def test_ac13_indirect_docker_is_stated_in_the_consent_text(self):
        policy = self.policy("implement", verify_prefixes=("pnpm run test:unit",))
        command = "DOCKER_CONFIG=$TMPDIR/docker pnpm run test:unit"
        self.assertFalse(sp.check(command, policy, cwd=str(self.clone)).allowed)
        request, broker = self.request(command, policy=policy)
        grant = broker.grant_for(request)
        scope = grant.scope_for("claude", "linux")
        self.assertIn("reach Docker without a per-operation check", scope.risks)
        self.assertEqual("verify:pnpm run test:unit", request["check"])
        broker.apply_answer(grant, scope, "persistent")
        allowed = replace(policy, command_permissions=broker.command_entries("claude", "implement"))
        self.assertTrue(sp.check(command, allowed, cwd=str(self.clone)).allowed)

    def test_the_host_side_resolver_never_runs_what_the_command_chooses(self):
        # SEC-1: the hook resolves outside the sandbox and before consent.
        clone = posix(self.clone)
        command = (f"PATH={clone}/bin LD_PRELOAD={clone}/x.so DOCKER_CONFIG={clone}/d "
                   f"APP_ENV=staging {clone}/bin/docker compose -f docker-compose-local.yml run backend-test")
        sp.operation("Bash", {"command": command}, self.policy(), str(self.clone))
        arguments, _cwd, env, _timeout = self.compose.call_args.args
        self.assertEqual("docker", arguments[0])
        self.assertEqual(os.environ.get("PATH"), env.get("PATH"))
        self.assertEqual((os.environ.get("LD_PRELOAD"), os.environ.get("DOCKER_CONFIG")),
                         (env.get("LD_PRELOAD"), env.get("DOCKER_CONFIG")))
        self.assertEqual(("staging", "false"), (env["APP_ENV"], env["COMPOSE_EXPERIMENTAL_GIT_REMOTE"]))

    def test_interpolated_secrets_never_reach_the_warnings(self):
        # SEC-2: Compose interpolates the host environment into mount sources.
        self.write(self.clone, {"services": {"backend-test": {"image": "x", "volumes": [
            {"type": "bind", "source": "/srv/s3cr3t-token-value", "target": "/t"}]}}})
        with patch.dict(os.environ, {"SOME_TOKEN": "s3cr3t-token-value"}):
            request, _ = self.request()
        self.assertEqual(["service backend-test mounts /srv/<env:SOME_TOKEN> from outside the checkout"],
                         request["warnings"])

    def test_environment_prefixes_never_hide_git_guards(self):
        policy = self.policy("implement", base_branch="main")
        for command in ("FOO=1 git push --force origin topic", "FOO=1 gh pr merge 1"):
            with self.subTest(command=command):
                self.assertTrue(sp.protected_reason("Bash", {"command": command}, policy, str(self.clone))
                                or sp.sensitive_operation("Bash", {"command": command}, policy,
                                                          str(self.clone), resolve=False))
        for command in ("GIT_DIR=/tmp/x git status", "GH_HOST=evil.example gh pr view 1",
                        "HOME=/tmp/fake git status", "GITHUB_TOKEN=x gh pr view 1"):
            with self.subTest(converted=command):
                self.assertIsNone(sp.protected_reason("Bash", {"command": command}, policy, str(self.clone)))
                self.assertTrue(sp.operation("Bash", {"command": command}, policy, str(self.clone))["guard_consent"])


class HookBudgetTests(ComposeConsentCase):
    """REV-001: a slow resolution refuses; the hook never times out undecided."""

    def test_the_hook_blocks_the_call_when_it_fails_or_times_out(self):
        [entry] = sp.hook_settings("hook")["hooks"]["PreToolUse"]
        hook = entry["hooks"][0]
        self.assertEqual("block", hook["onFailure"])
        self.assertLess(sp.COMPOSE_RESOLUTION_BUDGET_SECONDS, hook["timeout"])

    def test_an_exceeded_budget_is_an_explicit_deny(self):
        request, broker = self.request()
        self.answer(request, broker)
        self.compose.side_effect = subprocess.TimeoutExpired(["docker"], 1)
        decision = sp.check(CHECK, replace(self.policy(), command_permissions=broker.command_entries(
            "claude", "review")), cwd=str(self.clone))
        self.assertFalse(decision.allowed)
        path = self.root / "policy.json"
        path.write_text(replace(self.policy(), command_permissions=broker.command_entries(
            "claude", "review")).to_json(), encoding="utf-8")
        output = io.StringIO()
        sp.hook_main([str(path)], io.StringIO(json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": CHECK}, "cwd": str(self.clone)})), output)
        reason = json.loads(output.getvalue())["hookSpecificOutput"]
        self.assertEqual("deny", reason["permissionDecision"])

    def test_attempts_share_one_budget_and_one_hook_resolves_once(self):
        timeouts = []

        def first_fails(arguments, cwd, env, timeout):
            timeouts.append(timeout)
            if "--format" in arguments:
                return subprocess.CompletedProcess(arguments, 1, "", "unknown flag")
            return fake_run([*arguments, "--format", "json"], cwd, env, timeout)

        self.compose.side_effect = first_fails
        request, broker = self.request()
        self.assertIsNotNone(request)
        self.assertEqual(2, len(timeouts))
        self.assertLessEqual(timeouts[1], timeouts[0])
        self.assertLessEqual(timeouts[0], sp.COMPOSE_RESOLUTION_BUDGET_SECONDS)
        # One hook invocation identifies the command several times, resolves it once.
        self.answer(request, broker, "deny")
        timeouts.clear()
        path = self.root / "policy.json"
        path.write_text(replace(self.policy(), command_permissions=broker.command_entries(
            "claude", "review")).to_json(), encoding="utf-8")
        sp.hook_main([str(path)], io.StringIO(json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": CHECK}, "cwd": str(self.clone)})), io.StringIO())
        self.assertEqual(2, len(timeouts))
        self.assertIsNone(sp._RESOLUTIONS)

    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_a_stalled_resolver_is_killed_with_its_children(self):
        sleeper = [sys.executable, "-c",
                   "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', "
                   "'import time; time.sleep(30)']); time.sleep(30)"]
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            sp._run_bounded(sleeper, None, dict(os.environ), 0.5)
        self.assertLess(time.monotonic() - started, 10)


class SocketFirstTests(ComposeConsentCase):
    def test_rev003_no_host_resolution_without_the_socket_even_with_stored_consents(self):
        request, broker = self.request()
        self.answer(request, broker)
        self.compose.reset_mock()
        ungranted = replace(self.policy(docker=False),
                            command_permissions=broker.command_entries("claude", "review"))
        self.assertTrue(sp.check(CHECK, ungranted, cwd=str(self.clone)).needs_docker)
        evil = "docker compose -f evil.yml run x"
        self.assertTrue(sp.check(evil, ungranted, cwd=str(self.clone)).needs_docker)
        self.assertEqual(0, self.compose.call_count)

    def test_rev005_path_and_loader_prefixes_never_hide_git_guards(self):
        policy = self.policy("implement", base_branch="main")
        for command in ("PATH=/tmp/bin git status", "LD_PRELOAD=/tmp/x.so git status",
                        "DYLD_INSERT_LIBRARIES=/tmp/x.dylib gh pr view 1"):
            with self.subTest(command=command):
                self.assertIsNone(sp.protected_reason("Bash", {"command": command}, policy, str(self.clone)))
                self.assertTrue(sp.operation("Bash", {"command": command}, policy, str(self.clone))["guard_consent"])
        self.assertIsNone(sp.protected_reason("Bash", {"command": "FOO=1 git status"}, policy,
                                              str(self.clone)))

    def test_program_hiding_prefixes_are_a_real_limit_not_a_consent(self):
        policy = self.policy("implement", base_branch="main")
        for command in ("GIT_DIR+=/x git push --force origin main", "A+=1 " + CHECK,
                        "GIT_DIR=/x rtk git push --force origin main", "rtk rtk git push --force origin main"):
            with self.subTest(command=command):
                self.assertTrue(sp.protected_reason("Bash", {"command": command}, policy, str(self.clone))
                                or sp.sensitive_operation("Bash", {"command": command}, policy,
                                                          str(self.clone), resolve=False))
                self.assertFalse(sp.check(command, self.policy(), cwd=str(self.clone)).allowed)
        for command in ("GIT_DIR+=/x git push --force origin main", "A+=1 " + CHECK):
            with self.subTest(question=command):
                self.assertIsNone(self.request(command)[0])
        self.assertIsNotNone(self.request("GIT_DIR=/x rtk git status")[0])


class StoredDenialTests(ComposeConsentCase):
    def test_a_denied_check_the_agent_skipped_is_still_declined(self):
        request, broker = self.request()
        self.answer(request, broker, "deny")
        policy = replace(self.policy(), command_permissions=broker.command_entries("claude", "review"))
        spoken = 'ORCHESTRATION_RESULT\n{"status": "APPROVED"}\nEND_ORCHESTRATION_RESULT'
        added = cp.add_stored_denials(spoken, policy, "claude", "linux", str(self.clone))
        [outcome] = cp._result_block(added)[2]["permission_outcomes"]
        self.assertEqual(("deny", "verify:" + CHECK, request["config_sha256"]),
                         (outcome["answer"], outcome["check"], outcome["config_sha256"]))
        # Not twice when the refusal was already reconciled, and nothing for an allow.
        self.assertEqual(added, cp.add_stored_denials(added, policy, "claude", "linux", str(self.clone)))
        allowed, allow_broker = self.request(broker=self.broker(repo="owner/allowed"))
        self.answer(allowed, allow_broker)
        allow_policy = replace(self.policy(), command_permissions=allow_broker.command_entries(
            "claude", "review"))
        self.assertEqual(spoken, cp.add_stored_denials(spoken, allow_policy, "claude", "linux",
                                                       str(self.clone)))

    def test_a_check_whose_identity_cannot_be_read_is_not_declined(self):
        request, broker = self.request()
        self.answer(request, broker, "deny")
        policy = replace(self.policy(), command_permissions=broker.command_entries("claude", "review"))
        (self.clone / "docker-compose-local.yml").unlink()
        spoken = 'ORCHESTRATION_RESULT\n{"status": "APPROVED"}\nEND_ORCHESTRATION_RESULT'
        # Nobody declined it: the toolkit cannot read it, so it records no denial (#450).
        self.assertEqual(spoken, cp.add_stored_denials(spoken, policy, "claude", "linux", str(self.clone)))


class CodexTests(ComposeConsentCase):
    def test_ac14_codex_asks_before_dispatch_and_reuses_the_answer(self):
        asked = []
        broker = self.broker(prompt=lambda question: asked.append(question) or "persistent")
        context, records = cp.codex_compose_consent(self.policy(), broker, "codex", "review", str(self.clone))
        self.assertEqual(1, len(asked))
        self.assertIn(f"exactly as `{CHECK}`", context)
        self.assertIn("nothing limits this dispatch", context.replace("On Codex n", "n"))
        self.assertEqual(("persistent", "verify:" + CHECK), (records[0]["answer"], records[0]["check"]))
        again = self.broker(prompt=lambda question: asked.append(question) or "deny")
        _, reused = cp.codex_compose_consent(self.policy("rereview"), again, "codex", "rereview",
                                             str(self.make_clone("clone-b")))
        self.assertEqual(1, len(asked))
        self.assertEqual("persistent", reused[0]["answer"])
        unchanged = cp.compose_drift(records, self.policy(), str(self.clone))
        self.assertNotIn("config_sha256_after", unchanged[0])
        self.write(self.clone, {"services": {"backend-test": {"image": "x", "privileged": True}}})
        drift = cp.compose_drift(records, self.policy(), str(self.clone))[0]
        self.assertNotEqual(drift["config_sha256_before"], drift["config_sha256_after"])
        self.assertIn("changed during the Codex run", drift["warning"])
        self.assertFalse(drift["essential"])

    def test_ac14_codex_deny_and_pending_leave_the_check_unverified(self):
        denied = self.broker(prompt=lambda _question: "deny")
        context, records = cp.codex_compose_consent(self.policy(), denied, "codex", "review", str(self.clone))
        self.assertEqual("deny", records[0]["answer"])
        self.assertIn("not essential", context)
        pending = self.broker(repo="owner/unanswered")
        context, records = cp.codex_compose_consent(self.policy(), pending, "codex", "review", str(self.clone))
        self.assertEqual("pending", records[0]["answer"])
        self.assertIn("awaits the user's consent", context)
        self.assertEqual(1, len(pending.pending))

    def test_ac14_an_unidentified_codex_check_still_names_its_check(self):
        (self.clone / "docker-compose-local.yml").unlink()
        _, records = cp.codex_compose_consent(self.policy(), self.broker(), "codex", "review",
                                              str(self.clone))
        self.assertEqual(("unidentified", "verify:" + CHECK), (records[0]["answer"], records[0]["check"]))
        [outcome] = cp.compose_drift(records, self.policy(), str(self.clone))
        self.assertEqual("verify:" + CHECK, outcome["check"])

    def test_outcomes_are_added_to_the_result(self):
        spoken = 'ORCHESTRATION_RESULT\n{"status": "REVIEW_PASSED_AWAITING_CI"}\nEND_ORCHESTRATION_RESULT'
        added = cp.add_outcomes(spoken, [{"grant": "g", "command": CHECK}])
        self.assertIn('"permission_outcomes"', added)
        self.assertEqual(spoken, cp.add_outcomes(spoken, []))


from test_run_cycle import RunCycleTestCase, Talker, block  # noqa: E402
import router  # noqa: E402
import run_cycle as rc  # noqa: E402


class ComposeReviewer(Talker):
    """A Claude reviewer whose configured Compose check the hook refuses until consented.

    `retries` False is an agent that obeys a denial and never tries the check again.
    """

    def __init__(self, name="claude", status="APPROVED", retries=True):
        super().__init__(name)
        self.reviews = 0
        self.ran = 0
        self.status = status
        self.retries = retries
        self.kwargs = []
        self.reasons = []

    def dispatch(self, target, task, **kwargs):
        self.dispatched.append(task)
        self.kwargs.append(kwargs)
        policy = kwargs.get("command_policy")
        if policy is None or policy.role == "implement":
            return ex.DispatchResult(ex.DispatchOutcome.SUCCEEDED, self.name, target,
                start_state="started", process_exited=True, agent_output=block("IMPLEMENTED"))
        self.reviews += 1
        # The dispatcher already set `docker` from the docker_host grant.
        granted = policy
        if self.name == "codex" or (not self.retries and self.reviews > 1):
            # No hook on Codex; an obedient agent skips a denied check.
            return ex.DispatchResult(ex.DispatchOutcome.SUCCEEDED, self.name, target,
                start_state="started", process_exited=True, agent_output=block(self.status))
        decision = sp.check(CHECK, granted, cwd=kwargs.get("cwd"))
        self.reasons.append(decision.reason)
        allowed = decision.allowed
        self.ran += allowed
        return ex.DispatchResult(ex.DispatchOutcome.SUCCEEDED, self.name, target,
            start_state="started", process_exited=True, agent_output=block(self.status),
            artifacts={} if allowed else {"permission_denials": [CHECK]})


class FakeChecks:
    """A code host whose only required check passed on every head."""

    def __init__(self):
        self.read = []

    def pull(self, repo, change_request_id):
        return rc.ci_gate.PullState("OPEN", "a" * 40, "main", "topic", True, "clean")

    def required(self, repo, base_ref):
        return (rc.ci_gate.RequiredCheck("unit"),)

    def checks(self, repo, sha):
        self.read.append(sha)
        return (rc.ci_gate.Check("unit", "github-actions", "success"),)


class ReviewCycleTests(RunCycleTestCase):
    def setUp(self):
        super().setUp()
        patcher = patch.object(sp, "COMPOSE_RESOLVER", lambda *_a, **_k: {
            "config_sha256": "a" * 64, "warnings": ["service backend-test runs privileged"]})
        patcher.start()
        self.addCleanup(patcher.stop)
        # An unchanged workspace, so an answered permission may rerun the stage.
        clean = {"dirty": False, "workspace": {"head": "a" * 40, "fingerprint": "b" * 64},
                 "remote": "same", "pulls": [], "comments": []}
        snapshot = patch("cycle.effect_snapshot", return_value=clean)
        snapshot.start()
        self.addCleanup(snapshot.stop)

    def run_review(self, prompt=None, reviewer=None, **options):
        claude = reviewer or ComposeReviewer()
        broker = grants.ConsentBroker("owner/api", platform="linux", prompt=prompt,
                                      store=grants.ConsentStore(self.home / "consents.json"),
                                      preauthorized=frozenset({"docker_host"}))
        executor = claude.name
        profiles = router.load_profiles({"code_cycle": {"profiles": {
            "deep_coder": {"primary": f"{executor}:anthropic/claude-opus-5-5 high"},
            "reviewer": {"primary": f"{executor}:anthropic/claude-sonnet-5 high"}}}})
        report = rc.run_cycle("owner/api", "398", router.TaskSignals(), self.store,
            registry=ex.Registry([claude]), availability={executor: ex.Availability.READY},
            profiles=profiles, issue_review="off", consent=broker, allowed_verify_commands=(CHECK,),
            **options)
        return report, claude, broker

    def assert_declined(self, report):
        self.assertEqual("VERIFICATION_INCOMPLETE", report.status, report.stopped_because)
        self.assertEqual("verification_unverified", report.stop_reason)
        self.assertIn("verify:" + CHECK, report.stopped_because)
        self.assertIn("consent_control.py revoke", report.stopped_because)
        self.assertTrue(any(item["check"] == "verify:" + CHECK for item in report.pending_verification))

    def test_ac1_unanswered_review_check_is_a_permission_question(self):
        report, claude, _ = self.run_review()
        self.assertEqual("permission_required", report.stop_reason, report.stopped_because)
        question = report.permission_requests[0].question
        self.assertNotIn("forever", question["options"])
        self.assertIn("WARNING: service backend-test runs privileged", question["prompt"])
        self.assertEqual(1, claude.reviews)

    def test_ac4_a_denied_review_check_never_stops_with_human_intervention(self):
        report, claude, _ = self.run_review(prompt=lambda _question: "deny")
        self.assert_declined(report)
        self.assertEqual(2, claude.reviews)  # refused, denied, rerun without it
        # The persisted denial is not asked again in a later cycle, and still counts.
        later, _, _ = self.run_review(prompt=lambda _question: self.fail("asked again after a denial"))
        self.assert_declined(later)

    def test_ac4_a_denied_check_the_agent_skips_still_ends_verification_incomplete(self):
        report, claude, _ = self.run_review(prompt=lambda _question: "deny",
                                            reviewer=ComposeReviewer(retries=False))
        self.assert_declined(report)
        later, _, _ = self.run_review(prompt=lambda _question: self.fail("asked again"),
                                      reviewer=ComposeReviewer(retries=False))
        # The skipping agent never retried, yet the stored denial is observed.
        self.assert_declined(later)

    def test_ac4_a_review_blocked_over_the_declined_check_names_it(self):
        report, _, _ = self.run_review(prompt=lambda _question: "deny",
                                       reviewer=ComposeReviewer(status="BLOCKED"))
        self.assertNotEqual(rc.APPROVED_END, report.status)
        self.assertNotEqual("HUMAN_INTERVENTION", report.stop_reason)
        self.assertIn("verify:" + CHECK, report.stopped_because)
        self.assertIn("consent_control.py revoke", report.stopped_because)

    def test_ac4_ac7_authorize_after_a_denial_and_resume(self):
        report, _, broker = self.run_review(prompt=lambda _question: "deny")
        self.assert_declined(report)
        [entry] = [item for item in broker.store.list("owner/api") if item["status"] == "DENIED"]
        self.assertIn(entry["grant"], report.stopped_because)
        # What `consent_control.py revoke --grant-id <id>` does.
        target = grants.from_entry(entry)
        self.assertTrue(broker.store.revoke("owner/api", target, target.scope_for("claude", "linux")))
        asked = []
        resumed, claude, _ = self.run_review(prompt=lambda question: asked.append(question) or "persistent")
        self.assertEqual(rc.APPROVED_END, resumed.status, resumed.stopped_because)
        self.assertEqual(1, claude.ran, (claude.reviews, len(asked), claude.reasons,
                                         [e["status"] for e in broker.store.list("owner/api")]))

    def test_ac10_ci_runs_after_a_denial_and_never_replaces_the_local_check(self):
        import review_contract as contract
        store = self.store

        class Remote:
            """The trusted receipt each review the runtime recorded would publish."""

            def probe(self, *_):
                return None

            def comments(self, repo_id, *_args, **_kwargs):
                rows = store.rows(repo_id)
                evidence = []
                for dispatch in rows:
                    payload = dispatch["payload"]
                    if payload.get("record_kind") != "dispatch" or dispatch["role"] != "review":
                        continue
                    verdict = next((row for row in rows if row["role"] == "review"
                                    and row["payload"].get("record_kind") == "verdict"
                                    and row["payload"].get("stage_seq") == payload.get("stage_seq")), None)
                    if verdict is None:
                        continue
                    value = {"schema": 2, "repo": repo_id, "change_request_id": "4", "stage": "review",
                             "attempt_id": payload.get("dispatch_attempt_id"), "head_sha": "a" * 40,
                             "status": verdict["status"], "finding_outcomes": []}
                    evidence.append(contract.ProviderComment(
                        author="reviewer", id=str(dispatch["id"]),
                        body="<!-- code-cycle-stage " + json.dumps(value) + " -->"))
                return evidence

        checks = FakeChecks()
        reviewer = ComposeReviewer()
        reviewer.status = "APPROVED"
        original = reviewer.dispatch

        def dispatch(target, task, **kwargs):
            result = original(target, task, **kwargs)
            return replace(result, agent_output=block(
                "APPROVED", head_sha="a" * 40, reviewed_head_sha="a" * 40,
                blocking_findings=[], findings=[]))

        reviewer.dispatch = dispatch
        report, _, _ = self.run_review(
            prompt=lambda _question: "deny", reviewer=reviewer, start_from="review",
            change_request_id="4", history_remote=Remote(), trusted_authors=("reviewer",),
            comment_reader=lambda *_: [], ci_checks=checks, ci_policy="parallel", code_host="github",
            ci_timeout=1, ci_poll_interval=1)
        self.assertIn("a" * 40, checks.read, report.explain())
        self.assert_declined(report)

    def test_ac14_codex_wiring_asks_before_dispatch_and_records_the_denial(self):
        asked = []
        report, codex, _ = self.run_review(prompt=lambda question: asked.append(question) or "deny",
                                           reviewer=ComposeReviewer("codex"))
        # The implement and review roles each own their decision; none is asked twice.
        self.assertEqual(2, len(asked))
        self.assertEqual(len(asked), len({question["prompt"] for question in asked}))
        review_tasks = [task for task, kwargs in zip(codex.dispatched, codex.kwargs)
                        if kwargs.get("command_policy") is not None
                        and kwargs["command_policy"].role != "implement"]
        self.assertTrue(any("not essential" in task for task in review_tasks))
        self.assert_declined(report)

    def test_ac14_codex_wiring_allows_and_reuses(self):
        report, codex, _ = self.run_review(prompt=lambda _question: "persistent",
                                           reviewer=ComposeReviewer("codex"))
        self.assertEqual(rc.APPROVED_END, report.status, report.stopped_because)
        self.assertTrue(any(f"exactly as `{CHECK}`" in task for task in codex.dispatched))
        later, _, _ = self.run_review(prompt=lambda _question: self.fail("asked twice"),
                                      reviewer=ComposeReviewer("codex"))
        self.assertEqual(rc.APPROVED_END, later.status, later.stopped_because)

    def test_ac3_an_allowed_review_check_is_reused_by_the_next_cycle(self):
        report, claude, _ = self.run_review(prompt=lambda _question: "persistent")
        self.assertEqual(rc.APPROVED_END, report.status, report.stopped_because)
        self.assertEqual((2, 1), (claude.reviews, claude.ran))  # refused, answered, rerun allowed
        later, claude, _ = self.run_review(prompt=lambda _question: self.fail("asked twice"))
        self.assertEqual(rc.APPROVED_END, later.status, later.stopped_because)
        self.assertEqual((1, 1), (claude.reviews, claude.ran))


if __name__ == "__main__":
    unittest.main()
