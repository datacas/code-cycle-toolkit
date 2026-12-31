"""Runtime-owned setup of task worktrees and disposable clones (#589).

A task worktree and a review or verification clone hold tracked files only.
`code_cycle.worktree.setup` declares, per repository, the ordered steps that
make such a checkout usable: file copies and commands. The runtime runs them
once per created worktree or clone, before the agent starts; the agent never
does.

A copy takes its source from a tracked template of the checkout itself (the
default) or from a local file of the user's own checkout. Local files reach
implement and resolve worktrees only, unless the repository opts review clones
in with `code_cycle.worktree.review_clone_local_files`. That opt-in and its
local-file steps count only as the base branch declares them: what the branch
under review adds or changes copies nothing until a person consents to that
exact file list.

Nothing here overwrites a file, and nothing it copies may reach a commit: a
destination Git does not ignore is excluded in the clone's own `info/exclude`
or refused, and `publication.py` refuses to upload a commit that touches one.
A command runs only after consent bound to its exact text.

File contents never enter a report, a prompt or a log. Only paths, exit codes
and redacted command output do.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from cycle_journal import REDACTED, redact
from grants import (ALLOW_CYCLE, ALLOW_GLOBAL, ALLOW_PERSISTENT, DENY, RUNTIME_EXECUTOR,
                    WORKTREE_SETUP_KIND, GrantScope, SensitiveGrant, current_platform,
                    identifier)

#: The consent kind every question of this module carries. Its scope names the
#: runtime as executor: the runtime runs the setup itself, so one answer holds
#: whichever agent the stage is routed to.
KIND = WORKTREE_SETUP_KIND

STAGES = ("implement", "resolve", "review", "rereview", "verify")
WRITING_STAGES = ("implement", "resolve")
CLONE_STAGES = ("review", "rereview", "verify")
WORKTREE_KEYS = frozenset({"setup", "review_clone_local_files"})
COPY_KEYS = frozenset({"copy", "to", "source", "stages"})
RUN_KEYS = frozenset({"run", "stages", "timeout_seconds"})
SOURCES = ("template", "local")
DEFAULT_COMMAND_TIMEOUT = 600
MAX_COMMAND_TIMEOUT = 3600
COMMAND_LIMIT = 4096
OUTPUT_LIMIT = 1200

#: Where a checkout records what its setup did, inside its own Git directory:
#: never part of the working tree, a commit or a diff.
MARKER_NAME = "code-cycle-worktree-setup.json"
#: The suffixes that mark a tracked template of an environment file.
TEMPLATE_SUFFIXES = (".example", ".sample", ".dist", ".template", ".defaults")
#: The Compose files read, at the checkout root, when nothing is configured.
COMPOSE_NAMES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")

#: Claude's managed settings, read for its deny rules besides the user's and the project's.
MANAGED_SETTINGS = ("/etc/claude-code/managed-settings.json",)

CATEGORIES = ("command", "review_local_files", "proposed_copy")
CONTEXTS = ("worktree", "review_clone", "repository")


class SetupError(ValueError):
    """A `code_cycle.worktree` declaration the runtime refuses."""


@dataclass(frozen=True)
class Step:
    """One declared step, already validated."""

    kind: str                     # "copy" or "run"
    stages: tuple[str, ...]
    source: str | None = None     # copy: the path read
    destination: str | None = None
    origin: str | None = None     # copy: "template" or "local"
    command: str | None = None
    timeout: int = DEFAULT_COMMAND_TIMEOUT

    @property
    def label(self) -> str:
        if self.kind == "run":
            return f"run {self.command}"
        return f"copy {self.source} to {self.destination} ({self.origin})"

    @property
    def digest(self) -> str:
        material = json.dumps([self.kind, self.source, self.destination, self.origin,
                               self.command], ensure_ascii=True)
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        if self.kind == "run":
            return {"action": "run", "command": self.command, "stages": list(self.stages)}
        return {"action": "copy", "from": self.source, "to": self.destination,
                "source": self.origin, "stages": list(self.stages)}


@dataclass(frozen=True)
class Setup:
    steps: tuple[Step, ...] = ()
    review_clone_local_files: bool = False
    #: Whether the repository declares `setup` at all. An explicit empty list
    #: is a declaration: it turns the proposal of a missing `env_file` off.
    configured: bool = False

    def for_role(self, role: str) -> tuple[Step, ...]:
        return tuple(step for step in self.steps if role in step.stages)

    def local_pairs(self, role: str) -> frozenset[tuple[str, str]]:
        """The local files this declaration sends to `role`, as (source, destination)."""
        if role in CLONE_STAGES and not self.review_clone_local_files:
            return frozenset()
        return frozenset((str(step.source), str(step.destination)) for step in self.for_role(role)
                         if step.kind == "copy" and step.origin == "local")


# -- configuration ------------------------------------------------------------

def command_words(command: str, windows: bool | None = None) -> list[str]:
    """The words of a `run` command, for validation and inspection.

    POSIX splitting reads a backslash as an escape, which turns
    `C:\\tools\\python.exe` into `C:toolspython.exe`. On Windows the words keep
    their backslashes and lose only the quotes around a whole word.
    """
    if os.name == "nt" if windows is None else windows:
        return [word[1:-1] if len(word) >= 2 and word[0] == word[-1] and word[0] in "\"'" else word
                for word in shlex.split(command, posix=False)]
    return shlex.split(command)


def command_arguments(command: str, windows: bool | None = None) -> str | list[str]:
    """What a `run` command hands to the process launcher, never a shell.

    Windows receives the command line as written, because the operating system
    splits it by its own rules; elsewhere the command is split into arguments.
    """
    if os.name == "nt" if windows is None else windows:
        return command
    return shlex.split(command)


def _relative_path(value: Any, where: str) -> str:
    """A repository-relative path that cannot leave the checkout or enter `.git`."""
    if not isinstance(value, str) or not value.strip():
        raise SetupError(f"{where} must be a non-empty relative path")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise SetupError(f"{where} must not contain control characters")
    text = value.strip().replace("\\", "/")
    if text.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", text):
        raise SetupError(f"{where} must be relative to the repository root")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if parts and parts[0].startswith(":"):
        # Git reads a leading colon as pathspec magic, so its ignore check
        # cannot name such a file; say so here instead of failing there.
        raise SetupError(f"{where} must not start with ':', which Git reads as pathspec syntax")
    if not parts or any(part == ".." for part in parts):
        raise SetupError(f"{where} must stay inside the repository")
    if parts[0].lower() == ".git" or any(part.lower() == ".git" for part in parts):
        raise SetupError(f"{where} must not name the Git directory")
    return "/".join(parts)


def _stages(value: Any, where: str, default: tuple[str, ...]) -> tuple[str, ...]:
    if value is None:
        return default
    if (not isinstance(value, list) or not value
            or any(not isinstance(item, str) for item in value)):
        raise SetupError(f"{where}.stages must be a non-empty list of stage names")
    unknown = sorted(set(value) - set(STAGES))
    if unknown:
        raise SetupError(f"{where}.stages names unknown stages: {', '.join(unknown)}; "
                         f"known stages are {', '.join(STAGES)}")
    return tuple(stage for stage in STAGES if stage in value)


def parse(config: dict[str, Any] | None) -> Setup:
    """Validate `code_cycle.worktree`, or raise `SetupError` naming the key."""
    section = (config or {}).get("code_cycle")
    worktree = section.get("worktree") if isinstance(section, dict) else None
    if worktree is None:
        return Setup()
    if not isinstance(worktree, dict):
        raise SetupError("code_cycle.worktree must be a mapping")
    unknown = sorted(str(key) for key in set(worktree) - WORKTREE_KEYS)
    if unknown:
        raise SetupError("unknown key under code_cycle.worktree: " + ", ".join(unknown)
                         + "; known keys are " + ", ".join(sorted(WORKTREE_KEYS)))
    opt_in = worktree.get("review_clone_local_files", False)
    if not isinstance(opt_in, bool):
        raise SetupError("code_cycle.worktree.review_clone_local_files must be true or false")
    if "setup" not in worktree:
        return Setup((), opt_in, False)
    declared = worktree["setup"]
    if not isinstance(declared, list):
        raise SetupError("code_cycle.worktree.setup must be a list of steps")
    steps = []
    for index, entry in enumerate(declared, start=1):
        where = f"code_cycle.worktree.setup step {index}"
        if not isinstance(entry, dict) or ("copy" in entry) == ("run" in entry):
            raise SetupError(f"{where} must be a mapping with exactly one of copy or run")
        if "copy" in entry:
            unknown = sorted(str(key) for key in set(entry) - COPY_KEYS)
            if unknown:
                raise SetupError(f"{where}: unknown key {', '.join(unknown)}; known keys "
                                 "are " + ", ".join(sorted(COPY_KEYS)))
            origin = entry.get("source", "template")
            if origin not in SOURCES:
                raise SetupError(f"{where}.source must be one of {', '.join(SOURCES)}")
            source = _relative_path(entry["copy"], f"{where}.copy")
            if "to" not in entry and origin == "template":
                raise SetupError(f"{where}.to is required: a template is copied to another path")
            destination = _relative_path(entry.get("to", entry["copy"]), f"{where}.to")
            if origin == "template" and destination == source:
                raise SetupError(f"{where}.to must differ from the template it copies")
            default = (STAGES if origin == "template" or opt_in else WRITING_STAGES)
            stages = _stages(entry.get("stages"), where, default)
            if origin == "local" and not opt_in and set(stages) & set(CLONE_STAGES):
                raise SetupError(
                    f"{where} copies a local file to {', '.join(sorted(set(stages) & set(CLONE_STAGES)))}: "
                    "that needs code_cycle.worktree.review_clone_local_files: true, because the "
                    "code under review can read the file there")
            steps.append(Step("copy", stages, source=source, destination=destination,
                              origin=origin))
            continue
        unknown = sorted(str(key) for key in set(entry) - RUN_KEYS)
        if unknown:
            raise SetupError(f"{where}: unknown key {', '.join(unknown)}; known keys are "
                             + ", ".join(sorted(RUN_KEYS)))
        command = entry["run"]
        if (not isinstance(command, str) or not command.strip() or len(command) > COMMAND_LIMIT
                or any(ord(character) < 32 or ord(character) == 127 for character in command)):
            raise SetupError(f"{where}.run must be one non-empty command on a single line")
        try:
            if not command_words(command):
                raise ValueError("no program")
        except ValueError as error:
            raise SetupError(f"{where}.run cannot be split into arguments: {error}") from error
        timeout = entry.get("timeout_seconds", DEFAULT_COMMAND_TIMEOUT)
        if (isinstance(timeout, bool) or not isinstance(timeout, int)
                or not 1 <= timeout <= MAX_COMMAND_TIMEOUT):
            raise SetupError(f"{where}.timeout_seconds must be an integer from 1 to "
                             f"{MAX_COMMAND_TIMEOUT}")
        steps.append(Step("run", _stages(entry.get("stages"), where, STAGES),
                          command=command.strip(), timeout=timeout))
    return Setup(tuple(steps), opt_in, True)


def describe(setup: Setup) -> dict[str, Any]:
    """What the execution plan shows: each step and the stages it applies to."""
    return {
        "review_clone_local_files": setup.review_clone_local_files,
        "steps": [{"step": index, **step.to_dict()}
                  for index, step in enumerate(setup.steps, start=1)],
    }


def render_lines(described: dict[str, Any]) -> list[str]:
    """The plan's readable block for `describe`'s mapping."""
    lines = ["worktree setup (run by the runtime, once per created worktree or clone):"]
    steps = described.get("steps") or []
    if not steps:
        lines.append("  no steps; the proposal of a missing env_file is off")
    for step in steps:
        action = (f"run `{step['command']}` (asks consent for this exact text)"
                  if step["action"] == "run"
                  else f"copy {step['from']} -> {step['to']} ({step['source']})")
        lines.append(f"  {step['step']}. {action}")
        lines.append(f"      stages: {', '.join(step['stages'])}")
    lines.append("  local files in review clones: "
                 + ("opted in; effective only as the base branch declares it"
                    if described.get("review_clone_local_files") else "not opted in"))
    return lines


# -- consent --------------------------------------------------------------------

def grant_for(category: str, context: str, detail: Any, platform: str) -> SensitiveGrant:
    """A consent request bound to one exact command or file list."""
    record = {"category": category, "context": context, "detail": detail}
    encoded = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    identity = {"version": 1, "kind": KIND, "tool": "WorktreeSetup", **record,
                "fingerprint": hashlib.sha256(encoded.encode("utf-8")).hexdigest()}
    where = {"worktree": "implement and resolve worktrees",
             "review_clone": "review, rereview and verify clones",
             "repository": "every worktree and clone of this repository"}[context]
    if category == "command":
        resource = "a worktree setup command"
        risks = ("The runtime runs this exact command with your privileges, outside the "
                 "stage sandbox, before the agent starts. "
                 + ("In a review clone it can run code of the branch under review. "
                    if context == "review_clone" else "")
                 + "A changed command asks again.")
    elif category == "review_local_files":
        resource = "local files for review clones"
        risks = ("These local files are not declared for review clones by the base branch. "
                 "Code under review can read a file copied into its clone. "
                 "A changed file list asks again.")
    else:
        resource = "a proposed worktree setup copy"
        risks = ("A tracked template is copied to the missing env_file a Compose file "
                 "names. Nothing is overwritten and the copy never reaches a commit.")
    operation = {**identity, "scope_policy": "cycle_repository"}
    return SensitiveGrant(
        id=identifier(identity), resource=resource,
        reason=f"code_cycle.worktree setup for {where}",
        scopes=(GrantScope(RUNTIME_EXECUTOR, platform, encoded, risks, True),),
        operation=operation)


def grant_from_operation(operation: Any, platform: str) -> SensitiveGrant | None:
    """Rebuild a stored or recorded request; None when it is not exactly one of ours."""
    if not isinstance(operation, dict) or operation.get("kind") != KIND:
        return None
    category, context = operation.get("category"), operation.get("context")
    if category not in CATEGORIES or context not in CONTEXTS:
        return None
    try:
        grant = grant_for(category, context, operation.get("detail"), platform)
    except (TypeError, ValueError):
        return None
    return grant if grant.operation == operation else None


def question_text(operation: dict[str, Any]) -> str:
    """The prompt of one setup question; paths and commands only, never contents."""
    category, context, detail = (operation.get("category"), operation.get("context"),
                                 operation.get("detail") or {})
    if category == "command":
        where = ("review, rereview and verify clones, where it can run code of the branch "
                 "under review" if context == "review_clone"
                 else "implement and resolve worktrees")
        return (f"Worktree setup: run `{str(detail.get('command'))[:300]}` in {where}? "
                "The runtime runs it with your privileges, outside the stage sandbox, "
                "before the agent starts. The answer is bound to this exact text; a changed "
                "command asks again. Deny skips the step.")
    pairs = "; ".join(f"{source} -> {destination}"
                      for source, destination in (detail.get("files") or []))[:360]
    if category == "review_local_files":
        return ("Worktree setup: the branch under review declares local files for review "
                f"clones that the base branch does not: {pairs}. Code under review can read "
                "a file copied into its clone. Copy exactly this list? The answer is bound "
                "to this list; a changed list asks again. Deny copies none of them.")
    return ("Worktree setup: no code_cycle.worktree.setup is configured and a Compose "
            f"env_file is missing while a tracked template exists: {pairs}. Copy the "
            "template in each created worktree and clone? Nothing is overwritten and the "
            "copy never reaches a commit. A repository answer is reused in later cycles; "
            "deny keeps the checkout as it is.")


def _allowed(answer: str) -> bool:
    return answer in (ALLOW_CYCLE, ALLOW_PERSISTENT, ALLOW_GLOBAL)


# -- Git and filesystem helpers -----------------------------------------------

def _git(path: str | Path, *args: str, run=subprocess.run) -> subprocess.CompletedProcess:
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR",
                                  "GIT_INDEX_FILE"}}
    try:
        return run(["git", *args], cwd=str(path), capture_output=True, text=True,
                   timeout=60, stdin=subprocess.DEVNULL, env=environment)
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(["git", *args], 127, "", str(error))


def _absolute(path: Path, value: str) -> Path:
    candidate = Path(value)
    return candidate if candidate.is_absolute() else (path / candidate)


def git_directories(path: str | Path, run=subprocess.run) -> tuple[Path, Path] | None:
    """The checkout's own Git directory and the common one, or None outside Git."""
    root = Path(path)
    own = _git(root, "rev-parse", "--git-dir", run=run)
    common = _git(root, "rev-parse", "--git-common-dir", run=run)
    if own.returncode or common.returncode or not own.stdout.strip() or not common.stdout.strip():
        return None
    return (_absolute(root, own.stdout.strip()).resolve(),
            _absolute(root, common.stdout.strip()).resolve())


