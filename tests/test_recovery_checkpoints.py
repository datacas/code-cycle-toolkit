"""Durable recovery checkpoints (#503) against real temporary Git repositories."""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import recovery_checkpoints as rc  # noqa: E402
import executors as ex  # noqa: E402

SCOPE = dict(repo="owner/repo", task="503", cycle="cycle-1", stage="resolve")
TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" * 2
LOCAL_ENV = b"LOCAL_SETTING=local-only-value-1\n"


class RepositoryCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cwd = self.root / "checkout"
        self.cwd.mkdir()
        self.git("init", "-b", "task-503")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "user.name", "Fixture")
        self.git("config", "commit.gpgsign", "false")
        (self.cwd / "one.txt").write_bytes(b"one\n")
        (self.cwd / "two.txt").write_bytes(b"two\n")
        (self.cwd / "gone.txt").write_bytes(b"gone\n")
        (self.cwd / ".gitignore").write_text("build/\n")
        self.git("add", ".")
        self.git("commit", "-m", "fixture")
        self.head = self.git("rev-parse", "HEAD")
        self.store = rc.Checkpoints(self.root / "telemetry.sqlite")

    def git(self, *args, check=True):
        return subprocess.run(["git", *args], cwd=self.cwd, capture_output=True, text=True,
                              check=check).stdout.strip()

    def capture(self, kind="quota_handoff", **kw):
        return self.store.capture(str(self.cwd), kind=kind, **{**SCOPE, **kw})

    def fingerprint(self):
        workspace = rc.fingerprint(str(self.cwd))
        assert workspace is not None
        return workspace["fingerprint"]

    def edit(self):
        (self.cwd / "one.txt").write_bytes(b"staged\x00bytes\n")
        self.git("add", "one.txt")
        (self.cwd / "one.txt").write_bytes(b"unstaged after staged\xff\n")
        (self.cwd / "two.txt").write_bytes(b"unstaged only\n")
        os.chmod(self.cwd / "two.txt", 0o755)
        self.git("rm", "-q", "--cached", "gone.txt")
        (self.cwd / "new.bin").write_bytes(bytes(range(256)))
        if hasattr(os, "symlink"):
            try:
                os.symlink("one.txt", self.cwd / "link")
            except OSError:
                pass
        (self.cwd / "build").mkdir()
        (self.cwd / "build" / "artifact.o").write_bytes(b"ignored")

    def reset(self):
        self.git("reset", "-q", "--hard", self.head)
        self.git("clean", "-q", "-fdx")

    def rows(self, table="recovery_checkpoints"):
        with closing(sqlite3.connect(self.store.path)) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]


