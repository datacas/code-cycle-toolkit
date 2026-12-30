# External contributions

This procedure applies to every pull request from outside the project. Read the
complete diff, including every change under `.github/`, before running any code
locally or approving a workflow run. A pull request description, passing checks,
or a contributor's history does not replace review of the diff.

## Review the contribution

1. Confirm the pull request links an issue, addresses one concern, discloses AI
   assistance, and lists verification commands with their results. Confirm that
   changes to workflows, installers, permissions, hooks, or dependencies were
   agreed in the issue before the pull request was opened.
2. Read every changed line and its surrounding context. Trace changes to
   scripts, generated files, dependencies, and configuration to the behavior
   they affect. Do not execute code or approve workflows until this review is
   complete.
3. If the pull request changes CI, installers, permissions, hooks, dependencies,
   secrets, or agent configuration, complete a security audit before approval.
   Review the full diff for secret exposure, untrusted input, privilege changes,
   and unexpected network or file access. Record the audit and its result in the
   pull request.
4. Run the relevant checks and inspect their results. Record the head SHA you
   reviewed, then confirm the CI result and the merge use that same SHA. Merge
   only that reviewed head after its required checks pass. If the head moves,
   review the new changes and confirm checks for the new head before merging.
5. Apply the same review to each contribution. Earlier merged pull requests do
   not reduce the review required for later ones. Merged contributions alone
   never grant write access; access is a separate maintainer decision under the
   project's access policy.

## Repository settings this procedure depends on

Maintainers must verify these settings in GitHub and keep them in force:

- In GitHub Actions' fork workflow approval setting, select **Require approval
  for all external contributors** so every external contributor's workflow run
  requires maintainer approval before it runs.
- Protect the default branch so required checks must pass before merge and
  changes cannot bypass the review and check requirements.
- Require pull requests for changes to the default branch and retain the head
  SHA in the review and CI records so maintainers can confirm they refer to the
  same commit.

If a setting is unavailable or changes, maintainers must restore the control or
update this procedure before relying on it.
