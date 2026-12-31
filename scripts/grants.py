"""Sensitive sandbox grants: what a stage asks for, what it really opens, who agreed.

A stage that hits a sandbox restriction reports an `environment_blocker`. When
that blocker names a resource registered here, the runtime does not widen the
sandbox on the agent's word. It asks the person, or uses a decision the person
already made, and it says what the permission really opens on this executor and
platform, which may be more than the resource asked for: Codex on Linux cannot
allow the Docker socket alone, only every local Unix socket.

Three answers exist. *This cycle* lives in this process only, applies to the
remaining dispatches of the cycle, and is never written down, so it cannot reach
another session. It is offered only where the executor applies the grant per
dispatch. *Persistent* is stored per user, outside every checkout, keyed by the
repository and by a fingerprint of the real scope: when the scope changes, the
stored answer no longer applies and the person is asked again. *Deny* is also
stored for the exact scope until revoked; checks needing it stay unverified.

Without a person to ask, nothing is widened: the cycle stops and carries the
question, and a later run applies the answer through `--grant`.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import shlex
import sys
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

#: Answers a person can give, as `--grant ID=<answer>` spells them.
ALLOW_CYCLE = "cycle"
ALLOW_PERSISTENT = "persistent"
ALLOW_GLOBAL = "forever"
DENY = "deny"
ANSWERS = (ALLOW_CYCLE, ALLOW_PERSISTENT, ALLOW_GLOBAL, DENY)

#: What `ConsentBroker.request` can return besides an answer.
PENDING = "pending"
UNSUPPORTED = "unsupported"

STORE_SCHEMA = 2

#: The source of a `--grant` answer kept for this run only, never stored.
RUN_ONLY_SOURCE = "--grant (this run)"

#: Consent kinds whose operation carries its own `scope_policy`: the answers a
#: person may give are the ones that policy lists, whatever the stage role.
REDUCED_GUARANTEE_KIND = "reduced_guarantee_consent"
#: A worktree setup decision (#589): the runtime runs it, not an executor.
WORKTREE_SETUP_KIND = "worktree_setup_consent"
SCOPE_POLICY_KINDS = frozenset({REDUCED_GUARANTEE_KIND, WORKTREE_SETUP_KIND})
#: The executor name of a decision the runtime itself acts on.
RUNTIME_EXECUTOR = "runtime"


def _source_rank(source: str | None) -> int:
    """How near a decision is to the work in hand: a smaller number wins."""
    if source in ("--grant", RUN_ONLY_SOURCE, "project configuration"):
        return 0
    return 1 if source == "cycle" else 2


class GrantError(ValueError):
    """A grant request, answer, or stored decision the runtime refuses."""


@dataclass(frozen=True)
class GrantScope:
    """What one grant opens for one executor on one platform."""

    executor: str
    platform: str
    #: The real reach of the permission, which may exceed the resource.
    effective: str
    risks: str
    #: Whether the executor applies the grant to one dispatch and nothing else,
    #: which is what makes a temporary answer safe to offer.
    isolated_per_dispatch: bool


@dataclass(frozen=True)
class SensitiveGrant:
    id: str
    resource: str
    reason: str
    scopes: tuple[GrantScope, ...]
    #: Words in a blocker's command or error that name this resource, for a
    #: blocker that does not carry `resource` itself.
    terms: tuple[str, ...] = ()
    operation: dict[str, Any] | None = None
    sandbox: dict[str, Any] | None = None

    def scope_for(self, executor: str, platform: str) -> GrantScope | None:
        return next((scope for scope in self.scopes
                     if scope.executor == executor and scope.platform == platform), None)

    def matches(self, blocker: dict) -> bool:
        if blocker.get("resource") == self.id:
            return True
        if blocker.get("kind") != "sandbox_local_access":
            return False
        text = f"{blocker.get('command', '')} {blocker.get('error', '')}".lower()
        return any(term in text for term in self.terms)

    def fingerprint(self, scope: GrantScope) -> str:
        """Identify what a stored answer agreed to, so a wider scope asks again."""
        material = json.dumps([self.id, scope.executor, scope.platform, scope.effective],
                              ensure_ascii=True)
        return hashlib.sha256(material.encode("utf-8")).hexdigest()


COMMAND_OPTIONS = ["this cycle", "this repository", "forever", "deny"]
#: Roles that review untrusted changes: only repository-bound evidence grants
#: may use the forever scope there.
NO_GLOBAL_ROLES = frozenset({"review", "rereview"})


def consent_role(role: str | None) -> str | None:
    """Review and rereview share one decision; `stage_permissions` keeps the same rule."""
    return "review" if role in NO_GLOBAL_ROLES else role


def credential_role_allowed(operation: dict[str, Any] | None, role: str) -> bool:
    sensitive = (operation or {}).get("sensitive", {})
    return (not sensitive.get("stores") or role in {"implement", "resolve"}
            or operation is not None and operation.get("role") == role
            and sensitive.get("cycle_only") is True)


def evidence_scope_allowed(operation: dict[str, Any] | None, repo: str, role: str) -> bool:
    op = operation or {}
    return not op.get("evidence_repo") or (op["evidence_repo"] == repo and op.get("role") == role)


def command_options(role: str, *, unique_path: str | None = None,
                    evidence_repo: str | None = None) -> list[str]:
    """The scopes offered for an exact operation.

    An operation naming a path unique to one dispatch or session can never
    match again, so only this cycle is offered; a pattern grant stays
    available as an edited answer (#439 AC-14).
    """
    if unique_path:
        return ["this cycle", "deny"]
    return [option for option in COMMAND_OPTIONS
            if option != "forever" or role not in NO_GLOBAL_ROLES or evidence_repo]


def unique_path(op: dict[str, Any] | None) -> str | None:
    """The dispatch- or session-unique path an exact operation names, if any."""
    from stage_permissions import dispatch_unique_path
    return dispatch_unique_path(op)


def identifier(op: dict[str, Any]) -> str:
    return "command_" + hashlib.sha256(json.dumps(
        op, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


PATTERN_COMMAND_LIMIT = 4096
PATTERN_LIMIT = 1024


def pattern_matches(pattern: str, command: str) -> bool:
    """Run Python's regex engine in a time-bounded process, never in the hook.

    Structural validation rejects dangerous forms at creation; the process
    budget also covers ambiguous alternatives and adjacent repetitions.
    No shell is involved and no command being matched is executed.
    """
    if len(command) > PATTERN_COMMAND_LIMIT or len(pattern) > PATTERN_LIMIT:
        return False
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-c",
             "import json,re,sys; p,c=json.load(sys.stdin); print(int(re.fullmatch(p,c) is not None))"],
            input=json.dumps([pattern, command]), text=True, capture_output=True, timeout=0.5)
        return result.returncode == 0 and result.stdout.strip() == "1"
    except (OSError, subprocess.TimeoutExpired):
        return False


def validate_pattern(pattern: str, positive: list[str], negative: list[str]) -> None:
    """Validate before asking or saving, with an actionable rejection reason."""
    if not isinstance(pattern, str) or not pattern.strip():
        raise GrantError("pattern is empty")
    if len(pattern) > PATTERN_LIMIT:
        raise GrantError(f"pattern exceeds {PATTERN_LIMIT} characters")
    try:
        compiled = re.compile(pattern)
        # Python's own regex AST avoids guessing repetition from escaped text.
        # Python 3.11+ keeps the parser in the re package; the sre_* shims are
        # deprecated and absent from newer interpreters.
        try:
            _parser = importlib.import_module("re._parser")
            _constants = importlib.import_module("re._constants")
        except ImportError:
            _parser = importlib.import_module("sre_parse")
            _constants = importlib.import_module("sre_constants")
        tree = _parser.parse(pattern, 0)
        repeats = {_constants.MAX_REPEAT, _constants.MIN_REPEAT}
        if (possessive := getattr(_constants, "POSSESSIVE_REPEAT", None)) is not None:
            repeats.add(possessive)

        def inspect(nodes, repeated=False):
            for kind, value in nodes:
                if kind in repeats:
                    minimum, maximum, children = value
                    if repeated:
                        raise GrantError("nested repetition can cause catastrophic backtracking")
                    if maximum != _constants.MAXREPEAT and maximum > PATTERN_COMMAND_LIMIT:
                        raise GrantError("pattern repetition exceeds command length limit")
                    inspect(children, True)
                elif kind == _constants.SUBPATTERN:
                    inspect(value[-1], repeated)
                elif kind == _constants.BRANCH:
                    if repeated:
                        raise GrantError("repeated alternatives can cause catastrophic backtracking")
                    for branch in value[1]:
                        inspect(branch, repeated)
                elif kind in {_constants.GROUPREF, _constants.GROUPREF_EXISTS,
                              _constants.ASSERT, _constants.ASSERT_NOT}:
                    raise GrantError("backreferences and lookarounds are not bounded pattern grants")
        inspect(tree)
    except (re.error, OverflowError) as error:
        raise GrantError(f"invalid pattern: {error}") from error
    if compiled.fullmatch("") is not None:
        raise GrantError("pattern matches the empty command")
    if (not isinstance(positive, list) or not isinstance(negative, list)
            or not positive or not negative):
        raise GrantError("positive and negative example commands must be non-empty lists")
    if any(not isinstance(item, str) or not item
                                           for item in [*positive, *negative]):
        raise GrantError("positive and negative example commands are required")
    for example in positive:
        if not pattern_matches(pattern, example):
            raise GrantError(f"positive example does not match within the budget: {example}")
    for example in negative:
        if len(example) > PATTERN_COMMAND_LIMIT or pattern_matches(pattern, example):
            raise GrantError(f"negative example matches or exceeds the length limit: {example}")


def make_pattern_grant(pattern: str, role: str, executor: str, platform: str, *,
                       proposer: str, justification: str, positive: list[str],
                       negative: list[str], compound: bool = False) -> SensitiveGrant:
    if not isinstance(compound, bool):
        raise GrantError("compound must be a boolean")
    validate_pattern(pattern, positive, negative)
    if not proposer or not justification:
        raise GrantError("a pattern needs its proposer and justification")
    op = {"version": 2, "role": consent_role(role), "tool": "Bash",
          "pattern": {"regex": pattern}, "proposer": proposer,
          "justification": justification, "positive": positive, "negative": negative}
    if compound:
        op["compound"] = True
    return make_grant(op, executor, platform)


def pattern_covers_operation(pattern: dict[str, Any], op: dict[str, Any]) -> bool:
    """A simple-command matcher never implicitly authorizes shell source."""
    from stage_permissions import normalized_command
    shell = op.get("pattern", {}).get("words", [])[:1] == ["<SHELL>"]
    return not op.get("guard_consent") and not op.get("sensitive") and (not shell or pattern.get("compound") is True) and pattern_matches(
        pattern.get("pattern", {}).get("regex", ""), normalized_command(op))



def _command_program(op: dict[str, Any]) -> str | None:
    """The program a Bash operation runs, after its environment prefixes."""
    for word in op.get("pattern", {}).get("words", []):
        if isinstance(word, dict) and "env" in word:
            continue
        if isinstance(word, str) and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", word):
            continue
        return os.path.basename(word).removesuffix(".exe") if isinstance(word, str) else None
    return None


def compose_warnings(op: dict[str, Any] | None) -> list[str]:
    compose = (op or {}).get("compose")
    warnings = compose.get("warnings") if isinstance(compose, dict) else None
    return [str(item) for item in warnings] if isinstance(warnings, list) else []


def compose_timeout(op: dict[str, Any] | None) -> bool:
    compose = (op or {}).get("compose")
    return isinstance(compose, dict) and compose.get("resolution") == "timeout"


#: The answers each `scope_policy` accepts, in the order a hint lists them.
SCOPE_POLICY_ANSWERS = {
    "cycle": (ALLOW_CYCLE, DENY),
    "cycle_repository": (ALLOW_CYCLE, ALLOW_PERSISTENT, DENY),
    "cycle_repository_global": (ALLOW_CYCLE, ALLOW_PERSISTENT, ALLOW_GLOBAL, DENY),
}


def answer_choices(op: dict[str, Any] | None) -> tuple[str, ...]:
    """The `--grant` answers `apply_answer` accepts for this operation.

    A hint that lists an answer the operation refuses sends the user into the
    same stop again, so the hint and the check read the same table.
    """
    operation = op or {}
    if operation.get("kind") in SCOPE_POLICY_KINDS:
        policy = operation.get("scope_policy")
        return SCOPE_POLICY_ANSWERS.get(policy, (DENY,)) if isinstance(policy, str) else (DENY,)
    sensitive = operation.get("sensitive")
    if (isinstance(sensitive, dict) and sensitive.get("cycle_only")) or compose_timeout(operation):
        return (ALLOW_CYCLE, DENY)
    return (ALLOW_CYCLE, ALLOW_PERSISTENT, ALLOW_GLOBAL, DENY)


def make_grant(op: dict[str, Any], executor: str, platform: str) -> SensitiveGrant:
    pattern = json.dumps(op, sort_keys=True)
    program = _command_program(op) if op.get("tool") == "Bash" else "edit"
    risks = ("Destructive deletion can permanently remove data." if program in {"rm", "rmdir", "unlink"}
             else "Modifies the exact edit target." if program == "edit"
             else "Docker access is in practice root on the host." if program == "docker"
             else "May read, change or execute data with the user's privileges.")
    warnings = compose_warnings(op)
    if warnings:
        risks += " Compose warnings: " + "; ".join(warnings) + "."
    if op.get("sensitive"):
        risks = op["sensitive"]["warning"] + " " + risks
    if op.get("guard_consent"):
        risks = ("Exact interpreter consent: options and aliases may execute programs or write outside the cycle; "
                 "publication guards cannot inspect hidden operations. "
                 "Unknown Git option arity leaves the remaining operation opaque. "
                 "The target and every argument remain exact; prior grants do not reach review. " + risks)
    if program == "docker":
        risks += (" The hook recomputes the effective Compose configuration before each run; "
                  "a changed configuration asks again.") if op.get("compose") and not compose_timeout(op) else ""
    elif program != "edit":
        # Indirect Docker (#398): the hook sees this command, never what it starts.
        risks += (" With docker_host granted, this command and anything it starts reach "
                  "Docker without a per-operation check.")
    risks += (" An interpreter's internal operations cannot be inspected by the hook; "
              "only external isolation enforces restrictions inside it.")
    if op.get("version") == 2:
        risks += (" A regex grants every matching normalized command, including interpreters. "
                  "Git, publication, credential and redirect guards still apply to each command; "
                  "a match grants nothing for a protected command.")
        if op.get("compound"):
            risks += " Compound pattern: authorizes every segment of matching shell source."
    return SensitiveGrant(
        identifier(op), "the command pattern" if op.get("version") == 2 else "the exact stage operation", "outside the stage table",
        (GrantScope(executor, platform, pattern, risks, True),),
        operation=op)


#: The placeholder shapes a stored Bash word may take (#398).
_WORD_SHAPES = ({"tmpdir"}, {"checkout"}, {"env", "tmpdir"}, {"env", "checkout"},
                {"option", "tmpdir"}, {"option", "checkout"}, {"tool_results"},
                {"env", "tool_results"}, {"option", "tool_results"}, {"evidence"})


def _valid_word(word: Any) -> bool:
    return isinstance(word, str) or (
        isinstance(word, dict) and set(word) in _WORD_SHAPES
        and all(isinstance(value, str) for value in word.values()))


def from_entry(entry: dict[str, Any]) -> SensitiveGrant | None:
    definition = entry.get("sandbox")
    if isinstance(definition, dict):
        version = definition.get("version")
        fields = {"version", "kind", "parameter", "source"}
        if version == 2:
            fields.add("role")
        if version not in (1, 2) or set(definition) != fields:
            return None
        if version == 2 and definition.get("role") not in {"review", "rereview", "security", "issue_review"}:
            return None
        try:
            return sandbox_grant(definition["kind"], definition["parameter"],
                                 source=definition["source"], role=definition.get("role"))
        except (GrantError, KeyError, TypeError, OSError, RuntimeError):
            return None
    op = entry.get("operation")
    if isinstance(op, dict) and op.get("kind") == WORKTREE_SETUP_KIND:
        # A worktree setup decision (#589) is bound to its exact text or file list.
        from worktree_setup import grant_from_operation
        return grant_from_operation(op, str(entry.get("platform")))
    if isinstance(op, dict) and op.get("version") == 2:
        try:
            if op.get("tool") != "Bash" or not isinstance(op.get("role"), str):
                return None
            return make_pattern_grant(op["pattern"]["regex"], op["role"],
                                      str(entry.get("executor")), str(entry.get("platform")),
                                      proposer=op["proposer"], justification=op["justification"],
                                      positive=op["positive"], negative=op["negative"],
                                      compound=op.get("compound", False))
        except (GrantError, KeyError, TypeError, AttributeError):
            return None
    if (not isinstance(op, dict) or op.get("version") != 1
            or not isinstance(op.get("role"), str) or not isinstance(op.get("pattern"), dict)
            or op.get("tool") not in {"Bash", "Edit", "Write", "MultiEdit", "NotebookEdit"}
            or not set(op) <= {"version", "role", "tool", "pattern", "compose", "check", "guard_consent", "sensitive", "evidence_repo"}
            or ("evidence_repo" in op and (not isinstance(op["evidence_repo"], str) or not op["evidence_repo"]))
            or ("sensitive" in op and not isinstance(op["sensitive"], dict))
            or ("guard_consent" in op and op["guard_consent"] is not True)
            or ("check" in op and not isinstance(op["check"], str))
            or ("compose" in op and not (isinstance(op["compose"], dict)
                                         and (isinstance(op["compose"].get("config_sha256"), str)
                                              or compose_timeout(op) and op.get("guard_consent") is True)))):
        return None
    pattern = op["pattern"]
    if op["tool"] == "Bash":
        words = pattern.get("words")
        if (not isinstance(words, list) or not words
                or any(not _valid_word(word) for word in words)
                or _command_program(op) is None
                or not set(pattern) <= {"words", "redirects", "cwd"}
                or ("cwd" in pattern and not isinstance(pattern["cwd"], (str, type(None))))
                or not isinstance(pattern.get("redirects"), list)):
            return None
    elif not isinstance(pattern.get("target"), str):
        return None
    return make_grant(op, str(entry.get("executor")), str(entry.get("platform")))



def refusal_question(grant: SensitiveGrant, scope: GrantScope, role: str,
                     question_id: str, blocker: dict[str, Any] | None) -> dict[str, Any]:
    command = str((blocker or {}).get("command", ""))
    reason = str((blocker or {}).get("error", grant.reason))
    op = grant.operation or {}
    warnings = compose_warnings(op)
    # A disclosed host access comes before the generic risk, so it is never cut.
    warned = f"WARNING: {'; '.join(warnings)[:160]}. " if warnings else ""
    if op.get("sensitive"):
        warned = op["sensitive"]["warning"] + " "
    if op.get("guard_consent") and not compose_timeout(op):
        warned = ("WARNING: interpreter consent; options and aliases can execute programs or write outside the cycle; "
                  "publication guards cannot inspect hidden operations. "
                  "Unknown Git option arity leaves the remaining operation opaque. " + warned)
    if (blocker or {}).get("unresolved_directory"):
        warned += ("WARNING: a directory change cannot be resolved; relative operands are "
                   "checked only for credential-store names. ")
    check = op.get("check")
    skip = (f"Alternative: skip; check {str(check)[:60]} stays unverified and the cycle continues. "
            if check else "Alternative: skip; affected checks stay not_verified. ")
    configured = str((blocker or {}).get("configured_command") or "")
    detail = (f" Configured command: {configured}." if configured else "")
    regex = op.get("pattern", {}).get("regex")
    compound = ("Compound pattern: all segments of matching shell source are authorized. "
                if op.get("compound") else "")
    regex_note = f" Regex: {regex[:80]}." if regex else ""
    unique = unique_path(op)
    # Said before the generic text, so the 600-character cut never drops it.
    scope_note = (f" Offered for this cycle or as a pattern grant only: {unique[-60:]} is unique "
                  "to one dispatch or session, so a repository or forever grant could never "
                  "match again." if unique else "")
    if op.get("evidence_repo"):
        scope_note += " The declared evidence file matches later dispatches of this repository and role."
    from stage_permissions import TOOL_RESULTS_OPERAND, normalized_command
    try:
        saved = TOOL_RESULTS_OPERAND in normalized_command(op) if op.get("tool") == "Bash" else False
    except (KeyError, TypeError, AttributeError):
        saved = False
    if saved:
        scope_note += (f" {TOOL_RESULTS_OPERAND} matches any saved output of the current "
                       "session, whose content may be untrusted.")
    if op.get("sensitive"):
        sensitive = op["sensitive"]
        moves = sensitive.get("movements", [])
        binding = (" Bindings: " + "; ".join(
            f"{move['remote']} {move['ref']} {move['before'] or 'absent'} -> {move['after'] or 'deleted'}"
            for move in moves)) if moves else ""
        # A push option such as --receive-pack/--exec or a Git alias runs a
        # program; the ref warning alone would not disclose that.
        executes = ("WARNING: options or aliases in this command can execute programs. "
                    if op.get("guard_consent") else "")
        return {"id": question_id,
                "prompt": (f"{role}: {executes}{sensitive['warning']} {command[:140]}.{binding} "
                           "Full bindings are in the consent record. Approve this exact operation?")[:600],
                "options": (["this cycle", "deny"] if sensitive.get("cycle_only") else
                            command_options(role, unique_path=unique)),
                "recommended": None, "blocks": [f"grant:{grant.id}"]}
    if op.get("kind") == WORKTREE_SETUP_KIND:
        from worktree_setup import question_text
        return {"id": question_id, "prompt": question_text(op)[:600],
                "options": ["this cycle", "this repository", "deny"],
                "recommended": None, "blocks": [f"grant:{grant.id}"]}
    if op.get("kind") == "reduced_guarantee_consent":
        policy = op.get("scope_policy")
        options = ["this cycle", "deny"]
        if policy in {"cycle_repository", "cycle_repository_global"}:
            options.insert(1, "this repository")
        if policy == "cycle_repository_global":
            options.insert(2, "forever")
        return {"id": question_id,
                "prompt": (f"WARNING: reduced_guarantee_consent for {op.get('setting')} "
                           f"from {op.get('source')} ({op.get('layer')}). "
                           f"Effective value: {json.dumps(op.get('value'), sort_keys=True)[:100]}. "
                           f"Disabled guarantees: {', '.join(op.get('disabled_guarantees', []))}. "
                           f"Unguarded operations: {', '.join(('force-push', 'base-push', 'ref deletion', 'credential access'))}. "
                           "A grant never overrides executor, managed-policy, operating-system, "
                           "provider or infrastructure limits. Consent is bound to this exact "
                           f"configuration fingerprint {op.get('fingerprint')}.")[:600],
                "options": options, "recommended": None,
                "blocks": [f"grant:{grant.id}"]}
    return {"id": question_id,
            "prompt": (f"{role}: {warned}{compound}{command[:140]}.{scope_note}{detail[:120]} " +
                       ("Exact only; earlier grants do not reach review. " if op.get("guard_consent") else
                        "The answer is bound to this repository and role. " if op.get("evidence_repo") else
                        "The answer holds in every stage role. ") +
                       "Pattern grants never bypass Git, credential or redirect guards. "
                       "Interpreter internals require external isolation. "
                       f"{regex_note} {skip}"
                       f"Outside table: {reason[:40]}. Risk: {scope.risks[:60]} "
                       "Pro: finish this operation. Con: extra access persists for the selected scope. "
                       "Protected commands receive no pattern authorization.")[:600],
            "options": (["this cycle", "deny"] if compose_timeout(op) or op.get("sensitive", {}).get("cycle_only") else
                        command_options(str((grant.operation or {}).get("role", role)), unique_path=unique,
                                        evidence_repo=op.get("evidence_repo"))),
            "recommended": None,
            "blocks": [f"grant:{grant.id}"]}



DOCKER_HOST = SensitiveGrant(
    id="docker_host",
    resource="the host Docker daemon",
    reason="a stage's checks need Docker, such as containers or docker compose",
    scopes=(
        GrantScope(
            executor="codex", platform="linux",
            effective=("every local Unix socket the user can reach, not only "
                       "Docker's: also ssh-agent, D-Bus and any other local "
                       "service socket. Codex on Linux cannot allow one socket alone. "
                       "The stage can also write Docker's configuration and persistent "
                       "state under DOCKER_CONFIG (by default ~/.docker), including "
                       "contexts, plugins and credential-helper configuration"),
            risks=("Docker acts as root on the host, ssh-agent can sign with your keys, "
                   "and Docker configuration/state writes persist after the dispatch. "
                   "Network domains and read-only review checkouts stay as they are"),
            isolated_per_dispatch=True,
        ),
        GrantScope(
            executor="claude", platform="linux",
            effective=("every reachable Unix socket, including Docker, ssh-agent, "
                       "D-Bus and other local service sockets, for the whole dispatch; "
                       "Claude's command hook permits docker compose up, down, ps, logs "
                       "and build, and asks a separate exact-command consent for "
                       "compose run and every other Docker command. The stage can also "
                       "write Docker's configuration and persistent state under "
                       "DOCKER_CONFIG (by default ~/.docker), including contexts, "
                       "plugins and credential-helper configuration"),
            risks=("Access to the Docker daemon is in practice root on the host, and "
                   "ssh-agent can sign with your keys. A consented command that runs "
                   "Docker indirectly reaches it without a per-operation check. "
                   "Docker configuration/state writes persist after the dispatch"),
            isolated_per_dispatch=True,
        ),
    ),
    terms=("docker",),
)

LOCAL_SOCKETS = SensitiveGrant(
    id="local_sockets", resource="loopback TCP sockets without Docker access",
    reason="checks need TCP bind/connect on localhost",
    scopes=(GrantScope(
        executor="codex", platform="linux",
        effective="loopback TCP bind/connect (IPv4 and IPv6); no external domains or Unix sockets are added",
        risks="the stage can reach local TCP services; Docker and AF_UNIX remain closed unless separately granted",
        isolated_per_dispatch=True,
    ),),
    terms=("127.0.0.1", "::1", "af_inet", "localhost"),
)

GRANTS: dict[str, SensitiveGrant] = {grant.id: grant for grant in (DOCKER_HOST, LOCAL_SOCKETS)}


def canonical_writable(value: str) -> str:
    """A precise home path, disjoint from credentials in both directions."""
    from stage_permissions import CREDENTIAL_STORES, GH_CREDENTIAL_STORE
    if not isinstance(value, str) or not value or "\x00" in value:
        raise GrantError("writable grant needs an absolute path under HOME")
    if value.startswith("~") and value != "~" and not value.startswith("~/"):
        raise GrantError("writable grant can expand only the current user's HOME")
    lexical_home = Path(os.path.abspath(Path.home()))
    home = lexical_home.resolve()
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise GrantError("writable grant needs an absolute path under HOME")
    lexical = Path(os.path.abspath(path))
    try:
        real = path.resolve()
        protected = (*CREDENTIAL_STORES, GH_CREDENTIAL_STORE, "~/.gnupg", "~/.azure",
                     "~/.kube", "~/.config/gcloud", "~/.netrc", "~/.npmrc",
                     "~/.pypirc", "~/.git-credentials", "~/.config/code-cycle",
                     "~/.config/code-cycle-toolkit")
        stores = [lexical_home / item[2:] for item in protected]
        stores.append(default_store_path().expanduser())
        # Accept both spellings so a canonical definition survives replay when
        # HOME uses a Windows short name or symlink. The real target must still
        # stay below resolved HOME, and both spellings retain store checks.
        if (not any(boundary in lexical.parents for boundary in (lexical_home, home))
                or real == home or home not in real.parents):
            raise GrantError("writable grant must be strictly under HOME")
        for target in (lexical, real):
            if target in (lexical_home / ".cache", home / ".cache"):
                raise GrantError("cache grants need an exact tool directory under ~/.cache")
            for store in stores:
                for denied in (store, store.resolve()):
                    if target == denied or target in denied.parents or denied in target.parents:
                        raise GrantError(f"writable grant overlaps protected store {store}")
    except (OSError, RuntimeError) as error:
        raise GrantError(f"cannot canonicalize writable grant: {error}") from error
    return str(real)


def canonical_domains(value: str | list[str]) -> list[str]:
    """Exact IDNA hosts only; no URLs, ports, wildcards or implicit children."""
    values = value.split(",") if isinstance(value, str) else value
    if not isinstance(values, list) or not values:
        raise GrantError("network grant needs a non-empty domain set")
    hosts = set()
    for item in values:
        if not isinstance(item, str):
            raise GrantError("network grant domains must be strings")
        try:
            host = item.strip().rstrip(".").encode("idna").decode("ascii").lower()
        except UnicodeError as error:
            raise GrantError("invalid IDNA domain") from error
        if (len(host) > 253 or not host or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split("."))):
            raise GrantError(f"invalid exact domain {item!r}")
        hosts.add(host)
    return sorted(hosts)


def sandbox_grant(kind: str, parameter: Any, *, source: str, role: str | None = None) -> SensitiveGrant:
    """Build a validated definition, never an authorization from agent text."""
    if source not in {"explicit --grant", "validated configuration", "observed sandbox denial"}:
        raise GrantError("sandbox parameter needs a runtime-validated source")
    if role is not None and role not in {"review", "rereview", "security", "issue_review"}:
        raise GrantError("sandbox review grant needs an exact review role")
    if kind == "writable":
        parameter = canonical_writable(parameter)
        effective = f"write exactly {parameter}; implement and resolve stages only"
        risks = ("writes persist; agent hooks, permissions or shell startup code may run "
                 "outside the sandbox in later sessions")
    elif kind == "network":
        parameter = canonical_domains(parameter)
        effective = f"network to exact domains {', '.join(parameter)}; implement and resolve stages only"
        risks = "requests may send project data to these domains; no implicit subdomains"
    else:
        raise GrantError(f"unknown sandbox grant kind {kind!r}")
    if role:
        effective = effective.replace("implement and resolve stages only", f"{role} stage only, this cycle")
    material = json.dumps([2, kind, parameter, role] if role else [1, kind, parameter],
                          separators=(",", ":"), ensure_ascii=True)
    grant_id = "sandbox_" + hashlib.sha256(material.encode()).hexdigest()
    return SensitiveGrant(
        grant_id, effective, "an explicitly defined sandbox resource is needed",
        tuple(GrantScope(executor, "linux", effective, risks, True)
              for executor in ("codex", "claude")),
        sandbox={"version": 2 if role else 1, "kind": kind, "parameter": parameter, "source": source,
                 **({"role": role} if role else {})})


def sandbox_token(grant: SensitiveGrant) -> str:
    definition = grant.sandbox
    if definition is None:
        return grant.id
    # Revalidate at dispatch, including symlinks changed since consent.
    rebuilt = sandbox_grant(definition["kind"], definition["parameter"], source=definition["source"],
                            role=definition.get("role"))
    if rebuilt.id != grant.id:
        raise GrantError("sandbox parameter changed since consent")
    parameter = definition["parameter"]
    return ((definition["role"] + ":" if definition.get("role") else "") + definition["kind"]
            + ":" + (",".join(parameter) if isinstance(parameter, list) else parameter))


def current_platform() -> str:
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "macos"
    if os.name == "nt":
        return "windows"
    return sys.platform


def parse_grant_options(values: list[str] | tuple[str, ...]) -> dict[str, str]:
    """Read repeated `--grant ID=cycle|persistent|deny` options."""
    answers: dict[str, str] = {}
    for value in values:
        grant_id, separator, answer = value.rpartition("=")
        role = None
        parameter_token = grant_id
        if grant_id.partition(":")[0] in {"review", "rereview", "security", "issue_review"}:
            role, _, parameter_token = grant_id.partition(":")
        dynamic = parameter_token.startswith(("writable:", "network:"))
        if dynamic:
            kind, _, parameter = parameter_token.partition(":")
            grant_id = sandbox_token(sandbox_grant(kind, parameter, source="explicit --grant", role=role))
            if role and answer not in {ALLOW_CYCLE, DENY}:
                raise GrantError("review sandbox grants support cycle or deny only")
        if (not separator or (not dynamic and grant_id not in GRANTS and not re.fullmatch(r"(?:command|sandbox)_[0-9a-f]{64}", grant_id))
                or answer not in ANSWERS or (answer == ALLOW_GLOBAL and grant_id in GRANTS)):
            raise GrantError(
                f"--grant must be ID={'|'.join(ANSWERS)} with ID one of "
                f"{', '.join(sorted(GRANTS))}, not {value!r}")
        if answers.get(grant_id, answer) != answer:
            raise GrantError(f"--grant {grant_id} was given two different answers")
        answers[grant_id] = answer
        if dynamic and answer == ALLOW_GLOBAL:
            raise GrantError("sandbox grants support cycle, persistent or deny only")
    return answers


def default_store_path() -> Path:
    override = os.environ.get("CODE_CYCLE_CONSENT_FILE")
    if override:
        return Path(override)
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "code-cycle" / "consents.json"


def load_resume_requests(directory: Path, repo_id: str, task_id: str) -> tuple[dict[str, Any], ...]:
    """Read the latest permission definitions asked for this exact work item."""
    try:
        paths = sorted(directory.glob("decisions-*.json"))
    except OSError:
        return ()
    requests: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in reversed(paths):
        try:
            if not path.is_file() or path.stat().st_size > 1_000_000:
                continue
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if (not isinstance(record, dict) or record.get("repo") != repo_id
                or str(record.get("task")) != str(task_id)):
            continue
        # `permissions` are the requests a stop asked; `grantable` holds the
        # complete definitions of the other ids the same record shows (#664).
        permissions = [item for key in ("permissions", "grantable")
                       if isinstance(record.get(key), list) for item in record[key]]
        for item in permissions:
            if not isinstance(item, dict):
                continue
            grant_id = item.get("grant")
            if isinstance(grant_id, str) and grant_id in seen:
                continue
            requests.append(item)
            if isinstance(grant_id, str):
                seen.add(grant_id)
    return tuple(requests)


class ConsentStore:
    """Persistent answers, per user and outside every checkout."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path if path is not None else default_store_path()

    def _read(self) -> dict:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"schema": STORE_SCHEMA, "repos": {}}
        except (OSError, ValueError) as error:
            raise GrantError(f"{self.path}: unreadable consent store: {error}") from error
        if (not isinstance(payload, dict) or payload.get("schema") not in (1, STORE_SCHEMA)
                or not isinstance(payload.get("repos"), dict)):
            raise GrantError(f"{self.path}: not a consent store this runtime can read")
        if payload["schema"] == 1:
            payload["repos"] = {
                repo: {grant_id: {entry["fingerprint"]: entry}
                       for grant_id, entry in entries.items()
                       if isinstance(entry, dict) and isinstance(entry.get("fingerprint"), str)}
                for repo, entries in payload["repos"].items() if isinstance(entries, dict)
            }
            payload["schema"] = STORE_SCHEMA
        if any(not isinstance(entries, dict) or any(not isinstance(scopes, dict)
                   for scopes in entries.values()) for entries in payload["repos"].values()):
            raise GrantError(f"{self.path}: malformed repository decisions")
        if not isinstance(payload.get("revocations", []), list):
            raise GrantError(f"{self.path}: malformed revocation history")
        return payload

    def load(self, repo_id: str, grant: SensitiveGrant, scope: GrantScope, *,
             allow_global: bool = True) -> str | None:
        """`allow`, `deny`, or None (UNKNOWN), for this exact scope only.

        A stage that never receives global grants (`review`, `rereview`) passes
        `allow_global=False`: the decision is then read from the repository only.
        """
        payload = self._read()
        entries = (payload["repos"].get(repo_id) or {}).get(grant.id, {})
        entry = entries.get(grant.fingerprint(scope)) if isinstance(entries, dict) else None
        operation = getattr(grant, "operation", None)
        evidence_repo = (operation or {}).get("evidence_repo")
        if evidence_repo and repo_id not in {evidence_repo, "*"} and not repo_id.startswith("cycle:"):
            return None
        if (entry is None and operation and allow_global and not repo_id.startswith("cycle:")
                and (operation.get("role") not in NO_GLOBAL_ROLES or evidence_repo)):
            entry = (payload["repos"].get("*") or {}).get(grant.id, {}).get(grant.fingerprint(scope))
        if (not isinstance(entry, dict)
                or entry.get("fingerprint") != grant.fingerprint(scope)
                or entry.get("decision") not in ("allow", "deny")):
            return None
        return entry["decision"]

    def allowed_scopes(self, repo_id: str) -> dict[str, str | None]:
        """Each scope the store allows for the repository now, with when it was decided.

        An entry counts only while its fingerprint still matches the real
        scope of its grant, the rule `load` applies. Raises `GrantError` when
        the file cannot be read or validated, so a caller infers nothing from it.
        """
        return {f"{entry['grant']}: {entry['effective_scope']}": entry.get("decided_at")
                for entry in self.list(repo_id) if entry["status"] == "GRANTED"
                and entry["repo"] in {"*", repo_id}}

    def list(self, repo_id: str) -> list[dict[str, Any]]:
        """Current scope-valid decisions. History never authorizes access."""
        decisions = []
        payload = self._read()
        sources = list(dict.fromkeys(("*", repo_id)))
        for key in payload["repos"]:
            try:
                identity = json.loads(key.removeprefix("cycle:")) if key.startswith("cycle:") else None
            except ValueError:
                continue
            if isinstance(identity, list) and len(identity) == 3 and identity[0] == repo_id:
                sources.append(key)
        for source, grant_id, entries in (
                (source, grant_id, entries) for source in dict.fromkeys(sources)
                for grant_id, entries in (payload["repos"].get(source) or {}).items()):
            if not isinstance(entries, dict):
                continue
            for fingerprint, entry in entries.items():
                if not isinstance(entry, dict) or entry.get("decision") not in ("allow", "deny"):
                    continue
                grant = GRANTS.get(grant_id) or from_entry(entry)
                if grant is None or grant.id != grant_id:
                    continue
                evidence_repo = (grant.operation or {}).get("evidence_repo")
                if evidence_repo and repo_id not in {evidence_repo, "*"} and not repo_id.startswith("cycle:"):
                    continue
                scope = grant.scope_for(str(entry.get("executor")), str(entry.get("platform")))
                if (scope is None or fingerprint != grant.fingerprint(scope)
                        or entry.get("fingerprint") != fingerprint):
                    continue
                decisions.append({**entry, "grant": grant_id, "source": "consents.json", "repo": source,
                                  "status": "GRANTED" if entry["decision"] == "allow" else "DENIED",
                                  "effective_scope": scope.effective})
        return decisions

    def cycle_for(self, repo_id: str, task_id: str) -> str | None:
        """Recover the latest command-consent lineage when resuming this work item."""
        candidates = []
        for entry in self.list(repo_id):
            source = entry["repo"]
            if not source.startswith("cycle:"):
                continue
            try:
                identity = json.loads(source.removeprefix("cycle:"))
            except ValueError:
                continue
            if isinstance(identity, list) and len(identity) == 3 and identity[:2] == [repo_id, task_id]:
                candidates.append((entry["decided_at"], identity[2]))
        return max(candidates)[1] if candidates else None

    def revoke(self, repo_id: str, grant: SensitiveGrant, scope: GrantScope) -> bool:
        """Return a stored decision to UNKNOWN and retain a separate audit record."""
        payload = self._read()
        entries = (payload["repos"].get(repo_id) or {}).get(grant.id, {})
        entry = entries.pop(grant.fingerprint(scope), None)
        revoked_at = datetime.now(timezone.utc).isoformat()
        if entry is not None:
            payload.setdefault("revocations", []).append({
                "repo": repo_id, "grant": grant.id, **entry, "revoked_at": revoked_at,
            })
        # A decision holds in every role (#500): an entry stored under another
        # role for the same operation is the same decision, so it goes too, even
        # when this role never stored one.
        operation = getattr(grant, "operation", None)
        dropped = 0
        if operation:
            before = len(payload.get("revocations", []))
            self._drop_equivalent(payload, repo_id, grant, operation,
                                  (entry or {}).get("executor", scope.executor),
                                  (entry or {}).get("platform", scope.platform),
                                  lambda other: True, revoked_at=revoked_at)
            dropped = len(payload.get("revocations", [])) - before
        if entry is None and not dropped:
            return False
        self._write(payload)
        return True

    @staticmethod
    def _drop_equivalent(payload, repo_id, grant, operation, executor, platform, selected,
                         *, reason=None, revoked_at=None) -> None:
        """Remove the entries of other grants that decide the same operation.

        Equivalent means equal apart from the role. Each removal stays in the
        revocation audit trail.
        """
        revoked_at = revoked_at or datetime.now(timezone.utc).isoformat()
        role_bound = operation.get("sensitive", {}).get("role_bound") or operation.get("evidence_repo")
        same = operation if role_bound else {**operation, "role": None}
        for other_id, others in list((payload["repos"].get(repo_id) or {}).items()):
            if other_id == grant.id or not isinstance(others, dict):
                continue
            for key, other in list(others.items()):
                stored = other.get("operation") if isinstance(other, dict) else None
                if (isinstance(stored, dict) and (stored if role_bound else {**stored, "role": None}) == same
                        and other.get("executor") == executor
                        and other.get("platform") == platform and selected(other)):
                    others.pop(key)
                    payload.setdefault("revocations", []).append({
                        "repo": repo_id, "grant": other_id, **other, "revoked_at": revoked_at,
                        **({"reason": reason} if reason else {})})

    def save(self, repo_id: str, grant: SensitiveGrant, scope: GrantScope,
             decision: str) -> None:
        if decision not in ("allow", "deny"):
            raise GrantError(f"invalid stored decision {decision!r}")
        payload = self._read()
        payload["repos"].setdefault(repo_id, {}).setdefault(grant.id, {})[grant.fingerprint(scope)] = {
            "decision": decision,
            "fingerprint": grant.fingerprint(scope),
            "executor": scope.executor,
            "platform": scope.platform,
            "decided_at": datetime.now(timezone.utc).isoformat(),
            **({"operation": grant.operation} if getattr(grant, "operation", None) else {}),
            "user_approval": {"decision": decision, "source": "consent answer"},
            "executed_commands": [],
            **({"sandbox": grant.sandbox} if grant.sandbox else {}),
        }
        # The latest decision is the one in force: an opposite decision for the
        # same operation stored under another role is superseded, and kept in
        # the audit trail (#500).
        operation = getattr(grant, "operation", None)
        if operation:
            self._drop_equivalent(payload, repo_id, grant, operation, scope.executor,
                                  scope.platform, lambda other: other.get("decision") != decision,
                                  reason=f"superseded by a later {decision} ({grant.id})")
        self._write(payload)

    def record_execution(self, repo_id: str, grant: SensitiveGrant, scope: GrantScope,
                         command: str) -> None:
        """Append observed execution evidence; never creates authorization."""
        payload = self._read()
        entries = (payload["repos"].get(repo_id) or {}).get(grant.id, {})
        entry = entries.get(grant.fingerprint(scope))
        if not isinstance(entry, dict) or entry.get("decision") != "allow":
            raise GrantError("cannot record execution without an existing approved grant")
        entry.setdefault("executed_commands", []).append({
            "command": command, "at": datetime.now(timezone.utc).isoformat()})
        self._write(payload)

    def _write(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".consents-", dir=self.path.parent)
        try:
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise


