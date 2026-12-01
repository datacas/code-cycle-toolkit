"""Durable, scoped recovery checkpoints for interrupted writing stages (#503).

A checkpoint records the exact staged, unstaged and eligible untracked state of
a worktree as ordinary Git objects, reachable from a private ref under
``refs/code-cycle/recovery/``. Its metadata lives in the telemetry store next
to the dispatch-attempt history, bound to repository, task, change request,
cycle, stage, attempt, workspace, branch and HEAD.

Durability order: an intent row (``pending``) is written before any object,
objects are written next, the private ref is created only after every object
exists, and the row becomes ``complete`` only after the ref. A crash between
two steps leaves a state ``reconcile_pending`` can finish or mark ``failed``;
repeating a capture of the same content returns the same checkpoint.

The worktree, the real index and the branch are never modified by a capture.
Secrets and ignored files are never captured: a path matching the versioned
exclusion list, or content holding a known credential format, stays out of the
object store and only its path and reason code are recorded. A checkpoint
that had to exclude relevant content, or could not represent it, is
``incomplete`` and is never used for an automatic handoff.

Locks coordinate toolkit writers only. They cannot establish who made an edit
against an arbitrary external writer, and nothing here claims they do.
"""
from __future__ import annotations

import argparse
import errno
import fnmatch
import getpass
import hashlib
import json
import os
import posixpath
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

SCHEMA_VERSION = 1
SECRET_RULES_VERSION = 1
REF_PREFIX = "refs/code-cycle/recovery/"
MESSAGE_TITLE = "code-cycle recovery checkpoint"
LOCK_NAME = "code-cycle-writer.lock"
# Windows byte-range locks do not serialize threads in the same process.
_WRITER_THREAD_LOCK = threading.Lock()
#: The largest file whose content is scanned; a larger one is excluded, so the
#: scan fails closed rather than capturing what it could not read.
MAX_SCAN_BYTES = 32 << 20

#: Versioned default secret-path exclusions. A repository adds its own with
#: ``code_cycle.recovery.secret_paths``; it can never remove one of these.
DEFAULT_SECRET_PATHS = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx",
    "id_rsa*", "id_ed25519*", "id_ecdsa*", "id_dsa*",
    ".npmrc", ".netrc", "_netrc", ".pypirc", ".git-credentials",
    ".aws/credentials", "credentials.json", "secrets.json",
)
#: Templates that name no secret and are captured like any other file.
SECRET_TEMPLATE_EXCEPTIONS = (".env.example", ".env.sample", ".env.template", ".env.dist")

#: Reason codes recorded for content left out of a checkpoint.
RELEVANT_EXCLUSIONS = frozenset({
    "secret_path", "secret_content", "scan_failed", "special_file",
})

SCHEMA = """
CREATE TABLE IF NOT EXISTS recovery_checkpoints (
 id TEXT PRIMARY KEY, schema_version INTEGER NOT NULL,
 repo_id TEXT NOT NULL, task_id TEXT NOT NULL, change_request_id TEXT,
 cycle_id TEXT NOT NULL, stage TEXT NOT NULL, attempt_id TEXT,
 workspace TEXT NOT NULL, branch TEXT, head TEXT, kind TEXT NOT NULL,
 parent_id TEXT, rules_digest TEXT, status TEXT NOT NULL,
 lifecycle TEXT NOT NULL DEFAULT 'active', ref TEXT, commit_sha TEXT,
 index_tree TEXT, worktree_tree TEXT, fingerprint TEXT, content_digest TEXT,
 exclusions TEXT, unsupported TEXT, duplicate_of TEXT, operator TEXT,
 created_at TEXT NOT NULL, completed_at TEXT, consumed_at TEXT,
 discarded_at TEXT, cycle_terminal_at TEXT, pruned_at TEXT
);
CREATE INDEX IF NOT EXISTS recovery_checkpoints_scope
 ON recovery_checkpoints(repo_id, task_id, workspace);
CREATE TABLE IF NOT EXISTS recovery_adoptions (
 id TEXT PRIMARY KEY, checkpoint_id TEXT NOT NULL, adopted_checkpoint_id TEXT NOT NULL,
 repo_id TEXT NOT NULL, task_id TEXT NOT NULL, change_request_id TEXT,
 cycle_id TEXT NOT NULL, stage TEXT NOT NULL, attempt_id TEXT,
 workspace TEXT NOT NULL, head TEXT NOT NULL, fingerprint TEXT NOT NULL,
 operator TEXT NOT NULL, operator_source TEXT NOT NULL, adopted_at TEXT NOT NULL,
 consumed_at TEXT, consumed_by TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS recovery_adoption_once
 ON recovery_adoptions(checkpoint_id, fingerprint);
"""


class RecoveryError(ValueError):
    """A recovery operation that cannot proceed; the worktree is untouched."""


