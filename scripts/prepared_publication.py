"""Publish a verified resolution without running an editing agent."""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import cycle_journal
from cycle_history import CycleHistoryStore, HistoryError, restore_plan
from dependency_setup import sandbox_command
from execution_plan import ExecutionState
from publication import SHA, safe_error
from stage_permissions import GH_CREDENTIAL_STORE

PREPARED = "prepared_resolution"
UPLOAD = "prepared_resolution_upload"
PreparedScope = tuple[str, str, str, str]


def workspace_key(cwd: str) -> str:
    return hashlib.sha256(os.fsencode(Path(cwd).resolve())).hexdigest()


def ref_key(ref: str) -> str:
    return hashlib.sha256(os.fsencode(ref)).hexdigest()


def matches_checkout(candidate: dict, cwd: str, branch: str) -> bool:
    recorded = candidate.get("branch_sha256")
    branch_matches = recorded == ref_key(branch) if recorded is not None else candidate.get("branch") == branch
    return bool(branch and branch_matches and candidate.get("workspace") == workspace_key(cwd))


def latest_preparation(rows: list[dict[str, Any]], request: str) -> dict[str, Any] | None:
    return next((row for row in reversed(rows)
                 if row["kind"] == "stage_result" and row["change_request_id"] == request
                 and row["role"] == "resolve"
                 and (row["component"] == PREPARED
                      or (row["component"] == "runtime" and row["status"] == "LOCAL_PREPARED"
                          and isinstance(row["correlation"], dict)
                          and "local_candidate" in row["correlation"]))),
                None)


def awaiting_upload(rows: list[dict[str, Any]], request: str) -> bool:
    candidate = latest_preparation(rows, request)
    if candidate is None or candidate["component"] != PREPARED or candidate["status"] != "verified":
        return False
    return not any(row["component"] == UPLOAD and row["status"] == "published"
                   and row["change_request_id"] == request
                   and row["decision_key"] == str(candidate["event_id"]) for row in rows)


def sandbox_upload(cwd: str, repo: str, base: str, scope: PreparedScope, *,
                   reconcile_only: bool = False) -> dict:
    # Use the same native isolation and HTTPS recovery as stage tooling.
    # The helper only needs Git/GitHub reads and local scratch space.
    with tempfile.TemporaryDirectory(prefix="code-cycle-publication-") as directory:
        temp = Path(directory).resolve()
        command = [sys.executable, str(Path(__file__).with_name("publication.py").resolve()),
                   "reconcile" if reconcile_only else "push",
                   "--repo", repo, "--base", base, "--prepared", *scope]
        argv = sandbox_command("claude", "", command, writable=[temp], protected=[],
                               domains=("github.com", "api.github.com"),
                               settings=temp / "sandbox.json",
                               credential_reads=(GH_CREDENTIAL_STORE,))
        result = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=600, env={**os.environ, "TMPDIR": str(temp)})
        try:
            evidence = json.loads(result.stdout)
        except ValueError as error:
            raise HistoryError(
                f"isolated publication returned no evidence (exit {result.returncode}): "
                f"{safe_error(result.stderr)}") from error
        if not isinstance(evidence, dict):
            raise HistoryError("isolated publication returned invalid evidence")
        if result.returncode and evidence.get("status") == "published":
            raise HistoryError("isolated publication did not exit successfully")
        return evidence