def question(grant: SensitiveGrant, scope: GrantScope, *, role: str,
             question_id: str = "Q-001", blocker: dict[str, Any] | None = None) -> dict:
    """The consent question, in the shape `stop_questions` defines."""
    if getattr(grant, "operation", None):
        return refusal_question(grant, scope, role, question_id, blocker)
    options = []
    if scope.isolated_per_dispatch:
        options.append(f"Allow for this cycle ({ALLOW_CYCLE})")
    options += [f"Allow persistently for this repository ({ALLOW_PERSISTENT})",
                f"Deny ({DENY})", f"Use exact-HEAD CI; leave local checks unverified ({DENY})"]
    if grant.sandbox and grant.sandbox.get("role"):
        options = [f"Allow for this cycle ({ALLOW_CYCLE})", f"Deny ({DENY})"]
    # The answer is not per stage: say who else receives it.
    operation = str((blocker or {}).get("command") or grant.reason)[:60]
    # Full scope/risks and unabridged operation accompany the request record.
    effective = scope.effective if len(scope.effective) <= 120 else scope.effective[:117] + "..."
    risks = scope.risks if len(scope.risks) <= 120 else scope.risks[:117] + "..."
    prompt = (f"The {role} stage needs {grant.resource} for {operation}. "
              f"Alternative: exact-HEAD CI; local checks stay unverified. "
              f"Opens {effective}. Risk: {risks}. {reach(scope)}")
    if grant.sandbox:
        prompt = (f"Risk: {risks}. The {role} stage requests {grant.resource}. Opens {effective}. "
                  "Only implement and resolve receive this grant. "
                  "Alternative: leave affected checks not_verified.")
        if grant.sandbox.get("role"):
            prompt = (f"Risk: {risks}. The {role} stage requests {grant.resource}. Opens {effective}. "
                      "This separate review grant lasts this cycle only.")
    return {
        "id": question_id,
        "prompt": prompt[:597] + "..." if len(prompt) > 600 else prompt,
        "options": options,
        "recommended": None,
        "blocks": [f"grant:{grant.id}"],
    }