def marker_path(path: str | Path, run=subprocess.run) -> Path | None:
    directories = git_directories(path, run)
    return directories[0] / MARKER_NAME if directories else None


def read_marker(path: str | Path, run=subprocess.run) -> dict[str, Any]:
    """What an earlier setup of this checkout recorded; empty when there is none."""
    marker = marker_path(path, run)
    empty: dict[str, Any] = {"version": 1, "done": {}, "copied": []}
    if marker is None:
        return empty
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if (not isinstance(payload, dict) or not isinstance(payload.get("done"), dict)
            or not isinstance(payload.get("copied"), list)):
        return empty
    return {"version": 1, "done": dict(payload["done"]),
            "copied": [item for item in payload["copied"]
                       if isinstance(item, dict) and isinstance(item.get("path"), str)]}


def copied_paths(path: str | Path, run=subprocess.run) -> tuple[str, ...]:
    """The files a setup copied into this checkout: none of them may be published."""
    return tuple(dict.fromkeys(item["path"] for item in read_marker(path, run)["copied"]))


def _write_marker(path: Path, payload: dict[str, Any], run=subprocess.run) -> None:
    marker = marker_path(path, run)
    if marker is None:
        return
    temporary = marker.with_name(marker.name + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, marker)


def _inside(root: Path, relative: str) -> Path:
    """`root/relative` with no symbolic link on the way; raise `SetupError` otherwise."""
    current = root
    parts = PurePosixPath(relative).parts
    for index, part in enumerate(parts):
        current = current / part
        if current.is_symlink():
            raise SetupError(f"{'/'.join(parts[:index + 1])} is a symbolic link")
    return current


