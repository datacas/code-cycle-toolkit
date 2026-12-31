# Changelog

All notable changes to this project are documented here. This project follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.7.0] - 2026-12-31

### Highlights

- Native cycles run from an inspectable execution plan, and a resume continues
  from the evidence it already has.
- An operation outside a stage's command table asks for consent instead of
  ending the cycle, and the answer can be remembered.
- A quota stop hands the same worktree to the fallback executor.
- The runtime prepares the worktrees and clones it creates, including files such
  as `.env` that Git ignores.

### Upgrading

- Update the installed skills and the runtime together. An older runtime rejects
  the configuration keys added here.
- Declare `code_cycle.allowed_commands.test` or `allowed_commands.verify`.
  Without them no verification command is authorized in advance.
- On Linux and WSL2 install `bubblewrap` and `socat`; Claude stages that verify
  or publish need them for Claude Code's sandbox.
- A GitHub work item needs one `## Acceptance criteria` section with a flat list
  before implementation starts (#290).
- The telemetry database is migrated in place to schema 29. Back it up first if
  you may need to return to 0.6.1.

### Added

- **Worktree and clone setup (#589).** `code_cycle.worktree.setup` declares
  ordered `copy` and `run` steps that the runtime applies once to every worktree
  or clone it creates, before the agent starts. A copy never overwrites a file,
  and a copied file that reaches a commit stops the push. A local file reaches
  review clones only with `review_clone_local_files: true` on the base branch or
  consent for the exact list. Commands need consent and run outside the stage
  sandbox. Without configuration, a missing Compose `env_file` with a tracked
  template produces one question. An executor's own deny rule still applies: if
  it hides the file, the stage names the rule. See `docs/configuration.md`.
- **Execution profiles and plans (#327, #328, #329, #330).**
  `--execution-profile prototype|standard|full|hotfix|custom`, `--objective` and
  `--stage` select how deep a cycle goes, and `--dry-run [--json]` prints the
  plan without running anything. An override never removes an obligation.
  Supervised Orca cycles share the same plan.
- **Verification plans (#290).** Required checks are frozen with their identity,
  linked to the acceptance criteria and recorded per commit. A failed, missing or
  stale required check cannot end as ready to merge.
- **Command consent (#406, #439, #456, #457, #458).** An operation outside the
  stage's table asks for this cycle, this repository, every repository or deny,
  and shows the risk. Git, `gh` and Compose exceptions, pattern grants, sensitive
  operations such as force-push or credential reads, and configurations that
  defeat the stage hook have their own narrower scopes. `consent_control.py`
  lists and revokes answers. See `docs/host-permissions.md`.
- **Sandbox grants beyond Docker (#289, #509).** Local sockets, writable paths
  and network domains can be granted to a stage, on the executor that needs them.
- **Local resolutions (#504).** `--from resolve --local-only` prepares a verified
  resolution without publishing it, and `--publish-prepared` uploads that exact
  commit, also after a failed upload.
- **Private issues in issue review (#397).** The runtime reads the GitHub work
  item and gives the stage a snapshot, so the stage needs no credential access.
- **Node dependency preparation and project tool choices (#279).** Native stages
  start with a frozen, script-disabled install, and `code_cycle.user_choices`
  names the tools, commands and registries a project authorizes.
- **Base branch conflicts (#305).** A conflicting GitHub change request opens a
  resolution round that merges the verified base, followed by a rereview.
- **Approved comment repair (#298).** `--repair-approval` applies one proposed fix
  to a malformed triage comment.
- **Permission view (#311).** `cycle_journal.py permissions` lists the decisions in
  force for a repository and branch.
- **Production delivery events (#335).** Deployments and incidents can be imported
  into the local telemetry. No DORA metric is calculated.
- **Verification timeouts per project and per check (#377).**
  `code_cycle.allowed_commands.timeout_seconds` sets the command timeout of
  every configured check (default `600`, as before) and
  `allowed_commands.check_timeouts` overrides it for one check. The hook
  requires an explicit Bash `timeout` of at least the resolved value for that
  check, a Claude stage's `BASH_DEFAULT_TIMEOUT_MS` / `BASH_MAX_TIMEOUT_MS`
  follow the longest, and a configuration whose checks cannot fit the stage
  deadline (`--timeout`, default 6 hours) is refused at load naming the check.
  A value that is not a positive integer is refused. A check that hits its
  timeout stays `unverified` (`time_limit`, now with `check_timeout_seconds`),
  never a pass. With no new key nothing changes. A runtime older than this
  change rejects the keys as unknown. See `docs/configuration.md`.
- **Durable recovery checkpoints for writing stages (#503, absorbs #525).**
  An `implement` or `resolve` stage in a Git worktree records the exact staged,
  unstaged and eligible untracked state as Git objects behind a private
  `refs/code-cycle/recovery/<id>` ref, before it edits and again when it is
  interrupted or runs out of quota. A quota stop now hands the same worktree to
  the configured fallback once, in the same stage, from a complete checkpoint,
  including local commits, instead of stopping `dirty_workspace` or
  `workspace_changed`; both executors exhausted ends `BLOCKED` naming both
  reset times. Secret paths, credential content and ignored files are never
  captured (`code_cycle.recovery.secret_paths` adds patterns), a toolkit
  writer lock refuses a second toolkit writer on the same worktree, and
  `scripts/recovery_checkpoints.py` offers `inspect`, `restore`, explicit
  `adopt` (`operator_adopted`), `discard`, lifecycle-based `prune` and
  `unlock`. Recovery approves nothing and skips no check. See
  `docs/recovery-checkpoints.md`.
- **Bounded re-read of review and rereview publications (#446).** A `review`
  or `rereview` publication that is not seen at the first read is re-read after
  1 s, 2 s and 4 s, correlated by the receipt's `attempt_id`, before it is
  called absent. Found: confirmed. Three successful re-reads without it:
  `failed`, retried once by the next dispatch, which reuses a late comment
  instead of posting another. A re-read that fails for a provider error without
  finding it is a `verification_error`: the cycle stops `BLOCKED` with
  `publication_unverified`, never publishes again, and a resume verifies the
  original first. Telemetry schema 29 adds the `failed` and `verification_error`
  outbox states and `cycle_publication_rereads`; an older database is migrated
  in place. See `docs/telemetry.md`.

- **Agent capability parity audit (#450).** `docs/host-permissions.md` states
  the agent capability parity rule as mandatory for new implementations and
  reviews. `docs/capability-parity-audit.md` classifies every toolkit-owned
  restriction as a real limit, a role contract or a toolkit veto. Each veto
  links the issue that converts it to consent and a record, among them the
  child issues #455 to #459 for the vetoes no earlier issue tracked, and names the
  direct Claude and Codex baseline for its parity test. `cc-pr-review` reports
  a change that breaks a review rule the repository states. This release already
  converts the vetoes of #455 to #459.

- **Incomplete required verification ends once (#414).** A required check that
  is denied, cannot run, or exceeds its stage time limit stays `not_verified`
  with its command, cause (`time_limit` for an overrun), limit and evidence.
  The cycle stops once with `HUMAN_INTERVENTION` and one journal-recorded
  question bound to the check, HEAD, cause and conditions; unchanged resumes
  stay stopped without dispatching. `--verification-answer KEY=accept` lets
  the cycle reuse the same-HEAD review and reach the CI gate, ending as the
  new non-successful `VERIFICATION_INCOMPLETE`; `KEY=outside`, offered only when
  a cycle workspace at that HEAD and a runnable command exist, has the runtime
  run the frozen check (#532). A clean head whose CI failed is never approved
  after the budget is spent. Telemetry schema 27.
- **Outside-stage verification is recorded (#582).** After a
  `--verification-answer KEY=outside` run, the stored execution plan keeps the
  result with cause `outside_execution` and its SHA, and the final report lists
  it in `outside_verification` with the check, command, SHA, result and exit
  code. A later resume keeps the record. A stage report cannot claim that
  cause.
- **Publication audit (#261).** After every publishing stage, whatever it
  reported, `run_cycle.py` compares the cycle branch, the default branch and
  the protected branches on `origin`, and the cycle's change requests, with
  their state before the stage. A merged or closed change request, a
  non-fast-forward move or deletion of the cycle branch, or any move or
  deletion of the default or a protected branch stops the cycle with
  `publication_violation` and the before/after evidence; an unreadable state
  stops it with `publication_unverified`. Code hosts other than GitHub have
  their refs audited and the rest reported `unverified`. Telemetry schema 24.
- **Manual rereview (#346).** `manual_rereview.py record` attaches a rereview
  that ran outside the runtime to its pull request with a schema-2 receipt
  marked `provenance: manual`, the authenticated operator, the confirmed head
  and the checks the operator declared. `run_cycle.py --from rereview` closes
  the cycle on it under either CI policy only when it is clean, confirmed for
  the current head and still the latest receipt, and only after the required
  checks of that head pass; otherwise it stops with
  `manual_rereview_rejected` and the missing step. Telemetry schema 22 records
  `review_provenance: manual`.
- `code_cycle.allowed_commands.verify`: a list of exact verification prefixes a
  stage may extend with arguments. Interpreters, shells, inline code and
  wildcards are refused. A runtime older than this release rejects the key.
- `cc-host-permissions` and `host_permissions.py`: explain stage permissions,
  and plan, apply, validate and revert an opt-in global set for interactive
  Claude and Codex sessions that only reads and denies force-pushes, merges and
  ref deletions. It leaves out `git diff`, `log`, `show` and `grep`, whose
  options can write files or run programs past a prefix rule. Entries are recorded or marked, backed up, reverted without
  touching later edits, and reported as a conflict when edited by hand.
- The `docker_host` grant has a Claude scope on Linux that permits
  `docker compose up|down|ps|logs|build`; `compose run` and every other Docker
  command ask for their own consent. `docker.host_socket_access: true`
  pre-authorizes both scopes.

### Changed

- **A consent holds in every stage role (#500).** An allow or a deny, exact or
  by pattern, applies in `implement`, `resolve`, `review`, `rereview` and
  `verify`, whichever role was asked, so the same declared check is no longer
  asked up to three times per cycle. Matching ignores the role; entries stored
  with any role keep matching, resume grants apply in the first role that runs,
  and revoking one removes every stored copy of the decision. When decisions of
  different roles disagree about one operation, the narrower source wins (this
  run, this cycle, then the repository), a denial wins a tie whatever the order
  of the entries, and a later answer replaces an opposite one, run-only ones
  included, with an audit record. The question says the answer holds in every role. A global (`forever`) grant still never reaches
  `review` or `rereview`, and the Git, `gh`, publication, credential and shell
  guards still run on every command.
- CI: a documentation-only pull request no longer queues for a Windows runner.
  A hosted `classify` job decides first; on the fast path with no mapped test
  the Windows shards and `PowerShell installer` are skipped (a skipped job
  satisfies the required check), and an unset classification still runs them in
  full (#495).

- **Non-code changes finish the required checks fast (#236).** `Validate
  package` classifies a change with `scripts/fast_path.py`. A pull request or
  push that touches only `.code-cycle.yml`, root Markdown other than the README,
  `docs/` or `.github/ISSUE_TEMPLATE/` runs the privacy and metadata-sidecar
  scan (`validate-package.py --scan-only`) and the tests mapped to the changed
  files, and both required checks and the four Windows shards still report
  success. Anything else, a manifest or `CHANGELOG.md` release heading, either
  workflow, the classifier, an error or an empty diff runs the full validation.
  See `CONTRIBUTING.md`.
- **Native stages no longer keep their executor's full `gh` and `git` access on
  a GitHub cycle (#142).** Each Claude stage receives only its closed command
  table and a `PreToolUse` hook that validates every Bash command and its
  arguments. Force-pushes, pushes to the base branch, `gh api` beyond the
  documented calls, chaining and substitutions are outside the table and need
  consent. Reviewers cannot push or write to GitHub beyond their comment. Codex stages
  run with `--ignore-rules`, so they no longer inherit
  `~/.codex/rules/default.rules`, including its `forbidden` rules. Other code
  hosts, issue providers and Orca workers keep the earlier behaviour, and each
  dispatch reports whether the protection was active.
- **Verification needs configuration.** Without `allowed_commands.test` or
  `allowed_commands.verify`, no test or verification command is authorized in
  advance: a stage that needs one asks for consent for the exact command.
- Reviewers on Codex and Claude verify only inside a disposable clone whose
  sandbox writes only to the clone and the dispatch's `TMPDIR`; when that
  cannot be shown for the Codex clone, the runtime asks for a reduced-guarantee
  consent (#458).
  **New requirement on Linux and WSL2:** a Claude review that may verify needs
  `bubblewrap` and `socat` for Claude Code's sandbox; without them it stops as
  an environment restriction naming both packages.
- A Claude dispatch whose configuration could override the stage hook
  (`disableAllHooks` or an enabled `tool.check` mod) asks for a separate
  reduced-guarantee consent (#458). Managed hooks only stays a real limit and
  stops `BLOCKED` naming the cause.
- **Limitation:** the table governs the cycle's Bash commands and file edits,
  not the MCP, plugin or other non-Bash tools the user's configuration
  pre-approves. The cycle names them once in the stage report and keeps
  running. It flags those whose names suggest they run code or write files,
  and every server-wide approval (`mcp__<server>`, `mcp__<server>__*`),
  since they are worth a thought for unattended runs. Flagged tools are listed
  first, and a list too long for the notice ends in `and N more`. The table is
  not a sandbox against hostile code.
- `cc-pr-review` runs `git merge-base` on its own instead of inside a command
  substitution, and skips `git fetch origin` in a clone without remotes;
  `cc-resolve-comments` documents the three `gh api graphql` review-thread calls.

- Native Codex and Claude stages, including implementation and resolution, now
  receive an isolated writable `TMPDIR` for the dispatch lifetime. Temporary
  helper names are fixed (`pr-comment.md`, `report.md`, `<check>.log`). Permission
  rules using the v0.6.1 prefix `<parent>/code-cycle-review-tmp-*` must migrate to
  `<parent>/code-cycle-tmp-*`. Orca worker temporary paths are unchanged.
- Skills state their own already authorized actions and retain explicit user
  decisions for scope, persistent artifacts, publication, dependencies, public
  contracts, data, security, and host Docker access. Shared conventions grant no
  additional capabilities to read-only stages.

### Security

- Commands of native stages can no longer read the SSH, AWS, Codex and Claude
  credential stores, and only publishing stages can read the `gh` store.
  `code_cycle.user_choices.credential_reads` declares an exception (#294).
- Changes to CI, secrets and agent or toolkit configuration always get a security
  audit. A project rule can widen that minimum but not remove it (#259).

### Known issues

- A stage can end `BLOCKED` on a suite that takes 20 to 40 minutes, because it
  does not follow the configured verification timeout (#626).
- An accepted `not_verified` answer can be discarded when a new review words the
  cause differently, and the resume may review the same commit again (#622, #535).
- A permission granted for one executor does not apply when the fallback runs the
  other one (#536).

### Fixed

- **Fewer cycles stopped after the work is done.** Finished stages, clean reviews
  and published resolutions are recovered after a refused optional read, a
  malformed report field or an interrupted publication (#364, #412, #433, #438,
  #464, #469, #477, #486, #510, #523, #534, #550, #568, #577, #586, #668, #677).
- **Consent answers and verification evidence survive a resume.** Grants are
  applied before dispatch, every refused check is asked for in one stop, and
  frozen checks move to the fallback executor (#393, #480, #483, #491, #522, #528,
  #543, #575, #591, #664).
- **Quota exhaustion is remembered** across `--continue` and routes the resumed
  stage to the available executor (#389).
- The CI gate works on plans without the branch-protection API, and the effective
  CI policy reaches every reviewer and resume (#470, #506).
- Status feeds show only the selected repository's cycles, and each review run has
  a unique identifier (#282, #415).
- **Interrupted reviews no longer restart finding IDs at `REV-001` (#565).**
  On GitHub the runtime now publishes a dispatched review itself, after the
  dispatch completes and its result is validated against the current head, so a
  permission stop, quota stop or interruption leaves no completed review
  comment. The runtime assigns each finding a persistent internal identity and
  its visible `REV-xxx` ID: a later review keeps the ID of a finding it
  matches, a new finding takes the next unused ID, and a finding a later
  review omits stays open until a rereview closes it with a reason. Earlier
  comment histories in which independent reviews reused an ID are reconciled
  on read, idempotently, so `--from resolve` proceeds; a real ambiguity still
  stops. `--from review` reuses a completed runtime review of the unchanged
  head.
- A declared Docker Compose check whose configuration cannot be resolved (a
  Compose file missing from the checkout, or an ignored `env_file` such as
  `.env` missing from a clean clone or worktree) is no longer refused as "outside
  the table; needs exact operation consent". That message hid the cause and
  recorded a question under a `refused_<hash>` id that could never be answered or
  stored, so every retry was refused again and the stage ended
  `not_reconciled`. The refusal now names the `docker compose config` error with
  the clone path and secrets redacted, the hook tells the stage to record the
  check `not_verified` and not retry variants, no pending question is created,
  and the denial is classified `unverifiable_check`, which does not stop the
  stage. A resolvable command keeps the #398 consent flow unchanged (#493).

- **A reroute stops on a publication only when the cycle's own account made it
  (#268).** Reconciliation compares the pull requests, comments and reviews
  that the authenticated code-host account created or edited, by identity and
  content. Another account's comment or newly opened pull request, a reaction,
  or a changed timestamp no longer blocks the single fallback. Edits to any
  existing in-scope pull request stop conservatively because its author does
  not identify the editor. An unreadable account is unavailable evidence.
- The environment recovery guidance explains that a Codex stage cannot run a
  nested `codex sandbox` or `codex exec`. Codex hides its app-server socket
  directory `/tmp/codex-daemon-<uid>` from the commands it runs, so the stage
  reports this once as `sandbox_filesystem_access` instead of retrying
  variants. No grant is enabled for it.

## [0.6.1] - 2026-10-16

v0.6.0 was never published as a GitHub release: the release workflow failed
on the self-hosted runner. This release includes everything listed under
0.6.0 below.

### Fixed

- `run_cycle.py` run from a linked worktree without its own `.code-cycle.yml`
  now falls back to the main worktree root's file instead of silently using the
  built-in defaults, so `code_cycle.profiles` and `review.trusted_authors`
  apply. Each run states which configuration file it used, or that it found
  none. A file in the worktree still wins; `--config` and `--no-config` are
  unchanged.

- The release workflow publishes through the GitHub REST API instead of the
  GitHub CLI, which the self-hosted runner does not have. Every release attempt
  since v0.6.0 had failed with `gh: command not found`.

### Changed

- CI: the Windows test suite runs in four time-balanced shards on separate
  runners, aggregated under the required `PowerShell installer` check. Time to
  a result dropped from 21m35s to a 7m00s median over three runs, with the same
  1462 tests and 68 skips (#241).
- CI: `Validate package` runs once per pull-request push and cancels stale runs
  (#254).

### Added

- `cycle_status.py --line --cursor-file <path>` resumes status monitoring with
  an atomic revision cursor. `run_cycle.py --detach` seeds and prints a cursor
  file so repeated checks do not miss updates when timestamps tie.

- Sensitive sandbox grants with explicit, informed consent (`scripts/grants.py`).
  When a stage reports that the sandbox blocks a registered resource, starting
  with the host Docker daemon (`docker_host`), the runtime asks whether to allow
  it for this cycle, allow it persistently for the repository, or deny it. The
  question states what the grant really opens: on Linux Codex that is every
  local Unix socket, not only Docker's. A one-cycle answer lives only in the
  running process; a persistent one is stored per user outside the checkout and
  is asked again when the scope changes; a denial reruns the stage without the
  grant. A run nobody watches never widens a sandbox without an answer given
  in advance: it stops with `permission_required`, answered with
  `--grant docker_host=cycle|persistent|deny`.
  `code_cycle.docker.host_socket_access: true` authorizes Docker in advance; the
  default is `false`. Telemetry schema 20.

## [0.6.0] - 2026-10-14

### Fixed

- Codex writing publish dispatches no longer leave empty files such as
  `commondir`, `MERGE_HEAD`, or `logs/refs/bisect` in `.git` (#229). Codex's
  Linux sandbox created every missing rule destination as a mount point, so the
  profile now keeps the common Git directory read-only, grants writes only to
  `objects`, `refs`, `logs`, and the worktree's private directory, and names
  only paths that already exist. A stage routes away from Codex before dispatch
  when `extensions.worktreeConfig` lacks the worktree's `config.worktree` or its
  lock, when `core.hooksPath` resolves inside a writable Git directory, or when
  it would publish from the main worktree. Packed-ref deletion, `pack-refs`,
  and garbage collection no longer work inside the sandbox, and automatic
  maintenance is turned off there. A stopped dispatch's process group now gets
  `SIGTERM` and a bounded grace period before `SIGKILL`.

### Added

- An opt-in `parallel` CI policy overlaps the review with the code host's
  checks and gates approval by SHA (#228). `strict`, the default, keeps the
  serial flow unchanged. Set it with `code_cycle.ci.policy`, `--ci-policy` for
  one `run_cycle.py` run, or `ci_policy=` for one orchestrator invocation;
  `ci.timeout` / `--ci-timeout` bound the wait (default 900 seconds). Under
  `parallel` the implementation reads its checks once and returns, the review
  starts at once, `CHANGES_REQUESTED` goes to resolution at once, and a clean
  review reports the new non-approval status `REVIEW_PASSED_AWAITING_CI`, whose
  schema-2 receipt in the PR comment is the record of that state. Approval then
  needs a CI pass of the reviewed SHA from the runtime's one deterministic wait,
  `scripts/ci_gate.py`, which both orchestrators run too: required checks come
  from branch protection and rulesets (or every reported check when none is
  declared), only `success` passes, a missing, skipped, neutral, failed,
  unreadable or moved-head result never approves, a failure goes to one
  resolution told the SHA and count, a moved head gets one fresh rereview, and a
  timeout stops as `BLOCKED` keeping the clean review, which `--from rereview`
  reuses without another review. Telemetry schema 19 records the review's
  `reviewed_head_sha`, a `ci` row per gate read or wait with its SHA, and the
  cycle's `ci_policy`, CI wait time, polls and redundant reviews. GitHub only;
  another code host keeps `strict`. The resolution keeps its own wait under both
  policies until #182.

### Changed

- The review history of a change request is kept locally (#223). Schema 18
  adds `cycle_history_*` and `cycle_publications` tables to the telemetry
  database, holding only identifiers and closed tokens (comment, run, finding
  and attempt IDs, severities, statuses, dispositions, SHAs). On a GitHub code
  host a `--from` resume makes one GraphQL freshness check and uses the stored
  history when it matches the sync watermark; otherwise it reads only the
  comments edited since (`?since=`), and rebuilds from every comment after a
  deletion, a trusted-author change, or with no usable store. A failed check
  stops as `BLOCKED`. After each `review`, `resolve` and `rereview`, the history
  is reconciled and the stage's schema-2 receipt confirms its publication; an
  unobserved one is a stage warning, and the next dispatch of that stage is told
  to reuse a comment carrying the earlier attempt ID instead of posting again.
  A per-machine writer lock stops a second cycle on the same change request;
  a lock whose process is gone (checked on POSIX and Windows alike) is taken
  over at once. The verdict retry of a recovered review expects no publication
  of its own. A receipt from an attempt this machine never dispatched stops the cycle
  as `BLOCKED` after reconciling. The change request remains the durable record.
- A `--from` resume keeps the claimed-fix history (#179). Before its first
  stage, `run_cycle.py` rebuilds the claim and survival history from the
  change request's `code_cycle.review.trusted_authors` comments through
  `review_contract.comment_run_history`, so a finding that already survived a
  claimed fix is contested on the next resolution, a second survival across
  runs stops with `HUMAN_INTERVENTION`, and the max-effort escalation follows
  the seeded history. An unreadable history never reads as empty: an empty
  `trusted_authors` stops with `HUMAN_INTERVENTION`; a failed comment fetch, a
  comment without author metadata, or a trusted contract comment that cannot be
  parsed or whose run lines cannot be placed stops with `BLOCKED`, before any
  dispatch, as `stage_not_completed`. No contract comment is an empty history,
  and a trusted legacy comment with finding headers but no run line is skipped.
- Missing structured stage results can recover as pending verification from
  schema-2, attempt-attributed trusted PR comments. Schema 16 stores recovery
  references separately from failed dispatch attempts. Comment-only fixes
  proceed to rereview; recovered reviews retry once for a structured verdict.
  Recovery never infers approval.

- Dispatch attempts use schema 15 with `start_state` and cause-specific
  `error_code` values. `operating_quota` becomes `quota`,
  `operating_availability` becomes `unavailable`, and legacy `dispatch_failed`,
  `executor_error`, and `unknown` become `executor_error` in the attempt
  projection. Historical update logs retain their original tokens. Stop
  reports show bounded, redacted executor diagnostics outside telemetry.

- The Linux validation job and the release job run on the self-hosted runner
  (`self-hosted, Linux, X64`). The validation job skips pull requests from
  forks, so untrusted code never reaches that runner. The PowerShell installer
  job stays on `windows-latest`.

## [0.5.0] - 2026-09-30

### Added

- `run_cycle.py --detach` starts the cycle in its own session and returns at
  once with its process ID, a log path beside the status files, and the
  `cycle_status.py --follow` command. Every check that can refuse the run
  happens first. An agent host that limits a task's time, such as Claude
  Code's 30-minute default for background commands, can no longer stop a
  cycle, and `cc-orchestrator` now tells agents to launch the runtime this way.
- `run_cycle.py --continue --cwd <checkout>` continues an interrupted
  implementation from its partial work, including a change request it already
  opened, instead of starting again. It refuses a checkout that is clean on
  its default branch, skips the issue review, and marks the cycle row
  `continued`.
- A stop that needs a person's decision now leads with one summary line and
  asks its questions one at a time, each with two to four options (the
  recommended one first) and a free-text answer, instead of printing every
  finding, piece of evidence, and proposed edit at once. The shared *Asking the
  user* section in every cycle skill and `cc-provider-bootstrap` states the
  rule; stages return an optional `questions` list, which the issue review
  already accepts. `run_cycle.py` prints only the first question and saves the
  rest, with the findings and evidence, to an owner-only decisions record beside
  the telemetry database.

### Fixed

- A cycle stopped by SIGTERM, SIGHUP, or Ctrl-C now stops the executor it
  started, records the running stage with the dispatch outcome `interrupted`,
  closes the cycle with the stop reason `interrupted`, and marks its status
  file finished. It used to exit on the spot with no row, a status file that
  still said the stage was running, and an agent left editing the checkout.
  Telemetry schema 12 adds `interrupted` and `continued`.

## [0.4.0] - 2026-09-29

### Added

- `cc-issue-review`, a read-only readiness pass before implementation. It
  compares the work item and its linked work with the current repository,
  evaluates only the relevant dimensions, and returns `READY`,
  `NEEDS_REFINEMENT`, or `BLOCKED` with a categorical confidence, evidence-backed
  `IR-NNN` findings, `IU-NNN` uncertainties, and suggested issue edits. It never
  edits, comments on, or labels the work item, and it does not repeat the
  implementer's diagnosis. `run_cycle.py` runs it before `implement` in the
  default `auto` mode, except for work declared trivial and not
  security-sensitive; only a confirmed `READY` dispatches `implement`. A `READY`
  with low confidence or an unresolved material uncertainty is reviewed once
  more on `senior_reviewer`, then stops as `readiness_unconfirmed`.
  `NEEDS_REFINEMENT` stops as `needs_refinement` and prints the findings.
  A result must name the requested work item in `issue_id`; one about another
  item stops before `implement`.
  `issue_review.mode: off` or `--issue-review off` keeps the original flow, and
  resumed cycles are unchanged. The stage uses the `read_only` workspace policy
  with no publication permission. Telemetry schema 11 adds counts and tokens
  only: the readiness verdict fields, the `escalated` signal, and the cycle's
  `issue_review` decision. The validator checks the skill's tables and example
  against the runtime's result check.
- `cc-orchestrator` and `cc-orca-orchestrator` apply the same issue-review gate
  before implementation, from a shared section the validator keeps identical
  in both. `issue_review=auto|off` overrides `code_cycle.issue_review.mode`;
  `auto` skips only work declared trivial and not security-sensitive. Only a
  `READY` that `issue_review.assess` would confirm starts `cc-implement-issue`;
  an unconfirmed `READY` escalates once to `senior_reviewer`, and
  `NEEDS_REFINEMENT`, `BLOCKED`, or an unreadable result stops before
  implementation with the findings and proposed issue edits shown. The Orca
  orchestrator dispatches the stage as a worker in its own isolated review
  workspace, stops `BLOCKED` when Orca cannot provide one rather than falling
  back to the shared worktree, and checks that workspace is unchanged before
  starting the implementer. Under the fixed `single_agent` and `claude_codex`
  modes, an unconfirmed `READY` stops with `HUMAN_INTERVENTION`, because
  neither mode assigns a distinct `senior_reviewer`.
  `off` keeps the previous flow, and neither orchestrator touches the work item.
- The package validator refuses a skill frontmatter value that strict YAML
  would reject: an unquoted value containing `: ` or ` #`. The skills CLI
  silently skipped such a skill while the validator passed it.

- `docs/workspace-tools.md` documents the optional workspace tools (Serena,
  AgentMemory, Graphify, RTK, context-mode, and Context7): what each is for,
  its fallback, that no installer installs or checks them, how dispatched
  stages see them, a privacy note also linked from `SECURITY.md`, and known
  pitfalls. It is linked from the README, the documentation index, and the
  getting-started requirements. The shared `## Workspace tools and evidence`
  section adds a product-neutral library-documentation capability: current
  documentation for an external dependency is a reference, and the project's
  pinned version and observed behaviour stay authoritative.
- Ten skills now share product-neutral rules for optional workspace tools:
  code and evidence stages use semantic navigation and local output processing
  when available, while the orchestrators apply the host-availability and
  memory-safety rules. The validator checks both shared copies and rejects
  product names in those sections.
- The runtime hands every `review`, `resolve`, and `rereview` stage the complete
  accumulated diff as a file Git wrote itself, outside the workspace, with its
  base, head, line count, and SHA-256 in the prompt; a non-writing Claude stage
  is granted that directory with `--add-dir`. The file is read-only, and a
  stage that changes or removes it stops the cycle before its verdict is read.
  A host hook that compacts `git diff` can no
  longer shorten what a runtime-driven review judges. With no resolvable base,
  no file is written and the prompt says so. Eight skills share a
  `### Complete evidence` subsection under `## Workspace tools and evidence`:
  compacted or truncated output is incomplete, diffs are read from a file Git
  wrote or in raw mode, and what cannot be read completely is unverified. The
  validator fails on drift.
- `cc-verify` decides when a change needs a run at the real boundary:
  `boundary_required = deterministic_rule OR verifier_judgement`. The rule
  fires on changed paths classified as api, auth, database, or migrations by
  the same classifier as the `touches_*` signals; the verifier may add CLI,
  subprocess/adapter, provider, and runtime-configuration areas and never
  remove the rule. It lists what counts as boundary evidence per area. The
  evidence record gains `level: boundary` and the result states
  `boundary: required|not_required`. A required run without boundary
  evidence caps the conclusion at `verified_with_reservations`; the driver
  applies the path rule to the observed change as well. Telemetry schema 9
  adds the verdict and cycle flag `boundary_verified`, absent when no run was
  required, and `cc-stats` reports the rate among cycles that required one.
- The resolve → rereview loop detects a finding that survives a claimed fix:
  a resolution publishes its `REV-xxx` ID as `resolved` or `not_applicable`
  and the next review reopens it. `review_contract.claimed_fix_survivals` is
  the single definition. After the first survival the next resolution is told
  to reproduce and re-diagnose the named findings before editing; the second
  survival of one ID stops the cycle with `HUMAN_INTERVENTION` before another
  resolution is dispatched. No model, profile or disposition changes. The
  runtime also applies the skills' no-progress guard (same head, same open
  set). Both orchestrators state the ladder, and the validator checks it.
  Telemetry schema 7 adds the observed signal `repeated_findings` on
  `resolve`/`rereview` rows, its last evaluated value and `stop_reason` on the
  `cycle` row; `cc-stats` reports both. A cycle that never reached the ladder
  leaves `repeated_findings` unknown, not zero.
- `cc-implement-issue` diagnoses a work item before editing. It treats the
  item's stated cause as a hypothesis, searches related work at a basic depth
  always and a widened one on signals, reproduces a defect first, names the
  broken invariant, and ends in one decision. A duplicate, a shared cause
  whose root fix exceeds the item, or a defect it could not reproduce stops as
  `BLOCKED` before any branch exists and comments on the work item; a root
  fix within scope lists the other items it addresses. The PR gains a *Diagnosis* section and the structured result an
  additive `diagnosis` object. The validator checks both.
- `cc-implement-issue` and `cc-resolve-comments` wait for the checks of the
  head they pushed before they report success, bounded by the repository's
  timeout or about 15 minutes. A failure within the stage's scope is fixed
  and pushed again in at most two rounds. A failure outside that scope makes
  a resolution `PARTIALLY_RESOLVED` and an implementation `BLOCKED`. Checks
  still pending at the timeout are named and never reported as passed. Both
  stages test the way CI will when that is cheap, with no reliance on the
  global Git identity or other machine-only state, and report the final
  head's checks, by name and with their SHA, in the summary and in a new
  `checks` result key. The shared section *Checks of the pushed head* is
  validated byte for byte. The runtime records `checks_passed`,
  `checks_failed` and the new `checks_pending` on the verdict row when they
  describe the stage's own head, and `cc-stats` reports CI on stage heads by
  claimed status. Telemetry schema 6.

- `run_cycle.py --from review|resolve|rereview --pr N` resumes an existing
  change request instead of implementing the work item again. The skipped
  stages are not run; the rest keep the full cycle's routing, recording, and
  iteration limit. Before any dispatch the driver refuses a resume without
  `--pr`, and reads the pull request to check that it is open, its head branch
  exists, and `--cwd` is on that branch at the pull request's head commit. A resumed run is a new cycle whose
  rows carry `started_from`, and first-pass approval — in `cc-stats` and in the
  measured routing rate — counts only cycles that started at `implement`.
  Telemetry schema 5.

- One-command installers, `scripts/get.sh` (`curl … | sh`) and
  `scripts/get.ps1` (`irm … | iex`). They download a release (latest by
  default, or `--version main|vX.Y.Z`), run the bundled installer with
  `--force`, and so install or update both the skills and the runtime without
  a clone. Before, `npx skills` was the only clone-free path, and it installs
  no runtime, so `cc-orchestrator` and `cc-stats` found nothing to run. CI
  installs through both scripts.

- A `Release` workflow publishes the GitHub release automatically. After
  `Validate package` passes on `main`, it reads the version from the plugin
  manifests (which must agree). If that version has no tag, it tags the
  validated commit and publishes a release with the version's `CHANGELOG.md`
  section as notes. It refuses to release when that section is missing, and
  does nothing when the tag already exists.
- `cc-profile-config`, a supporting skill backed by the runtime component
  `profile_config.py`. It shows a repository's effective routing profiles
  (configured or default, roles, relative cost, read-only guarantee, executor
  availability), offers balanced cross-vendor, default, and single-vendor
  presets or custom targets, validates them against Codex's local models cache,
  and writes only the `code_cycle.profiles` block of `.code-cycle.yml` after
  confirmation, preserving every other key and comment. The balanced presets
  never let the implementing vendor review, fallbacks included.
  `cycle_status.py --profiles` prints the same table without an agent (#73).

### Changed

- Review and rereview verdict rows now record finding counts from each skill's
  documented result shape. Rows written before this change have no finding
  counts; their missing values are unknown, not zero.

- A global Codex installation writes the skills to `~/.agents/skills/` only.
  Earlier versions also copied them to `~/.codex/skills/`, and current Codex
  reads both, so every `cc-*` skill appeared twice. Existing users should
  remove `~/.codex/skills/cc-*`, or rerun the installer with `--force` (the
  one-command `get.sh` and `get.ps1` always pass it), which removes this
  toolkit's own copies there and leaves every other skill and any link alone.
  Without `--force` the installer names the duplicates and removes nothing.
- The installers no longer tell you to add the runtime to `PYTHONPATH` as if it
  were required. `run_cycle.py` and `cc-stats` run by path and don't need it.
  The documentation marks it as optional, for code that imports the runtime's
  modules.
- `cc-provider-bootstrap` now proposes `review.trusted_authors` when it is
  absent, set to the login the code-host tooling is authenticated as (the
  identity the cycle's stages publish with). Before, no skill proposed it, so
  a first cycle could open and review a PR and then stop with `BLOCKED` at the
  first round that recovered findings. The value is written only on
  confirmation, a login is never guessed, and an existing list is never
  changed. The README quick start no longer implies the key is set up without
  asking. (#67)

## [0.3.0] - 2026-09-24

### Added

- Publication policy per stage. The role contract declares what each stage
  may publish: `implement` may comment, create the change request, and push its
  branch; `resolve` may comment and push; `review` and `rereview` may only
  comment. `--local-only` removes publication. Every stage's prompt states its
  allowed operations and the prohibitions that apply to every stage (no merge,
  force push, ref deletion, base-branch change, unrequested closing, or
  publication for another stage). The boundary is behavioural: agents keep
  their normal `gh`, `git`, and GitHub network access.
- A publication readiness check before each publishing dispatch (`gh auth
  status`, repository permission, `git push --dry-run`). A failure is recorded
  as `missing_capability=publication_access` before any model starts. Publishing
  Codex stages use a permission profile with GitHub and Bitbucket network
  access and need Codex CLI 0.138.0 or newer. Publishing Claude stages receive
  `gh` and `git`. Adapters without a publication contract, including Orca, fail
  closed.
- A privacy-safe `cc-stats` report for local telemetry, with repository-scoped
  stage, role, activity, outcome, routing, and verification summaries in Markdown
  or JSON. Dispatch attempts count once per stage, while verdict, shadow, and
  cycle rows contribute only to their respective metrics; rows recorded before
  schema 3 count as stages only when they carry dispatch evidence (`outcome`,
  `executor` or `profile`). All-time reports leave the previous-period
  comparison unset. The Markdown report renders roles, verdicts, findings,
  dispatch blockages and the Jev comparison as tables with exact counts beside
  proportional bars. The report names the repository, says at the top when no
  telemetry exists or the period is empty, and states model drift as how many
  dispatches that reported their model ran a different one. The skill
  description now matches natural requests for toolkit stats in any language
  and tells the agent to reply with the report verbatim rather than paraphrase
  it, to look for the runtime only in the project, user, or toolkit-checkout
  locations, and to run it for the current repository with an explicit `--cwd`.
  Daily activity is a one-line sparkline (weekly beyond 45 days) with the
  busiest day and active-day count. (#42)
- Jev as an opt-in shadow profile selector (`code_cycle.routing.jev.mode:
  shadow`, default `disabled`). `implement` and `resolve` stages ask Jev to
  choose between `cheap_coder` and `deep_coder` from allowlisted scalar
  pre-routing signals only, and a new `shadow` telemetry row (schema 4)
  records the rules' profile, the suggestion, agreement, confidence,
  probabilities and models when reported, correlated by `cycle_id` and
  `stage_seq`. The suggestion never selects a profile, target or dispatch.
  Failures are closed categories and never stop the cycle; disabled mode
  builds no client and makes no request; the key uses `TYPESAFE_API_KEY` with
  `JEV_API_KEY` as a compatibility fallback. `code_cycle.routing` now refuses
  unknown keys. No new dependency. (#39)
- Observed cycle outcomes in telemetry (schema 3), on `verdict` and closing
  `cycle` rows kept apart from the pre-routing `dispatch` rows: first-pass
  approval, whether resolution was needed and its rounds, first and final
  review verdicts, findings by severity, a reported test result, final
  approval, fallbacks and contract violations. Rows of one run share a
  `cycle_id`, `stage_seq` ties a verdict to its dispatch, and
  `Telemetry.cycle_outcome` reassembles a run. An outcome nobody reported is
  absent, never approved, passing or zero; earlier rows stay readable. (#37)
- A minimal profile-selection seam in `scripts/router.py`: `route()` asks a
  `ProfileSelector` for a profile name among the role's `ROLE_CANDIDATES` and
  refuses anything else. The existing rules are the default `rule_selector`,
  with identical decisions for identical inputs; policy, availability,
  fallback, calibration blocking and target resolution stay outside the
  selector. No configuration change. (#36)
- Typed pre-routing signals on every stage row (telemetry schema 2): diff
  counts, area flags and fixed per-language counters from
  `scripts/stage_signals.py`, prior findings by severity, failed attempts,
  resolution round, and an optional `--verification` declaration. Each is what
  the router could have known before choosing — an `implement` stage carries
  no change signals — and an unknown signal is omitted, never zero. Estimates
  are named as such and every field is validated by type, bound and name;
  version-1 rows stay readable. (#35)
- A README configuration reference listing every `code_cycle` key the toolkit
  reads, with its consumer and the `executor:provider/model effort` target
  format, and a model-update policy separating configuration changes from
  changes that may need a release. `DEFAULT_PROFILES` are documented as the
  defaults for a new installation, not an allowlist. (#30)
- `run_cycle` refuses an unknown key under `code_cycle` by name, with the
  nearest known key, before anything is dispatched. Keys consumed by skills —
  including `calibration`, read only by paired review — are recognised and
  left uninterpreted. The absence of a `calibration.enabled` flag is documented
  as a decision: a calibration is entered only by the explicit mode. (#29)

- Explicit fixed and measured routing strategies, with a measured first-pass
  rate feeding the informational cycle-cost estimate when enough telemetry is
  available. Cost estimation is best effort and is recorded as unavailable if
  it cannot be calculated; routing remains unaffected. (#27, #28)
- Effective repository profile models are injected into telemetry per repository;
  requested models remain a closed policy set, while resolved observations use
  `matched`, `mismatch_known`, `mismatch_unrecognized` and `unreported` without
  discarding rows or historical model drift.
- Explicit workspace contracts for cycle roles: security and bootstrap are
  strictly read-only, verify and run use a confined disposable workspace, and
  incompatible adapters are excluded before dispatch. The security profile
  retains `claude-opus-5` as a compatibility fallback in the model registry,
  while the read-only router will not select it.
- Trusted full-history finding recovery: `code_cycle.review.trusted_authors`
  defines a case-insensitive provider-login allow-list, invalid trust anchors
  block only when untrusted contract state could be lost, ordinary discussion
  starts an empty record, malformed/untrusted comments are recorded without
  wedging recovery, and cross-comment ID reuse blocks safely.
- Finding headers carry a disposition token: `#### [REV-004] · medium · resolved · valid · blocks:yes — Short title`.
  It records what the first resolver made of the finding, independently of what
  happened to the code.
- A review run line opens every published review, identifying the run, profile,
  requested and resolved model, effort, and schema version.
- A triage run line records the commit every finding was judged against, so a
  frozen triage is verifiable rather than merely asserted.
- `scripts/review_contract.py`, the reference parser for the published record,
  and `scripts/calibration_store.py`, the out-of-repository attribution store for
  an experimental paired review.
- Optional `calibration.profiles` in `.code-cycle.yml`, and `paired_review` in
  `cc-orca-orchestrator`, for dispatching two reviewers over one commit. Off by
  default. Reviewer isolation is a precondition: a pair is dispatched only with a
  worktree each or strictly sequentially, and the isolation mode and observed head
  SHAs are recorded so a contaminated pair can be excluded later.
- `Campaign.set_protocol()`, `select_samples()` and `selection_log()`: the
  eligible universe, the exclusions and the selection rule are frozen before any
  sample is drawn, and every candidate's decision is recorded — not only the
  chosen ones — so why a change request entered the sample stays checkable.
  Selection ranks by a campaign-scoped hash of the identity, which cannot follow
  from how interesting a change looks. The protocol refuses to be redefined.
- `Campaign.write_pair_manifest()`: a self-contained record of a finished pair,
  written only after it closes, so an experiment does not depend forever on one
  global store file. It carries the revealed attribution, the resolver, the
  triage mode, and the root-cause groups with `shared_valid` and
  `disposition_agreement` per group.
- `triage_mode` on a triage: `blind_pure` when the resolver only classifies,
  `resolution` when it also implements the fix. Separate populations; their
  acceptance rates are never averaged together.
- `purpose` on a pair: `mechanism_validation` or `calibration`. A pair that
  proves the mechanism works is not automatically a sample for choosing a model,
  and `pairs_supporting()` filters by it so the exclusion does not depend on
  whoever writes the analysis remembering.
- `Campaign.capabilities()` and `pairs_supporting()`: which metrics a given pair
  can support, separately from whether it was collected cleanly. A pair nobody
  triaged feeds coverage and overlap but not acceptance.
- `Campaign.record_triage()`: the resolver's identity and the commit it judged,
  recorded beside the reviewers'. The resolver decides whether each reviewer was
  right, so it belongs in the instrument's record.
- `target_relation` on a pair: whether the reviewers were judging their own
  toolkit or an external project.
- `Campaign.mint_presentation_ids()` and `reveal_presentation()`: opaque
  per-finding identifiers for blind root-cause matching, so neither the labels
  nor the count per reviewer can attribute a finding before the matching closes.
- `docs/instrumentation.md`.
- A deterministic security gate: `security_required = deterministic_rule OR
  reviewer_requests_security`. A rule in `security_review.always_when` of
  `.code-cycle.yml` matches changed paths, filenames and labels, and
  `scripts/security_gate.py` is its reference implementation. A repository that
  declares no rule keeps the defaults, so a missing configuration cannot be the
  case that silently disables the audit.

- `scripts/router.py`: router v1. Executor availability gates the choice before
  any model is considered; production may use a profile's fallback and a
  calibration may not; cost is estimated over the whole cycle because every real
  implementation measured so far needed a correction round. Two escalation rules
  only, both from signals declared before routing. It decides and does not
  dispatch: turning a resolved target into a running worker on an arbitrary host
  is integration work that does not exist yet.
- `code_cycle.profiles` in `.code-cycle.yml`: the single place a role resolves to
  an executor, provider, model and effort.
- `Adapter.completes_work` and `DispatchResult.asynchronous`: a backend that
  starts work and returns a handle to it says so on the class, and the dispatch
  wrapper applies that to every result, so a started Orca worker can never be
  read as a finished stage. `dispatch()` now rebuilds its result with
  `dataclasses.replace`, so a new field cannot be dropped on the way out.
- The repository's configuration reaches routing: `run_cycle.py` loads
  `.code-cycle.yml`, overlays `code_cycle.profiles` through `load_profiles`, and
  passes the resolved profiles to `CycleRecorder`, which routes with them.
  `code_cycle.repository.selector` supplies the repository when `--repo` is
  absent. Until this, every run used the built-in profiles whatever the
  repository declared. An unreadable configuration or an unknown profile name
  stops the run before any dispatch; `--no-config` asks for the defaults.
  Reading configuration needs PyYAML, the runtime's one optional dependency,
  imported only when there is a file to parse. The repository and work item are
  validated during planning through `telemetry.validate_reference`, the store's
  own rule exported rather than copied, so a reference the store would refuse
  never reaches an executor prompt; and `code_cycle`, `code_cycle.repository`
  and `code_cycle.profiles` must be mappings, so valid YAML with the wrong shape
  is refused rather than raising from whichever reader reached it first.
  `load_profiles` refuses a declared profile that is not a mapping and a
  `primary` or `fallback` that is not a target string, naming the profile: one
  used to raise `TypeError` past every handler, and the other was carried into a
  `Profile` as whatever it was.
- Adapters hand over `agent_output`: the reply lifted out of their own CLI's
  envelope — Claude's `result` field, Codex's `agent_message` items — so the
  driver never learns either format. A canary against the real CLIs found the
  block located and then unparseable, because reading the envelope as the reply
  keeps `\n` and `\"` as escapes. Fixtures are live captures, and the fake
  agents now write their CLI's envelope rather than plain text. That text is
  kept whole: the bounded tail in `artifacts` is for a person reading afterwards,
  and bounding what the caller parses deletes the result of any reply that keeps
  talking past its own block.
- A stage's structured result distinguishes readable, present-but-unreadable and
  absent, instead of collapsing all three into `None`, and a status outside the
  store's vocabulary is treated as no status rather than raising on the way in.
- A stopped cycle prints the reason the agent gave in its own structured block,
  from `error`, `summary`, `blocking_reason` or `reason`. It is displayed only:
  never stored, since telemetry holds references and counts, and never acted on,
  since it is the agent's claim rather than a verified fact — a canary claimed
  GitHub was unreachable while `gh` worked from the same sandbox minutes later.
  Control characters are stripped and the text is cut to 500 characters before
  it is printed, and an executor's own `detail` goes through the same cleaning:
  both are untrusted text on its way to a terminal.
- A dispatch that returned is no longer read as a stage that worked: a role whose
  own report is not a completion stops the cycle, with the dispatch row still
  recording `succeeded` and the reported status recorded beside it. The canary
  had Codex exit 0 having changed nothing and the cycle review it.
- A stage is dispatched with the permission its role needs: `implement` and
  `resolve` may write, everything else reads. `codex exec` gets `-s
  workspace-write` or `-s read-only`, Claude gets `--permission-mode acceptEdits`
  when writing. Until this, `codex exec` defaulted to read-only and nothing asked
  otherwise, so a dispatched implementer could never implement. No argument list
  built here asks for `danger-full-access` or a bypass flag. Review profiles use
  Codex, which enforces its read-only sandbox; any configured adapter that cannot
  enforce non-mutation fails closed before it is started.
- `scripts/run_cycle.py`, the production wiring: probe once, label the work,
  then `implement → review → (resolve → rereview)*` with every stage through
  `CycleRecorder.stage()`. It decides nothing — no cost model, no learning — and
  reads each review's verdict from the structured result it asks the executor to
  emit rather than inferring one from an exit code, stopping when that block is
  absent. Until it existed the recorder had no caller outside its tests, so the
  guarantee that a dispatch cannot skip its row applied to nothing.
- `CycleRecorder` takes the probe map and passes it to every dispatch. Without
  it each dispatch probed again on its own, so an availability could change
  between two stages with nothing recording that it had.
- `tests/test_installed_cycle.py` runs the entrypoint from an installed layout
  with fake agent binaries on `PATH` and reads the rows back out of SQLite,
  including the abandoned attempt and the fallback decision after an exhausted
  window.
- Both installers carry the runtime, not the skills alone: `.code-cycle/runtime`
  under the home directory or the project root, one copy per scope rather than
  one per host. `scripts/runtime.manifest` is the single list both read, so they
  cannot drift; the installer writes `.code-cycle/.gitignore` containing `*` when
  none exists, so installed code cannot be committed by accident, and leaves an
  existing one alone; a symlink on any path it writes to is refused rather than
  followed, in both installers; and `--no-runtime` / `-NoRuntime` installs the
  skills alone. Until this existed,
  `cc-orchestrator` told its reader to drive every stage through `CycleRecorder`
  while no installation had one.
- `tests/installed_stage_check.py` runs a full stage against an installed
  runtime with the repository kept off `sys.path`, and asserts the rows it left.
  Every other test imports from `scripts/` — the checkout an installation does
  not have — so none of them could see a runtime that was never installed. The
  suite also refuses a module in `scripts/` that is neither shipped nor declared
  as tooling, and a shipped module whose own imports are not shipped.
- `scripts/cycle.py`: `CycleRecorder` routes, dispatches and records a stage as
  one operation, so no run that goes through it can dispatch without leaving a
  row. It owns the single production reroute — an exhausted window only — and
  records both decisions, including the abandoned attempt: a fallback whose
  first attempt left no trace makes fallbacks look free. Friction a person must
  clear stops where it is instead, unrerouted and with availability untouched,
  so nothing spends another provider's window on a waiting login screen.
  `router` and `executors` stay unaware of the store, asserted by test.
- `router` routes `resolve` and `rereview`, which the cycle uses and which the
  role table had never covered.
- `scripts/telemetry.py`: one row per stage in a SQLite database outside every
  repository. `first_pass_rate()` measures per repository what the router
  currently assumes, reporting unknown below ten observations rather than
  hardening a handful of runs into a routing constant; `dispatch_failures()`
  counts blocked dispatches by capability; `model_drift()` lists executors that
  ran something other than what was requested. The no-prose, no-credentials
  boundary is enforced by one typed table covering every field, columns
  included: counts are integers, amounts numbers, flags booleans, tokens a
  closed vocabulary, identifiers bounded references matching a selector grammar,
  and containers are refused outright. Model names are checked against the
  models the toolkit knows — built under either import shape, and raising rather
  than passing values through when it cannot be built — and published credential
  prefixes are rejected in any reference; no grammar can separate a model name from a credential, so the
  closed set is the guarantee and the residual is documented rather than
  claimed away.
- `scripts/executors.py`: generic executor dispatch. `probe()` reports what each
  executor could be shown to be and on what evidence, `dispatch()` runs a
  resolved target non-interactively through Codex, Claude or Orca. Only Orca can
  prove readiness; the native adapters stop at `authenticated`, because
  remaining quota is not observable without spending it. Dispatching from that
  state requires the `attempt` readiness policy and is recorded as such. A
  calibration dispatch refuses it. Interactive friction and exhausted windows
  return `BLOCKED` naming the missing capability rather than being retried or
  answered blind. Friction is classified from a failed exit, never from a
  successful run's own output. A dispatch that reports a different model than
  the one requested is a `contract_violation` rather than a success.
- Claude's resolved model is read from the single key of `modelUsage`, which is
  where it actually appears; there is no `model` field, so it had been lost on
  every Claude dispatch and the contract check never fired. Codex reports no
  model at all, which stays `None`.
- Codex refusing to run outside a trusted git directory is `BLOCKED` with
  `trusted_directory` rather than a plain failure, so the missing capability is
  named instead of guessed at.
- The Orca adapter checks the process exit status alongside the JSON body, in
  both dispatch and probe. The CLI exits `0` only for `ready`, so a failed
  launch that still returns a valid-looking receipt is a failure, and its stage
  and residual resources are kept for recovery.
- `OrcaDispatchContext`: the coordinator terminal, Run and Task an Orca
  dispatch consumes and never creates, with the Task ID kept separate from the
  prompt every other adapter takes. The Orca agent follows the target's
  provider.
- Orca review dispatches now require an explicit `OrcaReviewWorkspace` whose
  immutable or disposable path does not overlap the implementer's workspace;
  missing, mismatched and contradictory workspace contracts fail closed.
- `DispatchResult.learned_availability`: the evidence a failed dispatch produced
  about its executor, so the orchestrator can re-route once when a window turns
  out to be exhausted — the only moment that is knowable for a native executor.
- `ReadinessPolicy.for_mode()`: production attempts, a calibration demands
  proof, neither depending on a caller remembering to pass a policy.
- `cc-orchestrator` routes and dispatches per stage: probe once, label the work,
  route each role, dispatch the resolved target, validate the result. An
  explicit execution mode still fixes the executors and replaces the routing
  step, and a run says which of the two paths it took.

### Changed

- Restructure the documentation. `README.md` is now a landing page with a
  workflow chooser, a quick start, and a configuration map. New guides in
  `docs/` cover getting started, workflows, skills, the review lifecycle,
  verification, routing, configuration, and telemetry, indexed by
  `docs/README.md`. The existing provider, workspace-policy, and
  instrumentation documents now link into that index. `SECURITY.md` now
  describes the runtime and the opt-in Jev request, which the previous scope
  statement omitted. The release checklist moved to `CONTRIBUTING.md`. The
  configuration reference now documents `CODE_CYCLE_HOME`, `CODEX_HOME`, the
  built-in security-review defaults, and every CLI flag.
- `DEFAULT_PROFILES` now target the `gpt-6` Codex family and Claude Opus 5.5:
  `auxiliary_tool`, `coordinator`, `cheap_coder` and `deep_coder` use
  `gpt-6-luna` (was `gpt-5.6-luna`); `reviewer`, `senior_reviewer` and
  `security` use `gpt-6-sol` (was `gpt-5.6-terra`); the `security` fallback is
  `claude-opus-5-5` (was `claude-opus-5`). Efforts and Claude Sonnet/Haiku
  targets are unchanged. Telemetry's built-in accepted model set follows the
  profiles, so recording one of the old names now needs it declared in
  `.code-cycle.yml` `profiles`.

- `cc-resolve-comments` classifies every finding against one commit and records
  the dispositions before it edits any code, instead of triaging and fixing one
  finding at a time.
- A disposition is assigned once and preserved verbatim afterwards; `cc-rereview`
  republishes it unchanged.
- `ORCHESTRATION_RESULT` mirrors the run identity and `finding_outcomes` when it
  is enabled. `resolved_findings` and `unresolved_findings` are unchanged.
- The package validator checks the documented contract against its parser.
- The validator now catches a Windows `Zone.Identifier` sidecar written with a
  colon, the form that actually reaches WSL trees; the previous check only
  matched a dot and let it through.
- Sensitivity triage in `cc-initial-review`, `cc-rereview` and
  `cc-resolve-comments` evaluates that rule first and adds the model's judgement
  on top. A review may add a security audit and may never remove one the rule
  activated: the coordinator was the cheapest component in the cycle deciding
  whether its most expensive check ran, on a semantic judgement nothing verified.
  Skipping now requires the rule and the reviewer to fail at the same time.

### Fixed

- Tell every stage the routing decision it runs under — profile, requested
  `provider/model` and effort — so the review run line copies the values
  telemetry records instead of the agent inferring them from its own
  configuration. A rerouted attempt is told the fallback's target, and the
  resolved model stays `?` when the executor does not report it. (#56)

- Record `duration_ms` for every dispatch that reached an executor, measured
  with a monotonic clock, and stop counting `tests.passed: false` from a stage
  that never ran its tests as a failure: `tests.ran: false`, or a `BLOCKED`
  result without `ran: true`, now records no test outcome. `cc-implement-issue`
  and `cc-resolve-comments` document the distinction. (#53)

- Move Jev shadow to TypeSafe's official API, preserve `typesafe-ai/jev` as a
  `jev-latest` compatibility alias, record concrete model versions resolved by
  the rolling alias without treating them as drift, and refuse HTTP redirects
  that could forward the bearer key to another host. (#51)
- Correct `cc-stats` weekly sparkline alignment, report period emptiness from
  all telemetry row types, bound long-range sparkline allocation, reject unsafe
  repository selectors, and clarify Markdown versus JSON reply instructions.
- Show in `cc-stats` how cycles ended: a "Cycle outcomes" table counts each
  closed cycle by final status, keeps cycles without a closing record as
  unknown, and reports resolution rounds when measured. Unmeasured model drift
  now names how many dispatches did not report a model, and test verification
  is labelled as counted per cycle. (#52)

- A pair is now identified by change request and commit, not change request
  alone. A second campaign on the same change request at a new commit used to
  collide with the first, so a crashed dispatch left no row at all behind a row
  still marked usable.
- `model_resolved` comes from the executor's dispatch receipt. Workers were
  asked to report their own model and got it wrong in both arms of the first
  campaign, which is the drift the field exists to detect.
- `record_pair()` accepted a pair as usable when only one reviewer had been
  observed, or when the single observation named a run that was never
  dispatched. It now requires the observed set to match the expected review runs
  exactly, and records which run is missing or unexpected. Found by the first
  real paired campaign: both calibration reviewers reported the one-sided case
  independently, and the unattributable-observation case surfaced while verifying
  their reports.

### Compatibility

- Finding headers with four tokens and no disposition stay valid and read as
  not triaged. No open change request needs migrating.

## [0.2.0] - 2026-09-10

### Added

- An optional `cc-orchestrator` adapter contract for alternating Claude and
  Codex: Claude implements and resolves findings while Codex performs initial
  review and rereview through an externally installed `codex-plugin-cc`.
- First-run discovery and preference rules for the optional Claude-to-Codex
  mode, including a non-secret acknowledgement and project configuration.
- A provider contract that separates issue providers (GitHub Issues, Plane, and
  Jira) from code hosts (GitHub and Bitbucket), including explicit provider
  resolution, capability boundaries, native identifiers, and safe work-item
  linking.
- A `cc-provider-bootstrap` skill that fills missing provider configuration,
  validates read-only access at startup, and caches non-secret health metadata
  for later runs.
- Five supporting skills now ship with the toolkit instead of being assumed to
  exist on the host: `cc-pr-review`, `cc-code-review`, `cc-security-review`,
  `cc-verify`, and `cc-run`. Each runs standalone; review and verification
  skills can also run as delegated passes without publishing their own comment.
- A shared *Output language* rule: published text follows an explicit `lang=`
  argument, then the repository's own instructions, then the issue and pull
  request, then English. Machine-readable tokens and enum-like values stay in
  English while free-text structured-result values follow the selected language.
- A shared *Repository conventions* rule: repository instruction files are
  optional and preferred when present, requested workflow artefacts need no
  duplicate confirmation, and unrequested persistent artefacts do.
- `CONTRIBUTING.md`, `SECURITY.md`, and this changelog.

### Changed

- `cc-orchestrator` now resolves `auto`, `single_agent`, or `claude_codex`
  execution before implementation, validates Codex stage results and branch
  immutability, and never changes reviewers silently after a mixed run starts.
- Cycle and review skills now use provider-neutral work-item and change-request
  terminology. GitHub-specific commands are documented as adapter examples,
  not universal requirements.
- Structured results now carry `issue_provider`, `issue_id`, `code_host`,
  `change_request_id`, and `change_request_url`; `issue_number` and `pr_number`
  remain compatibility aliases for existing GitHub-oriented consumers.
- `cc-implement-issue` and both orchestrators now run the provider bootstrap
  before implementation and pass its validated context through the cycle.
- Sensitivity triage no longer requires an `AGENTS.md` with a specific trigger
  list, and matches labels by meaning rather than by an exact taxonomy.
- CI reporting names the checks a repository actually defines instead of a
  fixed set of gate names.
- The three review-cycle skills no longer name a specific orchestration CLI on
  their manual path; they follow whatever worker contract is injected.
- `cc-orca-orchestrator` asks before creating its run-scoped results directory.
- `cc-orchestrator` returns the same result envelope as `cc-orca-orchestrator`.
- The package validator now checks twelve skills, verifies that the deliberately
  duplicated sections have not drifted, rejects known fixed-language output and
  literal-output directives, requires both manifests to agree on version,
  parses `opencode.jsonc` as JSONC, and requires every skill to appear in the
  README.
- CI exercises the Bash installer for real, lints it with shellcheck, tests the
  overwrite and missing-directory paths on both platforms, and checks discovery
  of all skills through the pinned `skills` CLI.

### Fixed

- Hardcoded Spanish sentences that every skill was required to publish verbatim,
  regardless of the target repository's language.
- `cc-resolve-comments` delegated to a `project-code-review` hook that no other
  skill named and that the README never documented.
- The Bash installer scopes its helper variables and rejects a nonexistent
  `--project-dir` with a clear message instead of a shell error.
- CI validated `opencode.jsonc` with a strict JSON parser, which would have
  failed on the first comment added to a file whose extension exists to allow
  them.

## [0.1.0]

- Initial six cycle skills, cross-agent manifests, installers, and validator.