def reach(scope: GrantScope) -> str:
    """Which dispatches an allow reaches, beyond the stage that asked."""
    return (f"An allow reaches every later {scope.executor} stage of the cycle "
            "(of the repository, if persistent), including reviews of untrusted "
            "pull requests.")


def answer_from_option(option: str) -> str | None:
    """Map a chosen option back to its answer token."""
    if option == "this cycle":
        return ALLOW_CYCLE
    if option == "this repository":
        return ALLOW_PERSISTENT
    for answer in ANSWERS:
        if option.rstrip().endswith(f"({answer})") or option.strip() == answer:
            return answer
    return None


@dataclass
class PermissionRequest:
    grant: SensitiveGrant
    scope: GrantScope
    role: str
    question: dict
    blocker: dict[str, Any] | None = None

    def record(self) -> dict:
        op = self.grant.operation or {}
        return {
            "grant": self.grant.id, "resource": self.grant.resource,
            **({"kind": op["kind"]} if op.get("kind") in SCOPE_POLICY_KINDS else {}),
            "executor": self.scope.executor, "platform": self.scope.platform,
            "effective_scope": self.scope.effective, "risks": self.scope.risks,
            "temporary_offered": self.scope.isolated_per_dispatch,
            "role": self.role,
            "answer_with": (f"--grant {shlex.quote(sandbox_token(self.grant))}=<answer>"
                            if self.grant.sandbox else f"--grant {self.grant.id}=<answer>"),
            "operation": (self.blocker or {}).get("command", self.grant.reason),
            "observed_error": (self.blocker or {}).get("error"),
            "alternative": "exact-HEAD CI; local checks remain not_verified",
            **({"sandbox": self.grant.sandbox} if self.grant.sandbox else {}),
            **({"pattern": self.grant.operation,
                "pros": "finish the requested operation",
                "cons": "extra user-level access for the selected scope",
                "global_never_covers": sorted(NO_GLOBAL_ROLES),
                **({"dispatch_unique_path": unique_path(op), "offered_scope": "cycle or pattern grant"}
                   if unique_path(op) else {}),
                **({"warnings": compose_warnings(op)} if compose_warnings(op) else {}),
                **({"check": op["check"],
                    "alternative": "skip; the check is recorded unverified and the cycle continues"}
                   if op.get("check") else {})}
               if op else {}),
            **({"fingerprint": op["fingerprint"],
                "disabled_guarantees": op["disabled_guarantees"],
                "provenance": op["provenance"],
                "source": op["source"], "layer": op["layer"]}
               if op.get("kind") == "reduced_guarantee_consent" else {}),
        }


