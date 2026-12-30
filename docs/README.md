# Documentation

[← Back to the project README](../README.md)

Guides are listed in reading order. Each one has one main topic and links to the others instead of repeating them.

## Learn and use

| # | Guide | Read it when you want to… |
|---|---|---|
| 1 | [Getting started](getting-started.md) | install the toolkit, authenticate providers, and run a first cycle |
| 2 | [Workflows](workflows.md) | choose between single skills, the manual cycle, the orchestrators, and the runtime driver |
| 3 | [Skills reference](skills.md) | know what each of the sixteen skills takes, does, and returns |
| 4 | [Review lifecycle](review-cycle.md) | understand stable `REV-xxx` finding identities, review publication, severities, statuses, dispositions, and run lines |
| 5 | [Verification](verification.md) | know what counts as evidence and when a stage stops to ask |
| 6 | [External contributions](external-contributions.md) | submit and review contributions from outside the project |

## Configure and operate

| # | Guide | Read it when you want to… |
|---|---|---|
| 7 | [Routing and models](routing.md) | change models, executors, efforts, or fallbacks, or try Jev or a calibration |
| 8 | [Configuration](configuration.md) | look up every `.code-cycle.yml` key, invocation parameter, CLI flag, and environment variable |
| 9 | [Providers](provider-contract.md) | combine GitHub, Plane, or Jira with GitHub or Bitbucket |
| 10 | [Telemetry and `cc-stats`](telemetry.md) | know what is recorded locally and read the report |
| 11 | [Optional workspace tools](workspace-tools.md) | know which host tools help, what they are not, and how dispatched stages see them |

## Reference and design

| Document | Contents |
|---|---|
| [CodeCycleToolkit 2.0 roadmap](ROADMAP_V2.md) | Approved strategy, execution modes, decisions, issue dependencies and milestones; planned capabilities are not implementation claims. The pull request that works on or closes an issue updates that issue's roadmap entries, so no issue needs a second pull request only for the roadmap |
| [Role workspace policy](role-workspace-policy.md) | The write permission each dispatched role has, and which executors can enforce it |
| [Recovery checkpoints](recovery-checkpoints.md) | How an interrupted or quota-stopped writing stage keeps its exact worktree: capture, integrity, secrets, retention, writer lock, adoption and the operator commands |
| [Host permissions](host-permissions.md) | The agent capability parity rule, each stage's closed command table, how Claude and Codex enforce it, their limits, and the opt-in global set |
| [Capability parity audit](capability-parity-audit.md) | Every toolkit-owned restriction classified as a real limit, a role contract or a toolkit veto, with the issue that converts each veto and its parity baseline per executor |
| [Native parity runs](native-parity-runs.md) | The manual procedure that runs the audit's baselines with the real `claude -p` and `codex exec` and compares them with the toolkit's consent decision |
| [Stage registry and execution plan](execution-plan.md) | Static stage/control metadata and the validated, versioned `ExecutionPlan` contract |
| [Dependency preparation](dependency-preparation.md) | Frozen Node installs, user-selected tools/integrations, registry access and setup evidence |
| [Native preparation campaign](dependency-preparation-campaign.md) | Observed native validation failures and the remaining host validation for #279 |
| [Instrumentation internals](instrumentation.md) | Design reference: the comment record, paired review, routing v1, executor dispatch, telemetry schema |
| [Codex plugin adapter contract](../skills/cc-orchestrator/references/codex-plugin-cc.md) | Discovery, handoff, and failure rules for Claude + Codex mode |
| [ECC comparison](ecc-contrast-2026-10-10.md) | Dated comparison with the toolkit code and backlog; architectural ideas to adopt, in Spanish |
| [Repository Knowledge & Learning](repository-knowledge-learning-design.md) | Approved design proposal: discovery, obligations, evidence, authority and cost controls; not an implemented capability |
| [Knowledge Discovery backlog](repository-knowledge-discovery-backlog.md) | Ten implementation deliveries, dependencies and traceability to the design acceptance criteria; learning remains deferred |
| [Plan de instrumentación y routing](Plan%20de%20instrumentaci%C3%B3n%20y%20routing.md) | Historical design plan, in Spanish. Superseded by the documents above where they differ. |

## Project

- [CHANGELOG](../CHANGELOG.md): released and unreleased changes
- [CONTRIBUTING](../CONTRIBUTING.md): authoring rules, validator, release checklist, and the [CI fast path for non-code changes](../CONTRIBUTING.md#non-code-changes-take-a-fast-path)
- [SECURITY](../SECURITY.md): how to report a vulnerability

---

[↑ Project README](../README.md) · [Getting started →](getting-started.md)