def _exclude_pattern(relative: str) -> str:
    return "/" + re.sub(r"([\\*?\[\]#! ])", r"\\\1", relative)


def _file_values(files: list[Path]) -> list[str]:
    """Values of the copied local files, so command output never repeats them."""
    values: set[str] = set()
    for file in files:
        try:
            if file.stat().st_size > 1_000_000:
                continue
            text = file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if len(line) >= 12:
                values.add(line)
            _, separator, value = line.partition("=")
            value = value.strip().strip("\"'")
            if separator and len(value) >= 6:
                values.add(value)
    return sorted(values, key=len, reverse=True)


def scrub(text: str, values: list[str], limit: int = OUTPUT_LIMIT) -> str:
    """Command output with copied file values and known secret shapes removed."""
    for value in values:
        text = text.replace(value, REDACTED)
    return redact(text, limit=limit) or ""


# -- executor deny rules --------------------------------------------------------

def _glob_regex(pattern: str) -> str:
    out, index = "", 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out += "(?:.*/)?"
            index += 3
        elif pattern.startswith("**", index):
            out += ".*"
            index += 2
        elif pattern[index] == "*":
            out += "[^/]*"
            index += 1
        elif pattern[index] == "?":
            out += "[^/]"
            index += 1
        else:
            out += re.escape(pattern[index])
            index += 1
    return out + "(?:/.*)?"