@dataclass
class ConsentBroker:
    """Decide, for one cycle, which sensitive grants its dispatches receive."""

    repo_id: str
    platform: str = field(default_factory=current_platform)
    store: ConsentStore | None = None
    #: Answers given for this run, from `--grant`.
    answers: dict[str, str] = field(default_factory=dict)
    #: Grants the project configuration authorizes in advance.
    preauthorized: frozenset[str] = frozenset()
    #: Asks a person and returns an answer token, or None when nobody can answer.
    prompt: Callable[[dict], str | dict[str, Any] | None] | None = None
    granted_ids: set[str] = field(default_factory=set)
    denied_ids: set[str] = field(default_factory=set)
    pending: list[PermissionRequest] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: Best-effort audit observer; never used to authorize a grant.
    observer: Callable[..., None] | None = None
    #: Scope fingerprints of the questions a person was shown for this work
    #: item. Only those scopes keep a `--grant` answer beyond the run.
    asked: frozenset[str] = frozenset()
    _cycle_answers: dict[str, str] = field(default_factory=dict)
    _consumed_answers: set[str] = field(default_factory=set)
    _observed: dict[str, str | None] = field(default_factory=dict)
    operations: dict[str, SensitiveGrant] = field(default_factory=dict)
    resume_requests: tuple[dict[str, Any], ...] = ()
    #: The complete definition of every refused operation this run showed a
    #: person an id for, asked or not, so a later `--grant` can rebuild it (#664).
    definitions: dict[str, PermissionRequest] = field(default_factory=dict)
    cycle_id: str | None = None
    task_id: str | None = None

    def __post_init__(self) -> None:
        for token in list(self.answers):
            role = None
            parameter_token = token
            if token.partition(":")[0] in {"review", "rereview", "security", "issue_review"}:
                role, _, parameter_token = token.partition(":")
            if parameter_token.startswith(("writable:", "network:")):
                kind, _, parameter = parameter_token.partition(":")
                grant = sandbox_grant(kind, parameter, source="explicit --grant", role=role)
                if grant.id in self.answers and self.answers[grant.id] != self.answers[token]:
                    raise GrantError(f"{grant.id} was given two different answers")
                self.operations[grant.id] = grant
                self.answers[grant.id] = self.answers.pop(token)

    @property
    def cycle_scope(self) -> str | None:
        if self.cycle_id and self.task_id:
            return "cycle:" + json.dumps([self.repo_id, self.task_id, self.cycle_id])
        return f"cycle:{self.cycle_id}:{self.repo_id}" if self.cycle_id else None

    @property
    def registry(self) -> dict[str, SensitiveGrant]:
        if self.store is not None:
            try:
                entries = self.store.list(self.repo_id) + (
                    self.store.list(self.cycle_scope) if self.cycle_scope else [])
            except GrantError as error:
                self.notes.append(f"{error}; no stored authorization applied")
                entries = []
            for entry in entries:
                grant = from_entry(entry)
                if grant is not None:
                    previous = self.operations.get(grant.id)
                    if previous is not None:
                        from dataclasses import replace
                        grant = replace(grant, scopes=tuple(dict.fromkeys((*previous.scopes, *grant.scopes))))
                    self.operations[grant.id] = grant
        return {**GRANTS, **self.operations}

    def command_entries(self, executor: str, role: str) -> tuple[dict[str, Any], ...]:
        """The decisions in force for a stage, whatever role each was given in (#500).

        Identity is the operation or pattern itself, never the role that was
        asked. The one exception stays: a global grant never reaches a reviewer.
        Decisions about one operation are reduced to one before the policy sees
        them: the narrower source wins (this run, then this cycle, then the
        repository) exactly as it does for a single grant, and a denial wins a
        tie, so a stale entry of another role never masks a later decision.
        """
        from stage_permissions import same_operation
        winners: list[tuple[dict[str, Any], str, int]] = []
        allow_global = role not in NO_GLOBAL_ROLES
        for grant in self.registry.values():
            op = getattr(grant, "operation", None)
            scope = grant.scope_for(executor, self.platform)
            if not (op and scope is not None):
                continue
            if not credential_role_allowed(op, role):
                continue
            if op.get("sensitive", {}).get("role_bound") and op.get("role") != role:
                continue
            if not evidence_scope_allowed(op, self.repo_id, role):
                continue
            answer, source = self._resolve(grant, scope, allow_global=allow_global or bool(op.get("evidence_repo")))
            if compose_timeout(op) and answer != DENY and source not in {"cycle", "--grant"}:
                continue
            if answer is None:
                continue
            decision, rank = ("deny" if answer == DENY else "allow"), _source_rank(source)
            for index, (kept, kept_decision, kept_rank) in enumerate(winners):
                if same_operation(kept, op):
                    if (rank, decision != "deny") < (kept_rank, kept_decision != "deny"):
                        winners[index] = (op, decision, rank)
                    break
            else:
                winners.append((op, decision, rank))
        return tuple({"operation": op, "decision": decision} for op, decision, _ in winners)

    def prepare_answers(self, executor: str, role: str) -> None:
        """Resolve resume answers before the selected executor is dispatched."""
        for grant_id in self.answers:
            if grant_id in GRANTS:
                continue
            grant = self.registry.get(grant_id)
            # Always consulted: a recorded request also proves the scope was
            # shown, so the answer persists even for a stored definition (#664).
            recorded = self._resume_grant(grant_id)
            if grant is None and recorded is not None:
                grant = self.operations[grant_id] = recorded
            if grant is not None and not credential_role_allowed(grant.operation, role):
                continue
            if grant is not None and not evidence_scope_allowed(grant.operation, self.repo_id, role):
                continue
            if grant is not None and grant.sandbox and not self._sandbox_role(grant, role):
                continue
            if grant is None:
                note = (f"{grant_id}: resume grant cannot apply; no matching grant is registered. "
                        f"{self._resume_failure(grant_id)} "
                        "Check the id against this work item's latest decisions record. Nothing "
                        "is stored for this answer; it applies in this run only if a stage is "
                        "refused exactly this operation.")
            else:
                # The runtime, not the routed executor, acts on a setup decision (#589).
                runtime_owned = (grant.operation or {}).get("kind") == WORKTREE_SETUP_KIND
                scope = grant.scope_for(RUNTIME_EXECUTOR if runtime_owned else executor,
                                        self.platform)
                if scope is None:
                    note = f"{grant_id}: resume grant cannot apply; no scope for {executor}/{self.platform}"
                else:
                    try:
                        self._resolve(grant, scope)
                    except GrantError as error:
                        note = f"{grant_id}: resume grant cannot apply; {error}"
                    else:
                        continue
            if note not in self.notes:
                self.notes.append(note)

    def _resume_failure(self, grant_id: str) -> str:
        """Name the lookup that failed, so an unapplied answer is never silent (#486)."""
        where = f"repository {self.repo_id}, task {self.task_id}"
        recorded = [request for request in self.resume_requests if request.get("grant") == grant_id]
        if not recorded:
            return (f"Failed lookup: no permission request with this id is recorded for {where}; "
                    "the id is missing or belongs to another repository or work item.")
        executors = sorted({str(request.get("executor")) for request in recorded})
        return (f"Failed scope: the request recorded for {where} (executor "
                f"{', '.join(executors)}) no longer rebuilds this id with the same scope and "
                "risks; the recorded decision is stale.")

    def _resume_grant(self, grant_id: str) -> SensitiveGrant | None:
        """Rebuild a grant only from this task's recorded permission request."""
        for request in self.resume_requests:
            if request.get("grant") != grant_id:
                continue
            executor = request.get("executor")
            platform = request.get("platform")
            if not isinstance(executor, str) or not isinstance(platform, str):
                continue
            entry: dict[str, Any] = {"executor": executor, "platform": platform}
            if isinstance(request.get("pattern"), dict):
                entry["operation"] = request["pattern"]
            if isinstance(request.get("sandbox"), dict):
                entry["sandbox"] = request["sandbox"]
            pattern = request.get("pattern")
            if isinstance(pattern, dict) and pattern.get("kind") == "reduced_guarantee_consent":
                effective = request.get("effective_scope")
                risks = request.get("risks")
                isolated = request.get("temporary_offered")
                setting = pattern.get("setting")
                source = pattern.get("source")
                layer = pattern.get("layer")
                bound_executor = pattern.get("executor")
                provenance = pattern.get("provenance")
                guarantees = pattern.get("disabled_guarantees")
                role = pattern.get("role")
                if (not isinstance(effective, str) or not isinstance(risks, str)
                        or not isinstance(isolated, bool) or not isinstance(setting, str)
                        or not isinstance(source, str) or not isinstance(layer, str)
                        or not isinstance(bound_executor, str) or bound_executor != executor
                        or not isinstance(provenance, str)
                        or not isinstance(guarantees, list)
                        or not all(isinstance(item, str) for item in guarantees)
                        or not isinstance(role, str) or request.get("role") != role):
                    continue
                from reduced_guarantees import binding, grant_for
                record = binding(
                    setting=setting, value=pattern.get("value"), source=source,
                    layer=layer, executor=bound_executor, guarantees=guarantees,
                    provenance=provenance)
                grant = grant_for(record, platform, role)
                if grant.id != grant_id or grant.operation != pattern:
                    continue
            elif isinstance(pattern, dict) and pattern.get("kind") == WORKTREE_SETUP_KIND:
                from worktree_setup import grant_from_operation
                grant = grant_from_operation(pattern, platform)
            else:
                grant = from_entry(entry)
            if grant is None or grant.id != grant_id:
                continue
            effective = request.get("effective_scope")
            risks = request.get("risks")
            isolated = request.get("temporary_offered")
            if not isinstance(effective, str) or not isinstance(risks, str) or not isinstance(isolated, bool):
                continue
            scope = grant.scope_for(executor, platform)
            if (scope is None or scope.effective != effective or scope.risks != risks
                    or scope.isolated_per_dispatch != isolated):
                continue
            self.asked = self.asked | {grant.fingerprint(scope)}
            return grant
        return None

    def _compose_drift(self, grant: SensitiveGrant) -> tuple[str, str] | None:
        operation: dict[str, Any] = grant.operation or {}
        current = operation.get("compose")
        if not isinstance(current, dict):
            return None
        current_hash = current.get("config_sha256")
        if not isinstance(current_hash, str):
            return None

        def same_except_hash(previous: dict[str, Any]) -> bool:
            candidate = previous.get("compose")
            if not isinstance(candidate, dict) or not isinstance(candidate.get("config_sha256"), str):
                return False
            left, right = dict(operation), dict(previous)
            left_compose, right_compose = dict(current), dict(candidate)
            left_compose.pop("config_sha256", None)
            right_compose.pop("config_sha256", None)
            left["compose"], right["compose"] = left_compose, right_compose
            return left == right and candidate["config_sha256"] != current_hash

        candidates: list[dict[str, Any]] = [
            candidate.operation for candidate in self.registry.values()
            if candidate.id != grant.id and candidate.operation is not None
        ]
        candidates.extend(
            pattern for request in self.resume_requests
            if isinstance((pattern := request.get("pattern")), dict)
        )
        for previous in reversed(candidates):
            if same_except_hash(previous):
                return previous["compose"]["config_sha256"], current_hash
        return None

    def _with_compose_drift(self, asked: dict[str, Any], grant: SensitiveGrant) -> dict[str, Any]:
        hashes = self._compose_drift(grant)
        if hashes is None:
            return asked
        previous, current = hashes
        note = f"Compose config_sha256 changed: previous {previous}; current {current}. "
        return {**asked, "prompt": note + str(asked.get("prompt", ""))}

    def record_executions(self, commands: list[str], executor: str, policy: Any,
                          cwd: str | None, *, observed: list[dict[str, Any]] | None = None) -> None:
        from stage_permissions import operation, protected_reason, same_operation
        if self.store is None:
            return
        execution_grants = [grant for grant in self.registry.values()
                          if (grant.operation or {}).get("version") == 2
                          or (grant.operation or {}).get("sensitive")
                          or (grant.operation or {}).get("guard_consent")
                          or (grant.operation or {}).get("pattern", {}).get("words", [])[:1] == ["<SHELL>"]]
        if not execution_grants:
            return
        retained = {record["command"]: record["operation"] for record in observed or []
                    if isinstance(record, dict) and isinstance(record.get("command"), str)
                    and isinstance(record.get("operation"), dict)}
        for command in commands:
            if command not in retained and protected_reason("Bash", {"command": command}, policy, cwd):
                continue
            try:
                op = retained.get(command) or operation("Bash", {"command": command}, policy, cwd)
                for grant in execution_grants:
                    stored = grant.operation or {}
                    scope = grant.scope_for(executor, self.platform)
                    if (scope is None or not (same_operation(stored, op)
                            if stored.get("version") == 1 else pattern_covers_operation(stored, op))):
                        continue
                    for repo in (self.cycle_scope, self.repo_id, "*"):
                        if repo and self.store.load(repo, grant, scope) == "allow":
                            try:
                                self.store.record_execution(repo, grant, scope, command)
                                break
                            except GrantError:
                                continue
            except (ValueError, OSError, TypeError) as error:
                self.notes.append(f"execution audit unavailable: {type(error).__name__}")

    def _observe(self, kind, grant, scope, role, answer=None, source=None) -> None:
        if self.observer is not None:
            try:
                self.observer(kind, grant, scope, role, answer, source)
            except Exception as error:
                self.notes.append(f"consent audit failed ({type(error).__name__})")

    def grant_for(self, blocker: dict) -> SensitiveGrant | None:
        return next((grant for grant in self.registry.values() if grant.matches(blocker)), None)

    @staticmethod
    def _sandbox_role(grant: SensitiveGrant, role: str) -> bool:
        definition = grant.sandbox or {}
        return (role == definition["role"] if definition.get("role")
                else role in {"implement", "resolve"})

    def request_definition(self, blocker: dict, executor: str, *, role: str) -> SensitiveGrant | None:
        """Ask for an explicit definition; tool output is only a suggestion.

        A definition is not consent: request() subsequently shows its canonical
        scope and asks the normal permission question. Noninteractive callers
        retain the definition question and can resume with an exact --grant.
        """
        if blocker.get("kind") not in {"sandbox_network_access", "sandbox_filesystem_access"}:
            return None
        kind = "network" if blocker["kind"] == "sandbox_network_access" else "writable"
        material = json.dumps([kind, role, blocker.get("command")], sort_keys=True)
        grant_id = "sandbox_" + hashlib.sha256(material.encode()).hexdigest()
        template = SensitiveGrant(grant_id, f"an explicit {kind} definition", "sandbox denial omits its target", ())
        scope = GrantScope(executor, self.platform, "no access until an exact definition is validated and consented",
                           "guessing a target could grant unrelated access", True)
        prefix = "" if role in {"implement", "resolve"} else role + ":"
        suggestion = blocker.get("sandbox_suggestion")
        hint = ""
        if isinstance(suggestion, dict) and suggestion.get("kind") == kind:
            hint = (" Untrusted command-output suggestion (confirm or replace): "
                    + json.dumps(suggestion.get("parameter"), ensure_ascii=True)[:160] + ".")
        asked = {"id": f"Q-{len(self.pending) + 1:03d}",
                 "prompt": (f"The {role} sandbox diagnostic cannot establish a trusted {kind} target."
                            f"{hint} Provide its exact {'domain set' if kind == 'network' else 'home path'}; "
                            f"or resume with --grant '{prefix}{kind}:<exact target>=cycle'. "
                            "No access is granted by this definition question."),
                 "options": ["Provide an exact definition", "Leave affected checks not_verified"],
                 "recommended": None, "blocks": [f"grant:{grant_id}"]}
        response = self.prompt({**asked, "definition_kind": kind}) if self.prompt is not None else None
        if response == DENY:
            self.notes.append(f"{kind} definition declined; affected checks stay not_verified")
            return None
        if response is not None:
            try:
                parameter = response.get("parameter") if isinstance(response, dict) else response
                grant = sandbox_grant(kind, parameter, source="validated configuration",
                                      role=None if role in {"implement", "resolve"} else role)
                self.operations[grant.id] = grant
                blocker["resource"] = grant.id
                return grant
            except (GrantError, TypeError, OSError, RuntimeError) as error:
                asked["prompt"] = (f"Definition rejected: {error}. " + asked["prompt"])[:600]
        self._observe("decision_asked", template, scope, role)
        self.pending.append(PermissionRequest(template, scope, role, asked, blocker))
        return None

    def granted(self, executor: str, role: str = "implement") -> tuple[str, ...]:
        """Revalidate effective decisions immediately before each dispatch."""
        granted, denied = set(), set()
        for grant in self.registry.values():
            if (grant.operation or {}).get("kind") == WORKTREE_SETUP_KIND:
                # Never handed to an executor: the runtime asks it where it acts (#589).
                continue
            if not credential_role_allowed(grant.operation, role):
                continue
            if not evidence_scope_allowed(grant.operation, self.repo_id, role):
                continue
            if grant.sandbox is not None:
                if not self._sandbox_role(grant, role):
                    continue
                try:
                    sandbox_token(grant)
                except GrantError as error:
                    self.notes.append(f"{grant.id}: unavailable: {error}; affected checks stay not_verified")
                    continue
            scope = grant.scope_for(executor, self.platform)
            if scope is None:
                if grant.id in self.answers or grant.id in self.preauthorized:
                    note = (f"{grant.id}: unavailable on {executor}/{self.platform}; "
                            "affected checks stay not_verified")
                    if note not in self.notes:
                        self.notes.append(note)
                continue
            try:
                answer, source = self._resolve(grant, scope)
            except GrantError as error:
                self.notes.append(f"{grant.id}: unavailable: {error}; affected checks stay not_verified")
                continue
            if answer in (ALLOW_CYCLE, ALLOW_PERSISTENT, ALLOW_GLOBAL):
                granted.add(grant.id)
            elif answer == DENY:
                denied.add(grant.id)
            # Audit a change of the effective decision, not every revalidation.
            key = grant.fingerprint(scope)
            if self._observed.get(key) != answer:
                self._observed[key] = answer
                if answer is not None:
                    self._observe("decision_answered", grant, scope, role if grant.sandbox else "dispatch", answer, source)
            if grant.sandbox and answer in (ALLOW_CYCLE, ALLOW_PERSISTENT):
                self._observe("decision_answered", grant, scope, role, answer, source)
        self.granted_ids, self.denied_ids = granted, denied
        return tuple(sorted(granted))

    def _resolve(self, grant: SensitiveGrant, scope: GrantScope, *,
                 allow_global: bool = True) -> tuple[str | None, str | None]:
        evidence_repo = (grant.operation or {}).get("evidence_repo")
        if evidence_repo and evidence_repo != self.repo_id:
            return None, None
        if (grant.operation or {}).get("kind") in SCOPE_POLICY_KINDS:
            operation = grant.operation or {}
            allow_global = (allow_global
                            and operation.get("scope_policy") == "cycle_repository_global")
        key = grant.fingerprint(scope)
        if grant.id in self.answers and key not in self._consumed_answers:
            answer = self.answers[grant.id]
            if ((grant.operation or {}).get("kind") in SCOPE_POLICY_KINDS
                    and answer == ALLOW_GLOBAL and not allow_global):
                self.notes.append(f"{grant.id}={answer} does not reach this "
                                  + ("reduced-guarantee" if (grant.operation or {}).get("kind")
                                     == REDUCED_GUARANTEE_KIND else "worktree setup") + " scope")
                return None, None
            # The answer persists only for the scope its question showed; every
            # other registered scope receives it for this run alone.
            persist = key in self.asked
            # A dispatch-unique operation keeps a wider answer for this cycle (#439 AC-14).
            answer = self.apply_answer(grant, scope, answer, persist=persist)
            self._consumed_answers.add(key)
            if answer == ALLOW_GLOBAL and not allow_global:
                # A global answer is stored for the writers; a reviewer never gets it.
                self.notes.append(f"{grant.id}={answer} does not reach this reviewer stage; "
                                  "it applies to the writing stages")
                return None, None
            if persist or answer == ALLOW_CYCLE:
                return answer, "--grant"
            self.notes.append(f"{grant.id}={answer} kept for this run only on "
                              f"{scope.executor}/{scope.platform}: no earlier question "
                              "showed this scope")
            return answer, RUN_ONLY_SOURCE
        # Configuration remains a separate explicit source of authorization.
        cycle_only = (grant.operation or {}).get("sensitive", {}).get("cycle_only")
        if grant.id in self.preauthorized and not compose_timeout(grant.operation) and not cycle_only:
            return ALLOW_PERSISTENT, "project configuration"
        if key in self._cycle_answers:
            if (getattr(grant, "operation", None) and self.cycle_scope and self.store
                    and self._cycle_answers[key] == ALLOW_CYCLE
                    and self.store.load(self.cycle_scope, grant, scope) is None):
                self._cycle_answers.pop(key)
            else:
                return self._cycle_answers[key], "cycle"
        if getattr(grant, "operation", None) and self.cycle_scope and self.store:
            stored = self.store.load(self.cycle_scope, grant, scope)
            if stored is not None:
                return (ALLOW_CYCLE if stored == "allow" else DENY), "cycle"
        if self.store is not None and not cycle_only and not (grant.sandbox and grant.sandbox.get("role")):
            try:
                stored = self.store.load(self.repo_id, grant, scope, allow_global=allow_global)
            except GrantError as error:
                self.notes.append(f"{error}; no stored authorization applied")
                return None, None
            if stored is not None:
                if stored == "allow" and compose_timeout(grant.operation):
                    return None, None
                return (ALLOW_PERSISTENT if stored == "allow" else DENY), "consents.json"
        return None, None

    def listing(self, executor: str) -> list[dict[str, Any]]:
        """Stored decisions plus the effective authorization and its source."""
        stored = self.store.list(self.repo_id) if self.store is not None else []
        for grant in self.registry.values():
            scope = grant.scope_for(executor, self.platform)
            if scope is None:
                continue
            answer, source = self._resolve(grant, scope)
            stored.append({"grant": grant.id, "executor": executor, "platform": self.platform,
                           "effective_scope": scope.effective, "source": source,
                           "effective": True, "status": "UNKNOWN" if answer is None else
                           "DENIED" if answer == DENY else "GRANTED"})
        return stored

    def apply_answer(self, grant: SensitiveGrant, scope: GrantScope, answer: str,
                     *, persist: bool = True) -> str:
        if (grant.operation or {}).get("kind") in SCOPE_POLICY_KINDS:
            if answer not in answer_choices(grant.operation):
                named = ("reduced-guarantee" if (grant.operation or {}).get("kind")
                         == REDUCED_GUARANTEE_KIND else "worktree setup")
                raise GrantError(f"{grant.id}: {answer!r} exceeds the {named} consent scope")
        if (grant.operation or {}).get("sensitive", {}).get("cycle_only") and answer not in {ALLOW_CYCLE, DENY}:
            raise GrantError("this sensitive operation supports this cycle or deny only")
        if compose_timeout(grant.operation) and answer not in {ALLOW_CYCLE, DENY}:
            raise GrantError("Compose resolution timeout supports this cycle or deny only")
        if grant.sandbox is not None:
            sandbox_token(grant)
            if answer not in {ALLOW_CYCLE, ALLOW_PERSISTENT, DENY}:
                raise GrantError("sandbox grants support cycle, persistent or deny only")
            if grant.sandbox.get("role") and answer == ALLOW_PERSISTENT:
                raise GrantError("review sandbox grants support cycle or deny only")
            if grant.sandbox.get("role"):
                persist = False
        unique = unique_path(grant.operation) if answer in {ALLOW_PERSISTENT, ALLOW_GLOBAL} else None
        if unique:
            # Kept for this cycle, where it can still match; never refused (#439 AC-14).
            self.notes.append(f"{grant.id}: {answer} kept for this cycle only; {unique} is "
                              "unique to one dispatch or session and could never match again")
            answer = ALLOW_CYCLE
        if answer == ALLOW_GLOBAL:
            if (grant.operation and grant.operation.get("role") in NO_GLOBAL_ROLES
                    and grant.operation.get("evidence_repo") != self.repo_id):
                raise GrantError(
                    f"{grant.id}: a global grant never covers {grant.operation['role']}; "
                    "answer this cycle or this repository")
            if grant.operation is None or self.store is None:
                raise GrantError("global answers require an exact command and a consent store")
            if not persist:
                return self.apply_answer(grant, scope, ALLOW_CYCLE, persist=False)
            self.store.save("*", grant, scope, "allow")
            self._forget_equivalent_answers(grant, scope, deny=False)
            return answer
        if answer == ALLOW_CYCLE and not scope.isolated_per_dispatch:
            raise GrantError(
                f"{grant.id} cannot be granted for one cycle on {scope.executor}/"
                f"{scope.platform}: the grant would not stay isolated to it")
        if answer == DENY:
            self._cycle_answers.pop(grant.fingerprint(scope), None)
            self._forget_equivalent_answers(grant, scope, deny=True)
            if getattr(grant, "operation", None) and self.cycle_scope and self.store:
                self.store.revoke(self.cycle_scope, grant, scope)
            if persist and self.store is not None:
                self.store.save(self.repo_id, grant, scope, "deny")
            else:
                self._cycle_answers[grant.fingerprint(scope)] = DENY
            self.denied_ids.add(grant.id)
            self.granted_ids.discard(grant.id)
            return answer
        self.granted_ids.add(grant.id)
        self.denied_ids.discard(grant.id)
        self._forget_equivalent_answers(grant, scope, deny=False)
        if answer == ALLOW_CYCLE or (answer == ALLOW_PERSISTENT and not persist):
            self._cycle_answers[grant.fingerprint(scope)] = answer
            if (answer == ALLOW_CYCLE and getattr(grant, "operation", None)
                    and self.cycle_scope and self.store):
                self.store.save(self.cycle_scope, grant, scope, "allow")
        if answer == ALLOW_PERSISTENT and persist:
            if self.store is None:
                raise GrantError(f"{grant.id}: no consent store to keep a persistent answer in")
            self.store.save(self.repo_id, grant, scope, "allow")
        return answer

    def _forget_equivalent_answers(self, grant: SensitiveGrant, scope: GrantScope, *,
                                   deny: bool) -> None:
        """The latest answer is the one in force for the operation, in any role (#500).

        A run-only answer given under another role for the same operation, and
        opposite to this one, is replaced: it would otherwise mask it for the
        rest of this run.
        """
        operation = getattr(grant, "operation", None)
        if not operation or not self._cycle_answers:
            return
        from stage_permissions import same_operation
        for other in self.registry.values():
            other_operation = getattr(other, "operation", None)
            other_scope = other.scope_for(scope.executor, self.platform)
            if (other.id == grant.id or not other_operation or other_scope is None
                    or not same_operation(other_operation, operation)):
                continue
            key = other.fingerprint(other_scope)
            if key in self._cycle_answers and (self._cycle_answers[key] == DENY) != deny:
                self._cycle_answers.pop(key)

    def define(self, grant_id: str, executor: str, *, role: str,
               blocker: dict[str, Any] | None = None) -> bool:
        """Keep a shown operation's complete definition; this grants nothing (#664).

        True when the id names an exact operation registered in this run with a
        scope for the executor: only then can a later `--grant` rebuild it.
        """
        grant = self.operations.get(grant_id)
        scope = grant.scope_for(executor, self.platform) if grant is not None else None
        if grant is None or scope is None or not grant.operation:
            return False
        self.definitions.setdefault(grant_id, PermissionRequest(
            grant, scope, role, question(grant, scope, role=role, blocker=blocker), blocker))
        return True

    def request(self, grant: SensitiveGrant, executor: str, *, role: str,
                blocker: dict[str, Any] | None = None, ask: bool = True) -> str:
        """Answer a stage's request, ask for it, or leave it pending.

        `ask=False` never prompts: an unanswered request is left pending for
        the stop to list (#664).
        """
        if grant.sandbox and not self._sandbox_role(grant, role):
            self.notes.append(f"{grant.id}: writing-stage grant does not reach {role}; checks stay not_verified")
            return UNSUPPORTED
        scope = grant.scope_for(executor, self.platform)
        if scope is None:
            self.notes.append(f"{grant.id} is not available for {executor} on "
                              f"{self.platform}; the sandbox was not widened; affected checks stay not_verified")
            return UNSUPPORTED
        try:
            answer, source = self._resolve(grant, scope)
        except GrantError as error:
            self.notes.append(f"{grant.id}: unavailable: {error}; affected checks stay not_verified")
            return UNSUPPORTED
        if grant.operation and grant.id in self.operations:
            self.define(grant.id, executor, role=role, blocker=blocker)
        if answer is not None:
            self._observed[grant.fingerprint(scope)] = answer
            self._observe("decision_answered", grant, scope, role, answer, source)
            return answer
        if any(item.grant.id == grant.id and item.scope == scope for item in self.pending):
            return PENDING  # already listed for this stop
        validation_error = ""
        while answer is None and self.prompt is not None and ask:
            self._observe("decision_asked", grant, scope, role)
            source = "interactive"
            asked = self._with_compose_drift(
                question(grant, scope, role=role, blocker=blocker), grant)
            if validation_error:
                asked = {**asked, "validation_error": validation_error,
                         "prompt": f"Invalid answer: {validation_error}. " + asked["prompt"]}
            if grant.operation:
                asked = {**asked, "permission_record": PermissionRequest(grant, scope, role, asked, blocker).record()}
            response = self.prompt(asked)
            if response is None:
                break
            try:
                candidate, candidate_scope = grant, scope
                answer = response
                # Edited matchers are new grants; reject before storing any
                # authorization, and retain the original request for retries.
                if isinstance(response, dict):
                    answer = response.get("answer")
                    if "pattern" in response:
                        candidate = make_pattern_grant(
                            response["pattern"], role, executor, self.platform,
                            proposer="user edit", justification=response.get("justification", "edited consent pattern"),
                            positive=response.get("positive", []), negative=response.get("negative", []),
                            compound=response.get("compound", False))
                        refused = (blocker or {}).get("refused_operation") or grant.operation
                        if (not isinstance(refused, dict) or refused.get("version") != 1
                                or not pattern_covers_operation(candidate.operation or {}, refused)):
                            raise GrantError("edited pattern does not cover the refused command")
                        candidate_scope = candidate.scopes[0]
                if not isinstance(answer, str) or answer not in ANSWERS:
                    raise GrantError(f"answer must be one of {', '.join(ANSWERS)}")
                answer = self.apply_answer(candidate, candidate_scope, answer)
                grant, scope = candidate, candidate_scope
                if grant.operation:
                    self.operations[grant.id] = grant
            except GrantError as error:
                validation_error = str(error)
                self.notes.append(f"consent answer rejected: {validation_error}")
                answer = None
                continue
            break
        if answer is None:
            self._observe("decision_asked", grant, scope, role)
            self.pending.append(PermissionRequest(
                grant, scope, role,
                self._with_compose_drift(
                    question(grant, scope, role=role,
                             question_id=f"Q-{len(self.pending) + 1:03d}", blocker=blocker), grant),
                blocker))
            return PENDING
        if answer not in ANSWERS:
            raise GrantError(f"{grant.id}: {answer!r} is not one of {', '.join(ANSWERS)}")
        if source != "interactive":
            answer = self.apply_answer(grant, scope, answer)
        self._observed[grant.fingerprint(scope)] = answer
        self._observe("decision_answered", grant, scope, role, answer, source)
        if answer == DENY:
            self.notes.append(f"{grant.id} denied: only the operations that need it "
                              "are skipped")
        else:
            self.notes.append(f"{grant.id} granted to {executor} for the rest of this "
                              f"cycle ({answer}); it opens {scope.effective}")
        return answer


