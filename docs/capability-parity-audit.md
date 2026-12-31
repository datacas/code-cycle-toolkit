# Agent capability parity audit

## Broad dispatch-path handlers (#510)

Inventory of every handler catching `Exception` or `OSError` (including tuple
handlers) in the five dispatch-path files. Sites are identified by module and
qualified function, so line shifts do not invalidate the inventory. Counts
include nested handlers separately. Narrow exception handlers are outside this
inventory. The original issue's count was provisional.

`safe-to-swallow` means an optional hint or an explicit fallback; it never
establishes successful verification. `report-with-cause` means the failure must
retain a diagnostic. `degrade-to-not_verified` means coverage is incomplete;
for the read-only publication guard this stops before dispatch with
`publication_unverified`, under the existing role contract, rather than inventing
a contract breach. This inventory adds no new permission or veto.

| Module and qualified function | Handlers | Classification and reason |
|---|---:|---|
| `executors._native_review_scratch` | 1 | safe-to-swallow: falls back to cwd for scratch placement |
| `executors._run.drain` | 1 | safe-to-swallow: display callbacks cannot interrupt the worker |
| `executors._docker_host_probe` | 2 | safe-to-swallow: optional Docker-context discovery; degrade-to-not_verified: failed functional probe carries cause |
| `executors._publication_preflight` | 1 | report-with-cause: transport or executable unavailable |
| `executors.NativeAdapter.probe` | 1 | report-with-cause: unknown availability with version diagnostic |
| `executors.NativeAdapter.dispatch` | 6 | safe-to-swallow: optional policy display, usage parsing and session metadata; degrade-to-not_verified: optional progress fingerprint; report-with-cause: dependency preparation and launch failures |
| `executors.NativeAdapter.dispatch.observed_start` | 1 | safe-to-swallow: no start evidence leaves lifecycle unknown |
| `executors.NativeAdapter._session_events` | 1 | safe-to-swallow: unreadable session events are not usage evidence |
| `executors.CodexAdapter.unprotectable_git_paths` | 1 | report-with-cause: Git configuration cannot establish the sandbox boundary |
| `executors.CodexAdapter.probe_git_metadata_write.cleanup_markers` | 1 | report-with-cause: cleanup failure propagates as failed probe |
| `executors.CodexAdapter.probe_git_metadata_write` | 2 | report-with-cause: launch error; degrade-to-not_verified: unreadable marker cannot prove writes |
| `executors.CodexAdapter.probe_review_confinement` | 1 | report-with-cause: unverified confinement, no execution through it |
| `executors._inspect_remote_refs` | 1 | report-with-cause: stable credential-safe remote_refs_inspection_failed category; raw unexpected detail intentionally omitted |
| `executors._verified_read_only_refs` | 2 | degrade-to-not_verified: redacted discovery/capture errors stop before dispatch; capture retries once |
| `executors._verified_read_only` | 2 | report-with-cause: fingerprint unavailable, no successful read-only guarantee |
| `executors._compare_read_only` | 1 | report-with-cause: post-stage verification unavailable |
| `executors._remove_read_only_path` | 1 | report-with-cause: rethrows original cleanup error |
| `executors._remove_workspace` | 1 | safe-to-swallow: cleanup retry succeeded; report-with-cause: leftover path reported if retry fails |
| `executors._isolated_review_dispatch` | 4 | report-with-cause: setup and source-check failures; degrade-to-not_verified: an unreadable clone, before or after the worktree setup (#589), is treated as changed, never accepted |
| `executors._run_worktree_setup` | 1 | report-with-cause: a defect in the worktree setup (#589) stops the stage before the agent starts, with its cause |
| `executors.ClaudeAdapter.policy_files` | 2 | safe-to-swallow: Git discovery and optional policy file fallback |
| `executors.ClaudeAdapter.auth_evidence` | 1 | report-with-cause: configuration unreadable, no authentication claim |
| `executors.OrcaAdapter.dispatch` | 3 | report-with-cause: context preparation and dispatch errors |
| `executors.OrcaAdapter.probe` | 1 | report-with-cause: unreadable runtime status |
| `run_cycle.load_config` | 1 | report-with-cause: malformed or unreadable configuration |
| `run_cycle.base_branch_of` | 1 | safe-to-swallow: optional discovery returns no inferred branch |
| `run_cycle.code_host_of` | 1 | safe-to-swallow: optional discovery returns no inferred host |
| `run_cycle.resolve_worktree_dir` | 1 | report-with-cause: unsafe/unresolvable workspace configuration |
| `run_cycle.save_decisions` | 1 | safe-to-swallow: optional decision cache |
| `run_cycle.resolve_delta_base` | 1 | safe-to-swallow: falls back to complete accumulated review |
| `run_cycle.DiffArtifact.changed` | 1 | report-with-cause: missing evidence artifact is reported |
| `run_cycle.write_diff_artifact` | 1 | safe-to-swallow: alternate diff acquisition, never fabricates evidence |
| `run_cycle._git_line` | 1 | safe-to-swallow: optional metadata lookup returns absent; report-with-cause: strict recovery lookup preserves errors |
| `run_cycle._clean_worktree` | 1 | degrade-to-not_verified: unreadable checkout is never assumed clean |
| `run_cycle.synchronize_worktree.git` | 1 | report-with-cause: synchronization Git failure |
| `run_cycle._selection_result` | 1 | report-with-cause: cannot select the authorized linked workspace |
| `run_cycle._is_linked_worktree` | 1 | safe-to-swallow: discovery cannot assert linked state |
| `run_cycle._linked_worktree_metadata` | 1 | safe-to-swallow: discovery cannot assert metadata |
| `run_cycle.select_workspace` | 1 | report-with-cause: rollback and original setup failure |
| `run_cycle.diff_directory` | 1 | safe-to-swallow: optional evidence directory unavailable |
| `run_cycle.validate_local_only_cwd` | 1 | report-with-cause: linked-worktree marker unreadable |
| `run_cycle.check_continuation.call` | 1 | report-with-cause: continuation Git query failure |
| `run_cycle.continued_change_request.call` | 1 | safe-to-swallow: best-effort hint, continuation forbids duplicate PR |
| `run_cycle.check_change_request.call` | 1 | report-with-cause: live PR validation failure |
| `run_cycle.recovery_evidence.call` | 1 | report-with-cause: authoritative recovery evidence unavailable |
| `run_cycle.read_change_request_comments` | 1 | report-with-cause: comments unavailable, no invented findings |
| `run_cycle.probe_change_request` | 1 | report-with-cause: freshness unavailable |
| `run_cycle.GitHubHistoryRemote.publish_review` | 1 | report-with-cause: an unlaunched or timed-out upload is uncertain, so the caller re-reads the change request before any retry |
| `run_cycle._normalize_test_payload` | 2 | degrade-to-not_verified: invalid evidence and failed plan cap cannot establish verification |
| `run_cycle._main_worktree_root` | 1 | safe-to-swallow: optional root discovery returns absent |
| `cycle.CycleRecorder.__init__` | 1 | safe-to-swallow: quota persistence is optional |
| `cycle.CycleRecorder._check_codex_effort` | 1 | safe-to-swallow: unavailable optional model catalog |
| `cycle.CycleRecorder._match_handoff` | 2 | report-with-cause: a failed optional adoption lookup is journaled and treated as no adoption, never a veto (#503); a handoff that cannot be claimed on storage failure blocks the dirty resume |
| `cycle.CycleRecorder._effect_snapshot` | 1 | degrade-to-not_verified: absent snapshot supplies no effect evidence |
| `cycle.CycleRecorder._claim_handoff` | 1 | report-with-cause: storage error propagated |
| `cycle.CycleRecorder._find_blocker` | 2 | safe-to-swallow: optional publication evidence unavailable, no success inferred; report-with-cause: pre-stage ancestry probe failures remain unverified and stop reconciliation |
| `cycle.CycleRecorder._record_quota_exhaustion` | 1 | safe-to-swallow: optional quota persistence |
| `cycle.CycleRecorder._clear_quota` | 1 | safe-to-swallow: optional quota persistence |
| `cycle.CycleRecorder._observe_shadow` | 1 | safe-to-swallow: shadow experiment cannot decide routing |
| `cycle.CycleRecorder._recovery_root` | 1 | safe-to-swallow: no resolvable Git worktree means no checkpoint, never a veto (#503) |
| `cycle.CycleRecorder._acquire_writer` | 1 | report-with-cause: an unwritable writer lock is journaled and the stage still runs (#503) |
| `cycle.CycleRecorder._release_writer` | 1 | report-with-cause: a failed lock release is journaled and never replaces the stage's outcome (#503) |
| `cycle.CycleRecorder._checkpoint` | 1 | report-with-cause: a failed checkpoint is journaled and never stops the stage (#503) |
| `cycle.CycleRecorder._check_checkpoint_handoff` | 1 | degrade-to-not_verified: an unreadable checkpoint cannot prove the worktree, so the automatic fallback stops and the checkpoint is named (#503) |
| `cycle.CycleRecorder._hand_over` | 1 | safe-to-swallow: the local commit count is telemetry only |
| `cycle.CycleRecorder._consume_checkpoints` | 1 | safe-to-swallow: optional lifecycle bookkeeping; consumed or not, nothing is deleted |
| `cycle.CycleRecorder._claim_adoption` | 1 | report-with-cause: storage error or changed worktree propagated before dispatch |
| `cycle.CycleRecorder.close` | 1 | safe-to-swallow: optional retention bookkeeping |
| `cycle_dispatch.StageDispatch._question_evidence` | 1 | safe-to-swallow: optional question diagnostics |
| `cycle_dispatch.StageDispatch.run` | 1 | safe-to-swallow: optional snapshot file, original snapshot preserved in memory |
| `cycle_dispatch.StageDispatch.advance` | 1 | safe-to-swallow: unavailable preparation evidence leaves regular resolution and required verification available |
| `cycle_dispatch.StageDispatch.record_resume_point` | 1 | safe-to-swallow: optional resume point, manual resume remains |
| `native_prerequisites.ensure` | 3 | safe-to-swallow: installed-bundle check falls back to preparation; report-with-cause: unexpected publication errors rethrow; degrade-to-not_verified: preparation errors recorded |
| `native_prerequisites.executable` | 1 | safe-to-swallow: managed-bundle discovery falls back to PATH |
| `native_prerequisites.isolation_probe` | 3 | degrade-to-not_verified: listener/runner errors reported; safe-to-swallow: listener cleanup cannot replace the original failure (#511) |

[← Documentation index](README.md)

Audit of every restriction the toolkit itself adds to a dispatched stage, done
for #450 on 2026-11-06 against `d8d34f5`, and re-read against `2f99512`
after #452 (Docker consent) and #453 (`attempts` normalization). The rule it applies is
[Agent capability parity](host-permissions.md#agent-capability-parity): any
operation the underlying agent can run directly, in the same environment and
with the same credentials, must also run through the toolkit. A risky one may
need a warning and the user's consent first. After that the toolkit adds no
veto of its own.

Each restriction gets one of three outcomes:

- **real limit**: the agent, the operating system, the provider or the
  infrastructure refuses the operation. It is kept and reported, and the
  toolkit looks for an alternative. User consent does not remove it.
- **role contract**: what a stage is for, such as a review that does not edit
  the code it judges, or a boundary the user defined. It is kept, and it is
  written down as a contract, not as a permission.
- **toolkit veto**: the agent could run the operation directly, but the
  toolkit refuses it, stops the stage, or downgrades its check. It becomes
  disclosure, consent when the operation is risky, and a record.

This document classifies the restrictions; it does not change any. The
conversion of each veto is delivered by the issue or change it links. The
vetoes no earlier issue tracked link a child issue of #450, #455 to #459: see
[child issues](#child-issues).

## Ordinary read conversions (#524)

These entries record the #524 decisions. The #561 section below describes
the current behavior for literal inspection.
`tests/test_read_parity.py` runs direct Bash baselines and the actual subprocess
hook with both executor labels; fixture provider output is not native evidence.
The separate Claude/Codex comparison remains required and is recorded as
`not_verified` when the enclosing executor cannot launch a nested native run.

| Converted refusal | Existing rows | Result and retained boundary |
|---|---|---|
| Simple-word inspection boundary (REV-007; owner AC-1 decision 2026-11-26) | PA-18, PA-19, PA-20, PA-22, PA-43 | User-defined authorization boundary (role contract): only simple read words and pipelines between such reads skip consent. Quotes, backslashes, braces, globs, expansions, redirections, inline Python and outside-workspace Git selectors retain the existing operation-consent route. This supersedes the broader automatic behavior in the historical rows below. No shell glob expansion is predicted, so inherited nullglob cannot drop a validated script word and failglob cannot alter execution. `NAME=value` arguments (inherited `SHELLOPTS=keyword`) and path-named pipeline programs also keep consent. Consent requirements are never guards, so a consented compound push stays consentable. Exact consent still works; write and credential guards remain independent. |
| Git diff forms and `git -C <worktree> diff` | PA-18, PA-20, PA-43 | Automatic reads, including outside-workspace selectors; output and credential guards remain |
| Git grep and plain grep with `scripts/*.py` | PA-18, PA-19 | Read globs resolve before path checks; substitutions and executable segments still need consent |
| `merge-base`, upstream `rev-parse`, `git show … \| grep …` | PA-19, PA-20 | Recognized read segments run without consent; write segments do not. Quote-aware boundary agreement keeps quoted/escaped pipes in the original argv and prevents sed execution/write options being checked as another program (REV-002). |
| PR head/check queries and paginated comments API | PA-21 | Read flags and repository-scoped GET; fields, bodies and mutations retain guards |
| SSH transport `printenv` | PA-18 | Only the two named variables; other environment disclosure retains consent |
| Configured unittest variants, native Read in TMPDIR, and Claude writes in writing-stage TMPDIR | PA-18 | Configured roles and dispatch temp evidence; implement/resolve may create arbitrary scratch files only inside their isolated dispatch TMPDIR, excluding Claude's materialized settings, `tasks/` and `bash-edit-diff/` state; read-only roles retain named helpers and check logs |
| Issue snapshot `git -C` and isolated JSON inspection | PA-20, PA-43 | Read selector and validated pure JSON/argv expressions; arbitrary code and credential paths retain consent |
| Executor-layer refusal and recovered accessory reads | PA-36 | Layer and governing settings retained in log and stop reason; completed auxiliary reads create no pending decision |
| Claude first-barrier Git and inline-Python refusals (REV-001) | PA-18, PA-19, PA-20, PA-43 | Documented dispatch-only exception: `Bash(git *)` admits all Git subcommands and `Bash(python3 -I -c:*)` any inline Python, including RTK variants. The immutable hook is the sole toolkit operation filter for these forms; validation errors deny, and executor deny/ask and sandbox limits remain independent. See [the boundary and loss of defence in depth](host-permissions.md#dispatch-only-inspection-exceptions-524) and the broad-pattern/denial regressions. No new restriction is added. |
| Brace expansion in read pipelines (REV-003) | PA-19, PA-22 | Role contract: unquoted brace lists/ranges keep existing shell-operation consent because expansion can introduce sed execution/write scripts or Git output options. Quoted/escaped braces and Git's `@{u}` remain literal reads; all roles and RTK forms have hook regressions. |
| Double-quoted grep backslashes (REV-004) | PA-19, PA-20 | Converted veto: Bash-compatible quote removal preserves regex escapes, allowing ordinary `git show … \| grep -n "a\|b"` pipelines without consent. Direct Bash argv and shared-hook baselines cover the conversion; native parity stays separate. |
| Bash/Python glob-dialect mismatch (REV-005) | PA-19, PA-22 | Role contract: unquoted bracket globs and glob expansion under inherited dotglob, nocaseglob, globstar or non-empty GLOBIGNORE retain existing shell-operation consent. They can introduce options the Python resolver never sees. Globs cannot select the command, Git subcommand/directory selector or sed script; raw and expanded argv are both validated so filesystem order cannot select an operation. Default `*`/`?` file-operand globs stay automatic; consent still uses concrete guards and external isolation. |
| Inline-Python outside-workspace reads (REV-006) | PA-19, PA-20, PA-43 | Role contract: literal `open()` paths and argv use the ordinary read boundary, including resolved symlink targets. Workspace, dispatch TMPDIR, supplied evidence and session tool-results stay automatic; other paths retain operation consent. Credential guards and host deny rules remain independent. |

### Literal reads and probes (#561)

| Converted refusal | Existing rows | Retained boundary |
|---|---|---|
| Ordinary quoting, regex escapes, Git exclude pathspecs and jq filters | PA-18, PA-19, PA-20, PA-21 | Validate parsed literal arguments. Expansions, redirections, inherited shell assignment syntax and standalone jq module directives retain operation consent. |
| Read-only semicolon sequences and pipelines | PA-19, PA-22 | Both parsers must agree on every segment. Each segment passes its role, option, path and credential checks. |
| GitHub Actions run reads and check-run annotations | PA-21 | Repository scope and GET-only annotation flags apply across roles. Resolve retains its current-head and job ownership checks. |
| `gh pr view` URL selector | PA-21 | Role contract: the URL must name a pull request in the configured repository, matching the repository scope of `--repo`. |
| Environment and executable probes | PA-18 | Fixed environment-name allowlist, role tools and trusted system locations for built-in probes. Standalone version commands covered by explicit project configuration keep that authorization. The hook checks these after Claude's dispatch permission match. |

The #561 regressions check the hook and generated Claude permission entries.
A native Claude cycle needs a separate record in [Native parity runs](native-parity-runs.md).

Issue #584 adds direct-hook regressions for the reported implement/review command
shapes (`git grep`, repository `grep -n`, `printenv TMPDIR`,
`git status/log/diff/rev-parse`, and repository-scoped
`gh pr view --json ... --jq`). Claude's writing
roles may write arbitrary files under their per-dispatch `TMPDIR`; read-only
roles keep the named-helper and check-log contract. `test_a_published_stage_after_a_refused_optional_command_is_implemented`
continues to cover a published stage with an auxiliary read refusal.

## Inventory

`stage_permissions` means `scripts/stage_permissions.py`. Function names are
given instead of line numbers so the references stay valid.

| ID | Restriction | Source | Role it serves | Incident | Outcome | Tracked by |
|---|---|---|---|---|---|---|
| PA-01 | Bash commands of a `claude -p` stage must run in the foreground | `stage_permissions.check_bash_tool_input`, rule `foreground_policy` | The stage's structured result is read when the turn ends, so its commands must have finished | #276: a dispatched Claude stage that ran a command in the background returned before it finished | real limit | — |
| PA-02 | `codex sandbox` / `codex exec` cannot start inside a Codex stage | environment recovery policy; host-by-nested-executor table in `docs/routing.md` | Nested verification inside a Codex stage | Isolation audit 2026-10-20; #268 | real limit | — |
| PA-03 | Claude's Bash sandbox needs `bubblewrap` and `socat` on Linux and WSL2, and can fail to start (`Can't find source path`) | `executors.py` sandbox probe and `sandbox_startup_failure` journal entry | Confining verification, registry access and publication | #345, #348 | real limit | — |
| PA-04 | Claude is not eligible for `disposable` roles (`verify`, `run`) | `docs/role-workspace-policy.md`; workspace contract in `scripts/cycle.py` and `scripts/executors.py` | Writes of those roles must stay inside a disposable workspace | Role workspace policy design | real limit | — |
| PA-05 | Code-host refusals: branch protection, rulesets, HTTP 403/404, missing scopes. For the parallel CI gate, a plan-level 403 on required-check endpoints falls back to the exact SHA's check runs; other read failures remain unreadable. | GitHub and Bitbucket | The repository owner's own authorization; exact-SHA checks remain authoritative | #284 upload recovery; #470 CI fallback | real limit | #284, #470 |
| PA-06 | Missing quota or authenticated session of an executor | `executors.py` `missing_capability` `operating_quota`, `authenticated_session` | Dispatching a stage at all | #389 | real limit | — |
| PA-07 | Review and rereview do not commit, push, edit the tree or write to the change request beyond their own comment or review | `GH_TABLE` and `GIT_WRITE` roles in `stage_permissions`; `check_file_edit`; disposable clone in `executors.py` | An independent judgement of an unchanged head | #142 | role contract | — |
| PA-08 | `issue_review` publishes nothing | `GH_TABLE` (no write entry for the role); `docs/role-workspace-policy.md` | A readiness judgement before any work exists | #142, #279 | role contract | — |
| PA-09 | A `read_only` checkout must be unchanged after the stage, or the stage is a `contract_violation` | `executors.py` `read_only_verification` fingerprint | Detects writes the sandbox cannot prevent (MCP servers, hooks) | A scripted MCP server appended to a tracked file under `codex exec -s read-only` | role contract | — |
| PA-10 | The cycle never merges or closes a change request; the publication audit stops on a merge, close, non-fast-forward or protected-ref move | `scripts/publication_audit.py` | The owner merges by hand; cycle integrity | #261, #197, #421 | role contract | — |
| PA-11 | Each stage writes only to the cycle's own change request and work item, and only the artefacts its role owns (implement opens the PR, review posts the review) | `_check_gh` scope checks and `GH_TABLE` roles in `stage_permissions` | Every artefact can be attributed to one stage attempt and receipt | #142 | role contract | — |
| PA-12 | The required controls of an execution plan and the frozen checks of a cycle cannot be removed or demoted by an agent | `scripts/execution_plan.py`, `scripts/verification_plan.py` | Controls chosen by the user or the plan, not by the agent under review | #327, #328, #393 | role contract | — |
| PA-45 | A resume with stored plan revisions but no recoverable frozen checks and results stops with a diagnostic; first starts without matching history create a fresh plan. Verification-only dispatches retain the frozen executor/profile and cannot implement, commit or publish | `scripts/cycle_plan.py`, `scripts/cycle.py`, `scripts/cycle_history.py` | Preserves the user's existing check obligations and attribution; does not restrict direct agent operations | #491 | role contract | — |
| PA-46 | When the native isolation probe cannot create or bind its localhost listener, it reports `not_verified` with the operating-system cause and lets the stage record it instead of crashing | `scripts/native_prerequisites.py` `isolation_probe`; `scripts/executors.py` `native_sandbox_preflight` evidence | The probe cannot establish isolation when the operating system denies socket creation | #508: no-network Codex sandbox denied `AF_INET` socket creation | real limit | #508 |
| PA-47 | A `not_verified` decision offers `outside` only when the runtime can execute the frozen command; consent runs it at the recorded HEAD in a detached cycle workspace and records the actual result and output | `scripts/cycle_plan.py` `verification_decision`, `run_outside_verification` | The runtime records the same check evidence the agent can produce without accepting an unexecuted claim | #532 | role contract | #532 |
| PA-13 | A check without executed evidence is never reported as passed; `verification_unverified` stops once with a question the user can answer with `--verification-answer KEY=accept` | `scripts/verification_plan.py`, `scripts/run_cycle.py` | Evidence integrity | #414, #425 | role contract | — |
| PA-14 | A consent answer holds in every stage role (#500) except for role-bound operations such as declared evidence files (#563). A global (`forever`) grant covers `review` or `rereview` only for declared evidence bound to the repository and actual role. A resume grant is resolved into the selected dispatch policy before the agent starts, and an inapplicable grant is reported with its reason | `scripts/grants.py` (`command_entries`, `load(allow_global=…)`), `stage_permissions.same_operation`, `cycle._permission_context` | Reviewers judge untrusted changes; the first resumed dispatch must receive its authorized operation | #406, #483, #500, #563 | role contract | — |
| PA-15 | Implementation runs in a task-specific linked worktree unless the run says `workspace=current` | `cc-implement-issue` *Implementation workspace*; `scripts/cycle_workspace.py` | Concurrent cycles never share a checkout | Worktree policy design; no single incident | role contract | — |
| PA-16 | A dirty implementer checkout blocks the preparation of a review clone | `executors.py` review clone preparation | A review judges a committed head, not uncommitted edits | #142 | role contract | — |
| PA-17 | A success receipt needs the remote head, the local HEAD and the PR head to be one commit | `scripts/publication.py`, `scripts/reroute.py` `observe_publication` | A publication is claimed only after it is observed | #284 | role contract | — |
| PA-18 | A program outside the stage table, or a read outside the stage workspace, is refused. Review roles may hash only the runtime evidence files explicitly supplied to their dispatch; since #464 the read-only forms of `sed`, `date` and `ps` are in the table (PA-40) | `stage_permissions._check_words`, rule `command_table` | Closed default table with bounded access to runtime-owned evidence | #406: refused `sed`, `cp`, `rm`, `sha256sum`, `pwd` stopped cycles; #483 | toolkit veto | #406 (converted by #409), #439, #441 |
| PA-19 | #439 converts compound shell syntax to interpreter consent; visible segments and substitutions retain concrete guards. A regex needs explicit compound approval; simple-command grants never extend to other segments. #455 adds named PA-19 direct Bash/shared-hook tests for Claude and Codex and the manual procedure in `docs/native-parity-runs.md`. Native comparison recorded on 2026-11-23 with no divergence. Redirects outside `$TMPDIR` retain their concrete guard | `stage_permissions.parse_command`, `protected_reason` | Per-segment analysis and whole-operation consent | #450 (a pipe to `head`, a heredoc), #364, #187 | toolkit veto | #439 absorbs #455; #455 verified natively, #431 |
| PA-43 | Reads outside the stage workspace request exact or validated pattern consent. Literal reads of a stage's own runtime-declared evidence files, current Claude session's tool results and dispatch `$TMPDIR` are allowed within the existing argument guards. Pipes, semicolons and `&&` between allowed literal reads need no consent. The declaration covers the exact evidence files. An exact consent naming a declared `evidence/diff-<random>` file normalizes the random component and is bound to the repository, role, operation and logical file, with cycle, repository and forever scopes. Other dispatch- or session-unique paths (review clone, another dispatch's `$TMPDIR`, undeclared evidence, other session tool results) are offered for this cycle or as a pattern only | `stage_permissions.check`, `stage_permissions.dispatch_unique_path`, `ConsentStore` | Role-scoped disclosure and consent | #439; #486, #563: a persistent answer for an `evidence/diff-<random>` path never matched again | role contract | #439, #486, #563 |
| PA-20 | #456 offers Git table exceptions as exact consent with a risk warning and execution record. Direct role, push and deletion guards remain after global options with explicit arity, including `--attr-source`, `--shallow-file` and older `--super-prefix`, and through supported literal command/builtin, timeout, nice and env runners. Unknown Git option arity stops semantic inspection and is disclosed as an opaque interpreter boundary; exact consent remains possible for newer or user-selected Git. No command position is guessed. Credential/redirect guards remain. Aliases/configuration have the same disclosed boundary. Manual native runs matched the direct baseline on 2026-11-21 (#516); procedure in `docs/native-parity-runs.md` | `stage_permissions._git_global_options`, `_check_git`, `_runner_command_parts`, `guard_consent_reason` | Disclosed exact Git access | #431 | toolkit veto | #431, #456 |
| PA-21 | #456 offers `gh` reads beyond the table and repository as exact consent. Patterns do not cover them; review requires its own consent. Manual native runs matched the direct baseline on 2026-11-21 (#516); procedure in `docs/native-parity-runs.md` | `stage_permissions._check_gh`, `operation` | Disclosed provider reads | #440; implement was refused `gh issue list` on 2026-11-06 | toolkit veto | #440, #456 |
| PA-22 | #456 offers implement/resolve writes outside the cycle as exact consent, naming command and target. Review and issue_review contracts, merging/closing and role-owned artefacts remain. Native proof against a real fixture repository is pending | `_check_gh`, `ConsentBroker` | Attributed outside-cycle writes | #450: child issue creation was refused | toolkit veto | #456 |
| PA-23 | #456 offers executing/writing Git options and program-selecting Git/gh environment prefixes as exact interpreter consent. The question warns that publication guards cannot inspect hidden operations, including force-push and ref deletion through `-c alias.*` or `GIT_CONFIG_*` aliases, and that unknown Git option arity leaves the remaining operation opaque (PA-20). Neither patterns nor an earlier writing-role grant authorize review. Manual native runs matched the direct baseline on 2026-11-21 (#516); procedure in `docs/native-parity-runs.md` | `_check_git`, `guard_consent_reason`, `same_operation`, `grants.refusal_question` | Disclosed execution and file-write risk | #142, #452 | toolkit veto | #456 |
| PA-24 | #456 offers a Compose inspection timeout as cycle-only exact consent without a digest, warning that mounts and privileges were not inspected. A missing file/env_file or other real resolver failure retains its cause and stays unverified. `docker_host` remains separate. Manual native runs matched the direct baseline on 2026-11-21 (#516); procedure in `docs/native-parity-runs.md` | `_resolve_within_budget`, `operation`, `grants.compose_timeout` | Disclosed uninspected Docker host access | #398, #452, #493 | toolkit veto | #398 (converted by #452), #456 |
| PA-25 | Force-push requires a history-rewrite warning and recorded cycle-only exact consent bound to remote, ref and old/new SHAs; a changed binding asks again. Separate cycle-only, role-bound consent authorizes host-side binding inspection before any selected Git runs; its warning discloses configuration execution and endpoint access. Push argument exceptions under PA-20 (other remotes, URLs, tags, other refs and executing options) use the same exact flow, never patterns, with audit coverage limits disclosed (#457) | `stage_permissions._check_push` | Publication integrity | #142 | toolkit veto | #457 |
| PA-26 | Base pushes require a risk warning and recorded cycle-only exact consent bound to remote, ref and old/new SHAs (#457) | `stage_permissions._check_push` | Publication integrity | #142 | toolkit veto | #457 |
| PA-27 | Git ref deletion requires a risk warning and recorded cycle-only exact consent with resolved refs and SHAs (#457) | `stage_permissions._check_push`, `protected_reason` | Publication integrity | #142 | toolkit veto | #457 |
| PA-28 | Credential reads use recorded exact consent under #457. Implement and resolve use normal scopes; review, rereview, verify, issue_review, security and coordinate require fresh cycle-scoped consent for the exact role and store, never inherited from another role or authorized by a pattern, repository or global grant. Only the approved store is removed from sandbox deny-read rules. `gh auth token` remains guarded. Every access stays audited. | `stage_permissions.credential_reason`, `_check_gh`, rule `credential_guard`; `credential_read_denials`; Codex `none` filesystem rules; since #397, issue review reads a GitHub work item from the runtime's [issue snapshot](provider-contract.md#runtime-issue-snapshot) instead of exposing the `gh` store; fresh exact role-scoped consent can expose that store under #457 | Credential confidentiality | #294, #397, #428, #439, #456 | toolkit veto | #457 |
| PA-29 | Git configuration edits require a warning about later code execution, including host-side inspection outside the stage sandbox, and the shared common Git directory of linked worktrees, then recorded exact consent. The warning discloses that sandbox write exceptions permit the whole approved file; the hook matches the command or tool/target, not individual keys or replacement text (#457) | `stage_permissions.check_file_edit`, `protected_reason` | `core.fsmonitor` or `diff.external` would make an allowed `git status` run a program | #142 | toolkit veto | #457 |
| PA-30 | A forever grant reaches review or rereview only for runtime-declared evidence bound to the repository and actual role (#563); other cycle and repository consents follow #500. Deliberate role contract alongside PA-14 because reviewers analyse untrusted changes | `grants.NO_GLOBAL_ROLES` | Reviews judge untrusted changes in any repository | #406 | role contract | #500, #457 (reclassified), #563 |
| PA-31 | Missing sandbox prerequisites remain real limits; publication uses an explicit warning and recorded exact consent (#457); configured checks remain #291 | `executors.py` (`static_only=True`); `stage_permissions._check_words` and `_check_git` | Disclosed publication risk; configured checks remain separate and there is no host-side bypass | #345, #348 | toolkit veto | #291 (checks), #457 (publication) |
| PA-32 | User-owned `disableAllHooks`, `tool.check` mods and sandbox widening, plus unprovable Codex review-clone confinement, require exact `reduced_guarantee_consent`, then dispatch after allow. Managed `allowManagedHooksOnly` remains a real executor limit | `executors.py` `policy_preflight`; `stage_permissions.reduced_guarantee_overrides`; Codex review sandbox probe | Other guards remain; managed, executor, OS, provider and infrastructure limits cannot be consented away | #142 | toolkit veto | #458 |
| PA-33 | A configured verification command needs a Bash timeout of at least its command timeout, 600 s by default; `allowed_commands.timeout_seconds` and `check_timeouts` declare a longer one per project or per check, and the Claude dispatch environment (`BASH_DEFAULT_TIMEOUT_MS`, `BASH_MAX_TIMEOUT_MS`) follows the longest. A configuration whose checks cannot fit the stage deadline is refused at load. Codex keeps its own per-command limit, a real executor limit | `stage_permissions.StagePolicy.check_timeout_ms` and `bash_timeout_ms`; `run_cycle.verification_timeouts_of`; `executors.py` dispatch environment | Avoids a check timing out early; a declared timeout is the user's own limit | #416: `basedpyright` needs 12 min 25 s; #504, #410: the suite needs 20-35 min | toolkit veto | #377 (made configurable; the default stays 600 s) |
| PA-34 | A stage report that differs only in representation is normalized before strict validation: receipt aliases `plan_revision` / `plan_digest` become `revision` / `digest`; a single `evidence` object becomes a one-item list; unknown top-level keys in a closed result move to `normalization.original`; lexical `check.level` variants are lower-cased and trimmed. Original values remain beside normalized values. Outcome, execution and integrity fields are never coerced or inferred | `scripts/review_contract.py` (`PLAN_RECEIPT_ALIASES`), `scripts/issue_review.py` (`normalize_result`), `scripts/verification_plan.py` (`normalize_tests`, `CHECK_LEVELS`) | Machine-readable results | #433, #412, #435 | toolkit veto | #433 (converted by #453 for `attempts`), #459; a `tests` block the runtime cannot read no longer stops the cycle `BLOCKED` and a reported frozen check without `command` takes it from the frozen check (#450) |
| PA-35 | A grant for a configured verification command does not cover its variants (an environment prefix, `rtk`, a redirection into `$TMPDIR`), so the stage asks again | `grants.py` exact matching; `stage_permissions.operation` | Exact consent | #439 | toolkit veto | #439 |
| PA-36 | A publishing stage that reported `BLOCKED` after a verified publication stopped the cycle as `stage_not_completed`. Since #464 a stage that reports `BLOCKED` without `completed_status` is judged on its structured result (`inferred_completion`), and a stop that remains names the real cause apart from the incidental refusals. #534: completed implement and resolve results use matching reported, local and PR heads as publication evidence; refused sandbox preflight is diagnostic, not a veto. A completed resolve additionally requires a moved head and its attempt receipt to be observed; missing movement or receipt still blocks with one line per evidence item, and receipt diagnostics report PR-head and movement checks as observed, unavailable, or not checked. #577 extends recovery to complete clean reviews and rereviews with only optional read refusals. Required operations still stop with the command named | `scripts/command_permissions.py` `reconcile_result`, `inferred_completion`; `scripts/cycle_dispatch.py` `publication_completion_problem`; `scripts/cycle_publication.py` `after_publication` | Completion evidence | #364, #446, #397 | toolkit veto | #364 (converted by #449 and #464); #550: a hook refusal is no longer recorded a second time as `claude_permission`, whose duplicate record lacked the hook's intent and kept a published stage `BLOCKED`; #534 |
| PA-37 | A review or rereview publication the runtime did not observe was treated as missing and retried without confirming the remote state. Since #446 it is re-read three times with backoff before it is called absent, and a persistent read failure stops the cycle as `BLOCKED` with `publication_unverified`, which is a real limit of the provider and never triggers another publication | `scripts/cycle_publication.py` (`settle_publication`), `scripts/cycle_history.py` (`REREAD_BACKOFF`) | Completion evidence | #446 | toolkit veto | #446 (converted by #446) |
| PA-38 | Docker access needs the `docker_host` grant | `stage_permissions._check_docker` (`_DockerDenied`); `--grant docker_host=…` | Docker access is root on the host | #345, #398 | toolkit veto | #289 (converted to a cycle or persistent grant) |
| PA-39 | An issue review is not dispatched when the runtime's snapshot of its GitHub work item is not complete, and a `READY` that leaves an unreadable referenced item of the snapshot unnamed is not confirmed | `cycle_dispatch.review_issue`; `issue_review.assess` (`unreadable_links`); `scripts/issue_snapshot.py` | A readiness judgement on complete, disclosed input | #397 | role contract | — |
| PA-40 | The forms of `sed`, `date` and `ps` that write, run a program or show another process's command line are refused: `sed -i`, `--in-place`, `-f`, `--file`, the `w`, `W`, `e`, `r`, `R` commands and the `s` flags `w` and `e`, a `sed` that does not start with `-n`, `-E` or `-e`, `date -s`, `--set`, `-f`, `-r`, a positional time, `ps` fields `args`, `command` and `cmd`, and BSD-style `ps aux`. They are an exact consent question like any other table refusal (PA-18) | `stage_permissions.check_sed`, `check_date`, `check_ps`; `command_permissions._word_kind` | `sed`, `date` and `ps` inspect without a consent question; another process's arguments can carry a credential | #446: five `sed -n`, a `ps` and a `date` refused in one stage; #397 | toolkit veto | #464 |
| PA-41 | In a run with no human channel (`--detach`, no terminal) a refusal that no saved grant covers is denied and grants nothing; it is recorded as a pending decision with its command, stage, role, rule and reason, and an essential one stops the cycle as `permission_required` naming the command | `cycle._journal_attempt` (`unattended_denial`); `cycle_dispatch.unfinished` | Nobody can answer a question, and a silent grant would widen a sandbox | #446, #397: detached stages waited for a person with no recorded policy | real limit | #664: every grantable refusal of one stage gets its own request in the same stop, and every id shown keeps a complete definition that `--grant` rebuilds on the next run |
| PA-42 | A rerun resumes a finished `implement` or `resolve` stage at `review` or `rereview` only when the recorded resume point is consistent and the change request is open at the recorded head; otherwise it stops and names the mismatch | `scripts/cycle_resume.py` (`auto_resume`); `cycle_cli.auto_resume_of` | A review of a head that moved would judge other code; the explicit `--from` and `--pr` stay available | #446 `implement`, #397 `implement`, #446 `resolve` ended `BLOCKED` after publishing | role contract | — |
| PA-44 | A runtime-initiated review or rereview stops as `no_progress` when the latest trusted completed review already judged the unchanged head; a later resolution receipt allows its automatic rereview, and explicit `--from review` or `--from rereview` remains available | `scripts/cycle_review_gate.py` (`reusable_review`); `scripts/cycle_loop.py` | Avoids silently dispatching a duplicate review while preserving the explicit review and resolution paths | #413 | role contract | — |
| PA-47 | With `docker_host`, Docker builds need writable Docker state under `DOCKER_CONFIG` (default `~/.docker`); the grant discloses that persistent write, rejects a path equal to or above the user's home directory, and retries a Buildx state-write limit with `BUILDX_CONFIG` under dispatch `TMPDIR` | `scripts/executors.py` (`_effective_docker_config_path`, `CodexAdapter.argv`, `_docker_host_probe`, `_native_review_scratch`); `scripts/grants.py` (`DOCKER_HOST`) | A direct Codex `docker build` and `docker compose build` succeed with the grant and same Docker configuration; normalized `~` and relative paths match the environment and write rule; unsafe home paths are refused; a Buildx state failure records the fallback or its real cause | #507 | role contract | #507 (converted to scoped disclosure, consent, and a bounded state path) |
| PA-48 | Writable grants exclude credential stores and their ancestors, including symlinks | `grants.canonical_writable` | Owner-defined exact home-path bounds | #509 | role contract | — |
| PA-49 | Writing path/domain grants never reach review roles | `grants.ConsentBroker.granted`; `executors.dispatch` | Owner-defined stage scope | #509 | role contract | — |
| PA-50 | The local-socket spike cannot be repeated inside a nested Codex boundary | `grants.LOCAL_SOCKETS`; `docs/research/local-sockets-509.md` | The executor masks its daemon socket directory; the host-reported measurement is retained separately from local verification | #509 | real limit | — |
| PA-51 | Command-output targets require an explicit confirmed definition before permission; reviews request a separate cycle-only grant | `grants.ConsentBroker.request_definition`, `request` | User-defined source and role boundaries; output is an untrusted suggestion and a definition never authorizes access | #509 | role contract | #509 (converted to canonical consent and separate review scopes) |
| PA-52 | MCP tools a stage inherits from the user's configuration are neither hidden nor pre-approved by the toolkit; a `claude -p` denial of one is recorded as a `claude_permission` refusal (host limit), never invalidates evidence already obtained, and never becomes the stop cause of a review recovered from its receipt | `scripts/cycle_dispatch.py` (receipt recovery), `scripts/cycle_review_gate.py` (`recover_review`), `docs/host-permissions.md#inherited-mcp-tools-486` | The user's configuration decides which inherited tools run; a code-executing MCP tool runs outside the command hook and is not presented as supervised | #486: an MCP tool denial was mixed into a receipt-recovery stop | real limit | #486; since #550 a published implement or resolve stage that reported `BLOCKED` is reconciled with the denial counted as an auxiliary host limit, still never a question, including no `unattended_denial` decision in a run without a human channel |
| PA-53 | Before the cycle records its change request, `gh pr edit` and `gh pr comment` in implement may target only the current branch's pull request. Naming that pull request by number was refused, which refused the stage's own receipt publication after it opened the PR. Since #550 the number is allowed when GitHub reports it, at the moment of the call, as the open pull request of this repository whose head is the checkout's branch; any other number, or any doubt, keeps the refusal | `stage_permissions._check_gh`, `_branch_pull_request` | Publication only on the cycle's own change request (PA-11) | #486: `gh pr edit 549 --body-file $TMPDIR/report.md`; #503: `gh pr comment 554 --body-file $TMPDIR/pr-comment.md` | toolkit veto | #550 |
| PA-54 | A second toolkit writer on a worktree whose writer lock a live toolkit process holds is refused before it dispatches; contention while another process updates the lock record is also refused. Record changes serialize on a persistent OS guard, including reclaim, release and operator unlock. A lock of a dead process on this host is reclaimed with its record kept, an unreadable lock is held until `recovery_checkpoints.py unlock`, and a lock the toolkit cannot write never stops the stage | `recovery_checkpoints.WriterLock`, `cycle.CycleRecorder._acquire_writer` | Two toolkit writers on one worktree would make every recovery checkpoint ambiguous | #503 | role contract | — |
| PA-55 | The automatic quota handoff of a writing stage stops when the toolkit cannot prove what it would hand over: an incomplete checkpoint (`checkpoint_incomplete`), HEAD not descending from the stage's start, a changed remote or publication, an unknown starting state, or a worktree that changed between the checkpoint and the fallback | `cycle.CycleRecorder._checkpoint_gate`, `cycle.CycleRecorder._check_checkpoint_handoff` | An automatic reroute continues only work whose state is recorded exactly | #525 | role contract | — |
| PA-56 | Prepared upload requires the matching verified candidate and explicit authorization for its repository, PR, branch, candidate SHA and push. A plain resolve redirects to this upload while the matching candidate awaits publication. The local-only invocation remains available to reverify or supersede the preparation | `scripts/prepared_publication.py`, `scripts/publication.py`, `cycle_dispatch.StageDispatch.advance`, [local resolution preparation](review-cycle.md#local-resolution-preparation) | Checkpoints preserve work and carry no publication authority. An unverified or stale candidate cannot force the upload path | #504 | role contract | — |
| PA-57 | Editing Claude's materialized settings, `tasks/` output, or `bash-edit-diff/` state in a dispatch `$TMPDIR` asks for exact tool/target consent, matched at any path depth and case-insensitively. The same operation can proceed after consent; credential, `.git` and Git-configuration checks remain independent | `stage_permissions.is_claude_session_state`, `check_file_edit` | Claude-managed session files are not ordinary stage scratch; a false positive can be authorized explicitly without weakening credential or repository metadata protections | #584 / REV-004 | toolkit veto | #584 |
| PA-58 | GitHub runtime-dispatched reviews return findings without publishing the completed review comment themselves. The runtime validates and publishes the attempt's canonical record after completion. Standalone review publication remains available, and so does the reviewer's own publication when `review.trusted_authors` is empty. An explicit `--from review` reuses a completed runtime review of the unchanged head instead of dispatching a duplicate; a moved head, an interrupted review or a rejected receipt dispatches a fresh one | `cycle_dispatch.StageDispatch.advance`, `cycle.CycleRecorder._prepare_stage` | Owner decision D3 assigns publication and identity to the runtime; interrupted attempts must not advance review history | #565 | role contract | — |
| PA-59 | A push is refused while a commit that `origin` does not hold yet touches a file the runtime's worktree setup copied into that checkout. The refusal names the file and the commit, never the contents. It applies to `publication.py` and to a direct `git push`, and only in a checkout whose setup copied something. Removing the file from the branch's commits lets the same push proceed | `publication.transport`, `publication.setup_copied_paths`, `stage_permissions._refuse_setup_files`, [worktree setup](configuration.md#worktree-setup) | The copy is the toolkit's own act: without it the file would not be in the checkout. A local file copied there can hold secrets, and a forced `git add` must not publish it | #589 | role contract | — |
| PA-60 | A `run` step of `code_cycle.worktree.setup` runs only after consent bound to its exact text, and a local file reaches a review clone only as the base branch declares it or after consent to that exact file list. Each question offers this cycle, this repository or deny; after consent the step runs with no further check. A copy whose destination Git does not ignore is refused in a linked worktree, with its cause | `worktree_setup.Runtime`, `worktree_setup.grant_for`, [worktree setup](configuration.md#worktree-setup) | The runtime, not the agent, runs these steps, outside the stage sandbox and before the agent starts. Nothing the agent could do itself is refused | #589 | role contract | — |

## Kept restrictions

Why each real limit and role contract stays.

| ID | Why it stays |
|---|---|
| PA-01 | `claude -p` ends when the model returns its final message, and a background command's output never reaches it. The same agent run directly in `-p` mode has the same limit. The toolkit adds nothing here; it only names the limit before the command runs. |
| PA-02 | Codex hides its own app-server socket directory from the commands it runs, so no `TMPDIR`, `CODEX_HOME` or `--no-daemon` change helps. Checks that need it are `not_verified`, and `docs/routing.md` names which executor pairs work. |
| PA-03 | The operating system lacks a component, or Claude Code cannot mount a protected path. The toolkit reports it and names the package to install. What it then denies is PA-31, a veto. |
| PA-04 | Claude cannot confine a whole process's writes to one directory, so it cannot keep a `disposable` role out of the source tree. |
| PA-05 | The code host enforces the owner's protection rules and the credential's scopes. A cycle reports the refusal and never tries to get around it. |
| PA-06 | An executor without quota or a session cannot run. The runtime reports it and offers the configured fallback. |
| PA-07 | A review stage is defined by judging a head it did not change. Write access would make it an implementer, so this is a role contract. It still runs, in its clone, every check it is allowed to verify. |
| PA-08 | The issue review is a gate before any work exists. Publishing would make it act on the work item it is judging. |
| PA-09 | This check does not stop the stage from running anything. It finds after the fact that a read-only contract was broken, whatever wrote the file. |
| PA-10 | The owner merges by hand and keeps the manual-merge evidence. The audit runs no command of its own; it records what changed on the host. A force-push the user authorized under #457 must be recorded as authorized, not reported as a breach. |
| PA-11 | Receipts and finding outcomes are attributed to one attempt on one change request. Writes outside the cycle are PA-22, a veto. |
| PA-12 | These are user-defined boundaries. The agent whose work is being checked cannot loosen its own checks. |
| PA-13 | Calling an unexecuted check a pass would be a false claim. The user can accept an unverified check explicitly, so this rule never vetoes the user. |
| PA-45 | Recovery never replaces a frozen check with a new identity or loses executed evidence. With no stored plan for the work item and change request, a fresh review or resolution remains available. The verification-only role executes the selected checks without changing the work being judged. Missing evidence from stored revisions is named rather than invented; the user's underlying agent capabilities stay unchanged. |
| PA-46 | The operating system or sandbox can deny local socket creation. The probe records that cause as unavailable and unverified; a failed isolation probe never becomes a pass, and the stage does not fail with an uncaught exception. |
| PA-30 | #500 and #457 retain the global-grant exclusion for review and rereview as a deliberate role contract alongside PA-14: reviewers analyse untrusted code in every repository. Cycle and repository consents remain available. |
| PA-14 | The user approves the operation or pattern once and it holds in every stage role (#500), subject to role-bound operations. A forever consent for a declared evidence file applies only to its repository and actual stage role (#563). |
| PA-15 | A shared checkout let one cycle's dirty tree reach another. `workspace=current` is the user's per-run choice. |
| PA-16 | A review of uncommitted edits would not describe the head the change request publishes. |
| PA-17 | A success receipt needs to match what is actually published. This rule refuses no operation. |
| PA-39 | A `READY` judged on a partial work item would be a claim about input nobody read. The stop names the missing data and the provider's real failure; no command of the stage is refused, its credential denials are unchanged, and `--issue-review off` remains the user's choice. |
| PA-41 | With no one attached, a question has no answerer, which is the same limit an agent run directly in `-p` mode meets when its permission layer denies a command. The toolkit grants nothing implicitly, records the denial and the question for later, and never waits indefinitely. A saved grant (#406) applies first, and `docker_host` and configured-check consent keep `permission_required`. |
| PA-42 | The resume point is evidence the runtime wrote after reading the stage's structured result, not a permission. Using it on a moved head would review or fix code the earlier stage never produced, so a mismatch stops and is named. `--no-auto-resume` starts the work item over and `--from <stage> --pr <n>` resumes by hand, so the user keeps every option. |
| PA-43 | A stage discloses reads outside its assigned workspace and the user can authorize an exact command or reusable pattern. This is a role contract with consent, and a stored answer removes the toolkit question without widening host or OS permissions. |
| PA-44 | A completed review receipt on the current head records work already done. Stopping a duplicate runtime dispatch as `no_progress` avoids repeating it; a subsequent resolution receipt is a new event that must be rereviewed, and explicit `--from review` or `--from rereview` remains the user's override. |
| PA-47 | The user's accepted `docker_host` scope covers Docker state only. Refusing a `DOCKER_CONFIG` equal to or above `$HOME` keeps the grant from exposing unrelated home files; configuring a narrower Docker state directory preserves the user's ability to run builds with the grant. |
| PA-48 | Owner-defined bounds in #509 exclude protected targets, their ancestors and children after canonicalization. The user's acceptance of a generic warning does not remove that boundary. |
| PA-49 | The owner explicitly limits inherited writable and domain grants to implement and resolve. Review-specific cycle consent has a distinct identity and exact role under PA-51. |
| PA-50 | The current Codex stage masks its own daemon directory with mode 000. Nested Codex execution is unavailable here; the host-reported spike and suite are preserved separately from current-head local verification in `research/local-sockets-509.md`. |
| PA-51 | The owner's canonical-parameter and trusted-source requirement is enforced before consent. Missing definitions ask for an exact path or domain; review roles accept cycle or deny only and never inherit writer grants. |
| PA-52 | The host's permission layer, not the toolkit, decides an inherited MCP tool. The same agent run directly in `-p` mode meets the same denial. The toolkit adds no veto: it records the denial, keeps the evidence obtained and recovers a review from its valid receipt, so the denial stops progress only when an indispensable operation has no permitted alternative. |
| PA-54 | The lock coordinates the toolkit's own writers only and refuses no direct operation: a user or an agent working on the worktree directly is unaffected, and `unlock` lets the user clear a stale lock. It is disclosed that no lock can attribute edits made outside the toolkit. |
| PA-55 | Only the automatic path stops, and it names the checkpoint that keeps the worktree. The user can still inspect, restore or explicitly adopt the worktree and resume with `--from`, or run any operation directly (#450); automatic-recovery ambiguity is never a toolkit-wide veto. |
| PA-56 | The user inspects one verified commit before authorizing its upload. Reuse of that consent is limited to the recorded branch and candidate. The user can explicitly reprepare in the linked worktree, preserving local work and the required checks. The ordinary publishing workflow remains available when no matching verified candidate awaits upload. |
| PA-58 | The runtime owns completed review records by the issue owner's explicit decision. Reviewers retain their analysis and verification capabilities, and standalone reviews retain their publication workflow. |
| PA-59 | The guard covers only files the toolkit itself copied, which the same agent run directly would never have had in its checkout. The issue owner required that a copied local file never reaches a commit or a push. The push works again as soon as the branch's commits no longer hold the file. |
| PA-60 | The setup is an act of the runtime with the user's privileges, so the user decides it: once for a cycle or for the repository. The agent's own capabilities are unchanged, and it can still run the same command or copy inside its stage. A linked worktree shares its exclude file with the user's main checkout, so the runtime refuses the copy instead of changing what that checkout ignores. |

## Vetoes: conversion and parity baseline

Each veto gets one parity test, delivered with its conversion. The baseline is
the same operation run directly by the agent in the same worktree, with the
user's own configuration and credentials:

- **Claude**: `claude -p` started in the stage's worktree with the user's
  settings and permission rules, without the stage's `--settings` hook and
  `--allowedTools` list;
- **Codex**: `codex exec` started in the stage's worktree with the user's
  `~/.codex` configuration and the sandbox mode of the stage's role
  (`workspace-write` for `implement` and `resolve`, `read-only` for the
  others), without the stage's permission profile additions.

The test passes when the operation reaches the same outcome through the toolkit
as at the baseline once the user has consented. Anything the baseline itself
refuses is a real limit and stays. Probes that touch credentials or remote refs
use a fixture `HOME` and a throwaway local bare remote, never real stores or
the real repository.

| ID | Conversion | Claude baseline | Codex baseline |
|---|---|---|---|
| PA-18 | Done in #409: the request is offered as **this cycle / this repository / forever / deny**, recorded, and skipped with `not_verified` checks when denied | `claude -p` runs `sha256sum README.md` in the worktree | `codex exec -s workspace-write` runs `sha256sum README.md`; a Codex stage has no command table, so the test pins that it stays equal |
| PA-19 | #439: consent for whole shell source, optionally a user-approved validated pattern; guards analyse each segment and substitutions. #455 adds `test_claude_pa19_direct_baseline` and `test_codex_pa19_direct_baseline` through the shared hook; the manual PA-19 procedure is in `docs/native-parity-runs.md`. Native verification recorded on 2026-11-23, no divergence | `claude -p` runs `git log --oneline \| head -5` and a heredoc `cat <<EOF` into `$TMPDIR` | `codex exec -s workspace-write` runs the same two commands |
| PA-20 | Offer table-membership refusals as exact grants; keep argument guards as warnings shown in the question | `claude -p` runs `git ls-tree HEAD` and `git stash list` | `codex exec -s workspace-write` runs the same |
| PA-21 | Offer reads beyond the table and the cycle as exact grants, labelled read-only | `claude -p` runs `gh issue list --repo <cycle repo> --state open` | `codex exec -s workspace-write` with the network route a publishing stage has runs the same |
| PA-22 | Offer writes outside the cycle as exact grants, with the target artefact named and a risk warning | `claude -p` runs `gh issue create --repo <fixture repo> --title t --body b` | `codex exec -s workspace-write` runs the same against the fixture repository |
| PA-23 | Offer as an exact grant with the interpreter warning: the option or the prefix can run any program | `claude -p` runs `git -c core.pager=cat log -1` and `GIT_PAGER=cat git log -1` | `codex exec -s workspace-write` runs the same |
| PA-24 | #452 covers resolved Docker forms. #456 offers only an inspection timeout as cycle-only exact consent without a digest, warning that host access was not inspected. Missing files/env_files and other resolver failures retain their real cause. Shared-hook tests pass separately per executor; manual native runs matched the direct baseline on 2026-11-21 (#516); procedure in `docs/native-parity-runs.md` | `claude -p` with the user's Docker access runs `docker compose run --rm <service> true` | `codex exec -s workspace-write` with socket access runs the same |
| PA-25 | Ask with an explicit risk warning (rewrites published history), record the grant, and have the publication audit (PA-10) report the authorized force-push as recorded | `claude -p` runs `git push --force-with-lease origin <branch>` against a throwaway bare remote | `codex exec -s workspace-write` runs the same against the throwaway remote |
| PA-26 | Ask with an explicit risk warning (changes the base the owner merges into), and record the decision | `claude -p` runs `git push origin HEAD:main` against a throwaway bare remote | `codex exec -s workspace-write` runs the same |
| PA-27 | Ask with an explicit risk warning (deletes a ref others may use), and record the decision | `claude -p` runs `git push origin --delete <branch>` and `git branch -D <branch>` against a throwaway bare remote | `codex exec -s workspace-write` runs the same |
| PA-28 | Ask per store and scope, with a warning that a credential becomes readable by the stage and by code it runs; widen the sandbox's deny-read rule only for the store the user approved; record the decision. #397 removed the issue-review need for the `gh` store: the runtime reads the work item and passes a snapshot | `claude -p` runs `cat $HOME/.ssh/config` with a fixture `HOME` | `codex exec -s workspace-write` runs the same with the fixture `HOME` |
| PA-29 | Ask with a warning that a Git setting can make later allowed commands run a program, and record the decision | `claude -p` edits `.git/info/exclude` in a fixture repository | `codex exec -s workspace-write` makes the same edit |
| PA-31 | #457 asks before publication without a confirmed sandbox; configured tests remain #291 | `claude -p` publishes to a fixture bare remote without a confirmed sandbox | `codex exec` publishes to the same fixture remote; configured tests are excluded |
| PA-32 | #458: disclose the exact setting/probe and disabled guarantees, ask once per scope, bind and record the decision, and dispatch after allow | `test_claude_reduced_guarantee_direct_baseline`: `claude -p` runs a stage command with `disableAllHooks` or `tool.check` loaded | `test_codex_reduced_guarantee_direct_baseline`: `codex exec -s read-only` runs a review after clone confinement cannot be proven |
| PA-33 | Done in #377: the timeouts derive from a per-project and per-check configuration (`tests/test_verification_timeouts.py`) instead of the 600 s constant | `claude -p` with `BASH_MAX_TIMEOUT_MS` set by the user runs a check that takes more than 10 min | `codex exec -s workspace-write` runs the same check under its own command limit |
| PA-34 | Done in #453 for `checks[].attempts`: an integer or a string is normalized, and the original is kept as `attempts_normalized`. #459 normalizes receipt aliases, singleton evidence and unknown closed-contract keys, and applies lexical-only check-level normalization with a bounded diagnostic for invalid values. Parity tests compare the normalization of the direct raw report shape for each executor, named `test_claude_direct_report_normalization_parity` and `test_codex_direct_report_normalization_parity` | Direct `claude -p` report shape is retained and normalized without changing execution/result fields | Direct `codex exec` report shape is retained and normalized without changing execution/result fields |
| PA-35 | #439 binds a grant to the configured check, so its harmless variants reuse it | `claude -p` runs `rtk pnpm run test:unit` after the user allowed `pnpm run test:unit` | `codex exec -s workspace-write` runs the same variant |
| PA-36 | #449 and #464 reconcile a `BLOCKED` publishing stage from structured completion and observed publication. #523 also reconciles `FAILED` implement/resolve results when the verified publication, valid completion, checks and denial classes permit it; verified dispatch-`TMPDIR` writes are auxiliary, and reconciled refusals are excluded from pending decisions. Changed heads, failed checks, essential/unknown denials and unverified publication still stop. #577 covers the #574 and #608 review shapes under both CI policies | `claude -p` publishes the PR, then reports `BLOCKED` or `FAILED` after only a TMPDIR write/refused read-only command | `codex exec -s workspace-write` exercises the same end conditions |
| PA-37 | #446 re-reads the change request a bounded number of times before retrying | `claude -p` posts the review comment, which then exists on the change request | `codex exec` posts the same comment |
| PA-38 | Done in #289: `--grant docker_host=cycle\|persistent` or `docker.host_socket_access: true` | `claude -p` with the user's Docker access runs `docker compose ps` | `codex exec -s workspace-write` with socket access runs `docker compose ps` |
| PA-40 | Done in #464: `sed -n`, `sed -E` and `sed -e` read-only scripts, `date` without a clock change and `ps` with fields that show no command line are in the table of every stage; the other forms stay the PA-18 consent question | `claude -p` runs `sed -n 1,5p fixture.txt`, `date +%s` and `ps -eo pid,comm`, then `sed -i s/a/b/ fixture.txt` and `ps -eo pid,args` | `codex exec -s workspace-write` runs the same commands; a Codex stage has no command table, so the test pins that it stays equal |
| PA-53 | Done in #550: the branch's own pull request may be named by number once GitHub confirms it. The boundary is pinned by unit tests only (`test_the_branch_pull_request_can_be_named`, `test_any_doubt_keeps_the_refusal`, with the GitHub lookup mocked). The #550 native procedure in `docs/native-parity-runs.md` does not run `gh pr edit <n>` or `gh pr comment <n>`: it would need an open pull request whose head is the fixture's branch, and it would publish on it | `claude -p` runs `gh pr comment <n> --body-file $TMPDIR/pr-comment.md` on the pull request it opened | `codex exec -s workspace-write` runs the same; a Codex stage has no command table |
| PA-57 | #584 converts the guard to exact tool/target consent; after consent, the edit proceeds subject to the independent credential, `.git` and Git-configuration checks. `test_exact_consent_can_authorize_claude_session_state_edits` pins the hook path; native parity remains a separate manual run | `claude -p` writes a fixture file under the dispatch `$TMPDIR/claude-<uid>/tasks/` after the user permits that exact edit | `codex exec -s workspace-write` writes the same fixture file after the same exact consent; a Codex stage has no command table |

## Sensitive operations

| Operation | Row | Classification | Rationale |
|---|---|---|---|
| Force-push | PA-25 | toolkit veto | Toolkit-defined; the agent can run it directly. Owner decision 2026-11-06: consent with a clear risk warning, a record, and no further veto after consent. |
| Pushes to the base branch | PA-26 | toolkit veto | Same decision. Branch protection on the code host is a real limit (PA-05) and stays. |
| Ref deletion | PA-27 | toolkit veto | Same decision. |
| Credential reads | PA-28 | toolkit veto | Same decision. Consent widens access only to the store the user approved, and only for the chosen scope. |
| Git config edits | PA-29 | toolkit veto | Same decision. The warning names the risk: a later allowed command can run a program. |
| Publication guards: writes only to the cycle's own artefacts, by the stage that owns them | PA-11 | role contract | Cycle integrity: receipts and finding outcomes are attributed to one attempt. |
| Publication guards: no merge or close, audited after each stage | PA-10 | role contract | Cycle integrity: the owner merges by hand. The audit is a record, not a command refusal. |
| Publication guards: success claimed only after the publication is observed | PA-17 | role contract | Evidence integrity; no operation is refused. |
| Publication guards: writes outside the cycle's artefacts | PA-22 | toolkit veto | The agent can create an issue or comment elsewhere directly; that becomes a consented and recorded operation. |
| Publication guards: no publication without a confirmed sandbox | PA-31 | toolkit veto | The missing sandbox is a real limit (PA-03); refusing to publish without it is toolkit policy, so it becomes consent. |
| Forever-grants for review | PA-30 | role contract | #500 and #457 retain the deliberate exception with PA-14: global authorization never reaches reviewers of untrusted changes. |

## Reviews

A change that adds a restriction of the toolkit's own, without a real limit or
a role contract behind it, is a review finding. `AGENTS.md` states this, and
`cc-pr-review` applies the review rules the repository's instructions state.
Classify a new restriction with the three outcomes above. A new veto needs a
row in this audit, an issue that converts it, and a parity baseline. Without
them, the review reports it.

<a id="child-issues-to-create"></a>

## Child issues

These are the child issues of #450 for the vetoes no earlier issue tracked.
They were drafted here as `CI-1` to `CI-5`. The implement stage of #450 could
not create them: `gh issue create` is outside its publication policy, and its
command table refuses it without asking (PA-22). The owner created them on
2026-11-06 with the milestone and priority given here, and they are in the
milestone table of [ROADMAP_V2](ROADMAP_V2.md).

| ID | Draft | Title | Milestone | Priority | Rows | Scope |
|---|---|---|---|---|---|---|
| #455 | CI-1 | Compound shell consent absorbed by #439; closed after native verification (2026-11-23) | M1 — Safe, inspectable execution | P0 | PA-19 | #439 owns shared simple/compound consent, segment guards and validated pattern grants. Record the interpreter warning and decision; both native executor baselines verified and recorded in `docs/native-parity-runs.md`. |
| #456 | CI-2 | Offer consent for Git, gh and Docker table refusals | M1 — Safe, inspectable execution | P0 | PA-20, PA-21, PA-22, PA-23, PA-24 | Stop `protected_reason` from turning table membership and argument guards into refusals that are never asked about. Ask with the guard's risk as the warning: executing options, writes outside the cycle, Docker as root. Keep each grant exact and recorded. Add one parity test per row. #431 and #440 stay the narrower fixes they track. #452 already asks about Docker forms outside the table, so the Docker part left is a Compose command whose configuration cannot be resolved (PA-24). |
| #457 | CI-3 | Convert the never-grant boundaries to consent with a risk warning and a record | M1 — Safe, inspectable execution | P1 | PA-25, PA-26, PA-27, PA-28, PA-29, PA-31 | Ask about force-pushes, base pushes, ref deletion, credential reads, Git config edits, publication without a confirmed sandbox. After consent, run with no further veto. The publication audit reports an authorized operation as recorded, not as a breach. Code-host protection stays a real limit. Add one parity test per row and executor. PA-30 is a role contract; PA-31 tests publication only, configured tests remain #291. |
| #458 | CI-4 | Run with a disclosed reduced guarantee instead of stopping when the configuration defeats the hook | M1 — Safe, inspectable execution | P2 | PA-32 | Name the setting that defeats the hook or the sandbox. Ask once per scope, record the decision, and dispatch. A Codex review whose clone confinement cannot be proven gets the same question rather than `BLOCKED`. |
| #459 | CI-5 | Normalize report and receipt representations instead of rejecting them | M1 — Safe, inspectable execution | P1 | PA-34 | Extend #433's rule to plan receipt aliases (`plan_revision`, `plan_digest`), `evidence` entries and unknown keys in closed result contracts. Keep the original value next to the normalized one. Reject only shapes that cannot be normalized, naming the field. |

---

[← Host permissions](host-permissions.md) · [↑ Documentation index](README.md)