class ConcurrentWriter(RecoveryError):
    """Another toolkit writer holds this worktree."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# -- Git -----------------------------------------------------------------------

_DURABLE = ("-c", "core.fsync=committed", "-c", "core.fsyncMethod=fsync")
_IDENTITY = {
    "GIT_AUTHOR_NAME": "Code Cycle recovery", "GIT_AUTHOR_EMAIL": "recovery@code-cycle.invalid",
    "GIT_COMMITTER_NAME": "Code Cycle recovery", "GIT_COMMITTER_EMAIL": "recovery@code-cycle.invalid",
}


def _git(cwd: str, *args: str, env: dict | None = None, input: bytes | None = None,
         check: bool = True) -> subprocess.CompletedProcess:
    environment = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C",
                   "GIT_LITERAL_PATHSPECS": "1", **(env or {})}
    done = subprocess.run(["git", *_DURABLE, *args], cwd=cwd, env=environment, input=input,
                          capture_output=True, timeout=120)
    if check and done.returncode:
        raise RecoveryError(f"git {args[0]} failed: "
                            f"{done.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return done


def _out(cwd: str, *args: str, env: dict | None = None, input: bytes | None = None) -> str:
    return _git(cwd, *args, env=env, input=input).stdout.decode("utf-8", "surrogateescape").strip()


def worktree_root(cwd: str | None) -> str | None:
    """The worktree's top level, or None when `cwd` is not inside one."""
    if not cwd or not os.path.isdir(cwd):
        return None
    try:
        done = _git(cwd, "rev-parse", "--show-toplevel", check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode:
        return None
    root = done.stdout.decode("utf-8", "surrogateescape").strip()
    return os.path.realpath(root) if root else None


def _head(root: str) -> str | None:
    done = _git(root, "rev-parse", "--verify", "-q", "HEAD^{commit}", check=False)
    if done.returncode:
        return None
    return done.stdout.decode().strip() or None


def _git_path(root: str, name: str) -> str:
    path = _out(root, "rev-parse", "--git-path", name)
    return path if os.path.isabs(path) else os.path.join(root, path)


def is_ancestor(root: str, older: str | None, newer: str | None) -> bool:
    if not older or not newer:
        return False
    if older == newer:
        return True
    return _git(root, "merge-base", "--is-ancestor", older, newer, check=False).returncode == 0


def fingerprint(root: str, *, include_staged: bool = True) -> dict | None:
    """Hash the workspace including the on-disk bytes of staged-only files."""
    from executors import _workspace_fingerprint
    try:
        return _workspace_fingerprint(root, include_staged=include_staged)
    except Exception:
        return None


# -- secret rules -------------------------------------------------------------

def secret_rules(root: str) -> tuple[tuple[str, ...], str | None]:
    """Default exclusions plus the repository's additions, and any failure.

    A configuration that cannot be read or has the wrong shape is a failure:
    the capture then fails closed instead of running with fewer exclusions
    than the repository declared.
    """
    patterns = list(DEFAULT_SECRET_PATHS)
    config = Path(root) / ".code-cycle.yml"
    if not config.is_file():
        return tuple(patterns), None
    try:
        import yaml
    except ImportError:
        return tuple(patterns), "secret_rules_unreadable"
    try:
        data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    except Exception:
        return tuple(patterns), "secret_rules_unreadable"
    recovery = ((data.get("code_cycle") or {}) if isinstance(data, dict) else {})
    recovery = recovery.get("recovery") if isinstance(recovery, dict) else None
    if recovery is None:
        return tuple(patterns), None
    extra = recovery.get("secret_paths") if isinstance(recovery, dict) else None
    if extra is None:
        return tuple(patterns), None
    if not isinstance(extra, list) or not all(isinstance(item, str) and item.strip() for item in extra):
        return tuple(patterns), "secret_rules_invalid"
    patterns.extend(item.strip() for item in extra)
    return tuple(dict.fromkeys(patterns)), None


def rules_digest(patterns: Iterable[str]) -> str:
    encoded = json.dumps([SECRET_RULES_VERSION, sorted(patterns), list(SECRET_TEMPLATE_EXCEPTIONS)])
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def secret_path(path: str, patterns: Iterable[str]) -> str | None:
    """The pattern that excludes `path`, or None. Case-insensitive on purpose."""
    path = path.replace("\\", "/").rstrip("/").lower()
    name = posixpath.basename(path)
    if name in SECRET_TEMPLATE_EXCEPTIONS:
        return None
    for pattern in patterns:
        lowered = pattern.replace("\\", "/").lower()
        if "/" in lowered:
            if fnmatch.fnmatchcase(path, lowered) or fnmatch.fnmatchcase(path, "*/" + lowered):
                return pattern
        elif fnmatch.fnmatchcase(name, lowered):
            return pattern
    return None


def _holds_credential(data: bytes) -> bool:
    from cycle_journal import contains_credential
    return contains_credential(data.decode("latin-1"))


# -- status --------------------------------------------------------------------

def _status(root: str) -> list[dict]:
    raw = _git(root, "status", "--porcelain=v2", "-z", "--untracked-files=all",
               "--ignore-submodules=none", "--no-renames").stdout
    fields = raw.split(b"\0")
    entries, index = [], 0
    while index < len(fields):
        item = fields[index].decode("utf-8", "surrogateescape")
        index += 1
        if not item:
            continue
        kind = item[0]
        if kind == "?":
            entries.append({"kind": "untracked", "path": item[2:]})
        elif kind == "1":
            parts = item.split(" ", 8)
            entries.append({"kind": "changed", "xy": parts[1], "sub": parts[2],
                            "mode_index": parts[4], "mode_worktree": parts[5],
                            "hash_index": parts[7], "path": parts[8]})
        elif kind == "2":
            parts = item.split(" ", 9)
            index += 1  # the original path follows; renames are disabled above
            entries.append({"kind": "changed", "xy": parts[1], "sub": parts[2],
                            "mode_index": parts[4], "mode_worktree": parts[5],
                            "hash_index": parts[7], "path": parts[9]})
        elif kind == "u":
            entries.append({"kind": "unmerged", "path": item.split(" ", 10)[10]})
    return entries


# -- capture -------------------------------------------------------------------

def _connect(path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path), timeout=10)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def _rows(rows) -> list[dict]:
    return [cast_row(_row(row)) for row in rows]


def _row(row) -> dict | None:
    if row is None:
        return None
    value = dict(row)
    for key in ("exclusions", "unsupported"):
        try:
            value[key] = json.loads(value[key]) if value.get(key) else []
        except ValueError:
            value[key] = None
    return value