def denial_context(grant: SensitiveGrant) -> str:
    """What a stage reruns with when a person denied the grant it needed."""
    if grant.operation is not None:
        check = grant.operation.get("check")
        if check:
            # A declined configured check never stops the cycle (#398).
            return (f"The user denied {grant.id} for role {grant.operation['role']}: "
                    f"{json.dumps(grant.operation, sort_keys=True)}. It is configured check "
                    f"{check}: do not run it, record it unverified with cause "
                    f"`permission {grant.id}: deny`, and complete every other step with the "
                    "status the rest of the work earns. This denial is not essential; the "
                    "cycle continues and its final state names the pending check.")
        return (f"The user denied {grant.id} for role {grant.operation['role']}: "
                f"{json.dumps(grant.operation, sort_keys=True)}. Skip this operation; "
                "affected checks stay not_verified. Only an essential denied operation "
                "needs HUMAN_INTERVENTION naming this decision.")
    return (
        f"The user denied {grant.resource} for this stage. Do not try to reach it "
        "again or work around the sandbox. Complete every check and step that "
        "does not need it, report each one that does as not verified because "
        "the permission was denied, and do not count it as passed."
        " Alternative: use exact-HEAD CI as complementary evidence; local checks "
        "remain not_verified. If the denied operation is essential to advance, "
        "report BLOCKED with the denial reason."
    )


