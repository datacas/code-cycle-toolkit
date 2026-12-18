"""Regression coverage for ordinary reads in #524 and #561."""
from __future__ import annotations

import json
import fnmatch
import io
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import stage_permissions as sp


READ_ROLES = ("implement", "resolve", "review", "rereview", "issue_review",
              "security", "verify", "bootstrap", "coordinate")


class ReadParityTests(unittest.TestCase):
    def consented(self, policy, command, cwd):
        entry = {"operation": sp.operation("Bash", {"command": command}, policy, cwd),
                 "decision": "allow"}
        return replace(policy, command_permissions=(entry,))

    def test_issue_561_reads_reach_the_hook_through_claude_patterns(self):
        examples = (
            'git grep -n "trusted_authors" .code-cycle.yml',
            'git grep -n -i "x" -- docs src',
            'git grep -n -i x -- . ":!docs/file.md"',
            "git grep -E -c -w -e x -- . ':(exclude)docs/file.md'",
            "git grep -F -l -e x -- docs",
            'grep -n "version" docs/orchestration-result.md',
            'grep -n -A25 "^def block" tests/test_run_cycle.py',
            'grep -n -e a -e "def b" file',
            "grep -r -E -B 2 --include='*.py' -- needle scripts",
            "grep -C 3 -w -F -- needle file",
            "grep -c needle file", "grep -l needle file",
            'gh pr view 555 --repo owner/repo --json comments --jq ".comments[].body"',
            "gh pr view 555 --json comments --jq '.comments[] | {body}'",
            'gh run view 123 --repo owner/repo --log-failed',
            "gh run list --repo owner/repo --json number --jq '.[].number'",
            "gh api repos/owner/repo/check-runs/8/annotations --jq '.[].message'",
            "printenv HOME LANG TMPDIR", "which git grep", "git --version", "grep --version",
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "policy.json"
            for role in READ_ROLES:
                policy = sp.StagePolicy(role=role, repo="owner/repo", change_request_id="555",
                                        tmpdir=directory, rtk=True)
                path.write_text(policy.to_json(), encoding="utf-8")
                patterns = [p[5:-1] for p in sp.allowed_tool_patterns(policy) if p.startswith("Bash(")]
                for wrapper in ("", "rtk ", "rtk proxy "):
                    for example in examples:
                        command = wrapper + example
                        with self.subTest(role=role, command=command), \
                                patch.object(sp, "GITHUB_FIELD", return_value="a" * 40), \
                                patch.object(sp, "_trusted_probe_executable", return_value=True):
                            self.assertTrue(any(
                                command == pattern or
                                pattern.endswith(":*") and command.startswith(pattern[:-2] + " ") or
                                fnmatch.fnmatchcase(command, pattern)
                                for pattern in patterns
                            ), command)
                            result = io.StringIO()
                            event = {"tool_name": "Bash", "cwd": str(ROOT),
                                     "tool_input": {"command": command}}
                            self.assertEqual(0, sp.hook_main([str(path)], io.StringIO(json.dumps(event)), result))
                            self.assertEqual("", result.getvalue())

    def test_issue_561_compound_reads_and_expansions(self):
        policy = sp.StagePolicy(role="review", repo="owner/repo", tmpdir="/tmp/dispatch")
        for source in ("git status -sb; git log --oneline -3; git diff --stat; printenv TMPDIR",
                       "git status && head AGENTS.md",
                       "printenv TMPDIR; git status -sb | head -5",
                       """git status | grep -E 'foo|bar;baz'"""):
            with self.subTest(source=source):
                self.assertTrue(sp.check(source, policy, cwd=str(ROOT)).allowed)
        for source in ('grep -n "$(printf word)" AGENTS.md', 'grep -n "$VAR" AGENTS.md',
                       'grep -n "`printf word`" AGENTS.md', "grep -n word *.md",
                       'cat "$TMPDIR/output" | head', "git status || head AGENTS.md",
                       "git status; grep word *.md", "git status |& head",
                       "git status; grep word /outside/file",
                       "gh pr view https://github.com/other/repo/pull/555 --json comments",
                       "gh run list --repo other/repo",
                       "gh api repos/other/repo/check-runs/8/annotations"):
            with self.subTest(source=source):
                self.assertFalse(sp.check(source, policy, cwd=str(ROOT)).allowed)

    def test_issue_584_incident_read_commands_run_in_implement_and_review(self):
        commands = (
            'git grep -n "self.timeout" scripts',
            'git grep -n -i "10 minutes"',
            'grep -n "runtime_policy" scripts/executors.py',
            "printenv TMPDIR",
            "git status --short",
            "git log --oneline -3",
            "git diff --stat",
            "git rev-parse HEAD",
            'gh pr view 580 --repo owner/repo --json headRefOid,statusCheckRollup --jq '
            '"{head: .headRefOid, checks: .statusCheckRollup}"',
        )
        combined = ("git status --short; git log --oneline -3; git diff --stat; "
                    "printenv TMPDIR")
        for role in ("implement", "review"):
            policy = sp.StagePolicy(role=role, repo="owner/repo", change_request_id="580",
                                    tmpdir="/tmp/dispatch")
            for command in (*commands, combined):
                with self.subTest(role=role, command=command):
                    self.assertTrue(sp.check(command, policy, cwd=str(ROOT)).allowed)

    @unittest.skipUnless(os.name == "posix" and Path("/usr/bin/git").is_file(), "needs system Git")
    def test_issue_561_executable_probes_keep_untrusted_locations_on_consent(self):
        policy = sp.StagePolicy(role="review")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            program = work / "git"
            program.write_text("", encoding="utf-8")
            program.chmod(0o755)
            with patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
                self.assertTrue(sp.check("git --version", policy, cwd=directory).allowed)
                self.assertTrue(sp.check("which git", policy, cwd=directory).allowed)
                for source in ("./git --version", "which ./git", "which python3",
                               "python3 --version", "printenv", "printenv DATABASE_URL"):
                    self.assertFalse(sp.check(source, policy, cwd=directory).allowed, source)
            with patch.dict(os.environ, {"PATH": ".:/usr/bin:/bin"}):
                self.assertFalse(sp.check("git --version", policy, cwd=directory).allowed)
                self.assertFalse(sp.check("which git", policy, cwd=directory).allowed)

    @patch.object(sp, "_trusted_probe_executable", return_value=False)
    def test_explicit_version_commands_keep_their_project_authorization(self, probe):
        policy = sp.StagePolicy(role="resolve", tools=("node",), commands=("pnpm --version",),
                                test_command="make test", verify_prefixes=("basedpyright",))
        for command in ("node --version", "pnpm --version", "basedpyright --version"):
            with self.subTest(command=command):
                self.assertTrue(sp.check(command, policy, cwd=str(ROOT)).allowed)
        probe.assert_not_called()
        for command in ("node --version", "pnpm --version", "basedpyright --version",
                        "make --version"):
            with self.subTest(command=command):
                self.assertFalse(sp.check(command, replace(policy, static_only=True),
                                          cwd=str(ROOT)).allowed)
        self.assertFalse(sp.check("make --version", policy, cwd=str(ROOT)).allowed)
        self.assertFalse(sp.check("node --version | head", policy, cwd=str(ROOT)).allowed)
        probe.return_value = True
        self.assertTrue(sp.check("docker --version", replace(policy, tools=("docker",)),
                                 cwd=str(ROOT)).needs_docker)

    def test_jq_module_directives_need_consent_for_standalone_and_compound_reads(self):
        policy = sp.StagePolicy(role="review", rtk=True)
        for program in ('import "fixture" as sample; null', 'include "fixture"; null',
                        'module {}; include "fixture"; null',
                        '# annotate the filter\n include "fixture"; null'):
            for prefix in ("jq -n", "rtk proxy jq -n", "git status | jq -n",
                           "jq -n --argfile data sample.json"):
                command = f"{prefix} '{program}'"
                with self.subTest(command=command):
                    decision = sp.check(command, policy, cwd=str(ROOT))
                    self.assertFalse(decision.allowed)
                    reason = ("shell syntax needs operation consent" if "\n" in program
                              else "jq filters with module directives")
                    self.assertIn(reason, decision.reason)
                    self.assertTrue(sp.check(command, self.consented(policy, command, str(ROOT)),
                                             cwd=str(ROOT)).allowed)
        for command in ("""jq -n '"include examples"'""", "jq '.include' sample.json",
                        """jq --arg text 'include "fixture"' '.' sample.json"""):
            with self.subTest(command=command):
                self.assertTrue(sp.check(command, policy, cwd=str(ROOT)).allowed)
        for command in ("jq --library-path ../outside .", "jq --argfile data ../outside.json ."):
            with self.subTest(command=command):
                self.assertEqual("reading outside the stage workspace needs operation consent",
                                 sp.check(command, policy, cwd=str(ROOT)).reason)

    @unittest.skipIf(os.name == "nt", "POSIX Bash baselines; native Windows parity is separate")
    def test_hook_matches_direct_command_baselines_for_both_executor_policies(self):
        # This executes the shared hook, not a native Claude/Codex dispatch.
        # The native comparison remains a separately frozen check.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            work = root / "work"
            outside = root / "outside"
            work.mkdir()
            outside.mkdir()
            for target in (work, outside):
                subprocess.run(["git", "init", "-q", "-b", "main"], cwd=target, check=True)
                for name in ("scripts", "docs", "skills", "tests"):
                    (target / name).mkdir()
                (target / "scripts/read.py").write_text("parity = True\n")
                (target / "AGENTS.md").write_text("parity\n")
                (target / "snapshot.json").write_text('{"issue": {"id": 524}}')
                (target / "tests/__init__.py").write_text("")
                (target / "tests/test_fixture.py").write_text("import unittest\nclass Fixture(unittest.TestCase):\n def test_ok(self): self.assertTrue(True)\n")
                for argv in (["git", "add", "."], ["git", "-c", "user.name=fixture", "-c",
                             "user.email=fixture@example.invalid", "commit", "-qm", "fixture"],
                             ["git", "update-ref", "refs/remotes/origin/main", "HEAD"],
                             ["git", "config", "branch.main.remote", "origin"],
                             ["git", "config", "branch.main.merge", "refs/heads/main"],
                             ["git", "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"],
                             ["git", "config", "remote.origin.url", str(outside)]):
                    subprocess.run(argv, cwd=target, check=True, capture_output=True)
            binpath = root / "bin"
            binpath.mkdir()
            fake = binpath / "gh"
            fake.write_text('#!/bin/sh\nprintf "fixture-provider-output\\n"\n')
            fake.chmod(0o755)
            env = {**os.environ, "PATH": f"{binpath}:{os.environ['PATH']}", "TMPDIR": directory,
                   "GIT_SSH_COMMAND": "fixture-ssh", "GIT_SSH": "fixture-ssh"}
            commands = [
                "git diff HEAD..HEAD --stat", "git diff HEAD -- scripts/",
                f"git -C {outside} diff HEAD --stat",
                'git grep -n -E "parity|missing" -- docs/ skills/ scripts/*.py',
                "grep -n parity scripts/*.py",
                f"git -C {outside} merge-base HEAD origin/main",
                f"git -C {outside} grep -n parity -- scripts/",
                "git rev-parse --abbrev-ref --symbolic-full-name @{u}",
                "git show HEAD:AGENTS.md | grep parity",
                r'git show HEAD:AGENTS.md | grep -n "parity\|consent"',
                r'git show HEAD:AGENTS.md | grep -n "\.\|\bparity\b"',
                "gh pr view 7 --json headRefOid --jq '.headRefOid'",
                "gh api repos/owner/repo/issues/524/comments --paginate --jq '.[].body'",
                "printenv GIT_SSH_COMMAND GIT_SSH",
                "python3 -m unittest tests.test_fixture",
                "python3 -m unittest discover -s tests",
                "python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]));print(list(d.keys()));i=d.get(\"issue\") or d.get(\"work_item\");print(type(i),list(i.keys()) if isinstance(i,dict) else \"\")' snapshot.json",
            ]
            for executor in ("claude", "codex"):
                policy = sp.StagePolicy(role="review", repo="owner/repo", tmpdir=directory,
                                        verify_prefixes=("python3 -m unittest",))
                path = root / "policy.json"
                path.write_text(policy.to_json())
                for command in commands:
                    with self.subTest(executor=executor, command=command):
                        automatic = command in {
                            "git diff HEAD..HEAD --stat", "git diff HEAD -- scripts/",
                            "git show HEAD:AGENTS.md | grep parity",
                            r'git show HEAD:AGENTS.md | grep -n "parity\|consent"',
                            r'git show HEAD:AGENTS.md | grep -n "\.\|\bparity\b"',
                            "gh pr view 7 --json headRefOid --jq '.headRefOid'",
                            "gh api repos/owner/repo/issues/524/comments --paginate --jq '.[].body'",
                            "printenv GIT_SSH_COMMAND GIT_SSH",
                            "python3 -m unittest tests.test_fixture",
                            "python3 -m unittest discover -s tests",
                        }
                        self.assertEqual(automatic, sp.check(command, policy, cwd=str(work)).allowed)
                        current = policy if automatic else self.consented(policy, command, str(work))
                        path.write_text(current.to_json())
                        direct = subprocess.run(["bash", "-c", command], cwd=work, env=env,
                                                capture_output=True, text=True, timeout=30)
                        hook = subprocess.run([sys.executable, sp.__file__, "hook", str(path)],
                            cwd=work, env=env, capture_output=True, text=True, timeout=30,
                            input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(work)}))
                        self.assertEqual((0, ""), (hook.returncode, hook.stdout), hook.stderr)
                        actual = subprocess.run(["bash", "-c", command], cwd=work, env=env,
                                                capture_output=True, text=True, timeout=30)
                        self.assertEqual((direct.returncode, direct.stdout), (actual.returncode, actual.stdout))
                        self.assertEqual(0, direct.returncode, direct.stderr)

    def test_executor_refusal_keeps_layer_and_setting(self):
        import command_permissions as cp
        policy = sp.StagePolicy(role="review")
        records = cp.denial_records([{"tool": "Bash", "input": {"command": "git status"},
                                     "layer": "claude_permission"}], policy, "claude", str(ROOT))
        self.assertEqual("claude_permission", records[0]["layer"])
        self.assertIn("--allowedTools", records[0]["reason"])
        self.assertIn("permissions.allow/deny", records[0]["reason"])

    def test_long_read_filter_is_literal(self):
        policy = sp.StagePolicy(role="review")
        command = "grep -n '" + "a" * 512 + "' AGENTS.md"
        self.assertTrue(sp.check(command, policy, cwd=str(ROOT)).allowed)

    def test_glob_dialects_cannot_hide_option_named_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "-e1eid").write_text("fixture", encoding="utf-8")
            (root / ".-e1eid").write_text("fixture", encoding="utf-8")
            policy_path = root / "policy.json"
            cases = [
                ({}, "[^x]*"), ({}, "[[:punct:]]*"),
                ({}, "[[=x=]]*"), ({}, "[[.x.]]*"),
                ({"BASHOPTS": "dotglob"}, "*"),
                ({"BASHOPTS": "nocaseglob"}, "*"),
                ({"BASHOPTS": "globstar"}, "**/*"),
                ({"BASHOPTS": "nullglob"}, "missing-*"),
                ({"BASHOPTS": "failglob"}, "missing-*"),
                ({"GLOBIGNORE": "ignored"}, "*"),
            ]
            for role in ("implement", "resolve", "review", "rereview", "issue_review",
                         "security", "verify", "bootstrap", "coordinate"):
                policy = sp.StagePolicy(role=role, tmpdir=directory, rtk=True)
                policy_path.write_text(policy.to_json(), encoding="utf-8")
                for environment, operand in cases:
                    for wrapper in ("", "rtk ", "rtk proxy "):
                        command = f"{wrapper}sed -n p {operand} | head"
                        with self.subTest(role=role, command=command, environment=environment), \
                                patch.dict(os.environ, {"BASHOPTS": "", "GLOBIGNORE": "", **environment}):
                            decision = sp.check(command, policy, cwd=str(root))
                            self.assertFalse(decision.allowed)
                            self.assertNotEqual("validation_error", decision.rule)
                            output = io.StringIO()
                            event = {"tool_name": "Bash", "cwd": str(root),
                                     "tool_input": {"command": command}}
                            sp.hook_main([str(policy_path)], io.StringIO(json.dumps(event)), output)
                            response = json.loads(output.getvalue())["hookSpecificOutput"]
                            self.assertEqual("deny", response["permissionDecision"])
                            self.assertNotIn("could not", response["permissionDecisionReason"])

    @unittest.skipIf(os.name == "nt", "POSIX Bash glob comparison")
    def test_unmatched_glob_cannot_move_a_sed_script_at_the_cli_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "AGENTS.md").write_text("fixture\n", encoding="utf-8")
            pattern = f"/cct-missing-{root.name}*/p"
            command = f"sed -n {pattern} 1eid AGENTS.md | head"
            path = root / "policy.json"
            path.write_text(sp.StagePolicy(role="review", tmpdir=directory).to_json(), encoding="utf-8")
            for option in ("", "nullglob", "failglob"):
                env = {**os.environ, "BASHOPTS": option, "BASH_ENV": ""}
                # Observe Bash's real argv without executing sed or its e script.
                argv = subprocess.run(["bash", "--noprofile", "--norc", "-c",
                                       f"printf '%s\\n' sed -n {pattern} 1eid AGENTS.md"],
                                      cwd=root, env=env, capture_output=True, text=True, timeout=30)
                with self.subTest(option=option):
                    if option == "failglob":
                        self.assertNotEqual(0, argv.returncode)
                        self.assertEqual("", argv.stdout)
                    else:
                        self.assertEqual(0, argv.returncode, argv.stderr)
                        expected = ["sed", "-n", "1eid", "AGENTS.md"]
                        if not option:
                            expected.insert(2, pattern)
                        self.assertEqual(expected, argv.stdout.splitlines())
                    for source, allowed in ((command, False), ("sed -n p AGENTS.md | head", True)):
                        result = subprocess.run([sys.executable, sp.__file__, "hook", str(path)],
                            cwd=root, env=env, capture_output=True, text=True, timeout=30,
                            input=json.dumps({"tool_name": "Bash", "cwd": str(root),
                                              "tool_input": {"command": source}}))
                        self.assertEqual(0, result.returncode, result.stderr)
                        if allowed:
                            self.assertEqual("", result.stdout)
                        else:
                            response = json.loads(result.stdout)["hookSpecificOutput"]
                            self.assertEqual("deny", response["permissionDecision"])
                            self.assertIn("[layer=toolkit_hook]", response["permissionDecisionReason"])

    def test_simple_read_boundary_in_all_roles_and_wrappers(self):
        for role in ("implement", "resolve", "review", "rereview", "issue_review",
                     "security", "verify", "bootstrap", "coordinate"):
            policy = sp.StagePolicy(role=role, rtk=True, repo="owner/repo")
            for wrapper in ("", "rtk ", "rtk proxy "):
                for command in ("git status", "git -C . diff --stat", "cat AGENTS.md | head",
                                "git show HEAD:AGENTS.md | grep parity", 'cat "AGENTS.md"',
                                "cat 'AGENTS.md'", r"cat AGENTS\.md",
                                "cat AGENTS.md | grep 'parity'", 'git branch "--show-current"',
                                'gh pr --repo owner/repo view 7 --json headRefOid --jq ".headRefOid"',
                                "gh --repo owner/repo pr view 7 --json headRefOid --jq '.headRefOid'"):
                    with self.subTest(role=role, command=wrapper + command):
                        self.assertTrue(sp.check(wrapper + command, policy, cwd=str(ROOT)).allowed)
                for command in ("cat AGENTS.*", "cat {AGENTS,README}.md", "cat ~/AGENTS.md",
                                "cat AGENTS.md > result.txt", "git -C / status",
                                "git rev-parse @{u}", "python3 -I -c 'print(1)'"):
                    with self.subTest(role=role, command=wrapper + command):
                        self.assertFalse(sp.check(wrapper + command, policy, cwd=str(ROOT)).allowed)
                for command in (r"cat D:\a\AGENTS.md", r"git -C D:\a diff --stat"):
                    with self.subTest(role=role, command=wrapper + command):
                        # POSIX parses the path as one escaped relative word.
                        # Windows preserves backslashes for its path guard.
                        self.assertEqual(os.name != "nt",
                                         sp.check(wrapper + command, policy, cwd=str(ROOT)).allowed)

    @unittest.skipIf(os.name == "nt", "POSIX paths")
    def test_simple_reads_of_own_stage_artefacts_need_no_consent(self):
        # #486 AC-7: the runtime, never the agent, names the stage's own
        # tool-results directory (Claude) and its per-dispatch $TMPDIR, where
        # background task output lives (Claude and Codex share the table).
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = root / "projects" / "project" / "session-1" / "tool-results"
            results.mkdir(parents=True)
            (results / "saved.txt").write_text("saved output\n")
            other = root / "projects" / "project" / "session-2" / "tool-results"
            other.mkdir(parents=True)
            (other / "saved.txt").write_text("another session\n")
            dispatch = root / "code-cycle-tmp-current"
            tasks = dispatch / "claude-1000" / "project" / "session-1" / "tasks"
            tasks.mkdir(parents=True)
            (tasks / "run.output").write_text("Ran 3 tests\n")
            work = root / "work"
            work.mkdir()
            saved, output = results / "saved.txt", tasks / "run.output"
            for executor, tool_results in (("claude", str(results)), ("codex", None)):
                for role in ("implement", "resolve", "review", "rereview"):
                    policy = sp.StagePolicy(role=role, tmpdir=str(dispatch), rtk=True,
                                            tool_results=tool_results)
                    simple = [f"tail -n 20 {output}", f"wc -l {output}",
                              f"tail -n 20 {output} | grep Ran"]
                    if tool_results:
                        simple += [f"cat {saved}", f"head -n 5 {saved}", f"cat {saved} | head",
                                   f"cat '{saved}'"]
                    complex_forms = [f"cat {results}/*.txt",
                                     f"python3 -I -c 'print(1)' {output}",
                                     f"timeout 240 tail -f {output}", f"cat {other / 'saved.txt'}"]
                    for command in simple:
                        with self.subTest(executor=executor, role=role, command=command):
                            self.assertTrue(sp.check(command, policy, cwd=str(work)).allowed)
                    for command in complex_forms:
                        with self.subTest(executor=executor, role=role, command=command):
                            self.assertFalse(sp.check(command, policy, cwd=str(work)).allowed)

    @unittest.skipIf(os.name == "nt", "POSIX Bash argv comparison")
    def test_keyword_assignments_and_path_programs_keep_consent(self):
        # An inherited SHELLOPTS=keyword (set -k) moves NAME=value words into the
        # environment, so Git would run GIT_EXTERNAL_DIFF while the guard saw a
        # pathspec. A path-named program runs a file, not the read it names.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # REV-008: Bash also accepts the append form NAME+=value as an
            # assignment word, and appending to an unset name sets it.
            for assignment in ("GIT_EXTERNAL_DIFF=id", "GIT_EXTERNAL_DIFF+=id"):
                argv = subprocess.run(["bash", "--noprofile", "--norc", "-c",
                                       f"printf '%s\\n' git diff HEAD {assignment}; "
                                       "printf '<%s>\\n' \"$GIT_EXTERNAL_DIFF\""],
                                      cwd=root, env={key: value for key, value in os.environ.items()
                                                     if key != "GIT_EXTERNAL_DIFF"}
                                      | {"SHELLOPTS": "keyword", "BASH_ENV": ""},
                                      capture_output=True, text=True, timeout=30)
                with self.subTest(assignment=assignment):
                    self.assertEqual(0, argv.returncode, argv.stderr)
                    # The word leaves argv; the second printf proves it did not
                    # leak into the shell itself, only into the command's env.
                    self.assertEqual(["git", "diff", "HEAD", "<>"], argv.stdout.splitlines())
                env = subprocess.run(["bash", "--noprofile", "--norc", "-c",
                                      f"printenv GIT_EXTERNAL_DIFF {assignment}"],
                                     cwd=root, env={key: value for key, value in os.environ.items()
                                                    if key != "GIT_EXTERNAL_DIFF"}
                                     | {"SHELLOPTS": "keyword", "BASH_ENV": ""},
                                     capture_output=True, text=True, timeout=30)
                with self.subTest(assignment=assignment, observed="environment"):
                    self.assertEqual(0, env.returncode, env.stderr)
                    self.assertEqual(["id"], env.stdout.splitlines())
            for role in ("implement", "resolve", "review", "rereview", "issue_review",
                         "security", "verify", "bootstrap", "coordinate"):
                policy = sp.StagePolicy(role=role, rtk=True, repo="owner/repo", tmpdir=directory)
                for wrapper in ("", "rtk ", "rtk proxy "):
                    for command in ("git diff HEAD GIT_EXTERNAL_DIFF=id",
                                    "cat AGENTS.md | git diff HEAD GIT_EXTERNAL_DIFF=id",
                                    "git diff HEAD GIT_EXTERNAL_DIFF+=id",
                                    "cat AGENTS.md | git diff HEAD GIT_EXTERNAL_DIFF+=id",
                                    "cat AGENTS.md LD_PRELOAD+=./x.so",
                                    "git log -1 PAGER=id | head", "./git status | head",
                                    f"{directory}/git log | head"):
                        with self.subTest(role=role, command=wrapper + command):
                            self.assertFalse(sp.check(wrapper + command, policy, cwd=str(ROOT)).allowed)
                    for command in ("git diff HEAD --stat", "git log -1 --format=%H | head"):
                        with self.subTest(role=role, command=wrapper + command):
                            self.assertTrue(sp.check(wrapper + command, policy, cwd=str(ROOT)).allowed)

    def test_graphql_operation_classification_uses_the_parser(self):
        for option in ("-f ", "--raw-field=", "-F ", "--field="):
            for source, read in (("query { repository { name } }", True),
                                 (" mutation { resolveReviewThread { thread { id } } }", False)):
                command = "gh api graphql " + option + shlex.quote("query=" + source)
                with self.subTest(command=command):
                    self.assertEqual(read, sp._ordinary_read_words(shlex.split(command)))

    def test_explicit_project_commands_keep_authority_and_concrete_guards(self):
        for fields in ({"tools": ("cat",)}, {"commands": ("cat",)},
                       {"verify_prefixes": ("cat",)}):
            policy = sp.StagePolicy(role="review", **fields)
            with self.subTest(fields=fields):
                self.assertTrue(sp.check('cat "AGENTS.md"', policy, cwd=str(ROOT)).allowed)
                self.assertFalse(sp.check('cat "' + str(Path.home() / ".codex/auth.json") + '"',
                                          policy, cwd=str(ROOT)).allowed)
        # POSIX separators: Bash removes unquoted backslashes, so a native
        # Windows path is not a simple word and would test a different argv.
        command = f"git -C {ROOT.parent.as_posix()} diff --stat"
        self.assertFalse(sp.check(command, sp.StagePolicy(role="review"), cwd=str(ROOT)).allowed)
        for fields in ({"tools": ("git",)}, {"commands": ("git -C",)},
                       {"verify_prefixes": ("git -C",)}):
            policy = sp.StagePolicy(role="review", **fields)
            with self.subTest(fields=fields):
                self.assertTrue(sp.check(command, policy, cwd=str(ROOT)).allowed)
                self.assertFalse(sp.check(command + " --output=/etc/parity-out", policy, cwd=str(ROOT)).allowed)

    @unittest.skipIf(os.name == "nt", "POSIX Bash glob comparison")
    def test_bash_glob_option_injection_is_refused_at_the_cli_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "-e1eid").write_text("fixture", encoding="utf-8")
            policy = root / "policy.json"
            policy.write_text(sp.StagePolicy(role="review", tmpdir=directory).to_json(), encoding="utf-8")
            for pattern in ("[^x]*", "[[:punct:]]*"):
                # printf shows Bash's expanded argv; never run sed's e command.
                argv = subprocess.run(["bash", "-c", "printf '%s\\n' " + pattern],
                                      cwd=root, capture_output=True, text=True, check=True)
                self.assertIn("-e1eid", argv.stdout.splitlines())
                command = f"sed -n p {pattern} | head"
                result = subprocess.run([sys.executable, sp.__file__, "hook", str(policy)],
                    cwd=root, capture_output=True, text=True, timeout=30,
                    input=json.dumps({"tool_name": "Bash", "cwd": str(root),
                                      "tool_input": {"command": command}}))
                self.assertEqual(0, result.returncode, result.stderr)
                response = json.loads(result.stdout)["hookSpecificOutput"]
                self.assertEqual("deny", response["permissionDecision"])

    def test_inline_python_uses_the_ordinary_read_path_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            work = root / "work"
            work.mkdir()
            temp = root / "dispatch"
            temp.mkdir()
            evidence = root / "evidence.json"
            output = root / "tool-results"
            output.mkdir()
            policy = sp.StagePolicy(role="issue_review", tmpdir=str(temp),
                                    evidence_paths=(str(evidence),), tool_results=str(output))
            paths = [(work / "snapshot.json", True), (temp / "snapshot.json", True),
                     (evidence, True), (output / "result.txt", True),
                     (root / "outside.json", False), (Path("/proc/self/environ"), False),
                     (Path.home() / ".git-credentials", False),
                     (Path.home() / ".netrc", False),
                     (Path.home() / ".config/bitbucket/bitbucket.env", False)]
            for path, allowed in paths:
                value = path.as_posix()
                commands = [
                    "python3 -I -c " + shlex.quote(f"print(open({value!r}).read())"),
                    "python3 -I -c 'import sys;print(open(sys.argv[1]).read())' " + shlex.quote(value),
                    "python3 -I -c 'print(1)' " + shlex.quote(value),
                ]
                for command in commands:
                    with self.subTest(command=command):
                        self.assertFalse(sp.check(command, policy, cwd=str(work)).allowed)
                        self.assertEqual(allowed, sp._inspection_python(shlex.split(command), policy, str(work)))
                        if allowed:
                            current = self.consented(policy, command, str(work))
                            self.assertTrue(sp.check(command, current, cwd=str(work)).allowed)

    def test_glob_order_cannot_select_a_script_or_git_operation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for filename in ("p", "1e id", "status", "push", "README.md"):
                (root / filename).write_text("fixture", encoding="utf-8")
            for role in ("implement", "resolve", "review", "rereview", "issue_review",
                         "security", "verify", "bootstrap", "coordinate"):
                policy = sp.StagePolicy(role=role, tmpdir=directory, rtk=True)
                for wrapper in ("", "rtk ", "rtk proxy "):
                    for command in ("sed -n * | head", "sed -n -e * README.md | head",
                                    "sed -n * README.md | head", "git * | head",
                                    "git -C * show | head"):
                        with self.subTest(role=role, command=wrapper + command):
                            decision = sp.check(wrapper + command, policy, cwd=str(root))
                            self.assertFalse(decision.allowed)
                            self.assertNotEqual("validation_error", decision.rule)
                    # The owner decision keeps even file-operand globs on consent.
                    self.assertFalse(sp.check(wrapper + "sed -n p * | head", policy, cwd=str(root)).allowed)

    @unittest.skipIf(os.name == "nt", "POSIX symlink and CLI boundary")
    def test_python_read_boundary_keeps_symlinks_and_hook_results_guarded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            work = root / "work"
            work.mkdir()
            outside = root / "outside.json"
            outside.write_text('{"fixture": true}', encoding="utf-8")
            (work / "link.json").symlink_to(outside)
            (work / "snapshot.json").write_text(outside.read_text(encoding="utf-8"), encoding="utf-8")
            policy_path = root / "policy.json"
            for role in ("implement", "resolve", "review", "rereview", "issue_review",
                         "security", "verify", "bootstrap", "coordinate"):
                policy = sp.StagePolicy(role=role, tmpdir=str(root / "dispatch"), rtk=True)
                policy_path.write_text(policy.to_json(), encoding="utf-8")
                for filename, allowed in (("snapshot.json", True), ("link.json", False)):
                    for wrapper in ("", "rtk ", "rtk proxy "):
                        command = wrapper + "python3 -I -c 'import sys;print(open(sys.argv[1]).read())' " + filename
                        with self.subTest(role=role, command=command):
                            result = subprocess.run([sys.executable, sp.__file__, "hook", str(policy_path)],
                                cwd=work, capture_output=True, text=True, timeout=30,
                                input=json.dumps({"tool_name": "Bash", "cwd": str(work),
                                                  "tool_input": {"command": command}}))
                            self.assertEqual(0, result.returncode, result.stderr)
                            response = json.loads(result.stdout)["hookSpecificOutput"]
                            self.assertEqual("deny", response["permissionDecision"])
                            self.assertEqual(allowed, sp._inspection_python(
                                shlex.split(command)[len(wrapper.split()):], policy, str(work)))
                            if allowed:
                                current = self.consented(policy, command, str(work))
                                self.assertTrue(sp.check(command, current, cwd=str(work)).allowed)
                            else:
                                response = json.loads(result.stdout)["hookSpecificOutput"]
                                self.assertEqual("deny", response["permissionDecision"])
                                self.assertNotIn("could not", response["permissionDecisionReason"])

    def test_completed_snapshot_inspection_is_an_auxiliary_host_refusal(self):
        import command_permissions as cp
        policy = sp.StagePolicy(role="issue_review")
        command = "python3 -I -c 'import json,sys;print(json.load(open(sys.argv[1])))' snapshot.json"
        records = cp.denial_records([{"tool": "Bash", "input": {"command": command},
                                     "layer": "claude_permission"}], policy, "claude", str(ROOT))
        cp.classify_denials(records, {"status": "READY"}, cwd=str(ROOT))
        self.assertEqual(cp.AUXILIARY_DENIAL, records[0]["class"])

    def test_read_documentation_covers_converted_refusals(self):
        page = (ROOT / "docs/host-permissions.md").read_text(encoding="utf-8")
        audit = (ROOT / "docs/capability-parity-audit.md").read_text(encoding="utf-8")
        for command in ("git -C", "python3 -I -c", "printenv GIT_SSH_COMMAND GIT_SSH", "--paginate", "python3 -m unittest"):
            self.assertIn(command, page)
        self.assertIn("#524", audit)

    def test_issue_commands_follow_the_literal_word_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            policy = sp.StagePolicy(role="review", repo="owner/repo", tmpdir=directory,
                                    test_command="python3 -m unittest discover -s tests",
                                    verify_prefixes=("python3 -m unittest",))
            commands = [
                "git diff HEAD..HEAD --stat", "git diff HEAD -- scripts/",
                f"git -C {ROOT.as_posix()} diff HEAD --stat",
                'git grep -n -E "allowedTools|allowed_tools" -- docs/ skills/ scripts/*.py',
                "grep -n allowedTools scripts/*.py",
                f"git -C {ROOT.as_posix()} merge-base HEAD origin/main",
                f"git -C {ROOT.as_posix()} grep -n parity -- docs/",
                "git rev-parse --abbrev-ref --symbolic-full-name @{u}",
                "git show HEAD:AGENTS.md | grep parity",
                r'git show HEAD:AGENTS.md | grep -n "parity\|consent"',
                r'git show HEAD:AGENTS.md | grep -n "\.\|\bparity\b"',
                "gh pr view 7 --json headRefOid --jq '.headRefOid'",
                "gh api repos/owner/repo/issues/524/comments --paginate --jq '.[].body'",
                "printenv GIT_SSH_COMMAND GIT_SSH",
                "python3 -m unittest tests.test_read_parity",
                "python3 -m unittest discover -s tests",
                "python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]));print(list(d.keys()))' snapshot.json",
            ]
            for role in ("implement", "resolve", "review", "rereview", "issue_review", "verify", "security"):
                from dataclasses import replace
                current = replace(policy, role=role)
                for command in commands:
                    if command.startswith("python3 -m") and role not in sp.WRITING_ROLES | sp.REVIEW_ROLES | {"verify"}:
                        continue
                    with self.subTest(role=role, command=command):
                        decision = sp.check(command, current, cwd=str(ROOT))
                        automatic = command in {
                            "git diff HEAD..HEAD --stat", "git diff HEAD -- scripts/",
                            f"git -C {ROOT.as_posix()} diff HEAD --stat",
                            f"git -C {ROOT.as_posix()} merge-base HEAD origin/main",
                            f"git -C {ROOT.as_posix()} grep -n parity -- docs/",
                            "git show HEAD:AGENTS.md | grep parity",
                            r'git show HEAD:AGENTS.md | grep -n "parity\|consent"',
                            r'git show HEAD:AGENTS.md | grep -n "\.\|\bparity\b"',
                            "gh pr view 7 --json headRefOid --jq '.headRefOid'",
                            "gh api repos/owner/repo/issues/524/comments --paginate --jq '.[].body'",
                            "printenv GIT_SSH_COMMAND GIT_SSH",
                            "python3 -m unittest tests.test_read_parity",
                            "python3 -m unittest discover -s tests",
                        }
                        self.assertEqual(automatic, decision.allowed, decision.reason)

    def test_writes_and_credentials_keep_their_guards(self):
        policy = sp.StagePolicy(role="review", repo="owner/repo", tmpdir="/tmp/dispatch")
        for command in (
            "git diff --output=/etc/out", "git -C /tmp diff --output=/etc/out",
            "git show HEAD:AGENTS.md | grep parity > /etc/out",
            "git status; touch /etc/out", "git status $(touch /etc/out)",
            "git -c core.pager=sh status", "git grep -Osh parity",
            "gh api repos/owner/repo/issues/524/comments -X POST",
            "gh api repos/other/repo/issues/524/comments --paginate",
            "python3 -I -c 'open(\"/etc/out\",\"w\").write(\"x\")'",
            "python3 -I -c 'import os;os.system(\"id\")'",
            f"python3 -I -c 'print(open(\"{Path.home()}/.codex/auth.json\").read())'",
            f"cat {Path.home()}/.codex/auth.json | grep token",
        ):
            with self.subTest(command=command):
                self.assertFalse(sp.check(command, policy, cwd=str(ROOT)).allowed)

    def test_claude_patterns_open_selector_inspection_and_temp_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            policy = sp.StagePolicy(role="issue_review", repo="owner/repo", tmpdir=directory)
            patterns = sp.allowed_tool_patterns(policy)
            self.assertIn("Bash(git *)", patterns)
            self.assertIn("Bash(python3 -I -c:*)", patterns)
            self.assertIn("Bash(printenv GIT_SSH_COMMAND:*)", patterns)
            self.assertIn("Bash(gh api repos/owner/repo/issues/*/comments*)", patterns)
            self.assertIn(f"Read({sp._absolute_rule_path(directory)}/**)", patterns)
            self.assertNotIn("Bash(*)", patterns)

    def test_quoted_pipe_arguments_cannot_hide_sed_execution_or_writes(self):
        # Validate the actual CLI hook without running either payload. Quoted
        # and escaped pipes are sed arguments, never a new command's argv.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "policy.json"
            for role in ("implement", "resolve", "review", "rereview", "issue_review",
                         "security", "verify", "bootstrap", "coordinate"):
                policy = sp.StagePolicy(role=role, repo="owner/repo", tmpdir=directory, rtk=True)
                path.write_text(policy.to_json(), encoding="utf-8")
                for wrapper in ("", "rtk ", "rtk proxy "):
                    for pipe in ('"|"', "'|'", r"\|"):
                        for script in ("1e id", "w /etc/parity-out"):
                            command = f'{wrapper}sed -n p AGENTS.md {pipe} cat -e "{script}" | head'
                            with self.subTest(role=role, command=command):
                                decision = sp.check(command, policy, cwd=str(root))
                                self.assertFalse(decision.allowed)
                                self.assertNotEqual("validation_error", decision.rule)
                                result = subprocess.run([sys.executable, sp.__file__, "hook", str(path)],
                                    cwd=root, capture_output=True, text=True, timeout=30,
                                    input=json.dumps({"tool_name": "Bash", "cwd": str(root),
                                                      "tool_input": {"command": command}}))
                                self.assertEqual(0, result.returncode, result.stderr)
                                output = json.loads(result.stdout)["hookSpecificOutput"]
                                self.assertEqual("deny", output["permissionDecision"])
                                reason = output["permissionDecisionReason"]
                                self.assertIn("[layer=toolkit_hook]", reason)
                                self.assertNotIn("could not run", reason)
                                self.assertNotIn("could not be validated", reason)

    def test_brace_expansion_cannot_hide_execution_or_output_options(self):
        # Exercise the real CLI hook, never execute the rejected payloads.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "policy.json"
            commands = (
                "sed -n p {AGENTS.md,-e1eid} | head",
                "sed -n p {AGENTS.md,-e1wparity-out} | head",
                "sed -n p {AGENTS.md,-e1w/etc/parity-out} | head",
                "git log {-1,--output=parity-out} | head",
                "git log {-1,--output=/etc/parity-out} | head",
                "git log -{1..2} | head",
                'sed -n p {AGENTS.md,"-e"1eid} | head',
                "sed -n p {{AGENTS.md,README.md},-e1eid} | head",
            )
            for role in ("implement", "resolve", "review", "rereview", "issue_review",
                         "security", "verify", "bootstrap", "coordinate"):
                policy = sp.StagePolicy(role=role, repo="owner/repo", tmpdir=directory, rtk=True)
                path.write_text(policy.to_json(), encoding="utf-8")
                for wrapper in ("", "rtk ", "rtk proxy "):
                    for command in commands:
                        with self.subTest(role=role, command=wrapper + command):
                            decision = sp.check(wrapper + command, policy, cwd=str(root))
                            self.assertFalse(decision.allowed)
                            self.assertNotEqual("validation_error", decision.rule)
                            result = subprocess.run([sys.executable, sp.__file__, "hook", str(path)],
                                cwd=root, capture_output=True, text=True, timeout=30,
                                input=json.dumps({"tool_name": "Bash", "cwd": str(root),
                                                  "tool_input": {"command": wrapper + command}}))
                            self.assertEqual(0, result.returncode, result.stderr)
                            output = json.loads(result.stdout)["hookSpecificOutput"]
                            self.assertEqual("deny", output["permissionDecision"])
                            self.assertIn("[layer=toolkit_hook]", output["permissionDecisionReason"])
                            self.assertNotIn("could not", output["permissionDecisionReason"])

    @unittest.skipIf(os.name == "nt", "POSIX Bash backslashes")
    def test_literal_braces_and_double_quote_backslashes_skip_consent(self):
        policy = sp.StagePolicy(role="review", rtk=True)
        for wrapper in ("", "rtk ", "rtk proxy "):
            for pattern in (r'"parity\|consent"', r'"\."', r'"\b"', r'"\["',
                            r'"\{a,b\}"', '"{a,b}"', "'{a,b}'", r'\{a,b\}'):
                with self.subTest(wrapper=wrapper, pattern=pattern):
                    command = wrapper + "git show HEAD:AGENTS.md | grep -n " + pattern
                    self.assertTrue(sp.check(command, policy, cwd=str(ROOT)).allowed)

    @unittest.skipIf(os.name == "nt", "POSIX Bash argv comparison")
    def test_double_quote_backslashes_match_bash_argv(self):
        for argument in (r'"parity\|consent"', r'"\."', r'"\b"', r'"\["',
                         r'"\{a,b\}"', r'"a\\b"', r'"a\"b"', r'"a\$b"',
                         r'"a\`b"', '"a\\\nb"', r"'a\|b'", r'a\|b'):
            with self.subTest(argument=argument):
                actual = subprocess.run(["bash", "-c", "printf '%s' " + argument],
                                        capture_output=True, text=True, check=True)
                parsed = sp.parse_command("cat " + argument + " | head", None)
                self.assertEqual(["cat", actual.stdout], parsed.segments[0].words)

    def test_documented_first_barrier_exceptions_reach_hook_denials(self):
        # Only model the two documented prefix/wildcard forms here, not
        # Claude's complete permission grammar or native executor behavior.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "policy.json"
            for role in ("implement", "resolve", "review", "rereview", "issue_review",
                         "security", "verify", "bootstrap", "coordinate"):
                policy = sp.StagePolicy(role=role, repo="owner/repo", tmpdir=directory, rtk=True)
                path.write_text(policy.to_json(), encoding="utf-8")
                patterns = sp.allowed_tool_patterns(policy)
                commands = [
                    ("git *", "git diff --output=/etc/parity-out"),
                    ("python3 -I -c:*", "python3 -I -c 'import os;os.system(\"id\")'"),
                    ("python3 -I -c:*", 'python3 -I -c \'open("/etc/parity-out","w").write("x")\''),
                    # as_posix keeps a Windows home free of `\U` escapes, so the
                    # credential guard, not a SyntaxError, decides this case.
                    ("python3 -I -c:*", "python3 -I -c 'print(open(\""
                     f"{Path.home().as_posix()}/.codex/auth.json\").read())'"),
                ]
                if role not in sp.WRITING_ROLES:
                    commands.append(("git *", "git push origin HEAD"))
                for wrapper in ("", "rtk ", "rtk proxy "):
                    for opening, command in commands:
                        with self.subTest(role=role, command=wrapper + command):
                            pattern = wrapper + opening
                            self.assertIn(f"Bash({pattern})", patterns)
                            self.assertTrue(fnmatch.fnmatchcase(
                                wrapper + command, pattern.replace(":*", " *")))
                            # The broad opening is not an authorization. Invoke
                            # the real CLI hook, without executing the payload.
                            result = subprocess.run([sys.executable, sp.__file__, "hook", str(path)],
                                cwd=root, capture_output=True, text=True, timeout=30,
                                input=json.dumps({"tool_name": "Bash", "cwd": str(root),
                                                  "tool_input": {"command": wrapper + command}}))
                            self.assertEqual(0, result.returncode, result.stderr)
                            output = json.loads(result.stdout)["hookSpecificOutput"]
                            self.assertEqual("deny", output["permissionDecision"])
                            reason = output["permissionDecisionReason"]
                            self.assertIn("[layer=toolkit_hook]", reason)
                            # A crashing or failing validator also denies; this
                            # case must be refused by a policy rule instead.
                            self.assertNotIn("could not run", reason)
                            self.assertNotIn("could not be validated", reason)

    def test_inspection_exceptions_fail_closed_on_validation_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "policy.json"
            path.write_text(sp.StagePolicy(role="review", tmpdir=directory).to_json(), encoding="utf-8")
            for command in ("git status", "python3 -I -c 'print(1)'"):
                for target in ("_check_words", "check_bash_tool_input"):
                    with self.subTest(command=command, target=target), \
                            patch.object(sp, target, side_effect=RuntimeError("validation probe")):
                        output = io.StringIO()
                        event = {"tool_name": "Bash", "tool_input": {"command": command}}
                        self.assertEqual(0, sp.hook_main([str(path)], io.StringIO(json.dumps(event)), output))
                        decision = json.loads(output.getvalue())["hookSpecificOutput"]
                        self.assertEqual("deny", decision["permissionDecision"])
                        self.assertIn("RuntimeError", decision["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
