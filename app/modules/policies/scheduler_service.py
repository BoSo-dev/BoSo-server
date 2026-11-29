"""Single-flight orchestration. External calls never hold business row locks."""

import re
from contextlib import contextmanager
from datetime import UTC, datetime
from time import sleep
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import exists, select, text, update
from sqlalchemy.orm import Session

from app.modules.policies import analysis_service, impact_service
from app.modules.policies.collector import CollectionError, Gov24Client, collect
from app.modules.policies.detection_service import detect_changes
from app.modules.policies.models import PolicyAnalysisRun, PolicyCandidate, PolicyCollectionState
from app.modules.policies.scheduler_models import PolicyAutomationRun
from app.modules.policies.scheduler_settings import SchedulerSettings
from app.modules.policies.service import PolicyImportError

KST = ZoneInfo("Asia/Seoul")
LOCK_ID = 426050017


def error_code(exc):
    # Never persist exception repr, response bodies, credentials, or DB parameters.
    value = str(exc) if isinstance(exc, (CollectionError, PolicyImportError)) else ""
    return (
        value
        if re.fullmatch(r"(?:PUBLIC_DATA|POLICY)_[A-Z_]{1,70}", value)
        else "POLICY_AUTOMATION_FAILED"
    )


@contextmanager
def single_flight(engine):
    """Dedicated physical session. Requires Direct/Session PostgreSQL, not transaction pooling."""
    if engine.dialect.name != "postgresql":
        raise PolicyImportError("POLICY_AUTOMATION_POSTGRES_REQUIRED")
    if engine.url.port == 6543:
        raise PolicyImportError("POLICY_AUTOMATION_SESSION_REQUIRED")
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        acquired = connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_ID})
        try:
            yield connection if acquired else None
        finally:
            if acquired:
                # Invalidate on unlock failure so a pooled session cannot retain the lock.
                try:
                    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_ID})
                except Exception:
                    connection.invalidate()


def guard(connection):
    # Never reconnect a lost lock session and continue under an unowned claim.
    if connection.invalidated or connection.closed:
        raise PolicyImportError("POLICY_AUTOMATION_LOCK_LOST")
    connection.execute(text("SELECT 1"))


def summary(row):
    return {
        "run_id": str(row.id),
        "kind": row.kind,
        "trigger": row.trigger,
        "slot": row.slot,
        "status": row.status,
        "started_at": row.started_at.isoformat(),
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "result": row.result,
    }


def history(engine, *, run_id=None, limit=20):
    with Session(engine) as db:
        query = (
            select(PolicyAutomationRun).order_by(PolicyAutomationRun.started_at.desc()).limit(limit)
        )
        if run_id:
            query = query.where(PolicyAutomationRun.id == UUID(str(run_id)))
        return [summary(row) for row in db.scalars(query)]


def pending_candidates(engine):
    """Recover a crash after detection commit without re-analyzing identical observations.

    Attempts (including failures/ambiguous running claims) are left to the existing
    explicit retry CLI. Only still-current, never-attempted review candidates qualify.
    """
    with Session(engine) as db:
        rows = db.scalars(
            select(PolicyCandidate)
            .join(PolicyCollectionState, PolicyCollectionState.candidate_id == PolicyCandidate.id)
            .where(~exists().where(PolicyAnalysisRun.candidate_id == PolicyCandidate.id))
            .order_by(PolicyCandidate.id)
        )
        return [
            str(row.id)
            for row in rows
            if row.payload.get("change_detection", {}).get("status") in {"new", "changed"}
        ]


