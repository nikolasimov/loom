"""The task status machine: one table, no database, fully testable.

PLAN.md section 3.2 lists every legal ``(from, to, who, guard)`` combination.
Everything not in that table is invalid and must be rejected with the legal
next states in the error hint, so an agent can recover without guessing.

Why a pure module: transition rules are the most-edited business logic in the
project (reviews, reopening, cancellation all route through them). Keeping them
free of SQLAlchemy means the whole matrix is testable in microseconds with no
database, and the service can only enforce what this table allows.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from loom.core.errors import InvalidTransition

__all__ = [
    "STATUSES",
    "TransitionDecision",
    "TransitionRule",
    "can_transition",
    "legal_next_states",
    "validate_transition",
]

# Ordered so error hints read naturally.
STATUSES: Final[tuple[str, ...]] = (
    "todo",
    "in_progress",
    "blocked",
    "needs_review",
    "done",
    "cancelled",
)

# Roles that may act as a worker on a task they hold.
_WORKER_ROLES: Final[frozenset[str]] = frozenset({"owner", "reviewer", "worker"})
# Approving a review is a human decision (PLAN.md section 3.2, "human reviewer only").
_REVIEWER_ROLES: Final[frozenset[str]] = frozenset({"owner", "reviewer"})
# Administrative transitions say "human" in the plan, not "owner": any human
# role qualifies, so the role list is the full set and ``human_only`` filters
# by actor kind.
_ANY_HUMAN: Final[frozenset[str]] = frozenset({"owner", "reviewer", "worker", "reader"})


@dataclass(frozen=True)
class TransitionRule:
    """One row of the PLAN.md section 3.2 table.

    ``requires_claim`` means the caller must hold the task's live claim. A
    human owner may take such transitions without a claim (there are no claims
    at all until P2), which is recorded here rather than special-cased in the
    service, so the rule stays in one place.
    """

    allowed_roles: frozenset[str]
    human_only: bool = False
    requires_claim: bool = False
    # ``True``: only when requires_review is set. ``False``: only when it is unset.
    # ``None``: the flag is irrelevant to this transition.
    review_flag: bool | None = None


TRANSITIONS: Final[dict[tuple[str, str], TransitionRule]] = {
    # Starting work: any worker, but the ready/claim checks happen in the service.
    ("todo", "in_progress"): TransitionRule(_WORKER_ROLES),
    # Working states.
    ("in_progress", "blocked"): TransitionRule(_WORKER_ROLES, requires_claim=True),
    ("in_progress", "needs_review"): TransitionRule(
        _WORKER_ROLES, requires_claim=True, review_flag=True
    ),
    ("in_progress", "done"): TransitionRule(_WORKER_ROLES, requires_claim=True, review_flag=False),
    ("in_progress", "todo"): TransitionRule(_WORKER_ROLES, requires_claim=True),
    # Unblocking is not ownership-sensitive: a second worker may pick it up.
    ("blocked", "todo"): TransitionRule(_WORKER_ROLES),
    # The review gate: human reviewer only.
    ("needs_review", "done"): TransitionRule(_REVIEWER_ROLES, human_only=True, review_flag=True),
    ("needs_review", "in_progress"): TransitionRule(_REVIEWER_ROLES, human_only=True),
    # Administration.
    ("done", "todo"): TransitionRule(_ANY_HUMAN, human_only=True),
    ("todo", "cancelled"): TransitionRule(_ANY_HUMAN, human_only=True),
    ("blocked", "cancelled"): TransitionRule(_ANY_HUMAN, human_only=True),
    ("needs_review", "cancelled"): TransitionRule(_ANY_HUMAN, human_only=True),
}


@dataclass(frozen=True)
class TransitionDecision:
    """The answer plus enough context to explain a refusal."""

    allowed: bool
    reason: str = ""
    legal_next_states: tuple[str, ...] = ()


def legal_next_states(from_status: str, *, requires_review: bool | None = None) -> tuple[str, ...]:
    """Every status legally reachable from ``from_status``, in STATUSES order.

    When ``requires_review`` is known, transitions blocked by the review gate
    are filtered out too: a hint that offers an action the caller cannot take
    is worse than no hint at all.
    """
    targets: list[str] = []
    for to_status in STATUSES:
        rule = TRANSITIONS.get((from_status, to_status))
        if rule is None:
            continue
        if requires_review is not None:
            if rule.review_flag is True and not requires_review:
                continue
            if rule.review_flag is False and requires_review:
                continue
        targets.append(to_status)
    return tuple(targets)


def can_transition(
    from_status: str,
    to_status: str,
    *,
    actor_kind: str,
    actor_role: str,
    requires_review: bool,
    is_claim_holder: bool = False,
) -> TransitionDecision:
    """Decide whether ``actor`` may move a task from one status to another."""
    if from_status == to_status:
        return TransitionDecision(True)

    rule = TRANSITIONS.get((from_status, to_status))
    if rule is None:
        return TransitionDecision(
            False,
            reason=f"{from_status} -> {to_status} is not a legal transition",
            legal_next_states=legal_next_states(from_status, requires_review=requires_review),
        )

    if actor_role not in rule.allowed_roles:
        return TransitionDecision(
            False,
            reason=f"role {actor_role} may not move {from_status} -> {to_status}",
            legal_next_states=legal_next_states(from_status, requires_review=requires_review),
        )

    if rule.human_only and actor_kind != "human":
        return TransitionDecision(
            False,
            reason=f"{from_status} -> {to_status} is reserved for humans",
            legal_next_states=legal_next_states(from_status, requires_review=requires_review),
        )

    human_owner_override = actor_kind == "human" and actor_role == "owner"
    if rule.requires_claim and not (is_claim_holder or human_owner_override):
        return TransitionDecision(
            False,
            reason="the caller does not hold this task's claim",
            legal_next_states=legal_next_states(from_status, requires_review=requires_review),
        )

    if rule.review_flag is True and not requires_review:
        return TransitionDecision(
            False,
            reason="this task does not require review",
            legal_next_states=legal_next_states(from_status, requires_review=requires_review),
        )
    if rule.review_flag is False and requires_review:
        return TransitionDecision(
            False,
            reason="this task requires review before it can be done",
            legal_next_states=legal_next_states(from_status, requires_review=requires_review),
        )

    return TransitionDecision(True)


def validate_transition(
    from_status: str,
    to_status: str,
    *,
    task_key: str,
    actor_kind: str,
    actor_role: str,
    requires_review: bool,
    is_claim_holder: bool = False,
) -> None:
    """Raise :class:`InvalidTransition` unless the move is allowed.

    The hint lists the legal next states, which is what an agent needs to
    recover without reading the source.
    """
    decision = can_transition(
        from_status,
        to_status,
        actor_kind=actor_kind,
        actor_role=actor_role,
        requires_review=requires_review,
        is_claim_holder=is_claim_holder,
    )
    if decision.allowed:
        return

    legal = ", ".join(decision.legal_next_states) or "none"
    raise InvalidTransition(
        f"{task_key}: {decision.reason}.",
        hint=f"Legal next states from {from_status}: {legal}.",
        context={"task": task_key, "from": from_status, "to": to_status},
    )
