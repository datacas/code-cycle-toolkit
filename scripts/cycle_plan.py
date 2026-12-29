"""Plan revisions and verification barriers for the existing native stage loop."""
from __future__ import annotations

import json
import re
import hashlib
import shlex
from dataclasses import replace
from typing import Any, TYPE_CHECKING
from review_contract import PLAN_DIGEST_FAILURE

if TYPE_CHECKING:
    from .plan_service import invalidate_head, persist_plan, receipt_for, require_security
    from .cycle_journal import events as journal_events
    from .cycle_history import HistoryError, command_digest, restore_plan
    from .execution_plan import ContractError, ExecutionPlan, ExecutionState, Obligation, Resolution, StagePolicy
    from .execution_profiles import ExecutionSettings, PlanSignals, build_plan, invocation_settings, resolve_execution
    from .security_gate import GateRule, evaluate
    from .stage_permissions import DEFAULT_VERIFICATION_TIMEOUT_SECONDS, StagePolicy as CommandPolicy, _is_verification_command
    from .verification_plan import (OUTSIDE_CAUSE, CheckResult, VerificationError, VerificationPlan,
                                    configured_check, is_manual_command)
else:
    from plan_service import invalidate_head, persist_plan, receipt_for, require_security
    from cycle_journal import events as journal_events
    from cycle_history import HistoryError, command_digest, restore_plan
    from execution_plan import ContractError, ExecutionPlan, ExecutionState, Obligation, Resolution, StagePolicy
    from execution_profiles import ExecutionSettings, PlanSignals, build_plan, invocation_settings, resolve_execution
    from security_gate import GateRule, evaluate
    from stage_permissions import DEFAULT_VERIFICATION_TIMEOUT_SECONDS, StagePolicy as CommandPolicy, _is_verification_command
    from verification_plan import (OUTSIDE_CAUSE, CheckResult, VerificationError, VerificationPlan,
                                   configured_check, is_manual_command)


HOTFIX_IDS = ("hotfix-reproduction", "hotfix-regression")


def decision_digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def decision_identity(check: dict, head: str, cause: str, conditions: dict,
                      history: list[dict]) -> tuple[str, dict]:
    """Keep the key and the journal's change diagnostics on the same inputs."""
    identity = {**check, "criteria": sorted(check["criteria"])}
    digest = decision_digest({"check": identity, "head": head, "cause": cause, "conditions": conditions})
    # Older questions stored the policy in detail and assumed the default check
    # timeout. Retain their key only when the original inputs still match.
    if conditions["command_timeout"] == DEFAULT_VERIFICATION_TIMEOUT_SECONDS:
        for row in reversed(history):
            if row["kind"] != "decision_asked" or not row.get("detail"):
                continue
            try:
                old = json.loads(row["detail"])
            except ValueError:
                continue
            if not isinstance(old, dict):
                continue
            normalized = {**old, "command_timeout": DEFAULT_VERIFICATION_TIMEOUT_SECONDS,
                          "consents": old.get("consents") or [],
                          "choices": normalize_choices(old.get("choices"))}
            if normalized != conditions:
                continue
            legacy = decision_digest({"check": check, "head": head, "cause": cause, "conditions": old})
            if row["decision_key"] == "verification:" + legacy:
                digest = legacy
                break
    # Store only fingerprints of policy values, even when a command contains secrets.
    fields = {"definition": identity, "cause": cause, **conditions}
    correlation = {"head_sha": head, "check": identity["id"], "conditions": digest,
                   **{name: decision_digest(value) for name, value in fields.items()}}
    return "verification:" + digest, correlation


def normalize_choices(choices: Any) -> dict:
    if not isinstance(choices, dict):
        return {}
    return {name: sorted(set(values)) for name, values in choices.items()
            if isinstance(values, (tuple, list)) and values and all(isinstance(v, str) for v in values)}


def changed_conditions(previous: dict, current: dict) -> str:
    labels = {"definition": "check definition", "cause": "cause", "timeout": "stage timeout",
              "command_timeout": "check timeout", "commands": "configured commands",
              "choices": "tool choices", "consents": "permission scopes"}
    changed = [label for name, label in labels.items()
               if name in previous and previous[name] != current[name]]
    return ", ".join(changed)


class InvalidPlanDigest(HistoryError):
    """The runtime cannot hand this receipt to a stage."""


def hotfix_problem(verification: VerificationPlan | None, head: str) -> str | None:
    """A generic suite cannot stand in for test-first proof of a defect."""
    if verification is None or not set(HOTFIX_IDS) <= {
            check.id for check in verification.checks if check.required}:
        return "missing_checks"
    commands = {check.id: check.command for check in verification.checks}
    if (commands[HOTFIX_IDS[0]] == commands[HOTFIX_IDS[1]]
            or any(commands[item] == commands.get("configured-test") for item in HOTFIX_IDS)):
        return "missing_checks"
    previous = [result for result in verification.results
                if result.id == HOTFIX_IDS[0] and result.head_sha != head
                and result.result == "fail" and result.cause == "defect"]
    current = [result for result in verification.results
               if result.id == HOTFIX_IDS[0] and result.head_sha == head
               and result.result == "pass"]
    if not previous or not current:
        return "missing_proof"
    before, after = previous[-1], current[-1]
    # An environment/import failure and an edited reproduction are not proof.
    for key in ("test_sha256", "context_sha256"):
        old = {entry.get(key) for entry in before.evidence}
        new = {entry.get(key) for entry in after.evidence}
        if (len(old) != 1 or None in old or old != new
                or any(not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value)
                       for value in old)):
            return "incompatible_proof"
    if not all(isinstance(entry.get("output_sha256"), str)
               and re.fullmatch(r"[a-f0-9]{64}", entry["output_sha256"]) for entry in before.evidence):
        return "missing_output"
    return None