def granted_context(grant: SensitiveGrant, scope: GrantScope) -> str:
    if grant.sandbox:
        return (f"The user granted {grant.id}: {scope.effective}. "
                f"Canonical definition: {json.dumps(grant.sandbox, sort_keys=True)}. "
                "Only the stages named in this scope receive it.")
    if grant.operation is not None:
        warnings = compose_warnings(grant.operation)
        compose_note = ""
        if compose_timeout(grant.operation):
            compose_note = (" Compose inspection timed out; this cycle only, without a configuration digest. "
                            + "; ".join(warnings))
        elif grant.operation.get("compose"):
            compose_note = (" The hook recomputes the effective Compose configuration before the run; "
                            "if it changed, the run is refused and asks again. Record the check with "
                            f"its config_sha256 {grant.operation['compose']['config_sha256']}"
                            + (f" and these warnings: {'; '.join(warnings)}" if warnings else "") + ".")
        return (f"The user granted {grant.id} only for role {grant.operation['role']} "
                f"and exact pattern {scope.effective}. This does not widen the sandbox "
                "or authorize another stage role. Interpreter internals depend on external isolation."
                + compose_note)
    return (
        f"The user granted {grant.resource} to this and every later "
        f"{scope.executor} stage of the cycle. The sandbox now opens "
        f"{scope.effective}. Use it only for the checks that need it."
    )