def run_once(
    engine,
    *,
    settings=None,
    trigger="manual",
    kind="collection",
    slot=None,
    now=None,
    client=None,
    analysis_settings=None,
    generate=None,
    wait=sleep,
):
    settings = settings or SchedulerSettings()
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("An aware clock is required")
    if kind not in {"collection", "reconcile"} or trigger not in {"manual", "scheduled"}:
        raise ValueError("Invalid run type")
    if (trigger == "scheduled") != (slot is not None):
        raise ValueError("Only scheduled runs require a slot")
    with single_flight(engine) as lock:
        if lock is None:
            return {"status": "busy"}
        with Session(engine) as db, db.begin():
            # The global lock proves no previous orchestrator still owns these runs.
            db.execute(
                update(PolicyAutomationRun)
                .where(PolicyAutomationRun.status == "running")
                .values(
                    status="interrupted",
                    finished_at=datetime.now(UTC),
                )
            )
            if slot and db.scalar(
                select(PolicyAutomationRun.id).where(PolicyAutomationRun.slot == slot)
            ):
                return {"status": "already_run", "slot": slot}
            row = PolicyAutomationRun(
                kind=kind, trigger=trigger, slot=slot, status="running", result={}
            )
            db.add(row)
            db.flush()
            run_id = row.id
        result = {
            "reference_date": now.astimezone(KST).date().isoformat(),
            "configuration": {
                "timezone": "Asia/Seoul",
                "collection_time": settings.policy_scheduler_time.isoformat(),
                "keywords": settings.policy_collection_keywords,
                "max_pages": settings.policy_collection_max_pages,
                "max_policies": settings.policy_collection_max_policies,
                "max_attempts": settings.policy_collection_max_attempts,
            },
            "errors": [],
            "analyses": [],
        }

        def save(db=None, *, status=None):
            def assign(session):
                row = session.get(PolicyAutomationRun, run_id)
                row.result = dict(result)
                if status:
                    row.status, row.finished_at = status, datetime.now(UTC)

            if db is not None:
                assign(db)
            else:
                guard(lock)
                with Session(engine) as session, session.begin():
                    assign(session)

        # Independent transaction: collection/AI failure must not delay date processing.
        try:
            guard(lock)
            with Session(engine) as db, db.begin():
                result["impact"] = impact_service.reconcile(
                    db, reference_date=now.astimezone(KST).date()
                )
                save(db)
        except Exception as exc:
            result.pop("impact", None)
            result["errors"].append({"stage": "reconcile", "code": error_code(exc)})
            save()
        if kind == "collection":
            try:
                if client is None:
                    if not settings.public_data_api_key:
                        raise CollectionError("PUBLIC_DATA_KEY_MISSING")
                    client = Gov24Client(
                        settings.public_data_api_key.get_secret_value(),
                        max_attempts=settings.policy_collection_max_attempts,
                        wait=wait,
                    )
                collection = collect(
                    client,
                    settings.policy_collection_keywords,
                    settings.policy_collection_max_pages,
                    settings.policy_collection_max_policies,
                )
                guard(lock)
                with Session(engine) as db, db.begin():
                    detected = detect_changes(db, collection)
                    result["detection"] = {
                        "counts": detected["counts"],
                        "items": [
                            {
                                k: item[k]
                                for k in ("external_id", "status", "candidate_id", "revision")
                            }
                            for item in detected["items"]
                        ],
                    }
                    save(db)  # cursor, candidates, and detection history commit together
            except Exception as exc:
                result.pop("detection", None)
                result["errors"].append({"stage": "collection", "code": error_code(exc)})
            result["api"] = {
                "requests": getattr(client, "requests", 0),
                "retries": getattr(client, "retries", 0),
            }
            save()
            for candidate_id in pending_candidates(engine):
                try:
                    guard(lock)
                    outcome = analysis_service.analyze_candidate(
                        engine, candidate_id, settings=analysis_settings, generate=generate
                    )
                    # Reuse the existing bounded transient retry contract (2s, 8s).
                    while (
                        outcome["retryable"]
                        and outcome["attempt"] < 3
                        and outcome["status"] != "running"
                    ):
                        wait(2 if outcome["attempt"] == 1 else 8)
                        guard(lock)
                        outcome = analysis_service.analyze_candidate(
                            engine,
                            candidate_id,
                            settings=analysis_settings,
                            generate=generate,
                            retry=True,
                        )
                    result["analyses"].append(
                        {
                            k: outcome[k]
                            for k in (
                                "analysis_id",
                                "candidate_id",
                                "status",
                                "attempt",
                                "cached",
                                "failure_code",
                            )
                        }
                    )
                    if outcome["status"] != "success":
                        result["errors"].append(
                            {
                                "stage": "analysis",
                                "code": outcome["failure_code"] or "POLICY_AI_INCOMPLETE",
                                "candidate_id": candidate_id,
                            }
                        )
                except Exception as exc:
                    result["errors"].append(
                        {"stage": "analysis", "code": error_code(exc), "candidate_id": candidate_id}
                    )
                save()
        status = (
            "success"
            if not result["errors"]
            else "partial"
            if "impact" in result or "detection" in result
            else "failed"
        )
        save(status=status)
        return history(engine, run_id=run_id)[0]


def tick(engine, *, settings=None, now=None, **kwargs):
    settings = settings or SchedulerSettings()
    if not settings.policy_scheduler_enabled:
        return []
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("An aware clock is required")
    local = now.astimezone(KST)
    kinds = ["reconcile"]
    if local.time() >= settings.policy_scheduler_time:
        kinds.append("collection")
    return [
        run_once(
            engine,
            settings=settings,
            now=now,
            trigger="scheduled",
            kind=kind,
            slot=f"{kind}:{local.date().isoformat()}",
            **kwargs,
        )
        for kind in kinds
    ]
