# Stage registry and execution-plan contract

Supervised Orca routes use the same plan operations and receipt format. See
[Orca execution plans](orca-execution-plan.md) for helper commands, the five
modes, asynchronous outcomes and the required live verification evidence.

The runtime keeps stage descriptions in `scripts/execution_plan.py`. A stage
names its role, responsibility, output contract, workspace policy, publication
permissions, skill or function, and accepted completion statuses. Runtime-owned
controls such as CI, security selection, and worktree validation have separate
control entries; a control is not a role or an executor.

The registry is static. Unknown stage and control identifiers raise
`ContractError`, so a caller can reject a typo before dispatch. The compatibility
views `cycle.ROLE_CONTRACTS`, `run_cycle.SKILL_FOR_ROLE`, and
`run_cycle.COMPLETES` are derived from the catalog and retain their existing
keys and values. In particular, `SKILL_FOR_ROLE` remains the five-role adapter
used by existing callers; catalog entries for other skills do not expand it.

## ExecutionPlan version 3

### Required verification that cannot complete

A required check that exceeds its time limit, is denied, or cannot run remains
`unverified` (`not_verified` as the verification conclusion). Its command, cause,
limit and available evidence are retained; neither acceptance nor green CI is a
local pass. A review, rereview or pending-verification stage that exceeds its
time limit records cause `time_limit`, `limit_seconds` (the stage's limit) and
`check_timeout_seconds` (the check's own command timeout, 600 s unless
`allowed_commands.timeout_seconds` or `check_timeouts` set another, see
[Configuration](configuration.md#verification-timeouts)) for each required
check it left unverified on the HEAD it was checking.

The runtime stops once with `HUMAN_INTERVENTION` and lists every unanswered
required check, its cause, its decision key and the available answers. When a
cycle workspace and runnable configured command are available, the choices are
to accept it as `not_verified` or let the runtime run the frozen check. Otherwise
the question and command offer `accept` alone. `outside` runs the exact configured
command in a detached workspace checked out at the recorded HEAD, with the
configured check timeout. The runtime records the exit status and output; zero
records `pass`, while a nonzero exit records `fail` with its output. It does not
accept an unexecuted claim. The stored plan keeps that result with cause
`outside_execution`, its SHA and exit code, and the final report lists it as
`outside_verification` (see [Verification](verification.md)). Answer on resume with
`--verification-answer verification:<digest>=accept` or, when offered,
`=outside`, using the key printed in the decision. Repeat `--verification-answer`
for each check in the same resume command. A partial reply leaves only the
unanswered decisions pending. Each question and answer lives
in the journal, bound to the frozen check, HEAD, effective cause, stage and
check timeouts, configured commands, tool choices and granted permission scopes.
An omitted result and a result with cause `omitted` share a key. Review and
rereview attempts, restored command bindings, consent timestamps, ordering of
equivalent choices and empty permission lists leave the key unchanged.
The journal stores fingerprints of the individual conditions. When a submitted
key becomes stale, the stop names the changed conditions it can identify and
prints the current key. Older journal entries may lack those fingerprints.
An unanswered decision keeps unchanged resumes stopped before dispatch; an
accepted decision is reused without repeating the question or the check. A
changed HEAD or check invalidates the answer. Changed conditions allow one
verification retry before another stop for a check a stage runs; a check the
runtime owns (`runtime/runtime`, such as `configured-test`) is asked again
instead, because no profile can route it.

With `--from review` or `--from rereview`, the runtime first checks whether it
can reuse a trusted clean review of the current HEAD. It applies answers to
the recovered checks on reuse, including when the receipt predates plan
fields. Once the decisions are settled, the cycle proceeds to the CI gate.
If HEAD moved or the required security audit is pending, the requested review
runs first. The runtime then evaluates answers against the current checks.
A key from the previous HEAD cannot settle a new decision. Changed policy,
missing verification history and blocking findings still require their usual
checks. Failed CI
uses normal resolution handling. Once all other applicable work and CI complete,
an accepted required check that remains unverified produces the terminal,
non-successful `VERIFICATION_INCOMPLETE`, with
`stop_reason=verification_unverified`. It never produces
`READY_FOR_MANUAL_MERGE` or enables automatic merge. The terminal report names
the checks, commands, causes, decisions and HEAD, without suggesting a repeat
of the stopped stage. CI remains separate evidence and never satisfies a local
check. An explicit decision to merge despite incomplete verification is outside
this workflow.

`ExecutionPlan` serializes the plan contract without copying the existing
findings or code-host checks. Its
identity includes `plan_id`, `revision`, repository, and work-item ID. It also
stores the objective, execution profile, effective configuration and policy,
plan provenance, review metadata, base/head references, and a metadata extension
point.

Each planned stage has its catalog ID, obligation (`required` or `optional`),
selection, execution state, selection condition, reason, provenance,
selected executor (`codex`, `claude`, or `orca`), dependencies, and optional
functional conclusion. The executor is a separate field from the stage and the
role; the profile is plan-level routing context. These are separate fields:
obligation says whether it must occur, selection records the plan decision,
state records execution progress, and conclusion records what the stage
reported. An omitted stage must say why it was omitted. A selected required
stage cannot be omitted. Conclusions may be recorded only after completion.

Use `to_dict()` to validate and serialize, and `ExecutionPlan.from_dict()` to
validate input before a consumer uses it. The loader reports malformed types
through `ContractError` and rejects unsupported contract versions, unknown or
repeated stages, missing required stages, invalid selection/execution
combinations, and unknown, omitted (including a selected stage that depends on
a disabled or not-applicable one), or cyclic dependencies. Catalog tests
ensure runtime-owned control targets resolve to existing functions. A future
incompatible contract increments `CONTRACT_VERSION`; readers must not silently
interpret an unknown version.

Version 2 (#328) adds what version 1 could not hold:

- **Stage policy and resolution.** Each stage records its effective `policy`
  (`disabled`, `auto`, `enabled`, `required`), the `policy_source` that set it,
  and a `resolution`: `resolved` (selected or omitted by a decision already
  made), `pending` (waiting for a signal), `disabled` (by policy), or
  `not_applicable` (the objective or a resume start point excludes it).
  `embedded_in` names the stage that performs it when it is no separate
  dispatch, such as `verify` within `implement`.
- **Pending decisions** (`decisions`), separate from the stages: the subject,
  the signal it awaits (`diff`, `review_outcome`, `post_review_changes`),
  whether the subject becomes required when it applies, the condition, and its
  provenance. Every `pending` stage or control has exactly one.
- **Conditional obligations** (`obligations`): a requirement that holds only
  when its condition applies, with its source and state (`pending`, `applies`,
  `not_applicable`). No stage policy removes one: an obligation that applies to
  a disabled or omitted stage makes the plan invalid.
- **Controls** (`controls`): `ci` (implemented by the `ci_gate` control, with
  its effective `strict` or `parallel` timing and source) and `merge`, each with a
  requirement (`required`, `optional`, `not_required`) and resolution. A merge
  is never automatic; a plan that says otherwise is rejected.

CI policy precedence is invocation override (`--ci-policy` or the matching
orchestrator argument), then `code_cycle.ci.policy`, then built-in `strict`.
The selected value and source stay fixed for every reviewer instruction,
retry, detached launch, and resume in that invocation. Review instructions also
name the compatible status contract: `REVIEW_PASSED_AWAITING_CI` is accepted
only under `parallel`; an incompatible status remains incomplete and receives
a targeted resume diagnostic instead of being normalized to approval.

`check_executable(stage_id)` refuses a stage the plan has not selected. A
pending decision, and above all a pending required one, prevents execution: the
cycle first settles it with `resolve_decision()`, which returns the next plan
revision, and `settle_obligation()` does the same for an obligation. The
rereview decision is one rule for every profile
(`execution_profiles.rereview_decision`): it applies only after changes that
invalidate the review's evidence, and open findings without fixes keep their
blocks rather than being reviewed again.

**Version negotiation.** `from_dict()` reads versions 1, 2 and 3 and rejects every
other value, including `"1"` and `true`; a version 1 payload is upgraded, never
reinterpreted, and may not carry version 2 fields. `to_dict(contract_version=1)`
writes a lossless projection for a version 1 reader: it refuses while any
decision or obligation is pending, naming each, and carries settled
obligations, controls, and stage policies under
`effective_policy.contract_v2` instead of dropping them. On upgrade, this
envelope is validated and its typed fields restored. A version 1 payload
read and projected back is unchanged.

Version 3 (#290) adds `verification`, a `VerificationPlan` from
`scripts/verification_plan.py`. It belongs to the enclosing plan's `plan_id`
and `revision`; it has no parallel identity or store. Older plans upgrade with
`verification: null`. Versions 1 and 2 may still be written when verification
is absent; projecting a plan that carries verification to either version is
rejected instead of dropping obligations or history.

The verification contract contains:

- `criteria`: provider, content SHA-256, evaluation status, ordered criterion
  texts and a reason. Runtime parsing assigns `AC-1`, `AC-2`, etc. within this
  owning revision. Changed content requires an explicit revision; identifiers
  from a previous revision must not be silently assigned new meanings.
- `checks`: stable ID, exact command, executor, profile, execution context,
  required flag, criterion IDs, command level, provenance and activation reason.
  The configured test command is `configured-test` and required. Every check
  linked to a criterion is required. An agent can add checks and promote an
  obligation; it cannot remove or demote an existing one.
- A resolver may return `LOCAL_PREPARED` when explicitly run with
  `--local-only`. This records a local candidate after required local checks;
  its full SHA and tree must match the clean worktree, and its `plan_id`,
  `revision`, and `digest` must match the frozen receipt given to the resolver.
  A missing or mismatched receipt blocks with the candidate retained. This does
  not mark the change request remotely resolved or satisfy review, CI, or merge
  controls. The verified preparation records a post-check plan receipt at the
  candidate HEAD. Prepared publication validates that exact revision and its
  required results before reusing local evidence. Authorization and transport
  outcomes are journaled separately and do not satisfy any verification stage.
- `results`: append-only check ID, verified HEAD, `pass|fail|unverified`,
  evidence, cause and attempts. Unexecuted results carry an explicit cause;
  a null HEAD is permitted only for an unverified result whose target is unknown.
  Executed evidence requires integer exit codes and nonnegative counts or null.

`extend_verification()` returns a new owning revision and preserves result
history. `VerificationPlan.extend()` freezes command, executor, profile,
context and provenance, allows additions/promotions, and retains omitted
entries. When a completed code stage uses a fallback on another executor, the
runtime transfers ownership before normalizing the report. The next plan
revision carries the new executor and profile even for omitted checks.
The optional `previous_owners` list records each transferred check's ID and
prior executor/profile pairs. A later completed code stage on a different
executor transfers those checks again, including after resume. Plans without
the list start with no recorded transfers.
`record()` appends results with a binding to the frozen identity,
configuration digest and provenance. `current()` chooses the latest executed
`pass` or `fail` matching the current or a recorded prior owner for that check.
The HEAD, command, context, level, configuration and provenance must still
match. Later permission stops, omitted
checks and time limits without execution cannot supersede executed evidence.
A later executed failure supersedes a pass; a subsequent executed pass supersedes
that failure. With no executed evidence, the latest matching unexecuted attempt
is effective. Legacy results without a binding belong to their owning immutable
check. `selection()` exposes the chosen history index and reason; normalized
reports carry this selection and the full check history. Results from other
heads or bindings remain in history but cannot satisfy the current check.
An unexecuted report also preserves the prior executed conclusion; deterministic
caps still apply when a head, configuration or obligation changes.
`cap()` never raises the reported conclusion: required fail
caps at `failed`; required unverified, unavailable criteria or an unlinked
criterion cap at `not_verified`. Code-host CI never substitutes for these
results in #290.

The native driver consumes the plan before dispatch. It resolves conditions
from the observed diff and review outcome, records revisions after stage results
and HEAD changes, and refuses a disabled stage when a mandatory obligation
applies. Agent reports can add checks or request security; they cannot withdraw
requirements. Security remains embedded in review and verification in code work.

Schema 25 stores append-only revisions in `cycle_execution_plans` in the history
database. The version-1 metadata projection removes prompts, criterion prose,
reasoning, commands and output. Commands become SHA-256 bindings; criteria become
stable `AC-n` identities. Check histories retain HEAD, results, closed cause
tokens and evidence fingerprints; the raw reported `attempts` kept as
`attempts_normalized` and any evidence entry that is not an object are not
persisted. Canonical JSON uses sorted keys, compact
separators and ASCII escaping; its SHA-256 is `digest`. Every stage receives
`plan_id`, `revision` and `digest` for its schema-2 receipt. A receipt supplements
the existing attempt, head and `REV-*` contracts; it grants no execution rights.
The runtime validates its frozen digest as 64 lowercase hexadecimal characters
before dispatch and supplies that exact value as data. Stages copy it verbatim;
they must not reconstruct it or ask a person to supply or correct it. If validation
fails, the stage reports `BLOCKED` with `reason` set to
`runtime contract failure: invalid execution-plan digest`. The runtime stops
with `stop_reason=plan_digest_contract_failure` for this report, a malformed
frozen receipt or a request for the execution-plan digest. It filters the
digest request before recording decisions and preserves independent questions.
Receipt parsing accepts the documented fallback aliases `plan_revision` and
`plan_digest`, moves them to `revision` and `digest`, and keeps their reported
values under `normalization.original`. If an alias and canonical field disagree,
the receipt is rejected with the conflicting field named. Runtime plan state
remains authoritative; aliases are fallback representations and cannot override
a canonical field.

On resume the runtime reconciles the current configuration, source criteria,
remote receipt and local revisions. Required checks are retained across HEAD
changes; results from another SHA cannot satisfy them. Changed criteria add new
identities rather than reusing old coverage. Command hashes can be rebound only
to currently authorized exact commands. When some stored commands have no
current binding, the authorized ones are still bound, the others stay inert
fingerprints, and every check, obligation and result is kept under `partial`
provenance. The projection's normalized `provenance` and `reason` are not part
of a check's identity, so a restored check is not a conflict with its original
description. See [Verification](verification.md) for identity fields and the
diagnostics that name a conflicting check. When local revisions exist for this
work item and change request but their frozen verification plan cannot be
recovered, the runtime stops explicitly naming the missing checks and results,
rather than re-freezing a configured check as `runtime/runtime`. With no matching
stored plan at all, a first-ever `--from review`, `--from resolve` or
`--from rereview` takes the fresh-plan path with `partial` provenance and reads
the current criteria; it reuses no earlier evidence. An interrupt before
recovery writes no empty replacement. Recovery also looks past legacy empty
revisions to the last stored verification plan; corrupt revisions stop recovery.
Repeated resumes retain the recovered identity and append-only results.
Completed stage states are retained when the policy and HEAD still match.
Analysis such as
#127 can read this metadata without reading prompts.

### Refused operations during review and rereview (#577)

A complete clean review can reach the CI gate after a refused optional read.
The runtime records dispensable refusals as warnings. A completed verdict
including `CHANGES_REQUESTED` can still publish its findings after a refused
variant of a configured command. Exact checks retain their verification rules.

For a stopped review, a compatible `completed_status` takes precedence.
Inference requires verified tests with evidence of a passing check on the
reviewed head.
Empty findings alone leave the stage blocked. A separate reported cause also
prevents recovery. Under `parallel` the inferred verdict is
`REVIEW_PASSED_AWAITING_CI`. Under `strict` both explicit and inferred
`APPROVED` require CI counts for that head with at least one pass, zero
failures and zero pending, missing, skipped or cancelled checks. The current
head, trusted receipt and required verification still govern approval.

An essential refusal stops the stage with `permission_required` and names the
operation. Missing or conflicting findings, a pending required check or an
unknown operation prevent recovery. An ID repeated within `verified_findings`
or within `new_findings` is conflicting; a new finding's temporary ID that
repeats a verified prior ID is not. See the [review evidence rules](role-workspace-policy.md#review-refusals-577)
and [permission decisions](host-permissions.md#review-refusals-577).

### Rejected review receipts on resume

A rejected receipt in a trusted change-request comment is never used as review
evidence. The runtime reports the invalid field, the carrying comment's ID and
URL, and the receipt's declared attempt ID (or `unknown`). It compares that
declared ID with the last `review` or `rereview` dispatch recorded in the local
journal for this change request and current head. A match stops resume with a
diagnosis; a different ID, or no matching journal dispatch, is reported as a
warning and the current head is reviewed again. Stop causes remain separate
entries so a receipt problem and a command refusal can be diagnosed
independently.

On automatic resume, a rejected receipt from the journaled attempt still stops
even when the resume point is `review` or `rereview`. A later clean review
receipt for the same head supersedes an older rejected receipt: the old
rejection remains a warning, while the clean receipt may be reused. This keeps
an old malformed comment from forcing another review on every later resume.

To recover from a matching rejected receipt, explicitly request a fresh review
with `--from review` or `--from rereview`. An explicit request dispatches a new
attempt without accepting or repairing the rejected receipt; the new attempt
supersedes the old gate. No journal or result schema change is needed.

The existing verification-only resume path dispatches `cc-verify` in an isolated
clone of the current HEAD. It selects only pending required checks, groups them
by frozen executor/profile and pins each dispatch to that identity. An unavailable
frozen target remains unverified; another target cannot supply its evidence.
The verifier cannot implement, resolve, commit or publish. The runtime checks
the clone and original checkout for changes and records returned evidence against
the frozen checks and exact HEAD. Already executed checks are not rerun by this
path. Existing verification decisions and changed-condition retries still apply;
`accept` records no execution evidence.

The work-item journal may retain redacted command proposals, separately from
the metadata-only history projection. A resume can use a proposal to recover a
binding only after the current configured verification policy authorizes it
and its hash matches the frozen check. Journal text never grants permission.
If redaction or cleanup removed the command, the check remains unsatisfied until
an authorized binding is supplied; it is never dropped.

The contract reserves identity, profile, revision, provenance, effective
configuration, policy, and stage activation/omission reasons for later analysis
such as #127. `scripts/execution_profiles.py` builds the plan from the
execution profile, objective, and stage policies described in
[Configuration → Execution profiles](configuration.md#execution-profiles);
`run_cycle.py --dry-run [--json]` prints it. Routing, metrics, and plugin loading
stay out of this contract. #330
can consume the same contract in supervised Orca cycles.

When the repository declares `code_cycle.worktree.setup` (#589), the plan's
`effective_configuration.worktree_setup` lists every step in order: its action
(`copy` or `run`), its paths or command, its source (`template` or `local`) and
the stages it applies to, plus whether local files are opted in for review
clones. The readable plan prints the same list under `worktree setup`. The
entry is absent when nothing is declared, so such a plan is unchanged. The plan
shows the steps and decides nothing about them; see
[Configuration → Worktree setup](configuration.md#worktree-setup).
