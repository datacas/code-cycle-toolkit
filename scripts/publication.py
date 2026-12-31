"""GitHub upload from the stage's own execution environment, never the host.

The CLI is deliberately narrow: origin must identify the authorized repository,
and only the current non-base branch can be uploaded. HTTPS recovery changes no
remote, credential store or persistent Git configuration.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

try:
    from gh_environment import gh_environment
except ModuleNotFoundError:
    from .gh_environment import gh_environment
from typing import Any, Callable


REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")

# The advertised old object is checked before Git sends the regular ref update.
# The receiving server then checks that same old object when applying the update.
PREPARED_HOOK = """#!/bin/sh
set -eu
line=
if IFS= read -r line; then
    read -r local_ref local_sha remote_ref remote_sha <<EOF
$line
EOF
    if [ "$local_sha" != "$CC_PUSH_NEW" ] || [ "$remote_ref" != "$CC_PUSH_REF" ] ||
       [ "$remote_sha" != "$CC_PUSH_OLD" ] || IFS= read -r extra; then
        echo 'prepared publication: remote advertisement or explicit ref changed' >&2
        exit 1
    fi
fi
if [ -x "$CC_PUSH_USER_HOOK" ]; then
    if [ -n "$line" ]; then
        printf '%s\\n' "$line" | "$CC_PUSH_USER_HOOK" "$@"
    else
        "$CC_PUSH_USER_HOOK" "$@" </dev/null
    fi
