# Configuration

Every setting the toolkit reads, in one place.

**On this page:** [Precedence](#precedence) · [Full example](#full-example) · [`.code-cycle.yml` reference](#code-cycleyml-reference) · [Providers and repository](#providers-and-repository) · [Provider health cache](#provider-health-cache) · [Profiles and routing](#profiles-and-routing) · [Execution profiles](#execution-profiles) · [CI policy](#ci-policy) · [Review](#review) · [Security review rule](#security-review-rule) · [Orchestration](#orchestration) · [Calibration](#calibration) · [Invocation parameters](#invocation-parameters) · [Output language](#output-language) · [Environment variables](#environment-variables) · [Command-line flags](#command-line-flags) · [Local files](#local-files)

## Precedence

```text
explicit invocation value   (issue_provider=plane, max_iterations=4, lang=es, --repo …)
        ▼ overrides
.code-cycle.yml             (optional, non-secret, in the repository root)
        ▼ overrides
safe inference              (an unambiguous github.com / bitbucket.org origin remote)
        ▼ otherwise
built-in defaults, or BLOCKED when a provider or repository stays ambiguous
```

`run_cycle.py`, `profile_config.py`, and `stats.py` look for the file in `--cwd`; from a linked worktree that has none, they fall back to the main worktree root's file (found through the Git common directory). A file in the worktree wins. Each component reports the selected configuration path on stderr; `run_cycle.py` reports when it uses built-in defaults, and the profile and stats commands keep their machine-readable output on stdout. `--config <path>` and `--no-config` keep their meaning for `run_cycle.py`.

`.code-cycle.yml` is optional and holds **no secrets**. Skills never edit it silently. `cc-provider-bootstrap` and `cc-orchestrator` show the proposed change and ask first.

## Full example

Every key the toolkit reads, with its default or a typical value. Declare only what you need.

```yaml
code_cycle:
  # ── Providers ─────────────────────────────────────────────
  issue_provider: github            # github | plane | jira
  code_host: github                 # github | bitbucket
  issue:
    project: ENG                    # project/workspace scope for provider checks
    selector: ENG-123               # a work item the health check reads
  repository:
    selector: owner/repository      # required by run_cycle.py (unless --repo) and cc-stats
    default_branch: main            # base for scoped reads and diff signals
  worktree_dir: .worktree           # persistent worker worktrees; relative to the repository root

  # ── Provider health cache ─────────────────────────────────
  verification:
    cache_ttl: 7d

  # ── Review ────────────────────────────────────────────────
  review:
    trusted_authors: [your-login]   # empty/absent → finding recovery BLOCKS
    remote_refs_timeout: 10         # seconds per git ls-remote attempt (1–300)

  security_review:                  # absent → defaults; declared → replaces defaults, keeps minimum
    always_when:
      paths: ["auth/**", "**/migrations/**"]
      files: ["package-lock.json", "Dockerfile", "*.env.example"]
      labels: ["security", "auth", "data"]

  # ── Routing (runtime) ─────────────────────────────────────
  profiles:                         # overlay on DEFAULT_PROFILES
    cheap_coder:
      primary: "codex:openai/gpt-6-luna high"
      fallback: "claude:anthropic/claude-sonnet-5 high"
  routing:
    strategy: fixed                 # fixed | measured
    jev:
      mode: disabled                # disabled | shadow
      model: jev-latest
      timeout_seconds: 3
  resolve:
    # effort: high                  # low | medium | high | max; explicit value disables automatic escalation
  allowed_commands:
    test: python3 -m unittest discover -s tests  # one exact command
    verify:                         # exact prefixes a stage may extend with arguments
      - python3 scripts/validate-package.py
      - python3 -m unittest
    timeout_seconds: 600            # command timeout of every configured check; default 600
    check_timeouts:                 # per check, overriding timeout_seconds for that check only
      python3 -m unittest: 2400
  ci:
    policy: strict                  # strict | parallel (GitHub only); --ci-policy overrides
    timeout: 900                    # seconds the parallel CI gate waits for one SHA
    # required_checks:               # optional names; an app ID can disambiguate a check
    #   - build
    #   - name: integration
    #     app: 15368
  docker:
    host_socket_access: false       # true grants docker_host without asking (see routing.md)
  execution:                        # how deep the cycle goes; not model routing
    profile: standard               # prototype | standard | full | hotfix | custom
    # objective: merge_ready        # local_change | verified_change | merge_ready
    # stages:
    #   security: required          # disabled | auto | enabled | required

  # ── Orchestration ─────────────────────────────────────────
  orchestration:
    mode: auto                      # auto | single_agent | claude_codex

  # ── Calibration (experimental, paired review only) ────────
  calibration:
    profiles:
      reviewer_a: { provider: anthropic, model: claude-sonnet-5, effort: high }
      reviewer_b: { provider: openai, model: gpt-6-sol, effort: high }
```

## `.code-cycle.yml` reference

All keys live under `code_cycle`. `run_cycle.py` **refuses any key not in this table**, by name and before dispatching anything, so a typo such as `profles` can't silently run on defaults. It reads `repository`, `profiles`, `routing`, `issue_review`, `ci`, `docker`, and `execution` itself. It recognises the other keys and leaves them to the component that owns them.

| Key | Type / values | Default | Read by |
|---|---|---|---|
| `issue_provider` | `github` · `plane` · `jira` | inferred only as GitHub, from a numeric ID on a GitHub host | `cc-provider-bootstrap` |
| `code_host` | `github` · `bitbucket` | inferred from `origin` | `cc-provider-bootstrap` |
| `issue.project` | string | — | `cc-provider-bootstrap` |
| `issue.selector` | string | — | `cc-provider-bootstrap` |
| `repository.selector` | `owner/name` or `workspace/repo` | inferred from `origin` (skills); **required** by `cc-stats` and by `run_cycle.py` without `--repo` | bootstrap, `run_cycle.py`, `cc-stats` |
| `repository.default_branch` | branch name | remote default (`origin/HEAD`) | bootstrap, `run_cycle.py` diff signals |
| `worktree_dir` | non-empty relative path within the repository | `.worktree` | orchestrator skills and `run_cycle.py` stage prompts |
| `worktree.setup` | ordered list of steps, each a `copy` or a `run`; see [Worktree setup](#worktree-setup) | unset: a missing Compose `env_file` with a tracked template is proposed once | `run_cycle.py` (`scripts/worktree_setup.py`). A runtime older than #589 rejects this key as unknown |
| `worktree.review_clone_local_files` | boolean | `false`: a local file never reaches a review, rereview or verify clone | same as `worktree.setup`; effective only as the base branch declares it |
| `verification.cache_ttl` | duration, e.g. `7d` | `7d` | `cc-provider-bootstrap` |
| `verification.recheck_on_failure` | boolean | — | **not read**: a live provider failure always forces a recheck |
| `profiles.<name>.primary` | target string | `DEFAULT_PROFILES` | `run_cycle.py`, `cc-orchestrator` |
| `profiles.<name>.fallback` | target string | `DEFAULT_PROFILES` | `run_cycle.py`, `cc-orchestrator` |
| `routing.strategy` | `fixed` · `measured` | `fixed` | `run_cycle.py` |
| `routing.jev.mode` | `disabled` · `shadow` | `disabled` | `run_cycle.py` |
| `routing.jev.model` | `jev-latest` · `jev-x.y.z` (`typesafe-ai/jev` → `jev-latest`) | `jev-latest` | `run_cycle.py` |
| `routing.jev.timeout_seconds` | number, > 0 and ≤ 10 | `3` | `run_cycle.py` |
| `resolve.effort` | `low` · `medium` · `high` · `max` | primary resolve uses `high`; an explicit value disables automatic escalation | `run_cycle.py` |
| `allowed_commands.test` | one exact command string; wildcards and shell operators are refused | unset: no stage may run tests | `run_cycle.py`; the command table of implementation and resolution, and of review and rereview inside their disposable clone ([host permissions](host-permissions.md)) |
| `allowed_commands.verify` | non-empty list of exact command prefixes; a stage may append arguments. Wildcards, variables, shell operators, a bare interpreter or shell, inline code (`python3 -c`, `node -e`) and launchers without a target (`npx`, `npm run`) are refused | unset: no verification command | same as `test`. A runtime older than #142 rejects this key as unknown |
| `allowed_commands.timeout_seconds` | positive integer number of seconds; zero, negative, fractional, boolean and non-numeric values are refused | `600` | `run_cycle.py`; the hook and the dispatch environment of every Claude stage ([Verification timeouts](#verification-timeouts)). A runtime older than #377 rejects this key as unknown |
| `allowed_commands.check_timeouts` | mapping from a check to its timeout, same value rule. A key is `configured-test`, the exact `test` command, `verify:<entry>` or the exact `verify` entry; any other key is refused | unset: every check uses `timeout_seconds` | same as `timeout_seconds` |
| `ci.policy` | `strict` · `parallel` | `strict` | `run_cycle.py`, both orchestrators |
| `ci.timeout` | whole seconds, 1 to 86400 | `900` | `run_cycle.py` and the orchestrators' `ci_gate.py` call, under `parallel` |
| `ci.required_checks` | optional list of check names (`string` or `{name, app}` with a non-negative GitHub app ID) | unset: read branch protection/rulesets; if a GitHub plan blocks those reads, use the exact SHA's reported check runs | `run_cycle.py`, `ci_gate.py` and the parallel orchestrators |
| `docker.host_socket_access` | boolean | `false`: a stage that needs Docker asks first. `true` authorizes the `docker_host` grant in advance for both of its scopes. On Linux both native sandboxes open every reachable Unix socket; the grant also allows persistent writes to the resolved `DOCKER_CONFIG` directory (`~/.docker` by default), which can hold contexts, plugins and credential-helper settings. A path equal to or containing the user's home directory is refused. Claude's command hook still limits Docker to the listed Compose commands. A runtime `docker build` probe checks socket access and Buildx state writes inside the selected sandbox before Docker-dependent checks run | `run_cycle.py` (sensitive grants) |
| `issue_review.mode` | `auto` · `off` | `auto` | `run_cycle.py`, both orchestrators |
| `execution.profile` | `prototype` · `standard` · `full` · `hotfix` · `custom` | `standard` | `run_cycle.py`; see [Execution profiles](#execution-profiles) |
| `execution.objective` | `local_change` · `verified_change` · `merge_ready` | the profile's | `run_cycle.py` |
| `execution.stages.<stage_id>` | `disabled` · `auto` · `enabled` · `required` | the profile's | `run_cycle.py` |
| `review.trusted_authors` | list of provider logins | empty (recovery blocks); `cc-provider-bootstrap` proposes the authenticated login when absent | `cc-initial-review`, `cc-rereview`, `cc-resolve-comments` |
| `review.remote_refs_timeout` | whole seconds, 1 to 300 | `10` seconds per `git ls-remote` attempt | isolated review and reroute remote-ref inspection |
| `security_review.always_when.paths` | glob list | built-in defaults | review and resolution skills (`scripts/security_gate.py`) |
| `security_review.always_when.files` | filename glob list | built-in defaults | same |
| `security_review.always_when.labels` | label terms, matched by meaning | built-in defaults | same |
| `orchestration.mode` | `auto` · `single_agent` · `claude_codex` | `auto` | `cc-orchestrator` |
| `calibration.profiles.<alias>.provider` / `.model` / `.effort` | strings | — | `cc-orca-orchestrator` with `paired_review=true` |
| `recovery.secret_paths` | glob list, added to the versioned defaults (never removes one) | none | recovery checkpoints (`scripts/recovery_checkpoints.py`); see [Recovery checkpoints](recovery-checkpoints.md#secrets) |

A configuration file that exists but can't be read (bad YAML, PyYAML missing, wrong shape) **stops** `run_cycle.py`. It never falls back to the defaults. Use `--no-config` to run on the defaults deliberately.

### Providers and repository

`issue_provider` and `code_host` are independent, even when both are GitHub. Plane and Jira are never guessed from an identifier's shape. When either value stays ambiguous, the cycle stops with `BLOCKED` before creating a branch, commit, comment, or PR. See [Providers](provider-contract.md).

`repository.default_branch` is also the base the runtime diffs against to record [pre-routing signals](telemetry.md#what-is-recorded). Without it, the remote's default branch is used.

### Persistent worker worktrees

`worktree_dir` names the repository-relative base directory for persistent
worker worktrees created or requested by the toolkit. It defaults to
`.worktree`; a stage prompt receives its resolved absolute path. The default
directory is ignored by Git. If you override it, add the selected directory to
the repository's `.gitignore` too. The setting does not relocate disposable
review clones, which remain outside the repository. Orca-managed worktrees use
Orca's managed location because its current CLI does not expose a caller-chosen
base directory; see [Orca workflows](workflows.md#cc-orca-orchestrator).
Implementation workflows use a task-specific linked worktree by default.
`workspace=current` is a per-invocation opt-out for the current checkout; it is
not persisted in repository configuration. An active linked worktree is reused
only when its branch contains the exact, delimited work-item identifier or its existing change request links the same work item.

### Worktree setup

A task worktree and a disposable review or verification clone hold tracked
files only. A project that needs an ignored file, such as `.env`, declares how
to prepare such a checkout:

```yaml
code_cycle:
  worktree:
    setup:
      - copy: .env.example        # a tracked template of the checkout itself
        to: .env
      - copy: config/local.json   # a file of your own checkout
        source: local
      - run: npm ci
        stages: [implement, resolve]
        timeout_seconds: 900
```

The runtime runs the steps in order, once per created worktree or clone, before
the agent starts. The agent never runs them. They apply to `implement`,
`resolve`, `review`, `rereview` and `verify`; `stages` narrows one step. A
checkout you chose with `--workspace current` is yours and is not set up. Orca
workers are not set up either: they run where Orca places them.

| Step key | Values | Default |
|---|---|---|
| `copy` | repository-relative path of the file to read | — |
| `to` | repository-relative destination | required for a template; the same path for a local file |
| `source` | `template`: a file tracked in the checkout being set up. `local`: a file of the main checkout, the one `git worktree list` shows first | `template` |
| `run` | one command on a single line. It is split into arguments and run without a shell, in the checkout's root. On Windows the command line is passed as written, so a path keeps its backslashes | — |
| `timeout_seconds` | whole seconds, 1 to 3600, for a `run` step | `600` |
| `stages` | non-empty list of `implement`, `resolve`, `review`, `rereview`, `verify` | all five; `implement` and `resolve` for a local file without the opt-in below |

A path that is absolute, leaves the repository, crosses a symbolic link or
names `.git` is refused. An unknown key or stage stops `run_cycle.py` before
any stage is dispatched. `--dry-run` shows every step and its stages in the
[execution plan](execution-plan.md).

**Copies never overwrite and never reach a commit.**

- An existing destination is kept as it is, whoever created it.
- A destination Git already ignores is copied with no further change.
- A destination Git does not ignore is added to the clone's own
  `.git/info/exclude`. A linked worktree shares that file with your main
  checkout, so there the step is refused with its cause; add the destination to
  `.gitignore`.
- A destination that is a tracked file is refused.
- A copied file is ignored, so it is no stage change and `git add -A` does not
  stage it. If it is staged with `git add -f` and committed, the push is
  refused: `publication.py` and the stage's `git push` check every commit
  `origin` does not hold yet, and stop naming the file and the commit, never the
  contents.

**Local files and review clones.** A `source: local` file can hold secrets. It
reaches `implement` and `resolve` worktrees only. To send it to review, rereview
and verify clones too, opt in:

```yaml
code_cycle:
  worktree:
    review_clone_local_files: true
    setup:
      - copy: .env
        source: local
```

The code under review runs in that clone and can read the file, so opt in only
for files a reviewed branch may see. The opt-in and its local-file steps take
effect only as the base branch declares them. The runtime reads that
declaration from Git (`origin/HEAD`, then `main` or `master`), never from the
working tree. `repository.default_branch` does not name that branch here: the
configuration the cycle loaded can be the reviewed branch's own, which could
name itself. When the base is called something else and `origin/HEAD` is not
set, nothing is trusted and you are asked; `git remote set-head origin --auto`
sets it. When the branch under review adds the opt-in or changes the file list,
or the base cannot be identified, no local file is copied until you consent to
that exact list, for the cycle or for the repository. A changed list asks
again. Base-branch trust for the other configuration keys is tracked in
#666.

A path that starts with `:` is refused when the configuration is read, because
Git reads a leading colon as pathspec syntax and could not check that file.

**Commands ask first.** A `run` step runs with your privileges, outside the
stage sandbox. It runs only after a consent bound to its exact text; a changed
command asks again. The decision for `implement` and `resolve` worktrees is
separate from the one for review clones, where the command can run code of the
branch under review. Deny skips the step and the stage continues. Files a
command creates are not managed by the setup: make sure Git ignores them.

**Without `worktree.setup`.** The runtime reads the Compose files at the root
(`compose.yaml`, `compose.yml`, `docker-compose.yaml`, `docker-compose.yml`) and
those the configured test and verify commands name with `-f`. When a required
`env_file` is missing and a tracked template exists beside it (`.example`,
`.sample`, `.dist`, `.template` or `.defaults`), it proposes the copy in one
question. A repository answer, allow or deny, is reused in later cycles.
Declaring `setup`, even as an empty list, turns the proposal off.

**Consent.** Every setup question offers this cycle, this repository or deny,
never forever. Without a terminal the cycle stops with `permission_required`
before the stage starts and lists the question; answer it with
`--grant <id>=cycle|persistent|deny` on the next run. Stored answers appear in
the consent store and can be revoked like any other
([Host permissions](host-permissions.md#worktree-setup-decisions)).

**Failures.** A step that fails stops the stage before the agent starts. The
dispatch is recorded as not started with error code `precondition`, and its
`worktree_setup` evidence names the step, its exit code and its output. The output is
redacted: known credential shapes and every value of a copied local file are
removed. File contents never appear in evidence, prompts or logs.

**Executor deny rules.** The setup can create a file the agent still cannot
read. When Claude's own settings deny it (`permissions.deny` with `Read(...)`,
or `sandbox.filesystem.denyRead`, such as `**/.env*`), the stage is told the
rule and the settings file that holds it, and a check that needs the file stays
`not_verified` with that cause. No sandbox grant is offered, because none can
lift an executor rule: change the rule in the executor's settings. Detection
covers files the setup handles; general deny-rule detection is tracked in #675.

### Provider health cache

`cc-provider-bootstrap` caches a successful read-only check per provider and scope for `verification.cache_ttl` (default 7 days). A cache entry is reused only when provider, scope, capabilities, and configuration still match. A live failure invalidates the affected entry and forces a recheck. The cache lives outside the repository (see [Local files](#local-files)) and stores no tokens or response bodies.

### Profiles and routing

Target format: `executor:provider/model effort`, where executor is `codex`, `claude`, or `orca`. Profile names: `cheap_coder`, `deep_coder`, `reviewer`, `senior_reviewer`, `security`, `coordinator`, `auxiliary_tool`, `cheap_tool`. Models you declare here are also added to telemetry's accepted model set for this repository.

Defaults, role rules, fallback behaviour, strategies, and Jev are explained in [Routing and models](routing.md). To see the effective profiles or write this block with a preset, use [`cc-profile-config`](skills.md#cc-profile-config).

### Execution profiles

An execution profile states how deep a cycle goes; an objective states the outcome it must reach; a stage policy adjusts one stage. They are separate from each other and from the model routing [profiles](#profiles-and-routing), which they never read or change. `run_cycle.py --dry-run [--json]` prints the resulting [execution plan](execution-plan.md) without running anything.

```yaml
code_cycle:
  execution:
    profile: full                   # prototype | standard | full | hotfix | custom
    objective: merge_ready          # local_change | verified_change | merge_ready
    stages:
      security: required            # disabled | auto | enabled | required
```

**Profiles.** `standard` is the current cycle and the default: with no new configuration, the plan records `standard` and the current stage order, policies, and side effects. `prototype` is fast local output. `full` applies every applicable declared control at greater depth, without repeating an unchanged review. `hotfix` reproduces the defect, makes the minimal change, and runs a focused regression, with no exception to security or review. `custom` starts from `standard` and applies explicit stage policies.

| Stage | `prototype` | `standard` | `full` | `hotfix` | `custom` |
|---|---|---|---|---|---|
| `issue_review` | auto | auto | required | auto | auto, configurable |
| `implement` | required | required | required | required | required, configurable |
| `verify` (within `implement`) | required | required | required | required | required, configurable |
| `review` | disabled | required | required | required | required, configurable |
| `security` (within the reviews) | auto | auto | required when it applies | auto | auto, configurable |
| `resolve` | auto | auto | auto | auto | auto, configurable |
| `rereview` | auto | auto | auto | auto | auto, configurable |

A row is not a dispatch: `verify` runs inside the implementation and `security` inside the reviews, as each plan entry's `embedded_in` records. `resolve` runs only for concrete findings or failed checks. `rereview` runs only after changes that invalidate the review's evidence, in every profile including `full`: a clean review without later changes is not repeated, and open findings without fixes keep their blocks instead of being reviewed again.

**Stage policies.**

| Policy | Meaning |
|---|---|
| `disabled` | Do not request the stage. When that contradicts an obligation of the profile or objective, or a stage that depends on it, the plan is refused with the conflict. A conditional obligation, such as the security rule, stays in the plan; if it later applies, the plan is invalid rather than the obligation void. |
| `auto` | Decide by deterministic rules on the available signals. Unknown risk is never read as no risk: a condition that needs the change stays `pending`. |
| `enabled` | Schedule the stage when it applies. Its unavailability is recorded; it creates no obligation of success. |
| `required` | When the stage applies, require its result and evidence. A missing tool or an inconclusive result does not satisfy it. |

**Objectives.** `prototype` defaults to `local_change`; every other profile to `merge_ready`.

| Objective | Verification | Review | CI | Merge | Publication |
|---|---|---|---|---|---|
| `local_change` | per stage policy | not required | not required | not required | none |
| `verified_change` | required | required | may run, not required | not required | change request |
| `merge_ready` | required | required | required for the reviewed SHA | never automatic; stays an explicit human merge | change request |

An objective adds obligations: publishing a `prototype` with `--objective merge_ready` makes its review required, and the plan records the objective as that policy's source. Conflicting explicit objectives in the repository and invocation are refused, including `--local-only` against a configured publication objective; agreeing selections are accepted.

**Precedence.** Settings resolve in layers: compatible defaults, profile, repository (`.code-cycle.yml`), invocation. A later layer replaces an earlier one, and the plan lists each effective value with its source and the values it replaced. Two different values in one layer, such as `--issue-review off` with `--stage issue_review=auto`, or `--local-only` with `--objective merge_ready`, are refused rather than one silently winning. Obligations are monotonic: an override may add one but never remove one. Lowering a `required` stage of `prototype`, `standard`, `full`, or `hotfix` is a conflict (use `custom`), and no profile may lower what the objective or a declared `--security-sensitive` requires. Every conflict is reported, with its source, before any effect.

| Key or flag | Layer | Stage or control | Policy it sets |
|---|---|---|---|
| `code_cycle.issue_review.mode` (`auto`\|`off`) | repository | `issue_review` | `auto` \| `disabled` |
| `--issue-review auto\|off` | invocation | `issue_review` | `auto` \| `disabled` |
| `code_cycle.ci.policy` (`strict`\|`parallel`) | repository | `ci` control | timing of the gate, not whether it runs |
| `--ci-policy strict\|parallel` | invocation | `ci` control | timing of the gate, not whether it runs |
| `--local-only` | invocation | objective | selects `local_change` |
| `code_cycle.execution.objective` / `--objective` | repository / invocation | objective | selects the objective |
| `code_cycle.execution.profile` / `--execution-profile` | repository / invocation | profile | selects the base profile |
| `code_cycle.execution.stages.<stage_id>` / `--stage STAGE=POLICY` | repository / invocation | one stage | `disabled`\|`auto`\|`enabled`\|`required` |
| `--from` / `--continue` | invocation | resume start point | not a policy: the stages before it are `not_applicable`, with the resumed run as provenance |

The configurable stages are `issue_review`, `implement`, `verify`, `review`, `security`, `resolve`, and `rereview`. `ci` and `merge` are controls, not stages: `--stage ci=…` is refused, and nothing makes a merge automatic. An unknown key, stage, profile, objective, or policy stops the run by name.

The native driver executes the resolved plan for all five profiles. A requested
profile is never replaced by `standard`. Stage overrides cannot remove mandatory
checks, security requirements, publication guarantees or human review.
`--publish-prepared [SHA]` is an invocation-only upload action for a verified
candidate from a local-only resolution. The optional SHA records authorization
for the inspected candidate. Repeating the action without a SHA requires the
existing matching authorization. See [runtime workflows](workflows.md#runtime-driver-run_cyclepy).
Repeat `--local-only` with `--from resolve --pr <id>` to reverify or supersede
a resolution candidate before publication.

`local_change` from `--objective` or the file applies the local-only workspace
requirements (`--cwd` linked worktree and `--workspace current`) and stops before
merge readiness. `verified_change` stops after verification and a clean review
with terminal status `HUMAN_INTERVENTION` and `stop_reason: approved`, including
after verification-only resume. It does not run the merge-readiness CI gate;
`merge_ready` also requires the reviewed SHA's CI gate. `--dry-run` prints the
same plan without effects. No additional configuration key or resume start point
is needed for verification-only recovery; see [Verification](verification.md).

### Issue review

`issue_review.mode: auto` (the default) makes a new `run_cycle.py`, `cc-orchestrator`, or `cc-orca-orchestrator` cycle review its work item with `cc-issue-review` before implementing it, except a task declared trivial and not security-sensitive. `off` keeps the original flow. `--issue-review`, or `issue_review=auto|off` in an orchestrator invocation, overrides it for one run. Only a confirmed `READY` reaches implementation. See [Review lifecycle → Issue review](review-cycle.md#issue-review-before-implementation).

Issue review's GitHub network grant does not grant stored credentials. Codex
denies `~/.config/gh` in this non-publishing role. Claude ordinary issue review
keeps its normal tooling; if registry domains or a Docker grant enable its Bash
sandbox, that sandbox also denies the gh store. No configuration is needed to
review a private GitHub issue: before every issue-review dispatch the runtime
reads the work item with its own credentials and gives the stage a read-only
[issue snapshot](provider-contract.md#runtime-issue-snapshot) instead. What the
snapshot does not serve is the stage's own related-work searches (`gh issue
list`, `gh pr list`, `gh search`): they are reported as unavailable and do not
block `READY` on their own. A project that wants those searches can still set
`code_cycle.user_choices.credential_reads: ["~/.config/gh"]` in the trusted
project configuration; that exception exposes the whole gh store to every
sandboxed non-publishing stage, not only issue review, and does not authorize
publication. See [credential-read exceptions](dependency-preparation.md#credential-read-exceptions).

### CI policy

`ci.policy` decides how a cycle treats the code host's checks. `strict`, the default, is the original serial flow: the implementation and each resolution wait for their pushed head's checks, and a review approves only once they passed. `parallel` starts the review while the checks run, sends a review that requests changes to resolution at once, and approves a clean review only after the runtime's one CI gate saw every required check of that same SHA pass. Parallel mode never disables CI; it removes the time spent waiting for it before any useful work can start.

```yaml
code_cycle:
  ci:
    policy: parallel
    timeout: 1200
```

`--ci-policy strict|parallel` overrides the file for one `run_cycle.py` run, and `ci_policy=strict|parallel` for one orchestrator invocation; `--ci-timeout` overrides `ci.timeout`. When neither override nor file value is present, the built-in policy is `strict`. The execution plan records the effective policy and whether it came from the invocation, repository configuration, or built-in default. Every reviewer instruction, retry, detached launch, and resume uses that effective value. `parallel` reads GitHub checks and rulesets, so it is refused for another `code_host`, which keeps `strict`. See [Review lifecycle → CI policy](review-cycle.md#ci-policy) and [the execution-plan contract](execution-plan.md#executionplan-version-3).

`ci.required_checks` declares the checks the gate must pass in both
`run_cycle.py` and the standalone `ci_gate.py` used by the orchestrators.
Entries may be
plain names or mappings with `name` and an optional GitHub app ID in `app`.
When unset, the gate reads branch protection and rulesets. A plan-level 403
from those endpoints falls back to check runs reported for the exact reviewed
SHA; other read failures remain `CI_UNREADABLE`.

### Review

`review.trusted_authors` controls which comments can create or advance recovered findings. When it is absent, `cc-provider-bootstrap` adds the authenticated code-host login to the configuration it proposes, and writes it only on confirmation. An existing list is never changed. See [Review lifecycle → Trusted authors](review-cycle.md#trusted-authors).

`review.remote_refs_timeout` sets the timeout for each configured-remote ref inspection. It defaults to 10 seconds and accepts whole seconds from 1 through 300; invalid values stop configuration loading with an error. A timeout or transient connection failure is retried up to three times, with 250 ms and 500 ms delays. Authentication failures are reported separately and are not retried. At the maximum timeout, one URL can take up to 15 minutes and 0.75 seconds to fail; inspection time adds across every configured URL and across the before-review and after-review checks. Unexpected inspection errors use the safe `remote_refs_inspection_failed` detail. Failures keep the existing `review_workspace_isolation` stop reason and use named details such as `remote_refs_timeout` and `remote_refs_auth_failed`. See [Role workspace policy](role-workspace-policy.md).

### Allowed commands

On a GitHub cycle (`code_host` and `issue_provider` both GitHub), every native Claude stage starts with a command table and a validation hook ([Host permissions](host-permissions.md)). `allowed_commands.test` and `allowed_commands.verify` authorize verification in advance: implementation and resolution in their worktree, review and rereview inside their disposable clone. Other operations enter the consent flow rather than ending the stage `BLOCKED` just because they are outside the table. An unanswered essential request stops with `permission_required` and the exact options **this cycle / this repository / forever / deny**. The permission record includes the exact operation, stage role, pattern, reason, risk, pros, cons and alternative.

Configured-check grants reuse the same underlying argv across ordinary env,
RTK and `$TMPDIR` redirect variants. Regex grants can authorize a reusable
normalized command family after positive/negative example validation and user
approval. Compound commands request interpreter consent with per-segment
guards; a regex additionally needs explicit `compound: true` approval to match
shell source. Invalid edited answers show the reason and ask again without
saving authorization. See [reusable command consent](host-permissions.md#reusable-command-consent-439)
for matching, edited answers, persistence, limits and refusal layers.

Command answers reuse `ConsentStore` outside the checkout. `--grant command_<sha256>=cycle|persistent|forever|deny` answers a previously shown question; `persistent` means this repository. A cycle grant reaches retries and dispatches of the same cycle ID; a repository grant also reaches later issues, and a global grant reaches other repositories. A global grant never covers `review` or `rereview`, which judge untrusted changes: their questions offer only this cycle, this repository or deny, `forever` is refused for them, and a stored global entry for those roles is ignored. An exact grant, an allow or a deny, holds in every stage role (`implement`, `resolve`, `review`, `rereview`, `verify`): its identity is the arguments, working directory and Compose digest, never the role that was asked, and entries stored before this rule with any role still match. When stored decisions of different roles disagree about one operation, the narrower source wins (this run, this cycle, then the repository) and, at equal precedence, a denial wins whatever the order of the entries; a later answer replaces an opposite one of another role, including a run-only one (the replaced entry stays in the revocation audit trail). Exact grants include the arguments, with the configured-check variants and verified per-dispatch path normalization described above. Separately approved regex grants can generalize normalized command text, including interpreter code; concrete guards still run on each command. A grant does not change direct Git/GitHub argument, publication or workspace guards, foreground execution, redirect rules or the external sandbox.

A denied operation is skipped. A linked check is `unverified` with conclusion `not_verified`; denial never creates a pass. Structured `permission_effects` entries name the exact `command`, whether it is `essential`, and affected `check_ids`. Only an essential denial stops with `HUMAN_INTERVENTION`, naming the decision. An accessory inspection does not stop completed work, and a command from `allowed_commands.test` or `allowed_commands.verify` is never essential: a declined one stays `unverified` and the cycle ends `VERIFICATION_INCOMPLETE` naming it. A Docker check also needs `docker_host` first ([Declared Docker checks](verification.md#declared-docker-checks-and-declined-checks)). List and revoke with `python3 scripts/consent_control.py list|revoke --repo owner/repo --executor claude`; revocation takes effect before the next stage. Supply `--grant-id command_<sha256>` to revoke, and `--global` for a global entry.

After a refusal the runtime adds its own record to the stage's result: `permission_outcomes` (one entry per refused command with its `grant`, `command`, `answer`, `essential`, affected `checks` and, for `implement` and `resolve`, the runtime's `class`, `rule`, `operation` and `stage`), `reconciliation` when a publishing stage reported `BLOCKED` ([#364](role-workspace-policy.md#a-publishing-stage-that-reported-blocked-after-a-verified-publication-364)) and, for an essential denial, `stop_reason` and `essential_permission`. Only the runtime writes these keys. Before a role's result contract judges the result, the runtime removes them and keeps them in the cycle journal as `permission_outcome` rows, so a closed contract such as the issue review's still validates and branches on the agent's own status. A value an agent puts under one of these names is set aside as `agent_<key>`, never becomes part of the record, and a closed contract still rejects it. When the result is valid, a stop that follows from its status (for example `needs_refinement`) lists the refused commands as warnings in the stop report and not as the stop reason; an essential denial still names its command.

Cycle revocation requires both `--cycle-id <id>` and `--task-id <work-item>`. A revoke with no matching stored decision fails and names the searched scope. It never silently reports that a global or cycle decision was removed from the repository scope.

Sensitive-operation consent (#457) replaces PA-25 to PA-29 and the publication part of PA-31. Risky Git ref operations offer this cycle or deny only, bound to the resolved remote, exact ref and old/new SHAs. A changed binding asks again. The publication audit records matching moves as authorized and reports unmatched observed moves. It observes the cycle branch, base branch and protected branches; tags and other refs remain outside its coverage. Credential reads use recorded exact consent under #457. Implement and resolve use normal scopes; review, rereview, verify, issue_review, security and coordinate require fresh cycle-scoped consent for the exact role and store, never inherited from another role or authorized by a pattern, repository or global grant. Only the approved store is removed from sandbox deny-read rules. `gh auth token` remains guarded. Every access stays audited. Git configuration edits warn that later allowed commands can execute programs and that linked worktrees share the common Git directory with the main repository. Publication without a confirmed sandbox asks with an explicit warning; configured verification remains #291. Real host, OS, infrastructure and provider limits remain failures with their observed cause. PA-30 is a role contract alongside PA-14: forever grants never reach review or rereview. See [sensitive operation consent](host-permissions.md#sensitive-operation-consent-457).

Interpreter internals still depend on external isolation; operation consent does not remove host or OS restrictions.

Before resolving Git ref bindings, the runtime asks for separate cycle-only,
role-bound consent to host-side inspection. Selected repository configuration
may execute programs or contact endpoints outside the stage sandbox. That
consent authorizes inspection only; the ref operation then needs its own
resolved consent. Push exceptions (other remotes, URL operands, inferred
destinations, tag-publishing flags, tags, other refs and executing options)
use the same flow, never regex grants; the warning
discloses publication-audit coverage limits. Git-config consent discloses that
the sandbox write exception permits the whole approved file and that later
host-side Git commands also load its settings.
Literal Git URL rewrites (`url.*.insteadOf` and `url.*.pushInsteadOf`, with
case-insensitive section/key names) are applied during binding inspection, so
the recorded identity names the effective push endpoint.

Exact operation records carry optional `sensitive` metadata: the warning,
approved stores, cycle/role restrictions and resolved ref movements. Legacy
generic grants are not upgraded into sensitive approvals. The publication
audit exposes matching moves in `authorized_changes`; allowed hook accesses
are recorded as `permission_execution` / `authorized_operation` journal events.

### BasedPyright

`pyrightconfig.json` scopes BasedPyright to `scripts/`, adds that directory to
module resolution, and uses `basic` type checking. Its baseline at
`.basedpyright/baseline.json` records existing diagnostics, so new diagnostics
fail the check while existing ones do not. The repository's
`allowed_commands.verify` entry runs `basedpyright`; to intentionally add
diagnostics to the baseline, use `basedpyright --writebaseline` and review the
baseline diff. Fixed diagnostics are removed from the baseline automatically.

The current baseline is checked in CI in lock mode, so CI fails if resolved
diagnostics have not been removed from the baseline. Update it locally by
running `basedpyright` after fixing diagnostics, then commit the resulting
baseline change.

### Verification timeouts

A configured check (`allowed_commands.test`, each `allowed_commands.verify` entry) used to have one fixed 600 s limit. Three limits are now distinct:

| Limit | Set by | What it bounds |
|---|---|---|
| Command timeout | `allowed_commands.timeout_seconds` (default `600`) and `allowed_commands.check_timeouts` (per check, wins for that check only) | How long one configured check may run. The hook requires an explicit Bash `timeout` of at least this many milliseconds for that check; a lower one is refused with `verification_timeout`. A Bash call that sets no timeout is unaffected |
| Bash-call timeout | derived: the longest of the project value and every per-check value | `BASH_DEFAULT_TIMEOUT_MS` and `BASH_MAX_TIMEOUT_MS` of a Claude stage, so the executor never cuts a configured check short. A non-verification command is not otherwise changed |
| Stage deadline | `--timeout`, else the executor's default of 6 hours | The whole stage. The checks of one stage run one after another, so their command timeouts must add up to no more than it |

```yaml
code_cycle:
  allowed_commands:
    test: python3 -m unittest discover -s tests
    verify: [basedpyright]
    timeout_seconds: 900
    check_timeouts:
      python3 -m unittest discover -s tests: 2400   # or configured-test: 2400
      basedpyright: 1200                            # or verify:basedpyright: 1200
```

With none of these keys nothing changes: every check keeps 600 s, the environment keeps `600000` ms, and a short `--timeout` is not a new refusal. As soon as any timeout is configured, `run_cycle.py` checks the sum against the stage deadline when it loads the file and again with the run's `--timeout`, and refuses a configuration that does not fit with a message that names the first check that overflows (`the command timeout of check verify:basedpyright (7200 s) does not fit the stage deadline of 3600 s: the configured checks need 7800 s together`), instead of cutting it at run time. A large value hides a hung command until it expires; the stage deadline and the cycle budget still bound it. An override replaces the value of its own check only, and never removes or weakens a required check.

A check that exceeds its timeout is never a pass. The verification plan records it `unverified` with cause `time_limit` and the limits in its evidence (`limit_seconds` for the stage, `check_timeout_seconds` for the check), a required check in that state keeps the conclusion at `not_verified`, and the cycle cannot end `READY_FOR_MANUAL_MERGE` ([Verification](verification.md)). A Codex stage runs under its own per-command limit, which these keys cannot raise; that is a real limit of the executor ([capability parity audit](capability-parity-audit.md), PA-33).

**Upgrading.** A cycle that used to run tests through a stage's inherited permissions now needs `allowed_commands.test` or `allowed_commands.verify`. A runtime older than this change refuses `verify` as an unknown key, so update the runtime before adding it.

### Security review rule

`security_review.always_when` names paths, files, and labels that **always** trigger `cc-security-review`, whatever a reviewer concludes. A reviewer can add an audit but never remove one the rule fired.

Built-in defaults, used when the block is absent:

| Kind | Defaults |
|---|---|
| paths | `auth/**`, `middleware/**`, `migrations/**`, `routes/**` (at the root and at any depth), `**/Policies/**`, `**/policies/**` |
| files | `package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `composer.lock`, `requirements.txt`, `poetry.lock`, `Gemfile.lock`, `go.sum`, `Cargo.lock`, `Dockerfile`, `docker-compose*.yml`, `*.env.example` |
| label terms | security, auth, authz, authentication, authorization, permission, privacy, data, secret, credential, dependencies |

A declared `paths`, `files`, or `labels` list replaces the corresponding default list. The mandatory minimum below is always added to declared path and file lists; it cannot be disabled or excluded. Other defaults remain replaceable. An absent or empty configuration keeps the built-in defaults and the minimum.

The mandatory minimum is the shared baseline applied by `scripts/security_gate.py` and every review skill. Skills are installed without `docs/`, so `cc-initial-review`, `cc-rereview`, `cc-resolve-comments` and `cc-provider-bootstrap` each carry the same table in a *Mandatory security minimum* section; `validate-package.py` keeps those copies identical and a test keeps them equal to the script constants:

| Group | Paths and files |
|---|---|
| CI and automation | `.github/workflows/**`, `.github/actions/**`, `.gitlab-ci.yml`, `bitbucket-pipelines.yml` |
| Secrets and keys | `.env`, `.env.*`, `*.pem`, `*.key`, `id_rsa*`, `id_ed25519*` |
| Agent and toolkit configuration | `.code-cycle.yml`, `AGENTS.md`, `CLAUDE.md`, `.claude/**`, `.codex/**`, `.agents/**`, `opencode.json*` |

When a mandatory path or file also matches a declared project rule, the audit runs once and reports that changed path once. Labels stay project-configurable. This gate determines whether the audit runs; severity and blocking policy are separate.

### Orchestration

`orchestration.mode` sets `cc-orchestrator`'s default mode. An explicit `orchestration_mode=` in the prompt wins. `claude_codex` requires Claude Code with `codex-plugin-cc`, and it blocks before implementation when Codex can't be used. See [Workflows → Claude + Codex](workflows.md#claude--codex-mode).

### Calibration

`calibration.profiles` names the two reviewer candidates for a paired review. Declaring them **never** starts a calibration and never changes the routing mode. See [Routing → Calibration](routing.md#calibration).

## Invocation parameters

Pass these in the prompt, for example `Use cc-orchestrator for issue 123 with max_iterations=4 lang=es`.

| Parameter | Skills | Default | Meaning |
|---|---|---|---|
| `issue_id` / `issue_number` | implement, orchestrators, bootstrap | required | Work item. `issue_number` is the GitHub alias. |
| `issue_provider` | all provider-aware skills | resolved | `github` · `plane` · `jira` |
| `code_host` | all provider-aware skills | resolved | `github` · `bitbucket` |
| `repository` / `repo` | all provider-aware skills | resolved | Repository selector |
| `lang` | every skill that publishes | resolved | Output language, e.g. `lang=en` |
| `orchestration_mode` | `cc-orchestrator` | `auto` | `auto` · `single_agent` · `claude_codex` |
| `max_iterations` | both orchestrators | `6` | Resolve + rereview rounds, ≥ 1 |
| `ci_policy` | both orchestrators | `ci.policy`, else `strict` | `strict` · `parallel`; see [CI policy](review-cycle.md#ci-policy) |
| `implementer` | `cc-orca-orchestrator` | `codex` | Agent that implements and resolves |
| `reviewer` | `cc-orca-orchestrator` | `claude` | Agent that reviews and rereviews |
| `paired_review` | `cc-orca-orchestrator` | `false` | Two blind reviewers (calibration) |
| `campaign` | `cc-orca-orchestrator` | — | Required with `paired_review=true` |
| `--json`, `--orchestration-result`, or "with the structured result" | review and resolution skills | off | Emit `ORCHESTRATION_RESULT` |
| `force=true` | `cc-provider-bootstrap` | — | Ignore the health cache and recheck |

## Output language

Published text (PR comments, thread replies, commit messages, the final response) uses one language, chosen in this order:

1. an explicit request: `lang=es`, or "review in English";
2. the language of the repository's own instructions (`AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`);
3. the language of the issue, the PR description, and existing review comments;
4. English.

Machine-readable tokens never translate: `REV-xxx`, severities, statuses, dispositions, `blocks:yes|no`, run lines, functional statuses, and JSON keys. Free-text JSON values such as `summary` follow the selected language. `cc-run` publishes no provider artefact, and its step 3 uses the language of the project documentation instead of the issue or PR. Command names, service names, ports, and paths are never translated.

## Environment variables

| Variable | Used by | Effect |
|---|---|---|
| `PYTHONPATH` | code that imports runtime modules | Optional. Add `~/.code-cycle/runtime` only when other Python code must `import` them. `run_cycle.py` and `stats.py` don't need it. |
| `CODE_CYCLE_HOME` | telemetry, calibration store | Overrides the directory holding `telemetry.sqlite` and `calibration/` |
| `XDG_CONFIG_HOME` | telemetry, calibration store (Unix) | Base for `code-cycle-toolkit/` when `CODE_CYCLE_HOME` is unset |
| `APPDATA` | same (Windows) | Base for `code-cycle-toolkit\` when `CODE_CYCLE_HOME` is unset |
| `CODEX_HOME` | Codex probe, `host_permissions.py` | Where the Codex credential (`auth.json`) and `rules/default.rules` are looked for; default `~/.codex` |
| `CLAUDE_CONFIG_DIR` | Claude stage preflight, `host_permissions.py` | Where Claude's `settings.json` and plugins are read; default `~/.claude` |
| `GH_TELEMETRY` | native stages and runtime GitHub CLI calls | Defaults to `false` when unset, disabling GitHub CLI telemetry. An explicit parent value takes precedence. |
| `GH_NO_UPDATE_NOTIFIER` | native stages and runtime GitHub CLI calls | Defaults to `1` when unset, disabling GitHub CLI update checks. An explicit parent value takes precedence. |
| `TYPESAFE_API_KEY` | Jev shadow | API key, read at call time and never stored. Without it, Jev records `unavailable`. |
| `JEV_API_KEY` | Jev shadow | Legacy fallback for `TYPESAFE_API_KEY` |

## Command-line flags

### Installers

| `install.sh` | `install.ps1` | Default | Meaning |
|---|---|---|---|
| `--agent all\|claude\|codex\|opencode` | `-Agent` | `all` | Target host |
| `--scope global\|project` | `-Scope` | `global` | User-wide or one repository |
| `--project-dir <path>` | `-ProjectDir` | current directory | Repository for project scope |
| `--force` | `-Force` | off | Replace existing installed skills |
| `--no-runtime` | `-NoRuntime` | off | Skills only |

`get.sh` and `get.ps1` take `--version` / `-Version` (`latest`, `main`, or `vX.Y.Z`; also `CODE_CYCLE_VERSION`), pass the options above to the installer, and always add `--force`.

### `run_cycle.py`

`--task` (required) · `--repo` · `--difficulty 1|2|3` (default 2) · `--verifiability auto|partial|human` (default auto) · `--security-sensitive` · `--verification available|unavailable` · `--mode production|calibration` · `--issue-review auto|off` (default `issue_review.mode`, else auto) · `--from implement|review|resolve|rereview` (default implement) · `--pr` (required by any `--from` but implement) · `--continue` · `--no-auto-resume` · `--max-iterations` (default 3) · `--ci-policy strict|parallel` (default `ci.policy`, else strict) · `--ci-timeout` (default `ci.timeout`, else 900 seconds) · `--cwd` · `--workspace task|current` (default task) · `--local-only` (requires `--workspace current`) · `--timeout` · `--detach` · `--verbose` · `--progress-interval` (default 60 seconds) · `--database` · `--config` · `--no-config` · `--execution-profile prototype|standard|full|hotfix|custom` (default `execution.profile`, else standard) · `--objective local_change|verified_change|merge_ready` (default `execution.objective`, else the profile's) · `--stage STAGE=POLICY` (repeatable) · `--dry-run` · `--json` (requires `--dry-run`). Each is explained in [Workflows → Runtime driver](workflows.md#runtime-driver-run_cyclepy).

### `ci_gate.py` (used by both orchestrators under `parallel`)

`--repo owner/name` · `--pr <number>` · `--sha <full head SHA>` (all required) · `--cwd <repository root>` (default current directory) · `--config <path>` (default `<cwd>/.code-cycle.yml`) · `--timeout` (default 900 seconds) · `--poll-interval` (default 30 seconds) · `--once` (read the checks once, never wait). It reads `ci.required_checks` from the target repository config before querying protection endpoints. It prints the gate's JSON result and exits `0` only on `CI_PASSED`. It only reads the code host. See [Review lifecycle → CI policy](review-cycle.md#ci-policy).

### `stats.py` (used by `cc-stats`)

| Flag | Default | Meaning |
|---|---|---|
| `--cwd <repo root>` | current directory | Repository whose `.code-cycle.yml` selects the telemetry |
| `--days N` | `30` | Look-back window |
| `--all-time` | off | Whole history |
| `--format markdown\|json` | `markdown` | Output format |

### `profile_config.py` (used by `cc-profile-config`)

`show | propose | write | presets` · `--cwd <repo root>` · `--config <path>` · `--preset <name>` · `--set <profile>.primary|fallback=<target|none>` (repeatable) · `--allow-cross-split` · `--confirmed` (required by `write`) · `--no-probe` · `--format markdown|json`. An explicit `--config` path may name a file that does not exist yet: `show` and `propose` use built-in defaults, while a confirmed `write` creates the file. From a linked worktree, writes target the repository's current or main worktree configuration; symlinked configuration files are followed while validating and writing. See [Routing → Changing profiles](routing.md#changing-profiles).

### `host_permissions.py` (used by `cc-host-permissions`)

`plan | apply | revert | validate` · `--host claude|codex|both` (default both) · `--yes` (required by `apply` and `revert`). Exit status `3` reports a conflict with a hand-edited entry, `2` a file it could not read. See [Host permissions → Global opt-in](host-permissions.md#global-opt-in).

### `validate-package.py`

`python3 scripts/validate-package.py` takes no flags. See [CONTRIBUTING](../CONTRIBUTING.md).

## Local files

Nothing below is written into your repository, except a project-scope installation.

| Path (Unix) | Contents |
|---|---|
| `~/.config/code-cycle-toolkit/telemetry.sqlite` | Telemetry database. See [Telemetry](telemetry.md). |
| `~/.config/code-cycle-toolkit/provider-health/` | Provider health cache |
| `~/.config/code-cycle-toolkit/calibration/` | Paired-review campaign store |
| `~/.code-cycle/runtime/` | Global runtime installation |
| `<repo>/.code-cycle/runtime/` + `.code-cycle/.gitignore` | Project runtime installation |
| `refs/code-cycle/recovery/<id>` and their objects, in the repository's Git object store | Private recovery checkpoints of writing stages; never branches or tags, never pushed. See [Recovery checkpoints](recovery-checkpoints.md). |
| `<git dir>/code-cycle-writer.lock` | The toolkit writer lock of a worktree during a writing stage |
| `<git dir>/code-cycle-writer.lock.guard` | Empty, persistent OS lock file serializing writer-lock record changes; never removed during normal operation |

On Windows, the `~/.config/code-cycle-toolkit` directory is `%APPDATA%\code-cycle-toolkit`.

## Project tool choices and dependency setup

See [dependency preparation](dependency-preparation.md) for automatic frozen
Node installs, contained lifecycle-build recovery, persistent setup evidence,
and the `code_cycle.user_choices` configuration shared by dispatched stages.
Its `credential_reads` list accepts explicit credential-store exceptions, such
as `["~/.ssh"]`; the default is no exceptions. See
[credential-read exceptions](dependency-preparation.md#credential-read-exceptions)
for the accepted stores, evidence and sandbox scope.

---

[← Routing and models](routing.md) · [↑ Documentation index](README.md) · [Providers →](provider-contract.md)