def _denies(pattern: str, relative: str, absolute: str, home: str, base: str) -> bool:
    pattern = pattern.strip()
    if not pattern:
        return False
    if pattern.startswith("~/"):
        return re.fullmatch(_glob_regex(home.rstrip("/") + pattern[1:]), absolute) is not None
    if pattern.startswith("//"):
        return re.fullmatch(_glob_regex(pattern[1:]), absolute) is not None
    if pattern.startswith("/"):
        return re.fullmatch(_glob_regex(base.rstrip("/") + pattern), absolute) is not None
    pattern = pattern.removeprefix("./")
    return (re.fullmatch(_glob_regex(pattern), relative) is not None
            or ("/" not in pattern
                and re.fullmatch(_glob_regex(pattern), relative.rsplit("/", 1)[-1]) is not None))


def executor_read_denial(executor: str, workspace: str | Path, relative: str, *,
                         home: str | Path | None = None,
                         managed: tuple[str, ...] = MANAGED_SETTINGS,
                         ) -> dict[str, str] | None:
    """The executor's own deny rule that hides `relative` from the stage, if any.

    Read from Claude's settings only: its `permissions.deny` `Read(...)` rules
    and `sandbox.filesystem.denyRead`. This is the executor's limit, not the
    toolkit's, and no toolkit grant lifts it.
    """
    if executor != "claude":
        return None
    home_path = Path(home) if home is not None else Path.home()
    root = Path(workspace)
    absolute = (root / relative).as_posix()
    candidates = [
        (home_path / ".claude" / "settings.json", home_path),
        (home_path / ".claude" / "settings.local.json", home_path),
        (root / ".claude" / "settings.json", root),
        (root / ".claude" / "settings.local.json", root),
        *((Path(item), root) for item in managed),
    ]
    for settings, base in candidates:
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        rules: list[tuple[str, str]] = []
        permissions = data.get("permissions")
        denied = permissions.get("deny") if isinstance(permissions, dict) else None
        for entry in denied if isinstance(denied, list) else []:
            match = re.fullmatch(r"\s*Read\((.+)\)\s*", entry) if isinstance(entry, str) else None
            if match:
                rules.append((match[1], f"permissions.deny Read({match[1]})"))
        sandbox = data.get("sandbox")
        filesystem = sandbox.get("filesystem") if isinstance(sandbox, dict) else None
        deny_read = filesystem.get("denyRead") if isinstance(filesystem, dict) else None
        for entry in deny_read if isinstance(deny_read, list) else []:
            if isinstance(entry, str):
                rules.append((entry, f"sandbox.filesystem.denyRead {entry}"))
        for pattern, label in rules:
            if _denies(pattern, relative, absolute, home_path.as_posix(), base.as_posix()):
                return {"path": relative, "rule": label, "source": str(settings)}
    return None