class CaptureAndRestoreTests(RepositoryCase):
    def test_exact_staged_unstaged_untracked_modes_and_symlinks_restore(self):
        self.edit()
        before = self.fingerprint()
        staged = self.git("diff", "--cached", "--raw", "--no-abbrev")
        row = self.capture()
        self.assertEqual("complete", row["status"], row)
        self.assertEqual(before, row["fingerprint"])
        self.assertTrue(row["ref"].startswith("refs/code-cycle/recovery/"))
        # The capture changed nothing it checkpointed.
        self.assertEqual(before, self.fingerprint())
        self.assertEqual(self.head, self.git("rev-parse", "HEAD"))
        self.reset()
        self.assertNotEqual(before, self.fingerprint())
        restored = self.store.restore(str(self.cwd), row)
        self.assertTrue(restored["matches"], restored)
        self.assertEqual(before, self.fingerprint())
        self.assertEqual(staged, self.git("diff", "--cached", "--raw", "--no-abbrev"))
        self.assertEqual(b"unstaged after staged\xff\n", (self.cwd / "one.txt").read_bytes())
        if os.name != "nt":
            self.assertTrue(os.stat(self.cwd / "two.txt").st_mode & 0o100)
        if (self.cwd / "link").is_symlink():
            self.assertEqual("one.txt", os.readlink(self.cwd / "link"))
        # Ignored artifacts were never part of it.
        self.assertFalse((self.cwd / "build").exists())

    def test_restore_is_byte_exact_under_line_ending_conversion(self):
        # Git for Windows ships core.autocrlf=true: a checkout would rewrite LF.
        self.git("config", "core.autocrlf", "true")
        self.reset()
        self.edit()
        (self.cwd / "crlf.txt").write_bytes(b"dos\r\nmixed\n")
        before = self.fingerprint()
        row = self.capture()
        self.assertEqual("complete", row["status"], row)
        self.reset()
        restored = self.store.restore(str(self.cwd), row)
        self.assertTrue(restored["matches"], restored)
        self.assertEqual(before, self.fingerprint())
        self.assertEqual(b"unstaged after staged\xff\n", (self.cwd / "one.txt").read_bytes())
        self.assertEqual(b"unstaged only\n", (self.cwd / "two.txt").read_bytes())
        self.assertEqual(b"dos\r\nmixed\n", (self.cwd / "crlf.txt").read_bytes())
        self.assertEqual(bytes(range(256)), (self.cwd / "new.bin").read_bytes())

    def test_fully_staged_state_restores_exact_bytes(self):
        self.git("config", "core.autocrlf", "true")
        (self.cwd / "one.txt").write_bytes(b"staged lf\nonly\n")
        (self.cwd / "added.txt").write_bytes(b"new\r\nmixed\n")
        self.git("add", "-A")
        before = self.fingerprint()
        staged = self.git("diff", "--cached", "--raw", "--no-abbrev")
        row = self.capture()
        self.assertEqual("complete", row["status"], row)
        self.reset()
        restored = self.store.restore(str(self.cwd), row)
        self.assertTrue(restored["matches"], restored)
        self.assertEqual(before, self.fingerprint())
        self.assertEqual(staged, self.git("diff", "--cached", "--raw", "--no-abbrev"))
        self.assertEqual(b"staged lf\nonly\n", (self.cwd / "one.txt").read_bytes())
        self.assertEqual(b"new\r\nmixed\n", (self.cwd / "added.txt").read_bytes())

    @unittest.skipIf(os.name == "nt", "the filter fixture needs a POSIX shell")
    def test_a_filter_driver_keeps_its_cleaned_blob(self):
        # What a clean filter keeps out of the object store stays out of it.
        self.git("config", "filter.upper.clean", "tr a-z A-Z")
        self.git("config", "filter.upper.smudge", "tr A-Z a-z")
        (self.cwd / ".gitattributes").write_bytes(b"*.enc filter=upper\n")
        (self.cwd / "data.enc").write_bytes(b"plain text\n")
        (self.cwd / "kept.enc").write_bytes(b"staged text\n")
        self.git("add", "kept.enc")
        before = self.fingerprint()
        row = self.capture()
        self.assertEqual("complete", row["status"], row)
        for name, stored in (("data.enc", "PLAIN TEXT"), ("kept.enc", "STAGED TEXT")):
            self.assertEqual(stored, self.git("cat-file", "blob", f"{row['worktree_tree']}:{name}"))
        self.reset()
        restored = self.store.restore(str(self.cwd), row)
        self.assertTrue(restored["matches"], restored)
        self.assertEqual(before, self.fingerprint())
        self.assertEqual(b"plain text\n", (self.cwd / "data.enc").read_bytes())
        self.assertEqual(b"staged text\n", (self.cwd / "kept.enc").read_bytes())

    @unittest.skipIf(os.name == "nt", "the filter fixture needs a POSIX shell")
    def test_driver_names_matching_attribute_states_keep_the_cleaned_blobs(self):
        names = ("set", "unset", "unspecified")
        (self.cwd / ".gitattributes").write_bytes(
            "".join(f"{name}.enc filter={name} -text\n" for name in names).encode())
        for name in names:
            self.git("config", f"filter.{name}.clean", "tr a-z A-Z")
            self.git("config", f"filter.{name}.smudge", "tr A-Z a-z")
            (self.cwd / f"{name}.enc").write_bytes(b"example\n")
        self.git("config", "core.autocrlf", "true")
        (self.cwd / "plain.txt").write_bytes(b"plain\n")
        self.git("add", "set.enc")
        row = self.capture()
        self.assertEqual("complete", row["status"], row)
        for name in names:
            with self.subTest(driver=name):
                self.assertEqual("EXAMPLE", self.git(
                    "cat-file", "blob", f"{row['worktree_tree']}:{name}.enc"))
        self.reset()
        self.assertTrue(self.store.restore(str(self.cwd), row)["matches"])
        self.assertEqual(b"plain\n", (self.cwd / "plain.txt").read_bytes())

    def test_only_the_scanned_bytes_reach_git_when_a_file_changes(self):
        source = self.cwd / "changing.txt"
        source.write_bytes(b"scanned contents\n")
        scan = rc._scan_regular

        def scan_then_change(path):
            data = scan(path)
            # The capture resolves its root; a Windows temp path can be a short name.
            if os.path.samefile(path, source):
                source.write_bytes(TOKEN.encode())
            return data

        with patch.object(rc, "_scan_regular", side_effect=scan_then_change):
            row = self.capture()
        self.assertEqual("incomplete", row["status"], row)
        self.assertIn({"reason": "changed_during_capture"}, row["unsupported"])
        self.assertEqual("scanned contents", self.git(
            "cat-file", "blob", f"{row['worktree_tree']}:changing.txt"))

    @unittest.skipIf(os.name == "nt", "the filter fixture needs a POSIX shell")
    def test_staged_only_raw_bytes_are_part_of_checkpoint_verification(self):
        self.git("config", "filter.upper.clean", "tr a-z A-Z")
        (self.cwd / ".git" / "info" / "attributes").write_bytes(b"one.txt filter=upper\n")
        source = self.cwd / "one.txt"
        source.write_bytes(b"staged\n")
        self.git("add", "one.txt")
        row = self.capture()
        self.assertEqual("matches", self.store.verify(str(self.cwd), row)["state"])
        source.write_bytes(b"STAGED\n")
        self.assertEqual("M  one.txt", self.git("status", "--short"))
        self.assertEqual("fingerprint_changed", self.store.verify(str(self.cwd), row)["state"])
        self.assertNotEqual(row["id"], self.capture()["id"])

    def test_staged_deletions_stay_out_of_the_filtered_list(self):
        # Only a regular file that kept its cleaned blob is named in the metadata.
        self.git("rm", "-q", "gone.txt")
        row = self.capture()
        self.assertEqual("complete", row["status"], row)
        metadata = rc._metadata(str(self.cwd), row["commit_sha"]) or {}
        self.assertIs(True, metadata.get("unfiltered"))
        self.assertEqual([], metadata.get("filtered"))

    def test_a_checkpoint_without_exact_blobs_keeps_gits_checkout(self):
        # A checkpoint that does not declare unfiltered blobs is never rewritten.
        self.git("config", "core.autocrlf", "true")
        (self.cwd / "two.txt").write_bytes(b"unstaged only\n")
        row = self.capture()
        self.reset()
        with patch.object(rc, "_metadata", return_value={
                key: row[column] for key, column in (
                    ("id", "id"), ("repo", "repo_id"), ("task", "task_id"), ("stage", "stage"),
                    ("head", "head"), ("workspace", "workspace"),
                    ("index_tree", "index_tree"), ("worktree_tree", "worktree_tree"))}):
            self.store.restore(str(self.cwd), row)
        self.assertEqual(b"unstaged only\r\n", (self.cwd / "two.txt").read_bytes())

    def test_restore_matches_when_git_cannot_check_out_symlinks(self):
        # Git for Windows ships core.symlinks=false: a link is checked out as a file.
        self.git("config", "core.symlinks", "false")
        self.edit()
        if not (self.cwd / "link").is_symlink():
            self.skipTest("this platform cannot create a symlink")
        before = self.fingerprint()
        row = self.capture()
        self.assertEqual("complete", row["status"], row)
        self.reset()
        restored = self.store.restore(str(self.cwd), row)
        self.assertTrue(restored["matches"], restored)
        self.assertEqual(before, self.fingerprint())
        self.assertEqual("one.txt", os.readlink(self.cwd / "link"))

    def test_restore_keeps_a_symlink_already_emulated_as_a_plain_file(self):
        link = self.cwd / "link"
        self.git("config", "core.symlinks", "true")
        try:
            link.symlink_to("one.txt")
        except OSError:
            self.skipTest("this platform cannot create a symlink")
        self.git("add", "link")
        self.git("commit", "-m", "tracked symlink")
        self.head = self.git("rev-parse", "HEAD")
        self.git("config", "core.symlinks", "false")
        link.unlink()
        self.reset()
        self.assertFalse(link.is_symlink())
        link.write_bytes(b"two.txt")
        row = self.capture()
        self.assertEqual("complete", row["status"], row)
        self.assertIn("120000 blob ", self.git("ls-tree", row["worktree_tree"], "link"))
        self.reset()
        restored = self.store.restore(str(self.cwd), row)
        self.assertTrue(restored["matches"], restored)
        self.assertFalse(link.is_symlink())
        self.assertEqual(b"two.txt", link.read_bytes())

    def test_file_and_directory_replacements_are_captured_as_deletions_and_additions(self):
        nested = self.cwd / "nested"
        nested.mkdir()
        (nested / "child.txt").write_bytes(b"tracked child\n")
        self.git("add", "nested")
        self.git("commit", "-m", "tracked directory")
        self.head = self.git("rev-parse", "HEAD")
        (nested / "child.txt").unlink()
        nested.rmdir()
        nested.write_bytes(b"now a file\n")
        original = self.cwd / "one.txt"
        original.unlink()
        original.mkdir()
        (original / "child.txt").write_bytes(b"new child\n")
        row = self.capture()
        self.assertEqual("complete", row["status"], row)
        self.reset()
        self.assertTrue(self.store.restore(str(self.cwd), row)["matches"])
        self.assertEqual(b"now a file\n", nested.read_bytes())
        self.assertEqual(b"new child\n", (original / "child.txt").read_bytes())

    def test_restore_never_overwrites_a_dirty_worktree(self):
        self.edit()
        row = self.capture()
        (self.cwd / "two.txt").write_bytes(b"later edit\n")
        before = self.fingerprint()
        with self.assertRaisesRegex(rc.RecoveryError, "clean worktree"):
            self.store.restore(str(self.cwd), row)
        self.assertEqual(before, self.fingerprint())

    def test_interruption_after_local_commit_and_repeated_resumes(self):
        baseline = self.capture(kind="baseline")
        (self.cwd / "one.txt").write_bytes(b"committed work\n")
        self.git("commit", "-qam", "local work")
        (self.cwd / "two.txt").write_bytes(b"after commit\n")
        (self.cwd / "fresh.txt").write_bytes(b"untracked\n")
        self.assertEqual("head_advanced", self.store.verify(str(self.cwd), baseline)["state"])
        first = self.capture()
        second = self.capture()
        third = self.capture()
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["id"], third["id"])
        self.assertEqual(baseline["id"], first["parent_id"])
        self.assertEqual("matches", self.store.verify(str(self.cwd), first)["state"])
        complete = [row for row in self.rows() if row["status"] == "complete"]
        self.assertEqual(2, len(complete))
        self.assertEqual(2, sum(1 for row in self.rows() if row["status"] == "duplicate"))

    def test_clean_worktree_checkpoint_is_complete(self):
        row = self.capture(kind="baseline")
        self.assertEqual("complete", row["status"])
        self.assertEqual(self.git("rev-parse", "HEAD^{tree}"), row["worktree_tree"])

    def test_ordinary_gc_keeps_checkpoint_objects(self):
        self.edit()
        row = self.capture()
        self.reset()
        self.git("reflog", "expire", "--expire=now", "--all")
        self.git("gc", "-q", "--prune=now")
        self.assertEqual([], self.store.verify(str(self.cwd), row)["problems"])
        self.assertTrue(self.store.restore(str(self.cwd), row)["matches"])

    def test_checkpoint_ref_is_never_a_branch_or_tag(self):
        self.edit()
        row = self.capture()
        self.assertNotIn(row["id"], self.git("branch", "--all"))
        self.assertNotIn(row["id"], self.git("tag"))
        self.assertIn(row["ref"], self.git("for-each-ref", "refs/code-cycle/"))


