# Recovery checkpoints

An interrupted writing stage must not lose its work, and must not make anyone
guess whose work a dirty worktree holds. Since #503 the runtime keeps a durable,
scoped checkpoint of an `implement` or `resolve` stage's worktree, and a quota
stop hands that worktree to the configured fallback in the same stage (#525,
see [routing](routing.md#quota-handoff-in-a-writing-stage)).

`scripts/recovery_checkpoints.py` owns the checkpoints. Nothing here is a
second state engine: the metadata extends the dispatch-attempt history and the
cycle journal in the telemetry store, and the content is ordinary Git objects.

## When a checkpoint is taken

In a production cycle, for a stage whose workspace policy is `workspace_write`
and whose dispatch runs in a Git worktree:

| Kind | When |
|---|---|
| `baseline` | when the dispatch attempt is opened, before the executor can edit |
| `quota_handoff` | after a finished process reported `quota` |
| `interrupted` | when the cycle is interrupted (`SIGINT`, `SIGTERM`) during the attempt |
| `operator_adopted` | when an operator adopts later edits (see [Adoption](#adoption)) |

An abrupt termination (`SIGKILL`, power loss) takes no checkpoint at that
moment. The `baseline` of the attempt is then the last completed checkpoint,
and whatever changed after it is an ambiguous edit: the attempt-start record
and its timestamp never prove who made it.

A checkpoint that cannot be taken is journaled (`recovery` /
`checkpoint_failed`) and never stops the stage by itself. A stage without a Git
worktree takes none and keeps the earlier reconciliation unchanged.

## Durability and idempotency

Each checkpoint is bound to repository, work item, change request, cycle,
stage, attempt, workspace (the worktree's real path), branch, HEAD, the secret
rule digest and its parent checkpoint. The order is fixed:

1. an intent row with status `pending` is written before any object;
2. the staged state and the worktree state are written as trees through private
   index files, so the real index, the worktree and the branch are never
   touched;
3. a checkpoint commit (worktree tree, parents HEAD and an index commit) is
   created, and only then the private ref `refs/code-cycle/recovery/<id>`,
   created with "must not exist" semantics;
4. the row becomes `complete` or `incomplete`.

Git is asked to `fsync` objects and refs (`core.fsync=committed`). A crash
before step 3 leaves a `pending` row without a ref; `inspect` (or
`reconcile_pending`) marks it `failed`. A crash after step 3 leaves a ref whose
commit message carries the checkpoint's metadata and the fingerprint taken at
capture. Reconciliation finishes the row using that record, so verification can
still distinguish an unchanged worktree from a later edit. If an older capture
left only a ref without a fingerprint, its intact objects still support
inspection and restore, but cannot prove the current worktree matches.
Capturing the same content again for the same attempt and stage returns the
existing checkpoint and records the repetition as `duplicate`, so
repeated recovery never creates a second logical checkpoint.

Verification (`inspect`) reports, without changing anything:
`corrupt_metadata`, `missing_ref`, `missing_objects` and `wrong_scope` as
integrity problems, and the worktree state as `matches`, `fingerprint_changed`
(edits after the checkpoint), `head_advanced` or `head_changed`.

## What a checkpoint covers

Captured exactly: text and binary content, staged and unstaged states
separately (a file staged once and edited again keeps both), untracked files
that are not ignored, deletions, Git-representable modes, symlinks (their target
text, never dereferenced), and submodules by gitlink SHA only.

Changed regular files are stored unfiltered, so the checkpoint holds the bytes
on disk and not what line-ending or encoding conversion (`core.autocrlf`,
`text`, `eol`, `working-tree-encoding`, `ident`) would store. `restore` writes
those bytes back after Git's checkout. It recreates native symlinks and
preserves links already represented by a regular file at capture time, as can
happen with `core.symlinks=false` on Git for Windows. If the platform refuses
to create a link or a file cannot be rewritten, the checkout representation
stays and `restore` reports `matches: false`.

A path with a `filter` driver (Git LFS, an encrypting filter) is the
exception: it keeps the blob its clean filter produced, so content the driver
keeps out of the object store stays out, and the driver's smudge filter
restores it. A staged-only regular file whose bytes on disk are unreadable,
larger than 32 MiB or hold a credential keeps only the already-scanned staged
blob and makes the checkpoint incomplete. The checkpoint commit names paths
that keep a cleaned blob in `filtered`.

The fingerprint covers on-disk bytes of staged-only files as well as unstaged
and untracked files. A write that produces the same Git-cleaned blob can still
change the fingerprint. Existing checkpoints compare with their original
fingerprint format.

Never captured: ignored files, sockets, devices and FIFOs, and secrets.
Reported as unsupported: dirty submodules, nested repositories, unmerged index
entries, and content that changed while the checkpoint was being taken.

A checkpoint that had to exclude a relevant path or could not represent one is
`incomplete`. It is still kept as evidence, but it is never used for an
automatic handoff: the stage stops with `checkpoint_incomplete` and names it.

### Secrets

Exclusion runs before anything reaches the Git object store, on staged,
unstaged and untracked content alike, and fails closed: a file that cannot be
read or is larger than 32 MiB is excluded (`scan_failed`), and a scanner or
configuration failure makes the whole checkpoint `failed` or `incomplete`.
Git receives the scanned worktree bytes on standard input, including when a
configured clean filter handles the path.

- **Paths** (rule version 1, case-insensitive): `.env`, `.env.*`, `*.pem`,
  `*.key`, `*.p12`, `*.pfx`, `id_rsa*`, `id_ed25519*`, `id_ecdsa*`, `id_dsa*`,
  `.npmrc`, `.netrc`, `_netrc`, `.pypirc`, `.git-credentials`,
  `.aws/credentials`, `credentials.json`, `secrets.json`. The templates
  `.env.example`, `.env.sample`, `.env.template` and `.env.dist` are captured.
- **Content**: the credential formats and private-key blocks the cycle journal
  already redacts (`cycle_journal.contains_credential`), with no new
  dependency.
- **Repository additions**: `code_cycle.recovery.secret_paths` in
  `.code-cycle.yml` adds patterns; it can never remove a default. A value that
  is not a list of strings, or a file that cannot be parsed, makes the
  checkpoint `incomplete` (`secret_rules_invalid`, `secret_rules_unreadable`).

```yaml
code_cycle:
  recovery:
    secret_paths: ["*.vault", "private/*"]
```

An excluded file stays untouched in the worktree; only its path and a reason
code (`secret_path`, `secret_content`, `scan_failed`, `special_file`) are
recorded. A staged secret is put back to HEAD's version in the checkpoint's
index tree, never in the real index. Path exclusion and content scanning reduce
exposure; they cannot guarantee that every secret is detected.

## Retention

Retention is lifecycle-based. A checkpoint with a ref and status `complete` or
`incomplete` is eligible for explicit pruning once it is discarded or once
it is consumed by a later successful stage of its scope and its cycle is
terminal. In either case, no active checkpoint or unconsumed adoption may
depend on it. This also applies to checkpoints of kind `interrupted`.
The refs protect the objects from ordinary `git gc` and `git prune`. They live
under `refs/code-cycle/`, outside the branches and tags included in toolkit
pushes.

Pruning is explicit and auditable: `prune --dry-run` lists what would go;
`prune` deletes each ref only if it still points at the recorded commit, then
sets `pruned_at`. An interrupted prune is finished by the next one. Rows,
fingerprints and provenance survive content pruning. The refs and objects have
the repository's own permissions; the metadata has the telemetry store's.

## Writer lock

A writing stage takes `code-cycle-writer.lock` in the worktree's Git
directory before dispatch and releases it after the attempt. A second toolkit
writer on the same worktree is refused before it dispatches, naming the
holder. A lock whose holder process no longer runs on this host is reclaimed,
and the old lock is kept next to it as evidence; an unreadable lock is treated
as held until `unlock` removes it. A lock the toolkit cannot write is journaled
(`lock_unavailable`) and does not stop the stage. A release that fails is
journaled (`lock_release_failed`) and never replaces the stage's own outcome.

Acquisition, stale-record replacement, release and `unlock` serialize their
record changes with an OS advisory lock on `code-cycle-writer.lock.guard`.
That empty guard file stays in the Git directory so every process locks the
same file; process death releases its OS lock. Threads in one process also
serialize these changes. Separate lock instances in the same process cannot
replace each other's live record, and release checks a unique ownership token.

The lock excludes other toolkit writers only. An editor, a shell or another
tool can still change the worktree, and no lock can attribute such a change.
That is why the fallback re-verifies the checkpoint immediately before it
starts.

## Adoption

Edits after the last completed checkpoint are adopted only by an explicit
operator command, never by an executor and never automatically:

1. `inspect` shows the checkpoint, its integrity and the worktree's current
   fingerprint;
2. `adopt --confirm-fingerprint <sha256>` checks that the inspected fingerprint
   is still the worktree's, records the adopted state as a new
   `operator_adopted` checkpoint (the original is preserved), and records the
   operator's identity (the authenticated `gh` login, or the local user, with
   its source) and time;
3. the next `--from` resume of that stage on that exact worktree consumes the
   adoption once, atomically, after recomputing the fingerprint immediately
   before dispatch.

Adoption is bound to repository, work item, change request, stage, workspace, HEAD,
fingerprint and its anchor checkpoint. It is a separate provenance from #389's
`operator_attested`. It never establishes executor authorship, grants no
permission, is not functional verification, skips no required check, and
cannot adopt content the secret exclusions refuse.

Both `implement` and `resolve` resumes consume only an adoption for their own
stage, including a clean worktree whose adopted changes are local commits.
An `implement` resume without one keeps its existing `--continue`
behavior; an adoption for another stage is left unconsumed. When an adoption
exists for a dirty `resolve` worktree, it takes precedence over a quota handoff
record of the same worktree. A failed adoption lookup is journaled
(`adoption_lookup_failed`) and treated as no adoption; it never blocks the
resume by itself.

## Operator commands

`python3 scripts/recovery_checkpoints.py --database <telemetry.sqlite> <command>`:

- `list --repo <owner/repo> [--task <id>]` lists checkpoints and their status;
- `inspect --checkpoint <id> --cwd <worktree>` finishes interrupted captures and
  reports integrity and the worktree state;
- `restore --checkpoint <id> --cwd <worktree>` recreates the index and the
  worktree on a clean worktree at the checkpoint's HEAD; it refuses any other
  state and never overwrites work;
- `adopt --checkpoint <id> --cwd <worktree> --confirm-fingerprint <sha256> --stage implement|resolve`;
- `discard --checkpoint <id>` marks an abandoned checkpoint discarded;
- `prune [--repo <owner/repo>] [--dry-run]`;
- `unlock --cwd <worktree> --confirm-pid <pid>` removes a stale writer lock
  whose holder no longer runs.

Every command except `list`, `inspect` and `prune --dry-run` is journaled with
the operator's identity. These are the operator's own direct operations: recovery ambiguity
stops the automatic path only, never what a user can run directly (#450).

## Limits

- Checkpoints cover one worktree's Git-representable state. They do not cover
  ignored build output, files outside the worktree, dirty submodule content or
  external services.
- Windows has no process-group exit proof, so a quota stop there still stops
  instead of rerouting (see [routing](routing.md)).
- Recovery grants no approval and skips no mandatory check; the recovered work
  is reviewed and verified like any other change.