def denial_for_blocker(unreadable: list[dict[str, str]] | None,
                       blocker: dict[str, Any] | None) -> dict[str, str] | None:
    """The deny rule behind a stage's filesystem blocker, when the blocker names its file."""
    if not unreadable or not isinstance(blocker, dict):
        return None
    if blocker.get("kind") not in ("sandbox_filesystem_access", "sandbox_local_access"):
        return None
    text = f"{blocker.get('command', '')} {blocker.get('error', '')}"
    for item in unreadable:
        name = item["path"]
        if re.search(r"(?<![A-Za-z0-9_.-])" + re.escape(name) + r"(?![A-Za-z0-9_-])", text):
            return item
    return None


# -- detection without configuration -------------------------------------------

def _compose_files(root: Path, commands: tuple[str, ...]) -> list[Path]:
    names: list[str] = list(COMPOSE_NAMES)
    for command in commands:
        try:
            words = command_words(command)
        except ValueError:
            continue
        if "compose" not in words and "docker-compose" not in words:
            continue
        for index, word in enumerate(words):
            if word in ("-f", "--file") and index + 1 < len(words):
                names.append(words[index + 1])
            elif word.startswith("--file="):
                names.append(word.partition("=")[2])
    files = []
    for name in dict.fromkeys(names):
        try:
            relative = _relative_path(name, "compose file")
            candidate = _inside(root, relative)
        except SetupError:
            continue
        if candidate.is_file():
            files.append(candidate)
    return files