def terminal_prompt(stream_in=None, stream_out=None) -> Callable[[dict], str | dict[str, Any] | None]:
    """Ask on a terminal, one question at a time, and return the answer token."""
    stream_in = stream_in or sys.stdin
    stream_out = stream_out or sys.stderr

    def ask(asked: dict) -> str | dict[str, Any] | None:
        print(f"\nPermission request {asked['id']}: {asked['prompt']}", file=stream_out)
        if "permission_record" in asked:
            print(json.dumps(asked["permission_record"], ensure_ascii=True), file=stream_out)
        for number, option in enumerate(asked["options"], start=1):
            print(f"  {number}. {option}", file=stream_out)
        while True:
            print("Choose a number: ", end="", file=stream_out, flush=True)
            line = stream_in.readline()
            if not line:
                return None
            choice = line.strip()
            if asked.get("definition_kind"):
                if choice in {"2", DENY}:
                    return DENY
                if choice == "1":
                    print("Exact target: ", end="", file=stream_out, flush=True)
                    target = stream_in.readline()
                    return target.strip() if target else None
                return choice
            if choice.startswith("{"):
                try:
                    edited = json.loads(choice)
                    if isinstance(edited, dict) and edited.get("answer") in ANSWERS:
                        return edited
                except ValueError:
                    pass
            if choice.isdigit() and 1 <= int(choice) <= len(asked["options"]):
                return answer_from_option(asked["options"][int(choice) - 1])

    return ask