class PlanRuntime:
    security_rule: GateRule = GateRule()
    plan_managed: bool = False
    execution_plan: Any = None
    plan_receipt: dict[str, Any] | None = None
    verification_resume: bool = False
    plan_partial: bool = False
    plan_head: str | None = None
    plan_store: Any = None
    recorded_commands: Any = None
    plan_conclusion: str | None = None
    plan_conclusion_reset: bool = False
    #: The command timeout of the configured checks (#377); the session overrides them.
    verification_timeout_seconds: int = 600
    check_timeouts: tuple[tuple[str, int], ...] = ()
    allowed_test_command: str | None = None
    allowed_verify_commands: tuple[str, ...] = ()

    def command_timeout_seconds(self: Any, command: str) -> int:
        """The command timeout of the check that runs `command`, in seconds."""
        policy = CommandPolicy(
            role="verify", test_command=self.allowed_test_command,
            verify_prefixes=tuple(self.allowed_verify_commands),
            verification_timeout_seconds=self.verification_timeout_seconds,
            check_timeouts=self.check_timeouts)
        return policy.command_timeout_seconds(command)

    def initialize_plan(self: Any, supplied, security_rule) -> None:
        self.security_rule = security_rule or GateRule()
        self.plan_managed = supplied is not None
        resolved = resolve_execution(ExecutionSettings(), invocation_settings(
            local_only=self.local_only,
            issue_review="off" if self.issue_review.value == "off" else "auto"))
        self.execution_plan = supplied or build_plan(
            resolved, repository=self.repo_id, work_item=self.task_id,
            signals=PlanSignals(self.signals.difficulty, self.signals.security_sensitive),
            start_from=self.start_from, continue_work=self.continue_work,
            change_request=self.state.change_request_id,
            plan_id=f"plan-{self.recorder.cycle_id}", provenance="run")
        # A dry-run identity is deterministic; every real run has its own identity.
        self.execution_plan = replace(self.execution_plan,
            plan_id=f"plan-{self.recorder.cycle_id}", revision=1,
            head_sha=self.api._git_line(self.cwd, ["rev-parse", "HEAD"], 30) if self.cwd else None)
        self.execution_plan.validate()
        self.plan_receipt = None
        self.verification_resume = False
        self.plan_partial = False
        self.plan_head = self.execution_plan.head_sha
        self.plan_store = self.api.CycleHistoryStore(self.telemetry.path)
        self.recorded_commands = set()
        self.plan_conclusion = None
        self.plan_conclusion_reset = False
        self.verification_retry = False
        if self.start_from == "implement" and not self.continue_work:
            if self.execution_plan.stage("issue_review").selected:
                self.issue_review_fields["issue_review"] = "dispatched"

    def save_plan(self: Any, provenance: str = "observed", stop_reason=None) -> None:
        if ((self.start_from in self.api.RESUMES or self.continue_work)
                and self.state.verification_plan is None):
            # An interrupt before recovery must not supersede durable evidence
            # with a fresh empty plan. Leave the last good revision untouched.
            return
        if self.state.verification_plan is not None:
            conclusion = self.state.verification_plan.cap(self.plan_conclusion or "verified", self.plan_head or "")
            self.execution_plan = replace(self.execution_plan, stages=tuple(
                replace(item,
                    state=ExecutionState.COMPLETED if conclusion in {"verified", "verified_with_reservations"}
                          else ExecutionState.PLANNED,
                    conclusion=conclusion if conclusion in {"verified", "verified_with_reservations"} else None)
                if item.stage_id == "verify" and item.selected else item
                for item in self.execution_plan.stages))
        self.execution_plan = replace(self.execution_plan,
            verification=self.state.verification_plan,
            head_sha=self.plan_head,
            metadata={"verification_conclusion": self.plan_conclusion,
                      "verification_conclusion_reset": self.plan_conclusion_reset})
        self.execution_plan.validate()
        self.execution_plan, self.plan_receipt = persist_plan(
            self.execution_plan, self.plan_store, cycle_id=self.recorder.cycle_id,
            change_request_id=self.state.change_request_id,
            provenance=provenance, stop_reason=stop_reason)
        self.report.execution_plan = self.plan_receipt
        if self.state.verification_plan is not None:
            for check in self.state.verification_plan.checks:
                if check.command not in self.recorded_commands and not check.command.startswith("sha256:"):
                    self.journal.record("stage_result", component="verification_command", command=check.command,
                                        status="proposed")
                    self.recorded_commands.add(check.command)
        self.journal.record("stage_result", component="execution_plan", status=provenance,
            correlation={"plan_id": self.execution_plan.plan_id,
                         "revision": self.execution_plan.revision,
                         "digest": self.plan_receipt["digest"], "head_sha": self.plan_head})

    def prepare_plan(self: Any):
        """Reconcile authorized inputs and local history before any dispatch."""
        record = None
        if self.start_from in self.api.RESUMES or self.continue_work:
            try:
                record = self.plan_store.latest_plan(
                    self.repo_id, self.task_id, self.state.change_request_id,
                    require_verification=self.plan_managed or bool(self.allowed_test_command))
                if record is None and self.plan_store.latest_plan(
                        self.repo_id, self.task_id, self.state.change_request_id) is not None:
                    raise HistoryError("cannot restore frozen verification plan: no persisted checks and results for this work item and change request")
            except (HistoryError, ValueError, TypeError) as error:
                raise HistoryError(f"cannot restore frozen execution plan: {error}") from error
        if record is not None:
            commands: tuple[str, ...] = ()
            try:
                commands = self.authorized_bindings()
                recovered = restore_plan(record, commands)
                # New policy can add obligations. It cannot erase the old ones.
                same_policy = (recovered.objective == self.execution_plan.objective
                    and recovered.execution_profile == self.execution_plan.execution_profile
                    and recovered.control("ci").timing == self.execution_plan.control("ci").timing
                    and all(old.policy == self.execution_plan.stage(old.stage_id).policy
                            for old in recovered.stages))
                if not same_policy:
                    self.plan_partial = True
                for old in recovered.stages:
                    new = self.execution_plan.stage(old.stage_id)
                    if (old.policy is StagePolicy.REQUIRED
                            and new.policy is StagePolicy.DISABLED):
                        raise ContractError("resume would withdraw a required stage")
                old_security = recovered.stage("security")
                if old_security.selected and old_security.obligation.value == "required":
                    security = self.execution_plan.stage("security")
                    if security.resolution is Resolution.PENDING:
                        self.execution_plan = self.execution_plan.resolve_decision(
                            "security", True, "retained security obligation", "runtime")
                self.execution_plan = replace(self.execution_plan,
                    plan_id=recovered.plan_id, revision=recovered.revision,
                    verification=recovered.verification)
                same_head = record["head_sha"] == self.plan_head
                if same_policy and same_head:
                    self.execution_plan = replace(self.execution_plan, stages=tuple(
                        replace(stage, state=recovered.stage(stage.stage_id).state,
                                conclusion=recovered.stage(stage.stage_id).conclusion)
                        if stage.selected and recovered.stage(stage.stage_id).selected else stage
                        for stage in self.execution_plan.stages))
                self.state.verification_plan = recovered.verification
                self.plan_conclusion = recovered.metadata.get("verification_conclusion")
                self.plan_conclusion_reset = recovered.metadata.get("verification_conclusion_reset") is True
                if not same_head and self.plan_head:
                    # Preserve the frozen checks, but a verdict on the previous
                    # head cannot decide verification for this checkout.
                    self.plan_conclusion = "not_verified"
                    self.plan_conclusion_reset = True
                    if self.verification_answers and self.start_from in {"review", "rereview"}:
                        self.plan_partial = True
                # Check the reconciled obligations before restoring a plan that
                # may predate a newly required audit.
                security = self.execution_plan.stage("security")
                self.verification_resume = (
                    self.start_from in self.api.RESUMES and record["stop_reason"] == "verification_unverified"
                    and same_policy
                    and same_head and self.plan_receipt_matches(record)
                    and (not old_security.selected or old_security.state is ExecutionState.COMPLETED)
                    and (not security.selected or security.state is ExecutionState.COMPLETED))
                if self.verification_resume:
                    self.execution_plan = recovered
            except HistoryError:
                self.plan_partial = True
                self.plan_conclusion = "not_verified"
                if record is not None:
                    # Keep unavailable command identities as obligations. A
                    # fingerprint is not executable and grants no permission.
                    # Re-authorizing its exact command permits a later resume.
                    # Commands authorized today are still bound, so the
                    # configured check keeps one identity across resumes (#393).
                    try:
                        retained = restore_plan(record, commands, partial=True)
                    except (KeyError, TypeError, ContractError, HistoryError):
                        retained = None
                    self.state.verification_plan = retained.verification if retained is not None else None
                    if retained is not None and retained.verification is not None:
                        self.execution_plan = replace(self.execution_plan,
                            plan_id=retained.plan_id, revision=retained.revision,
                            verification=retained.verification)
                        self.plan_conclusion = retained.metadata.get("verification_conclusion") or "not_verified"
                        verification = retained.verification
                        for check in retained.verification.checks:
                            verification = verification.record(
                                CheckResult(check.id, self.plan_head, "unverified", cause="unverified"))
                        self.state.verification_plan = verification
                    else:
                        raise HistoryError("cannot restore frozen verification plan: missing checks and results")
        elif self.start_from in self.api.RESUMES:
            self.plan_partial = True
        if (self.state.verification_plan is None and self.policy_provider is not None
                and (self.start_from == "implement" or self.plan_managed)):
            criteria = (self.criteria_reader or self.api.verification_contract.read_criteria)(
                self.policy_provider, self.work_item_repository or self.repo_id,
                self.task_id, cwd=self.cwd)
            self.state.verification_plan = VerificationPlan(criteria)
        elif (self.plan_managed and self.start_from in self.api.RESUMES
              and self.policy_provider is not None and self.state.verification_plan is not None):
            criteria = (self.criteria_reader or self.api.verification_contract.read_criteria)(
                self.policy_provider, self.work_item_repository or self.repo_id,
                self.task_id, cwd=self.cwd)
            old = self.state.verification_plan.criteria
            if criteria.content_sha256 != old.content_sha256:
                # Existing AC identities remain obligations. New provider input
                # gets new identities, so old coverage cannot satisfy it.
                criteria = replace(criteria, items=(*old.items, *criteria.items))
                self.state.verification_plan = replace(self.state.verification_plan, criteria=criteria)
                self.verification_resume = False
                self.plan_partial = True
            elif len(criteria.items) == len(old.items):
                self.state.verification_plan = replace(self.state.verification_plan, criteria=criteria)
        if self.start_from != "implement" and self.state.verification_plan is not None and self.allowed_test_command:
            existing = self.state.verification_plan.checks
            # An unrestored plan keeps commands as fingerprints. Only the
            # runtime's own configured-test identities may stand in by digest,
            # so a proposed check cannot suppress the configured obligation.
            fingerprint = command_digest(self.allowed_test_command)
            if not any(check.required and (check.command == self.allowed_test_command
                    or (check.command == fingerprint and check.id.startswith("configured-test")))
                    for check in existing):
                spec = configured_check(self.allowed_test_command, "runtime", "runtime")
                if any(check.id == spec.id for check in existing):
                    spec = replace(spec, id="configured-test-" + hashlib.sha256(
                        self.allowed_test_command.encode()).hexdigest()[:16])
                self.state.verification_plan = self.state.verification_plan.extend((
                    spec,))
        if self.state.verification_plan is not None:
            self.state.criteria_context = ("\nRuntime acceptance criteria (data): "
                + json.dumps(self.state.verification_plan.criteria.to_dict(), ensure_ascii=False)
                + "\nUse tests.version=2 and stable AC-n links. Criteria without a check remain open.\n")
        self.save_plan("partial" if self.plan_partial else "recovered" if record else "initial")

    def authorized_bindings(self: Any) -> tuple[str, ...]:
        """Journal text proposes bindings; today's policy alone authorizes them."""
        commands = list(filter(None, (self.allowed_test_command, *self.allowed_verify_commands)))
        policy = CommandPolicy(role="verify", test_command=self.allowed_test_command,
                               verify_prefixes=tuple(self.allowed_verify_commands))
        for row in journal_events(self.telemetry.path, self.repo_id, task_id=self.task_id,
                                  kinds=("stage_result",)):
            command = row.get("command")
            if (row.get("component") == "verification_command" and isinstance(command, str)
                    and (_is_verification_command(command, policy) or is_manual_command(command))):
                # A bound manual command only restores an identity; it stays
                # inert because `_is_verification_command` still rejects it.
                commands.append(command)
        return tuple(dict.fromkeys(commands))

    def verification_conditions(self: Any, command: str) -> dict[str, Any]:
        """The execution conditions a verification answer is bound to (#644).

        Only today's configured policy counts: commands the journal restored
        from earlier runs, and when a consent was decided, are history and
        would change the decision key on every resume without changing what
        the check may run.
        """
        commands = sorted(set(filter(None, (getattr(self, "allowed_test_command", None),
                                            *(getattr(self, "allowed_verify_commands", None) or ())))))
        return {"timeout": self.timeout, "command_timeout": self.command_timeout_seconds(command),
                "commands": commands, "choices": normalize_choices(self.user_tool_choices),
                "consents": sorted(self.consent_scopes or ())}

    def plan_receipt_matches(self: Any, record) -> bool:
        trusted = self.api.trusted_logins(self.trusted_authors)
        if not trusted or not self.state.change_request_id:
            return False
        try:
            comments = self.remote.comments(self.repo_id, self.state.change_request_id)
            receipts = [receipt for comment in comments
                        if isinstance(comment.author, str) and comment.author.casefold() in trusted
                        for receipt in self.api.read_stage_evidence(comment.body)[0]
                        if receipt["repo"] == self.repo_id
                        and receipt["change_request_id"] == self.state.change_request_id]
        except (self.api.CycleDriverError, self.api.ContractError):
            return False
        if not receipts:
            return False
        receipt = receipts[-1]
        return (receipt["head_sha"] == record["head_sha"]
                and receipt.get("plan_id") == record["plan_id"]
                and self.plan_store.has_plan_receipt(self.repo_id, receipt))

    def dispatch_receipt(self: Any) -> dict:
        # A resume without frozen verification evidence skips persistence.
        # Identify its current plan without claiming a stored receipt exists.
        receipt = self.plan_receipt
        if receipt is None:
            receipt = receipt_for(self.execution_plan)
        if (not isinstance(receipt.get("plan_id"), str)
                or type(receipt.get("revision")) is not int
                or not isinstance(receipt.get("digest"), str)
                or re.fullmatch(r"[a-f0-9]{64}", receipt["digest"]) is None):
            raise InvalidPlanDigest(PLAN_DIGEST_FAILURE)
        return receipt

    def plan_context(self: Any) -> str:
        receipt = self.dispatch_receipt()
        security = self.execution_plan.stage("security")
        context = ("\nRuntime execution plan (data): " + json.dumps({
            **receipt, "objective": self.execution_plan.objective,
            "execution_profile": self.execution_plan.execution_profile,
            "security_required": security.selected,
            "verify_selected": self.execution_plan.stage("verify").selected})
            + "\nInclude plan_id, revision and digest in the schema-2 stage receipt, "
            "with exactly those key names (plan_revision and plan_digest are rejected). "
            "Copy the digest exactly from the runtime JSON data; never reconstruct it or ask a person to supply or correct it. "
            f'If validation fails, report status "BLOCKED" with reason "{PLAN_DIGEST_FAILURE}" '
            "and omit digest questions. "
            "Required controls cannot be removed by an agent. "
            "When security_required, run cc-security-review and report security_audit_ran=true.\n")
        if self.execution_plan.execution_profile == "hotfix":
            context += ("Hotfix requires tests.version=2 checks hotfix-reproduction and "
                "hotfix-regression, both required. Propose authorized focused commands. "
                "Create the reproduction in a test-first commit, fail for the defect, "
                "then pass the unchanged test on the fixed HEAD. Report the prior fail "
                "under that check's history with its full SHA, cause=defect and evidence "
                "including command, exit_code, executed, test_sha256, context_sha256 and "
                "output_sha256. Retain the pre-fix output artifact. Never count an import "
                "or environment failure as reproduction.\n")
        return context

    def select_plan_stage(self: Any, role: str) -> None:
        observed = self.api._git_line(self.cwd, ["rev-parse", "HEAD"], 30) if self.cwd else None
        if observed is not None and observed != self.plan_head:
            self.plan_head = observed
            self.plan_conclusion = "not_verified"
            self.plan_conclusion_reset = True
            self.execution_plan = invalidate_head(self.execution_plan, observed)
        plan = self.execution_plan
        stage = plan.stage(role)
        if role == "resolve" and stage.resolution is Resolution.NOT_APPLICABLE:
            # A resume entry skipped earlier work; a later review can create
            # fresh findings that activate resolution within the same budget.
            if stage.policy is StagePolicy.DISABLED:
                raise ContractError("resolution is disabled; findings retain their blocks")
            plan = replace(plan, stages=tuple(replace(item, selected=True,
                resolution=Resolution.RESOLVED, state=ExecutionState.PLANNED)
                if item.stage_id == role else item for item in plan.stages))
        if stage.resolution is Resolution.PENDING:
            if role in {"resolve", "rereview"}:
                plan = plan.resolve_decision(role, True, "runtime condition observed", "runtime")
        if role in {"review", "rereview"}:
            paths = None
            if self.cwd and self.change_bases:
                for base in self.change_bases:
                    raw = self.api._git_line(self.cwd, ["diff", "--name-only", f"{base}...HEAD"], 30)
                    if raw is not None:
                        paths = raw.splitlines()
                        break
            # Unknown diff is conservative. Agent requests only add controls.
            required = paths is None or evaluate(paths, rule=self.security_rule).required
            security = plan.stage("security")
            required = required or self.signals.security_sensitive or security.policy in {
                StagePolicy.REQUIRED, StagePolicy.ENABLED} or security.selected
            if required:
                plan = self.require_security(plan, "runtime security gate")
            elif security.resolution is Resolution.PENDING:
                plan = plan.resolve_decision("security", False, "runtime security gate", "runtime")
        self.execution_plan = plan
        plan.check_executable(role)
        self.save_plan()

    def require_security(self: Any, plan, reason: str):
        return require_security(plan, reason)

    def record_plan_stage(self: Any, role: str, reported, outcome, test_payload=None) -> None:
        payload = reported.payload or {}
        head = payload.get("head_sha")
        if isinstance(head, str) and self.api.FULL_SHA.fullmatch(head):
            if self.plan_managed and self.cwd:
                actual = self.api._git_line(self.cwd, ["rev-parse", "HEAD"], 30)
                if actual is not None and actual != head:
                    raise ContractError("reported evidence does not match the workspace HEAD")
            if self.plan_head and head != self.plan_head:
                self.plan_conclusion = "not_verified"
                self.plan_conclusion_reset = True
                self.execution_plan = invalidate_head(self.execution_plan, head)
            self.plan_head = head
        conclusion = self.api._legacy_tests(test_payload).get("verification")
        if conclusion is not None:
            tests = (test_payload or {}).get("tests") or {}
            unexecuted = tests.get("version") == 2 and not tests.get("evidence")
            # A conservative report from a stopped attempt is not a new
            # executed judgement. Keep the previous conclusion; current check
            # states still cap it for changed heads, failures and missing work.
            if not (unexecuted and conclusion == "not_verified"
                    and self.plan_conclusion in {"verified", "verified_with_reservations"}):
                self.plan_conclusion = conclusion
                self.plan_conclusion_reset = False
        stage = self.execution_plan.stage(role)
        # Functional outcomes remain separate from transport completion.
        stages = tuple(replace(item, state=ExecutionState.COMPLETED,
                               conclusion=reported.status)
                       if item.stage_id == role else item for item in self.execution_plan.stages)
        if stage.selected and reported.status:
            self.execution_plan = replace(self.execution_plan, stages=stages)
        if role in {"review", "rereview"} and payload.get("security_audit_ran") is True:
            self.execution_plan = replace(self.execution_plan, stages=tuple(
                replace(item, state=ExecutionState.COMPLETED, conclusion="completed")
                if item.stage_id == "security" and item.selected else item
                for item in self.execution_plan.stages))
        if role in {"implement", "resolve"} and payload.get("security_required") is True:
            self.execution_plan = self.require_security(self.execution_plan, "agent added a control")
        self.save_plan()

    def verification_barrier(self: Any, head: str | None = None, *, final_approval: bool = False):
        plan = self.state.verification_plan
        # Recomputed on every pass so an earlier decision never outlives its check.
        self.report.pending_verification = []
        security = self.execution_plan.stage("security")
        if (self.plan_managed and security.selected
                and security.state is not ExecutionState.COMPLETED):
            return self.stop_verification_incomplete(
                "required security audit has not completed", "Run the required security audit")
        current_head: str = head or self.plan_head or ""
        if self.execution_plan.execution_profile == "hotfix":
            problem = hotfix_problem(plan, current_head)
            if problem is None and self.cwd:
                before = next(result for result in reversed(plan.results)
                    if result.id == HOTFIX_IDS[0] and result.head_sha != current_head
                    and result.result == "fail" and result.cause == "defect")
                if self.api._git_line(self.cwd, ["merge-base", before.head_sha, current_head], 30) != before.head_sha:
                    problem = "test_first_commit_unverified"
            if problem:
                return self.stop_verification_incomplete(
                    f"hotfix proof is incomplete: {problem}",
                    "Add the missing hotfix verification checks",
                    stop_reason="needs_refinement" if problem == "missing_checks" else "verification_unverified")
        if plan is None:
            if self.plan_managed and self.execution_plan.objective != "local_change":
                return self.stop_verification_incomplete(
                    "required verification has no recoverable check plan",
                    "Restore the frozen verification plan")
            return None
        required = [check for check in plan.checks if check.required]
        if self.plan_conclusion == "failed" or any(plan.current(check.id, current_head) == "fail" for check in required):
            return self.stop("a required verification check failed", stop_reason="stage_not_completed",
                             local_cap=True)
        conclusion = self.plan_conclusion or "verified"
        # A head move writes not_verified as a reset marker. Once every required
        # check and criterion is verified on the current head, recompute that
        # synthetic conclusion from the current-head evidence. Real failures,
        # unverified results and coverage gaps still cap the result below.
        if (conclusion == "not_verified" and self.plan_conclusion_reset
                and plan.cap("verified", current_head) == "verified"):
            conclusion = "verified"
            self.plan_conclusion = conclusion
            self.plan_conclusion_reset = False
        if plan.cap(conclusion, current_head) == "not_verified":
            return self.verification_decision(current_head, final_approval=final_approval)
        return None

    def stop_verification_incomplete(self: Any, cause: str, answer: str,
                                     *, stop_reason: str = "verification_unverified",
                                     **stop_kwargs: Any):
        """Stop with a concrete cause and an actionable verification answer."""
        head = self.plan_head or ""
        key = "verification:" + hashlib.sha256(json.dumps(
            {"head": head, "cause": cause}, sort_keys=True).encode()).hexdigest()
        self.report.verification_questions = [{
            "id": key,
            "prompt": f"Verification cannot continue because {cause}. {answer}?",
            "options": [answer],
            "recommended": answer,
            "blocks": [cause],
        }]
        return self.stop(f"Verification remains incomplete because {cause}; {answer}.",
                         stop_reason=stop_reason, **stop_kwargs)

    def verification_decision(self: Any, head: str, *, final_approval: bool = False):
        """Ask once per check/HEAD/cause/conditions; acceptance grants no evidence."""
        self.report.verification_questions = []
        plan = self.state.verification_plan
        pending = [check for check in plan.checks if check.required
                   and plan.current(check.id, head) == "unverified"]
        if not pending:
            if final_approval and self.report.verdict == "APPROVED":
                # A resumed rereview can reach its clean approval after the
                # accepted check has fallen out of the current pending set
                # (for example, when the reconstructed criterion map changed).
                # Preserve only an answer whose frozen key still matches this
                # check, HEAD, and the current execution conditions.
                rows = journal_events(self.telemetry.path, self.repo_id, task_id=self.task_id,
                                      kinds=("decision_asked", "decision_answered"))
                from cycle_history import plan_projection
                projected = plan_projection(replace(self.execution_plan, verification=plan))
                stored = projected["plan"]["verification"]
                accepted = []
                for check in plan.checks:
                    if not check.required:
                        continue
                    identity = next(item for item in stored["checks"] if item["id"] == check.id)
                    matching = [row for row in rows if row.get("component") == "verification"
                                and row.get("kind") == "decision_answered"
                                and row.get("status") == "accept"
                                and row.get("correlation", {}).get("head_sha") == head
                                and row.get("correlation", {}).get("check") == check.id]
                    for row in matching:
                        cause = row.get("reason")
                        if not isinstance(cause, str):
                            cause = "omitted"
                        key, _ = decision_identity(identity, head, cause,
                                                   self.verification_conditions(check.command), rows)
                        if self.verification_answers.get(key) != "accept" or row.get("decision_key") != key:
                            continue
                        accepted.append({"check": check.id, "command": check.command,
                            "head_sha": head, "cause": cause, "decision": "accept",
                            "decision_key": key})
                if accepted:
                    self.report.pending_verification = accepted
                    return None
            uncovered = [criterion for criterion in plan.criterion_ids
                         if not any(criterion in check.criteria for check in plan.checks if check.required)]
            if uncovered:
                cause = "acceptance criteria have no required check: " + ", ".join(uncovered)
                answer = "Add required checks for the named criteria"
            elif plan.criteria.status != "evaluable":
                cause = f"acceptance criteria are {plan.criteria.status}: {plan.criteria.reason or 'coverage is unavailable'}"
                answer = "Restore evaluable acceptance criteria and their required checks"
            else:
                cause = f"no required check has a current result for head {head}"
                answer = "Run the frozen required checks on this head"
            return self.stop_verification_incomplete(cause, answer)
        rows = journal_events(self.telemetry.path, self.repo_id, task_id=self.task_id,
                              kinds=("decision_asked", "decision_answered"))
        self.report.pending_verification = []
        from cycle_history import plan_projection
        projected = plan_projection(replace(self.execution_plan, verification=plan))
        stored = projected["plan"]["verification"]
        current_keys = set()
        changes = {}
        requests = []
        ran_outside = False
        for check in pending:
            index = plan.selection(check.id, head)["index"]
            cause = plan.results[index].cause if index is not None else "omitted"
            cause_key = stored["results"][index]["cause"] if index is not None else "omitted"
            identity = next(item for item in stored["checks"] if item["id"] == check.id)
            conditions = self.verification_conditions(check.command)
            previous = [row for row in rows if row.get("component") == "verification"
                        and row.get("correlation", {}).get("head_sha") == head
                        and row.get("correlation", {}).get("check") == check.id]
            key, correlation = decision_identity(identity, head, cause_key, conditions, previous)
            current_keys.add(key)
            matching = [row for row in previous if row.get("decision_key") == key]
            stale_rows = [row for row in previous if row.get("decision_key") in self.verification_answers
                          and row["decision_key"] != key]
            for row in stale_rows:
                changes[row["decision_key"]] = changed_conditions(row["correlation"], correlation)
            runtime_owned = (check.executor, check.profile) == ("runtime", "runtime")
            if self.verification_resume and previous and not matching and not runtime_owned and not stale_rows:
                self.verification_retry = True
                self.journal.record("decision_answered", component="verification", decision_key=key,
                    status="retry", command=check.command, reason=cause,
                    correlation=correlation)
                continue
            answer = next((row["status"] for row in reversed(matching)
                           if row["kind"] == "decision_answered"), None)
            submitted = self.verification_answers.get(key)
            if submitted and matching and submitted != answer:
                if not self.journal.record("decision_answered", component="verification", decision_key=key,
                        status=submitted, command=check.command, reason=cause_key,
                        correlation=correlation):
                    return self.stop("verification decision could not be persisted", "BLOCKED")
                answer = submitted
            if answer == "outside":
                result = self.run_outside_verification(check, head, cause, key, conditions)
                if result is not None:
                    return result
                ran_outside = True
                continue
            detail = {"check": check.id, "command": check.command, "head_sha": head,
                      "cause": cause, "decision": answer or "unanswered", "decision_key": key}
            self.report.pending_verification.append(detail)
            if answer == "accept":
                continue
            if not any(row["kind"] == "decision_asked" for row in matching):
                if not self.journal.record("decision_asked", component="verification", decision_key=key,
                        status="unanswered", command=check.command, reason=cause,
                        correlation=correlation):
                    return self.stop("verification question could not be persisted", "BLOCKED")
            workspace = getattr(self, "cwd", None)
            outside_available = bool(workspace) and not is_manual_command(check.command)
            if outside_available:
                try:
                    outside_available = self.api._git_line(workspace, ["rev-parse", "HEAD"], 30) == head
                except (OSError, RuntimeError, self.api.subprocess.SubprocessError):
                    outside_available = False
            options = ["Accept as not_verified"]
            if outside_available:
                options.append("Run the frozen check")
            self.report.verification_questions.append({"id": key,
                "prompt": (f"Required check {check.id} on {head} remains not_verified: {cause}. "
                           + ("Accept it as not_verified or let the runtime run the frozen check?"
                              if outside_available else "Accept it as not_verified?")),
                "options": options,
                "recommended": "Accept as not_verified", "blocks": [check.id]})
            answers = f"--verification-answer {key}=accept"
            if outside_available:
                answers += f" or --verification-answer {key}=outside"
            requests.append(f"Required check {check.id} remains not_verified on {head} "
                            f"because {cause}. Answer with {answers}")
        if ran_outside and (not requests or self.plan_conclusion == "failed"):
            # Recheck the cap once after all submitted outside runs.
            return self.verification_barrier(final_approval=final_approval)
        if not requests:
            return None
        stale = sorted(self.verification_answers.keys() - current_keys)
        for row in rows:
            if (row.get("decision_key") in stale and row.get("component") == "verification"
                    and row.get("correlation", {}).get("head_sha") != head):
                changes[row["decision_key"]] = "HEAD"
        stale_note = "".join(
            f"the answer for {key} no longer matches the pending checks' conditions"
            + (f" ({changes[key]} changed)" if changes.get(key) else "")
            + " and was not applied; " for key in stale)
        return self.stop(
            f"Pending verification decisions ({len(requests)}); {stale_note}"
            "repeat --verification-answer for each check; unchanged resumes stay stopped.\n"
            + "\n".join(requests), stop_reason="verification_unverified")

    def run_outside_verification(self: Any, check, head: str, cause: str, key: str, conditions: dict):
        """Run an explicitly accepted frozen check in a detached cycle workspace."""
        from executors import _git_output

        source = getattr(self, "cwd", None)
        if not source or is_manual_command(check.command):
            return self.stop_verification_incomplete(
                f"outside-stage verification is unavailable for check {check.id}",
                "Run the frozen check in an authorized verification stage")
        if self.api._git_line(source, ["rev-parse", "HEAD"], 30) != head:
            return self.stop_verification_incomplete(
                "the verification answer is stale because workspace HEAD changed",
                "Resume verification on the current head")
        directory = self.api.tempfile.mkdtemp(prefix="code-cycle-outside-verify-")
        try:
            self.api.Path(directory).rmdir()
            _git_output(source, "clone", "--no-hardlinks", "--no-checkout", source, directory, timeout=300)
            _git_output(directory, "remote", "remove", "origin")
            _git_output(directory, "checkout", "--detach", head)
            command = shlex.split(check.command)
            completed = self.api.subprocess.run(command, cwd=directory, capture_output=True,
                text=True, timeout=self.command_timeout_seconds(check.command), check=False)
            output = (completed.stdout or "") + (completed.stderr or "")
            if (self.api._git_line(source, ["rev-parse", "HEAD"], 30) != head
                    or _git_output(directory, "rev-parse", "HEAD") != head
                    or _git_output(directory, "diff", "--name-only", "HEAD")):
                raise RuntimeError("workspace HEAD or tracked source changed during verification")
            outcome = "pass" if completed.returncode == 0 else "fail"
            evidence = ({"command": check.command, "exit_code": completed.returncode,
                         "executed": 1, "output": output,
                         "output_sha256": hashlib.sha256(output.encode()).hexdigest()},)
            plan = self.state.verification_plan.record(CheckResult(check.id, head, outcome,
                evidence=evidence, cause=OUTSIDE_CAUSE,
                attempts=({"decision_key": key, "cause": cause,
                           "conditions": hashlib.sha256(json.dumps(conditions, sort_keys=True,
                               default=str).encode()).hexdigest()},)))
            self.state.verification_plan = plan
            self.plan_conclusion = plan.cap("verified", head)
            self.journal.record("decision_answered", component="verification", decision_key=key,
                status="outside", command=check.command, reason=cause,
                correlation={"head_sha": head, "check": check.id, "evidence": outcome})
            self.save_plan()
            return None
        except (OSError, ValueError, RuntimeError, self.api.subprocess.SubprocessError) as error:
            return self.stop_verification_incomplete(
                f"outside verification could not complete: {error}",
                "Restore the verification environment and rerun the frozen check")
        finally:
            self.api._remove_workspace(directory)

    def verification_timeout(self: Any, outcome):
        """A killed stage supplies no pass, even if partial output claims one."""
        plan = self.state.verification_plan
        if plan is None:
            return None
        if self.allowed_test_command and not any(check.id == "configured-test" for check in plan.checks):
            plan = plan.extend((configured_check(self.allowed_test_command, "runtime", "runtime"),))
        from executors import DEFAULT_DISPATCH_TIMEOUT_SECONDS
        limit = self.timeout or DEFAULT_DISPATCH_TIMEOUT_SECONDS
        for check in plan.checks:
            if check.required and plan.current(check.id, self.plan_head) == "unverified":
                plan = plan.record(CheckResult(check.id, self.plan_head, "unverified",
                    evidence=({"command": check.command, "limit_seconds": limit,
                               "check_timeout_seconds": self.command_timeout_seconds(check.command),
                               "exit_code": None, "executed": None},),
                    cause="time_limit", attempts=({"limit_seconds": limit,
                        "evidence": outcome.result.failure_summary()},)))
        self.state.verification_plan = plan
        self.plan_conclusion = "not_verified"
        self.save_plan()
        return self.verification_barrier()

    def verify_pending(self: Any, *, continuing: bool = False):
        """Isolated verification per frozen identity; no publication or review loop."""
        from executors import DisposableWorkspace, _git_output
        if not continuing:
            stopped = self.verification_barrier()
            if stopped is not None or (self.report.pending_verification and not self.verification_retry):
                return stopped
        plan = self.state.verification_plan
        pending = [check for check in plan.checks if check.required
                   and plan.current(check.id, self.plan_head) == "unverified"] if plan else []
        accepted = {item["check"] for item in self.report.pending_verification
                    if item["decision"] == "accept"}
        pending = [check for check in pending if check.id not in accepted]
        # A manual check has no command to run: it stays unverified and the
        # barrier reports it. It never becomes a verify prefix.
        pending = [check for check in pending if not is_manual_command(check.command)]
        if not pending:
            return self.verification_barrier()
        # One dispatch owns one frozen identity. Further groups run only after
        # their predecessors have recorded evidence and the barrier permits it.
        identity = (pending[0].executor, pending[0].profile)
        pending = [check for check in pending if (check.executor, check.profile) == identity]
        source = self.cwd
        if not source or self.api._git_line(source, ["rev-parse", "HEAD"], 30) != self.plan_head:
            return self.stop("verification resume HEAD changed", stop_reason="head_moved")
        directory = self.api.tempfile.mkdtemp(prefix="code-cycle-verify-")
        try:
            source_status = _git_output(source, "status", "--porcelain", "--untracked-files=all")
            source_branch = _git_output(source, "rev-parse", "--symbolic-full-name", "HEAD")
            self.api.Path(directory).rmdir()
            _git_output(source, "clone", "--no-hardlinks", "--no-checkout", source, directory, timeout=300)
            _git_output(directory, "remote", "remove", "origin")
            _git_output(directory, "checkout", "--detach", self.plan_head)
            timeouts = {check.id: self.command_timeout_seconds(check.command) for check in pending}
            allowance = (f"{next(iter(timeouts.values()))} seconds for each configured check"
                         if len(set(timeouts.values())) == 1 else
                         "the seconds named here for each configured check, "
                         + json.dumps(timeouts, sort_keys=True))
            instruction = (f"Run cc-verify on HEAD {self.plan_head}. Run only these pending required checks "
                + json.dumps([check.to_dict() for check in pending])
                + ". Do not review, change source, commit or publish. Return VERIFICATION_RESULT "
                "with version=2, head_sha and checks, including unverified causes. Run every command "
                f"in the foreground and allow at least {allowance}. "
                "No general CI result satisfies a check.")
            kwargs = {**self.dispatch_kwargs, "cwd": directory,
                "workspace": DisposableWorkspace(directory, source), "writable_dirs": (),
                "command_policy": replace(self.stage_policy("verify", self.state.change_request_id),
                    test_command=None, verify_prefixes=tuple(check.command for check in pending))}
            self.control.move("verify")
            outcome = self.recorder.stage("verify", instruction, frozen_identity=identity, **kwargs)
            self.report.stages.append(outcome)
            self.report.stage_details.append(self.api.StageReportDetails(
                self.recorder.iteration, None))
            if not outcome.succeeded or outcome.result is None or outcome.result.asynchronous:
                if outcome.result is not None and outcome.result.failure_code == "timeout":
                    return self.verification_timeout(outcome)
                return self.stop_verification_incomplete(
                    "pending verification could not execute",
                    "Restore the verification environment and rerun the pending checks")
            if (_git_output(directory, "rev-parse", "HEAD") != self.plan_head
                    or _git_output(directory, "diff", "--name-only", "HEAD")):
                raise VerificationError("verifier changed the tracked source under verification")
            spoken = outcome.result.agent_output
            end = spoken.rfind("END_VERIFICATION_RESULT")
            begin = spoken.rfind("VERIFICATION_RESULT", 0, end)
            if begin < 0 or end < 0:
                raise VerificationError("verifier returned no structured result")
            result = json.loads(spoken[begin + len("VERIFICATION_RESULT"):end].strip())
            if (not isinstance(result, dict) or not isinstance(result.get("checks"), list)
                    or any(not isinstance(item, dict) for item in result["checks"])):
                raise VerificationError("verifier returned malformed check results")
            if result.get("head_sha") != self.plan_head:
                raise VerificationError("verifier returned another HEAD")
            if any(item.get("id") not in {check.id for check in pending}
                   or item.get("head_sha") != self.plan_head or item.get("history")
                   for item in result.get("checks", [])):
                raise VerificationError("verifier reported checks outside the pending set")
            if self.api._git_line(source, ["rev-parse", "HEAD"], 30) != self.plan_head:
                raise VerificationError("source HEAD changed during verification")
            if (_git_output(source, "status", "--porcelain", "--untracked-files=all") != source_status
                    or _git_output(source, "rev-parse", "--symbolic-full-name", "HEAD") != source_branch):
                raise VerificationError("source workspace changed during verification")
            tests, updated = self.api.verification_contract.normalize_tests(
                result, self.plan_head, plan=plan)
            self.state.verification_plan = updated
            self.plan_conclusion = tests["conclusion"]
            self.recorder.record_verdict("verify", "READY" if tests["passed"] else "BLOCKED",
                **self.api._legacy_tests({"tests": tests}))
            self.report.stage_details[-1].status = "READY" if tests["passed"] else "BLOCKED"
            self.status_writer.stage_finished(outcome.result, self.report.stage_details[-1].status)
            self.journal.record("stage_result", role="verify", component="execution_plan",
                status=self.report.stage_details[-1].status, correlation={"head_sha": self.plan_head})
            self.save_plan()
            remaining = [check for check in updated.checks if check.required
                         and not is_manual_command(check.command)
                         and (check.executor, check.profile) != identity
                         and updated.current(check.id, self.plan_head) == "unverified"]
            if remaining and all(updated.current(check.id, self.plan_head) == "pass" for check in pending):
                return self.verify_pending(continuing=True)
            return self.verification_barrier()
        except (OSError, ValueError, RuntimeError, self.api.subprocess.SubprocessError) as error:
            return self.stop_verification_incomplete(
                f"pending verification is unverified: {error}",
                "Restore the verification environment and rerun the pending checks")
        finally:
            self.api._remove_workspace(directory)