class IntegrityTests(RepositoryCase):
    def setUp(self):
        super().setUp()
        self.edit()
        self.row = self.capture()

    def test_missing_ref_and_corrupt_metadata_are_detected_without_discarding(self):
        before = self.fingerprint()
        self.git("update-ref", "-d", self.row["ref"])
        self.assertIn("missing_ref", self.store.verify(str(self.cwd), self.row)["problems"])
        self.git("update-ref", self.row["ref"], self.row["commit_sha"])
        corrupt = {**self.row, "index_tree": "0" * 40}
        self.assertIn("corrupt_metadata", self.store.verify(str(self.cwd), corrupt)["problems"])
        wrong_fingerprint = {**self.row, "fingerprint": "0" * 64}
        self.assertIn("corrupt_metadata", self.store.verify(str(self.cwd), wrong_fingerprint)["problems"])
        self.assertIn("corrupt_metadata", self.store.verify(
            str(self.cwd), {**self.row, "schema_version": 99})["problems"])
        self.assertEqual(before, self.fingerprint())

    def test_missing_objects_are_detected(self):
        blob = self.git("rev-parse", f"{self.row['worktree_tree']}:new.bin")
        loose = self.cwd / ".git" / "objects" / blob[:2] / blob[2:]
        self.assertTrue(loose.exists())
        os.chmod(loose, 0o644)
        loose.unlink()
        self.assertIn("missing_objects", self.store.verify(str(self.cwd), self.row)["problems"])
        self.reset()
        with self.assertRaisesRegex(rc.RecoveryError, "missing_objects"):
            self.store.restore(str(self.cwd), self.row)

    def test_wrong_scope_changed_head_and_changed_fingerprint(self):
        self.assertIn("wrong_scope", self.store.verify(str(self.cwd), self.row, repo="other/repo")["problems"])
        self.assertIn("wrong_scope", self.store.verify(str(self.cwd), self.row, task="999")["problems"])
        self.assertIn("wrong_scope", self.store.verify(
            str(self.cwd), self.row, change_request="999")["problems"] if self.row["change_request_id"]
            else ["wrong_scope"])
        (self.cwd / "two.txt").write_bytes(b"ambiguous later edit\n")
        self.assertEqual("fingerprint_changed", self.store.verify(str(self.cwd), self.row)["state"])
        self.git("add", ".")
        self.git("commit", "-qm", "changed head")
        self.assertEqual("head_advanced", self.store.verify(str(self.cwd), self.row)["workspace_state"])
        self.git("checkout", "-q", "--orphan", "unrelated")
        self.git("commit", "-q", "--allow-empty", "-m", "unrelated")
        self.assertEqual("head_changed", self.store.verify(str(self.cwd), self.row)["state"])


