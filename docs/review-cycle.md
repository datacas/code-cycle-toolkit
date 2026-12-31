# Review lifecycle

How findings are created, tracked across rounds, and closed, and why the pull-request comment is the record the next run reads back.

**On this page:** [Issue review before implementation](#issue-review-before-implementation) · [GitHub work items in issue review](#github-work-items-in-issue-review) · [The loop](#the-loop) · [Resume after a failed upload](#resume-after-a-failed-upload) · [CI policy](#ci-policy) · [Anatomy of a review comment](#anatomy-of-a-review-comment) · [Finding fields](#finding-fields) · [Trusted authors](#trusted-authors) · [Security triage](#security-triage) · [Structured result](#the-structured-result-is-opt-in) · [Exit conditions](#exit-conditions)

## Issue review before implementation

Before any code work, `run_cycle.py`, `cc-orchestrator`, and `cc-orca-orchestrator` can ask [`cc-issue-review`](skills.md#cc-issue-review) whether the work item is ready. It is a gate on the specification, not on code: it does not repeat the implementer's diagnosis (reproduction, mechanism, fix shape), and it cannot catch what only the diff will show.

| Setting | Behaviour |
|---|---|
| `auto` (default) | A new cycle reviews its work item first, except a task declared trivial and not security-sensitive (`--difficulty 1` without `--security-sensitive`). The default difficulty is 2, so an unclassified task is reviewed. |
| `off` | The original `implement → review → resolve → rereview` flow. |

Set it with `code_cycle.issue_review.mode`, or for one run with `--issue-review` or the orchestrators' `issue_review=auto|off`; the override wins. A cycle resumed with `--from review|resolve|rereview`, or an orchestrator that resumes an existing change request, never runs it. The orchestrators stop as `HUMAN_INTERVENTION` where the runtime reports `needs_refinement` or `readiness_unconfirmed`, as `BLOCKED` on `BLOCKED`, and as `FAILED` on an unreadable result or a changed workspace.

| Result | What the cycle does |
|---|---|
| `READY` with `high` or `medium` confidence and no unresolved material uncertainty | dispatches `implement` |
| `READY` with `low` confidence or an unresolved material uncertainty | reviews once more on `senior_reviewer`; stops as `readiness_unconfirmed` when that pass does not confirm it, or when the first pass already ran on `senior_reviewer` |
| `NEEDS_REFINEMENT` | stops as `needs_refinement` before `implement`, prints one `decisions` line and only the first question, and names a decisions record (`details:`) holding every question in asking order with the findings, evidence, and proposed issue edits |
| `BLOCKED`, a missing block, a block outside the contract, or a result whose `issue_id` names another work item | stops before `implement` (`stage_not_completed`) |

Confidence is a category for evidence quality, never a calibrated probability. The stage is `read_only`, has no publication permission, and never edits, comments on, labels, or closes the work item: its proposed edits are printed for a person, and applying them needs separate authorization. Its findings are `IR-NNN`, with no `REV-xxx` identity, `status`, or `disposition`, so they never enter the change-request contract below.

### GitHub work items in issue review

The issue-review stage does not publish, so it cannot read the local GitHub CLI
credential store (`~/.config/gh`), and a GitHub network grant does not change
that. For a GitHub work item, `run_cycle.py` reads the issue itself with the
runtime's own credentials before every issue-review dispatch and passes the
stage a read-only [runtime issue snapshot](provider-contract.md#runtime-issue-snapshot):
the title, body, labels, every comment and the same-repository items the issue
references directly, with its identity, retrieval time and completeness. A
private repository needs no configuration, and no stage gains credential access
([#397](https://github.com/datacas/code-cycle-toolkit/issues/397)).

| Snapshot state | What the cycle does |
|---|---|
| issue `complete` | dispatches the review with the snapshot file |
| issue `partial` or `unavailable` (provider error, missing comment page, a 404, a missing runtime login) | stops as `BLOCKED` (`readiness_unconfirmed`) before the review, naming the missing data; a 404 is reported as absent or not visible, never as proof that the issue does not exist |
| a referenced item unreadable | the review must name it in an uncertainty; a `READY` that does not is not confirmed, and a relevant one ends in `NEEDS_REFINEMENT` |
| related-work searches unavailable | disclosed in the report; does not block `READY` on its own |

### GitHub credential store denied during issue review

**Symptom:** `issue_review` returns `environment_restricted` and says that reading
`~/.config/gh` was denied while trying to read a GitHub work item. This is a
policy denial, not a finding about whether the work item is ready.

**Cause:** the stage received no runtime issue snapshot — an Orca worker, a
run without an evidence location outside its writable roots, or a manual
invocation — and tried to read the provider itself. The executor cannot read
the local GitHub CLI credential store, and a GitHub network grant does not
authorize reading that local credential store.

**Narrow fix:** run the cycle through `run_cycle.py`, which supplies the
snapshot. Otherwise the user can apply one of these remedies, in order:

(a) Add `code_cycle.user_choices.credential_reads: ["~/.config/gh"]` to the
trusted project configuration. This exposes the whole gh store to every
sandboxed non-publishing stage, not only issue review.
(b) Prepare a one-run configuration copy that contains that exception and pass
it with `--config`.
(c) Skip `issue_review`, or route it to an executor whose access is already
authorized.

The user applies any configuration change; the agent does not edit its own
sandbox exceptions. Credential reads use recorded exact consent under #457. Implement and resolve use normal scopes; review, rereview, verify, issue_review, security and coordinate require fresh cycle-scoped consent for the exact role and store, never inherited from another role or authorized by a pattern, repository or global grant. Only the approved store is removed from sandbox deny-read rules. `gh auth token` remains guarded. Every access stays audited. These
remedies are a fallback for a stage without the
[runtime issue snapshot](#github-work-items-in-issue-review) of [#397](https://github.com/datacas/code-cycle-toolkit/issues/397).

### Asking for decisions

Verification decisions use a single stop with all pending keys. Answer them
with repeated `--verification-answer` arguments as described in the
[execution plan](execution-plan.md#required-verification-that-cannot-complete).

For other decisions, the following process applies.

A stop that needs a person — `NEEDS_REFINEMENT`, a decision behind `HUMAN_INTERVENTION` or `BLOCKED`, a missing provider value, a `needs_clarification` finding — does not end with everything at once. Every cycle skill and `cc-provider-bootstrap` share one *Asking the user* section: one summary line with the number of decisions, then the questions **one at a time**, the one that settles the most first. Each has one or two sentences of context, two to four options with the recommended one first, and a free-text answer. The host's interactive question tool is used when it has one (`AskUserQuestion` in Claude Code, the coordinator's question channel in an orchestrated run); otherwise one numbered question per message. Findings, evidence, and proposed edits stay available on request. `run_cycle.py` is not interactive, so it prints the first question only (for permission requests, also the `--grant` answer for each other request and the operation, pattern and risk for every command request, #664) and writes the rest to `decisions/decisions-<stamp>-<pid>.json` beside the telemetry database, readable by its owner only; the coordinator reads the next question and the details from there.

A delegated stage returns its questions as a `questions` list in its structured result, so the coordinator asks them without re-deriving them from prose:

```json
{ "id": "Q-001", "prompt": "…", "options": ["…", "…"], "recommended": "…", "blocks": ["IR-001", "IU-001"] }
```

`recommended` is `null` or the first option; `blocks` names what the answer settles, and in an issue-review result only its own `IR-NNN` and `IU-NNN` identifiers. `stop_questions.questions_errors` is the executable definition, and the validator checks the shared section's example against it. Answers go back to the resumed stage as explicit input; an edit to the work item is shown and applied only after confirmation.

When an otherwise valid `issue_review` result has malformed questions, the
runtime retries that role once on the same target with the original status,
findings, questions and validator messages as immutable context. The retry may
return only corrected questions; the runtime keeps the first status and
findings. It records bounded question evidence in `stage_result` journal rows
under `component = questions_retry`. A malformed retry stops with the first
validation error, and other roles keep their existing question handling.

## The loop

Native cycles select stages from the current execution plan. Resolution remains
bounded by the existing iteration budget. After a resolution, identical explicit
review and resolution HEADs stop with `no_progress`: open findings retain their
blocks, and no rereview runs, including under Full. A changed HEAD invalidates
incompatible review and verification evidence and activates the applicable
controls again. A clean trusted receipt for the unchanged current HEAD can be
reused on resume under either CI policy. Final readiness still requires valid
`REV-*` history, required verification and the checks of that SHA; merge remains
a human action. Verification-only recovery uses `cc-verify`, not another review;
see [Verification](verification.md).

```mermaid
sequenceDiagram
    participant R as cc-initial-review
    participant PR as Pull request comments
    participant X as cc-resolve-comments
    participant RR as cc-rereview
    R->>PR: CCR-001 · REV-001 high · REV-002 medium · REV-003 low
    X->>PR: CCT-001 triaged at head SHA · dispositions frozen
    Note over X: fix valid findings, verify each, push
    X->>PR: REV-001 resolved · REV-002 not_applicable (incorrect) · REV-003 open
    RR->>PR: CCR-002 · re-verify fixes · REV-004 new
    Note over RR: APPROVED → ready for manual merge<br/>CHANGES_REQUESTED → resolve again
```

1. **Initial review** reads the whole diff from the merge base, runs its delegated passes, and publishes one comment with findings `REV-001`, `REV-002`, and so on.
2. **Resolution** first classifies *every* finding against one commit, then edits. Valid findings are fixed and verified. Rejected ones get a reasoned reply.
3. **Rereview** reads the whole accumulated diff again and reproduces each claimed fix. It classifies each previous finding and numbers new ones after the highest existing ID.
4. Repeat until approved, or until an orchestrator's iteration limit, no-progress guard, or repeated-findings ladder stops it (see [Exit conditions](#exit-conditions)).

Initial review and rereview always cover the **accumulated diff from the merge base to the current head**. Under `parallel`, resolution's internal code-review pass covers only its fix delta; this does not narrow the subsequent rereview.

## Resume after a failed upload

An unpublished resolver commit is retained. Resume with `--from resolve`, the
same change request, and the same linked worktree; the stage retries the
existing commit through its own sandbox instead of requiring a manual push,
reset or reimplementation. A progress comment about failure never establishes
that the fix reached the PR.

The runtime records the clean worktree's HEAD before and after an exited
resolution attempt, scoped to the repository, PR, branch and a hash of the
worktree path. Resume accepts an ahead-of-PR checkout only when its exact HEAD
was recorded by that stage (or a chain of retries), the tree is still clean,
and the current PR head is its ancestor. No receipt or agent-reported SHA can
authorize this exception. Dirty trees, unrelated commits, another branch or
worktree, missing evidence and non-fast-forward histories remain rejected as
`worktree_dirty` / `worktree_diverged` or a failed resume precondition. Review
and rereview still require the published head.

Upload retries must not recreate commits or duplicate success comments. The
stage verifies both the remote branch ref and PR head before claiming success;
the runtime blocks completion when the claimed SHA differs from the PR head.
See [the publication path](role-workspace-policy.md#github-upload-from-a-writing-stage).

### Local resolution preparation

For an existing change request, `--from resolve --pr <id> --local-only` runs
resolution in an explicitly selected linked worktree without writing remote
comments or pushing. The resolver reports `LOCAL_PREPARED`, the full candidate
SHA and tree, the frozen plan receipt, and verification evidence. The runtime
checks the SHA and tree against the clean named worktree, requires the
`plan_id`, `revision`, and `digest` to match the receipt given to the resolver,
and runs the required verification barrier before returning that status. A
missing or mismatched plan receipt blocks while retaining the candidate for
inspection. `LOCAL_PREPARED` records local work only. Review, provider CI
and manual merge still apply.

Inspect the candidate and run `--from resolve --pr <id> --publish-prepared <SHA>`
with the same repository, work item and explicit linked worktree. This
authorizes one branch upload at the inspected SHA. Retry with
`--publish-prepared` alone to reuse that authorization. The runtime checks the
recorded plan, candidate commit and tree, then uploads in the native sandbox
without dispatching resolution or posting a comment. If either the branch or
PR head cannot be reconciled, the command keeps the candidate and names the
condition. Once both show the candidate SHA, a repeat sends no push.

To revise or reverify a candidate, repeat `--from resolve --pr <id> --local-only`
in its linked worktree. The rerun retains the current local commit and runs
the required checks. If an earlier run stopped before recording attribution,
or the commit was amended, the worktree must be clean, the branch must match
the recorded preparation, and the current PR head must be its ancestor.
Older preparation reports without checkout scope can be retried at their
exact reported commit.
A new prepared result supersedes the earlier candidate and needs
its own publication authorization. A plain resolve redirects to prepared
publication only while a matching verified candidate awaits upload.

Continue with `--from rereview --pr <id>` after publication. The selected CI
policy still governs that run, and the published candidate needs the normal
rereview and any required security checks before manual merge.

## CI policy

A cycle runs under one of two CI policies. The effective value is resolved once
for the invocation: `--ci-policy` (or `ci_policy=` for an orchestrator) wins
over `code_cycle.ci.policy` in `.code-cycle.yml`, which wins over the built-in
`strict` default. The plan records both the value and its source. Every stage,
including a retry, detached launch, and resume, receives that same effective
policy and source in its instructions.

| Policy | Behaviour |
|---|---|
| `strict` (default) | The original serial flow. The implementation and each resolution wait for their pushed head's checks before returning, and a review reports `APPROVED` only once every required check passed. |
| `parallel` | The review starts as soon as the implementation is published, while its checks run. Approval needs a clean review **and** a CI pass of the same SHA, decided by the runtime's one CI gate. GitHub only; another code host keeps `strict`. |

Parallel mode never disables CI. It moves the wait to where it is useful: after the review, and only when the review found nothing to fix.

The reviewer contract names the effective policy explicitly. Under `strict`,
reviewers must not report `REVIEW_PASSED_AWAITING_CI`; that status belongs only
to `parallel`. A clean review may report `APPROVED` only when the strict cycle's
required checks for the reviewed head have passed. If review or required
evidence is incomplete, the reviewer reports a blocking or unverified outcome
with its reason. The runtime rejects an incompatible status and gives a resume
command for a corrected review; it never converts that status into approval or
skips the CI gate.

Under `parallel`, resolution keeps local verification, then reads the pushed
head's checks once with pending counts and returns without CI fix rounds or a
remote wait. `RESOLVED` can carry pending or failed checks; the CI gate's
`CI_FAILED` path handles them. Under `strict`, resolution keeps its existing
wait and check rules.

Resolution's internal review uses the `head_sha` of the latest completed,
trusted `review` or `rereview` receipt for this change request as its delta
base. `run_cycle.py` passes it in the prompt; a manual orchestrator recovers
the same boundary from provider-authenticated trusted comments. When the base
cannot be recovered or is not an ancestor of the new head, resolution reviews
the accumulated diff instead. It records the chosen base or fallback in its
summary. Rereview always judges the accumulated diff and final approval remains
scoped to that reviewed head and its required CI checks.

```mermaid
flowchart LR
    I[implement, no CI wait] --> R[review]
    R -- CHANGES_REQUESTED --> X[resolve at once]
    R -- REVIEW_PASSED_AWAITING_CI --> G{CI gate on the reviewed SHA}
    G -- CI_PASSED --> M[READY_FOR_MANUAL_MERGE]
    G -- CI_FAILED --> X
    G -- CI_HEAD_MOVED --> RR[rereview the new head, once]
    X --> RR
    RR -- clean --> G
```

### The awaiting state

`REVIEW_PASSED_AWAITING_CI` means the review completed on the change request's current head, found nothing that blocks approval, and the required checks of that head have not all passed yet. It is **not** an approval. The review reports it instead of waiting, with `reviewed_head_sha` equal to `head_sha` and an empty `blocking_findings` list, and its schema-2 receipt in the PR comment carries the same status for that SHA. That receipt is the record of the awaiting state: the runtime reads it and never edits it, and a retried review reuses its own comment. Local SQLite and telemetry only mirror it. A clean status without those fields, or without its receipt, is a stage that did not complete.

Under `parallel` a review never turns a check's state into a finding; the CI gate does. A review that finds something blocking reports `CHANGES_REQUESTED`, and resolution starts at once, whatever the checks are doing. Under `strict` no gate waits for the checks, so a review that reports `REVIEW_PASSED_AWAITING_CI` stops the cycle as a stage that did not complete.

Before any runtime-initiated review or rereview, compare the current head with
the latest valid, trusted, completed review receipt. If it is the same head,
record a `no_progress` stop naming the head and duplicate dispatch. A later
resolution receipt permits the automatic rereview that verifies that
resolution. An explicit `--from review` or `--from rereview` may review the
same head, unless its latest trusted receipt is a completed runtime review the
relaunch can reuse, as [Resume while awaiting CI](#resume-while-awaiting-ci)
describes.

**Order under `parallel`:** complete and validate the review receipt first, then
run the CI gate once for that reviewed SHA. A clean `APPROVED` or
`REVIEW_PASSED_AWAITING_CI` goes directly to the gate; do not dispatch another
review because CI changed state. A failed or interrupted review is not
completed and does not seed the guard.

**Local verification is checked before the gate.** It is an independent cap: when
a required check is unverified or failed, or a required security audit is
missing, the cycle stops without waiting for checks, because no CI result could
make it ready. The stop keeps its own status and `stop_reason`, and reports the
two gates side by side (#399):

```
  gates:   ci=CI_PASSED on 0123456789ab · local_verification=not_verified · unresolved_checks=configured-test · readiness=not_ready
```

- CI is read **once**, without waiting, for the head of the latest trusted clean
  review receipt, and only where this cycle has a gate. A read this run already
  made of that SHA is reused.
- A head whose checks this run's gate already passed, including a confirmed
  [manual rereview](#manual-rereview) under either policy, is
  reported with that read, so neither a skip reason nor the receipt applies.
- `ci` is a [gate result](#the-ci-gate): pending checks are `CI_PENDING`, an
  unavailable provider is `CI_UNREADABLE`, and a head that moved is
  `CI_HEAD_MOVED`, shown with the new head. None of them changes the stop.
- A gate that is deliberately not read is `ci=not_read` with the reason: no
  clean review to name a SHA, the `strict` policy without an execution plan, an
  objective without a CI gate, or a non-GitHub code host.
- A passing CI result never counts as the local check, even for the same
  command.

The decisions record and the cycle's status file carry the same facts under
`gates`. A stop with no change request, such as a local-only run, has none.

**Interrupted writing stages:** an implement or resolve stage records a
[recovery checkpoint](recovery-checkpoints.md) of its worktree before it edits
and again when it is interrupted or runs out of quota. A quota stop hands the
same worktree to the configured fallback once, from a complete checkpoint, as
[routing](routing.md#quota-handoff-in-a-writing-stage) describes. A checkpoint,
a handoff or an operator adoption is provenance only: the work it carries is
reviewed, rereviewed and checked exactly like any other change, and none of
them approves anything or skips a required check.

### The CI gate

`scripts/ci_gate.py` is the cycle's only wait on checks. `run_cycle.py` calls it after a clean review, and both orchestrators run its command line with the target repository root so it reads `code_cycle.ci.required_checks` from that repository's `.code-cycle.yml`. No stage and no model polls: the implementation and the reviews read the checks once and return.

- **Required checks** come from `code_cycle.ci.required_checks` when configured; otherwise they are the ones the base branch's classic protection and active rulesets declare. When neither source declares checks, every check reported on the SHA is required, identified by name and source app. If a GitHub plan returns 403 for the protection/ruleset reads, the gate uses check runs reported for that exact SHA and records `check_runs_fallback`. Other read failures remain `CI_UNREADABLE`. Repeated runs count once, as their latest run, so a failed attempt does not block a successful retry.
- **Only `success` passes.** `failure`, `cancelled`, `timed_out` and every other unsuccessful conclusion fail; `skipped` and `neutral` do not pass either. A declared check that has not reported yet is pending until the deadline, and missing after it.
- **The SHA must still be the head.** Every read first confirms it. A pass is confirmed by one more read of the head and then of the clean review's receipt, with nothing published after it.

| Gate result | What the cycle does |
|---|---|
| `CI_PASSED` | `READY_FOR_MANUAL_MERGE`, once the receipt still holds |
| `CI_FAILED` | one resolution round, told the SHA and the number of failed checks, never their names, which the change under review writes; a resolution that leaves the head unchanged stops as `no_progress` |
| `CI_HEAD_MOVED` | the clean review is not reused: the runtime fast-forwards a clean worktree to the open pull request head and starts one fresh rereview; a dirty worktree stops as `BLOCKED` with `worktree_dirty`, a diverged branch stops as `BLOCKED` with `worktree_diverged`, and a second head move stops as `head_moved` |
| `CI_SKIPPED`, `NO_CI_CHECKS_FOUND` | `HUMAN_INTERVENTION`, recorded as `ci_not_passing` |
| `CI_TIMEOUT`, after `ci.timeout` (default 900 s) | `BLOCKED`, recorded as `ci_timeout`; the clean review stays valid for that SHA |
| `CI_UNREADABLE` | `BLOCKED`, recorded as `ci_unreadable` |

Before a resolution that follows `CHANGES_REQUESTED`, the runtime reads the reviewed head's checks once, without waiting: a failure already reported there reaches that resolution beside the findings. Review findings and CI failures stay separate, and neither resolves, replaces nor hides the other. Under `strict`, resolution keeps its own wait for the head it pushes. Under `parallel`, it reads that head's checks once, reports them, and returns; the CI gate owns the wait.

Before GitHub `resolve` or `rereview`, and before recovery of a published
`review`, the runtime checks the open pull request head and fast-forwards the
clean linked worktree when needed. If the checkout is already at that head, no
move is needed and the existing dispatch path is preserved, including for a
dirty checkout. Failure to query the pull request blocks the stage with
`stage_not_completed`; when a move is needed, a dirty worktree or diverged
checkout blocks with `worktree_dirty` or `worktree_diverged`. Successful moves
are recorded as `worktree_synchronized` stage events with the old and new full
SHAs; the event is attributed to the stage about to run.

### Resume while awaiting CI

`run_cycle.py --from rereview --pr <n> --ci-policy parallel` reads the change request's trusted comments first. When the latest receipt is a clean `review` or `rereview` of the PR's current head and the published findings block nothing, no review is dispatched: the cycle only runs the gate. A moved head, a later receipt from another stage, a malformed receipt, or a blocking finding reviews the current head instead, and a change request whose state cannot be read stops as `BLOCKED`. On GitHub, `--from review` reuses a completed review the same way (#565): a clean one under `parallel` goes to the gate, and a runtime-published `CHANGES_REQUESTED` that is still the active review of the current head continues at resolution. Reuse of `CHANGES_REQUESTED` applies only to explicit `--from review`. The automatic duplicate-dispatch check still records `no_progress` for that completed review, and explicit `--from rereview` dispatches a rereview. An interrupted review left no completed receipt, so its relaunch dispatches a fresh initial review, as does any other case, including a rejected receipt. A [manual rereview](#manual-rereview) receipt is never reused this way, however clean and trusted.

## Manual rereview

When no stage can run the final rereview, for example because its checks cannot run inside the sandbox, a person may run it in their own session and attach it to the cycle. Without a record, a rereview that ran outside the runtime is invisible to the cycle: when a dispatched rereview stops without completing on a GitHub change request, the stop names the missing receipt and the command that records it.

```bash
python3 scripts/manual_rereview.py record --repo owner/name --pr 123 \
  --status APPROVED --confirm-head <full current head SHA> \
  --check 'pass:python3 -m unittest discover -s tests:https://example.test/log/1' \
  [--finding REV-001=resolved] [--dry-run]
```

It publishes one PR comment whose schema-2 receipt says what it is:

```text
<!-- code-cycle-stage {"schema":2,"provenance":"manual","stage":"rereview","attempt_id":"manual-<digest>","head_sha":"<sha>","confirmed_head":"<sha>","operator":"<login>","status":"APPROVED","checks":[{"name":"…","result":"pass","evidence":"https://…"}],"finding_outcomes":[],"repo":"owner/name","change_request_id":"123"} -->
```

- **Provenance.** `provenance: manual`; a receipt without the field is a runtime receipt. Only a `rereview` with `APPROVED` or `CHANGES_REQUESTED` can be manual, and an `APPROVED` one cannot leave a finding `open`.
- **Operator.** The login of the account `gh` is authenticated as, read from GitHub. There is no flag for it, and a resume refuses a receipt whose `operator` is not the account that published it.
- **Confirmation.** `--confirm-head` must be the full SHA of the PR's current head; it is written as `confirmed_head` and must equal `head_sha`. A closed PR or another head publishes nothing.
- **Checks.** Each `--check RESULT:NAME:EVIDENCE` is declared by the operator, with `pass`, `fail` or `not_run` and a link to its evidence. The comment says they were not run by the runtime, and the report repeats that.
- **Idempotent.** The attempt ID is derived from what the receipt records. Recording the same rereview again finds the operator's earlier comment and publishes nothing; a different record is a new comment, and no earlier one is edited.
- **Not an approval.** Recording says nothing about whether the change passes.

`run_cycle.py --from rereview --pr <n>` then looks at the change request's latest trusted receipt, under either CI policy. When it is not manual, the resume behaves as before. When it is manual, the cycle accepts it only if all of these hold, and otherwise stops with `HUMAN_INTERVENTION` (`manual_rereview_rejected`) naming the missing step:

- its operator is the account that published it;
- its head is the PR's current head: a new head invalidates the confirmation, and the stop gives the command for the new head;
- its verdict is `APPROVED`: `CHANGES_REQUESTED` is resolved with `--from resolve`;
- every published finding that still blocks approval is one it records as `resolved` or `not_applicable`;
- nothing readable was published after it. A later runtime receipt is simply the latest one, and the resume follows it.

An accepted manual rereview dispatches no review. It goes through the same [CI gate](#the-ci-gate) as a runtime review, under `strict` too: every required check of that head must pass while it is still the head, the PR must merge cleanly, and the receipt must still be the latest publication. Only then does the cycle end `READY_FOR_MANUAL_MERGE`. Failed checks or a conflict stop with `HUMAN_INTERVENTION` (`ci_not_passing`) rather than dispatching a resolution, and a head that moves during the wait stops as `head_moved`. The report, the cycle's telemetry row and its status file carry `review_provenance: manual`.

Limits: GitHub only; one manual rereview closes one head; the runtime never runs the declared checks, and the operator answers for them. A host-run executor that the runtime launches is a separate design (#291) and can record its own provenance through the same contract.

## Anatomy of a review comment

A published comment carries three kinds of machine-readable line. Their tokens stay in English whatever language the prose uses.

```text
#### [CCR-20260918-001] · senior_reviewer · anthropic/claude-sonnet-5→claude-sonnet-5 · high · schema:2
#### [CCT-20260918-001] · cheap_coder · openai/gpt-6-luna→? · high · triaged:0123…4567 · schema:2
#### [REV-004] · medium · resolved · valid · blocks:yes — Short title
```

| Line | Written by | Tokens |
|---|---|---|
| **Review run** `CCR-…` | each review or rereview, once per run | run ID · profile · `provider/requested→resolved` model · effort · schema |
| **Triage run** `CCT-…` | each resolver, once, before editing | run ID · profile · model · effort · `triaged:<sha>` (the commit every disposition was judged against) · schema |
| **Finding** `REV-…` | every publication of a finding | ID · severity · status · disposition · blocks — title |

`model_resolved` is what the **executor** reported having launched, never what the agent believes it is. When the executor doesn't report a model (Codex never does), the line shows `?`, which means "can't know" rather than "matched". When the runtime routed the stage, the profile, requested model, and effort are copied verbatim from the routing decision.

Without runtime routing, both review and triage lines use the reserved profile
`manual`, which is not configurable and never replaces supplied routing data.
Record the host-configured provider, model selector, and effort, not the agent's
self-description. Prefer effective values exposed by the active session. If the
host does not expose them, resolve only the relevant config keys, applying the
Codex order `-m`/`--model` or `-c`/`--config` override → trusted project
`.codex/config.toml` → selected `profile = ...`/`--profile` file under
`$CODEX_HOME` → `$CODEX_HOME/config.toml` (default
`$HOME/.codex/config.toml`). Read `model_provider` from the effective host
setting or CLI override, not project config. For Claude Code, use the active
session model and effort, including current `/model` and `/effort` selections;
if not exposed, follow the key's precedence across managed settings,
per-session `--model`/`--effort` or `--settings`/environment overrides, and
active project/local/user settings. The user file is `~/.claude/settings.json`.
Keep a configured alias such as `opus` as the model selector; do not expand it
to a versioned model ID. If the host exposes only a full ID, record that ID.
Read only the model/provider/effort values needed and never
print or copy unrelated configuration. Write `unknown` independently for any
unavailable value. `model_resolved` remains `?` without an executor receipt.

A skill that republishes a comment keeps every run line it didn't write.

### Review-run identifiers

Each initial review or rereview execution gets its own `CCR-` identifier
within the repository and change request, including reviews that publish a
`BLOCKED` result. The runtime allocates it before starting the reviewer.
Manual reviewers run the installed `review_run_id.py` helper once per
execution. Both use a UUIDv4 rendered as 32 hexadecimal characters after the
prefix. Independent processes can allocate concurrently using operating-system
randomness, without sharing a counter, database, or view of the latest comment.

Keep the ID for the entire execution, including publication retries for that
execution. A fresh dispatch after a block or resume gets a fresh ID. Recovery
that reuses a completed publication keeps the ID in that publication. Missing
or stale local history does not affect allocation. Published comments remain
the source for recovering earlier runs and finding attribution.

Historical IDs remain readable. Recovery keeps distinct publications that
reuse a label when the comment identifies its own review, such as a standalone
review line or a leading review line backed by a review receipt. It reports the
duplicate label and leaves earlier finding attribution and published comments
intact. Comments can still quote earlier run lines as part of their history.

## Finding fields

| Field | Values | Answers |
|---|---|---|
| ID | `REV-001`, `REV-002`, … | Stable for the life of the PR. Never renumbered or reused. New IDs continue after the highest one ever seen. |
| Severity | `critical` · `high` · `medium` · `low` | How bad the impact is. Delegated passes report P0–P3, and the cycle skill maps them. |
| Status | `open` · `resolved` · `not_applicable` | What happened to the code. It keeps moving between rounds. |
| Disposition | `valid` · `debatable` · `incorrect` · `obsolete` · `needs_clarification` · `-` | What the first resolver made of the finding. `-` means not triaged yet, and reviewers always publish `-`. |
| Blocks | `blocks:yes` · `blocks:no` | Whether it prevents approval. It is set independently of severity. |

**Status and disposition are orthogonal.** `resolved` + `valid` is an accepted finding that was fixed. `not_applicable` + `incorrect` is one the resolver rejected with reasons. `open` + `debatable` is still under discussion.

**Dispositions are frozen.** The first resolver assigns them, before editing and against the triage commit. They are never recomputed later. That way a disposition measures whether the finding was right when it was written, not what the code looks like after the fix. See [Instrumentation → Dispositions are frozen](instrumentation.md#dispositions-are-frozen).

**Rereview outcomes** for a previous finding: `resolved` (verified by running it), `still_open` (still reproducible, or fixed but unverified), `not_applicable` (its scope was removed or changed). A fix that is present but can't be verified is **not** `resolved`.

**Legacy headers** with four tokens (no disposition) predate this contract and read as `-`. They never block an open PR.

Other tokens that never translate: the functional statuses (`APPROVED`, `REVIEW_PASSED_AWAITING_CI`, `CHANGES_REQUESTED`, `RESOLVED`, `PARTIALLY_RESOLVED`, `BLOCKED`, `FAILED`, `READY_FOR_MANUAL_MERGE`, `HUMAN_INTERVENTION`), the CI gate results (`CI_PASSED`, `CI_FAILED`, …), and every JSON key.

## Round-delta comment layout

### Runtime-owned review publication

For GitHub runtime dispatches, the reviewer returns structured candidates and
verification evidence. The runtime publishes the review after the dispatch
completes, its result and current PR head are validated, and required security
work is accounted for. A permission stop, interruption or quota stop produces
no completed review comment. An uncertain upload is reconciled by reading the
PR before retrying.

The runtime owns the record only when [`review.trusted_authors`](#trusted-authors)
names at least one login, because it could not trust its own comment
otherwise. Without one, the reviewer publishes its comment as before and no
identity is assigned by the runtime.

For both `review` and `rereview`, the prompt asks for a unique temporary ID
matching `REV-[0-9]{3,}`, such as `REV-001`, for each new candidate. Use the
same ID in `blocking_findings` when the candidate blocks approval. These keys
are local to one response. The runtime accepts any unique, nonblank, single-line
string, including `REV-T1` and `REV-TMP-1`, and assigns canonical IDs before
publication. It rebuilds the blocking list from the canonical findings and
their approval flags. Verified findings and `matches_id` refer to prior IDs.
A new candidate's temporary ID may therefore equal a prior ID: a rereview that
verifies `REV-001` can also report a new `REV-001`, which gets its own canonical
ID. A rereview that reports the same finding, matched by title and path, as both
verified and new is refused with the finding named.

An invalid finding stops publication with `BLOCKED` and
`publication_unverified`. The diagnostic names the finding and field, using
the list position when the ID is missing. The stop prints the path to the
private decisions JSON. Its `rejected_review` entry retains the original
verdict, head, attempt, finding lists and blocking IDs for inspection.

A version-1 `code-cycle-review` metadata block binds the published snapshot
to its attempt and reviewed head, names the superseded attempt, and records
the internal identity and path of each canonical finding ID. The runtime
assigns new sequential `REV-xxx` IDs and validates a candidate's prior match
using normalized title and path. An existing finding keeps its identity and
its visible ID. Omitted findings retain their last state. A rereview must
provide a reason to close a finding. Resolve receives the reconciled
canonical finding list and must use its IDs when referring to earlier evidence.

Legacy independent initial reviews with one matching attempt receipt can be
reconciled when they concern the same request and reviewed head. Incomplete
reviews reserve their historical IDs but do not enter the active findings.
Distinct findings from completed reviews with conflicting original IDs are
assigned unused canonical IDs, with a reference to the original comment in
the recovery notes. A collision in an individual comment, an incompatible
identity in a resolution or rereview, or an ambiguous match remains a stop.
Original comments remain readable as evidence.

Resolve, rereview, and initial-review comments show the latest run line and
only the findings whose status, disposition, or evidence changed during that
round. Each changed finding gets one concise visible line for its cause, fix,
and test. Unchanged findings share one count line, and unchanged sections use
one line such as `Security: no change` or are omitted. Keep the visible portion,
through the line before the first `<details>`, at or below 1,200 characters.
The staged-comment validator enforces the budget in
`scripts/review_contract.py`; history recovery checks the machine-readable
contract without applying this limit to comments published under older
layouts. A regression test checks an accepted staged comment, an over-budget
staged comment, and a longer legacy comment. Shorten optional summary text to
fit while retaining one line per changed finding.

Put earlier run lines, stage receipts, full per-finding history, verification
tables, environment details, and supporting evidence in one collapsed
`<details>` block. Initial-review comments use the same layout: the latest run
line, scope and finding-count summary, one-line summaries for changed findings,
and verdict stay visible; finding headers and detailed review evidence remain
in the collapsed block. When enabled, the `ORCHESTRATION_RESULT` may use a
separate collapsed `<details>` block alongside the history block. The raw
comment body retains every receipt, run line, finding ID, status, and
disposition. Recovery parses that raw body, including content inside
`<details>`, so collapsing the history changes its presentation without
changing the machine-readable record.

## Trusted authors

Later rounds recover findings from the PR's comment history, and a comment can be written by anyone. So recovery only folds in comments from logins listed in `review.trusted_authors`:

```yaml
code_cycle:
  review:
    trusted_authors:
      - your-login
      - your-review-bot
```

- Logins compare case-insensitively. Author identity comes from provider metadata, never from comment text.
- **No list, or an empty list, means no trusted authors.** A round that needs to recover history then stops with `BLOCKED`.
- `cc-provider-bootstrap` proposes the authenticated code-host login when the list is absent, and adds it only on confirmation. It never edits an existing list.
- The whole history is read in order. Other authors are ignored (and noted), and a malformed trusted comment is skipped rather than halting recovery.
- Ordinary discussion without contract headings starts an empty record.
- A later comment updates findings; it doesn't replace them. Leaving out an ID never deletes it. Two different titles under one ID are a collision, and recovery stops with `BLOCKED` rather than guessing.

## Missing structured result recovery

Review contract schema 2 adds an attempt receipt to the published PR summary.
Schema-1 run lines remain readable, but tokenless historical evidence cannot
automatically recover a missing result. When the runtime supplies `attempt_id`,
publish this metadata with the actual repository, PR, stage, current full head
SHA, functional status, and explicit outcomes for this attempt:

```text
<!-- code-cycle-stage {"schema":2,"repo":"owner/repository","change_request_id":"123","stage":"resolve","attempt_id":"attempt-runtime-token","head_sha":"0123456789abcdef0123456789abcdef01234567","status":"RESOLVED","finding_outcomes":[{"id":"REV-001","status":"resolved"}]} -->
```

When the runtime hands the stage an execution plan, the receipt carries
`plan_id`, `revision` and `digest`. For compatibility, `plan_revision` and
`plan_digest` are accepted as fallback aliases for `revision` and `digest`; the
reported aliases are retained under `normalization.original`. If an alias and
its canonical key are both present with different values, the receipt is
rejected and names the conflicting keys. Canonical keys take precedence when
they agree with their aliases.
`validate-triage-comment.py` checks every receipt of `$TMPDIR/pr-comment.md`
before the stage publishes it.

**Receipts are read one by one.** A summary comment accumulates the receipts of
every attempt for the life of the change request, so one malformed receipt must
not hide the valid ones next to it. The review gate (`receipt_problem`) reads each
receipt on its own: a receipt that fails the contract is dropped and the cycle
report carries a `warning: ignored a malformed stage receipt of attempt <id>` line
naming its attempt and the reason. A malformed receipt of the attempt being gated,
or one whose attempt cannot be read but which mentions it, still stops the cycle
as `BLOCKED` with `its receipt cannot be read (<reason>)`, naming the offending
key, because approval never rests on an unreadable receipt of its own attempt.
For publication order, the first valid receipt for this repository and change
request in each trusted comment represents that comment's attempt; later
receipts in the same body are repeated history. The gate compares those
per-comment publications in comment order, so an accumulating comment with the
gated receipt first does not appear newer because it repeats older receipts
after it. A later comment or a new attempt at the front still invalidates the
gated review. The CI report line uses the SHA passed to the gate and checked by
that read.
Plan reuse and history recovery read the same way. `trusted_receipts`, which
decides whether a clean review is reused and which review boundary a resolution
starts from, still treats any unreadable trusted receipt as possibly the latest
and reviews again.

This is evidence, not a replacement for `ORCHESTRATION_RESULT`. Finding headers
alone never establish a resolution claim. A receipt with `BLOCKED` or `FAILED`
vetoes recovery. The GitHub runtime reads the open PR and its complete paginated
comment history using `gh`, checks provider-authenticated trusted authors, and
requires exactly one receipt matching repository, PR, stage, attempt and SHA.
The checked-out SHA must also equal the PR head. Changed-SHA, stale-attempt,
ambiguous, malformed or untrusted evidence stops the cycle with a reason.

An eligible missing-result attempt remains failed. Its recovery is separately
recorded as `recovered_pending_verification`. Recovered implementation advances
to review; recovered resolution, including a comment-only resolution without a
push, advances to rereview. The verifier must execute the verification, report
the recovered head, and explicitly confirm or reopen every claimed finding ID.
Reopened findings invalidate those claims and feed the ordinary survivals ladder
and resolution limit. Other code hosts keep their existing missing-result stop
until a provider-specific evidence reader is available.

### Review verdicts recovered from a receipt (#486)

A review or rereview is never dispatched again for the same head only to obtain
a structured verdict. When its result is unreadable (`unreadable_result`,
`no_error_report`), or the stage ends on a permission stop
(`environment_restricted`, `permission_required`) after it published its
receipt, the runtime recovers the verdict from that receipt and continues to the
CI gate. Recovering the verdict is not recovering its verification evidence, so
a receipt-recovered review keeps the guarantees of the
[manual-rereview gate](#manual-rereview) and its real provenance:

- the receipt is valid, trusted and attributable to the stage's attempt, and
  matches the repository, the change request and the current head, with nothing
  published after it that invalidates it;
- its status completes the stage under the cycle's CI policy, no published
  finding is open and blocking, and its `finding_outcomes` do not contradict
  the published findings;
- evidence already present is kept; what a receipt cannot establish stays
  `not_verified`. A receipt carries no checks and no `security_audit_ran`, so a
  plan that requires a security audit stops as `verification_unverified` with
  `receipt recovery has a pending required security audit; resume the audit
  obligation`, and never reaches `READY_FOR_MANUAL_MERGE`;
- when any of these fails, or several receipts make the attempt ambiguous, the
  cycle stops as `no_progress` and names the cause
  (`receipt recovery cannot establish a clean review: …`). It never relaunches
  the review.

A permission refusal of that stage is listed as a warning, never as the cause of
the recovery stop. Under the `parallel` CI policy a receipt reporting
`REVIEW_PASSED_AWAITING_CI` is a completed review claim, and the CI gate still
decides approval: recovery itself never records `APPROVED`.

## Security triage

Every review and resolution round decides whether `cc-security-review` runs:

```text
security_required = deterministic_rule OR reviewer_requests_security
```

- **The rule** matches changed paths, filenames, and PR labels against `security_review.always_when` plus the mandatory minimum. The minimum always covers CI and automation, secrets and keys, and agent/toolkit configuration; the exact patterns are in the table linked below. Other built-in defaults cover auth, middleware, migrations, routes, and policies directories; lockfiles; Dockerfiles; `*.env.example`; and labels meaning security, auth, privacy, data, secrets, or dependencies. See [Configuration → Security review rule](configuration.md#security-review-rule).
- **The reviewer** may add an audit for anything touching sessions, tokens, validation, public APIs, uploads, personal data, CORS, cookies, headers, deployment configuration, or dependencies. It can **never remove** one the rule fired.
- Declaring a rule replaces the corresponding built-in default lists, but cannot remove the mandatory path and file minimum. Leaving it out keeps all built-in defaults, so a missing configuration can never switch the gate off. Overlapping matches are reported once. Labels remain configurable.
- The comment always says whether the audit ran and which half fired. When nothing fired, it says the audit was skipped after triage. Silence is not a triage result.

`scripts/security_gate.py` is the reference implementation.

The native execution plan can also require security (for example, under Full
or when diff paths are unavailable). Its `security_required` obligation is
mandatory even when the rule and reviewer judgement would otherwise skip it.

## The structured result is opt-in

`ORCHESTRATION_RESULT`, a strict JSON block with IDs, statuses, and SHAs, is emitted only when:

- you ask for it (`--json`, `--orchestration-result`, "with the structured result");
- a worker contract requires it;
- the status is `BLOCKED` or `FAILED`, or no comment could be published.

When it is emitted alongside a published comment, it is collapsed in a `<details>` element there, not repeated in the response. Otherwise the published comment, with the headers above, is the record. See [Instrumentation → The comment is the record](instrumentation.md#the-comment-is-the-record).

Review and rereview results include the boolean `security_audit_ran`. Use `true`
only when the `cc-security-review` pass completed for `reviewed_head_sha`, even
if it found vulnerabilities. Use `false` when triage skipped it or execution
could not complete, and explain why in the comment. A clean review status does
not imply an audit. If the execution plan requires security, an omitted or
false value stops the native cycle with `verification_unverified`; prose that
says an audit ran does not substitute for the structured field. Both review
skills' result examples declare the field, including its use in blocked results.

## Exit conditions

An orchestrator reports `READY_FOR_MANUAL_MERGE` only when **all** of these hold on the code host:

- the last review status is `APPROVED`, or under the `parallel` [CI policy](#ci-policy) `APPROVED` or `REVIEW_PASSED_AWAITING_CI`;
- `reviewed_head_sha` equals the current head;
- no open finding has `blocks:yes`;
- required checks passed. Pending, skipped, failed, or missing checks are not success. Under `parallel` this is the CI gate's `CI_PASSED` for that SHA, never the review's own reading.

The last review may be a confirmed [manual rereview](#manual-rereview) of the current head, under either policy; the CI gate still decides, and the record says `review_provenance: manual`.

A human still owns the merge.

The `verified_change` objective completes after required verification and a
clean review with `HUMAN_INTERVENTION` and `stop_reason: approved`. This records
objective completion before merge readiness, including after verification-only
resume; it does not run the merge-readiness CI gate or report
`READY_FOR_MANUAL_MERGE`. `local_only` remains the stop for `local_change`.

The loop stops early with `HUMAN_INTERVENTION`, before another resolution is dispatched, on any of these:

| Stop | When | Recorded as |
|---|---|---|
| Iteration limit | the resolve+rereview budget is spent: `max_iterations`, default `3` in `run_cycle.py` and `6` in the orchestrator skills | `iteration_limit` |
| No progress | a resolution reports the same explicit `head_sha` as the review it addresses. Open findings retain their blocks and the stop names each omitted or still-open blocker. No rereview runs | `no_progress` |
| Required verification unavailable | a required check is unverified, acceptance criteria remain uncovered, or a required security audit was omitted or could not be verified | `verification_unverified` |
| Repeated findings | one `REV-xxx` ID survived a claimed fix twice | `repeated_findings` |
| Manual rereview not accepted | a resume's latest receipt is a [manual rereview](#manual-rereview) it cannot close on | `manual_rereview_rejected` |
| Publication invariant failed | during any publishing stage, a change request was merged or closed, the cycle branch moved non-fast-forward or was deleted, or the default or a protected branch moved ([Publication audit](role-workspace-policy.md#publication-audit)) | `publication_violation` |

Before the loop, an [issue review](#issue-review-before-implementation) can stop a new cycle as `needs_refinement` or `readiness_unconfirmed` without implementing anything.

Each resolve request names every open blocker from the latest reviewer decisions,
including new findings and earlier findings marked `still_open`. Partial updates
retain the last reviewer decision per ID. On resume the runtime reads the same
decisions from trusted review headers. Contested IDs add reproduction work to
that scope. For example, if REV-001 survives a fix and REV-004 is new, resolve
addresses both and reproduces REV-001 before editing.

A reviewer closure clears that ID's survival count. A subsequent regression
starts a new count. A resolver may reopen a reviewer-resolved ID only with a
failing reproduction of that defect on the current head. Each open outcome for
that ID in the structured result and the resolve receipt carries a
`reproduction` object with the executed `command`, positive integer `exit_code`
and nonempty `observed` failure. The runtime checks the reported evidence and
blocks unsupported reopenings. Recovery ignores an unsupported triage header.
The history cache keeps the reviewer's closure until the next review.

**A finding survives a claimed fix** when a resolution publishes its ID as `resolved` or `not_applicable` and the next review reopens it as `open` (`still_open` in a rereview's result). The claim is the status, never the disposition: a finding triaged `valid` and left `open` is no claim; one triaged `incorrect` and published `not_applicable` is one. Each claim is judged by the next review only, and within one run the last header for an ID is its position. These do not count:

An ordinary comment-only resolution leaves HEAD unchanged. A resolve stage
that reports completion is accepted only when publication evidence confirms a
moved head and the attempt's receipt; a receipt without a head change remains
`BLOCKED`. Publishing `not_applicable` after triaging a finding `incorrect` does
not bypass that evidence requirement or remove the reviewed blocks. For an
eligible missing-result attempt, the recovery path can still recognize its
published receipt and dispatch rereview; no survival is counted without a
subsequent readable review rejection.

| Sequence | Why not |
|---|---|
| `open@CCR → open@CCT → open@CCR` | the resolver never claimed it; the no-progress guard and the limit cover it |
| `resolved@CCT → resolved@CCR` | a confirmed fix |
| `resolved@CCT → not_applicable@CCR` | the reviewer agreed it no longer applies |
| `resolved@CCR → … → open@CCR` with no claim between | a regression, reported as one |
| a claim whose next rereview had no readable result | no rejection was observed |

The ladder has two rungs. After the **first** survival, the next resolution is told which IDs survived and must reproduce each with the reviewer's reproduction before editing, re-derive its cause, and not republish it `not_applicable` without new evidence; otherwise it reports `PARTIALLY_RESOLVED` and says the finding is contested. The **second** survival of the same ID stops the loop. Neither rung changes a model, profile, provider, or disposition.

The no-progress guard alone misses this pattern: a resolver that pushes a commit which does not fix the finding changes the head. On PR #74, `REV-001` went `open → resolved → open → not_applicable → open` across three reviews and nothing stopped it.

`review_contract.claimed_fix_survivals` is the single definition. It reads parsed trusted comments for analysis, attributing each comment to the run lines it introduces first (real comments republish earlier run lines, and one run can span several comments), and `run_cycle.py` feeds it the structured results of the current run. A resumed cycle (`--from`) does not start at zero: before its first stage, `run_cycle.py` rebuilds the claim and survival history from the change request's published comments, through `review_contract.comment_run_history`, keeping only the comments of `code_cycle.review.trusted_authors` (a trusted legacy comment with finding headers but no run line names no run and is skipped). A finding that survived once before the resume is contested on the next resolution, a second survival across runs stops with `HUMAN_INTERVENTION`, and the [max-effort escalation](#exit-conditions) follows the same history. The no-progress guard still starts empty.

An unreadable history is never an empty one. The resume stops before dispatching any stage, with the existing `stage_not_completed` stop reason and a reason that names the comment and the failure:

| History | Status |
|---|---|
| `review.trusted_authors` is empty | `HUMAN_INTERVENTION` |
| the comment fetch fails | `BLOCKED` |
| the freshness check of the change request fails | `BLOCKED` |
| another cycle on this machine holds the change request's writer lock | `BLOCKED` |
| a comment has no author metadata | `BLOCKED` |
| a trusted author's comment carries contract headings but cannot be parsed or placed in a review or triage run | `BLOCKED` |
| no review-contract comment at all, or only ordinary and other authors' comments | empty history; the resume continues |

On a GitHub code host the history comes from a local copy in the telemetry database when one remote check verifies it is current, and only the comments edited since the last sync are read otherwise; a missing or unverifiable copy is rebuilt from every comment. The comments remain the record. See [Telemetry → Cycle history](telemetry.md#cycle-history-schema-18), which also describes the publication outbox, the bounded re-read that confirms a `review` or `rereview` publication before it is retried (1 s, 2 s and 4 s, its outcomes and telemetry), and how a conflicting writer stops the cycle as `BLOCKED`.

Both orchestrator skills describe the same ladder and the seeding, and the package validator checks that they state it.

---

[← Skills reference](skills.md) · [↑ Documentation index](README.md) · [Verification →](verification.md)