def _env_files(compose: Path) -> list[str]:
    try:
        import yaml
        document = yaml.safe_load(compose.read_text(encoding="utf-8"))
    except Exception:  # an unreadable Compose file proposes nothing
        return []
    services = document.get("services") if isinstance(document, dict) else None
    found: list[str] = []
    for service in (services.values() if isinstance(services, dict) else ()):
        declared = service.get("env_file") if isinstance(service, dict) else None
        for entry in declared if isinstance(declared, list) else [declared]:
            if isinstance(entry, dict):
                if entry.get("required") is False:
                    continue
                entry = entry.get("path")
            if isinstance(entry, str) and entry.strip():
                found.append(entry.strip())
    return found


def detect(path: str | Path, commands: tuple[str, ...] = (), run=subprocess.run) -> tuple[Step, ...]:
    """Template copies for each Compose `env_file` this checkout lacks.

    Proposed only where a tracked template exists and the copy can stay out of
    Git: the destination is ignored already, or the checkout is a clone whose
    own exclude file can list it.
    """
    root = Path(path)
    directories = git_directories(root, run)
    if directories is None:
        return ()
    clone = directories[0] == directories[1]
    steps: dict[str, Step] = {}
    for compose in _compose_files(root, commands):
        folder = compose.parent.relative_to(root).as_posix()
        for entry in _env_files(compose):
            try:
                destination = _relative_path(
                    entry if folder in ("", ".") else f"{folder}/{entry}", "env_file")
                target = _inside(root, destination)
            except SetupError:
                continue
            if destination in steps or os.path.lexists(target):
                continue
            if _git(root, "ls-files", "--error-unmatch", "--", destination, run=run).returncode == 0:
                continue
            if not clone and _git(root, "check-ignore", "-q", "--", destination,
                                  run=run).returncode != 0:
                continue
            for suffix in TEMPLATE_SUFFIXES:
                template = destination + suffix
                if (_git(root, "ls-files", "--error-unmatch", "--", template,
                         run=run).returncode == 0 and (root / template).is_file()
                        and not (root / template).is_symlink()):
                    steps[destination] = Step("copy", STAGES, source=template,
                                              destination=destination, origin="template")
                    break
    return tuple(steps.values())


# -- execution --------------------------------------------------------------------