class CrashInjectionTests(RepositoryCase):
    def test_legacy_pending_checkpoint_keeps_its_objects_without_claiming_a_match(self):
        self.edit()
        commit = rc._commit

        def legacy_commit(root, head, content, metadata):
            return commit(root, head, content,
                          {key: value for key, value in metadata.items() if key != "fingerprint"})

        with patch.object(rc, "_commit", side_effect=legacy_commit):
            with patch.object(rc.Checkpoints, "_finish", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    self.capture()

        row, = self.store.reconcile_pending(str(self.cwd))
        verification = self.store.verify(str(self.cwd), row)
        self.assertIn({"reason": "fingerprint_unrecorded"}, row["unsupported"])
        self.assertEqual([], verification["problems"])
        self.assertEqual("fingerprint_changed", verification["state"])
        self.reset()
        self.store.restore(str(self.cwd), row)
        self.assertEqual(b"unstaged after staged\xff\n", (self.cwd / "one.txt").read_bytes())

    def test_crash_before_objects_after_objects_and_after_ref(self):
        self.edit()
        before = self.fingerprint()
        # Before any object: an intent without content.
        with patch("recovery_checkpoints._capture_content", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.capture()
        # Objects written, the ref not yet created.
        original = rc._git

        def no_ref(cwd, *args, **kw):
            if args[:1] == ("update-ref",):
                raise KeyboardInterrupt
            return original(cwd, *args, **kw)
        with patch("recovery_checkpoints._git", side_effect=no_ref):
            with self.assertRaises(KeyboardInterrupt):
                self.capture()
        # The ref created, the row not yet completed.
        finish = rc.Checkpoints._finish

        def no_complete(store, checkpoint_id, **fields):
            if fields.get("status") == "complete":
                raise KeyboardInterrupt
            return finish(store, checkpoint_id, **fields)
        with patch.object(rc.Checkpoints, "_finish", no_complete):
            with self.assertRaises(KeyboardInterrupt):
                self.capture()
        self.assertEqual(["pending"] * 3, [row["status"] for row in self.rows()])
        settled = self.store.reconcile_pending(str(self.cwd))
        self.assertEqual(["failed", "failed", "complete"], [row["status"] for row in settled])
        self.assertEqual([], self.store.reconcile_pending(str(self.cwd)))
        # Repeating the capture does not create a second logical checkpoint.
        again = self.capture()
        self.assertEqual(settled[2]["id"], again["id"])
        self.assertEqual(before, self.fingerprint())

    def test_abrupt_termination_after_the_ref(self):
        self.edit()
        script = (
            "import os, sys\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "import recovery_checkpoints as rc\n"
            "finish = rc.Checkpoints._finish\n"
            "def die(store, checkpoint_id, **fields):\n"
            "    if fields.get('status') == 'complete':\n"
            "        os._exit(9)\n"
            "    return finish(store, checkpoint_id, **fields)\n"
            "rc.Checkpoints._finish = die\n"
            f"rc.Checkpoints({self.store.path!r}).capture({str(self.cwd)!r}, repo='owner/repo',"
            " task='503', cycle='cycle-1', stage='resolve', kind='quota_handoff')\n")
        done = subprocess.run([sys.executable, "-c", script], capture_output=True)
        self.assertEqual(9, done.returncode, done.stderr)
        self.assertEqual(["pending"], [row["status"] for row in self.rows()])
        settled = self.store.reconcile_pending(str(self.cwd))
        self.assertEqual("complete", settled[0]["status"])
        self.assertEqual(self.fingerprint(), settled[0]["fingerprint"])
        self.assertEqual("matches", self.store.verify(str(self.cwd), settled[0])["state"])
        self.reset()
        self.assertEqual([], self.store.verify(str(self.cwd), settled[0])["problems"])
        self.assertEqual("fingerprint_changed", self.store.verify(str(self.cwd), settled[0])["state"])
        self.store.restore(str(self.cwd), settled[0])


class SecretTests(RepositoryCase):
    def object_exists(self, data: bytes) -> bool:
        sha = subprocess.run(["git", "hash-object", "--stdin"], cwd=self.cwd, input=data,
                             capture_output=True, check=True).stdout.decode().strip()
        return subprocess.run(["git", "cat-file", "-e", sha], cwd=self.cwd).returncode == 0

    def test_secret_paths_and_content_are_never_captured(self):
        (self.cwd / ".env.local").write_bytes(LOCAL_ENV)
        (self.cwd / ".env.example").write_bytes(b"LOCAL_SETTING=\n")
        (self.cwd / "deploy.pem").write_bytes(b"pem-bytes-2\n")
        (self.cwd / "config.py").write_bytes(f"TOKEN = '{TOKEN}'\n".encode())
        (self.cwd / "build").mkdir()
        (self.cwd / "build" / ".env").write_bytes(b"ignored-secret-3\n")
        (self.cwd / "one.txt").write_bytes(b"ordinary edit\n")
        row = self.capture()
        self.assertEqual("incomplete", row["status"])
        reasons = {item["path"]: item["reason"] for item in row["exclusions"]}
        self.assertEqual({".env.local": "secret_path", "deploy.pem": "secret_path",
                          "config.py": "secret_content"}, reasons)
        tree = self.git("ls-tree", "-r", "--name-only", row["worktree_tree"])
        self.assertIn(".env.example", tree)
        self.assertIn("one.txt", tree)
        for name in (".env.local", "deploy.pem", "config.py", "build/.env"):
            self.assertNotIn(name, tree)
        for data in (LOCAL_ENV, b"pem-bytes-2\n",
                     f"TOKEN = '{TOKEN}'\n".encode(), b"ignored-secret-3\n"):
            self.assertFalse(self.object_exists(data))
        # Excluded files stay exactly where they were.
        self.assertEqual(LOCAL_ENV, (self.cwd / ".env.local").read_bytes())
        self.assertEqual(b"ignored-secret-3\n", (self.cwd / "build" / ".env").read_bytes())
        # Only paths and reason codes are recorded, never content.
        self.assertNotIn("local-only-value", json.dumps(self.rows()))
        self.assertNotIn(TOKEN, json.dumps(self.rows()))

    def test_staged_secret_is_put_back_to_head_in_the_checkpoint(self):
        (self.cwd / "settings.txt").write_bytes(f"key {TOKEN}\n".encode())
        self.git("add", "settings.txt")
        row = self.capture()
        self.assertEqual([{"path": "settings.txt", "reason": "secret_content"}], row["exclusions"])
        self.assertNotIn("settings.txt", self.git("ls-tree", "-r", "--name-only", row["index_tree"]))
        self.assertIn("settings.txt", self.git("diff", "--cached", "--name-only"))

    def test_custom_patterns_extend_and_never_remove_defaults(self):
        if importlib.util.find_spec("yaml") is None:
            self.skipTest("PyYAML is not installed")
        (self.cwd / ".code-cycle.yml").write_text(
            "code_cycle:\n  recovery:\n    secret_paths: ['*.vault', 'private/*']\n")
        (self.cwd / "store.vault").write_bytes(b"vault\n")
        (self.cwd / "private").mkdir()
        (self.cwd / "private" / "notes.txt").write_bytes(b"notes\n")
        (self.cwd / "id_rsa").write_bytes(b"key\n")
        row = self.capture()
        excluded = {item["path"] for item in row["exclusions"]}
        self.assertEqual({"store.vault", "private/notes.txt", "id_rsa"}, excluded)

    def test_unreadable_or_invalid_rules_fail_closed(self):
        (self.cwd / ".code-cycle.yml").write_text("code_cycle:\n  recovery:\n    secret_paths: 7\n")
        with patch.dict(sys.modules, {"yaml": None}):
            row = self.capture()
        self.assertEqual("incomplete", row["status"])
        self.assertIn({"reason": "secret_rules_unreadable"}, row["unsupported"])
        if importlib.util.find_spec("yaml") is None:
            return
        (self.cwd / "one.txt").write_bytes(b"different content\n")
        row = self.capture()
        self.assertIn({"reason": "secret_rules_invalid"}, row["unsupported"])

    def test_scanner_failure_excludes_the_file(self):
        (self.cwd / "notes.txt").write_bytes(b"plain\n")
        # A scanner that cannot finish fails the whole capture closed.
        with patch("recovery_checkpoints._holds_credential", side_effect=OSError("scanner unavailable")):
            failed = self.capture()
        self.assertEqual(("failed", None), (failed["status"], failed["ref"]))
        real_open = os.open

        def failing_open(path, *args, **kw):
            if str(path).endswith("notes.txt"):
                raise PermissionError("denied")
            return real_open(path, *args, **kw)
        with patch.object(rc.os, "open", side_effect=failing_open):
            row = self.capture()
        self.assertEqual("incomplete", row["status"])
        self.assertIn({"path": "notes.txt", "reason": "scan_failed"}, row["exclusions"])
        self.assertEqual(b"plain\n", (self.cwd / "notes.txt").read_bytes())

    def test_secret_path_matching(self):
        patterns = rc.DEFAULT_SECRET_PATHS
        for path in (".env", "app/.env.production", "x/y.KEY", "home/.aws/credentials",
                     "id_ed25519.pub", "nested/credentials.json", ".npmrc"):
            with self.subTest(path=path):
                self.assertIsNotNone(rc.secret_path(path, patterns))
        for path in (".env.example", "app/.env.sample", "src/keys.py", "aws/credentials.md"):
            with self.subTest(path=path):
                self.assertIsNone(rc.secret_path(path, patterns))


class SubmoduleTests(RepositoryCase):
    def test_gitlink_is_captured_and_dirty_submodule_is_reported(self):
        sub = self.cwd / "sub"
        sub.mkdir()
        for args in (("init", "-q"), ("config", "user.email", "s@example.invalid"),
                     ("config", "user.name", "S"), ("commit", "-q", "--allow-empty", "-m", "s")):
            subprocess.run(["git", *args], cwd=sub, check=True, capture_output=True)
        sub_head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=sub, capture_output=True,
                                  text=True, check=True).stdout.strip()
        self.git("update-index", "--add", "--cacheinfo", f"160000,{sub_head},sub")
        self.git("commit", "-qm", "gitlink")
        (sub / "dirty.txt").write_bytes(b"dirty\n")
        row = self.capture()
        self.assertEqual("incomplete", row["status"])
        self.assertIn({"path": "sub", "reason": "dirty_submodule"}, row["unsupported"])
        self.assertIn(f"160000 commit {sub_head}\tsub", self.git("ls-tree", row["worktree_tree"]))
        self.assertEqual(b"dirty\n", (sub / "dirty.txt").read_bytes())


class AdoptionTests(RepositoryCase):
    def adopt(self, row, fingerprint, stage="resolve"):
        return self.store.adopt(str(self.cwd), row["id"], confirm_fingerprint=fingerprint,
                                operator="operator-login", operator_source="code_host_login",
                                cycle="operator-1", stage=stage)

    def test_adoption_is_explicit_bound_single_use_and_preserves_the_original(self):
        row = self.capture(kind="baseline")
        (self.cwd / "two.txt").write_bytes(b"edit after the checkpoint\n")
        self.assertEqual("fingerprint_changed", self.store.verify(str(self.cwd), row)["state"])
        current = self.fingerprint()
        with self.assertRaisesRegex(rc.RecoveryError, "no longer"):
            self.adopt(row, "0" * 64)
        adoption = self.adopt(row, current)
        self.assertEqual("operator_adopted", adoption["provenance"])
        original = self.store.get(row["id"])
        assert original is not None
        self.assertEqual(row["fingerprint"], original["fingerprint"])
        adopted = self.store.get(adoption["adopted_checkpoint_id"])
        assert adopted is not None
        self.assertEqual(("operator_adopted", current), (adopted["kind"], adopted["fingerprint"]))
        workspace = ex._workspace_fingerprint(str(self.cwd))
        match = self.store.match_adoption(repo="owner/repo", task="503", stage="resolve", change_request=None,
                                          workspace=workspace)
        assert match is not None
        source = self.cwd / "two.txt"
        source.write_bytes(b"edit after inspection\n")
        with self.assertRaisesRegex(rc.RecoveryError, "changed after"):
            self.store.consume_adoption(match, by="attempt-x")
        source.write_bytes(b"edit after the checkpoint\n")
        self.store.consume_adoption(match, by="attempt-1")
        with self.assertRaisesRegex(rc.RecoveryError, "already used"):
            self.store.consume_adoption(match, by="attempt-2")
        self.assertIsNone(self.store.match_adoption(repo="owner/repo", task="503",
                                                    stage="resolve", change_request=None, workspace=workspace))
        with self.assertRaisesRegex(rc.RecoveryError, "already adopted"):
            self.adopt(row, current)
        self.assertIsNone(self.store.match_adoption(repo="other/repo", task="503",
                                                    stage="resolve", change_request=None, workspace=workspace))

    def test_adoption_matches_only_the_named_stage(self):
        row = self.capture(kind="baseline")
        (self.cwd / "two.txt").write_bytes(b"inspected edit\n")
        self.adopt(row, self.fingerprint(), stage="implement")
        workspace = ex._workspace_fingerprint(str(self.cwd))
        self.assertIsNone(self.store.match_adoption(
            repo="owner/repo", task="503", stage="resolve", change_request=None, workspace=workspace))
        self.assertIsNotNone(self.store.match_adoption(
            repo="owner/repo", task="503", stage="implement", change_request=None, workspace=workspace))

    def test_adoption_refuses_secret_content(self):
        row = self.capture(kind="baseline")
        (self.cwd / "leak.txt").write_bytes(f"{TOKEN}\n".encode())
        with self.assertRaisesRegex(rc.RecoveryError, "completely"):
            self.adopt(row, self.fingerprint())
        self.assertEqual([], self.rows("recovery_adoptions"))

    def test_cli_adopt_inspect_discard_and_help(self):
        row = self.capture(kind="baseline")
        (self.cwd / "two.txt").write_bytes(b"operator inspected this\n")
        base = ["--database", self.store.path]
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(0, rc.main(base + ["inspect", "--checkpoint", row["id"], "--cwd", str(self.cwd)]))
        inspected = json.loads(output.getvalue())
        self.assertEqual("fingerprint_changed", inspected["verification"]["state"])
        current = inspected["verification"]["current_fingerprint"]
        with redirect_stdout(StringIO()):
            self.assertEqual(0, rc.main(base + ["adopt", "--checkpoint", row["id"], "--cwd", str(self.cwd),
                                                "--confirm-fingerprint", current, "--stage", "resolve"],
                                        identity=lambda: ("operator-login", "code_host_login")))
        adoption = self.rows("recovery_adoptions")[0]
        self.assertEqual(("operator-login", "code_host_login"),
                         (adoption["operator"], adoption["operator_source"]))
        with redirect_stdout(StringIO()):
            self.assertEqual(0, rc.main(base + ["discard", "--checkpoint", row["id"]],
                                        identity=lambda: ("operator-login", "code_host_login")))
        self.assertEqual("discarded", self.store.get(row["id"])["lifecycle"])
        for command in ("list", "inspect", "restore", "adopt", "discard", "prune", "unlock"):
            done = subprocess.run([sys.executable, str(SCRIPTS / "recovery_checkpoints.py"),
                                   "--database", self.store.path,
                                   command, "--help"], capture_output=True, text=True)
            self.assertEqual(0, done.returncode, done.stderr)


class RetentionTests(RepositoryCase):
    def test_interrupted_checkpoint_requires_explicit_prune_after_consumption(self):
        self.edit()
        row = self.capture(kind="interrupted")
        self.assertEqual([], self.store.prune(dry_run=True))
        self.store.consume(repo="owner/repo", task="503", workspace=row["workspace"])
        self.assertEqual([], self.store.prune(dry_run=True))
        self.store.mark_cycle_terminal(row["cycle_id"])
        self.assertEqual([row["id"]], [item["id"] for item in self.store.prune(dry_run=True)])
        self.assertIn(row["ref"], self.git("for-each-ref", "refs/code-cycle/"))
        self.assertEqual("pruned", self.store.prune()[0]["action"])
        self.assertNotIn(row["ref"], self.git("for-each-ref", "refs/code-cycle/"))

    def test_prune_is_lifecycle_based_dry_run_and_idempotent(self):
        self.edit()
        active = self.capture(kind="baseline", cycle="cycle-active")
        (self.cwd / "two.txt").write_bytes(b"next\n")
        consumed = self.capture(cycle="cycle-done", attempt="attempt-2")
        self.assertEqual([], self.store.prunable())
        self.store.consume(repo="owner/repo", task="503", workspace=active["workspace"])
        # Consumed, but its cycle is not terminal yet.
        self.assertEqual([], self.store.prunable())
        self.store.mark_cycle_terminal("cycle-done")
        self.assertEqual([consumed["id"]], [row["id"] for row in self.store.prunable()])
        dry = self.store.prune(dry_run=True)
        self.assertEqual([{"id": consumed["id"], "ref": consumed["ref"], "action": "would_prune"}], dry)
        self.assertIn(consumed["ref"], self.git("for-each-ref", "refs/code-cycle/"))
        # An interrupted prune: the ref is gone, the row not yet marked.
        self.git("update-ref", "-d", consumed["ref"])
        self.assertEqual("already_absent", self.store.prune()[0]["action"])
        self.assertEqual([], self.store.prune())
        row = self.store.get(consumed["id"])
        assert row is not None
        self.assertIsNotNone(row["pruned_at"])
        self.assertEqual(consumed["fingerprint"], row["fingerprint"])
        self.assertIn(active["ref"], self.git("for-each-ref", "refs/code-cycle/"))

    def test_active_dependents_and_failed_checkpoints_are_kept(self):
        parent = self.capture(kind="baseline", cycle="cycle-a")
        self.store.discard(parent["id"], operator="operator-login")
        (self.cwd / "one.txt").write_bytes(b"child\n")
        child = self.capture(cycle="cycle-b")
        self.assertEqual(parent["id"], child["parent_id"])
        self.assertEqual([], self.store.prunable())
        self.store.discard(child["id"], operator="operator-login")
        self.assertEqual({parent["id"], child["id"]}, {row["id"] for row in self.store.prunable()})
        with patch("recovery_checkpoints._capture_content", side_effect=rc.RecoveryError("boom")):
            failed = self.capture(cycle="cycle-c")
        self.assertEqual("failed", failed["status"])
        self.assertNotIn(failed["id"], {row["id"] for row in self.store.prunable()})

    def test_moved_ref_is_not_deleted(self):
        row = self.capture(kind="baseline", cycle="cycle-x")
        self.store.discard(row["id"], operator="operator-login")
        self.git("update-ref", row["ref"], self.git("commit-tree", "-m", "other", "HEAD^{tree}"))
        self.assertEqual("skipped_moved", self.store.prune()[0]["action"])
        self.assertIn(row["ref"], self.git("for-each-ref", "refs/code-cycle/"))


class WriterLockTests(RepositoryCase):
    def test_same_process_cannot_replace_or_release_another_instances_lock(self):
        first = rc.WriterLock(str(self.cwd), {"cycle": "first"}).acquire()
        self.addCleanup(first.release)
        other = rc.WriterLock(str(self.cwd), {"cycle": "other"})
        before = Path(first.path).read_bytes()
        with self.assertRaises(rc.ConcurrentWriter):
            other.acquire()
        other.release()
        self.assertEqual(before, Path(first.path).read_bytes())

    def test_racing_stale_reclaim_does_not_evict_a_live_writer(self):
        lock = rc.WriterLock(str(self.cwd), {})
        Path(lock.path).write_text(json.dumps({"pid": 0, "host": lock.owner["host"]}))
        script = (
            "import sys\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "import recovery_checkpoints as rc\n"
            "lock = rc.WriterLock(sys.argv[1], {})\n"
            "if sys.argv[2] == 'pause':\n"
            "    holder = lock.holder\n"
            "    def paused():\n"
            "        value = holder()\n"
            "        print('stale-read', flush=True)\n"
            "        sys.stdin.readline()\n"
            "        return value\n"
            "    lock.holder = paused\n"
            "try:\n"
            "    lock.acquire()\n"
            "except rc.ConcurrentWriter:\n"
            "    print('rejected', flush=True)\n"
            "else:\n"
            "    print('acquired', flush=True)\n"
            "    sys.stdin.readline()\n"
            "    lock.release()\n")
        first = subprocess.Popen([sys.executable, "-c", script, str(self.cwd), "pause"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True)
        def cleanup():
            if first.poll() is None:
                first.kill()
            first.communicate()
        self.addCleanup(cleanup)
        assert first.stdout is not None and first.stdin is not None
        self.assertEqual("stale-read", first.stdout.readline().strip())
        # A second process races while the first has inspected the dead holder.
        second = subprocess.run([sys.executable, "-c", script, str(self.cwd), "race"],
                                input="\n", capture_output=True, text=True, timeout=15)
        self.assertEqual(0, second.returncode, second.stderr)
        self.assertEqual("rejected", second.stdout.strip())
        first.stdin.write("\n")
        first.stdin.flush()
        self.assertEqual("acquired", first.stdout.readline().strip())
        first.kill()
        first.communicate()
        # Process death released its guard. Mark the record dead portably: an
        # open Windows process handle keeps a killed PID looking alive.
        Path(lock.path).write_text(json.dumps({"pid": 0, "host": lock.owner["host"]}))
        recovered = lock.acquire()
        self.addCleanup(recovered.release)
        self.assertIsNotNone(recovered.reclaimed)

    def test_second_toolkit_writer_is_refused_and_stale_lock_reclaimed(self):
        first = rc.WriterLock(str(self.cwd), {"cycle": "cycle-1", "attempt": "attempt-1"}).acquire()
        self.addCleanup(first.release)
        other = rc.WriterLock(str(self.cwd), {"cycle": "cycle-2"})
        with open(other.path, "w", encoding="utf-8") as handle:
            json.dump({"pid": 999_999_999 if os.name != "nt" else 4, "host": other.owner["host"],
                       "cycle": "cycle-1"}, handle)
        if os.name != "nt":
            # A dead holder on this host is reclaimed and its record kept.
            other.acquire()
            assert other.reclaimed is not None
            self.assertTrue(os.path.exists(other.reclaimed["evidence"]))
            other.release()
        live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(live.wait)
        self.addCleanup(live.kill)
        with open(other.path, "w", encoding="utf-8") as handle:
            json.dump({"pid": live.pid, "host": other.owner["host"], "cycle": "cycle-1"}, handle)
        with self.assertRaisesRegex(rc.ConcurrentWriter, "another toolkit writer"):
            rc.WriterLock(str(self.cwd), {"cycle": "cycle-3"}).acquire()
        with open(other.path, "w", encoding="utf-8") as handle:
            handle.write("not json")
        with self.assertRaisesRegex(rc.ConcurrentWriter, "unreadable"):
            rc.WriterLock(str(self.cwd), {"cycle": "cycle-3"}).acquire()
        os.remove(other.path)

    def test_no_worktree_has_no_lock_and_no_checkpoint(self):
        plain = self.root / "plain"
        plain.mkdir()
        self.assertIsNone(rc.worktree_root(str(plain)))
        with self.assertRaises(rc.RecoveryError):
            rc.WriterLock(str(plain), {})
        with self.assertRaises(rc.RecoveryError):
            self.store.capture(str(plain), kind="baseline", **SCOPE)


if __name__ == "__main__":
    unittest.main()
