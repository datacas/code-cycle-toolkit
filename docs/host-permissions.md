# Host permissions

[← Documentation index](README.md)

What each dispatched stage may run, how each host enforces it, and the opt-in
global set for interactive sessions. Until #142 a dispatched stage kept its
executor's ordinary `gh` and `git` access and its prompt was the only boundary;
this page describes what replaced that, and what it still does not cover.

## Agent capability parity

This rule is mandatory for every new implementation and every review (#450).
`AGENTS.md` states it too.

The toolkit orchestrates; it is not a second permission authority. Any operation
the underlying agent can run directly, in the same environment and with the same
credentials and permissions, must also run through the toolkit.

- The toolkit may explain a risk and ask for consent. Once the user authorizes
  the operation, the toolkit adds no further veto.
- A toolkit-only policy never turns an operation the agent can run into
  `BLOCKED`, `HUMAN_INTERVENTION` or `not_verified`. It never skips or
  downgrades a check that can run because the table does not recognize its
  command.
- Permissions, decisions, commands and outcomes are recorded. Recording never
  changes what the agent can do.
- A real limit of the agent, the operating system, the provider or the
  infrastructure is reported, and the toolkit looks for an alternative. User
  consent does not remove a real limit or an authorization boundary the user
  defined.
- The same rule applies to Claude, Codex and any future agent, according to
  what each one can really do.

Machine-readable stage results follow the same parity rule (#459). A
representation difference alone does not stop a stage: documented aliases and
structural shapes are normalized before strict validation, the original value
is retained in explicit normalization metadata, and invalid outcome or
integrity fields remain invalid. Unknown fields in closed result contracts are
removed from the canonical result and retained as metadata. See
[verification](verification.md) and the [execution plan](execution-plan.md).

Every restriction on this page is either a **real limit**, a **role contract**
(what a stage is for, such as a review that does not edit the code it judges)
or a **toolkit veto** still to be converted to disclosure, consent and a
record. The [capability parity audit](capability-parity-audit.md) classifies
each one. It links the issue that converts each veto and names the
direct-agent baseline its parity test uses. A change that adds a toolkit-only
veto is a review finding.

## Per stage, not global

### Parameterized sandbox grants (#509)

An explicit runtime definition can use `--grant 'writable:~/.cache/example=cycle'`
or `--grant 'network:example.com,registry.example.org=cycle'`. Answers are
`cycle`, `persistent`, or `deny`; global answers are unavailable for these
resources. Existing scope rules still apply: a persistent CLI answer without
a previously recorded question holds for this run only. No agent statement
alone creates a definition or authorizes access.

Writable targets resolve `..` and symlinks before consent and again before
dispatch. Lexical paths may use the lexical or resolved HOME spelling; resolved
targets must stay below resolved HOME, including with Windows short names.
They must be strictly below the user's home directory and disjoint
from protected credential stores, their parents and their children. In addition
to the credential-read stores, protected targets include `.gnupg`, `.azure`,
`.kube`, `.config/gcloud`, `.netrc`, `.npmrc`, `.pypirc`, and `.git-credentials`.
The consent and journal stores (`.config/code-cycle`,
`.config/code-cycle-toolkit`, and the configured consent file) are protected
too: writing them would let a stage forge authorization. Claude's immutable
policy directory must remain outside every granted writable path.
Accepting a warning cannot override these bounds. A tool cache such as
`~/.cache/example` is an exact target; granting it does not imply `~/.cache`.
Other exact home targets, including agent settings and hooks, shell startup
files and `~/.local/bin`, remain eligible under the owner's bounds. Every
writable consent question warns that persistent writes can change agent hooks,
permissions or shell startup code executed outside the sandbox in later
sessions. This risk appears before the target so long paths cannot hide it.

Domains are lower-cased IDNA ASCII hosts, de-duplicated and sorted. Schemes,
ports and wildcard patterns are rejected. No subdomain access is implied.
The consent ID hashes `[1, kind, canonical_parameter]`; repository and the
executor's authorized scope are bound by the consent-store key and fingerprint.
The readable definition and source accompany the decision and stage evidence.
Consent-store schema 2 entries add a `sandbox` object with `version: 1`,
`kind`, `parameter`, and `source`; unknown definition schemas do not replay.
Separate review definitions use `version: 2` and add an exact `role`; their
identity hashes `[2, kind, canonical_parameter, role]`. They accept only `cycle`
or `deny`, never a persistent answer or an inherited writer answer.
The recorded resume command includes the canonical definition, for example
`--grant 'review:network:example.com=cycle'`, so a fresh process can reconstruct
the same identity before dispatch without relying on the interrupted worker.
Serialized runtime `StagePolicy` adds a `sandbox_writable` array, defaulting
to empty when reading an older policy, and `sandbox_grant_role`, defaulting to
an empty string, for the separately authorized review writable settings.

Only `implement` and `resolve` inherit these grants. Codex receives filesystem
write entries or network-domain entries; Claude receives sandbox `allowWrite`
and `allowedDomains` entries. Reviews, rereviews, issue reviews and security
stages do not inherit them. A review-specific request uses a separate canonical
definition and cycle answer, and applies only to that exact review role.
Denied or unavailable
resources leave dependent checks `not_verified`, with the concrete reason.

`local_sockets` on Codex/Linux enables the network proxy without adding domain
rules or the all-Unix-sockets option. It grants loopback TCP (IPv4 and IPv6),
not AF_UNIX or Docker. The [host-reported spike](research/local-sockets-509.md)
records this distinction and the remaining local verification limit. Claude has
no measured mapping and reports this grant unavailable. `docker_host` retains
its separately disclosed wider scope and writable Docker state.

Codex command output can suggest an exact quoted path from
`sandbox denied access to path '<path>'` or exact domains from
`domain '<host>' is not on the allowlist`. A command can print these diagnostics
itself, so parsed targets are explicitly labelled untrusted suggestions and
never registered as an observed source. The runtime always asks the user to
confirm or replace the exact path/domain first; the confirmed definition is
recorded as `validated configuration`. A second question shows the canonical
scope before consent. Ordinary permission errors, command operands and agent
prose do not establish a parameter. Noninteractive runs retain the definition
question and can resume
with an explicit validated `--grant` definition. A protected definition is
rejected even when it came from an observed denial. The original executor,
exit proof and effect reconciliation guards remain in force for every rerun.

The runtime applies permissions to each stage it dispatches natively
(`claude -p`, `codex exec`). Nothing is written to a global file as a side
effect, and nothing is written into a worktree.

| Host | What a stage receives | What it confines |
|---|---|---|
| Claude | `--allowedTools` built from the stage's closed table, and a `PreToolUse` validation hook added to the dispatch | every Bash command, its arguments, flags and refspecs |
| Codex | the stage's sandbox profile, and `--ignore-rules` so `~/.codex/rules/default.rules` is not inherited | files and network, **not** commands |

The table and the hook apply only when both `code_host` and `issue_provider`
are GitHub. Other code hosts and issue providers use tooling the table does not
list, so they keep the earlier behaviour, and each dispatch records
`command_policy: inactive: …` saying so. Orca workers keep their current
behaviour too (`inactive: orca workers …`); a review that must verify inside a
confined clone is never routed to Orca.

## The stage table

### Ordinary inspection without consent (#524, #561)

A table read skips consent when the hook can parse the literal argv Bash
will execute. Quoted and escaped patterns, paths, and `gh --jq` filters
use the same argument guards as unquoted words. Pipes, semicolons and `&&` may
join table reads when each segment passes those guards. Expansions,
redirections, inline Python and Git directory selection outside the
workspace retain operation consent.
Standalone `jq` filters with module directives retain operation consent
because jq can load files through a search path declared inside the filter.
In particular, an inherited `nullglob` cannot drop a validated word and move a
sed execution script into its place (REV-007); `failglob` cannot change whether
the command executes. No glob expansion is automatic, whatever `BASHOPTS` or
`GLOBIGNORE` contains. A `NAME=value` or `NAME+=value` argument also keeps
consent, because an inherited `SHELLOPTS=keyword` turns it into an environment
assignment (REV-008), and a path-named program such as `./git` keeps consent in
a pipeline because it runs a file. These consent requirements never become guards: a consented compound
push keeps them consentable, while Git's other argument guards still apply.
Existing concrete write and credential guards still apply after consent. This replaces the broader no-consent behavior described in the
earlier REV-003–006 history.
Explicit project tool and command choices and configured verification remain
existing authorization; this inspection default does not add another question
to them or relax their concrete guards.

Every stage may run simple forms of Git `status`, `diff`, `log`, `rev-parse`, `show`,
`merge-base`, `ls-files`, `grep` and `blame`. Literal `git -C <dir>` selectors
may precede these reads within the workspace; credential
paths remain guarded. Options such as `--stat` and simple pathspecs keep their
normal meaning. Read pipelines such as `git show HEAD:AGENTS.md | grep parity`
need no consent. Every pipeline segment must
be a recognized read, with no substitution, other control flow, or redirection.
Compound boundaries must agree with the quote-aware shell parser. A quoted or
escaped `|` stays an argument to its original program; it cannot hide that
program's options under a different command's guards (REV-002).
Unquoted brace lists/ranges retain shell-operation consent because Bash expansion
can introduce execution or output options before the guards see them (REV-003).
Quote Git's `@{u}` or literal braces to use them as arguments. Double-quoted
regex backslashes follow Bash rules, so `grep -n "parity\|consent"`, `"\."`
and `"\b"` keep their normal argv (REV-004). Use quotes around
`grep --include='*.py'` and Git exclude pathspecs such as `':!docs/file.md'`
or `':(exclude)docs/file.md'`.
Unquoted bracket globs retain operation consent: Bash negation, POSIX classes,
equivalence classes and locale collation do not share Python's glob dialect.
Globs also retain consent when inherited `BASHOPTS` enables `dotglob` or
`nocaseglob`, `globstar`, `nullglob` or `failglob`, or `GLOBIGNORE` is non-empty
(REV-005, REV-007). Ordinary `*` and `?` globs also keep consent. These forms use the
existing shell-operation consent route, with concrete guards still in force.
The automatic path never expands globs or uses them to select a command, Git
subcommand/directory selector or sed script. Consented shell operations retain
their concrete guards and depend on external isolation for interpreter internals.

All stages may also use `gh pr view <n> --json … --jq …`, `gh run view`,
`gh run list`, `gh api repos/<configured-owner>/<configured-repo>/check-runs/<id>/annotations`, and
`gh api repos/<configured-owner>/<configured-repo>/issues/<n>/comments --paginate --jq …`.
The comments API accepts GET only, with no fields or input body, and remains
scoped to this repository. A URL passed to `gh pr view` must identify a
pull request in the configured repository.
`printenv` accepts only `TMPDIR` (when the
dispatch supplies it), `HOME`, `LANG`, `GIT_SSH_COMMAND` and `GIT_SSH`.
For example, `printenv GIT_SSH_COMMAND GIT_SSH` reads the transport settings.
Bare `printenv` and other variable names retain consent. `which <tool>`
and `<tool> --version` accept bare tools already available to the role.
Automatic executable probes require a root-owned POSIX system installation
with protected directories. Explicit executable paths and checkout-local
or other untrusted PATH entries retain consent for built-in probes. A
standalone `--version` invocation covered by configured tools, commands or
verification entries uses that authorization and retains the command's
other guards.

`python3 -I -c …` data inspection accepts imports of `json` and `sys`, read-only
`open` on a literal path or indexed `sys.argv`, JSON loading and pure data
expressions (`get`, `keys`, `list`, `type`, `isinstance`, `print`) for classification;
these inline programs retain operation consent. The classifier never
executes code while validating. Other imports, code loaders, writes, computed
file paths and arbitrary interpreter programs retain consent. Credential-store
reads keep their guard even in this inspection form.
Literal `open()` paths and positional arguments use the same resolved-path
boundary as ordinary read tools: the workspace, this dispatch's `$TMPDIR`,
runtime-supplied evidence files and this session's tool-results directory.
Other paths, including `/proc/self/environ`, `~/.git-credentials`, `~/.netrc`
and `~/.config/bitbucket/bitbucket.env`, retain operation consent (REV-006).
Symlinks are checked at their resolved target. This does not widen any executor
credential deny rule or sandbox boundary.

| Role | Verification without a new question |
|---|---|
| `implement`, `resolve`, `review`, `rereview`, `verify` | Configured exact test and configured verification prefixes; here `python3 scripts/run_tests.py`, `python3 scripts/validate-package.py`, `python3 -m unittest` (including `tests.<module>`), and `basedpyright` |
| `issue_review`, `security`, `bootstrap`, `coordinate` | Inspection only; no project test execution is added |

The current dispatch's `$TMPDIR` files may be read by native `Read`, including
diff evidence. Claude receives dispatch-only `--allowedTools` entries for
Git selectors/pipelines, isolated inspection and the comments API. The Git and
Python entries deliberately admit more than reads at the executor layer; see
[dispatch-only inspection exceptions](#dispatch-only-inspection-exceptions-524).
The immutable hook validates each operation. This changes no global permission file.
Git output paths and shell redirections outside `$TMPDIR`, credential reads,
and provider mutations retain refusal or consent. Codex retains its existing
filesystem and credential isolation; no command table is added to Codex.

An executor refusal is attributed to `claude_permission`, with
`--allowedTools` and `permissions.allow/deny` (including managed settings) in
the reason and journal. A toolkit grant cannot override those settings.
A refusal by the stage hook is attributed to `toolkit_hook` and journaled by
the hook as `hook_bash` or `hook_edit`. Claude also lists a hook's `deny` in
its final `permission_denials`; an entry whose call the hook answered is the
same refusal, so it is not recorded again as `claude_permission` (#550). Only
the hook's record carries the rule, the operation and, for `gh pr edit`, the
intent that the runtime needs to judge a stage that published and then
reported `BLOCKED`. [Native parity runs](native-parity-runs.md#550-which-layer-refuses-a-dispatched-claude-stage)
shows which layer refuses each reported form.
Auxiliary refusals after completed stages and observed successful retries stay
in the refusal log but do not create unanswered decisions. Required checks and
unresolved essential operations keep their existing decision path.

The table is the default. Explicit `code_cycle.user_choices` extend executable,
command and integration access without another confirmation; unknown names are
not a reason to block. Direct Git, code-host publication and Docker invocations
still pass their guards. Selecting a wrapper, interpreter, arbitrary-code command
or MCP integration trusts its nested operations; the command hook cannot enforce
publication boundaries inside it. For authorized source reads, an unavailable preferred search tool can
fall back to `git grep` or `grep`. See [project choices and preparation](dependency-preparation.md).

| Stage | Reads | Writes and publication |
|---|---|---|
| every stage | `git status`, `diff`, `log`, `rev-parse`, `show`, `branch --show-current`; `gh issue view`, `pr view`, `pr checks`, `auth status`, `repo view`, `run view\|list`; `gh api user --jq .login` and repository-scoped check-run annotations; `ls`, `cat`, `head`, `tail`, `wc`, `grep`, `find`, `jq`; allowlisted environment and executable probes | — |
| `issue_review` | `gh issue list`, `gh pr list`, `gh search issues\|prs`; `git merge-base`, `ls-files`, `grep`, `blame` | none |
| `review`, `rereview` | `gh pr diff`, `git merge-base`, `ls-files`, `grep`, `blame`; `git fetch origin` only when the workspace has an `origin` remote (Claude's review clones have none) | `gh pr comment` and `gh pr review --comment` on the cycle's change request |
| `implement` | as review, plus `git worktree list` and `gh pr list` | `git add`, `commit`, `push`, `fetch`, `checkout`, `switch`, `pull`, `rm`, `mv`; `gh pr create`, `gh pr edit` and `gh pr comment` on the branch's change request, named by no argument or, before the cycle records it, by the number GitHub reports as this repository's open pull request for the checkout's branch (#550); `gh issue comment` on the work item |
| `resolve` | as implement, with run and annotation guards below | as implement without `gh pr create`/`edit`; and exactly three `gh api graphql` calls for review threads |

In resolve, `gh run view` requires a numeric run ID. Every `--job`/`-j`
must name a job belonging to that run. Reading `--log`, `--log-failed` or
check-run annotations requires an API lookup proving the run's `head_sha`
matches the change request's current head. Missing or unverifiable metadata
denies the read. In every role, annotations accept a numeric check-run ID
with optional `--jq` and `--paginate` on the configured repository.
Output is untrusted data from the change.

Plus, for implementation, resolution, review and rereview only, the repository's
`allowed_commands.test` (exact) and `allowed_commands.verify` (prefixes). Review
and rereview run them **only inside their disposable clone**. Without either key
no verification command is preauthorized; an operation outside the table asks
for consent. See [Configuration → Allowed commands](configuration.md#allowed-commands).
A Claude stage's Bash timeout for those commands is 600 s by default; the
project raises it per project or per check with `allowed_commands.timeout_seconds`
and `allowed_commands.check_timeouts` ([Verification timeouts](configuration.md#verification-timeouts)).
The hook refuses an explicit `timeout` below the resolved value of the check and
leaves every other command alone.

### Exact consent for Git, gh and Compose (#456)

The table remains the default. Git forms outside it (`ls-tree`, `stash`,
`worktree add`, other fetch/pull forms), Git global and executing options
(`-c`, `--upload-pack`, `grep -O`, `--output` outside `$TMPDIR`),
program-selecting environment prefixes, and `gh` reads outside the table or
repository receive an exact consent question. The question names the command
and its target and warns that options can execute programs or write files.
These are **interpreter consent**: Git aliases, configuration (`-c alias.*`,
`--config-env`, `GIT_CONFIG_*`, including configuration files selected through
the environment) and programs they start can hide operations from the hook.
Publication guards cannot inspect those hidden operations. For example,
`git -c 'alias.x=push --force origin main' x` or a `branch -D` alias can rewrite
or delete refs after consent; neither is covered by the direct-push and
direct-deletion checks below. The warning appears before the command in the
consent question so it survives truncation. Only external isolation and the
provider's protections constrain such internal effects; consent never widens
either boundary.
Implement and resolve may also request explicit consent for writes outside
the cycle, such as `gh issue create` or comments on related issues. Those
writes are attributed to the granting decision; review, rereview and
issue_review retain their publication contracts.

These converted guards accept **exact grants only**, including all flags,
environment prefixes and destinations. A regex, including a user-edited
matcher, never lifts them. A grant from another role does not reach review
or rereview; a fresh explicit decision there can authorize a permitted read.
Review and rereview share their review role. This is an exception to the
ordinary cross-role grant rule, not a change to grant propagation generally.
Consent and observed executions are recorded with the executor and exact
operation. Git publication checks use the selected Git global options when
reading refs, so `-C` cannot attest a push against the invoking checkout.
Global options are parsed with explicit value arity before checking the
subcommand, including `--attr-source <tree-ish>`, `--shallow-file <file>` and
the older `--super-prefix <prefix>`. Recognised no-value flags and attached
values do not hide a directly expressed push or ref deletion. A missing value
produces an argument error. At an unrecognised global option, inspection stops
without treating its value as a command. The remaining operation is **opaque**,
and the leading interpreter warning says so; an exact grant still authorizes
it. A user-selected Git wrapper or newer Git may support that syntax, so an
unknown arity adds no toolkit veto. Direct publication/workspace guards cannot
attest this opaque tail; credential and redirect guards still apply to the
whole command, and external isolation still bounds its effects. Adding the
documented arity and a direct baseline makes new syntax inspectable.
The known grammar follows Git 2.56.1's `handle_options` and
retains older forms; `--version`, help and path queries stop before any later
workspace subcommand, as Git itself does. Inspection forwards only repository
selectors, never configuration, pagers, execution paths or shallow-file inputs.

The same direct guards apply through literal `command`/`builtin`, `timeout`,
`nice` and `env` runners, including nested forms and their supported literal
options. `env -C` selects the inspection directory and environment assignments
select the inspected Git repository. Consent still covers the **whole** command,
including the runner and every argument. Argument-printing commands and
`command -v`/`-V` do not execute the named program. Unknown runner options,
`env -S` source and arbitrary program internals remain opaque interpreter
effects that require external isolation; the hook does not search arbitrary
arguments for a command to execute or inspect.

With `docker_host` granted, a Compose inspection **timeout** offers a cycle-only
exact grant without `config_sha256`. The warning states that the effective
configuration, mounts and privileges were not inspected. Repository and forever
answers are rejected; pattern grants cannot cover it. A subsequent successful
resolution produces a different identity and asks again. A missing Compose
file, missing `env_file`, unavailable Docker executable or other resolver error
retains its observed cause and remains unverified; it is not a consent question.

Consent does not widen host or OS permissions. Directly expressed force-push,
protected destinations, ref deletion and credential reads use the warned exact
consent described in #457 below. Redirects outside `$TMPDIR`, role-owned review
artefacts and merging/closing PRs keep their existing guards.
In particular, `gh auth token`, `gh auth status -t/--show-token` (including
bundled short flags), and authentication mutations such as `login`, `logout`,
`refresh`, `switch` and `setup-git` retain the credential guard in every role,
even with an exact grant. Ordinary `gh auth status` remains a permitted read.
Arbitrary provider API write payloads and GraphQL mutations retain the existing
publication contracts; use a named CLI operation for an attributed outside-cycle
write. Shared-hook direct-baseline tests run per executor in
`tests/test_table_consent.py`. Manual native `claude -p` and `codex exec` runs of PA-20 to PA-24, with a
real fixture repository for PA-22, matched the direct baselines on 2026-11-21
(#516). The procedure is [native-parity-runs.md](native-parity-runs.md); the
frozen native checks cannot run it inside a cycle, and the fixture executables
used by CI do not establish native parity.

The hook validates arguments, not only the program:

- simple literal commands and the guarded inspection forms above use the table.
  Other chaining (`&&`, `;`, `|`), heredocs,
  substitutions, other expansions and globs use shell-operation consent,
  with every visible segment checked against the concrete guards (#439);
- `$TMPDIR` is the only expansion, and only when it is the dispatch's own
  runtime directory (`<parent>/code-cycle-tmp-*`). A path given to
  `--body-file` or an output redirection (`>`, `>>`, `2>`)
  must resolve, through symlinks and `..`, strictly inside it: not `/tmp`,
  not another `code-cycle-tmp-*`, not the checkout;
- `git push` must name `origin` and a branch: an explicit destination in a
  refspec (`HEAD:<branch>` or `refs/heads/<source>:<branch>`), or the
  ordinary working-branch push `git push [-u] origin HEAD|<branch>`. The
  working-branch push needs no consent when it is a plain `git push` in the
  stage's directory: no global Git option, no runner such as `env` or
  `timeout`, no variable prefix and not part of a compound command. `HEAD` is read from
  the cycle worktree, a bare `<branch>` must resolve to `refs/heads/<branch>`
  there (not to a tag or another ref), and neither `remote.origin.push` nor
  `push.default=upstream|tracking` may be set, because they can remap the
  destination to the base branch. Otherwise a bare source name, an omitted refspec or an unqualified `HEAD`
  destination is inferred from the selected repository, so it uses the
  inspection and ref-consent flow below. Without that consent every force variant is
  refused (`--force`, `--force-with-lease`, `--force-if-includes`, `-f` in any
  combined flag, a `+refspec`, flags after the refspec), as are `--mirror`,
  `--all`, `--delete`, `--prune`, `--tags`, `--follow-tags`, tags, other refs
  and an empty source; the base branch, `main` and `master` are not a
  destination, whether spelled `main`, `refs/heads/main`, `heads/main` or
  `HEAD` while on it. These forms use the warned, bound exact consent of #457
  described below;
- Git options that run another program (`-c`, `-C`, `--upload-pack`,
  `--receive-pack`, `--exec-path`, `grep -O`) require exact consent, including the
  abbreviations Git expands (`--open-files=…`, `--upload-pa=…`) and `O` in a
  bundled `git grep` flag (`-iO…`);
- `gh` defaults to this cycle's repository (`-R`/`--repo`, URLs), change
  request and work item. Reads beyond this default, including `--hostname`
  and `gh api` GET, require exact consent; writes follow the role contracts
  and explicit outside-cycle consent described above;
- `find -exec`, `-execdir`, `-ok`, `-okdir`, `-delete` and `-fprint*` are
  refused, and the read-only shell tools may not redirect output;
- `sed`, `date` and `ps` are read-only tools only in the forms below (#464);
  any other form is the exact consent question of the rest of this page.
  `sed` must start with `-n`, `-E` or `-e` (or `-ne`, `-nE`, `-En`), may add
  `-r`, `-s`, `-z` and further `-e`, needs a file operand inside the workspace
  and a script made only of line, `$` and `/regex/` addresses with
  `p d q Q = l P n N` and `s` without the `w` and `e` flags. `-i`,
  `--in-place`, `-f`, `--file`, the `w W e r R` commands and a script that
  sed's POSIX and GNU bracket parsing read differently are refused. `date`
  prints a time: `+FORMAT`, `-u`, `-I`, `-R`, `--rfc-3339`, `-d`/`--date`;
  `-s`, `--set`, `-f`, `-r` and a positional time are refused. `ps` takes
  `-e`, `-A`, `-a`, `--no-headers`, `-o`/`--format` fields that name no
  command line (`pid`, `ppid`, `etime`, `pcpu`, `comm`, …) and `-p`; `args`,
  `command`, `cmd`, `-f` and BSD forms such as `ps aux` are refused, because
  another process's arguments can carry a credential. The hook and the
  `--allowedTools` patterns read the same sets: `sed` appears only as the
  prefixes `sed -n`, `sed -E`, `sed -e`, `sed -ne`, `sed -nE` and `sed -En`,
  and `date` and `ps` as their program prefix with the hook reading the
  arguments, as for `find` and `grep`;
- every Docker command needs the `docker_host` grant first, also with an
  environment prefix; with it, `docker compose up|down|ps|logs|build` is in the
  table and `docker compose run`, `docker run`, `docker exec` and every other
  form is an exact operation-consent question
  ([Declared Docker checks](verification.md#declared-docker-checks-and-declined-checks));
- a command with `NAME=value` prefixes is never a table entry; consent can
  cover it, and the Git, GitHub and credential guards still apply to the
  program after the prefixes. `GIT_*`, `GH_*`, `GITHUB_*`, `HOME`, `XDG_*`,
  `PATH`, `LD_*`, `DYLD_*`, `EDITOR`, `VISUAL`, `PAGER`, `LESS*`, `BROWSER`,
  `SSH_ASKPASS*` and `SSH_*COMMAND` prefixes on `git` or `gh`, in any letter
  case, need exact consent: they redirect the program, or choose a program it starts,
  where the guards cannot see it. A command whose program the runtime cannot
  identify after an append-style `NAME+=value` prefix or nested `rtk` retains
  its guard. Ordinary assignments before or after one `rtk` wrapper are
  recognized.

### Reusable command consent (#439)

An exact grant for a configured check also covers ordinary `NAME=value`
prefixes, one leading `rtk` (optionally `proxy`), and output redirects into the
current `$TMPDIR`, in combination. The underlying configured argv must stay
the same: a verify prefix may still have its configured extra arguments, but
a grant does not cover different arguments. Other scripts, the underlying
runner and names in `_GUARD_DEFEATING_ENV` or `_RESOLVER_UNSAFE_ENV` (including
`DOCKER_CONFIG`) are different operations. A variant using the same underlying
runner names the exact configured command in its consent question; unrelated
commands do not. Run checks as written, without prefixes or
redirects, to avoid unnecessary questions.

For a regex, shell-source or configured-check grant the generated Claude
`--allowedTools` rule uses `Bash(*)` because its prefix grammar cannot express
these families. The mandatory hook still validates every concrete command;
the broad host allow never bypasses a guard or authorizes another operation.
User-defined host deny rules and external isolation remain in force.

All path operands under the current dispatch's `$TMPDIR` become placeholders,
including relative paths resolved against the command's working directory.
Membership uses real paths after resolving symlinks and `..`. Another
dispatch's directory stays literal. A grant created in an earlier dispatch
therefore matches the corresponding path in a later one; reusing an old
absolute path does not gain this normalization. Inline code stays opaque.

Claude Code saves a large tool output under the session's own tool-results
directory, `~/.claude/projects/<project-dir>/<session_id>/tool-results/`, which
is not under `$TMPDIR` (#439 AC-13). The hook takes that directory only from
the host's hook event (`session_id` and a `transcript_path` named
`<session_id>.jsonl`), never from the agent or the stored policy. A read-table
command (`grep`, `cat`, `wc`, …) under it is allowed like a read under `$TMPDIR`,
with no question. Any other operation names such an operand
`<TOOL_RESULTS>/<OUTPUT>` (`{"tool_results": "<OUTPUT>"}` in a stored
operation): each saved output has a fresh random name, so a grant given in an
earlier dispatch of the same stage matches the output of the current session
in a later one; the question says that the placeholder matches any saved
output of the current session. Membership uses real paths after resolving
symlinks, `..` and a bare `~`; a tool-results directory that is itself a
symlink covers nothing, and another session's directory stays literal and
still asks. The hook reports the directory it used as
`COMMAND_PERMISSION_TOOL_RESULTS`; the runtime accepts that marker only in the
`…/projects/<project-dir>/<session_id>/tool-results` shape. The stage prompt tells
the agent to read large outputs in smaller pieces or to write them under the
supplied `$TMPDIR`.

An exact operation that still names a path unique to one dispatch or session
after this normalization (another session's tool-results directory, another
dispatch's `code-cycle-tmp-*` directory or a `code-cycle-review-*` clone) can
never match again (#439 AC-14). Its question offers only **this cycle / deny**
and says why; a pattern grant stays available as an edited answer. A
`persistent` or `forever` answer for such an operation is kept for this cycle
only and noted, never refused and never saved for the repository.

An agent can include `command_pattern_proposals` in its stage result. Each
proposal has `command` (the exact observed refused command), `pattern` (a
regular expression), `proposer`, `justification`, and non-empty `positive`
and `negative` arrays of normalized example commands. This is a proposal,
never authorization. The consent record displays the complete regex, examples,
justification, role, risks and executor scope. The user chooses this cycle,
this repository, forever, or deny. A global grant never applies to review or
rereview. The user can edit a pattern through the prompt callback answer:
`{"answer":"persistent","pattern":"...","positive":["..."],"negative":["..."]}`.
An edited pattern must pass the same validation and cover the refused normalized
operation. Invalid edits and unavailable scopes (including `forever` for review)
show the reason and ask again without saving a grant. EOF leaves the original
request pending. Widening requires a new approval. The terminal prompt accepts
this JSON answer too.

Matching is `re.fullmatch` against program and arguments joined with single
spaces; temporary operands are `<TMPDIR>/relative/path`. Redirects append
their fd, operator and normalized destination. Compound shell source preserves
its exact quoting and delimiters, so a grant for a simple segment never
authorizes a pipeline or another segment. A pattern can intentionally cover
interpreters and compound source. To authorize compound source, the proposal or
edited answer must include `"compound":true`; this opt-in is stored in the
grant's operation and the question explicitly says that it authorizes every
segment of matching shell source. Existing pattern entries without this field
cover simple commands only. There is no program denylist for patterns.
PA-19 traceability is owned by #455. Its named tests
`test_claude_pa19_direct_baseline` and `test_codex_pa19_direct_baseline` compare
the audit's pipeline and heredoc directly in Bash with the same operation
after consent through the shared hook, including file contents, grant and
execution records. This verifies each executor's grant metadata, not its
native CLI enforcement. The [manual native comparison](native-parity-runs.md)
now includes PA-19; both native comparisons were recorded on 2026-11-23 with no divergence.
A real native limitation remains a limitation, and `not_verified` is never
reported as demonstrated parity.
Exact compound grants now append observed executions to `executed_commands`,
as pattern grants already do. An extended or changed compound operation does
not match that exact grant and is not recorded against it.

The question warns that shell and interpreter internals require external
isolation. Each visible segment, including command and process substitutions,
retains the Git, publication, credential and redirect guards. A matching
pattern grants nothing for a protected command, including a forbidden push,
a credential-store read or an output redirect outside `$TMPDIR`. Static
credential guards account for `cd` options and directory-stack changes from
`pushd`/`popd` (including `-n`), also when run through `builtin` or
`command`, and `env -C`/`--chdir` in any spelling `env` accepts (combined
short options such as `-vC` or `-uNAME -C`, abbreviations such as `--c=`, and
a `-C` or `--c…` anywhere inside an `env -S` value, which counts as
unresolved), also when `env` runs behind any other program word, such as
`command`, `nice`, `timeout -s KILL 5`, `sudo -u root` or `xargs`; only
programs that print or search their arguments (`echo`, `printf`, `grep`,
`egrep`, `fgrep`, `rg`) are exempt. Tilde prefixes resolve as bash
reads them: `~` and `~/…` name the home directory, `~user/…` that user's home
directory, and `~+/…` the segment's working directory. The parser removes
backslash-newline continuations, also inside a `$` expansion (`$HO\` newline
`ME`), decodes ANSI-C `$'…'` quoting exactly as bash does (octal, `\x`, `\u`,
`\U`, `\cX`, ending at the first NUL) and reads locale `$"…"` quoting as a
double-quoted string before the guards compare a word.
They compare glob and brace operands, the
value of a `name=value` word and an attached short-option value such as
`-C~/.ssh` to the protected stores without reading them. Globs match one path
component at a time, as bash expands them: `*` never crosses a `/`, a bracket
expression matches one character, and a leading `*` or `?` does not match a
dotfile unless decoded words name `dotglob` or `GLOBIGNORE`, or the inherited
`BASHOPTS` or `GLOBIGNORE` enables it. Decoded `nocaseglob` and inherited
`BASHOPTS=nocaseglob` make glob comparisons case-insensitive. Extglob operands
(`@(...)`, `+(...)`, `!(...)`, `*(...)`, `?(...)`) stay one operand during
analysis, including spaces and shell-looking alternatives; their components
conservatively match any name, while substitutions inside them are still
guarded separately. At command position `!(...)` also retains its possible
negation/subshell interpretation. Nested `${…}` and `$[…]` expansions have
their own delimiters: parentheses inside them never consume a later command
into the extglob operand (REV-013). Their nested command substitutions retain
the segment guards. Inside a command or process substitution, a `case`
clause recognised at command position is tracked to its `esac`: the `)` that
ends a pattern, with or without its optional `(`, and the `;;`, `;&` and `;;&`
terminators never end the substitution, so the commands of each clause are
separate segments with their own guards (REV-014). Function-body headers
(`f()`, `function f`, `function f()`, including Bash's non-POSIX names such
as `f-x` and `f/x`), `coproc` with an optional name and
`time` option prefixes retain command position. Loop bodies introduced by `do`
after `for ((…))`, `for NAME` or `select NAME`, or by `{` after an arithmetic
`for`, also retain command position without an intervening separator. The loop
header must itself start at command position, and an arithmetic header ends at
its matching parentheses rather than spanning earlier argument data. Argument
words such as `echo for x do case` remain data. The `do` after a positional
`for` or `select` header also starts a new executable segment, so its first
body command retains its own guards even without a `case` clause. Executable
headers are removed repeatedly before segment guards run: `function NAME`,
`coproc` (with a name before a compound body), `time` and negation cannot hide
the first body program (REV-015). Bare `coproc CMD`, `time CMD` and `! CMD`
also use shell consent even without another shell operator. As in Bash, a
word that carries any quoting is never a reserved word: in
`coproc find "if" src -delete`, `find` stays the program with its guards,
because `"if"`, `\if`, `i""f` or `$'if'` are arguments, not the start of a
compound body. An empty quoted word (`""`) is still an argument or redirect
target, a `#` after a quoted prefix (`""#`) does not start a comment, `""~`
is a literal tilde rather than `$HOME`, and a quoted digit before a
redirection (`"2">f`) is an argument with a stdout redirection (REV-016). A
backslash-newline is not quoting. The same header
rule decides whether `!(` after those headers is negation followed by a
subshell rather than an extglob operand. Header words in argument position
remain data. Brace loop bodies require the separator that
the installed Bash accepts; regression baselines distinguish those executable
forms from the conservatively analysed single-line `for NAME {` spelling.
Keywords split by
backslash-newline are recognised without changing the original source offsets
or quoted data. A `case` word in argument position is data. The regression
baseline executes supported forms in disposable Bash; conservative parser
coverage of `time -p case` and `time -- case` does not claim those forms run
on Bash versions that reject them. Unterminated extglobs or nested expansions fail closed
instead of accepting a partial analysis. Extglob directory targets are unresolved,
including targets of `env -C`. A `..` after a glob, inside braces, or a
brace alternative holding `/` or `~` may lead to any directory. Glob
characters in the working directory itself are literal. Since a directory
change may fail, be conditional or run in a subshell, analysis retains earlier
possible working directories when checking relative paths. A guard that fails
unexpectedly refuses.

A directory change the hook cannot resolve is a `cd`/`pushd`/`env -C` target
with a variable, substitution or glob, a `pushd`/`popd` without a known stack,
any relative target while `CDPATH` is set in the environment or named in
decoded words, a bare `cd`, `~` or home target when decoded words name `HOME`
other than as an expansion (`HOME=`, `read HOME`, `printf -v HOME`) or uses a
builtin that may assign a quoted or computed name (`declare`, `export`, `read`,
`printf`, …), `cd -` when it names `OLDPWD`, a `~-`, `~N`, `~+N` or `~-N`
prefix (the previous directory or a directory-stack entry) on any operand or
target, `~+` when the source may assign `PWD` in the same way as `HOME`,
and anything after `eval`, `source`, `.`,
`trap` or `alias` (also through `builtin` or `command`). The unknown directory
may be any directory. Settings are derived after continuation removal, quote
joining and ANSI-C decoding, including environment prefixes. An assigning
builtin may change any of `HOME`, `PWD`, `OLDPWD`, `CDPATH`, `GLOBIGNORE` or
`BASHOPTS`; computed names retain this conservative fallback. A computed
`shopt`/`set` option may enable either glob mode. These cases can therefore
refuse a credential-like operand even when the actual setting is unrelated;
the PA-28 limitation applies. After an unresolved change a relative operand (or `name=value` value,
or redirect target) receives no grant when it may spell the rest of a store's
path from a parent (such as `auth.json`, `.codex/*`, `.ssh/x` or `*`), when it
names a store's parent below the home directory (`.codex`, `.claude`,
`.config`), when its last part looks like a key file at any depth (`id_*`,
`*_rsa`, `*_ed25519`, `*_key`, `*.pem`, `*.key`, `known_hosts`,
`authorized_keys`, `credentials`, or a glob with at least two literal
characters that may match one, such as `*rsa`), when it is a bare wildcard,
brace, `config` or `hosts.yml` that stands alone or below a part that may name
a store directory (`*`, `config`, `.s?h/*`) or directly below a leading
`cache` (`cache/*`, but not `build/cache/*`), or when it holds a token cache
(`sso/cache`, `cli/cache`). What follows a `..` may start anywhere. Use an
explicit absolute path so the guard can inspect it. Every other operand, such
as `tests/cli/test_main.py` or `build/*`, gets the ordinary consent question,
which warns that the directory cannot be resolved; the refusal request carries
`"unresolved_directory": true`. This name check is a static best effort that
judges each word by its spelling alone. An operand that is itself a variable or
substitution, a directory-wide operand such as `.`, or a store subdirectory
named on its own (`sso`) gets the question rather than a refusal, and external
isolation still denies the stores. A subcommand word that is also a store file
name, such as `config` in `git config`, a glob such as `build/*/*`, or an
unusual glob that may match a key name (`lib/*ts`) is still refused; use an
explicit absolute directory instead of the unresolved one.

Validation rejects an empty, invalid or empty-matching regex, nested
repetitions, repeated alternatives, backreferences and lookarounds. Patterns
are limited to 1024 characters and commands to 4096. Positive examples must
match and negative examples must not match before saving. Matching runs in a
separate process with a 500 ms budget to bound regex backtracking. A failed
match grants nothing; ordinary exact-command consent remains available.

Pattern grants use `ConsentStore` schema 2 alongside existing exact grants;
old schema 1 and 2 entries stay readable without a user migration. The store
records proposer, justification, examples, user approval and observed completed
commands. List and revoke them with the same `consent_control.py` selectors
used for exact grants. Cycle, repository and global records retain their own
revocation history.

Hook refusal messages carry `[layer=toolkit_hook]`. The journal records the
layer separately from the rule, including Claude permission-layer and Codex
sandbox refusals. An unlabelled refusal comes from the host permission layer;
the prompt note explains this split. A toolkit grant does not grant host or OS
access. Those real limits remain visible in verification results.

The hook is registered with `"onFailure": "block"` (Claude Code 2.1.295 or
later). Without it a `PreToolUse` hook that fails or reaches its 60-second
timeout lets the call through the normal permission flow; with it, a failed or
cancelled hook refuses the call.

`rtk …` and `rtk proxy …` forms are accepted only when RTK is installed, and
are validated as the command they wrap.

### Review threads

`gh pr` cannot read, answer or resolve review threads, so resolve alone may run
these three calls, one operation per call, with every value as a variable:
the `repository.pullRequest.reviewThreads` query on the cycle's change request,
`addPullRequestReviewThreadReply`, and `resolveReviewThread`. For a mutation
the hook looks the thread up and refuses one that belongs to another change
request. The exact forms are in `cc-resolve-comments`.

### Dispatch-only inspection exceptions (#524)

Every Claude stage receives `Bash(git *)` and `Bash(python3 -I -c:*)`, plus
their `rtk` and `rtk proxy` forms when RTK is installed for the dispatch. These are explicit exceptions to the narrow
first-barrier prefixes, not read-only patterns. In Claude's permission grammar,
`Bash(git *)` is equivalent to `Bash(git:*)`: it admits **every Git subcommand**,
including `push`, `commit`, `config` and `reset`, to the hook.
`Bash(python3 -I -c:*)` admits **any inline Python program**, including imports
and process execution. `-I` isolates Python's environment; it is not a sandbox.
See [Claude's wildcard rules](https://code.claude.com/docs/en/permissions#wildcard-patterns).

These dispatch-only openings let the hook validate literal read arguments
and apply the table independently to every segment of read-only compound lines.
Outside-workspace Git selectors and isolated JSON inspection retain consent.
For these two forms the immutable `PreToolUse` hook is the sole toolkit
operation filter: it checks Git subcommands, arguments and pipeline segments,
and the Python AST, paths and read modes. Other inline programs still need
operation consent at that hook. Writes outside `$TMPDIR` and credential-store
reads retain their existing refusal or consent. Executor deny/ask rules and
filesystem/sandbox limits remain independent and cannot be overridden by this
allow list. No global permission file changes.

This reduces defence in depth: if the hook were absent or failed to emit its
deny, these two executor allow rules would not stop a Git write or arbitrary
inline Python. Hook validation errors deny, dispatch setup installs the
immutable hook and refuses known configurations that defeat it, as described
below. Those controls are required; the two patterns alone are insufficient.
`test_no_stage_receives_arbitrary_execution_except_documented_inspection`
inventories both exceptions, including RTK variants; read-parity regressions
check that disallowed operations reach a hook denial and validation errors
fail closed. This coverage is not a native Claude/Codex parity claim.

## How the hook stays in force

- The hook file and its policy are written to a directory outside the agent's
  workspace and `TMPDIR`, read-only, and removed when the dispatch ends; the
  runtime passes it with `--settings`, so the agent cannot edit it.
- The hook only ever denies. An allowed command gets no decision, so
  `--allowedTools` remains an executor permission filter, with the explicit
  [inspection exceptions above](#dispatch-only-inspection-exceptions-524)
  and the `Bash(*)` rule that a consented regex, shell-source or
  configured-check grant adds ([reusable command consent](#reusable-command-consent-439)).
  The user's own deny rules still apply; a `deny` from this hook is not
  overridden by another hook's `allow`.
- Before each Claude dispatch the runtime refuses to start, `BLOCKED`, when the
  loaded configuration could defeat the hook: `disableAllHooks`, managed
  `allowManagedHooksOnly`, or an enabled plugin whose hooks handle
  `tool.check`. Claude Code's documentation says such a mod can approve a call a
  `PreToolUse` hook blocked, and the CLI has no flag that disables mods while
  keeping the user's other hooks (`--safe-mode` and `--bare` drop RTK's too),
  so the stage names the mod instead of running with it.
- The user's global configuration otherwise still loads, so hooks such as the
  RTK rewrite keep working.
- The hook also sees the file-editing tools (`Edit`, `Write`, `MultiEdit`,
  `NotebookEdit`). A non-writing stage edits only its own helper files in or
  below `$TMPDIR`: `pr-comment.md`, `report.md`, `reply.md` and `<check>.log`.
  Its `--allowedTools` names those helpers directly and under Claude's
  `claude-<uid>` subdirectory, which the executor may provide. The hook checks
  both names and resolved paths, and refuses a helper that resolves outside
  that subdirectory or the dispatch's `$TMPDIR`.
  Writing stages (`implement` and `resolve`) may create arbitrary scratch
  files under their isolated dispatch `$TMPDIR`. Editing Claude's materialized
  settings files or its `tasks/` and `bash-edit-diff/` state anywhere below that
  directory asks for exact tool/target consent. The hook matches those state
  paths at any depth and without case sensitivity. Credentials, `.git` paths
  and Git configuration keep their independent protections.
- The `review`, `rereview` and `resolve` command tables allow the installed
  `validate-triage-comment.py` only for `pr-comment.md` directly in the
  dispatch's `$TMPDIR` or its `claude-<uid>` child. The hook checks the script,
  argument count, helper name and resolved path; other scripts and paths stay
  denied. The runtime resolves the validator and the permission view's script
  once, from the installed runtime, and writes that directory into `policy.json`
  as `runtime_dir`; the hook runs a copy of its module in a temporary directory
  and never derives these paths from its own location. Review and rereview validate the staged comment before publishing.
  The hook also allows the exact `printenv TMPDIR` query when a dispatch has
  created its temporary directory, so the agent can learn the path without
  exposing other environment variables.
  It also allows exactly one read-only query of the permission decisions in
  force, with the store, repository and branch fixed by the runtime and no
  argument of the stage's own; it grants nothing
  ([Telemetry → Permission decisions in force](telemetry.md#permission-decisions-in-force)).
  No stage
  edits a `.git` directory or file, `~/.gitconfig` or
  `$XDG_CONFIG_HOME/git`: a `core.fsmonitor` or `diff.external` setting would
  make an allowed `git status` or `git diff` run a program. Symlinks and `..`
  are resolved before the check.
- A non-writing stage runs with an explicit `--permission-mode default`, so the
  user's `permissions.defaultMode` (`auto`, `acceptEdits`) cannot approve an
  edit for it. Writing stages run with `acceptEdits`.

## What the table covers, and what it does not

The table and the hook protect the cycle's own Bash commands and file edits:
no force-push, merge, branch or ref deletion, push to the base branch, or
reviewer write beyond its comment, in any spelling the hook knows.

They do not cover the other tools the user's configuration pre-approves, such
as MCP tools, plugin tools and other non-Bash tools in `permissions.allow`.
Those run under the user's own configuration, as they do in an interactive
session. The cycle cannot know in advance which tools a user installs, so it
keeps no allow list of them. Before each Claude stage on a GitHub cycle it reads
the configuration the dispatch loads (managed, user and project settings) and
names those tools once in the stage report:

```text
outside the stage table, pre-approved by your configuration: mcp__…__ctx_execute can run code or write files, worth a thought when the cycle runs unattended; also mcp__…__query-docs (the table governs this cycle's Bash commands and file edits)
```

The stage keeps running; the notice is never a stop or a question. A tool is
flagged only when its name suggests it runs code or writes files (`execute`,
`run`, `shell`, `write`, …). That is a hint from the name, not an analysis of
the tool. Flagged tools come first. The notice is at most 600 characters: a
list that does not fit ends in `and N more` rather than being cut, so the flag
is never lost. A read-only tool, such as a documentation lookup or a symbol
search, is listed without a flag. A server-wide approval, `mcp__<server>` or
`mcp__<server>__*`, approves every tool of that server without naming any, so
it is always flagged, as `mcp__<server> (every tool of that server)`; so is
any other MCP rule with a `*`. A managed `permissions.defaultMode` of `auto` or
`bypassPermissions` is named as well. A user or project `defaultMode` is not,
because the dispatch passes its own `--permission-mode`.

That is reasonable in supervised use: the tools are the ones the user chose
for their own sessions, and someone reads the stage report. Reconsider when a
pre-approved tool can run code or write files and the cycle runs unattended,
for example by disabling that server or plugin for cycle runs. Any agent that
runs code from the change under review can be steered by that code. The table
is not a sandbox against hostile code, and nothing here makes it one.

### Inherited MCP tools (#486)

The toolkit neither hides nor pre-approves the MCP tools a stage inherits from
the user's configuration (see
[Agent capability parity](#agent-capability-parity)). A code-executing MCP tool
the user authorized, such as `mcp__…__ctx_execute`, runs outside the command
hook: the hook never sees the code it runs, so its operations are not presented
as supervised by the toolkit.

When `claude -p` denies an inherited tool it does not pre-approve, the denial is
a host limit. The runtime records it as a refusal with the component
`claude_permission`, the stage uses a permitted alternative, and the denial
never invalidates evidence already obtained. It stops progress only when it
prevents an indispensable operation with no valid alternative, and then it is
reported as that host limit. A review that already published a valid receipt
for the current head is recovered from it and continues to the CI gate
([Review verdicts recovered from a receipt](review-cycle.md#review-verdicts-recovered-from-a-receipt-486)).
An implement or resolve stage that published and then reported `BLOCKED` is
judged with the denial among its other refusals, as an auxiliary host limit:
the published state the runtime verifies decides whether it completes (#550).
The denial is never a consent question, in any stage or status: an unattended
run journals no `unattended_denial` decision for it, because the toolkit can
neither grant nor deny an inherited tool.

### Own stage artefacts and dispatch-unique paths (#486)

A simple read (`cat`, `head`, `tail`, `wc`, a native `Read`, or a pipeline that
satisfies [#524](#ordinary-inspection-without-consent-524)) of a stage's own
host artefacts runs without toolkit consent: its tool-result files under the
current Claude session's `tool-results` directory, and its background task
output under the dispatch's `$TMPDIR`. "Own" comes from the runtime and the
host's hook event, never from the agent's claim; symlinks are resolved and
another session's directory is never this one. Expanded, glob, interpreter
and other non-literal forms keep their #524 consent.

The runtime also declares exact evidence files for each dispatch (#563),
including `…/evidence/diff-<random>/accumulated.diff` and the issue snapshot
when supplied. Literal reads of these files use the ordinary table and its
credential, expansion and redirection guards, including quoted `grep`
patterns and semicolon or `&&` sequences of allowed reads. The declaration
does not authorize listing the directory or reading an undeclared sibling.
When a declared diff file needs exact operation consent, its random directory
component becomes a stable placeholder. The command, logical file, repository
and actual stage role remain bound to the grant. Cycle, repository and forever
answers can therefore match a later dispatch, including on resume. A forever
answer for declared evidence is still bound to that repository and role.

A path that only one dispatch can produce, such as a review clone, another
dispatch's `$TMPDIR`, an undeclared diff evidence path or a session's tool-results
directory, is never offered as a repository or forever grant: such a grant
could never match again. The question offers this cycle or a pattern grant.
A Claude host-layer refusal of such a read, which the toolkit does not decide,
is recorded as a host limit; after a valid receipt it never repeats the review.

### Several refused checks in one stage (#664)

<a id="several-refused-checks-in-one-stage-664"></a>

A stage can be refused more than one command it needs. The stop then asks for
all of them at once, so one resume answers them all:

- Every grantable refusal that the runtime would ask about, such as a refused
  mandatory check, becomes its own permission request in the same stop. The
  decisions record lists each one in `permissions` with its complete
  definition (`pattern`, `effective_scope`, `risks`) and its own
  `answer_with`, and its `decisions` count is their number. The report prints
  the first question in full. Every command request shows its operation,
  pattern, risk and `--grant` answer, including a proposed regex that grants
  every matching command.
- An attended run asks about each unanswered refusal before the stage reruns
  once. A decision already in force skips only its own question. For example,
  a host refusal of a command covered by a toolkit grant still lets the user
  answer the other requests. The stop names the IDs still pending.
- A stage gets one rerun after an answer, subject to the usual safety checks.
  An unanswered refusal on that rerun goes into `permissions` for the next
  resume. If an earlier unmatched `--grant` first matches on the rerun, the
  cycle applies it and the stop shows the answer to repeat on resume. The
  definition goes into `grantable` and the stage has used its one rerun.
- The id a pending decision shows (`denial:command_<sha256>`) is the id
  `--grant` takes. An id the record shows without asking about it, for
  example an operation answered for that run only, has its complete
  definition under `grantable`. `grantable` holds definitions only: nothing in
  it was asked and nothing in it is granted.
- When the id grants a pattern the stage proposed, and not only the refused
  command, the pending decision says so and names the pattern. The journal
  marks a truncated excerpt and points to the decisions record for the
  complete pattern and its risks.

On the next run, `--grant` accepts any id listed in `permissions` or
`grantable` of this work item's decisions records and applies it before the
stage is dispatched. The grant is rebuilt from that recorded definition, never
from the journal's bounded and redacted text, and only when it still produces
the same id, scope and risks. A record without a complete definition rebuilds
nothing. The scope limits are unchanged: a role-bound operation stays bound to
its role, and a `forever` answer never reaches a review role.

### Resume answers that cannot apply

A `--grant command_<id>=<answer>` is applied before the resumed operation when
the work item's decisions record holds that id's definition. When it cannot
apply, the preflight note is printed before the stage is dispatched, names which
lookup failed, and the answer is never treated as applied:

- `Failed lookup`: no permission request with that id is recorded for this
  repository and work item; the id is missing or belongs to another one;
- `Failed scope`: the recorded request no longer rebuilds that id with the same
  scope and risks; the decision is stale;
- `no scope for <executor>/<platform>`: the grant was asked for another
  executor or platform.

Nothing is stored for an answer that cannot apply. It is kept for that run
only: if a stage is then refused exactly that operation, the answer applies to
it there, and the stop records the operation's definition under `grantable` so
the same answer persists on the next resume. Check the id against the latest
decisions record; `cycle_journal.py permissions` lists the decisions in force.
A repeated resume with the same answer keeps its recorded scope and never
widens it.

## Reviewers verify in a confined clone

Review and rereview never get commit, push or a change-request write beyond
their comment. When they may verify, they do it only in a disposable clone:

- **Claude** runs in its detached clone with Claude Code's Bash sandbox passed
  by `--settings`: `failIfUnavailable`, no unsandboxed fallback, and
  `filesystem.allowWrite` limited to the clone and the dispatch's `TMPDIR`. Its
  `network.allowedDomains` holds the code hosts (`github.com`,
  `api.github.com`, `bitbucket.org`, `api.bitbucket.org`) plus explicitly selected
  registry domains, the same hosts the
  Codex review profile allows, so `gh` can read the change request and publish
  the comment. That route is open to any sandboxed command, including the code
  under review that a verification runs, and `gh`'s credentials are readable:
  "publishes only its comment" holds for the commands the agent types, not for
  what its test runner executes. A user or project setting that would widen it (`allowWrite`, `excludedCommands`,
  `allowUnsandboxedCommands`, Unix sockets, `enableWeakerNestedSandbox`) stops
  the stage `BLOCKED`, because Claude merges such arrays across sources. A
  sandbox that cannot start is recorded as unavailable. If a failed Bash tool
  result consists of bubblewrap's `Can't find source path` startup error alone
  (text quoted inside the output of a command that ran does not count), the
  runtime journals the affected path as a `sandbox_startup_failure` refusal of
  component `claude_sandbox`, with the missing protected source and Claude
  Code's lack of a supported runtime-owned mount as its cause, shows a stage
  warning, and forces the stage checks to `not_verified` even
  if the agent reports success. On Linux/WSL2 the
  runtime first probes the required isolation. If unavailable, it retains the
  disposable clone and command/edit/publication guards for a static review;
  verification, arbitrary-code tool choices and Docker commands are denied,
  and affected checks are `not_verified`, never passed. No repository code runs
  unconfined. Writing stages whose registry choices or active GitHub publication
  policy require this sandbox may continue edits, but static-only mode denies
  publication as well as verification. It supplies no publication helper and
  denies `git push`; completion cannot claim a confirmed sandbox preflight.
  Retain an unpublished commit and resume the same stage and worktree after
  restoring isolation. A writer that cannot publish cannot complete its stage.
  If even the existing
  static boundary cannot be preserved, the stage remains `BLOCKED`.
  On Linux and WSL2 Claude Code's sandbox needs `bubblewrap` and `socat`
  (`sudo apt install bubblewrap socat` on Debian and Ubuntu, `sudo dnf install
  bubblewrap socat` on Fedora); macOS uses its built-in Seatbelt and needs
  nothing extra. Binaries outside `PATH` are set with the managed settings
  `sandbox.bwrapPath` and `sandbox.socatPath`. `/sandbox` inside Claude Code
  shows what is missing. This applies to Claude reviews or rereviews that may
  verify with configured `allowed_commands`, stages with registry choices, and
  every active GitHub `implement`/`resolve` publication policy, even without
  dependency preparation. Writers also receive their scoped Git write directories.
  Their Bash tests run in that same sandbox: network is limited to code-host
  and selected registry domains, with no Unix-socket or local-binding allowance
  for Docker or localhost services. Use the documented environment-recovery
  process for checks that cannot run; do not execute them outside confinement.
- **Codex** reviewers now get a disposable clone too, under a profile extending
  `:read-only` whose only writable paths are the clone and `TMPDIR`. Before the
  first such review the runtime proves it with the installed CLI
  (`codex sandbox`): the clone and `TMPDIR` must be writable, and a sibling
  `code-cycle-tmp-*`, the clone's parent through `..`, and a symlink out of the
  clone must not. If that cannot be shown, the review stops `BLOCKED`.

The clone and its `TMPDIR` are removed when the review ends. The review still
publishes its comment with the user's `gh` credentials; no further secret is
passed to it.

Native writing/review stages prepare Node dependencies in a separate restricted
sandbox before the agent starts. Preparation has registry-only networking,
an install with lifecycle scripts disabled, a separate contained lifecycle build
only when one is required, persistent evidence and bounded retries; it never
inherits another revision's `node_modules`. Non-publishing Codex stages receive
no default code-host network route, because readable credentials would permit
writes as well as reads. Codex issue review, by the owner's #279 decision,
receives `github.com` and `api.github.com`; #294 denies its stored gh
credentials unless the project explicitly opts out (see
[dependency preparation](dependency-preparation.md#explicit-user-choices)); its
command table still denies publication. Explicitly selected registry domains do
not add code-host domains.

Every Codex stage and preparation sandbox denies credential-store reads:
`~/.ssh`, `~/.aws`, `~/.codex/auth.json`, `~/.claude/.credentials.json`, and
`~/.claude.json`. Only publishing stages retain `~/.config/gh` access by
default. Codex uses `none` filesystem rules; Claude and preparation use
`denyRead`. Claude adds these denials where its Bash sandbox already applies:
an active GitHub policy with confined review verification, registry domains,
publication commands or a Docker grant. Inactive policies retain their normal
tooling; adding credential denials does not enable a sandbox for them. The same
condition selects sandbox configuration checks and the Linux functional probe.
Unavailable isolation selects static-only recovery with verification disabled;
this does not establish credential confinement. Existing paths resolve to their
real targets before rules are
emitted; missing paths are omitted. An explicit per-project
`code_cycle.user_choices.credential_reads` list selects exceptions and is
reported in dispatch and preparation evidence. See
[credential-read exceptions](dependency-preparation.md#credential-read-exceptions).
Issue review keeps the `~/.config/gh` denial: the runtime reads a GitHub work
item with its own credentials and passes the stage a read-only
[issue snapshot](provider-contract.md#runtime-issue-snapshot), so no stage gains
credential access to read it. For an issue-review stop that still names a
denied GitHub credential-store read, use the
[troubleshooting guidance](review-cycle.md#github-credential-store-denied-during-issue-review).

## When a command is denied

Operations outside the table, reads outside the worktree and forbidden edits
enter the existing `ConsentStore` flow. The runtime asks one question at a time
with the exact options **this cycle / this repository / forever / deny**
(**this cycle / deny** for an operation naming a dispatch- or session-unique
path, see [Reusable command consent](#reusable-command-consent-439)).
Unknown and risky operations are questions too. The record includes the full
command or edit target, stage role, reason, exact matching pattern, risk, pros,
cons and alternative. Until answered, an essential request is a
`permission_required` stop, never an agent's terminal `BLOCKED` solely for
lacking an answer.

An operation ID is `command_<sha256>`, computed from its structured pattern and
stage role; `review` and `rereview` share one role key, and a stored `rereview`
decision still matches. Exact grants use the configured-check variant rule
above, or otherwise exact matching except for verified per-dispatch
paths: TMPDIR operands of every program, the values of environment prefixes
that lie in TMPDIR or the checkout, and Docker arguments that do. Membership is
checked after resolving symlinks and `..`. A Docker operation also carries its
directory relative to the checkout, a Compose one the digest and warnings of its
effective configuration, and a configured check its check identity
([Declared Docker checks](verification.md#declared-docker-checks-and-declined-checks)).
Exact grants preserve interpreter code, Git destinations, sensitive paths,
flags and actions. Separately approved regex grants match the normalized
command family described above and retain the same concrete guards.
An allow applies to matching operations in later dispatches and retries of the
selected scope. **This cycle** is keyed by cycle ID and can be reloaded for that
ID; **this repository** persists across issues and resumed runs; **forever**
persists globally for writing and issue-review roles. An allow or a deny applies
in every stage role, whichever role was asked: the decision is the operation or
pattern, and the question says so. A declared evidence file consent binds its
repository and actual role (#563), including with the forever scope. Other
global grants never reach `review` or `rereview`. When decisions of different roles disagree
about one operation, the narrower source wins (this run, then this cycle, then
the repository) as it does for a single grant, so a cycle approval is honoured
while the repository denial stays for later cycles; at equal precedence a denial
wins whatever the order of the stored entries. A later answer replaces an
opposite decision of another role, including a run-only one, and the replaced
entry stays in the revocation audit trail with its reason. An answer can be supplied on resume as
`--grant command_<sha256>=cycle|persistent|forever|deny`.
On resume, each supplied grant is checked against the selected executor and
applied to that dispatch's permission policy before the agent starts, in
whichever role runs first. The decisions record for this work item supplies
the exact operation and effective scope shown by the earlier question, so an
answer can be persisted even when the resumed stage stops on a different
refusal first. `persistent`, `forever`, and `deny` are stored for that recorded
scope in `consents.json` (with `forever` in the global scope); `cycle` is
retained under the cycle ID and can be used on later resumes of that cycle. An
ID that was not asked for this work item, or cannot cover the
selected executor and role, is reported with an actionable reason before the
dispatch. A denial recorded by Claude's
permission layer enters the same consent flow as a hook refusal; without an
answer, the stage stops as `permission_required` with the exact operation.
A global grant outside the declared-evidence exception never covers `review` or `rereview`, because those stages judge
untrusted changes in any repository: their questions offer only **this cycle /
this repository / deny**, a `forever` answer for them is refused, and a stored
global entry for those roles is ignored. A writing-stage grant never authorizes
a review either; a reviewer must be shown and explicitly authorize its own
role's pattern.

**Deny** is stored too. The stage skips the operation and reports affected
checks as `not_verified`, never passed. Its structured `permission_effects`
entries give `command`, `essential` and `check_ids`. Only an essential denied
operation stops the cycle with `HUMAN_INTERVENTION` and the named decision. A
configured check is never essential: an unanswered one is still asked, and a
denied one is recorded `unverified` while the cycle continues to
`VERIFICATION_INCOMPLETE`.
Review stages may use read-only tools such as `sha256sum` on the exact runtime
evidence files supplied to that dispatch. It accepts file operands only and
rejects checksum-list and other option forms. A resume grant that cannot apply
to the selected executor and role is reported with its reason before that
dispatch; grants for a later role do not produce an earlier-stage warning.
Other reads remain subject to the existing workspace and credential-path
checks, and Git and publication operations keep their dedicated guards.
An accessory inspection does not stop completed work; a stage reporting
`BLOCKED` can supply `completed_status` and completion references, which still
pass the normal publication/effect guards. Agent prose is not completion
evidence. For `implement` and `resolve` the runtime classifies every refusal
itself and completes the stage only when the remote head, the local HEAD and
the PR head agree: see
[a publishing stage that reported `BLOCKED`](role-workspace-policy.md#a-publishing-stage-that-reported-blocked-after-a-verified-publication-364).

### Detached and unattended runs

<a id="detached-and-unattended-runs"></a>

A run with no human channel, `--detach` or no terminal on stdin and stderr, has
nobody to answer a question. The policy applies to every hook command-table
refusal in such a run, not only `--detach` (#464):

1. **A saved grant applies first.** An answer stored by #406 (`--grant`, this
   cycle, this repository, forever) is read before anything else.
2. **Otherwise the refusal is a denial that grants nothing.** The runtime
   records it for every refused command with its command, stage, role, rule,
   reason and runtime class (`denial_classification`), and as a pending
   decision (`decision_asked`, component `unattended_denial`, status
   `unanswered`). The decisions record of the cycle lists it afterwards with
   its complete definition, and `--grant command_<sha256>=…` answers it on the
   next run ([Several refused checks in one stage](#several-refused-checks-in-one-stage-664)).
   A denial of an
   inherited MCP tool is classified but never pending: it is a host limit
   ([Inherited MCP tools](#inherited-mcp-tools-486)).
3. **An incidental denial continues.** A stage whose work is done, whose
   publication is verified and whose refusals were only inspection or
   redundant keeps its status. The checks it could not run stay `not_verified`.
4. **An essential denial stops the cycle** with `HUMAN_INTERVENTION`
   (`stop_reason=permission_required`), naming the command, the pending
   decision and the `--grant` that answers it. Several essential denials of
   one stage stop it once, each with its own request (#664). `docker_host` and
   configured-check consent keep `permission_required`; they are persisted as
   pending and the cycle never waits for them.
5. **Sandbox limits are unchanged.** A missing socket, `bubblewrap` or network
   is a real limit of the host, reported as before; this policy does not grant
   it.

An attended run asks as before, and records no `unattended_denial`.

### Review refusals (#577)

An optional read such as a comment URL lookup or a refused `Read` tool call
is a warning once the review has complete evidence. The runtime keeps the
refusal in the journal and creates no pending decision for it. This applies
to both review roles, even when the agent reported a stopped status. See the
[review evidence rules](role-workspace-policy.md#review-refusals-577).
Incidental inherited MCP refusals remain recorded host limits. A command
that can execute another program or write output, such as `env command`,
`rg --pre` or `sort -o`, cannot qualify as an optional read.

A refused operation the verdict depends on, including a required check,
keeps `permission_required` and names the command. An uncertain operation
cannot establish completion. A refusal never grants access or supplies
verification evidence.

An already declined configured check retains its existing verification
outcome. The runtime records the check as unverified and names it in the
verification stop without asking for the same decision again.

**The cause of a `BLOCKED` stage.** A refused command is not assumed to be why
a stage ended. The stop names the cause the runtime verified, apart from the
refusals: the missing completion evidence, a failed publication check, or the
essential refused operation with its command, rule and class. The incidental
refusals of that stage are listed as warnings. A publishing stage that reports
`BLOCKED` without a `completed_status` is judged on its structured result: a
full head, the change request, planned work units and tests that ran for
`implement`, or finding outcomes for `resolve`. With that evidence and a
verified publication the runtime derives `IMPLEMENTED` or `RESOLVED` itself and
records `inferred: true`; without it the stage stays `BLOCKED`. A result that
carries `questions` is waiting for an answer from the user, so it is never
inferred done and never writes a resume point.

**Resume without `--from` and `--pr`.** When a publishing stage's result proves
its work done, the runtime writes a *resume point* to the cycle journal
(`resume_point`, with the change request, the full head, the branch and the
next stage), whether the stage completed or ended `BLOCKED` with no refused
operation it needed. Running the same work item again reads it: `implement`
resumes at `review` and `resolve` at `rereview`. It is used only when the
earlier run recorded its stop, no later stage began, the persisted state is
consistent, and the change request is open at the recorded head. Any mismatch
stops the run and names it. The resume is idempotent: it is recorded
(`auto_resume`, with the block reason, the recovery stage and the checks made),
a second rerun beside a run still in progress is refused, and once a stage of
the resumed run has begun nothing is left to resume. A pull request existing is
not completion. `--no-auto-resume` starts the work item over; `--from` and
`--pr` resume by hand as before.

List or revoke decisions with `consent_control.py list|revoke --repo owner/repo
--executor claude`; revoke also needs `--grant-id command_<sha256>`, with
`--global` to select a global record. The next dispatch reloads decisions so
revocation takes effect from the next stage. The consent store stays outside
the checkout; revocation retains an audit record.
Cycle entries can be selected with `--cycle-id <id> --task-id <work-item>`.
Both selectors are required together. Revoking a decision absent from the
selected scope exits with an error naming that scope; it does not revoke an
entry from another scope or report a silent success.
Resuming a work item reloads its command-consent cycle lineage; a second work
item starts a separate lineage and does not receive cycle-only decisions.

## Sensitive operation consent (#457)

PA-25 to PA-29 and publication under PA-31 use a warning, explicit consent and
an audit record. Force-push warns about rewriting published history, base pushes
about changing the integration target, and ref deletion about removing a ref
others may use. They offer **this cycle / deny** only. Consent binds the resolved
remote identity, exact ref and old/new SHAs; a changed binding asks again.
Patterns, repository and global grants do not authorize these ref operations.
Binding resolution first asks for separate, cycle-only, role-bound consent to
run host-side Git inspection outside the stage sandbox. The warning explains
that the selected repository configuration can execute programs and contact
endpoints. No selected Git inspection runs before that consent. This applies
to repository selectors (`-C`, `--git-dir`, `GIT_DIR`), runner directory changes,
and URL or configuration overrides too. Inspection consent never authorizes
the ref operation: after inspection, a second consent binds its resolved refs
and SHAs. A real inspection failure retains its cause.
Literal `url.*.insteadOf` and `url.*.pushInsteadOf` settings take part in binding
resolution, including case-insensitive Git section/key spellings. The bound
remote is the effective push endpoint after those rewrites.
An explicit repository operand also takes precedence over `--repo`, as it does
for Git itself. Rewrites apply to named remotes and literal endpoint operands.
Relative local endpoints use Git's effective selected working directory.
Old-ref inspection pins that resolved endpoint, so a rewrite is not applied
again when reading the SHAs shown in consent.

Pushes outside the ordinary `origin`/explicit-branch path, including another
remote, a URL, inferred destinations, tag-publishing flags, tags or other refs
and executing options, also use this inspection
and exact ref-consent flow. The warning states that tags, other refs and other
remotes are outside publication-audit coverage. When the command also carries
an executing option or alias (`--receive-pack`, `--exec`, `-c`), the question
keeps the warning that it can execute programs. Patterns never authorize these
exceptions. The ordinary working-branch push stays outside this flow and needs
no consent: `git push origin HEAD:<branch>`, and the plain `git push [-u]
origin HEAD|<branch>` under the conditions in the hook-arguments list above
(no runner, variable prefix, global option or compound command, a local branch
source and no remapping configuration).
Inspection identities normalize command tokens and dispatch temporary paths,
so an equivalent spelling on resume retains its inspection consent.
This converts argument-guard exceptions (PA-20) to disclosed consent
without adding a toolkit veto.

Credential reads use recorded exact consent under #457. Implement and resolve use normal scopes; review, rereview, verify, issue_review, security and coordinate require fresh cycle-scoped consent for the exact role and store, never inherited from another role or authorized by a pattern, repository or global grant. Only the approved store is removed from sandbox deny-read rules. `gh auth token` remains guarded. Every access stays audited.

Git configuration edits warn that a later allowed Git command can execute a
program, including host-side inspection outside the stage sandbox. Linked
worktrees share the common Git directory: editing its config also changes the
user's main repository. The tool hook matches the approved command or tool and
target; file-edit consent does not bind individual keys or replacement text.
The sandbox write exception permits the whole approved file. The consent
warning discloses that scope.

## Reduced-guarantee consent (#458)

User-owned settings that disable the stage command hook, enable a `tool.check`
plugin that can override it, or widen Claude's configured sandbox trigger a
`reduced_guarantee_consent` question before dispatch. An unprovable Codex review
clone triggers the same question. The warning names the effective setting or
failed confinement probe, normalized source (repository settings use their
repo-relative path so consent survives an isolated review clone), configuration layer, executor,
disabled guarantees and configuration fingerprint. It lists force-push, base
push, ref deletion and credential access among the operations the toolkit
cannot guard after the guarantee is removed.

Consent binds to that exact record. A changed value, source, layer, executor,
disabled guarantee, provenance or fingerprint asks again. User configuration
can be allowed for this cycle, this repository, or globally in implement,
resolve and verify. Review and rereview can be allowed for this cycle or the
repository only when the defeating configuration is trusted. Configuration
from the untrusted change under review permits cycle scope only. Every answer,
including denial, is recorded. An allow dispatches with the reduced guarantee
and keeps other guards in effect.

Managed `allowManagedHooksOnly` (and managed hook disabling) stays an executor
policy limit. Consent does not override managed policy, an executor limit, OS
permissions, provider protection or infrastructure failure. This remains true
for native sandbox prerequisites outside the Codex review clone-confinement
case. The setting-specific warning and decision are included in the stage
journal and final cycle report.

Publication without a confirmed sandbox receives an explicit reduced-guarantee
warning and operation consent. This covers publication only; configured tests
remain #291. It creates no host-side push fallback. A host permission denial,
OS restriction, missing executable, infrastructure failure or provider branch
protection is still a real limit, with its actual cause, never a consent grant.

The publication audit records an approved move as `authorized_operation` only
when remote identity, exact ref and old/new SHAs all match an allow. Unmatched
observed moves retain the existing breach/external-change classification. Its
coverage is the cycle branch, base branch and protected branches; tags and
other refs are out of scope. Merging and closing remain role contracts.
PA-30 is a role contract with PA-14: a forever grant reaches review or
rereview only when it binds the repository and role of a declared evidence
file (#563). Cycle and repository consents retain #500 behaviour subject to
the evidence-file and credential-read rules above.

The hook inspects directly expressed operations, including known Git global
options. Interpreter internals cannot be inspected: their restrictions depend
on external isolation, filesystem permissions and code-host protections.
Foreground and verification-timeout safeguards remain in force.

The stage report lists each refused command, read from Claude's
`permission_denials` and the hook's stream. A denied `docker compose …` in a stage that then reports
`BLOCKED` becomes the `docker_host` environment blocker and enters the
[grant flow](routing.md) (`stop_reason=permission_required`,
`--grant docker_host=…`). On Linux the Claude grant opens every reachable Unix
socket for that dispatch, while the command table permits only the five listed
Compose subcommands. The grant also permits writes to Docker's configured
`DOCKER_CONFIG` directory (`~/.docker` by default), which may hold persistent
contexts, plugins and credential-helper configuration. That scope is stated in
the consent disclosure; a persistent decision made before this write was part
of its scope is asked for acceptance again. Project-defined `DOCKER_CONFIG` and
`BUILDX_CONFIG` values remain intact. The resolved path may not be the user's
home directory or an ancestor of it; that configuration is refused so the
grant cannot expose other files under `$HOME`. The runtime probes a tiny `docker build`
inside the sandbox so it exercises Buildx state writes as well as socket
reachability. When the executor cannot make Docker's state directory writable
and Buildx reports a state-write failure, it retries with `BUILDX_CONFIG` in
the dispatch `TMPDIR` and records the fallback. Other failures retain their
actual error, leave Docker-dependent checks `not_verified` and let independent
work continue. `docker.host_socket_access: true` pre-authorizes both scopes.
Docker access is in practice root on the host.

Codex rejections are not reported this way yet: how `codex exec` reports a
command its sandbox or execpolicy refused has not been verified.

## Worktree setup decisions

The runtime's [worktree setup](configuration.md#worktree-setup) (#589) asks
through the same consent broker, with its own kind,
`worktree_setup_consent`. The runtime acts on these decisions itself: they are
never handed to an executor, never appear in a stage's command table, and their
scope names `runtime` as executor, so one answer holds whichever agent a stage
is routed to.

| Question | Bound to | Asked when |
|---|---|---|
| Run a setup command | the exact command text and where it runs: implement and resolve worktrees, or review clones | a declared `run` step applies to the stage and has not run in that checkout |
| Copy local files to review clones | the exact list of source and destination paths | the working configuration sends local files to a review, rereview or verify clone that the base branch does not declare |
| Copy a template to a missing `env_file` | the exact list of template and destination paths | nothing is declared, a Compose `env_file` is missing and a tracked template exists |

Each question offers this cycle, this repository or deny. Forever is never
offered: these decisions name paths and commands of one repository. A changed
command or list is a new question. Deny skips the step and the stage continues.
An unanswered question stops the cycle with `permission_required` before the
agent starts; `--grant <id>=cycle|persistent|deny` answers it on the next run.
A repository answer is stored in the consent store, listed with the other
decisions and revocable in the same way.

The question never shows file contents, only paths and command text.

When the executor's own deny rule hides a file the setup handles, the stage's
result names the rule and its settings file, and no sandbox grant is offered
for that blocker: a toolkit grant cannot lift an executor rule (see
[Agent capability parity](#agent-capability-parity)).

## Limitations

- **Codex has no per-stage command table.** Its isolation is files and network
  only; it is not a security guarantee equivalent to Claude's.
- **`--ignore-rules` drops the user's `forbidden` rules** in
  `~/.codex/rules` for Codex stages, along with their allows.
- **Writing stages run with the user's credentials.** Implementation and
  resolution keep using `gh` as the user, within their table.
- **Non-Bash tools the user pre-approved** (MCP and plugin tools) stay governed
  by the user's configuration, not by the table or the hook. One that runs code
  can do anything the user can, `git push` and `.git/config` included. The
  stage report names them; see
  [What the table covers](#what-the-table-covers-and-what-it-does-not).
- **Orca, Bitbucket, Plane and Jira** cycles keep the earlier behaviour until
  their own tables exist (#265 for Orca).
- Not yet verified: whether a Codex execpolicy `allow` rule makes `codex exec`
  run a command outside its sandbox.

## Global opt-in

`cc-host-permissions` (runtime component `host_permissions.py`) manages an
**optional** global set in `~/.claude/settings.json` and
`~/.codex/rules/default.rules`, for interactive sessions only. A cycle never
needs it and never writes it.

- It allows only reading and Git queries. No verification, write, commit,
  push or pull request: those are granted per stage and per project. It is not
  the union of the stage tables.
- A prefix rule allows every option after the prefix, and the global set has
  no hook to check them. So `git diff`, `git log` and `git show` (whose
  `--output` writes any file) and `git grep` (whose `-O` runs a program) are
  left out; they still prompt. The allowed queries can read whatever the user
  can, and `gh` uses the user's credentials.
- Applying again withdraws an entry an earlier version added and this one no
  longer includes.
- It denies force-pushes, merges and the deletion of branches or remote refs.
  A prefix rule cannot see every spelling (`-uf`, a `+refspec`), so these
  denies narrow interactive sessions without the hook's guarantee.
- It preserves every hook, setting and rule already there, backs up each file
  before changing it, and adds only missing entries, so applying twice changes
  nothing.
- Claude's settings carry no markers, so the entries it created are recorded in
  `~/.config/code-cycle-toolkit/host-permissions.json`; in Codex's rules the
  block sits between marker comments and its hash is recorded.
- Reverting removes only those entries and keeps later user changes. An entry
  or block edited by hand is never overwritten or removed: it is reported as a
  conflict (exit status 3).

Check Codex's rules by hand with the installed CLI:

```bash
codex execpolicy check --rules ~/.codex/rules/default.rules -- git status
codex execpolicy check --rules ~/.codex/rules/default.rules -- git push --force origin x
codex execpolicy check --rules ~/.codex/rules/default.rules -- git push origin x
```

They print `allow`, `forbidden`, and no matched rule. Claude has no equivalent
command; `host_permissions.py validate` checks only that the settings still
parse and the managed entries are well formed.

---

[← Role workspace policy](role-workspace-policy.md) · [↑ Documentation index](README.md) · [Instrumentation internals →](instrumentation.md)