class Checkpoints:
    """The checkpoint ledger in the telemetry store, and its Git content."""

    def __init__(self, path):
        self.path = str(path)

    def connect(self) -> sqlite3.Connection:
        return _connect(self.path)

    def _exists(self) -> bool:
        if not os.path.exists(self.path):
            return False
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            return connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recovery_checkpoints'"
            ).fetchone() is not None

    # -- reads ----------------------------------------------------------------

    def get(self, checkpoint_id: str) -> dict | None:
        if not self._exists():
            return None
        with closing(self.connect()) as connection:
            return _row(connection.execute(
                "SELECT * FROM recovery_checkpoints WHERE id=?", (checkpoint_id,)).fetchone())

    def list(self, *, repo: str, task: str | None = None) -> list[dict]:
        if not self._exists():
            return []
        query, values = "SELECT * FROM recovery_checkpoints WHERE repo_id=?", [repo]
        if task is not None:
            query += " AND task_id=?"
            values.append(task)
        with closing(self.connect()) as connection:
            return _rows(connection.execute(query + " ORDER BY rowid", values))

    def latest(self, *, repo: str, task: str, workspace: str,
               statuses: tuple[str, ...] = ("complete",)) -> dict | None:
        if not self._exists():
            return None
        marks = ",".join("?" for _ in statuses)
        with closing(self.connect()) as connection:
            return _row(connection.execute(
                f"SELECT * FROM recovery_checkpoints WHERE repo_id=? AND task_id=? AND workspace=? "
                f"AND status IN ({marks}) AND lifecycle='active' AND duplicate_of IS NULL "
                f"ORDER BY rowid DESC LIMIT 1",
                (repo, task, workspace, *statuses)).fetchone())

    # -- capture --------------------------------------------------------------

    def capture(self, cwd: str, *, repo: str, task: str, cycle: str, stage: str,
                kind: str, attempt: str | None = None,
                change_request: str | None = None) -> dict:
        """Record the worktree's exact state; return the checkpoint row.

        Never raises for the worktree's content: what cannot be captured makes
        the checkpoint `incomplete` and is named. Raises RecoveryError only
        when there is no Git worktree to checkpoint or the store is unusable.
        """
        root = worktree_root(cwd)
        if root is None:
            raise RecoveryError("no Git worktree to checkpoint")
        head = _head(root)
        branch = _git(root, "symbolic-ref", "-q", "HEAD", check=False).stdout.decode().strip() or None
        patterns, rules_failure = secret_rules(root)
        checkpoint_id = f"checkpoint-{uuid.uuid4().hex}"
        with closing(self.connect()) as connection, connection:
            parent = connection.execute(
                "SELECT id FROM recovery_checkpoints WHERE repo_id=? AND task_id=? AND workspace=? "
                "AND status='complete' AND duplicate_of IS NULL ORDER BY rowid DESC LIMIT 1",
                (repo, task, root)).fetchone()
            # The intent precedes every object this capture writes.
            connection.execute(
                "INSERT INTO recovery_checkpoints (id,schema_version,repo_id,task_id,"
                "change_request_id,cycle_id,stage,attempt_id,workspace,branch,head,kind,"
                "parent_id,rules_digest,status,created_at) VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?)",
                (checkpoint_id, SCHEMA_VERSION, repo, task, change_request, cycle, stage,
                 attempt, root, branch, head, kind, parent["id"] if parent else None,
                 rules_digest(patterns), _now()))
        try:
            content = _capture_content(root, head, patterns, rules_failure)
        except (OSError, subprocess.SubprocessError, RecoveryError) as error:
            self._finish(checkpoint_id, status="failed",
                         unsupported=[{"reason": "capture_failed",
                                       "detail": str(error)[:200]}])
            return cast_row(self.get(checkpoint_id))
        digest = _content_digest(head, content)
        scope = {"repo": repo, "task": task, "change_request": change_request,
                 "cycle": cycle, "stage": stage, "attempt": attempt, "workspace": root,
                 "branch": branch, "head": head, "kind": kind}
        with closing(self.connect()) as connection:
            duplicate = connection.execute(
                "SELECT id FROM recovery_checkpoints WHERE repo_id=? AND task_id=? AND workspace=? "
                "AND stage=? AND kind=? AND content_digest=? AND status IN ('complete','incomplete') "
                "AND IFNULL(attempt_id,'')=IFNULL(?,'') AND duplicate_of IS NULL "
                "AND lifecycle='active' AND id<>?",
                (repo, task, root, stage, kind, digest, attempt, checkpoint_id)).fetchone()
        if duplicate is not None:
            # The same logical capture again: one checkpoint, never two.
            self._finish(checkpoint_id, status="duplicate", duplicate_of=duplicate["id"])
            return cast_row(self.get(duplicate["id"]))
        status = "complete" if content["complete"] else "incomplete"
        commit = ref = None
        if content["index_tree"] and content["worktree_tree"]:
            metadata = {"schema_version": SCHEMA_VERSION, "id": checkpoint_id, **scope,
                        "index_tree": content["index_tree"],
                        "worktree_tree": content["worktree_tree"],
                        "content_digest": digest, "status": status,
                        "fingerprint": content["fingerprint"],
                        # Blobs are the files' exact bytes, except these paths.
                        "unfiltered": True, "filtered": content["filtered"],
                        "emulated_symlinks": content["emulated_symlinks"],
                        "fingerprint_includes_staged": True,
                        "exclusions": content["exclusions"],
                        "unsupported": content["unsupported"]}
            commit = _commit(root, head, content, metadata)
            ref = REF_PREFIX + checkpoint_id
            # Created, never moved: an existing ref of this name is an error.
            _git(root, "update-ref", "-m", MESSAGE_TITLE, ref, commit, "")
        elif status == "complete":
            status = "incomplete"
        self._finish(checkpoint_id, status=status, ref=ref, commit_sha=commit,
                     index_tree=content["index_tree"], worktree_tree=content["worktree_tree"],
                     fingerprint=content["fingerprint"], content_digest=digest,
                     exclusions=content["exclusions"], unsupported=content["unsupported"])
        return cast_row(self.get(checkpoint_id))

    def _finish(self, checkpoint_id: str, **fields: Any) -> None:
        values = {key: (json.dumps(value) if key in {"exclusions", "unsupported"} else value)
                  for key, value in fields.items()}
        if values.get("status") in {"complete", "incomplete", "failed", "duplicate"}:
            values["completed_at"] = _now()
        assignments = ",".join(f"{key}=?" for key in values)
        with closing(self.connect()) as connection, connection:
            connection.execute(f"UPDATE recovery_checkpoints SET {assignments} WHERE id=?",
                               (*values.values(), checkpoint_id))

    def reconcile_pending(self, cwd: str) -> list[dict]:
        """Finish or fail captures a crash left `pending`. Idempotent."""
        root = worktree_root(cwd)
        if root is None or not self._exists():
            return []
        with closing(self.connect()) as connection:
            pending = [dict(row) for row in connection.execute(
                "SELECT * FROM recovery_checkpoints WHERE workspace=? AND status='pending'",
                (root,))]
        settled = []
        for row in pending:
            ref = REF_PREFIX + row["id"]
            commit = _git(root, "rev-parse", "--verify", "-q", ref + "^{commit}",
                          check=False).stdout.decode().strip()
            metadata = _metadata(root, commit) if commit else None
            if metadata is not None and metadata.get("id") == row["id"]:
                unsupported = metadata.get("unsupported") or []
                if "fingerprint" not in metadata:
                    unsupported = [*unsupported, {"reason": "fingerprint_unrecorded"}]
                self._finish(row["id"], status=metadata.get("status", "incomplete"), ref=ref,
                             commit_sha=commit, index_tree=metadata.get("index_tree"),
                             worktree_tree=metadata.get("worktree_tree"),
                             content_digest=metadata.get("content_digest"),
                             fingerprint=metadata.get("fingerprint"),
                             exclusions=metadata.get("exclusions") or [], unsupported=unsupported)
            else:
                self._finish(row["id"], status="failed",
                             unsupported=[{"reason": "interrupted_before_ref"}])
            settled.append(cast_row(self.get(row["id"])))
        return settled

    # -- verification ----------------------------------------------------------

    def verify(self, cwd: str, row: dict, *, repo: str | None = None,
               task: str | None = None, change_request: str | None = None) -> dict:
        """What the checkpoint and the worktree say now. Never modifies either."""
        root = worktree_root(cwd)
        problems: list[str] = []
        if root is None:
            return {"state": "no_worktree", "problems": ["no_worktree"]}
        if row.get("schema_version") != SCHEMA_VERSION or row.get("exclusions") is None:
            problems.append("corrupt_metadata")
        if ((repo is not None and row.get("repo_id") != repo)
                or (task is not None and row.get("task_id") != task)
                or (change_request is not None and row.get("change_request_id") not in {None, change_request})
                or row.get("workspace") != root):
            problems.append("wrong_scope")
        if row.get("status") not in {"complete", "incomplete"}:
            problems.append(f"status_{row.get('status')}")
        commit = None
        if row.get("ref"):
            commit = _git(root, "rev-parse", "--verify", "-q", row["ref"] + "^{commit}",
                          check=False).stdout.decode().strip() or None
            if commit is None:
                problems.append("missing_ref")
            elif commit != row.get("commit_sha"):
                problems.append("corrupt_metadata")
        metadata = None
        if commit:
            metadata = _metadata(root, commit)
            if metadata is None or any(metadata.get(key) != row.get(column) for key, column in (
                    ("id", "id"), ("repo", "repo_id"), ("task", "task_id"),
                    ("stage", "stage"), ("head", "head"), ("workspace", "workspace"),
                    ("index_tree", "index_tree"), ("worktree_tree", "worktree_tree"))):
                problems.append("corrupt_metadata")
            elif "fingerprint" in metadata and metadata["fingerprint"] != row.get("fingerprint"):
                problems.append("corrupt_metadata")
            if _missing_objects(root, [row.get("index_tree"), row.get("worktree_tree")]):
                problems.append("missing_objects")
        current_head = _head(root)
        current = fingerprint(root)
        comparable = current
        if (metadata or {}).get("fingerprint_includes_staged") is not True:
            comparable = fingerprint(root, include_staged=False) if row.get("fingerprint") else None
        state = "matches"
        if current_head != row.get("head"):
            state = "head_changed"
            if is_ancestor(root, row.get("head"), current_head):
                state = "head_advanced"
        elif comparable is None or comparable["fingerprint"] != row.get("fingerprint"):
            state = "fingerprint_changed"
        return {"state": state if not problems else "integrity_failed",
                "workspace_state": state, "problems": sorted(set(problems)),
                "current_head": current_head,
                "current_fingerprint": current["fingerprint"] if current else None}

    # -- restore -------------------------------------------------------------

    def restore(self, cwd: str, row: dict) -> dict:
        """Recreate the checkpoint's index and worktree on a clean worktree.

        Refuses unless HEAD is the checkpoint's HEAD and nothing is changed,
        staged or untracked: a restore never overwrites or discards work.
        """
        root = worktree_root(cwd)
        if root is None:
            raise RecoveryError("no Git worktree to restore into")
        check = self.verify(root, row)
        if check["problems"]:
            raise RecoveryError("checkpoint integrity: " + ", ".join(check["problems"]))
        if _head(root) != row["head"]:
            raise RecoveryError("restore needs HEAD at the checkpoint's HEAD")
        if _status(root):
            raise RecoveryError("restore needs a clean worktree; nothing was changed")
        _git(root, "read-tree", "-m", "-u", row["head"], row["worktree_tree"])
        _git(root, "read-tree", row["index_tree"])
        metadata = _metadata(root, row["commit_sha"]) or {}
        _restore_exact(root, row["head"], row["index_tree"], row["worktree_tree"], metadata)
        after = fingerprint(root, include_staged=metadata.get("fingerprint_includes_staged") is True)
        return {"restored": row["id"], "fingerprint": after["fingerprint"] if after else None,
                "matches": bool(after and after["fingerprint"] == row["fingerprint"])}

    # -- lifecycle -------------------------------------------------------------

    def consume(self, *, repo: str, task: str, workspace: str | None) -> int:
        """Mark the active checkpoints of a scope consumed after a completed stage."""
        if workspace is None or not self._exists():
            return 0
        with closing(self.connect()) as connection, connection:
            return connection.execute(
                "UPDATE recovery_checkpoints SET lifecycle='consumed', consumed_at=? "
                "WHERE repo_id=? AND task_id=? AND workspace=? AND lifecycle='active' "
                "AND status IN ('complete','incomplete','duplicate')",
                (_now(), repo, task, workspace)).rowcount

    def mark_cycle_terminal(self, cycle: str) -> None:
        if not self._exists():
            return
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE recovery_checkpoints SET cycle_terminal_at=? "
                "WHERE cycle_id=? AND cycle_terminal_at IS NULL", (_now(), cycle))

    def discard(self, checkpoint_id: str, *, operator: str) -> dict:
        with closing(self.connect()) as connection, connection:
            updated = connection.execute(
                "UPDATE recovery_checkpoints SET lifecycle='discarded', discarded_at=?, operator=? "
                "WHERE id=? AND lifecycle='active'", (_now(), operator, checkpoint_id)).rowcount
        row = self.get(checkpoint_id)
        if row is None:
            raise RecoveryError("checkpoint not found")
        if not updated and row["lifecycle"] != "discarded":
            raise RecoveryError(f"checkpoint is {row['lifecycle']}, not active")
        return row

    def prunable(self, *, repo: str | None = None) -> list[dict]:
        """Unused content eligible for explicit pruning."""
        if not self._exists():
            return []
        query = ("SELECT c.* FROM recovery_checkpoints c WHERE c.pruned_at IS NULL "
                 "AND c.ref IS NOT NULL AND c.status IN ('complete','incomplete') AND ("
                 " c.lifecycle='discarded' OR (c.lifecycle='consumed' AND c.cycle_terminal_at IS NOT NULL))"
                 " AND NOT EXISTS (SELECT 1 FROM recovery_checkpoints d WHERE d.parent_id=c.id"
                 "  AND d.lifecycle='active' AND d.status IN ('complete','incomplete','pending'))"
                 " AND NOT EXISTS (SELECT 1 FROM recovery_adoptions a WHERE"
                 "  (a.checkpoint_id=c.id OR a.adopted_checkpoint_id=c.id) AND a.consumed_at IS NULL)")
        values: list[str] = []
        if repo is not None:
            query += " AND c.repo_id=?"
            values.append(repo)
        with closing(self.connect()) as connection:
            return _rows(connection.execute(query + " ORDER BY c.rowid", values))

    def prune(self, *, repo: str | None = None, dry_run: bool = False) -> list[dict]:
        """Delete prunable refs; keep every row, fingerprint and provenance.

        Ref first, row second: an interrupted prune leaves a row whose ref is
        already gone, and the next prune only records it. `update-ref -d` with
        the recorded commit refuses a ref that another writer moved.
        """
        candidates = self.prunable(repo=repo)
        if dry_run:
            return [{"id": row["id"], "ref": row["ref"], "action": "would_prune"} for row in candidates]
        pruned = []
        for row in candidates:
            root = row["workspace"]
            action = "pruned"
            if worktree_root(root) == root:
                current = _git(root, "rev-parse", "--verify", "-q", row["ref"],
                               check=False).stdout.decode().strip()
                if current and current != row["commit_sha"]:
                    pruned.append({"id": row["id"], "ref": row["ref"], "action": "skipped_moved"})
                    continue
                if current:
                    _git(root, "update-ref", "-d", row["ref"], row["commit_sha"])
                else:
                    action = "already_absent"
            else:
                action = "workspace_missing"
            with closing(self.connect()) as connection, connection:
                connection.execute(
                    "UPDATE recovery_checkpoints SET pruned_at=? WHERE id=? AND pruned_at IS NULL",
                    (_now(), row["id"]))
            pruned.append({"id": row["id"], "ref": row["ref"], "action": action})
        return pruned

    # -- adoption --------------------------------------------------------------

    def adopt(self, cwd: str, checkpoint_id: str, *, confirm_fingerprint: str, operator: str,
              operator_source: str, cycle: str, stage: str, attempt: str | None = None) -> dict:
        """An operator adopts the edits after a completed checkpoint.

        The fingerprint the operator inspected must still be the worktree's.
        The adopted state becomes a new checkpoint; the original stays as it
        was. Adoption is provenance, never authorship, approval or verification.
        """
        row = self.get(checkpoint_id)
        if row is None:
            raise RecoveryError("checkpoint not found")
        check = self.verify(cwd, row)
        if check["problems"]:
            raise RecoveryError("checkpoint integrity: " + ", ".join(check["problems"]))
        if row["status"] != "complete" or row["lifecycle"] != "active":
            raise RecoveryError("only an active complete checkpoint can anchor an adoption")
        current = fingerprint(row["workspace"])
        if current is None or current["fingerprint"] != confirm_fingerprint:
            raise RecoveryError("the inspected fingerprint is no longer the worktree's")
        adopted = self.capture(row["workspace"], repo=row["repo_id"], task=row["task_id"],
                               cycle=cycle, stage=stage, kind="operator_adopted",
                               attempt=attempt, change_request=row["change_request_id"])
        if adopted["status"] != "complete" or adopted.get("fingerprint") != confirm_fingerprint:
            raise RecoveryError("the adopted state could not be checkpointed completely: "
                                + json.dumps(adopted.get("exclusions") or adopted.get("unsupported")))
        adoption_id = f"adoption-{uuid.uuid4().hex}"
        try:
            with closing(self.connect()) as connection, connection:
                connection.execute(
                    "INSERT INTO recovery_adoptions (id,checkpoint_id,adopted_checkpoint_id,repo_id,"
                    "task_id,change_request_id,cycle_id,stage,attempt_id,workspace,head,fingerprint,"
                    "operator,operator_source,adopted_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (adoption_id, row["id"], adopted["id"], row["repo_id"], row["task_id"],
                     row["change_request_id"], cycle, stage, attempt, row["workspace"],
                     current["head"], confirm_fingerprint, operator, operator_source, _now()))
        except sqlite3.IntegrityError as error:
            raise RecoveryError("this fingerprint was already adopted for that checkpoint") from error
        return {"adoption_id": adoption_id, "checkpoint_id": row["id"],
                "adopted_checkpoint_id": adopted["id"], "fingerprint": confirm_fingerprint,
                "operator": operator, "operator_source": operator_source,
                "provenance": "operator_adopted"}

    def match_adoption(self, *, repo: str, task: str, stage: str, change_request: str | None,
                       workspace: dict | None) -> dict | None:
        """The unconsumed adoption that covers this exact worktree, if any."""
        if workspace is None or not self._exists():
            return None
        root = os.path.realpath(workspace["root"])
        with closing(self.connect()) as connection:
            rows = _rows(connection.execute(
                "SELECT * FROM recovery_adoptions WHERE repo_id=? AND task_id=? AND workspace=? "
                "AND stage=? AND head=? AND consumed_at IS NULL "
                "AND (change_request_id IS NULL OR change_request_id=?) ORDER BY rowid DESC",
                (repo, task, root, stage, workspace["head"], change_request)))
        return next((row for row in rows if self._adoption_matches(row)), None)

    def _adoption_matches(self, adoption: dict) -> bool:
        checkpoint = self.get(adoption["adopted_checkpoint_id"])
        if (not checkpoint or checkpoint["status"] != "complete"
                or checkpoint["lifecycle"] == "discarded"
                or checkpoint["stage"] != adoption["stage"]
                or checkpoint["head"] != adoption["head"]
                or checkpoint["fingerprint"] != adoption["fingerprint"]):
            return False
        state = self.verify(adoption["workspace"], checkpoint, repo=adoption["repo_id"],
                            task=adoption["task_id"], change_request=adoption["change_request_id"])
        return state["state"] == "matches"

    def consume_adoption(self, adoption: dict, *, by: str) -> None:
        """Single use, atomic, and re-checked against the worktree right now."""
        if not self._adoption_matches(adoption):
            raise RecoveryError("the worktree changed after the adoption")
        with closing(self.connect()) as connection, connection:
            updated = connection.execute(
                "UPDATE recovery_adoptions SET consumed_at=?, consumed_by=? "
                "WHERE id=? AND consumed_at IS NULL", (_now(), by, adoption["id"])).rowcount
        if updated != 1:
            raise RecoveryError("adoption already used")


