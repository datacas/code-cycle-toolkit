"""Reference parser for the Code Cycle machine-readable review record.

The published change-request comment is the durable record. `ORCHESTRATION_RESULT`
is an optional mirror, so every field an analysis needs must survive in the
comment alone. This module is the executable definition of that comment
contract: the skills state it in prose, and this parser is what reads it back.

It is deliberately dependency-free and side-effect-free. It does not call a
code host, choose a model, or score anything; it parses, formats, and checks
the invariants the contract promises.

Three line kinds carry the record:

    #### [CCR-20260918-001] · senior_reviewer · anthropic/sonnet-5→sonnet-5 · high · schema:1
    #### [CCT-20260918-001] · cheap_coder · openai/luna-high→luna-high · high · triaged:<sha> · schema:1
    #### [REV-004] · medium · resolved · valid · blocks:yes — Short title

A review run line is emitted by the skill that opens a review run. A triage run
line is emitted by the skill that freezes dispositions, and anchors them to the
commit every finding was judged against. A finding header is emitted for every
published finding, new or previous.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

SCHEMA_VERSION = 2
VISIBLE_COMMENT_CHARACTER_BUDGET = 1200

SEPARATOR = "·"
ARROW = "→"
TITLE_DASH = "—"

SEVERITIES = ("critical", "high", "medium", "low")
FINDING_STATUSES = ("open", "resolved", "not_applicable")
DISPOSITIONS = (
    "valid",
    "debatable",
    "incorrect",
    "obsolete",
    "needs_clarification",
)

# A finding published by a reviewer has not been triaged yet, and a legacy
# four-token header predates the disposition token. Both read as untriaged.
UNTRIAGED = "-"

REVIEW_RUN_PREFIX = "CCR-"
TRIAGE_RUN_PREFIX = "CCT-"
FINDING_PREFIX = "REV-"
CANDIDATE_PREFIX = "CAL-"

UNKNOWN_MODEL = "?"

_HEADER_RE = re.compile(r"^#{1,6}\s*\[([A-Z]+-[A-Za-z0-9-]+)\]\s*(.*)$")
_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_SCHEMA_RE = re.compile(r"^schema:(\d+)$")
_TRIAGED_RE = re.compile(r"^triaged:(.+)$")
_BLOCKS_RE = re.compile(r"^blocks:(yes|no)$")
_STAGE_EVIDENCE_RE = re.compile(r"<!-- code-cycle-stage\s+(.*?)\s*-->", re.DOTALL)
_FULL_SHA_RE = re.compile(r"[0-9a-f]{40}")

#: Who ran the stage a receipt records (#346). A receipt without the field was
#: published by a stage the runtime dispatched. `manual` is a rereview a person
#: ran outside the runtime and recorded with `manual_rereview.py`; it is never
#: read as a runtime receipt.
RUNTIME_PROVENANCE = "runtime"
MANUAL_PROVENANCE = "manual"
RECEIPT_PROVENANCES = (RUNTIME_PROVENANCE, MANUAL_PROVENANCE)
#: The verdicts a manual rereview may record, and what each declared check may say.
MANUAL_STATUSES = ("APPROVED", "CHANGES_REQUESTED")
MANUAL_CHECK_RESULTS = ("pass", "fail", "not_run")


class ContractError(ValueError):
    """A line claims to follow the contract but violates it."""


class RunLineContractError(ContractError):
    """A run-line error with a stable diagnostic category and offending token."""

    def __init__(self, message: str, *, kind: str, token: str | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.token = token


class FindingCollisionError(ContractError):
    """One stable finding ID was reused for a different finding."""


#: The canonical keys an execution plan receipt carries (#438). Legacy aliases
#: are normalized losslessly before strict validation.
PLAN_RECEIPT_KEYS = ("plan_id", "revision", "digest")
PLAN_RECEIPT_ALIASES = {"plan_revision": "revision", "plan_digest": "digest"}
RECEIPT_KEYS = frozenset({
    "schema", "repo", "change_request_id", "stage", "attempt_id", "head_sha", "status",
    "finding_outcomes", "provenance", *PLAN_RECEIPT_KEYS, "operator", "confirmed_head",
    "checks", "normalization",
})
_ATTEMPT_ID_RE = re.compile(r'"attempt_id"\s*:\s*"([^"]*)"')


@dataclass(frozen=True)
class MalformedReceipt:
    """A receipt that failed the contract, kept apart from the valid ones.

    `attempt_id` is whatever the receipt claims for itself, `None` when it
    cannot be read; the gate uses it to tell a bystander from its own attempt.
    """

    reason: str
    attempt_id: str | None
    raw: str


def _check_receipt(value: object) -> dict:
    if not isinstance(value, dict) or value.get("schema") != 2:
        raise ContractError("stage evidence requires schema 2")
    value = dict(value)
    normalization = value.get("normalization", {})
    if not isinstance(normalization, dict) or set(normalization) - {"original"}:
        raise ContractError("stage evidence normalization must be an object")
    normalization = dict(normalization)
    original = normalization.get("original", {})
    if not isinstance(original, dict):
        raise ContractError("stage evidence normalization.original must be an object")
    original = dict(original)
    for alias, canonical in PLAN_RECEIPT_ALIASES.items():
        if alias not in value:
            continue
        alias_value = value.pop(alias)
        if canonical in value and (type(value[canonical]) is not type(alias_value)
                                   or value[canonical] != alias_value):
            raise ContractError(f"invalid execution plan receipt: conflicting {canonical} and {alias}")
        if canonical not in value:
            value[canonical] = alias_value
        original[alias] = alias_value
    extras = {key: value.pop(key) for key in tuple(value) if key not in RECEIPT_KEYS}
    original.update(extras)
    if original:
        normalization["original"] = original
        value["normalization"] = normalization
    for key in ("repo", "change_request_id", "stage", "attempt_id", "head_sha", "status"):
        if not isinstance(value.get(key), str) or not value[key]:
            raise ContractError(f"stage evidence requires {key}")
    if not _FULL_SHA_RE.fullmatch(value["head_sha"]):
        raise ContractError("stage evidence requires a full head SHA")
    if set(PLAN_RECEIPT_KEYS) & value.keys():
        missing = [key for key in PLAN_RECEIPT_KEYS if key not in value]
        if missing:
            raise ContractError(
                "invalid execution plan receipt: missing " + ", ".join(missing)
                + " (the keys are exactly " + ", ".join(PLAN_RECEIPT_KEYS) + ")")
        for key, valid in (
                ("plan_id", isinstance(value["plan_id"], str)
                 and re.fullmatch(r"[A-Za-z0-9._:#/-]{1,200}", value["plan_id"]) is not None),
                ("revision", type(value["revision"]) is int and value["revision"] >= 1),
                ("digest", isinstance(value["digest"], str)
                 and re.fullmatch(r"[a-f0-9]{64}", value["digest"]) is not None)):
            if not valid:
                raise ContractError(f"invalid execution plan receipt: invalid {key}")
    outcomes = value.get("finding_outcomes", [])
    if not isinstance(outcomes, list):
        raise ContractError("stage evidence outcomes must be a list")
    ids = set()
    for item in outcomes:
        if (not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or not re.fullmatch(r"REV-[0-9]{3,}", item["id"])
                or item.get("status") not in FINDING_STATUSES
                or item["id"] in ids):
            raise ContractError("invalid or duplicate stage evidence outcome")
        ids.add(item["id"])
    provenance = value.get("provenance", RUNTIME_PROVENANCE)
    if provenance not in RECEIPT_PROVENANCES:
        raise ContractError(f"unknown stage evidence provenance {provenance!r}")
    if provenance == MANUAL_PROVENANCE:
        _check_manual(value)
    return value


def read_stage_evidence(text: str) -> tuple[list[dict], list[MalformedReceipt]]:
    """Read every receipt of a comment on its own (#438).

    A receipt that fails the contract is dropped from the first list and
    reported in the second, so it never hides the valid receipts next to it.
    A comment accumulates one receipt per attempt for the life of a change
    request, so one bad receipt must not make the others unreadable.
    """
    receipts: list[dict] = []
    problems: list[MalformedReceipt] = []
    for raw in _STAGE_EVIDENCE_RE.findall(text):
        value: object = None
        try:
            try:
                value = json.loads(raw)
            except ValueError as error:
                raise ContractError("malformed stage evidence") from error
            receipts.append(_check_receipt(value))
        except ContractError as error:
            attempt = value.get("attempt_id") if isinstance(value, dict) else None
            if not isinstance(attempt, str) or not attempt:
                found = _ATTEMPT_ID_RE.search(raw)
                attempt = (found.group(1) or None) if found else None
            problems.append(MalformedReceipt(str(error), attempt, raw))
    return receipts, problems


def stage_evidence(text: str) -> list[dict]:
    """Read schema-2 attempt receipts, never infer claims from finding headers.

    These receipts are provisional evidence, not structured stage verdicts.
    The caller must authenticate their author and match every scope reference.
    It raises on the first malformed receipt; a caller that must keep reading
    the valid receipts next to it uses `read_stage_evidence`.
    """
    receipts, problems = read_stage_evidence(text)
    if problems:
        raise ContractError(problems[0].reason)
    return receipts


def receipt_provenance(receipt: dict) -> str:
    """`runtime` or `manual`: who ran the stage a parsed receipt records."""
    return receipt.get("provenance", RUNTIME_PROVENANCE)


def _check_manual(value: dict) -> None:
    """A manual receipt says what it is, who confirmed it, and what was checked."""
    if value["stage"] != "rereview":
        raise ContractError("a manual receipt records a rereview only")
    if value["status"] not in MANUAL_STATUSES:
        raise ContractError(f"a manual rereview records {' or '.join(MANUAL_STATUSES)}")
    if not isinstance(value.get("operator"), str) or not value["operator"].strip():
        raise ContractError("a manual receipt requires its operator")
    if value.get("confirmed_head") != value["head_sha"]:
        raise ContractError("a manual receipt requires confirmed_head equal to head_sha")
    if value["status"] == "APPROVED" and any(
            item["status"] == "open" for item in value.get("finding_outcomes", [])):
        raise ContractError("a manual APPROVED rereview cannot leave a finding open")
    checks = value.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ContractError("a manual receipt requires the checks the operator declared")
    for item in checks:
        if (not isinstance(item, dict)
                or not isinstance(item.get("name"), str) or not item["name"].strip()
                or item.get("result") not in MANUAL_CHECK_RESULTS
                or not isinstance(item.get("evidence"), str) or not item["evidence"].strip()):
            raise ContractError(
                "a declared check needs a name, a result "
                f"({', '.join(MANUAL_CHECK_RESULTS)}) and its evidence")


def format_stage_evidence(receipt: dict) -> str:
    """The `<!-- code-cycle-stage {JSON} -->` line `stage_evidence` reads back."""
    line = ("<!-- code-cycle-stage "
            + json.dumps(receipt, ensure_ascii=False, sort_keys=True) + " -->")
    if stage_evidence(line) != [receipt]:
        raise ContractError("stage evidence does not read back as written")
    return line


@dataclass(frozen=True)
class ModelSpec:
    """`provider/requested→resolved`, with both sides always written.

    `resolved is None` means the host did not report which model actually ran.
    That is written `?`, and it is information: it says "we could not know",
    which is not the same claim as "it did not change".
    """

    provider: str
    requested: str
    resolved: str | None

    def __str__(self) -> str:
        resolved = UNKNOWN_MODEL if self.resolved is None else self.resolved
        return f"{self.provider}/{self.requested}{ARROW}{resolved}"

    @property
    def drifted(self) -> bool:
        """True only when the host reported a model other than the requested one."""
        return self.resolved is not None and self.resolved != self.requested


@dataclass(frozen=True)
class RunLine:
    """A review run or a triage run.

    `triaged_sha` is set for triage runs only, and is the commit every
    disposition in that run was judged against.
    """

    id: str
    profile: str
    model: ModelSpec
    effort: str
    schema_version: int = SCHEMA_VERSION
    triaged_sha: str | None = None

    @property
    def kind(self) -> str:
        return "triage" if self.id.startswith(TRIAGE_RUN_PREFIX) else "review"


@dataclass(frozen=True)
class Finding:
    """One published finding header.

    `status` is what happened to the code. `disposition` is what the first
    resolver thought of the finding. They are orthogonal and both are needed.
    """

    id: str
    severity: str
    status: str
    blocks_approval: bool
    title: str = ""
    disposition: str = UNTRIAGED
    legacy: bool = False

    @property
    def triaged(self) -> bool:
        return self.disposition != UNTRIAGED


@dataclass(frozen=True)
class ProviderComment:
    """One provider comment with identity metadata kept separate from its body.

    `updated_at` is the provider's last-edit time, when the reader has it; the
    local history store reconciles from it.
    """

    author: str | None
    body: str
    id: str | None = None
    updated_at: str | None = None
    url: str | None = None


@dataclass
class ReviewRecord:
    """Everything the contract lets a later run recover from trusted comments."""

    runs: list[RunLine] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    attribution: dict[str, str] = field(default_factory=dict)
    recovery_notes: list[str] = field(default_factory=list)

    @property
    def review_runs(self) -> list[RunLine]:
        return [run for run in self.runs if run.kind == "review"]

    @property
    def triage_runs(self) -> list[RunLine]:
        return [run for run in self.runs if run.kind == "triage"]

    def finding(self, finding_id: str) -> Finding | None:
        for item in self.findings:
            if item.id == finding_id:
                return item
        return None


def _split_tokens(rest: str) -> list[str]:
    return [token.strip() for token in rest.split(SEPARATOR) if token.strip()]


def parse_model_spec(token: str) -> ModelSpec:
    """Parse `provider/requested→resolved`.

    The arrow is mandatory on both sides, including when they match. A constant
    shape is cheaper to parse than an optional arrow, and it turns "no drift"
    into an observable statement instead of an absence.
    """
    if ARROW not in token:
        raise ContractError(
            f"model spec must always write both sides of {ARROW!r}: {token!r}"
        )
    left, _, resolved = token.partition(ARROW)
    if "/" not in left:
        raise ContractError(f"model spec must be provider/model: {token!r}")
    provider, _, requested = left.partition("/")
    provider, requested, resolved = provider.strip(), requested.strip(), resolved.strip()
    if not provider or not requested or not resolved:
        raise ContractError(f"model spec has an empty component: {token!r}")
    return ModelSpec(
        provider=provider,
        requested=requested,
        resolved=None if resolved == UNKNOWN_MODEL else resolved,
    )


def parse_run_line(line: str) -> RunLine | None:
    """Parse a review or triage run line, or return None when it is not one."""
    match = _HEADER_RE.match(line.strip())
    if match is None:
        return None
    run_id = match.group(1)
    if not run_id.startswith((REVIEW_RUN_PREFIX, TRIAGE_RUN_PREFIX)):
        return None

    tokens = _split_tokens(match.group(2))
    if len(tokens) < 4:
        raise ContractError(f"run line needs profile, model, effort, schema: {line!r}")

    profile, model_token, effort = tokens[0], tokens[1], tokens[2]
    triaged_sha: str | None = None
    schema_version: int | None = None

    for token in tokens[3:]:
        schema_match = _SCHEMA_RE.match(token)
        if schema_match is not None:
            schema_version = int(schema_match.group(1))
            continue
        triaged_match = _TRIAGED_RE.match(token)
        if triaged_match is not None:
            triaged_sha = triaged_match.group(1).strip()
            if not _SHA_RE.match(triaged_sha):
                raise RunLineContractError(
                    f"triaged: needs a commit SHA: {token!r}",
                    kind="invalid_triage_anchor", token=token)
            continue
        raise RunLineContractError(
            f"unknown token in run line: {token!r}",
            kind="unknown_token", token=token)

    if schema_version is None:
        raise ContractError(f"run line is missing schema:<n>: {line!r}")

    run = RunLine(
        id=run_id,
        profile=profile,
        model=parse_model_spec(model_token),
        effort=effort,
        schema_version=schema_version,
        triaged_sha=triaged_sha,
    )
    if run.kind == "triage" and run.triaged_sha is None:
        raise RunLineContractError(
            f"a triage run line must carry triaged:<sha>: {line!r}",
            kind="missing_triage_anchor")
    if run.kind == "review" and run.triaged_sha is not None:
        raise ContractError(f"a review run line must not carry triaged: {line!r}")
    return run


def format_run_line(run: RunLine, level: int = 4) -> str:
    parts = [f"[{run.id}]", run.profile, str(run.model), run.effort]
    if run.triaged_sha is not None:
        parts.append(f"triaged:{run.triaged_sha}")
    parts.append(f"schema:{run.schema_version}")
    return f"{'#' * level} " + f" {SEPARATOR} ".join(parts)


def parse_finding_header(line: str) -> Finding | None:
    """Parse a finding header in either the legacy or the current form.

    Legacy, four tokens:  severity, status, blocks
    Current, five tokens: severity, status, disposition, blocks

    A legacy header reads as `disposition = -`. Live change requests opened
    before this contract must keep working; a header is never rejected merely
    for predating the disposition token.
    """
    match = _HEADER_RE.match(line.strip())
    if match is None:
        return None
    finding_id = match.group(1)
    if not finding_id.startswith(FINDING_PREFIX):
        return None

    rest = match.group(2)
    title = ""
    separator = f" {TITLE_DASH} "
    if separator in rest:
        rest, _, title = rest.partition(separator)
    tokens = _split_tokens(rest)

    if len(tokens) == 3:
        severity, status, blocks = tokens
        disposition, legacy = UNTRIAGED, True
    elif len(tokens) == 4:
        severity, status, disposition, blocks = tokens
        legacy = False
    else:
        raise ContractError(
            f"finding header needs 3 legacy or 4 current tokens, got {len(tokens)}: {line!r}"
        )

    if severity not in SEVERITIES:
        raise ContractError(f"unknown severity {severity!r} in {line!r}")
    if status not in FINDING_STATUSES:
        raise ContractError(f"unknown finding status {status!r} in {line!r}")
    if disposition != UNTRIAGED and disposition not in DISPOSITIONS:
        raise ContractError(f"unknown disposition {disposition!r} in {line!r}")
    blocks_match = _BLOCKS_RE.match(blocks)
    if blocks_match is None:
        raise ContractError(f"expected blocks:yes or blocks:no in {line!r}")

    return Finding(
        id=finding_id,
        severity=severity,
        status=status,
        blocks_approval=blocks_match.group(1) == "yes",
        title=title.strip(),
        disposition=disposition,
        legacy=legacy,
    )


def format_finding_header(finding: Finding, level: int = 4) -> str:
    """Format a finding header in the current five-token form.

    Republishing a legacy finding in the current form is lossless: its
    disposition is written `-`, which is what the legacy header already meant.
    """
    parts = [
        f"[{finding.id}]",
        finding.severity,
        finding.status,
        finding.disposition,
        "blocks:yes" if finding.blocks_approval else "blocks:no",
    ]
    header = f"{'#' * level} " + f" {SEPARATOR} ".join(parts)
    if finding.title:
        header = f"{header} {TITLE_DASH} {finding.title}"
    return header


def parse_attribution_block(text: str) -> dict[str, str]:
    """Parse the calibration attribution block, if the comment carries one.

    The block maps published findings to the review run that produced them. It
    exists only for a paired calibration campaign, is published after the human
    matching, and is not part of the permanent shared contract.
    """
    mapping: dict[str, str] = {}
    pattern = re.compile(
        rf"^[-*]\s*({FINDING_PREFIX}[A-Za-z0-9-]+|{CANDIDATE_PREFIX}[A-Za-z0-9-]+)"
        rf"\s*(?:←|<-)\s*({REVIEW_RUN_PREFIX}[A-Za-z0-9-]+)\s*$"
    )
    for line in text.splitlines():
        match = pattern.match(line.strip())
        if match is not None:
            mapping[match.group(1)] = match.group(2)
    return mapping


def parse_comment(text: str) -> ReviewRecord:
    """Read a published change-request comment into a record.

    Prose around the contract lines is ignored, in any language: only the
    language-neutral tokens are read.
    """
    record = ReviewRecord()
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped.startswith("#"):
            continue
        try:
            run = parse_run_line(stripped)
        except ContractError as error:
            detail = str(error)
            if not isinstance(error, RunLineContractError):
                raise ContractError(f"line {line_number}: {detail}") from error
            if error.kind == "missing_triage_anchor":
                detail = (
                    "missing triaged:<sha>; add `triaged:<sha>` before "
                    "`schema:<n>`, using the commit the findings were judged against"
                )
            elif error.kind == "invalid_triage_anchor":
                detail = (
                    f"invalid token {error.token!r}; replace it with "
                    "`triaged:<40-hex commit SHA>` for the commit the findings were judged against"
                )
            elif error.kind == "unknown_token":
                tokens = _split_tokens(_HEADER_RE.match(stripped).group(2))  # type: ignore[union-attr]
                if (len(tokens) >= 4
                        and tokens[0] in {"review", "resolve", "rereview"}
                        and "/" in tokens[2]):
                    leading = tokens[0] if tokens else ""
                    detail = (
                        f"rejected token {error.token!r}; extra stage token "
                        f"{leading!r} shifts the remaining fields; remove the leading "
                        "stage token"
                    )
            raise ContractError(f"line {line_number}: {detail}") from error
        if run is not None:
            record.runs.append(run)
            continue
        finding = parse_finding_header(stripped)
        if finding is not None:
            record.findings.append(finding)
    record.attribution = parse_attribution_block(text)
    return record


def validate_triage_comment(text: str) -> None:
    """Validate machine-readable contract lines in a triage comment history.

    That includes each `<!-- code-cycle-stage … -->` receipt (#438): a receipt
    that fails the contract cannot be recovered reliably from comment history.
    """
    parse_comment(text)
    _, problems = read_stage_evidence(text)
    if problems:
        raise ContractError(
            "; ".join(f"stage receipt of attempt {problem.attempt_id or '<unreadable>'}: "
                      f"{problem.reason}" for problem in problems))


def validate_staged_triage_comment(text: str) -> None:
    """Validate a new triage comment before publication, including its budget."""
    validate_triage_comment(text)
    validate_visible_comment_budget(text)


def validate_visible_comment_budget(text: str) -> None:
    """Reject staged comments whose visible round summary exceeds its budget."""
    visible_part = text.split("<details>", 1)[0].rstrip()
    if len(visible_part) > VISIBLE_COMMENT_CHARACTER_BUDGET:
        raise ContractError(
            f"visible comment is {len(visible_part)} characters; limit is "
            f"{VISIBLE_COMMENT_CHARACTER_BUDGET}"
        )


def merge_disposition(previous: str | None, incoming: str) -> str:
    """Return the disposition that survives.

    The first resolver that triages a finding assigns its disposition, and it
    is frozen from then on. A later pass judges code that has already been
    fixed, so a second opinion would measure the fix rather than whether the
    finding was real when it was written.
    """
    if previous and previous != UNTRIAGED:
        return previous
    return incoming


def merge_finding(previous: Finding | None, incoming: Finding) -> Finding:
    """Carry a finding forward into a republished comment.

    `status` and approval blocking move with the code. The first published
    severity and non-empty title, as well as a triaged disposition, are frozen
    as the historical identity of the finding.
    """
    if previous is None:
        return incoming
    return replace(
        incoming,
        severity=previous.severity,
        title=previous.title or incoming.title,
        disposition=merge_disposition(previous.disposition, incoming.disposition),
    )


def _finding_identity_disagreements(previous: Finding, incoming: Finding) -> list[str]:
    """Describe non-identity disagreements without rewriting first publication.

    A review can legitimately re-score a finding. That difference is audit
    data, not evidence by itself that an ID was reused for a different finding.
    The recovered record keeps the first severity, title, and disposition while
    allowing status and approval blocking to advance.
    """
    disagreements: list[str] = []
    if previous.severity != incoming.severity:
        disagreements.append(
            f"severity {previous.severity!r} was republished as {incoming.severity!r}"
        )
    if (
        previous.triaged
        and incoming.triaged
        and previous.disposition != incoming.disposition
    ):
        disagreements.append(
            "disposition "
            f"{previous.disposition!r} was republished as {incoming.disposition!r}"
        )
    return disagreements


def _finding_id_collision(previous: Finding, incoming: Finding) -> bool:
    """Whether an ID was assigned to two distinct non-legacy findings."""
    return bool(
        previous.title
        and incoming.title
        and previous.title.casefold() != incoming.title.casefold()
    )


def _contains_recovery_contract_header(text: str) -> bool:
    """Whether text contains a heading that could carry recovered state."""
    for line in text.splitlines():
        match = _HEADER_RE.match(line.strip())
        if match is not None and match.group(1).startswith(
            (REVIEW_RUN_PREFIX, TRIAGE_RUN_PREFIX, FINDING_PREFIX)
        ):
            return True
    return False


def recover_comment_history(
    comments: Iterable[ProviderComment], *, trusted_authors: Iterable[str]
) -> ReviewRecord:
    """Fold complete change-request comments, oldest first, into one record.

    A comment is a partial update, not a replacement snapshot. Omitting a
    finding therefore leaves its recovered state intact; a later header for the
    same ID may advance its status while preserving its first published fields.
    The caller must pass provider author metadata and the configured review
    identities. Identity comparison is case-insensitive for provider logins;
    bodies from every other author are ignored and reported. Ordinary discussion
    without contract headings is not review state. If only untrusted authors
    publish contract headings, recovery fails rather than silently losing them.
    """
    trusted = frozenset(author.strip().casefold() for author in trusted_authors if author.strip())
    if not trusted:
        raise ContractError("history recovery needs at least one trusted author")

    recovered = ReviewRecord()
    findings: dict[str, Finding] = {}
    positions: dict[str, int] = {}
    runs: set[str] = set()
    saw_trusted_comment = False
    saw_untrusted_contract_header = False

    for number, comment in enumerate(comments, start=1):
        if not isinstance(comment.author, str) or not (author := comment.author.strip()):
            raise ContractError(
                f"history recovery needs provider author metadata for comment {number}"
            )
        if author.casefold() not in trusted:
            saw_untrusted_contract_header |= _contains_recovery_contract_header(comment.body)
            recovered.recovery_notes.append(
                f"comment {number} from {author!r} ignored: author is not trusted"
            )
            continue
        saw_trusted_comment = True
        try:
            record = parse_comment(comment.body)
        except ContractError as error:
            recovered.recovery_notes.append(
                f"comment {number} from {comment.author!r} skipped: {error}"
            )
            continue
        current = _current_review(
            [(run.id, run.kind) for run in record.runs],
            [receipt["stage"] for receipt in read_stage_evidence(comment.body)[0]])
        if current in runs:
            recovered.recovery_notes.append(
                f"comment {comment.id or number} published duplicate review run {current}")
        for position, run in enumerate(record.runs):
            if run.id not in runs or (position == 0 and run.id == current):
                recovered.runs.append(run)
                runs.add(run.id)
        in_comment: dict[str, Finding] = {}
        for incoming in record.findings:
            snapshot = in_comment.get(incoming.id)
            if snapshot is not None and _finding_id_collision(snapshot, incoming):
                raise FindingCollisionError(
                    f"{incoming.id} identifies incompatible findings in comment {number}"
                )
            in_comment[incoming.id] = incoming
            previous = findings.get(incoming.id)
            if previous is not None and _finding_id_collision(previous, incoming):
                raise FindingCollisionError(
                    f"{incoming.id} identifies incompatible findings across comment history"
                )
            if previous is not None:
                for disagreement in _finding_identity_disagreements(previous, incoming):
                    recovered.recovery_notes.append(f"{incoming.id}: {disagreement}")
            merged = merge_finding(previous, incoming)
            findings[incoming.id] = merged
            if previous is None:
                positions[incoming.id] = len(recovered.findings)
                recovered.findings.append(merged)
            else:
                recovered.findings[positions[incoming.id]] = merged
        for finding_id, run_id in record.attribution.items():
            recovered.attribution.setdefault(finding_id, run_id)

    if saw_untrusted_contract_header and not saw_trusted_comment:
        raise ContractError("history recovery found contract headings only from untrusted authors")

    return recovered


def next_finding_id(record: ReviewRecord | Iterable[Finding]) -> str:
    """Allocate after the highest numeric REV-ID recovered from all history."""
    findings = record.findings if isinstance(record, ReviewRecord) else record
    numeric_ids = [
        int(match.group(1))
        for item in findings
        if (match := re.fullmatch(rf"{FINDING_PREFIX}(\d+)", item.id)) is not None
    ]
    next_number = max(numeric_ids, default=0) + 1
    return f"{FINDING_PREFIX}{next_number:03d}"


def disposition_conflicts(
    previous: list[Finding] | ReviewRecord, incoming: list[Finding] | ReviewRecord
) -> list[str]:
    """Report attempts to overwrite a frozen disposition.

    A conflict is audit data, not a reason to rewrite history: the caller keeps
    the frozen value and records that a later pass disagreed.
    """
    before = previous.findings if isinstance(previous, ReviewRecord) else previous
    after = incoming.findings if isinstance(incoming, ReviewRecord) else incoming
    known = {item.id: item.disposition for item in before}
    conflicts = []
    for item in after:
        frozen = known.get(item.id)
        if frozen and frozen != UNTRIAGED and item.triaged and item.disposition != frozen:
            conflicts.append(
                f"{item.id}: disposition {frozen!r} is frozen, "
                f"republished as {item.disposition!r}"
            )
    return conflicts


def verify_triage_freeze(
    record: ReviewRecord, *, pre_edit_sha: str | None = None
) -> list[str]:
    """Check that dispositions were frozen against one commit before editing.

    This is the mechanism behind "classify everything first, then edit". The
    triage run line anchors the whole triage to the commit it judged, so a
    record where the anchor is the post-fix HEAD, or where some findings were
    never classified, is detectable from the comment alone rather than trusted.
    """
    problems: list[str] = []
    triage_runs = record.triage_runs
    if not triage_runs:
        problems.append("no triage run line: dispositions are not anchored to a commit")
        return problems
    if len({run.triaged_sha for run in triage_runs}) > 1:
        problems.append(
            "findings were triaged against more than one commit in the same record"
        )
    anchor = triage_runs[-1].triaged_sha
    if pre_edit_sha is not None and anchor not in (pre_edit_sha, pre_edit_sha[: len(anchor or "")]):
        problems.append(
            f"triage is anchored to {anchor}, not to the pre-edit commit {pre_edit_sha}"
        )
    untriaged = [item.id for item in record.findings if not item.triaged]
    if untriaged:
        problems.append(
            "these findings reached the edit step without a disposition: "
            + ", ".join(untriaged)
        )
    return problems


#: The statuses with which a resolution run claims to be done with a finding.
#: A disposition is never a claim: it says whether the finding was right, and
#: it is frozen at triage, while a claim is what the resolver did about it.
CLAIM_STATUSES = frozenset({"resolved", "not_applicable"})

RESOLUTION_RUN = "resolution"
REVIEW_RUN = "review"


@dataclass(frozen=True)
class RunStatuses:
    """The status each finding ended one run in, and which kind of run it was.

    `kind` is `resolution` for a triage run or a `resolve` result, `review` for
    a review run or a `review`/`rereview` result. `statuses` holds the last
    status the run published per ID. A review run with empty `statuses` is a
    review that ran but whose findings could not be read: it consumes pending
    claims without rejecting any, because no rejection was observed.
    """

    kind: str
    statuses: dict[str, str] = field(default_factory=dict)


def comment_runs(records: Iterable[ReviewRecord]) -> list[RunStatuses]:
    """Fold parsed comments, oldest first, into the runs they published.

    Real comments do not map one to one onto runs. A resolver's summary
    republishes every earlier review run line beside its own triage line, a
    rereview republishes every earlier line before its own, and one run can
    span several comments: a triage comment followed by a summary for the same
    `CCT-…`. So a comment belongs to the run lines it introduces for the first
    time in the sequence:

    - new lines all of one kind start a new run of that kind;
    - a repeated standalone review line is another review publication;
    - other comments with only known lines continue the current run, and
      their headers override that run's earlier positions;
    - new lines of both kinds, or no run line at all, cannot be placed and are
      left out.

    Within a run the last header for an ID is the run's position.
    """
    runs: list[RunStatuses] = []
    seen: set[str] = set()
    for record in records:
        _place_record(record, runs, seen)
    return runs


def _place_record(
    record: ReviewRecord, runs: list[RunStatuses], seen: set[str]
) -> bool:
    """Fold one comment into `runs`; False when it cannot be placed."""
    return _place_runs(
        [(run.id, run.kind) for run in record.runs],
        {finding.id: finding.status for finding in record.findings}, runs, seen)


def _place_runs(
    run_kinds: list[tuple[str, str]], statuses: dict[str, str], runs: list[RunStatuses],
    seen: set[str], *, stages: Iterable[str] = (),
) -> bool:
    """Fold one comment's run lines and statuses into `runs`."""
    new = [kind for run_id, kind in run_kinds if run_id not in seen]
    seen.update(run_id for run_id, _ in run_kinds)
    kinds = set(new)
    statuses = dict(statuses)
    if kinds == {"triage"}:
        runs.append(RunStatuses(RESOLUTION_RUN, statuses))
    elif kinds == {"review"} or (not kinds and _current_review(run_kinds, stages)):
        runs.append(RunStatuses(REVIEW_RUN, statuses))
    elif not kinds and run_kinds and runs:
        runs[-1].statuses.update(statuses)
    else:
        return False
    return True


def _current_review(run_kinds: list[tuple[str, str]], stages: Iterable[str]) -> str | None:
    """Identify a review's own line apart from republished headers.

    Standalone review comments predate receipts. In a round delta the current
    line leads. A generated ID or an unambiguous review receipt distinguishes
    that line from the older cumulative summaries that had no leading owner.
    """
    if not run_kinds:
        return None
    run_id, kind = run_kinds[0]
    if kind == "review" and (len(run_kinds) == 1
                             or re.fullmatch(r"CCR-[0-9a-f]{32}", run_id)
                             or tuple(stages) in {("review",), ("rereview",)}):
        return run_id
    return None


@dataclass(frozen=True)
class HistoryEntry:
    """One trusted comment reduced to the tokens the run history folds.

    No prose: run IDs and kinds, finding IDs with their closed tokens, and the
    schema-2 receipts the comment carries as `(attempt_id, stage, status,
    head_sha, repo, change_request_id)`. `author` names the comment in an error
    message only; the local history store never keeps it.
    """

    comment_id: str | None
    runs: tuple[tuple[str, str], ...] = ()
    findings: tuple[Finding, ...] = ()
    receipts: tuple[tuple[str, str, str, str, str, str], ...] = ()
    author: str | None = None
    number: int | None = None

    @property
    def label(self) -> str:
        return f"comment {self.comment_id}" if self.comment_id else f"comment #{self.number}"


def history_entry(
    comment: ProviderComment, *, trusted: frozenset[str], number: int | None = None
) -> HistoryEntry | None:
    """Read one comment for `comment_run_history`, or None when it is not history.

    `trusted` holds casefolded logins. Raises on a comment without author
    metadata, and on a trusted comment whose contract headings cannot be parsed.
    A trusted comment without contract headings is history only when it carries
    a valid receipt; a malformed receipt is ignored here, as recovery does for a
    comment that does not name its attempt.
    """
    label = f"comment {comment.id}" if comment.id else f"comment #{number}"
    if comment.url:
        label += f" ({comment.url})"
    if not isinstance(comment.author, str) or not comment.author.strip():
        raise ContractError(f"{label} carries no author metadata")
    if comment.author.strip().casefold() not in trusted:
        return None
    receipts = tuple(
        (receipt["attempt_id"], receipt["stage"], receipt["status"],
         receipt["head_sha"], receipt["repo"], receipt["change_request_id"])
        for receipt in read_stage_evidence(comment.body)[0])
    if not _contains_recovery_contract_header(comment.body):
        return (HistoryEntry(comment.id, receipts=receipts, author=comment.author,
                             number=number) if receipts else None)
    try:
        record = parse_comment(comment.body)
    except ContractError as error:
        raise ContractError(
            f"{label} from trusted author {comment.author!r} cannot be parsed: {error}"
        ) from error
    return HistoryEntry(
        comment.id,
        runs=tuple((run.id, run.kind) for run in record.runs),
        findings=tuple(replace(finding, title="") for finding in record.findings),
        receipts=receipts, author=comment.author, number=number)


def fold_history(entries: Iterable[HistoryEntry]) -> list[RunStatuses]:
    """Fold history entries, oldest first, into runs; raise when one cannot be placed.

    An entry without run lines is legacy, or a receipt alone: it names no run,
    so it cannot move a claim.
    """
    runs: list[RunStatuses] = []
    seen: set[str] = set()
    for entry in entries:
        if not entry.runs:
            continue
        statuses = {finding.id: finding.status for finding in entry.findings}
        if not _place_runs(list(entry.runs), statuses, runs, seen,
                           stages=(receipt[1] for receipt in entry.receipts)):
            who = (f"trusted author {entry.author!r}" if entry.author
                   else "a trusted author")
            raise ContractError(
                f"{entry.label} from {who} cannot be placed in a review or triage run")
    return runs


def comment_run_history(
    comments: Iterable[ProviderComment], *, trusted_authors: Iterable[str]
) -> list[RunStatuses]:
    """Rebuild the runs a change request's comments published, or say why not.

    This is the history a resumed cycle seeds `claimed_fix_survivals` with.
    Unlike `comment_runs`, nothing is dropped silently: an unreadable history
    must never be mistaken for an empty one. Comments are oldest first.

    - A comment without author metadata raises, whoever wrote it.
    - A comment from another author, or without any review-contract heading,
      is ordinary discussion and is ignored.
    - A comment from a trusted author with finding headers but no run line
      is legacy: it is skipped, so an older change request never blocks a
      resume for its header format.
    - A comment from a trusted author that carries contract headings but
      cannot be parsed, or whose run lines cannot be placed in a run, raises.
    - No contract comment at all is an empty history.

    Every error names the comment, by its provider id when there is one.
    """
    trusted = trusted_logins(trusted_authors)
    if not trusted:
        raise ContractError("history recovery needs at least one trusted author")
    entries = []
    for number, comment in enumerate(comments, start=1):
        entry = history_entry(comment, trusted=trusted, number=number)
        if entry is not None:
            entries.append(entry)
    return fold_history(entries)


def trusted_logins(trusted_authors: Iterable[str]) -> frozenset[str]:
    """The configured review identities, compared case-insensitively."""
    return frozenset(author.strip().casefold() for author in trusted_authors if author.strip())


def trusted_receipts(
    comments: Iterable[ProviderComment], *, trusted_authors: Iterable[str]
) -> list[dict]:
    """Every schema-2 receipt the trusted comments carry, in publication order.

    Comments are oldest first, and receipts keep their order within a
    comment, so the last one is the latest publication. A comment from
    another author, or without author metadata, is not a publication of this
    cycle and is skipped. A trusted comment whose receipt cannot be read
    raises: a receipt that cannot be read cannot be ruled out as the latest.
    """
    trusted = trusted_logins(trusted_authors)
    if not trusted:
        raise ContractError("receipts need at least one trusted author")
    receipts: list[dict] = []
    for comment in comments:
        author = comment.author.strip().casefold() if isinstance(comment.author, str) else None
        if author in trusted:
            receipts.extend(stage_evidence(comment.body))
    return receipts


def claimed_fix_survivals(
    runs: Iterable[RunStatuses] | Iterable[ReviewRecord],
) -> dict[str, int]:
    """Count, per finding ID, how often it survived a claimed fix.

    A finding survives a claimed fix when a resolution run publishes its ID as
    `resolved` or `not_applicable` (the claim) and the next review run after it
    publishes the same ID as `open` (the rejection). Each claim is judged by
    that one next review only, so each (claim, next review) pair counts at most
    once. A review that does not republish a claimed ID, confirms it, or
    agrees it no longer applies consumes the claim without counting it.

    Not counted: a finding the resolver left `open` (persisting), a
    `resolved`→`open` sequence with no claim between two reviews (a
    regression), and a claim whose next review had no readable findings.

    `runs` is ordered oldest first: either runs already mapped from structured
    results, or parsed trusted comments, which are folded by `comment_runs`.
    The caller filters comments by trusted author first. Only IDs with at
    least one survival appear in the result.
    """
    items = list(runs)
    if items and all(isinstance(item, ReviewRecord) for item in items):
        items = comment_runs(items)
    survivals: dict[str, int] = {}
    pending: set[str] = set()
    for run in items:
        if not isinstance(run, RunStatuses):
            raise ContractError("runs must be all RunStatuses or all ReviewRecord")
        if run.kind == RESOLUTION_RUN:
            for finding_id, status in run.statuses.items():
                if status in CLAIM_STATUSES:
                    pending.add(finding_id)
                else:
                    pending.discard(finding_id)
        elif run.kind == REVIEW_RUN:
            for finding_id in pending:
                if run.statuses.get(finding_id) == "open":
                    survivals[finding_id] = survivals.get(finding_id, 0) + 1
            pending.clear()
        else:
            raise ContractError(f"unknown run kind {run.kind!r}")
    return survivals


def finding_outcomes(record: ReviewRecord) -> list[dict[str, str]]:
    """Build the optional `ORCHESTRATION_RESULT` mirror from the durable record.

    The mirror is derived from the comment, never the other way round.
    """
    return [
        {"id": item.id, "disposition": item.disposition, "status": item.status}
        for item in record.findings
    ]
