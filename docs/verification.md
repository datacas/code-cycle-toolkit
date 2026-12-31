# Verification

The toolkit counts something as verified only after it has run it. This page explains what that means for each stage, when a stage stops instead of continuing, and how checks are reported.

## The rules

1. **Execution is the evidence.** A fix read in the diff is *present*, not *verified*. `cc-verify` reports what ran, what passed, what failed, and what couldn't be verified, and why.
2. **Unverified stays unverified.** It is reported with its concrete reason and carried into the verdict and residual risk. "Environment unavailable" with no cause isn't an acceptable reason.
3. **Nothing is invented.** Commands come from what the project defines (lockfiles, manifests, task runners, CI). If a command doesn't exist, it isn't run.
4. **Verification doesn't edit code** unless you ask.
5. **A pass that couldn't run isn't a passed check.** A missing delegated skill is reported as a degraded pass.
6. **Compacted output isn't evidence.** A stage judges the whole diff and cites uncompacted output. When it can't obtain either, the affected part is unverified. See [Complete evidence](#complete-evidence).

## Running the toolkit's own suite

`python3 scripts/run_tests.py` runs the full suite in parallel: one Python
process per test module, `--jobs` at a time (default: the CPU count). A module
with more than `--chunk` tests (default 100) is split into chunks of test IDs,
so `test_run_cycle` runs as several units. Each unit is its own interpreter,
so modules share no global state; tests keep their own temporary directories.
The report prints the test count, the wall time and the slowest units, and
warns about every unit slower than `--warn-seconds` (default 120), so a single
module cannot silently dominate the suite again. Pass module-name fragments to
run only matching modules, for example `python3 scripts/run_tests.py consent`.
It is the repository's configured `test` check. The serial form,
`python3 -m unittest discover -s tests`, runs the same tests. The CI's Linux job runs `scripts/run_tests.py`, and each
Windows shard runs its assigned modules in parallel the same way.

The permission decision memoizes path resolution for one decision
(`stage_permissions.resolution_scope`); the hook and every public check open a
fresh scope, so no answer outlives the decision that computed it.

## Running the suite across agent hosts

Tests that exercise worktree selection or executor dispatch clear inherited
`HERDR_*`, `CODEX_*`, `CLAUDE_*`, and `ORCA_*` variables, plus `CODE_CYCLE_HOME`,
`XDG_CONFIG_HOME`, and `APPDATA`. A test that needs one of those settings sets
it explicitly in its own scope. `CODEX_HOME` points to an empty temporary
directory during those modules so Codex auth checks cannot fall through to the
developer's home directory. This keeps a developer's host selection, credential
path, and telemetry location from changing unrelated test behavior.
Herdr is optional when running the suite: with `HERDR_ENV` unset, worktree
selection uses Git directly; dedicated Herdr tests opt into the flag and mock
the command.

### Credential-read confinement (E7)

The unit suite checks every native stage profile's credential rules, explicit
exceptions, canonical symlink targets, and each missing-denial failure in
`probe_review_confinement`. The installed Codex confinement probe and `srt`
prerequisite probe also test synthetic credential stores without reading host
secrets. Claude settings with inherited `allowRead` are refused because that
setting could cancel a denial.

On a host that supports native sandbox execution, run the opt-in E7 matrix:

```bash
CODE_CYCLE_LIVE_CREDENTIAL_PROBE=1 python3 -m unittest discover -s tests -p test_credential_reads.py
```

This requires installed `codex` and `srt`. It exercises read/write, publishing,
registry and Docker-grant profile combinations on both executors, prints only
`READABLE`/`denied` states for synthetic stores, and fails on any unexpected
read. Publishing profiles must allow synthetic gh credentials and deny the five
other stores. No host credential contents are accessed. Preserve the output
and platform/version information as boundary evidence. macOS/Windows still need
platform validation before removing their Codex preparation fallback.

Do not opt in inside a native stage whose outer sandbox cannot support nested
Codex or `srt`. The test skips there; record that boundary as `not_verified`,
and keep unit results separate from real sandbox evidence. Static-only recovery
when the sandbox is unavailable does not establish credential confinement;
verification remains disabled under the existing recovery policy.

### Codex Git metadata sandbox

Writing Codex dispatches from linked worktrees need some of the worktree's Git
metadata, which lives outside the workspace: Git stores objects, refs, and
reflogs in the common directory, and the selected worktree's index, HEAD, and
pseudorefs in its private directory. Read-only dispatches receive none of it.

**No side effects.** Sandbox setup and teardown leave `.git` exactly as it was,
apart from the Git changes the stage makes on purpose. Codex's Linux sandbox
mounts each filesystem rule on its destination and creates a missing
destination as an empty file, which outlives the dispatch: an empty
`commondir` makes Git treat an ordinary checkout as a broken linked worktree,
and an empty `MERGE_HEAD` reports a merge in progress (#229). So no rule names
a path that does not exist when the profile is built, and nothing is cleaned
up afterwards, because a sweep of `.git` cannot tell a synthetic file from one
Git or another dispatch created meanwhile.

**Read-only common root.** The common directory is read-only. Write access goes
only to its `objects`, `refs`, and `logs` directories and to the worktree's
private directory; those are also the only `--add-dir` roots. The read-only
root protects, without naming them, `config`, `hooks`, `packed-refs`,
`commondir`, `gitdir`, `modules`, other worktrees' pointers, and the main
worktree's HEAD, index, lock files, and merge, rebase, bisect, and sequencer
state. Rules then make read-only only what exists: the private `commondir` and
`gitdir`, `config.worktree` and its lock, the workspace's `.git` gitfile, and
the main worktree's `logs/HEAD`, `refs/bisect`, `refs/worktree`, and
`refs/rewritten` with their reflogs, which sit below the writable `refs` and
`logs`. Git follows `commondir` and `gitdir` to find configuration and hooks,
and the gitfile keeps a later dispatch's grants on this worktree, so all three
must also stay readable; the probe reads them. Lock files stay creatable inside
the writable directories, which is how Git updates refs.

**What works and what does not.** `commit`, `fetch`, `push`, and loose ref
updates work. Anything that must rewrite a root-level file fails inside the
sandbox: deleting a packed ref, `pack-refs`, garbage collection, and fetching
into a shallow clone, which updates `shallow`. Writing Codex publish dispatches
set `GIT_CONFIG_PARAMETERS` with `gc.auto=0` and `maintenance.auto=false` so
automatic maintenance does not try. The common refs remain writable for
publication across branches; this filesystem boundary does not restrict ref
names, so stage instructions and GitHub branch protections remain part of the
publication boundary.

**Routing away.** A dangerous absent path cannot be protected without creating
it, so before dispatch the runtime routes the stage to another eligible
publisher, or stops that publishing operation with the reason when none is
available, when:

- `extensions.worktreeConfig` is on and the worktree's `config.worktree` or
  `config.worktree.lock` is absent;
- the effective `core.hooksPath`, read from local and worktree-specific
  configuration and resolved from the worktree's top level when relative, lies
  inside a writable Git directory. The worktree's private `hooks` is not a
  trigger, because Git never reads it, and the default common `hooks` sits in
  the read-only root. A hooks path inside the writable source workspace stays
  outside these rules;
- the stage would publish from the main worktree, whose index and HEAD live in
  the read-only common root. The cycle only grants Git metadata to linked
  worktrees, so this case arises only through a direct call.

Absent main-worktree `refs/bisect`, `refs/worktree`, `refs/rewritten`, and
their reflogs are accepted and left out.

**Codex's own carve-outs.** Codex itself protects `.git`, `.codex`, `.agents`,
and `.aws` below every writable root, and has been observed creating them as
empty directories in `objects`, `refs`, and `logs`. They come from the CLI
rather than from these rules, and Git ignores those dot-prefixed names in all
three directories.

**Testing it.** `tests/test_codex_git_sandbox.py` runs the real profile through
a fake `codex` that creates every missing rule destination, as the Linux
sandbox does, and compares `.git` before, during, and after the probe and the
dispatch. It also runs `commit`, `fetch`, `push`, and a loose ref update with
the common root made read-only by directory permissions. A live Codex CLI is
not available in CI. To check a supported CLI by hand on Linux, run a writing
publish stage from a linked worktree, then check that
`find "$(git rev-parse --git-common-dir)" -newer <marker>` lists nothing outside
`objects`, `refs`, `logs`, and the worktree's private directory, where `<marker>`
is a file touched just before the dispatch.

Before granting linked-worktree metadata, the runtime ignores Git directory,
worktree, index, and object-directory environment overrides. It also checks
that the workspace `.git` file, private `gitdir` and `commondir` pointers, and
Git's resolved paths agree and that the private directory is registered below
the selected common directory's `worktrees` directory.

Before dispatching any writing publish stage to Codex, the runtime runs a
deterministic local command with `codex sandbox` and the same filesystem rules.
It writes and verifies temporary markers in each granted root, checks that a
uniquely named marker cannot be created in the common root, `worktrees`, or
`hooks`, and that each existing protected file refuses writes, without a model
turn or network access. It never opens an absent protected name, and it removes
only markers that still carry its own token, after success, failure, timeout,
or interruption. A failed probe routes the stage to another eligible
publisher before dispatch and records the specific failure in the route reason.
Land issue #203 before issue #190, whose executor refactor reorganizes the
dispatch path this fix covers.

## Complete evidence

A host can change what an agent sees of a command's output. A command-rewriting
hook may compact `git diff`, test runs, or other output before the agent reads
it, and the only trace is a marker in the middle of the text. A review that
approves a shortened diff has not read the change it approved.

Measured on this repository with RTK 0.48, whose Claude Code hook turns
`git diff` into `rtk git diff` transparently (`git diff b9dbc54 91ba1dd`, the
PR #74 merge):

| Command | Lines |
|---|---|
| `git diff` through the hook | 495, with markers such as `... (100 additions truncated)` |
| raw (`rtk proxy git diff`) | 764 |
| `git diff --output=<file>` through the hook | 764 (the file is written by Git, unfiltered) |

In the same test, `gh` comment reads and exit codes were intact. The rule has two
layers:

- **The runtime supplies the diff.** When `run_cycle` dispatches `review`,
  `resolve`, or `rereview`, it writes `git diff <base>...HEAD` itself, through
  `subprocess` and `--output`, which no host hook rewrites. The base is the first
  of `change_bases_of` that resolves, the same resolution the change signals
  use. The file goes in a fresh directory under `evidence/`, beside the
  telemetry database (`CODE_CYCLE_HOME`, or the user configuration directory).
  That is outside the workspace and Claude's disposable review clone. It is
  also outside the system temporary directory, which Codex's `workspace-write`
  sandbox may write. If `CODE_CYCLE_HOME` puts it inside the workspace, `/tmp`,
  or `$TMPDIR`, no file is written and the prompt says so. The prompt names the file, the base, merge base and head
  SHAs, the line count, and the SHA-256. The file is removed when the stage
  ends. When no base resolves, no file is written and the prompt says so; the
  stage never receives a partial file.

  How far the evidence is protected depends on the executor:

  | Executor | Reads the file | Can the stage change it? |
  |---|---|---|
  | Codex, any stage | Its sandbox reads the whole file system | No; the operating system sandbox writes only its workspace and temporary directories |
  | Claude, non-writing stage | Granted the directory with `--add-dir` | Not prevented. Claude has no sandbox here, and an added directory is editable |
  | Claude, writing stage | Not granted; falls back to the skill's rules | Not granted, but not sandboxed either |

  For every executor the file is read-only, and after the stage the runtime
  checks its SHA-256 again. A changed or missing file stops the cycle as
  `stage_not_completed` before the stage's verdict is read. What this can't
  catch is a Claude stage that changes the file and restores it before it
  exits. For a review stage that matters, because the cycle acts on its
  verdict. No runtime can prove which bytes an agent read. For Codex the
  sandbox makes this case impossible. For Claude it is an accepted limit:
  Claude reviews remain trusted, with their capabilities unchanged and no
  secondary confirmation required. They are not runtime-verifiable against an
  edit to the evidence that is restored before the stage exits.
- **The evidence skills state the rule.** The eight evidence skills carry the
  shared `## Workspace tools and evidence` section, including its
  `### Complete evidence` subsection, for manual runs and for evidence other
  than the diff. A truncation or summary marker, or output
  shorter than its own header counts, makes the output incomplete. Diffs are
  read from a file Git wrote, or through the host's raw mode. When complete
  output can't be obtained, the affected part is unverified, never checked.

This section decides whether output is complete. [Evidence levels](#evidence-levels)
decides who produced it; the two don't overlap.

## Verification plan and tests version 2

New reports use `tests.version: 2` and `tests.checks`, replacing the legacy
top-level `tests.evidence` list. This is separate from the unchanged code-host
`checks.items` object. The enclosing result supplies `head_sha`.

```json
{
  "version": 2,
  "conclusion": "verified",
  "boundary": "not_required",
  "checks": [{
    "id": "configured-test", "command": "python3 -m unittest",
    "executor": "codex", "profile": "deep_coder", "context": "project",
    "required": true, "criteria": ["AC-1"], "level": "test",
    "provenance": "project", "reason": "configured test command",
    "head_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "result": "pass", "cause": "", "attempts": [],
    "evidence": [{"exit_code": 0, "executed": 14}]
  }]
}
```

`cause` is omitted or text. A null cause is normalized to empty text, and null
`attempts` or `evidence` is normalized to an empty array. A single object in
`evidence` is normalized to a one-item array, and its original object is kept
beside the canonical list in `normalization.evidence`. Other entries in
`evidence` must be JSON objects; malformed values are rejected with the field,
received value or type, and expected format identified. A pass without evidence
and an unverified result without a non-empty cause remain invalid.

`attempts` is accepted in the representations an agent reports by mistake, in
the implement, review, resolve and rereview reports alike, and always ends as an
array of objects. An integer count becomes an empty array, a string becomes one
object whose `note` is the string, and a string entry of the array becomes an
object whose `note` is the string. The original type and value stay on the same
check as `attempts_normalized` (`{"type": "int|str|array", "value": ...}`); the
key is absent when nothing was normalized. Any other shape (an object, a
number that is not an integer, a boolean, an entry that is neither an object nor
a string) is rejected with the field, the received type and the expected shape.
`evidence` is not normalized as attempt notes. Check levels accept only the
canonical values `static`, `test` and `boundary`; surrounding whitespace and
letter case are normalized and the original plus canonical value are kept in
`normalization.level`. No semantic aliases, defaults or type coercions are
allowed. An invalid level diagnostic names `check.level`, includes its type and
the bounded original value, lists the canonical values, and records the lexical
normalization already applied (`trim` and/or `lowercase`) when that changed the
value, or `none` when it did not. The level set in
`scripts/verification_plan.py` (`CHECK_LEVELS`) is the source of truth for the
validator, prompts and examples.

Unknown top-level keys in the closed issue-review result are removed from the
canonical result and retained under `normalization.original`. Required fields
and all known fields still undergo strict validation. The normalization record
is metadata only; it cannot change a status or supply missing evidence.

A report that names a frozen check (`configured-test`, `verify:<command>`) and
leaves out part of its identity (`command`, `executor`, `profile`, `context`,
`required`, `level`, `criteria`) is the same check: the runtime takes the missing
fields from the frozen one. For stage reports, executor and profile values are
also compared with the dispatch record maintained by the runtime. The stored
check keeps its concrete frozen executor/profile unless the runtime records a
completed fallback dispatch or a later handoff of the same check. Agent-reported
values cannot replace them.
A `runtime` placeholder has no concrete identity yet, so the
runtime binds it to the trusted dispatch before storing the check. The result's
`dispatch` records that dispatch and any `executor_mismatch` or
`profile_mismatch` with expected and observed values. It records a differing
agent claim separately as `reported_executor_mismatch` or
`reported_profile_mismatch`. A report claim alone does not invalidate evidence
when runtime provenance confirms the frozen identity. A concrete executor
mismatch, or missing executor provenance for an unbound placeholder, keeps that
check `not_verified` while retaining its evidence. A profile-only difference
is recorded but does not invalidate a passing result. The runtime evaluates
each check independently, so a mismatch does not erase other checks in the
same report. Other identity fields that the report supplies still have to
match.

When implement, resolve or rereview completes on a fallback executor, the
runtime transfers checks owned by other agents to the executor and profile
that ran the stage. It does this before comparing the report with the plan,
so the agent can echo the original identity it received. The transfer keeps
each ID, command, context, level, obligation and criterion link. Runtime-owned
checks and checks already owned by that executor retain their identity.
When a later completed code stage runs on another executor, it takes ownership
of previously transferred checks. For example, a Codex resolve can take back
checks from a Claude fallback after quota recovers. An ordinary dispatch still
records a mismatch for a check owned by another executor with no transfer.

Earlier results keep their original bindings. The latest executed pass or fail
on the current HEAD remains effective across handoffs, even when the new owner
omits the check. A new execution supersedes it. A check with no matching
execution stays pending under its new owner.

A tests block the runtime cannot read at all never ends the cycle `BLOCKED`:
the stage's report is accepted, a note and a warning name the field, its checks
stay `not_verified`, and the verification barrier asks about them at the end like
any other unverified check.

Freeze each check before execution. A result names the same check ID, command,
executor/profile and context. The runtime supplies frozen check identities to
later code stages. Copy that identity, including its owning executor/profile,
even when resolve or rereview is dispatched with another profile or executor.
A check requiring a different execution context gets a new ID and does not
replace the existing obligation. Required checks originate in project policy and
criterion links; an agent may promote, never demote. Record an unexecuted check
as `result: unverified`, with `cause`, evidence and actual recovery `attempts`;
do not invent an exit code. Results on another HEAD stay in history but cannot
prove the current change. An uncovered criterion remains open. Required failure
caps `tests.conclusion` at `failed`; required unverified or open criteria cap it
at `not_verified`. These caps never improve an agent conclusion. When a head
moves, the runtime invalidates evidence tied to the old head and resets the
stored conclusion to `not_verified`. At the barrier, that reset is recomputed
from evidence for the current head: if every required check passes and every
criterion is covered, the new head can be verified. A required failure,
unverified result, or uncovered criterion still prevents that conclusion; old
head evidence never supplies a pass. Older plans without the reset marker keep
their `not_verified` conclusion because their history cannot distinguish a
head-move reset from an agent's own conclusion. If verification remains incomplete with
no pending required check, the stop names the uncovered criterion or other
missing evidence and offers a concrete next step.

Before implementation, the runtime reads the GitHub work-item body once per
cycle and parses one explicit criteria section. Accepted headings are exactly
`Acceptance criteria` and `Criterios de aceptación`, case insensitive, as a
Markdown heading (`#` through `######`) or bold label. A trailing colon or
period is allowed inside a bold label or after it. The section is a flat list
at column zero using `-`, `+`, `*`, `1.` or `1)` markers and optional Markdown
checkboxes; another heading or a bold label ends it. Punctuated labels may
include prose on the same line, such as `**Label.** text` or `**Label:** text`.
A plain paragraph starting at column zero after a blank line also ends the
list. A trailing `Related: #450` paragraph stays outside the criteria. Blank
lines between items are allowed. Prose between items, nested lists and
blockquoted list items such as `> - A` still require refinement.
Bold markup inside a list item does not end the section. Empty, missing,
duplicate, placeholder or unparseable sections produce deterministic `needs_refinement`
before any implementation, even with issue review off or difficulty 1. They
are insufficient specification, never a failed test. Existing issues are not
migrated. `.github/ISSUE_TEMPLATE/work-item.md` supplies the grammar for new work.
IDs are `AC-n` in order, scoped to the execution-plan revision and content hash.
Plane and Jira return `not_evaluable` with reason `criteria reader unavailable`.
Their cycles stop as `BLOCKED` with `stop_reason: readiness_unconfirmed` before
any agent dispatch, regardless of issue-review mode or difficulty. Editing the
work item cannot clear this stop: a provider reader must become available
(Plane reading belongs to #238-A; Jira needs its own reader). This differs from
parsed criteria needing refinement; neither unavailable nor unmet criteria
count as satisfied.

For one release, omitted `tests.version` or version 1 accepts `tests.evidence`.
The compatibility interval starts with the first published release supporting
version 2 and ends at the next published release. With runtime obligations,
the adapter matches exact commands and preserves missing required checks as
explicit unverified results; absence never creates a pass. Legacy standalone
reports retain their historical evidence classification. Version 2 evidence
is normalized into a private compatibility view for `tests_basis`,
`boundary_verified`, telemetry and stats; this view is not a second result
contract. Malformed or unsupported reports cap at `not_verified`.
Stages that omit `tests` or report `tests.reason: no_code_change` without outcome
fields record no new test outcome and preserve the previous cycle-level outcome.
Explicit reports (including `checks`, `evidence`, `conclusion`, `passed` or `ran`)
still receive the deterministic caps, even with `no_code_change`; a required
boundary run can still be recorded as missing for completed code work.

The native driver's final barrier prevents `READY_FOR_MANUAL_MERGE` while a
required check is `unverified`, criteria remain uncovered, or required security
verification was omitted. It stops once with `HUMAN_INTERVENTION` and
`stop_reason: verification_unverified`. The stop and its decision record list
all unanswered required checks with their individual keys. Repeat
`--verification-answer` once per key on resume. The runtime keeps accepted
answers and asks only for the remaining decisions. Failed checks retain their failure;
blocked, omitted, missing-tool, inconclusive and environment causes remain
distinguishable metadata. `CI_PASSED` never turns an unverified local check into
pass. See [Execution plan](execution-plan.md) for persistence and receipt identity.

Resume with `--from rereview --pr <n>` or `--from review --pr <n>`. A matching
`accept` or `outside` answer is applied to recovered checks when the cycle can
reuse a trusted clean receipt on the same HEAD. The cycle reaches the CI gate
once all pending decisions are settled. A moved HEAD or a pending required
audit triggers the requested review before the verification gate. When a
changed condition permits a retry and the current
HEAD, recoverable plan and trusted receipt agree, the runtime dispatches only
`cc-verify` in a detached disposable clone without remotes, with one dispatch per
frozen executor/profile. It passes only
pending required checks, grouped and pinned by frozen executor/profile, and
retains passing results. It does not dispatch the
rereview agent or republish a stage comment. A still-unavailable environment
stops again without a retry loop. A moved HEAD, changed criteria, unbound command
hash takes ordinary reconciliation instead. When stored plan revisions exist
for the work item and change request, missing frozen verification history stops
with a diagnostic naming the missing checks and results; it never re-freezes
their identity. A first-ever `--from review`, `--from resolve` or `--from rereview`
with no matching stored plan creates a fresh plan with `partial` provenance from
the current criteria and reuses no evidence. An interrupt before recovery leaves the stored plan untouched,
and legacy empty interrupt revisions do not hide earlier recoverable evidence.
This does not
add a CLI start point or change `START_ORDER`/`CYCLE_STARTS`.

A manual check, whose command is `manual:<name>` (letters, digits, `.`, `_` and
`-`, at most 64 characters after the prefix), survives resume. Restoring binds
that identity from its journal proposal and nothing more: the command stays
non-executable, is never a verify prefix, and the check stays `unverified` until
evidence for the current HEAD says otherwise, so it still caps the conclusion.
Any other command needs today's policy to authorize it, or the plan is not
restored.

Resume is idempotent. The configured test command is recognized in a stored plan
by its plain command or by its command digest, so an unrestored plan, whose
commands are `sha256:` fingerprints, does not gain a second
`configured-test-<digest>` check. Consecutive resumes of the same change request
keep the same check identities, results, obligations and ownership history.
Completed code stages can transfer ownership as described above.

A check's execution identity is its `command`, `executor`, `profile`, `context`
and `level`. `provenance` and `reason` only describe it: the history store
normalizes them to `runtime`, so a report that describes a frozen check
differently, such as the configured test with `provenance: project`, is the same
check and keeps the frozen description. An executor, profile or context the store
kept as a `ref-<sha256>` reference matches the value it was derived from. Any
other difference in an identity field is another check: it needs a new ID, and
its report cannot overwrite the frozen check or record evidence for it.

When a resume cannot bind every stored command, for example because a proposed
command is no longer authorized, the commands that today's policy authorizes are
still bound and the others stay inert fingerprints. Every check, obligation and
earlier result is kept; the plan is recorded as `partial` and each check gets
an unexecuted recovery attempt on the current HEAD. The effective result is the
latest executed `pass` or `fail` matching the HEAD, frozen identity, configuration
and provenance, including any recorded prior owner of that check. Unexecuted
attempts never supersede executed evidence, and a
later executed failure always supersedes a pass. The full append-only history
and the selected entry's index and reason remain available in normalized reports.
An agent cannot bind a fingerprint by
reporting the command it hides: only today's authorization can, so such a report
is rejected like any other identity change. Existing unverified local checks
stay unverified until evidence for the current HEAD exists; CI never supplies it.

A rejected identity names the check and every differing field. Commands appear
only as a 12-character fingerprint prefix, marked `unbound` while the frozen
command is still a fingerprint; other values that are not plain tokens appear as
`ref-` references. For example:

```text
cannot rewrite frozen check identity: check configured-test-8478ec11cc826f7e differs in command (frozen unbound sha256:8478ec11cc82, proposed sha256:8478ec11cc82)
```

Identical fingerprints with `unbound` on one side mean the command is the same but
has no current authorization. Before dispatch, this text is the `BLOCKED` stop
reason with `stop_reason: readiness_unconfirmed`. In a stage report, it is a
report note while the report stays `not_verified`. An obligation demotion names
the check and what it would lose (`required`, `criteria`).

Hotfix requires `hotfix-reproduction` and `hotfix-regression`, both `required`,
with distinct focused commands proposed by the implementer. The configured
general suite satisfies neither identity. A missing proposal stops with
`needs_refinement`; a defined check that cannot execute stays `unverified`.
The implementer commits the reproduction before the fix. Under the reproduction
check's `history`, it reports the defect failure's SHA, command, environment and
`cause: defect`, preserving its output artifact. Evidence carries `test_sha256`,
`context_sha256` and `output_sha256`; the passing result on the fixed HEAD must
have the same test and environment fingerprints. An import or environment
failure is not a defect reproduction. Multiple results share one check ID;
only evidence for the current HEAD determines its current result. Changing the
test requires a new justified and revalidated proof, not replacing the old one.

## Evidence levels

Every recorded test outcome has one `tests_basis` token. The functional
conclusion is separate: it describes the agent's judgement, while the basis
says who produced the evidence that judgement rests on.

| `tests_basis` | Meaning | Example | Source |
|---|---|---|---|
| `claimed` | No executed command is attached | `"tests": { "passed": true }` | The agent |
| `agent_reported` | The result includes a command, exit status, and count, as reported by the agent | `pytest tests/test_x.py` → exit 0, 14 run | The agent; auditable in the comment, not proof |
| `runtime_observed` | The runtime observed the fact itself | Executor exit code, head SHA, or a command the runtime ran | The runtime |
| `externally_verified` | A system the agent does not control owns the fact | Checks on the pushed head SHA read by the runtime | The code host |

Evidence entries use `level: static` or `level: test` to describe the command;
these are command categories, not `tests_basis` values. `cc-verify` emits the
entries and one conclusion token: `verified`, `verified_with_reservations`,
`not_verified`, or `failed`. The conclusion is the agent's judgement and does
not raise its evidence level. Missing or contradictory evidence never becomes
a verified test outcome. Older telemetry rows without `tests_basis` are read
as `claimed`.

## Boundary verification

Some changes need one run where the code is actually used, not only a green
suite. `cc-verify` decides it with the security gate's shape:

```text
boundary_required = deterministic_rule OR verifier_judgement
```

The rule fires on changed paths classified as `api`, `auth`, `database`, or
`migrations`, the same classes as the `touches_*` change signals
(`stage_signals.boundary_rule_areas`). The verifier may add CLI entry points,
subprocess and adapter code, provider integrations, and runtime configuration;
it cannot remove what the rule fired. `cc-verify` lists what counts as a
boundary run for each area, and boundary runs write only to the disposable
workspace.

A required boundary run appears as an evidence entry with `level: boundary`:

```json
{
  "conclusion": "verified",
  "boundary": "required",
  "evidence": [
    { "level": "test", "command": "python3 -m unittest tests.test_config", "exit_code": 0, "executed": 9 },
    { "level": "boundary", "command": "python3 -m app.cli sync --config config.yml --dry-run", "exit_code": 0, "executed": null }
  ]
}
```

A non-zero boundary command fails the test outcome like any other command.
An expected failure, such as the malformed-configuration case, is recorded as
a command that checks the failure and exits 0 when it occurs. When the run is
required and no successful `boundary` entry exists, the runtime records
`boundary_verified: false` and caps a `verified` conclusion at
`verified_with_reservations`; the reason (`environment`, `cost`, or
`out_of_scope`) is listed under *Not verified*, where reviewers already read
unverified items and residual risk. When the driver observed the change, the
runtime applies the path rule itself, so a verifier that states
`not_required` for a migration still gets `boundary_verified: false`.
A stage that completed code work but reported no test outcome also records
`boundary_verified: false` when a run was required. Without a test report, a
review, a blocked stage, or a `no_code_change` resolution records nothing.
`boundary: not_required` records nothing new. The runtime never runs a
boundary check.

## What each stage verifies

| Stage | Verifies |
|---|---|
| `cc-implement-issue` | The narrowest related tests first, then the repository's required verification through `cc-verify` |
| `cc-initial-review` | Reproduces actionable findings when the environment allows it. Findings are marked as observed at runtime or found by code inspection. |
| `cc-resolve-comments` | Reproduces each original finding, applies the fix, and confirms it no longer reproduces. Then `cc-verify` over the fixes and related regressions. |
| `cc-rereview` | Reproduces every finding claimed as fixed. Only those it could verify become `resolved`. |

Depth follows the change:

- **Authorization:** both the allowed and the denied case.
- **API contracts:** status, payload, relevant headers, and error responses.
- **Frontend:** the affected flow in a browser, with console and network checks, desktop and reduced viewports, and loading, empty, error, disabled, and success states.
- **Persisted data:** migration state is checked before tests run.

## Stop conditions

`cc-verify` and `cc-run` **stop and ask** instead of marking something "not verified" and continuing when:

- runtime configuration is missing (for example, only an `.env.example` exists);
- a required database or service is unavailable;
- a needed port is held by an unknown process;
- migrations are pending that could change the result;
- permission to run a needed command is missing.

When one of these could be cleared by creating something (a config from its template, a local database, a results directory), the skill describes exactly what it would create and asks first.

Before invoking `cc-verify`, the cycle skills **preflight** these conditions without changing state. If preflight fails, verification isn't attempted, and the reason is recorded. In a resolution thread that reads, for example:

```text
Fix applied. Verification pending: environment unavailable (PostgreSQL on :5432 not running).
```

## Declared Docker checks and declined checks

A configured check that needs Docker asks for two separate permissions, in this
order:

1. **`docker_host`**, the host Docker socket for the whole dispatch, on both
   executors ([Routing](routing.md)). Without it every Docker command reports the
   socket restriction, and no command consent stands in for it.
2. **The check itself**, as an exact-operation consent of the existing store
   ([Host permissions](host-permissions.md#when-a-command-is-denied)). With the
   socket granted, Claude's hook still holds only `docker compose
   up|down|ps|logs|build` in its table; a declared `docker compose ... run ...`
   check, `docker run`, extra arguments, another Compose file or service each
   become their own question, never a fixed refusal.

The consent identity of a Docker command is the repository, its directory
relative to the checkout, the normalized command, the SHA-256 of the effective
Compose configuration (`docker compose <same global options> config`, with the
same environment prefixes and directory as the run) and the check identity
(`configured-test` or `verify:<command>`). Paths inside the per-dispatch clone
and `$TMPDIR` are normalized, in the words, the values of environment prefixes
and the resolved configuration; the prefixes themselves stay, so a command with
`DOCKER_HOST`, `COMPOSE_FILE` or `LD_PRELOAD` is another command. Review and
rereview and every other stage role share the identity (#500). A change of any part asks again.

For JSON output, `config_sha256` covers the entire resolved model with sorted
object keys and the original list order. It ignores the absolute checkout and
`$TMPDIR` prefixes but keeps the remaining paths, including build contexts,
bind sources and any resolved env-file paths. A checkout path in a command
also matches before punctuation such as the semicolon in `cd ${PWD}; make`.
Letters, digits, underscores, dots and hyphens continue a name, so a sibling
such as `clone-backup` keeps its full path when the checkout is `clone`.
The digest distinguishes literal `<checkout>` and `<tmpdir>` text from paths,
including paths immediately after a shell redirection operator.

The digest replaces a project name matching the Compose project directory
and the generated `project_key` names of networks, volumes, configs and secrets
with a fixed project marker (#575). Explicit `-p`, `--project-name` and
`COMPOSE_PROJECT_NAME` settings retain their names. Compose JSON does not
distinguish a file-level name equal to the directory default from that default.
External resource names, service commands, images, privileges, mount targets,
relative paths and resolved environment values still affect the hash. A grant
from an earlier review therefore works in a fresh clone with the same model.
Older grants with a different digest require a new answer. For non-JSON output
the hook hashes the text with location prefixes normalized and reports that
it could not inspect mounts or privileges.

The hook resolves the configuration on the host before anyone answers, so the
command chooses nothing it executes: the hook always runs its own `docker` from
its own `PATH`, never the command's first word, and drops prefixes such as
`PATH`, `HOME`, `LD_*`, `DOCKER_*` and `XDG_*` from that resolution (they stay
part of the identity). Git remote includes are switched off for it. An OCI
remote `include` would still be fetched by `docker compose config`; a
configuration that needs one is resolved with the user's network access.
Interpolated environment values are replaced by `<env:NAME>` in the warnings.
Nothing is resolved without `docker_host`, even when consents are stored: the
socket question comes first. One hook invocation resolves a command once, and
all its attempts share a 20-second budget, well under the hook's 60-second
timeout; when the budget runs out the hook kills the resolver's process group
and refuses the command. The hook is registered with `"onFailure": "block"`, so
a hook that fails or times out refuses the call instead of letting it through.

The question and the evidence list, as warnings, the host access of the
effective configuration: bind mounts outside the checkout, `privileged`, host
network, PID, IPC, UTS, user or cgroup namespaces, added capabilities, devices
and Docker socket mounts. After consent the toolkit refuses none of them. When
the configuration cannot be resolved at all, the run cannot be identified and
stays refused, like shell syntax the hook cannot parse.

That refusal names its observed cause instead of the table: `docker compose
config` failed because the Compose file is missing from the checkout (a branch
that predates the commit that added it) or an `env_file` that Git ignores, such
as `.env`, is not in a clean clone or worktree (#493). Docker would fail the same
way without the toolkit. No question is asked, because an operation without an
identity can never be granted or stored, and the stage is not stopped: the
refusal is classified `unverifiable_check`, the check stays `unverified` with that
cause, and the hook tells the stage to record it so and not to retry variants. To
verify it, update the branch with the base branch or create the missing file from
its template, then resume.

Claude's hook recomputes the configuration before each run, so a configuration
changed after consent is refused and asked again. A residual window remains
between that check and Compose reading its files. Codex has no command hook: the
runtime asks the same question before a Codex dispatch for each declared
Compose check, states each answer to the agent, and compares the digest after
the run; a change is recorded with both digests and a warning. On Codex nothing
limits the dispatch to the consented command or aborts a changed configuration.

A configured command that starts Docker indirectly, such as a package script,
runs after its own consent; the consent text and evidence state that it reaches
Docker without a per-operation check.

A required configured check that is denied, skipped, still unanswered at the
end, or accepted as unverified is recorded `unverified` with the decision, its
identity and the SHA. It is never essential: the stage completes with the
status the rest of its work earns, independent stages and CI continue, and CI
never replaces the local check. The runtime decides this from its own
permission outcomes on every stage, review included, and not from what the
agent reported: a refusal it reconciled, a Codex pre-dispatch answer, or a
stored `deny` that matches the check's current identity, which covers an agent
that obeys the denial and never tries the check again. The cycle ends
`VERIFICATION_INCOMPLETE` with `stop_reason=verification_unverified` and names
the pending check; any other final state names it too. To authorize it, revoke
the denial with `consent_control.py revoke --repo owner/repo --executor
claude|codex --grant-id command_<sha256>`, resume, and allow it when asked, or
pass `--grant command_<sha256>=persistent`. A configured check whose
identity the runtime cannot read (`unidentified`) was declined by nobody: it is
not recorded as declined, carries no grant to answer, and the agent's own
evidence, or the plan's `unverified`, decides it. A stage that reports `BLOCKED` over
the declined check without a structured completion claim stays `BLOCKED`: the
runtime never invents a verdict, and the stop names the check. A denial that
would break repository integrity, publication, credentials or security
invariants may still stop the cycle.

The final status depends on the decision and on the rest of the cycle:

- **`accept`** records that the required check remains `not_verified`; it does
  not satisfy the check. The cycle continues through applicable stages and
  CI. If the review is `APPROVED` and CI passes, it ends
  `VERIFICATION_INCOMPLETE` with `stop_reason=verification_unverified`. The
  stopped line names the accepted check and the HEAD it applies to.
- **`outside`** asks the runtime to run the frozen check command in a detached
  workspace at the recorded HEAD. The runtime captures its exit status and
  output and records `pass` or `fail` under the normal verification rules.
  The option is omitted when no runnable command or cycle workspace is
  available; the decision then offers `accept` alone. An unanswered choice
  remains `HUMAN_INTERVENTION` with `stop_reason=verification_unverified`.
  The stored execution plan keeps the run with cause `outside_execution`, its
  SHA, result and exit code (the output is not stored). The final report lists
  it as `outside_verification`, also after a later resume, so it reads apart
  from a check a stage ran. A stage report cannot claim that cause.
- **deny** records a permission denial, not an acceptance. The denied check
  remains `unverified`; after applicable stages and a passing CI gate, the
  cycle ends `VERIFICATION_INCOMPLETE` with `stop_reason=verification_unverified`
  and names the denied check and HEAD. A denial that prevents a required
  operation from completing can still leave the cycle `BLOCKED`.

The local verification cap and the CI gate are independent facts about one SHA.
A cycle that local verification stops still reports the CI state of the reviewed
head, without waiting for it and without letting it replace the local check; see
[Review cycle](review-cycle.md#the-awaiting-state).

## Where verification runs

Stages that only verify or start services write their artefacts to a **disposable workspace**, never to the source tree. Reviews are read-only. See [Role workspace policy](role-workspace-policy.md).

A disposable clone holds tracked files only. When a check needs an ignored file, such as the `.env` a Compose `env_file` names, declare it in [`code_cycle.worktree.setup`](configuration.md#worktree-setup): the runtime prepares each review, rereview and verify clone before the agent starts, so the configured test can start there. The setup changes nothing about the result: a test that fails still fails the check. When the executor's own deny rule hides the file, the check stays `not_verified` with that cause.

`cc-run` starts services in dependency order and reports each one's process, PID, port, URL, and stop command. It never picks another port silently and never kills a process it didn't start.

## CI reporting

Every review reports the checks the repository actually defines, by their real names, and every state that isn't a pass: pending, failed, cancelled, skipped, and **missing**. A check the repository normally runs that didn't run on this PR is a finding, not a pass. When a repository policy skips a suite (for example, end-to-end tests on draft PRs), the review states it. `skipped` is never reported as `passed`.

For GitHub the reviewers use:

```bash
gh pr view <n> --json isDraft,headRefName,baseRefName,labels,statusCheckRollup
gh pr checks <n>          # output kept even on non-zero exit: it is evidence
```

### Command timeout of a configured check

A configured check (`allowed_commands.test`, `allowed_commands.verify`) runs in the foreground under a command timeout: 600 s unless the project raises it with `allowed_commands.timeout_seconds`, or one check with `allowed_commands.check_timeouts` ([Configuration](configuration.md#verification-timeouts)). The hook requires an explicit Bash `timeout` of at least the resolved value for that check, and a Claude stage's Bash environment allows the longest configured one. A configuration whose checks cannot fit the stage deadline is refused when it is loaded, naming the check. A check that reaches its timeout is `unverified` with cause `time_limit`, never a pass: it keeps the conclusion at `not_verified` while it is required, so the cycle cannot end `READY_FOR_MANUAL_MERGE`, and the evidence keeps both the stage limit and the check's own timeout.

### Stages that push wait for their head

A local pass isn't the change request's result. `cc-implement-issue` after it opens the PR, and `cc-resolve-comments` after it pushes a fix, wait for the checks **of the head SHA they pushed**, never an earlier run's, while any is queued or running. The wait is bounded by the repository's own timeout, or about 15 minutes when it states none. Their shared section *Checks of the pushed head* holds the rule.

| Checks of the pushed head | Result |
|---|---|
| every required check passed | the local result stands |
| failed within the stage's scope (its own code or tests) | the stage fixes it, pushes and waits again, at most two rounds unless the repository sets its own limit; these rounds aren't cycle iterations |
| failed outside the stage's scope (infrastructure, an unrelated flaky suite) | `PARTIALLY_RESOLVED` for a resolution, `BLOCKED` for an implementation, naming the check and why |
| still pending at the timeout | the local status stands, and every pending check is named; none is reported as passed |

Before pushing, the stage tests the way CI will when that's cheap: no reliance on the global Git identity, `~/.gitconfig`, cached credentials, or anything else only the developer's machine has. The summary states which environment assumptions its local run shares with CI and which it doesn't.

The published summary lists the final head's checks by name and state with the SHA they ran on. The structured result carries them as `checks`: `head_sha`, the counts `passed`, `failed` (failed, cancelled, or expected but missing) and `pending`, and the named `items`.

## In telemetry

When the runtime drives the cycle, each `tests_passed` value is stored beside
its `tests_basis`; the telemetry gate rejects a row that has one without the
other. A boolean `passed` without evidence is `claimed`. A well-formed evidence
list with at least one successful test entry and no failing command is
`agent_reported`. Missing or contradictory evidence fails closed. A stage that
reports `ran: false` records no test outcome. A justified no-code resolution
uses `"tests": { "ran": false, "reason": "no_code_change" }`, never
`passed: true`.

`cc-stats` groups outcomes by basis. It labels `claimed` as claimed and
`agent_reported` as reported; it uses “verified” for test outcomes only when
their basis is `runtime_observed` or `externally_verified`. Agent conclusion
tokens are shown separately from those evidence levels. It also shows the
boundary verification rate among the cycles that required a boundary run.

A verdict row also records `checks_passed`, `checks_failed` and `checks_pending` when the stage reported all three counts for its own head. Counts for a different head, or an incomplete set, record nothing. `cc-stats` sets each implementation and resolution head against its CI, so it can show how often a `RESOLVED` head was actually green. The check names stay in the PR comment. See [Telemetry](telemetry.md).

---

[← Review lifecycle](review-cycle.md) · [↑ Documentation index](README.md) · [Routing and models →](routing.md)