def cast_row(row: dict | None) -> dict:
    if row is None:
        raise RecoveryError("checkpoint row disappeared")
    return row


def _content_digest(head: str | None, content: dict) -> str:
    encoded = json.dumps([head, content["index_tree"], content["worktree_tree"],
                          content["exclusions"], content["unsupported"], content["fingerprint"],
                          content.get("filtered"), content.get("emulated_symlinks")], sort_keys=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _capture_content(root: str, head: str | None, patterns: tuple[str, ...],
                     rules_failure: str | None) -> dict:
    """Trees for the staged and the worktree state, built in private indexes."""
    before = fingerprint(root)
    entries = _status(root)
    exclusions: list[dict] = []
    unsupported: list[dict] = []
    if rules_failure:
        unsupported.append({"reason": rules_failure})
    if any(entry["kind"] == "unmerged" for entry in entries):
        unsupported.extend({"path": entry["path"], "reason": "unmerged"}
                           for entry in entries if entry["kind"] == "unmerged")
        return {"index_tree": None, "worktree_tree": None, "exclusions": exclusions,
                "unsupported": unsupported, "complete": False,
                "fingerprint": before["fingerprint"] if before else None}
    revert: list[str] = []      # staged secret content, put back to HEAD's
    worktree: dict[str, tuple[str, str]] = {}
    regular: dict[str, tuple[str, bool]] = {}
    symlinks: list[str] = []
    zero = "0" * (len(head) if head else 40)
    filemode = None
    for entry in entries:
        path = entry["path"]
        if entry["kind"] == "untracked" and path.endswith("/"):
            unsupported.append({"path": path, "reason": "nested_repository"})
            continue
        sub = entry.get("sub", "N...")
        if sub.startswith("S") and (sub[2] != "." or sub[3] != "."):
            unsupported.append({"path": path, "reason": "dirty_submodule"})
        reason = "secret_path" if secret_path(path, patterns) else None
        staged = entry["kind"] == "changed" and entry["xy"][0] != "."
        if (reason is None and staged and entry["mode_index"] not in {"000000", "160000"}):
            blob = _git(root, "cat-file", "blob", entry["hash_index"], check=False)
            if blob.returncode:
                reason = "scan_failed"
            elif _holds_credential(blob.stdout):
                reason = "secret_content"
        if reason is not None:
            exclusions.append({"path": path, "reason": reason})
            if staged:
                revert.append(path)
            continue
        unstaged = entry["kind"] == "untracked" or entry["xy"][1] != "."
        full = os.path.join(root, path)
        if not unstaged:
            # Staged only: the index already holds it, cleaned. Its exact
            # bytes replace that blob when they are safe to store.
            mode = entry.get("mode_index")
            if mode and mode not in {"000000", "160000"} and _regular_file(full):
                regular[path] = (mode, False)
            continue
        if entry.get("mode_worktree") == "000000":
            # A directory can have replaced this path or one of its parents.
            # Git still reports the old entry as deleted in either case.
            worktree[path] = ("0", zero)
            continue
        try:
            info = os.lstat(full)
        except FileNotFoundError:
            worktree[path] = ("0", zero)
            continue
        except OSError:
            exclusions.append({"path": path, "reason": "scan_failed"})
            continue
        if stat.S_ISREG(info.st_mode):
            mode = entry.get("mode_worktree")
            if mode not in {"100644", "100755", "120000"}:
                # Git's porcelain does not give a mode for untracked paths.
                if filemode is None:
                    value = _git(root, "config", "--bool", "--get", "core.filemode", check=False)
                    if value.returncode not in {0, 1}:
                        raise RecoveryError("cannot determine Git file mode handling")
                    filemode = value.stdout.strip() != b"false"
                mode = "100755" if filemode and info.st_mode & stat.S_IXUSR else "100644"
            regular[path] = (mode, True)
        elif stat.S_ISLNK(info.st_mode):
            symlinks.append(path)
        elif stat.S_ISDIR(info.st_mode) and worktree_root(full) == os.path.realpath(full):
            sub_head = _head(full)
            if sub_head:
                worktree[path] = ("160000", sub_head)
            else:
                unsupported.append({"path": path, "reason": "submodule_head_missing"})
        else:
            exclusions.append({"path": path, "reason": "special_file"})
    scratch = tempfile.mkdtemp(prefix="code-cycle-checkpoint-")
    try:
        staged_index = os.path.join(scratch, "staged")
        real_index = _git_path(root, "index")
        if os.path.exists(real_index):
            shutil.copyfile(real_index, staged_index)
        staged_env = {"GIT_INDEX_FILE": staged_index}
        if revert:
            lines = []
            for path in revert:
                listed = _git(root, "ls-tree", "-z", head, "--", path).stdout if head else b""
                record = listed.split(b"\0")[0] if listed else b""
                if record:
                    meta, _, name = record.partition(b"\t")
                    mode, _, sha = meta.decode().split(" ")
                    lines.append(f"{mode} {sha}\t".encode() + name)
                else:
                    lines.append(f"0 {zero}\t".encode() + path.encode("utf-8", "surrogateescape"))
            _git(root, "update-index", "-z", "--index-info", env=staged_env,
                 input=b"\0".join(lines) + b"\0")
        index_tree = _out(root, "write-tree", env=staged_env)
        work_index = os.path.join(scratch, "worktree")
        if os.path.exists(staged_index):
            shutil.copyfile(staged_index, work_index)
        work_env = {"GIT_INDEX_FILE": work_index}
        filtered, emulated = _capture_worktree(root, work_env, worktree, regular, symlinks, exclusions)
        worktree_tree = _out(root, "write-tree", env=work_env)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    after = fingerprint(root)
    if before is None or after is None or before["fingerprint"] != after["fingerprint"]:
        unsupported.append({"reason": "changed_during_capture"})
    relevant = [item for item in exclusions if item["reason"] in RELEVANT_EXCLUSIONS]
    return {"index_tree": index_tree, "worktree_tree": worktree_tree,
            "filtered": filtered, "emulated_symlinks": emulated,
            "exclusions": exclusions, "unsupported": unsupported,
            "complete": not relevant and not unsupported,
            "fingerprint": after["fingerprint"] if after else None}


_FILE_MODES = {"100644", "100755"}
_SAFE_OPEN = (getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
              | getattr(os, "O_NONBLOCK", 0))


def _regular_file(full: str) -> bool:
    try:
        return stat.S_ISREG(os.lstat(full).st_mode)
    except OSError:
        return False


def _scan_regular(full: str) -> tuple[bytes, str | None]:
    """Read bounded plain-file bytes and validate the same bytes we may store."""
    if os.path.islink(full):
        return b"", "scan_failed"
    try:
        with os.fdopen(os.open(full, os.O_RDONLY | _SAFE_OPEN), "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SCAN_BYTES:
                return b"", "scan_failed"
            data = handle.read(MAX_SCAN_BYTES + 1)
    except OSError:
        return b"", "scan_failed"
    if len(data) > MAX_SCAN_BYTES:
        return b"", "scan_failed"
    if _holds_credential(data):
        return b"", "secret_content"
    return data, None


def _filtered_paths(root: str, env: dict, paths: list[str]) -> set[str]:
    """Find paths that must pass through Git's clean filter."""
    if not paths:
        return set()
    listed = _git(root, "check-attr", "-z", "--stdin", "--all", env=env,
                  input=b"\0".join(p.encode("utf-8", "surrogateescape") for p in paths) + b"\0"
                  ).stdout.split(b"\0")
    # check-attr uses the same spellings for attribute states and driver names.
    # Treat a configured driver with one of those names conservatively.
    # With --all Git omits unspecified attributes, so a literal
    # filter=unspecified is unambiguous.
    attribute_states = {b"unset", b"set"}
    config = _git(root, "config", "--name-only", "--null", "--get-regexp",
                  r"^filter\.(unset|set)\.(clean|process|smudge)$", check=False)
    if config.returncode not in {0, 1}:
        raise RecoveryError("cannot determine configured Git filters")
    configured = {key.split(b".")[1] for key in config.stdout.split(b"\0") if key}
    return {name.decode("utf-8", "surrogateescape")
            for name, attr, value in zip(listed[0::3], listed[1::3], listed[2::3])
            if attr == b"filter" and (value not in attribute_states or value in configured)}


def _capture_worktree(root: str, env: dict, entries: dict[str, tuple[str, str]],
                      regular: dict[str, tuple[str, bool]], symlinks: list[str],
                      exclusions: list[dict]) -> tuple[list[str], list[str]]:
    """Store scanned bytes directly. Git never reopens a path to hash it.

    The private index starts from the staged state. Git's clean filters retain
    control of their paths; other regular files keep their exact bytes.
    """
    driven = _filtered_paths(root, env, [path for path, (mode, _) in regular.items()
                                         if mode in _FILE_MODES])
    filtered: list[str] = []
    emulated: list[str] = []
    for path, (mode, unstaged) in regular.items():
        if mode == "120000":
            emulated.append(path)
        data, reason = _scan_regular(os.path.join(root, path))
        if reason:
            exclusions.append({"path": path, "reason": reason})
            if not unstaged and mode in _FILE_MODES:
                filtered.append(path)
            continue
        if path in driven:
            filtered.append(path)
            if not unstaged:
                continue
        conversion = f"--path={path}" if path in driven else "--no-filters"
        sha = _out(root, "hash-object", "-w", conversion, "--stdin", env=env, input=data)
        entries[path] = (mode, sha)
    for path in symlinks:
        try:
            target = os.fsencode(os.readlink(os.path.join(root, path)))
        except OSError:
            exclusions.append({"path": path, "reason": "scan_failed"})
            continue
        if _holds_credential(target):
            exclusions.append({"path": path, "reason": "secret_content"})
            continue
        sha = _out(root, "hash-object", "-w", "--no-filters", "--stdin", env=env, input=target)
        entries[path] = ("120000", sha)
    lines = [f"{mode} {sha}\t".encode() + path.encode("utf-8", "surrogateescape")
             for path, (mode, sha) in entries.items()]
    if lines:
        _git(root, "update-index", "-z", "--index-info", env=env, input=b"\0".join(lines) + b"\0")
    return sorted(filtered), sorted(emulated)


def _restore_exact(root: str, head: str, index_tree: str, tree: str, metadata: dict) -> None:
    """Give every restored file the checkpoint's exact bytes and link type.

    The checkout that recreated the worktree applies the repository's smudge
    side: `core.autocrlf` turns LF into CRLF, and `core.symlinks=false` writes
    a link as a file holding its target. Both are Git for Windows defaults. A
    link the platform refuses to create stays the file Git wrote.

    Covers every path the checkpoint captured: what differs from HEAD, and
    what differs from the staged state even when it equals HEAD. A blob the
    checkpoint did not store unfiltered keeps what Git checked out, and so
    does a file that cannot be rewritten: the caller's fingerprint comparison
    then reports the difference.
    """
    exact = metadata.get("unfiltered") is True
    kept = set(metadata.get("filtered") or [])
    emulated = set(metadata.get("emulated_symlinks") or [])
    captured: dict[bytes, tuple[str, str]] = {}
    for base in (head, index_tree):
        fields = _git(root, "diff-tree", "-r", "-z", "--no-renames", base, tree).stdout.split(b"\0")
        for meta, name in zip(fields[0::2], fields[1::2]):
            _old_mode, mode, _old_sha, sha, _status_code = meta.decode().lstrip(":").split(" ")
            captured[name] = (mode, sha)
    for name, (mode, sha) in captured.items():
        path = name.decode("utf-8", "surrogateescape")
        full = os.path.join(root, path)
        try:
            if mode in _FILE_MODES and exact and path not in kept and not os.path.islink(full):
                data = _git(root, "cat-file", "blob", sha).stdout
                with os.fdopen(os.open(full, os.O_RDWR | _SAFE_OPEN), "r+b") as handle:
                    if stat.S_ISREG(os.fstat(handle.fileno()).st_mode) and handle.read() != data:
                        handle.seek(0)
                        handle.write(data)  # in place: keep the file mode
                        handle.truncate()
            elif mode == "120000" and path in emulated and os.path.islink(full):
                target = _git(root, "cat-file", "blob", sha).stdout
                os.remove(full)
                with open(full, "xb") as handle:
                    handle.write(target)
            elif (mode == "120000" and path not in emulated
                  and os.path.isfile(full) and not os.path.islink(full)):
                target = _git(root, "cat-file", "blob", sha).stdout
                os.remove(full)
                try:
                    os.symlink(os.fsdecode(target), full)
                except (OSError, NotImplementedError):
                    with open(full, "xb") as handle:
                        handle.write(target)
        except OSError:
            continue


def _commit(root: str, head: str | None, content: dict, metadata: dict) -> str:
    message = f"{MESSAGE_TITLE} {metadata['id']}\n\n{json.dumps(metadata, sort_keys=True)}\n"
    parents = ["-p", head] if head else []
    index_commit = _out(root, "commit-tree", "--no-gpg-sign", content["index_tree"], *parents,
                        "-m", f"{MESSAGE_TITLE} index {metadata['id']}", env=_IDENTITY)
    # On standard input: the metadata can outgrow one command-line argument.
    return _out(root, "commit-tree", "--no-gpg-sign", content["worktree_tree"], *parents,
                "-p", index_commit, "-F", "-", env=_IDENTITY, input=message.encode("utf-8"))


def _metadata(root: str, commit: str) -> dict | None:
    done = _git(root, "cat-file", "commit", commit, check=False)
    if done.returncode:
        return None
    body = done.stdout.decode("utf-8", "replace").split("\n\n", 1)
    if len(body) != 2 or not body[1].startswith(MESSAGE_TITLE):
        return None
    try:
        value = json.loads(body[1].split("\n\n", 1)[1])
    except (IndexError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _missing_objects(root: str, trees: list[str | None]) -> bool:
    for tree in trees:
        if not tree:
            return True
        listing = _git(root, "ls-tree", "-r", "-t", "-z", tree, check=False)
        if listing.returncode:
            return True
        objects = []
        for record in listing.stdout.split(b"\0"):
            if not record:
                continue
            _mode, kind, sha = record.split(b"\t", 1)[0].decode().split(" ")
            if kind != "commit":    # gitlinks name another repository's commit
                objects.append(sha)
        if objects:
            check = _git(root, "cat-file", "--batch-check", input="\n".join(objects).encode() + b"\n",
                         check=False)
            if check.returncode or b" missing" in check.stdout:
                return True
    return False


# -- writer lock -----------------------------------------------------------------

def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":  # os.kill(pid, 0) would send CTRL_C_EVENT on Windows
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # type: ignore[attr-defined]
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)  # type: ignore[attr-defined]
            return True
        return ctypes.windll.kernel32.GetLastError() != 87  # type: ignore[attr-defined]
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class WriterLock:
    """One toolkit writer per worktree, recorded in the worktree's Git dir.

    It excludes other toolkit writers only. An editor, a shell or another tool
    can still change the worktree; the lock cannot detect or attribute that.
    """

    def __init__(self, cwd: str, owner: dict):
        root = worktree_root(cwd)
        if root is None:
            raise RecoveryError("no Git worktree to lock")
        self.root = root
        self.path = _git_path(root, LOCK_NAME)
        self.owner = {**owner, "pid": os.getpid(), "host": socket.gethostname(),
                      "acquired_at": _now(), "lock_id": uuid.uuid4().hex}
        self.held = False
        self.reclaimed: dict | None = None

    def holder(self) -> dict | None:
        try:
            with open(self.path, encoding="utf-8") as handle:
                value = json.load(handle)
            return value if isinstance(value, dict) else {"unreadable": True}
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return {"unreadable": True}

    @contextmanager
    def _guard(self, *, wait: bool = False) -> Iterator[None]:
        """Serialize changes to the replaceable lock record on a stable inode.

        Never unlink this guard: replacing it would let two processes lock
        different inodes. The OS releases the advisory lock on process death.
        """
        with _WRITER_THREAD_LOCK:
            descriptor = os.open(self.path + ".guard", os.O_CREAT | os.O_RDWR, 0o600)
            with os.fdopen(descriptor, "r+b") as handle:
                try:
                    if os.name == "nt":
                        import msvcrt
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
                except OSError as error:
                    if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise ConcurrentWriter(
                            f"another toolkit writer is updating the worktree lock; lock {self.path}") from error
                    raise
                try:
                    yield
                finally:
                    if os.name == "nt":
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def acquire(self) -> "WriterLock":
        with self._guard():
            return self._acquire_guarded()

    def _acquire_guarded(self) -> "WriterLock":
        for _ in range(2):
            try:
                descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                holder = self.holder()
                if holder is None:
                    continue
                stale = (not holder.get("unreadable")
                         and holder.get("host") == self.owner["host"]
                         and isinstance(holder.get("pid"), int) and not _alive(holder["pid"]))
                if not stale:
                    raise ConcurrentWriter(
                        "another toolkit writer holds this worktree: "
                        + json.dumps({key: holder.get(key) for key in
                                      ("pid", "host", "cycle", "attempt", "acquired_at", "unreadable")
                                      if key in holder})
                        + f"; lock {self.path}")
                # The dead owner's record is kept next to the lock as evidence.
                evidence = f"{self.path}.stale-{uuid.uuid4().hex[:8]}"
                try:
                    os.replace(self.path, evidence)
                except FileNotFoundError:
                    continue
                self.reclaimed = {**holder, "evidence": evidence}
                continue
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(self.owner, handle)
                handle.flush()
                os.fsync(handle.fileno())
            self.held = True
            return self
        raise ConcurrentWriter(f"the worktree lock could not be acquired; lock {self.path}")

    def release(self) -> None:
        if not self.held:
            return
        with self._guard(wait=True):
            holder = self.holder()
            if holder and holder.get("lock_id") == self.owner["lock_id"]:
                try:
                    os.remove(self.path)
                except FileNotFoundError:
                    pass
        self.held = False

    def unlock(self, confirm_pid: int) -> tuple[dict | None, str | None]:
        """Inspect and move a dead holder's record in one guarded operation."""
        with self._guard():
            holder = self.holder()
            if holder is None:
                return None, None
            if holder.get("pid") != confirm_pid and not holder.get("unreadable"):
                raise RecoveryError("the lock holder is not the confirmed process")
            if not holder.get("unreadable") and holder.get("host") == socket.gethostname() \
                    and _alive(int(holder.get("pid") or 0)):
                raise RecoveryError("the lock holder is still running")
            evidence = f"{self.path}.stale-{uuid.uuid4().hex[:8]}"
            os.replace(self.path, evidence)
            return holder, evidence


# -- operator CLI ------------------------------------------------------------------

def operator_identity(run: Callable = subprocess.run) -> tuple[str, str]:
    """Who runs the command: the code-host login when readable, else the OS user."""
    try:
        done = run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True, timeout=30)
        login = (done.stdout or "").strip()
        if done.returncode == 0 and re.fullmatch(r"[A-Za-z0-9-]{1,100}", login):
            return login, "code_host_login"
    except (OSError, subprocess.SubprocessError):
        pass
    return getpass.getuser(), "local_user"


def _journal(database: str, *, repo: str, task: str, status: str, correlation: dict) -> None:
    try:
        from cycle_journal import record_event
        record_event(database, repo_id=repo, task_id=task,
                     cycle_id=f"operator-{uuid.uuid4().hex}", kind="stage_result",
                     component="recovery", status=status, correlation=correlation)
    except Exception:
        pass


def main(argv: list[str] | None = None, *, identity: Callable[[], tuple[str, str]] = operator_identity) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--database", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="list checkpoints of a repository")
    listing.add_argument("--repo", required=True)
    listing.add_argument("--task")
    for name, text in (("inspect", "show a checkpoint, its integrity and the current fingerprint"),
                       ("restore", "recreate a checkpoint on a clean worktree at its HEAD"),
                       ("adopt", "adopt the edits after a completed checkpoint, once"),
                       ("discard", "mark an abandoned checkpoint discarded")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--checkpoint", required=True)
        if name != "discard":
            command.add_argument("--cwd", required=True)
        if name == "adopt":
            command.add_argument("--confirm-fingerprint", required=True)
            command.add_argument("--stage", required=True, choices=("implement", "resolve"))
    prune = commands.add_parser("prune", help="delete refs of consumed or discarded checkpoints")
    prune.add_argument("--repo")
    prune.add_argument("--dry-run", action="store_true")
    unlock = commands.add_parser("unlock", help="remove a stale toolkit writer lock")
    unlock.add_argument("--cwd", required=True)
    unlock.add_argument("--confirm-pid", required=True, type=int)
    args = parser.parse_args(argv)
    store = Checkpoints(args.database)
    try:
        if args.command == "list":
            print(json.dumps(store.list(repo=args.repo, task=args.task)))
            return 0
        if args.command == "prune":
            result = store.prune(repo=args.repo, dry_run=args.dry_run)
            if not args.dry_run and result:
                operator, source = identity()
                _journal(args.database, repo=args.repo or "-", task="-", status="pruned",
                         correlation={"operator": operator, "operator_source": source,
                                      "checkpoints": [item["id"] for item in result]})
            print(json.dumps(result))
            return 0
        if args.command == "unlock":
            lock = WriterLock(args.cwd, {})
            holder, evidence = lock.unlock(args.confirm_pid)
            if holder is None:
                print(json.dumps({"lock": lock.path, "action": "absent"}))
                return 0
            operator, source = identity()
            _journal(args.database, repo=str(holder.get("repo") or "-"),
                     task=str(holder.get("task") or "-"), status="unlocked",
                     correlation={"operator": operator, "operator_source": source,
                                  "lock": lock.path, "evidence": evidence,
                                  "pid": holder.get("pid"), "cycle": holder.get("cycle")})
            print(json.dumps({"lock": lock.path, "action": "unlocked", "evidence": evidence}))
            return 0
        row = store.get(args.checkpoint)
        if row is None:
            raise RecoveryError("checkpoint not found")
        if args.command == "inspect":
            store.reconcile_pending(args.cwd)
            row = cast_row(store.get(args.checkpoint))
            print(json.dumps({"checkpoint": row, "verification": store.verify(args.cwd, row),
                              "note": "inspection is not functional verification"}))
            return 0
        operator, source = identity()
        if args.command == "restore":
            result = store.restore(args.cwd, row)
        elif args.command == "discard":
            result = {"discarded": store.discard(args.checkpoint, operator=operator)["id"]}
        else:
            result = store.adopt(args.cwd, args.checkpoint,
                                 confirm_fingerprint=args.confirm_fingerprint,
                                 operator=operator, operator_source=source,
                                 cycle=f"operator-{uuid.uuid4().hex}", stage=args.stage)
        _journal(args.database, repo=row["repo_id"], task=row["task_id"], status=args.command,
                 correlation={"checkpoint_id": row["id"], "operator": operator,
                              "operator_source": source, **{key: value for key, value in result.items()
                                                            if isinstance(value, (str, bool))}})
        print(json.dumps({**result, "operator": operator, "at": _now()}))
        return 0
    except (RecoveryError, OSError, subprocess.SubprocessError, sqlite3.Error) as error:
        print(f"recovery refused: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