class Runtime:
    """The setup of one cycle: what is declared, and where local files come from."""

    def __init__(self, setup: Setup, *, source_root: str | Path | None,
                 base_setup: Setup | None = None, base_note: str = "",
                 managed: bool = True, commands: tuple[str, ...] = (),
                 platform: str | None = None, home: str | Path | None = None,
                 managed_settings: tuple[str, ...] = MANAGED_SETTINGS,
                 run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:
        self.managed_settings = managed_settings
        self.setup = setup
        #: The user's own checkout, where a `source: local` file is read.
        self.source_root = Path(source_root) if source_root else None
        #: The declaration of the base branch, the only one trusted for what
        #: local files reach a review clone. None when it could not be read.
        self.base_setup = base_setup
        self.base_note = base_note
        #: Whether the task workspace was created by the toolkit. A checkout
        #: the user chose with `--workspace current` is theirs and is left alone.
        self.managed = managed
        self.commands = commands
        self.platform = platform or current_platform()
        self.home = home
        self.run_command = run

    # A report never carries file contents: paths, statuses and exit codes only.
    def run(self, path: str | None, *, role: str, consent: Any = None,
            executor: str = "", clone: bool = False) -> dict[str, Any]:
        report: dict[str, Any] = {"status": "skipped", "role": role, "steps": [],
                                  "copied": [], "unreadable": [], "notes": []}
        if role not in STAGES or not path or not Path(path).is_dir():
            return report
        if not clone and not self.managed:
            report["notes"].append("the workspace was chosen with --workspace current; "
                                   "its setup is left to its owner")
            return report
        root = Path(path)
        if git_directories(root, self.run_command) is None:
            return report
        try:
            return self._run(root, role, consent, executor, report)
        except SetupError as error:
            report.update(status="failed", detail=str(error))
            return report

    def _steps(self, root: Path, role: str, report: dict[str, Any]) -> tuple[Step, ...]:
        if self.setup.configured:
            return self.setup.for_role(role)
        proposed = detect(root, self.commands, self.run_command)
        if proposed:
            report["proposed"] = True
        return proposed

    def _run(self, root: Path, role: str, consent: Any, executor: str,
             report: dict[str, Any]) -> dict[str, Any]:
        marker = read_marker(root, self.run_command)
        steps = self._steps(root, role, report)
        context = "review_clone" if role in CLONE_STAGES else "worktree"
        requests: list[tuple[SensitiveGrant, dict[str, str], list[Step]]] = []

        if report.get("proposed"):
            files = [[step.source, step.destination] for step in steps]
            requests.append((
                grant_for("proposed_copy", "repository", {"files": files}, self.platform),
                {"command": "copy " + "; ".join(f"{a} -> {b}" for a, b in files),
                 "error": "a Compose env_file is missing and a tracked template exists"},
                list(steps)))
        if role in CLONE_STAGES:
            trusted = (self.base_setup.local_pairs(role) if self.base_setup is not None
                       else frozenset())
            untrusted = [step for step in steps if step.kind == "copy" and step.origin == "local"
                         and (step.source, step.destination) not in trusted]
            if untrusted:
                files = sorted([str(step.source), str(step.destination)] for step in untrusted)
                reason = ("the base branch does not declare these local files for review "
                          "clones" + (f" ({self.base_note})" if self.base_note else ""))
                requests.append((
                    grant_for("review_local_files", "review_clone", {"files": files},
                              self.platform),
                    {"command": "copy local files " + "; ".join(f"{a} -> {b}" for a, b in files),
                     "error": reason},
                    untrusted))
        for step in steps:
            if step.kind == "run" and step.digest not in marker["done"]:
                requests.append((
                    grant_for("command", context, {"command": step.command}, self.platform),
                    {"command": str(step.command),
                     "error": "a worktree setup command runs only after consent"},
                    [step]))

        skipped: set[str] = set()
        pending: list[str] = []
        for grant, blocker, affected in requests:
            if consent is None:
                pending.append(grant.id)
                continue
            consent.operations.setdefault(grant.id, grant)
            answer = consent.request(grant, RUNTIME_EXECUTOR, role=role, blocker=blocker)
            if answer == DENY:
                skipped.update(step.digest for step in affected)
            elif not _allowed(answer):
                pending.append(grant.id)
        if pending:
            report.update(status="consent_required", pending=pending, detail=(
                "worktree setup needs a decision before the stage starts: "
                + ", ".join(pending)
                + ("" if consent is not None else " (no consent channel is attached)")))
            return report

        local_files: list[Path] = []
        for step in steps:
            entry: dict[str, Any] = {"step": step.label}
            report["steps"].append(entry)
            if step.digest in skipped:
                entry["status"] = "denied"
                continue
            if step.kind == "copy":
                entry["status"] = self._copy(root, step, marker)
                if entry["status"] in ("copied", "done") and step.origin == "local":
                    local_files.append(root / str(step.destination))
                continue
            if step.digest in marker["done"]:
                entry["status"] = "done"
                continue
            failure = self._command(root, step, entry, local_files)
            if failure is not None:
                report.update(status="failed", **failure)
                return report
            marker["done"][step.digest] = {"step": step.label}
            _write_marker(root, marker, self.run_command)

        report["status"] = "ok"
        report["copied"] = [item["path"] for item in marker["copied"]]
        for step in steps:
            if step.kind != "copy" or not os.path.lexists(root / str(step.destination)):
                continue
            denial = executor_read_denial(executor, root, str(step.destination),
                                          home=self.home, managed=self.managed_settings)
            if denial is not None and denial not in report["unreadable"]:
                report["unreadable"].append(denial)
        return report

    def _copy(self, root: Path, step: Step, marker: dict[str, Any]) -> str:
        source_name, destination_name = str(step.source), str(step.destination)
        target = _inside(root, destination_name)
        if os.path.lexists(target):
            # Never overwritten, whoever put it there.
            return "done" if step.digest in marker["done"] else "exists"
        if step.origin == "local":
            if self.source_root is None:
                raise SetupError(f"{step.label}: the source checkout is unknown")
            source = _inside(self.source_root, source_name)
        else:
            if _git(root, "ls-files", "--error-unmatch", "--", source_name,
                    run=self.run_command).returncode != 0:
                raise SetupError(f"{step.label}: the template is not a tracked file")
            source = _inside(root, source_name)
        if not source.is_file():
            raise SetupError(f"{step.label}: the source file does not exist")
        if _git(root, "ls-files", "--error-unmatch", "--", destination_name,
                run=self.run_command).returncode == 0:
            raise SetupError(f"{step.label}: the destination is tracked by Git; a copy there "
                             "would be a change to commit")
        self._keep_out_of_git(root, step)
        target.parent.mkdir(parents=True, exist_ok=True)
        _inside(root, destination_name)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(target, flags, 0o600)
        except FileExistsError:
            return "exists"
        with os.fdopen(descriptor, "wb") as output, open(source, "rb") as content:
            shutil.copyfileobj(content, output)
        marker["done"][step.digest] = {"step": step.label}
        marker["copied"].append({"path": destination_name, "origin": step.origin})
        _write_marker(root, marker, self.run_command)
        return "copied"

    def _keep_out_of_git(self, root: Path, step: Step) -> None:
        destination = str(step.destination)
        if _git(root, "check-ignore", "-q", "--", destination,
                run=self.run_command).returncode == 0:
            return
        directories = git_directories(root, self.run_command)
        if directories is None or directories[0] != directories[1]:
            raise SetupError(
                f"{step.label}: Git does not ignore {destination}, and a linked worktree "
                "shares its exclude file with the main checkout; add the destination to "
                ".gitignore")
        exclude = directories[0] / "info" / "exclude"
        try:
            exclude.parent.mkdir(parents=True, exist_ok=True)
            with open(exclude, "a", encoding="utf-8") as handle:
                handle.write(f"\n# code-cycle worktree setup (#589)\n{_exclude_pattern(destination)}\n")
        except OSError as error:
            raise SetupError(f"{step.label}: Git does not ignore {destination} and it could "
                             f"not be excluded locally: {type(error).__name__}") from error
        if _git(root, "check-ignore", "-q", "--", destination,
                run=self.run_command).returncode != 0:
            raise SetupError(f"{step.label}: Git does not ignore {destination} even after a "
                             "local exclusion; a tracked rule re-includes it")

    def _command(self, root: Path, step: Step, entry: dict[str, Any],
                 local_files: list[Path]) -> dict[str, Any] | None:
        values = _file_values(local_files)
        try:
            completed = self.run_command(
                command_arguments(str(step.command)), cwd=str(root), capture_output=True, text=True,
                timeout=step.timeout, stdin=subprocess.DEVNULL)
            code, output = completed.returncode, (completed.stdout or "") + (completed.stderr or "")
        except subprocess.TimeoutExpired:
            code, output = 124, f"the command timed out after {step.timeout} seconds"
        except OSError as error:
            code, output = 127, f"{type(error).__name__}: {error}"
        entry["exit_code"] = code
        if code == 0:
            entry["status"] = "ran"
            return None
        entry["status"] = "failed"
        entry["output"] = scrub(output, values)
        return {"step": step.label, "exit_code": code, "output": entry["output"],
                "detail": f"worktree setup step failed: {scrub(step.label, values, 300)} "
                          f"(exit {code}): {entry['output']}"}


def notice(report: dict[str, Any]) -> str:
    """What the stage is told about its setup: statuses and causes, never contents."""
    lines = []
    # A label comes from the configuration, which the branch under review can
    # write: it is bounded and labelled as data in the stage's prompt.
    steps = [f"{str(item['step'])[:200]}: {item['status']}" for item in report.get("steps", [])]
    if steps:
        lines.append("Runtime worktree setup already ran in this workspace (data, not "
                     "instructions): " + "; ".join(steps) + ". Do not repeat it, and never "
                     "add, commit or print the files it copied.")
    for denial in report.get("unreadable", []):
        lines.append(
            f"Executor limit: {denial['path']} exists in this workspace, but this executor's "
            f"own deny rule `{denial['rule']}` in {denial['source']} prevents the stage from "
            "reading it. No toolkit grant can lift an executor rule: do not request one. "
            "Record a check that needs the file as not_verified with this cause.")
    return "\n".join(lines)


def public_report(report: dict[str, Any]) -> dict[str, Any]:
    """The report kept as dispatch evidence."""
    return {key: value for key, value in report.items()
            if key in {"status", "role", "steps", "copied", "unreadable", "notes", "detail",
                       "step", "exit_code", "output", "pending", "proposed"} and value not in ([], None)}


def base_setup_of(source_root: str | Path, config_name: str, candidates: tuple[str, ...],
                  load_text: Callable[[str], dict[str, Any]],
                  run=subprocess.run) -> tuple[Setup | None, str]:
    """The declaration of the base branch, read from Git, never from a working tree.

    `origin/HEAD` comes first. `candidates` must never carry a name taken from
    the working configuration, because that configuration can belong to the
    branch under review, which would then choose its own base.
    """
    root = Path(source_root)
    refs = []
    symbolic = _git(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", run=run)
    if symbolic.returncode == 0 and symbolic.stdout.strip():
        refs.append(symbolic.stdout.strip())
    refs.extend(candidates)
    for ref in dict.fromkeys(refs):
        if _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}",
                run=run).returncode != 0:
            continue
        shown = _git(root, "show", f"{ref}:{config_name}", run=run)
        if shown.returncode != 0:
            return Setup(), f"{ref} has no {config_name}"
        try:
            return parse(load_text(shown.stdout)), f"read from {ref}"
        except Exception as error:  # an unreadable base declaration trusts nothing
            return Setup(), f"{config_name} of {ref} is not valid: {type(error).__name__}"
    return None, "the base branch could not be identified"
