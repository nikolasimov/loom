"""Parametrized matrix for PLAN.md section 3.2: every (from, to, actor, gate).

One row per behavior the table promises. The point is that the *table itself*
is the spec: adding a transition without updating these cases should feel
wrong, and removing one will fail here.
"""

from __future__ import annotations

import pytest

from loom.core.errors import InvalidTransition
from loom.core.state_machine import (
    STATUSES,
    can_transition,
    legal_next_states,
    validate_transition,
)


@pytest.mark.parametrize(
    ("from_status", "to_status", "kind", "role", "review", "holder", "allowed"),
    [
        # Starting work is open to any worker, regardless of claims.
        ("todo", "in_progress", "agent", "worker", False, False, True),
        ("todo", "in_progress", "human", "owner", False, False, True),
        # A worker cannot skip straight to done or review without the states.
        ("todo", "done", "agent", "worker", False, True, False),
        ("todo", "needs_review", "agent", "worker", True, True, False),
        ("todo", "blocked", "agent", "worker", False, True, False),
        # In-progress transitions belong to the claim holder.
        ("in_progress", "done", "agent", "worker", False, True, True),
        ("in_progress", "done", "agent", "worker", False, False, False),
        ("in_progress", "done", "agent", "worker", True, True, False),
        # A human owner may administer without holding a claim (P1 has no claims).
        ("in_progress", "done", "human", "owner", False, False, True),
        ("in_progress", "blocked", "agent", "worker", False, True, True),
        ("in_progress", "blocked", "agent", "reader", False, True, False),
        ("in_progress", "needs_review", "agent", "worker", True, True, True),
        ("in_progress", "needs_review", "agent", "worker", False, True, False),
        ("in_progress", "todo", "agent", "worker", False, True, True),
        # The review gate is human-only, reviewer/owner only.
        ("needs_review", "done", "human", "reviewer", True, False, True),
        ("needs_review", "done", "human", "owner", True, False, True),
        ("needs_review", "done", "agent", "reviewer", True, False, False),
        ("needs_review", "done", "agent", "owner", True, False, False),
        ("needs_review", "done", "human", "worker", True, False, False),
        ("needs_review", "in_progress", "human", "reviewer", True, False, True),
        ("needs_review", "in_progress", "agent", "reviewer", True, False, False),
        # Unblocking is not ownership-sensitive; anyone may re-queue it.
        ("blocked", "todo", "agent", "worker", False, False, True),
        ("blocked", "todo", "human", "reviewer", False, False, True),
        # Administration is human-only.
        ("done", "todo", "human", "owner", False, False, True),
        ("done", "todo", "agent", "owner", False, False, False),
        ("todo", "cancelled", "human", "owner", False, False, True),
        ("todo", "cancelled", "agent", "owner", False, False, False),
        ("blocked", "cancelled", "human", "owner", False, False, True),
        ("needs_review", "cancelled", "human", "reviewer", True, False, True),
        ("done", "cancelled", "human", "owner", False, False, False),
        # No-ops are allowed: PATCH with the same status should not 422.
        ("in_progress", "in_progress", "agent", "worker", False, False, True),
    ],
)
def test_transition_matrix(
    from_status: str,
    to_status: str,
    kind: str,
    role: str,
    review: bool,
    holder: bool,
    allowed: bool,
) -> None:
    decision = can_transition(
        from_status,
        to_status,
        actor_kind=kind,
        actor_role=role,
        requires_review=review,
        is_claim_holder=holder,
    )

    assert decision.allowed is allowed, decision.reason


def test_unknown_target_lists_legal_next_states() -> None:
    decision = can_transition(
        "todo",
        "done",
        actor_kind="agent",
        actor_role="worker",
        requires_review=False,
    )

    assert not decision.allowed
    assert decision.legal_next_states == ("in_progress", "cancelled")


def test_hint_filters_out_review_blocked_targets() -> None:
    """A hint that offers `done` when the review gate forbids it is a bug."""
    legal = legal_next_states("in_progress", requires_review=True)

    assert "needs_review" in legal
    assert "done" not in legal

    legal_no_review = legal_next_states("in_progress", requires_review=False)
    assert "done" in legal_no_review
    assert "needs_review" not in legal_no_review


def test_validate_raises_invalid_transition_with_actionable_hint() -> None:
    with pytest.raises(InvalidTransition) as excinfo:
        validate_transition(
            "todo",
            "done",
            task_key="AUTH-1",
            actor_kind="agent",
            actor_role="worker",
            requires_review=False,
        )

    assert excinfo.value.code == "invalid_transition"
    assert "AUTH-1" in str(excinfo.value)
    assert "in_progress" in excinfo.value.hint


def test_validate_allows_the_happy_path() -> None:
    validate_transition(
        "in_progress",
        "done",
        task_key="AUTH-1",
        actor_kind="agent",
        actor_role="worker",
        requires_review=False,
        is_claim_holder=True,
    )


@pytest.mark.parametrize("status", STATUSES)
def test_every_status_is_known(status: str) -> None:
    """STATUSES drives the schema CHECK and the hints; keep them in sync."""
    assert status in {"todo", "in_progress", "blocked", "needs_review", "done", "cancelled"}