fi
"""


def safe_error(value: str) -> str:
    value = re.sub(r"https?://[^\s/@]+(?::[^\s/@]+)?@", "https://[redacted]@", value)
    value = re.sub(r"(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+)", "[redacted]", value)
    value = re.sub(r"(?i)((?:bearer|basic)\s+)[A-Za-z0-9._~+/-]+=*", r"\1[redacted]", value)
    return " ".join(value.split())[:1200]


def github_url(url: str, repo: str) -> bool:
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+/[^/]+?)(?:\.git)?/?", url)
    return match is not None and match[1].casefold() == repo.casefold()


#: Written by `worktree_setup.py` in the checkout's own Git directory (#589).
SETUP_MARKER = "code-cycle-worktree-setup.json"


def setup_copied_paths(cwd: str | None) -> tuple[str, ...]:
    """The files the runtime's worktree setup copied into this checkout.

    Read without Git, so this guard adds no command when there is nothing to
    guard: `.git` is the Git directory of a clone, or a file naming the one of
    a linked worktree.
    """
    root = Path(cwd) if cwd else Path.cwd()
    try:
        entry = root / ".git"
        if entry.is_file():
            text = entry.read_text(encoding="utf-8").strip()
            if not text.startswith("gitdir:"):
                return ()
            entry = Path(text.partition(":")[2].strip())
            if not entry.is_absolute():
                entry = root / entry
        payload = json.loads((entry / SETUP_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    copied = payload.get("copied") if isinstance(payload, dict) else None
    paths = [item.get("path") for item in copied if isinstance(item, dict)] if isinstance(
        copied, list) else []
    return tuple(dict.fromkeys(
        path for path in paths
        if isinstance(path, str) and path and not path.startswith("/")
        and ".." not in path.split("/")))


def literal_pathspec(path: str) -> str:
    """`path` as a pathspec Git reads literally, whatever it starts with.

    A copied file may be named `-local.env` or `:local.env`: after `--` a
    leading `-` is no option, and the `literal` magic keeps a leading `:` and
    any glob character from being read as pathspec syntax.
    """
    return f":(literal){path}"


def is_publication_branch(branch: str, base: str | None) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", branch)
                and ".." not in branch and not branch.startswith("refs/")
                and branch not in {base, "main", "master"})


def transport(action: str, repo: str, base: str, *, cwd: str | None = None,
              prepared: tuple[str, str, str, str] | None = None,
              run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> dict[str, Any]:
    """Preflight or publish, optionally binding a prepared upload to its PR and exact heads."""
    evidence: dict[str, Any] = {"action": action, "repo": repo, "status": "failed", "attempts": []}

    def command(argv: list[str], *, required: bool = True, extra_env: dict[str, str] | None = None):
        try:
            environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
                           **(extra_env or {})}
            if argv and argv[0] == "gh":
                environment = gh_environment(environment)
            result = run(argv, cwd=cwd, capture_output=True, text=True, timeout=60,
                         stdin=subprocess.DEVNULL, env=environment)
        except subprocess.TimeoutExpired as error:
            partial = error.stderr or ""
            if isinstance(partial, bytes):
                partial = partial.decode("utf-8", errors="replace")
            result = subprocess.CompletedProcess(
                argv, 124, "", partial + "\npublication command timed out after 60s")
        except OSError as error:
            result = subprocess.CompletedProcess(argv, 127, "", safe_error(str(error)))
        evidence["attempts"].append({"command": argv, "exit_code": result.returncode,
                                     "error": safe_error(result.stderr or "")})
        if required and result.returncode:
            raise ValueError(f"{argv[0]} {argv[-1]} failed (exit {result.returncode})")
        return result

    try:
        if (action not in {"preflight", "push", "reconcile"} or not REPOSITORY.fullmatch(repo)
                or (action == "reconcile" and prepared is None)):
            raise ValueError("unsupported publication scope")
        branch = command(["git", "branch", "--show-current"]).stdout.strip()
        if action != "preflight" and not is_publication_branch(branch, base):
            raise ValueError("publication requires the current non-base working branch")
        origin = command(["git", "remote", "get-url", "--push", "--all", "origin"]).stdout.splitlines()
        if len(origin) != 1 or not github_url(origin[0], repo):
            raise ValueError("origin push URL is not the explicitly authorized GitHub repository")
        https = f"https://github.com/{repo}.git"
        # Detect insteadOf rewrites before handing credentials to Git.
        effective = command(["git", "ls-remote", "--get-url", https]).stdout.strip()
        if effective != https:
            raise ValueError("Git URL rewriting changes the authorized HTTPS destination")
        command(["gh", "auth", "status"])
        permission = command(["gh", "repo", "view", repo, "--json", "viewerPermission"])
        if json.loads(permission.stdout).get("viewerPermission") not in {"WRITE", "MAINTAIN", "ADMIN"}:
            raise ValueError("GitHub account lacks push permission")
        head = command(["git", "rev-parse", "HEAD"]).stdout.strip()
        if not SHA.fullmatch(head):
            raise ValueError("publication requires a full commit SHA")
        evidence.update(head_sha=head, branch=branch, transport="https")
        # A file the runtime's worktree setup copied (#589) never leaves this
        # checkout, even after a forced `git add`: every commit origin does not
        # hold yet is checked, and a match names the file, never its contents.
        for copied in setup_copied_paths(cwd):
            touching = command(["git", "rev-list", head, "--not", "--remotes=origin",
                                "--", literal_pathspec(copied)]).stdout.split()
            if touching:
                evidence["setup_file"] = copied
                raise ValueError(
                    f"commit {touching[0][:12]} contains {copied}, a file the worktree setup "
                    "copied; publication stopped. Remove it from the branch's commits "
                    "before publishing")
        credential = ["git", "-c", "credential.helper=", "-c",
                      "credential.helper=!gh auth git-credential", "-c", "core.askPass=",
                      "-c", f"remote.code-cycle-publication.url={https}",
                      "-c", f"remote.code-cycle-publication.pushurl={https}",
                      "-c", "remote.code-cycle-publication.mirror=false"]
        ref = f"refs/heads/{branch}"
        options = ["--no-follow-tags", "--recurse-submodules=no"]

        def branch_head() -> str | None:
            remote = command([*credential, "ls-remote", "--refs", https, ref]).stdout.splitlines()
            observed = [line.split()[0] for line in remote if line.split()[1:] == [ref]]
            sha = observed[0] if len(observed) == 1 and SHA.fullmatch(observed[0]) else None
            evidence["remote_head_sha"] = sha
            return sha

        def reconcile() -> bool:
            assert prepared is not None
            expected_branch, request, old, candidate = prepared
            if (branch != expected_branch or head != candidate or not SHA.fullmatch(old)
                    or old == candidate or not re.fullmatch(r"[1-9][0-9]*", request)):
                raise ValueError("checked-out branch or commit does not match the authorized candidate")
            raw = command(["gh", "pr", "view", request, "--repo", repo, "--json",
                           "state,headRefName,headRefOid,isCrossRepository"]).stdout
            pull = json.loads(raw)
            if (pull.get("state") != "OPEN" or pull.get("headRefName") != branch
                    or pull.get("isCrossRepository") is not False):
                raise ValueError("open pull request no longer matches the authorized repository and branch")
            remote = branch_head()
            if remote not in {old, candidate}:
                raise ValueError("remote branch moved or disappeared; preserve the candidate and reconcile the branch")
            if pull.get("headRefOid") != remote:
                raise ValueError("remote branch and pull request heads disagree; retry reconciliation before uploading")
            return remote == candidate

        def push(prefix: list[str], remote: str, *, required: bool):
            args = ["push", *options, remote, f"{head}:{ref}"]
            if prepared is None:
                return command([*prefix, *args], required=required)
            existing_hook = command(
                ["git", "rev-parse", "--path-format=absolute", "--git-path", "hooks/pre-push"]
            ).stdout.strip()
            with tempfile.TemporaryDirectory(prefix="prepared-push-") as directory:
                hook = Path(directory) / "pre-push"
                hook.write_text(PREPARED_HOOK, encoding="utf-8")
                hook.chmod(0o700)
                return command([*prefix, "-c", f"core.hooksPath={directory}", *args],
                               required=required,
                               extra_env={"CC_PUSH_NEW": head, "CC_PUSH_REF": ref,
                                          "CC_PUSH_OLD": prepared[2],
                                          "CC_PUSH_USER_HOOK": existing_hook})

        if action == "preflight":
            command([*credential, "push", "--dry-run", *options, "code-cycle-publication",
                     f"{head}:refs/heads/cc-cycle-preflight"])
            evidence["status"] = "ready"
        else:
            if prepared is not None:
                if reconcile():
                    evidence["status"] = "published"
                    return evidence
                if action == "reconcile":
                    raise ValueError("the confirmed branch and PR heads no longer point to the candidate")
                command(["git", "merge-base", "--is-ancestor", prepared[2], head])
            # Preserve the original transport failure, then recover in this same
            # sandbox. No runtime host process ever calls this upload function.
            original = push(["git"], "origin", required=False)
            if original.returncode:
                if prepared is not None and reconcile():
                    evidence["status"] = "published"
                    return evidence
                push(credential, "code-cycle-publication", required=prepared is None)
            else:
                evidence["transport"] = "ssh" if origin[0].startswith(("git@", "ssh://")) else "https"
            if not (reconcile() if prepared is not None else branch_head() == head):
                raise ValueError("push did not update the remote branch to the expected commit")
            evidence["status"] = "published"
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError) as error:
        evidence["error"] = safe_error(str(error))
    return evidence


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "push", "reconcile"))
    parser.add_argument("--repo", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--prepared", nargs=4, metavar=("BRANCH", "PR", "OLD", "CANDIDATE"))
    args = parser.parse_args(argv)
    if args.prepared and args.action == "preflight":
        parser.error("--prepared requires push or reconcile")
    prepared = tuple(args.prepared) if args.prepared else None
    result = transport(args.action, args.repo, args.base, prepared=prepared)
    # A stable, per-dispatch log preserves both the failed original push and
    # recovery evidence. It is read by the runtime before TMPDIR is removed.
    temporary = os.environ.get("TMPDIR")
    if temporary:
        with (Path(temporary) / "publication.log").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(result) + "\n")
    print(json.dumps(result))
    return 0 if result["status"] in {"ready", "published"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