def verified_candidate(api: Any, store: CycleHistoryStore, repo: str, task: str,
                       request: str, cwd: str, row: dict, configured_test: str | None
                       ) -> tuple[PreparedScope, str]:
    candidate = row["correlation"]
    if not isinstance(candidate, dict) or not candidate:
        raise HistoryError("the prepared candidate journal record is missing or corrupt")
    head, tree, old = (candidate.get(key, "") for key in ("head_sha", "tree_sha", "old_head"))
    branch = api._git_line(cwd, ["branch", "--show-current"], 30) or ""
    if (not all(isinstance(sha, str) and SHA.fullmatch(sha) for sha in (head, tree, old))
            or head == old or not matches_checkout(candidate, cwd, branch)
            or head != api._git_line(cwd, ["rev-parse", "HEAD"], 30)
            or tree != api._git_line(cwd, ["rev-parse", "HEAD^{tree}"], 30)
            or not api._clean_worktree(cwd)):
        raise HistoryError("the prepared candidate does not match the clean worktree, branch, commit and tree")
    if api._git_line(cwd, ["merge-base", old, head], 30) != old:
        raise HistoryError("the prepared candidate is not a fast-forward of its recorded pull request head")

    record = store.prepared_plan(repo, task, request, candidate.get("plan_id", ""),
                                 int(candidate.get("revision", "")))
    if record["digest"] != candidate.get("digest") or record["head_sha"] != head:
        raise HistoryError("the prepared candidate's verification plan receipt does not match")
    commands = (configured_test,) if configured_test else ()
    plan = restore_plan(record, commands, partial=True)
    verification = plan.verification
    security = plan.stage("security")
    if (plan.head_sha != head or verification is None
            or plan.metadata.get("verification_conclusion") not in {"verified", "verified_with_reservations"}
            or verification.cap("verified", head) == "not_verified"
            or any(verification.current(check.id, head) != "pass"
                   for check in verification.checks if check.required)
            or (security.selected and security.state is not ExecutionState.COMPLETED)):
        raise HistoryError("the candidate's required local verification or security evidence is incomplete")
    if configured_test and not any(
            check.id == "configured-test" and check.required and check.command == configured_test
            for check in verification.checks):
        raise HistoryError("the current configured test differs from the prepared verification")
    return (branch, request, old, head), record["digest"]


def publish(api: Any, database: Path, repo: str, task: str, request: str, cwd: str,
            base: str, approval: str, configured_test: str | None,
            *, upload=sandbox_upload) -> dict:
    """Reconcile and upload the one recorded candidate under the existing PR lock."""
    if not database.is_file():
        raise HistoryError("the prepared candidate journal is missing")
    store = CycleHistoryStore(database)
    owner = store.acquire(repo, request)
    try:
        rows = cycle_journal.events(database, repo, task_id=task)
        row = latest_preparation(rows, request)
        if row is None or row["component"] != PREPARED or row["status"] != "verified":
            raise HistoryError("no durable verified preparation exists for this work item and pull request")
        upload_scope, digest = verified_candidate(
            api, store, repo, task, request, cwd, row, configured_test)
        branch, _, old, head = upload_scope

        key = str(row["event_id"])
        references = {"operation": "push", "head_sha": head, "old_head": old, "digest": digest}
        scope = {**references, "branch_sha256": ref_key(branch), "base_sha256": ref_key(base)}
        legacy_scope = {**references, "branch": branch, "base": base}
        journal = cycle_journal.Journal(database, repo, task, row["cycle_id"],
                                        change_request_id=request)
        authorized = any(item["kind"] == "decision_answered" and item["component"] == UPLOAD
                         and item["status"] == "authorized" and item["decision_key"] == key
                         and item["change_request_id"] == request
                         and item["correlation"] in (scope, legacy_scope)
                         for item in rows)
        if approval and approval != head:
            raise HistoryError("publication authorization names a different candidate SHA")
        if not authorized and (not approval or not journal.record(
                "decision_answered", component=UPLOAD, decision_key=key,
                status="authorized", correlation=scope)):
            raise HistoryError("authorize publication with --publish-prepared followed by the inspected candidate SHA")
        if not journal.record("stage_result", component=UPLOAD, decision_key=key,
                              status="pending", correlation=scope):
            raise HistoryError("publication intent could not be recorded")
        evidence = upload(cwd, repo, base, upload_scope,
                          reconcile_only=not awaiting_upload(rows, request))
        for attempt in evidence.get("attempts", []):
            journal.record("stage_result", component="publication_transport",
                           decision_key=key, command=shlex.join(attempt["command"]),
                           detail=attempt["error"],
                           correlation={"exit_code": attempt["exit_code"], "head_sha": head,
                                        "remote_head_sha": evidence.get("remote_head_sha")})
        confirmed = (evidence.get("status") == "published" and evidence.get("head_sha") == head
                     and evidence.get("remote_head_sha") == head and evidence.get("branch") == branch
                     and evidence.get("repo") == repo)
        if not journal.record("stage_result", component=UPLOAD, decision_key=key,
                              status="published" if confirmed else "unconfirmed",
                              detail=evidence.get("error"), correlation=scope):
            raise HistoryError("the publication outcome could not be recorded; reconcile before retrying")
        if not confirmed:
            raise HistoryError(f"publication remains unconfirmed: {evidence.get('error', 'head mismatch')}")
        return evidence
    except HistoryError:
        raise
    except (OSError, sqlite3.Error, TypeError, ValueError, subprocess.SubprocessError) as error:
        raise HistoryError(safe_error(str(error))) from error
    finally:
        store.release(repo, request, owner)
