"""Review reuse and CI/manual completion gates."""
from __future__ import annotations
import re
from dataclasses import replace
from typing import TYPE_CHECKING, Any
if TYPE_CHECKING:
    from .run_cycle import CycleReport, Reported, ci_gate
from cycle_journal import events as journal_events
from review_contract import RUNTIME_PROVENANCE

PENDING_AUDIT = ("receipt recovery has a pending required security audit; "
                 "resume the audit obligation")

class ReviewGate:
    def recover_review(self: Any, receipt: dict):
        """Recover a verdict, never manufacture verification from a receipt."""
        role, head = receipt["stage"], receipt["head_sha"]
        reported = self.api.Reported(present=True, status=receipt["status"], payload={
            "status": receipt["status"], "change_request_id": receipt["change_request_id"],
            "head_sha": head, "reviewed_head_sha": head, "blocking_findings": [],
            "findings": [], "verified_findings": [], "new_findings": [],
            "recovered_from_receipt": receipt["attempt_id"],
        })
        problem = self.receipt_problem(role, head, {receipt["attempt_id"]})
        if problem is None:
            try:
                comments = self.remote.comments(self.repo_id, receipt["change_request_id"])
                published = self.api.recover_comment_history(
                    comments, trusted_authors=self.trusted_authors,
                    scope=(self.repo_id, receipt["change_request_id"]))
                if any(finding.status == "open" and finding.blocks_approval
                       for finding in published.findings):
                    problem = "published findings still block approval"
                claims = {item["id"]: item["status"]
                          for item in receipt.get("finding_outcomes", [])}
                if any(finding.id in claims and claims[finding.id] != finding.status
                       for finding in published.findings):
                    problem = "receipt outcomes contradict published findings"
            except (self.api.CycleDriverError, self.api.ContractError) as error:
                problem = str(error)
        if problem is not None:
            return reported, self.stop(
                f"receipt recovery cannot establish a clean review: {problem}",
                reported=reported, stop_reason="no_progress", refusals_are_warnings=True)
        self.state.pending_recovery = None
        self.report.note(f"  recovery   recovered {role} verdict for {head}; "
                         "verification evidence remains separate; no review dispatched")
        if self.security_audit_pending():
            return reported, self.stop_verification_incomplete(
                "the required security audit has not completed",
                "Run the required security audit", reported=reported,
                refusals_are_warnings=True)
        return reported, None

    def security_audit_pending(self: Any) -> bool:
        """A receipt carries no audit evidence, so a required audit stays open."""
        security = self.execution_plan.stage("security")
        return bool(self.plan_managed and security.selected
                    and security.state.value != "completed")

    def pull_number(self: Any) -> str | None:
        return self.api._pull_number(self.state.change_request_id)

    def read_ci(self: Any, head: str, role: str | None, *, once: bool,
                move: bool = True) -> ci_gate.GateResult:
        """One read, or the one bounded wait, of the CI gate: recorded and shown.

        No stage runs while it waits and nothing else polls: under the parallel
        policy this is the cycle's only wait on the code host's checks. A read
        made only to report a stopped cycle leaves the control state alone.
        """
        if move:
            self.control.move("ci")
        number = self.pull_number()
        if number is None:
            result = self.api.ci_gate.GateResult(
                status=self.api.ci_gate.CI_UNREADABLE, head_sha=head,
                reason="the change request names no GitHub pull request number")
        else:
            timing = {}
            if self.ci_clock is not None:
                timing["clock"] = self.ci_clock
            if self.ci_sleep is not None:
                timing["sleep"] = self.ci_sleep
            result = self.api.ci_gate.wait_for_checks(
                self.checks_provider, self.repo_id, number, head, timeout=self.ci_timeout,
                poll_interval=self.ci_poll_interval, once=once,
                on_poll=lambda observed: self.status_writer.ci_observed(
                    observed, waiting=not once and observed.status == self.api.ci_gate.CI_PENDING),
                **timing)
        self.recorder.record_ci(result, mode="once" if once else "wait", role=role)
        self.status_writer.ci_observed(result, waiting=False)
        self.report.note(self.api._ci_line(result, once=once))
        self.state.ci_reads[head] = result
        return result

    def ci_gate_skip_reason(self: Any) -> str | None:
        """Why this cycle has no runtime CI gate to report, or None when it has."""
        if self.local_only:
            return "a local-only run has no change request checks"
        if not (self.parallel or self.plan_managed):
            return ("the strict CI policy has no runtime CI gate; its stages wait for "
                    "the checks themselves")
        if self.execution_plan.objective != "merge_ready":
            return f"the {self.execution_plan.objective} objective has no CI gate"
        if self.code_host not in (None, "github"):
            return "only GitHub checks can be read"
        return None

    def reviewed_head_on_record(self: Any) -> tuple[str | None, str | None, str | None]:
        """The head of the latest clean review, as `(head, role, why not)`.

        The same record a resume reuses: the latest trusted receipt is a clean
        runtime review and no published finding blocks. It stops nothing.
        """
        number = self.pull_number()
        trusted = self.api.trusted_logins(self.trusted_authors)
        if number is None or not trusted:
            return None, None, "no trusted clean review receipt can be identified"
        try:
            comments = self.remote.comments(self.repo_id, number)
            latest = None
            for comment in comments:
                author = (comment.author.strip().casefold()
                          if isinstance(comment.author, str) else None)
                if author not in trusted:
                    continue
                found, _ = self.api.read_stage_evidence(comment.body)
                mine = [receipt for receipt in found
                        if receipt["repo"] == self.repo_id
                        and receipt["change_request_id"] == number]
                if mine:
                    latest = mine[0]
            if (latest is None or latest["stage"] not in {"review", "rereview"}
                    or latest["status"] not in self.api.CLEAN_REVIEW_STATUSES
                    or self.api.receipt_provenance(latest) != self.api.RUNTIME_PROVENANCE):
                return None, None, "the latest trusted receipt is not a clean review"
            published = self.api.recover_comment_history(
                comments, trusted_authors=self.trusted_authors, scope=(self.repo_id, number))
        except (self.api.CycleDriverError, self.api.ContractError,
                self.api.HistoryError) as error:
            return None, None, (
                f"the review receipts could not be read: {self.api.readable(str(error), 200)}")
        if any(finding.status == "open" and finding.blocks_approval
               for finding in published.findings):
            return None, None, "published findings still block the review"
        return latest["head_sha"], latest["stage"], None

    def capped_gates(self: Any) -> dict[str, Any] | None:
        """Both gates of a cycle its local verification stopped (#399).

        CI and local verification are separate facts about one SHA, and neither
        changes the other: the checks are read once, without waiting, only to be
        reported, and a read this run already made of that SHA is reused.
        """
        if self.state.change_request_id is None:
            return None
        # A head this run already gated needs no skip reason or receipt: a manual
        # rereview is gated under either policy and its receipt is not reusable.
        head, role, skipped = self.state.approved_head, None, None
        if head is None:
            skipped = self.ci_gate_skip_reason()
            if skipped is None:
                head, role, skipped = self.reviewed_head_on_record()
        ci: dict[str, Any] = {"status": "not_read", "reason": skipped}
        if head is not None:
            try:
                result = (self.state.ci_reads.get(head)
                          or self.read_ci(head, role, once=True, move=False))
                ci = {"status": result.status, "head_sha": head,
                      "pr_head_sha": result.pr_head_sha, "reason": result.reason}
            except Exception as error:
                # A report-only read never replaces or breaks the stop it describes.
                ci = {"status": "not_read",
                      "reason": f"the checks could not be read ({type(error).__name__})"}
        plan = self.state.verification_plan
        judged = head or self.plan_head or ""
        required = [check for check in plan.checks if check.required] if plan else []
        states = {check.id: plan.current(check.id, judged) for check in required}
        unresolved = [check for check, state in states.items() if state != "pass"]
        unresolved += [check for check in self.state.declined_checks if check not in unresolved]
        failed = self.plan_conclusion == "failed" or "fail" in states.values()
        return {"reviewed_head_sha": head, "ci": ci,
                "local_verification": "failed" if failed else "not_verified",
                "unresolved_checks": unresolved, "readiness": "not_ready"}

    def receipt_problem(self: Any, role: str, head: str, attempts: set[str],
                        provenance: str = RUNTIME_PROVENANCE) -> str | None:
        """Why no trusted receipt on the change request vouches for a clean review.

        The PR comment is the record of a clean review awaiting its checks, so
        approval never rests on the structured result alone. A trusted receipt
        of one of `attempts` must name this stage, this head, a clean status
        and `provenance`; none of their receipts may say otherwise; and nothing
        may have been published after them.
        """
        number = self.pull_number()
        trusted = self.api.trusted_logins(self.trusted_authors)
        if not trusted:
            return "review.trusted_authors is empty, so no receipt can be authenticated"
        if number is None or not attempts:
            return "the review has no pull request number or recorded attempt to look for"
        try:
            comments = self.remote.comments(self.repo_id, number)
        except self.api.CycleDriverError as error:
            return f"the comments of change request {number} could not be read: {error}"
        receipts = []
        published_receipts = []
        for comment in comments:
            author = (comment.author.strip().casefold()
                      if isinstance(comment.author, str) else None)
            if author not in trusted:
                continue
            # A rejected receipt is attributed only by comparing its declared
            # attempt with the runtime journal. Never infer identity from its
            # raw JSON, which is exactly the untrusted input being rejected.
            found, malformed = self.api.read_stage_evidence(comment.body)
            for problem in malformed:
                diagnostic = ReviewGate.rejected_receipt_diagnostic(self, comment, problem)
                if problem.attempt_id is not None and problem.attempt_id in attempts:
                    return diagnostic
                line = "warning: " + diagnostic
                if all(text != line for _, text in self.report.notes):
                    self.report.note(line)
            comment_receipts = [receipt for receipt in found
                                if receipt["repo"] == self.repo_id
                                and receipt["change_request_id"] == number]
            receipts.extend(comment_receipts)
            # Summary comments accumulate receipts, with the current attempt
            # first and earlier attempts repeated after it. Only the first
            # matching receipt in each comment identifies that publication;
            # quoted receipts later in the same body are historical evidence.
            if comment_receipts:
                published_receipts.append(comment_receipts[0])
        mine = [receipt for receipt in receipts if receipt["attempt_id"] in attempts]
        if not mine:
            return "no trusted comment carries its receipt"
        if any(receipt["stage"] != role or receipt["head_sha"] != head
               or receipt["status"] not in self.api.CLEAN_REVIEW_STATUSES for receipt in mine):
            return "its receipt names another stage, head or status"
        if any(self.api.receipt_provenance(receipt) != provenance for receipt in mine):
            return f"its receipt is not a {provenance} receipt"
        if published_receipts[-1]["attempt_id"] not in attempts:
            return "another stage published after it"
        return None

    def rejected_receipt_diagnostic(self: Any, comment: Any, problem: Any) -> str:
        """Render a rejected receipt with provider identity and its declared attempt."""
        comment_id = comment.id if isinstance(comment.id, str) and comment.id else "unknown"
        url = comment.url if isinstance(comment.url, str) and comment.url else "unknown"
        attempt = problem.attempt_id or "unknown"
        reason = self.api.readable(problem.reason, 200)
        return (f"rejected receipt: {reason}; comment_id={comment_id}; url={url}; "
                f"attempt_id={attempt}")

    def gated_review_attempt(self: Any, head: str, number: str) -> set[str]:
        """Return the last journaled review dispatch for this PR and exact head."""
        try:
            rows = journal_events(
                self.telemetry.path, self.repo_id, task_id=self.task_id,
                kinds=("stage_result",))
        except Exception:
            return set()
        matches = []
        for row in rows:
            if (row.get("change_request_id") != number
                    or row.get("role") not in {"review", "rereview"}
                    or not isinstance(row.get("attempt_id"), str)):
                continue
            correlation = row.get("correlation")
            if not isinstance(correlation, dict) or correlation.get("head_sha") != head:
                continue
            matches.append(row)
        return {matches[-1]["attempt_id"]} if matches else set()

    def clean_head(self: Any, role: str, reported: Reported) -> tuple[str | None, CycleReport | None]:
        """The head a clean review completed on, once its result and receipt hold."""
        problem = self.api.clean_review_problem(reported.payload, role)
        if problem is not None:
            return None, self.stop(
                f"the {role} reported {reported.status} without a valid completed "
                f"clean review: {problem}", reported=reported)
        head = reported.payload["reviewed_head_sha"]
        problem = self.receipt_problem(role, head, self.state.review_attempts)
        if problem is not None:
            return None, self.stop(
                f"the {role} reported {reported.status} for {head[:12]}, but {problem}; "
                "the receipt on the change request is the record of a clean review",
                "BLOCKED", reported=reported)
        return head, None

    def gate(self: Any, role: str, head: str, attempts: set[str], reported: Reported,
             provenance: str = RUNTIME_PROVENANCE):
        """Wait for the checks of a clean review's head; approve only on a pass.

        Returns `("approved" | "moved" | "failed", result)`, or the report of a
        stop. The final barrier is all of: every required check of `head`
        passed while it was still the change request's head, and the clean
        review's receipt still holds with nothing published after it.
        """
        result = self.read_ci(head, role, once=False)
        number = self.pull_number() or self.state.change_request_id
        if result.status == self.api.ci_gate.CI_PASSED:
            problem = self.receipt_problem(role, head, attempts, provenance)
            if problem is not None:
                return self.stop(
                    f"the checks of {head[:12]} passed, but the clean {role}'s receipt "
                    f"no longer holds: {problem}", "BLOCKED", reported=reported)
            self.state.approved_head = head
            return "approved", result
        if result.status == self.api.ci_gate.CI_HEAD_MOVED:
            return "moved", result
        if result.status == self.api.ci_gate.CI_CONFLICTING:
            return "conflicting", result
        if result.status == self.api.ci_gate.CI_MERGEABILITY_UNKNOWN:
            return self.stop(
                f"GitHub could not determine whether the change request at {head[:12]} "
                f"can merge with its base after bounded retries: {self.api._ci_detail(result)}",
                "BLOCKED", reported=reported, stop_reason="ci_unreadable")
        if result.status == self.api.ci_gate.CI_FAILED:
            return "failed", result
        detail = self.api._ci_detail(result)
        if result.status == self.api.ci_gate.CI_TIMEOUT:
            return self.stop(
                f"the {role} of {head[:12]} is clean and stays valid for that head, but "
                f"its checks had not all passed after {self.api._duration(self.ci_timeout)}: {detail}; "
                f"resume with --from rereview --pr {number} --ci-policy parallel to keep "
                "waiting without another review",
                "BLOCKED", reported=reported, stop_reason="ci_timeout")
        if result.status in {self.api.ci_gate.CI_SKIPPED, self.api.ci_gate.NO_CI_CHECKS_FOUND}:
            return self.stop(
                f"the {role} of {head[:12]} is clean, but its checks cannot pass "
                f"({result.status}): {detail}; approval needs every required check "
                "to succeed on that head",
                self.api.UNRESOLVED_END, reported=reported, stop_reason="ci_not_passing")
        return self.stop(f"the checks of {head[:12]} could not be read: {detail}",
                    "BLOCKED", reported=reported, stop_reason="ci_unreadable")

    def check_strict_mergeability(self: Any, head: str) -> ci_gate.GateResult | CycleReport | None:
        """Check GitHub mergeability before a sequential-policy approval."""
        if self.code_host != "github":
            return None
        number = self.pull_number()
        if number is None:
            return self.stop("the reviewed change request has no GitHub pull request number",
                        "BLOCKED", stop_reason="ci_unreadable")
        for attempt in range(3):
            try:
                pull = self.checks_provider.pull(self.repo_id, number)
            except self.api.ci_gate.CheckReadError as error:
                return self.stop(f"the change request mergeability could not be read: {error}",
                            "BLOCKED", stop_reason="ci_unreadable")
            if pull.state != "OPEN":
                return self.stop(f"the change request is {pull.state.lower()}, not open",
                            "BLOCKED", stop_reason="ci_unreadable")
            if pull.head_sha != head:
                return self.stop(
                    f"the change request head moved from {head[:12]} to "
                    f"{pull.head_sha[:12]} before mergeability was checked",
                    "BLOCKED", stop_reason="head_moved")
            if pull.mergeable is True:
                return None
            if pull.mergeable is False and pull.mergeable_state == "dirty":
                return self.api.ci_gate.GateResult(
                    status=self.api.ci_gate.CI_CONFLICTING, head_sha=head, pr_head_sha=head,
                    reason="the change request conflicts with its base branch")
            if attempt < 2:
                (self.ci_sleep or time.sleep)(min(self.ci_poll_interval, 5))
        return self.api.ci_gate.GateResult(
            status=self.api.ci_gate.CI_MERGEABILITY_UNKNOWN, head_sha=head, pr_head_sha=head,
            reason="GitHub could not determine whether the change request is mergeable")

    def reusable_review(self: Any, *, stop_on_repeat: bool = False):
        """The clean review a resumed change request already has, when it holds.

        The receipt on the change request is the record: when the latest
        trusted receipt is a clean review or re-review of the current head and
        the published findings block nothing, the review is not run again and
        the cycle only waits for its checks. Anything else reviews the head.
        Returns `((role, status, head, attempts) | None, stop | None)`.
        """
        number = self.pull_number()
        if number is None:
            return None, self.stop(
                f"the parallel CI policy needs a GitHub pull request number, not "
                f"{self.state.change_request_id}", "BLOCKED", stop_reason="ci_unreadable")
        try:
            comments = self.remote.comments(self.repo_id, number)
            pull = self.checks_provider.pull(self.repo_id, number)
        except (self.api.CycleDriverError, self.api.ci_gate.CheckReadError) as error:
            return None, self.stop(
                f"whether change request {number} already has a clean review could "
                f"not be read: {error}", "BLOCKED", stop_reason="ci_unreadable")
        if pull.state != "OPEN":
            return None, self.stop(
                f"change request {number} is {pull.state.lower()}, not open", "BLOCKED")
        self.recorder.review_reused = False
        gated_attempts = ReviewGate.gated_review_attempt(self, pull.head_sha, number)
        rejected = []
        trusted = self.api.trusted_logins(self.trusted_authors)
        for comment in comments:
            author = (comment.author.strip().casefold()
                      if isinstance(comment.author, str) else None)
            if author not in trusted:
                continue
            _, malformed = self.api.read_stage_evidence(comment.body)
            rejected.extend((comment, problem) for problem in malformed)
        if rejected:
            diagnostics = []
            gated = []
            last_rejected_index = max(comments.index(comment) for comment, _ in rejected)
            clean_receipt_after_rejection = False
            for index, comment in enumerate(comments):
                if index <= last_rejected_index:
                    continue
                author = (comment.author.strip().casefold()
                          if isinstance(comment.author, str) else None)
                if author not in trusted:
                    continue
                found, _ = self.api.read_stage_evidence(comment.body)
                if any(receipt["repo"] == self.repo_id
                       and receipt["change_request_id"] == number
                       and receipt["stage"] in {"review", "rereview"}
                       and receipt["head_sha"] == pull.head_sha
                       and receipt["status"] in self.api.CLEAN_REVIEW_STATUSES
                       and self.api.receipt_provenance(receipt) == self.api.RUNTIME_PROVENANCE
                       for receipt in found):
                    clean_receipt_after_rejection = True
                    break
            for comment, problem in rejected:
                diagnostic = ReviewGate.rejected_receipt_diagnostic(self, comment, problem)
                if problem.attempt_id is not None and problem.attempt_id in gated_attempts:
                    gated.append(diagnostic)
                else:
                    diagnostics.append(diagnostic)
            for diagnostic in sorted(set(diagnostics)):
                line = "warning: " + diagnostic
                if all(text != line for _, text in self.report.notes):
                    self.report.note(line)
            if gated and (self.automatic_resume
                          or self.start_from not in {"review", "rereview"}):
                return None, self.stop(
                    "\n".join(sorted(set(gated))), self.api.UNRESOLVED_END,
                    stop_reason="no_progress")
            if gated:
                for diagnostic in sorted(set(gated)):
                    line = "warning: " + diagnostic
                    if all(text != line for _, text in self.report.notes):
                        self.report.note(line)
            # A rejected receipt never supplies evidence for reuse. `--from
            # review|rereview` is the explicit recovery path and dispatches a
            # fresh attempt, which supersedes the journaled gate.
            if (diagnostics or gated) and not clean_receipt_after_rejection:
                return None, None
        receipt_comments = []
        for comment in comments:
            body = comment.body
            _, malformed = self.api.read_stage_evidence(body)
            for problem in malformed:
                marker = re.compile(
                    r"<!--\s*code-cycle-stage\s+" + re.escape(problem.raw) + r"\s*-->"
                )
                body = marker.sub("", body)
            receipt_comments.append(replace(comment, body=body))
        try:
            receipts = [receipt for receipt in self.api.trusted_receipts(
                            receipt_comments, trusted_authors=self.trusted_authors)
                        if receipt["repo"] == self.repo_id
                        and receipt["change_request_id"] == number]
            published = self.api.recover_comment_history(
                comments, trusted_authors=self.trusted_authors, scope=(self.repo_id, number))
        except self.api.ContractError as error:
            self.report.note(f"  resume   no clean review reused: {self.api.readable(str(error), 200)}")
            return None, None
        latest = receipts[-1] if receipts else None
        completed_reviews = [receipt for receipt in receipts
                             if receipt["stage"] in {"review", "rereview"}
                             and self.api.completes(receipt["stage"], receipt["status"],
                                                    self.ci_policy)]
        latest_review = completed_reviews[-1] if completed_reviews else None
        if latest_review is not None and latest_review["head_sha"] == pull.head_sha:
            if (self.verification_answers and self.start_from in {"review", "rereview"}
                    and self.plan_head and pull.head_sha != self.plan_head):
                return None, self.stop(
                    f"the checkout is at {self.plan_head[:12]} but the change request is at "
                    f"{pull.head_sha[:12]}; synchronize the checkout before resuming",
                    "BLOCKED", stop_reason="head_moved")
            if (latest_review["status"] in self.api.CLEAN_REVIEW_STATUSES
                    and self.security_audit_pending()):
                if self.verification_answers and self.start_from in {"review", "rereview"}:
                    # The requested review can supply the missing audit.
                    return None, None
                return None, self.stop_verification_incomplete(
                    "the required security audit has not completed",
                    "Run the required security audit", refusals_are_warnings=True)
            clean_is_latest = (
                self.parallel
                and latest is latest_review
                and latest_review["status"] in self.api.CLEAN_REVIEW_STATUSES
                and self.api.receipt_provenance(latest_review) == self.api.RUNTIME_PROVENANCE
                and not any(finding.status == "open" and finding.blocks_approval
                            for finding in published.findings)
            )
            if clean_is_latest:
                self.recorder.review_reused = True
                self.report.note(
                    f"  resume   reused the clean {latest_review['stage']} of "
                    f"{latest_review['head_sha'][:12]} from its receipt; no review dispatched")
                return (latest_review["stage"], latest_review["status"],
                        latest_review["head_sha"], {latest_review["attempt_id"]}), None
            if stop_on_repeat and latest is latest_review:
                dispatch = "review" if self.start_from in {"implement", "review"} else "rereview"
                reason = (
                    f"a runtime {latest_review['stage']} already completed for unchanged "
                    f"head {pull.head_sha}; duplicate {dispatch} dispatch "
                    "stopped as no progress"
                )
                return None, self.stop(reason, self.api.UNRESOLVED_END,
                                       stop_reason="no_progress")
            if (self.start_from == "review" and not stop_on_repeat
                    and latest is latest_review and hasattr(self.remote, "publish_review")
                    and latest_review["status"] == "CHANGES_REQUESTED"
                    and published.active_review == latest_review["attempt_id"]
                    and self.api.receipt_provenance(latest_review) == self.api.RUNTIME_PROVENANCE):
                self.recorder.review_reused = True
                return (latest_review["stage"], latest_review["status"],
                        latest_review["head_sha"], {latest_review["attempt_id"]}), None
        # A manual rereview is never reused for being clean and trusted; only
        # `manual_review` accepts one, on its own conditions.
        if (latest is None or latest["stage"] not in {"review", "rereview"}
                or latest["status"] not in self.api.CLEAN_REVIEW_STATUSES
                or self.api.receipt_provenance(latest) != self.api.RUNTIME_PROVENANCE):
            return None, None
        if latest["head_sha"] != pull.head_sha:
            self.report.note(
                f"  resume   the clean {latest['stage']} of {latest['head_sha'][:12]} "
                f"does not hold for the current head {self.api.readable(pull.head_sha, 12)}; "
                "reviewing the current head")
            return None, None
        if any(finding.status == "open" and finding.blocks_approval
               for finding in published.findings):
            self.report.note("  resume   the published findings still block approval; "
                        "reviewing again")
            return None, None
        self.recorder.review_reused = True
        self.report.note(
            f"  resume   reused the clean {latest['stage']} of {latest['head_sha'][:12]} "
            "from its receipt; no review dispatched")
        return (latest["stage"], latest["status"], latest["head_sha"],
                {latest["attempt_id"]}), None

    def manual_step(self: Any, number: str, head: str) -> str:
        """The command that records a manual rereview of `head` (#346)."""
        return (f"python3 manual_rereview.py record --repo {self.repo_id} --pr {number} "
                f"--status APPROVED --confirm-head {head} "
                "--check RESULT:NAME:EVIDENCE")

    def manual_hint(self: Any, reported: Reported) -> str:
        """What closes a cycle whose rereview could not complete here (#346)."""
        number = self.pull_number()
        if number is None:
            return ""
        head = (reported.payload or {}).get("head_sha")
        if not isinstance(head, str) or self.api.FULL_SHA.fullmatch(head) is None:
            head = "<current head SHA>"
        return ("; a rereview done outside the runtime has no receipt until it is "
                f"recorded with `{self.manual_step(number, head)}`, then resume with "
                f"--from rereview --pr {number}")

    def manual_review(self: Any):
        """The confirmed manual rereview a resume closes on, when it holds (#346).

        Considered only when the latest trusted receipt of the change request
        is a manual one; anything else returns `(None, None)` and the resume
        goes on as before. It is accepted only when the account that published
        it is the operator it names, it is a clean rereview confirmed for the
        change request's current head, nothing readable was published after
        it, and every published finding that still blocks approval is one it
        verified. Otherwise the cycle stops for a person with the missing
        step: a manual rereview is never replaced by a runtime one behind the
        operator's back, nor upgraded to one.
        Returns `((role, status, head, attempts) | None, stop | None)`.
        """
        number = self.pull_number()
        trusted = self.api.trusted_logins(self.trusted_authors)
        if number is None or not trusted:
            return None, None
        try:
            comments = self.remote.comments(self.repo_id, number)
        except (self.api.CycleDriverError, self.api.HistoryError):
            return None, None
        latest, publisher = None, None
        for comment in comments:
            author = (comment.author.strip().casefold()
                      if isinstance(comment.author, str) else None)
            if author not in trusted:
                continue
            try:
                found = self.api.stage_evidence(comment.body)
            except self.api.ContractError:
                # Unreadable, so it cannot be ruled out as the latest.
                latest, publisher = None, None
                continue
            for receipt in found:
                if receipt["repo"] == self.repo_id and receipt["change_request_id"] == number:
                    latest, publisher = receipt, author
        if latest is None or self.api.receipt_provenance(latest) != self.api.MANUAL_PROVENANCE:
            return None, None
        try:
            pull = self.checks_provider.pull(self.repo_id, number)
        except self.api.ci_gate.CheckReadError as error:
            return None, self.stop(
                f"the manual rereview of change request {number} could not be "
                f"checked against its head: {error}", "BLOCKED",
                stop_reason="ci_unreadable")
        if pull.state != "OPEN":
            return None, self.stop(
                f"change request {number} is {pull.state.lower()}, not open", "BLOCKED")
        reviewed = latest["head_sha"]
        step = self.manual_step(number, pull.head_sha)

        def rejected(problem: str) -> tuple[None, CycleReport]:
            return None, self.stop(
                f"the latest receipt of change request {number} is a manual rereview "
                f"of {reviewed[:12]}, but {problem}; a manual rereview is never "
                "upgraded to a runtime one", self.api.UNRESOLVED_END,
                stop_reason="manual_rereview_rejected")

        if latest["operator"].strip().casefold() != publisher:
            return rejected(
                f"it names operator {self.api.readable(latest['operator'], 40)!r} while "
                f"{self.api.readable(publisher or '', 40)!r} published it")
        if reviewed != pull.head_sha:
            return rejected(
                f"the current head is {self.api.readable(pull.head_sha, 12)}: a new head "
                "invalidates the confirmation. Review the current head and record "
                f"it with `{step}`, or resume with --from review to have the "
                "runtime review it")
        if latest["status"] not in self.api.CLEAN_REVIEW_STATUSES:
            return rejected(
                f"it requested changes ({latest['status']}). Resolve them with "
                f"--from resolve --pr {number}, then rereview the new head")
        try:
            published = self.api.recover_comment_history(
                comments, trusted_authors=self.trusted_authors, scope=(self.repo_id, number))
        except self.api.ContractError as error:
            return rejected(f"the published review history cannot be read: "
                            f"{self.api.readable(str(error), 200)}")
        verified = {item["id"] for item in latest.get("finding_outcomes", [])
                    if item["status"] in {"resolved", "not_applicable"}}
        blocking = sorted(finding.id for finding in published.findings
                          if finding.status == "open" and finding.blocks_approval
                          and finding.id not in verified)
        if blocking:
            return rejected(
                f"published findings still block approval and it verified none of "
                f"them: {', '.join(blocking)}. Record their outcomes with "
                "--finding REV-NNN=resolved in a new manual record")
        self.report.review_provenance = self.api.MANUAL_PROVENANCE
        self.recorder.review_provenance = self.api.MANUAL_PROVENANCE
        declared = "; ".join(
            f"{self.api.readable(item['name'], 60)} {item['result']}" for item in latest["checks"])
        self.report.note(
            f"  resume   accepted the manual rereview of {reviewed[:12]} by "
            f"{self.api.readable(latest['operator'], 40)} ({latest['attempt_id']}); checks "
            f"declared by the operator, not run by the runtime: {declared}")
        self.journal.record(
            "stage_result", role="rereview", stage_seq=self.recorder.stage_seq,
            component="runtime", status="manual_rereview_accepted",
            reason="the confirmed manual rereview of the current head is the review "
                   "the cycle closes on, after its required checks pass",
            correlation={"head_sha": reviewed, "attempt_id": latest["attempt_id"],
                         "review_provenance": self.api.MANUAL_PROVENANCE})
        return ("rereview", latest["status"], reviewed, {latest["attempt_id"]}), None

    def close_manual(self: Any, clean, reported: Reported) -> CycleReport:
        """Approve a confirmed manual rereview only once its head's checks pass.

        The same CI gate as a runtime review, under either CI policy: a manual
        rereview never bypasses a required check, a conflict, or a later
        publication. What it cannot approve goes to a person, never to a
        runtime resolution it did not ask for.
        """
        role, verdict, head, attempts = clean
        self.report.verdict = verdict
        number = self.pull_number() or self.state.change_request_id
        outcome = self.gate(role, head, attempts, reported, provenance=self.api.MANUAL_PROVENANCE)
        if isinstance(outcome, self.api.CycleReport):
            return outcome
        kind, result = outcome
        if kind == "approved":
            return self.stop("", self.api.APPROVED_END, reported=reported, stop_reason="approved")
        if kind == "moved":
            new = self.api.readable(result.pr_head_sha or "", 40)
            return self.stop(
                f"the change request's head moved after the manual rereview of "
                f"{head[:12]}, which invalidates its confirmation; review the new "
                f"head and record it with `{self.manual_step(number, new)}`",
                self.api.UNRESOLVED_END, reported=reported, stop_reason="head_moved")
        detail = self.api._ci_detail(result)
        if kind == "conflicting":
            detail = "the change request conflicts with its base branch"
        return self.stop(
            f"the manual rereview of {head[:12]} is clean, but {detail}; a manual "
            f"rereview never bypasses the required checks: resolve with --from "
            f"resolve --pr {number}", self.api.UNRESOLVED_END, reported=reported,
            stop_reason="ci_not_passing")
