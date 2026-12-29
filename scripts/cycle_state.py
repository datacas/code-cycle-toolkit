"""Mutable state shared by dispatch, history, and the stage loop."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from .cycle_history import CycleHistoryStore
    from .router import Target
    from .verification_plan import VerificationPlan


@dataclass
class SessionState:
    change_request_id: str | None = None
    previous_resolve_target: Target | None = None
    previous_resolve_used_fallback: bool = False
    review_attempts: set[str] = field(default_factory=set)
    pending_recovery: dict[str, Any] | None = None
    verification_plan: VerificationPlan | None = None
    criteria_context: str = ""
    history_store: CycleHistoryStore | None = None
    history_lock: tuple[CycleHistoryStore, str, str] | None = None
    #: Configured checks the runtime saw declined, by check identity (#398).
    #: Read from its own permission outcomes, never from what an agent reported.
    declined_checks: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: The last CI gate result read for each head SHA, so a stop that reports
    #: the gate never reads or waits for the same checks again (#399).
    ci_reads: dict[str, Any] = field(default_factory=dict)
    #: The head of the clean review the gate just approved. Only a later cap can
    #: still stop such a cycle, and it reports that read, whoever reviewed it.
    approved_head: str | None = None
    #: Failed publications whose single retry the next dispatch carries (#446).
    retry_claim: tuple[str, ...] = ()
