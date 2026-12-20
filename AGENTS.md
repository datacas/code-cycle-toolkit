# General tool and documentation routing

- For project source code, symbols, references, implementations, and edits, use Serena first when available.
- For any external library, framework, SDK, API, CLI, protocol, database, platform, or third-party service, use Context7 before relying on model memory when Context7 is available.
- Prefer documentation that matches the exact version used by the project.
- Use Context7 especially for:
  - version-sensitive APIs
  - configuration
  - command-line syntax
  - deprecations
  - migrations
  - integration details
  - supported features
  - breaking changes
  - exact method signatures or options
- Do not assume an API, option, command, configuration key, or behavior exists solely from prior model knowledge when current documentation can be checked.
- If Context7 does not contain the dependency, is unavailable, or returns incomplete information, fall back to official vendor documentation or another authoritative source.
- For current product behavior, release information, vendor-specific features, or documentation not indexed by Context7, prefer official documentation or authoritative web sources.
- Do not use Context7 for the project's own source code; use repository navigation tools such as Serena instead.
- Do not query Context7 for generic programming knowledge that is stable and not version-sensitive.
- Serena and Context7 are optional capabilities. Their absence or failure must never block the workflow.
- If a preferred tool is unavailable, continue using the best available fallback.
- When documentation and project code disagree, treat the project's installed version and actual runtime behavior as authoritative, and use documentation to explain the discrepancy.
- Verify uncertain or version-sensitive claims before modifying code based on them.
- Avoid unnecessary documentation lookups when the answer is already clear from the local codebase or from stable language fundamentals.

## Routing priority

1. Project code, symbols, references, and edits → Serena when available.
2. External libraries, frameworks, SDKs, APIs, CLIs, databases, and platforms → Context7 when available.
3. Current vendor or product documentation not covered by Context7 → official documentation or authoritative web sources.
4. Stable, generic programming knowledge → model knowledge is acceptable.
5. If a preferred tool is unavailable → use the next best source and continue; never block the task.

## Core principle: agent capability parity

Code Cycle Toolkit is an orchestrator, not an additional permission authority. This rule is mandatory for every new implementation and every review (issue #450).

- Any operation that the underlying agent can run directly in the same environment, with the same credentials and permissions, must also be executable through the toolkit.
- The toolkit may explain a risk and ask for explicit consent. Once the user authorizes the operation, it adds no further veto.
- A toolkit-only policy never turns an executable operation into `BLOCKED`, `HUMAN_INTERVENTION` or `not_verified`, and never skips or downgrades an executable check because the toolkit does not recognize its command.
- Permissions, decisions, commands and outcomes are recorded without changing what the agent can do. Report a real limit of the agent, the operating system, the provider or the infrastructure, and look for an alternative; the user's consent does not remove a real limit or an authorization boundary the user defined.
- The same rule applies to Claude, Codex and any future agent, according to what each can really do.
- A review treats a new toolkit-only veto as a finding.
- The owning page is `docs/host-permissions.md#agent-capability-parity`. `docs/capability-parity-audit.md` classifies every toolkit-owned restriction as a real limit, a role contract or a toolkit veto. A change that adds a restriction adds its row there.

Acceptance rule: if an operation works when requested directly from the same agent in the same environment, Code Cycle Toolkit must not be the reason it fails.

## Documentation

- A change that alters visible behaviour, a command, a stored schema or a configuration key updates the page in `docs/` that owns that concept in the same pull request. `README.md` only changes when a skill or an entry point is added or removed; otherwise it links.
- A review treats a visible change without its `docs/` page as a finding.
- Before closing a work item, check whether its behaviour is already documented, and say so in the pull request description.
- Every work item, whatever its type, reviews the documentation it may affect before it is closed: the owning `docs/` page, `docs/README.md`, and the documentation GitHub shows (`README.md`, `CONTRIBUTING.md`, `AGENTS.md`, `SECURITY.md`, issue and pull-request templates, skill `SKILL.md` files). Update what the change makes stale or incomplete, add what is new, and remove what no longer exists.
- The pull request description lists the documentation reviewed and states either what was updated or why nothing needed to change. A review treats a missing documentation review as a finding.

## Issue planning

- Every new issue gets exactly one milestone and one priority label (`P0`–`P3`) when it is created. An issue without a milestone is untriaged. The milestones and their exit criteria are in `docs/ROADMAP_V2.md`.
- Pick the milestone by the outcome the issue serves, not by when it will be done. When none fits, propose a new milestone in the issue instead of leaving it empty.
- `P0` is the critical path of 2.0, `P1` is needed for 2.0 after it, `P2` is measurement or conditional work, and `P3` is deliberate or deferred work.
- `priority: urgent` marks work that blocks cycles today. It is orthogonal to the milestone and the `P` label, and is removed when the blocker is fixed.
- Add every new issue to the "Code Cycle Toolkit roadmap" GitHub Project of the repository and set its `Priority` field to match its `P` label, unless the project's auto-add workflow already did. `Order` is only set for issues in the integration sequence of `docs/ROADMAP_V2.md`.
- A change to a milestone's content or a new milestone updates the milestone table in `docs/ROADMAP_V2.md` in the same pull request.
- The roadmap update for an issue (state, milestone, priority or scope) goes in the pull request that works on or closes that issue: that pull request updates the issue's entries in every section of `docs/ROADMAP_V2.md` that lists it (the milestone row and any sequence or list), as a task of the same piece of work. One issue never gets a second pull request only to update the roadmap.
- An issue created separately, with no pull request of its own, may be recorded in a documentation-only roadmap pull request. Owner decisions that live only in the roadmap (the release rule, milestone re-scopes) stay there.
