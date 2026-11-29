"""Publication fan-out in the caller's transaction; no external IO or internal commit."""

from time import perf_counter

from sqlalchemy import select

from app.core.errors import AppError
from app.modules.auth.models import User
from app.modules.notifications import service as notifications
from app.modules.policies.models import Policy
from app.modules.policies.service import get_policy_context, today_kst
from app.modules.todos import service as todos
from app.modules.todos.eligibility import evaluate_eligibility
from app.modules.users.service import get_personalization_context


def context_at(db, policy_id, reference_date):
    try:
        return get_policy_context(db, policy_id, reference_date)
    except AppError as exc:
        if exc.code == "POLICY_NOT_EFFECTIVE":
            return None
        raise


def assessment(context, profile):
    if context is None or context.state != "active":
        return "not_eligible"
    return evaluate_eligibility(context.eligibility, profile).state


def explicitly_related(context, profile):
    rules = context.eligibility
    return bool(
        (profile.region_code and profile.region_code in rules.region_codes)
        or set(profile.transport_cards).intersection(rules.transport_cards)
        or set(profile.transport_modes).intersection(rules.transport_modes)
    )


def active_owners(db, user_id=None):
    """Bound reads, stable lock order. All batches still share one transaction."""
    last = None
    while True:
        statement = select(User.id).where(User.is_active.is_(True)).order_by(User.id).limit(100)
        if user_id is not None:
            statement = statement.where(User.id == user_id)
        if last is not None:
            statement = statement.where(User.id > last)
        owners = db.scalars(statement).all()
        if not owners:
            break
        yield from owners
        last = owners[-1]


def totals():
    return dict(processed=0, created=0, updated=0, archived=0, notifications=0)


def apply_publication(db, policy_id, before, *, reference_date):
    started = perf_counter()
    after = context_at(db, policy_id, reference_date)
    counts = totals()
    # Future versions must not even backfill current To-Dos as a publication side effect.
    if after is None or (before and before.version_id == after.version_id):
        return {**counts, "duration_ms": round((perf_counter() - started) * 1000, 2)}
    for owner in active_owners(db):
        try:
            todos.lock_todo_owner(db, owner)
        except AppError as exc:
            if exc.code == "USER_NOT_FOUND":
                continue  # A user deactivated before we obtained their lock.
            raise
        profile = get_personalization_context(db, owner, reference_date=reference_date)
        previous, current = assessment(before, profile), assessment(after, profile)
        result = todos.synchronize(
            db, owner, reference_date=reference_date, policy_ids=[policy_id], profile=profile
        )
        counts["processed"] += 1
        for key in ("created", "updated", "archived"):
            counts[key] += getattr(result, key)
        counts["notifications"] += notifications.generate_todo_events(
            db, owner, today=reference_date, policy_ids=[policy_id]
        )
        relevant = (
            explicitly_related(after, profile)
            if current == "unknown"
            else "eligible" in (previous, current)
        )
        if relevant:
            counts["notifications"] += notifications.generate_policy_event(
                db, owner, after, before_state=previous, after_state=current, counts=result
            )
    return {**counts, "duration_ms": round((perf_counter() - started) * 1000, 2)}


def reconcile(db, *, policy_id=None, user_id=None, reference_date=None):
    """Explicit recovery/time-boundary hook. Never creates historical policy events."""
    today = reference_date or today_kst()
    if policy_id is not None:
        policy = db.get(Policy, policy_id)
        if policy is None or policy.is_example:
            raise AppError(404, "POLICY_NOT_FOUND", "정책을 찾을 수 없습니다.")
    if user_id is not None:
        if not db.scalar(select(User.id).where(User.id == user_id, User.is_active.is_(True))):
            raise AppError(404, "USER_NOT_FOUND", "사용자를 찾을 수 없습니다.")
    scope = [policy_id] if policy_id is not None else None
    counts = totals()
    started = perf_counter()
    for owner in active_owners(db, user_id):
        try:
            result = todos.synchronize(db, owner, reference_date=today, policy_ids=scope)
        except AppError as exc:
            if exc.code == "USER_NOT_FOUND":
                continue
            raise
        counts["processed"] += 1
        for key in ("created", "updated", "archived"):
            counts[key] += getattr(result, key)
        counts["notifications"] += notifications.generate_todo_events(
            db, owner, today=today, policy_ids=scope
        )
    return {**counts, "duration_ms": round((perf_counter() - started) * 1000, 2)}
