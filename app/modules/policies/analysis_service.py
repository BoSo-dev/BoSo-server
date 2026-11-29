"""Claim, call outside a transaction, independently validate, then persist AI attempts."""

import json
import re
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from importlib.metadata import distribution
from uuid import UUID

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.chat.config import ChatSettings
from app.modules.policies.analysis_validation import (
    HASHES,
    TRANSIENT,
    validate_output,
    validate_packet,
)
from app.modules.policies.candidate_service import digest
from app.modules.policies.detection_service import published_policy
from app.modules.policies.models import (
    PolicyAnalysisRun,
    PolicyCandidate,
    PolicyCollectionState,
    PolicyVersion,
)
from app.modules.policies.service import PolicyImportError


class PolicyAnalysisSettings(ChatSettings):
    # Keep the existing chatbot's limits and configuration unchanged.
    policy_analysis_timeout_seconds: int = Field(default=30, ge=1, le=30)
    policy_analysis_max_output_tokens: int = Field(default=4096, ge=128, le=8192)


def installed_ai_commit():
    try:
        data = json.loads(distribution("boso-ai").read_text("direct_url.json"))
        commit = data["vcs_info"]["commit_id"]
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError
        return commit
    except (TypeError, KeyError, ValueError):
        raise PolicyImportError("POLICY_AI_PACKAGE_UNPINNED") from None


def candidate_packet(candidate):
    change = deepcopy(candidate.payload.get("change_detection"))
    if not change or change.get("status") not in {"new", "changed"}:
        raise PolicyImportError("POLICY_ANALYSIS_CHANGE_REQUIRED")
    change["candidate_id"] = str(candidate.id)
    counts = {"new": 0, "changed": 0, "unchanged": 0}
    counts[change["status"]] = 1
    packet = {
        "contract_version": 1,
        "normalization_version": 1,
        "source_system": "gov24",
        "source_url": candidate.source_url,
        "review_required": True,
        "mode": "detect",
        "counts": counts,
        "items": [change],
    }
    validate_packet(packet, candidate.id)
    return packet


def current_candidate(db, candidate_id):
    # All analysis/approval paths lock candidate before state; network IO never uses this session.
    candidate = db.scalar(
        select(PolicyCandidate).where(PolicyCandidate.id == candidate_id).with_for_update()
    )
    if candidate is None:
        raise PolicyImportError("POLICY_CANDIDATE_NOT_FOUND")
    state = db.scalar(
        select(PolicyCollectionState)
        .where(
            PolicyCollectionState.source_url == candidate.source_url,
            PolicyCollectionState.external_id == candidate.external_id,
        )
        .with_for_update()
    )
    change = candidate.payload.get("change_detection", {})
    if (
        state is None
        or state.candidate_id != candidate.id
        or state.revision != change.get("revision")
        or state.content_hash != change.get("after_hash")
    ):
        raise PolicyImportError("POLICY_CANDIDATE_STALE")
    return candidate, state


def latest_version(db, policy):
    return (
        db.scalar(
            select(PolicyVersion)
            .where(PolicyVersion.policy_id == policy.id)
            .order_by(PolicyVersion.version.desc())
            .limit(1)
        )
        if policy
        else None
    )


def run_summary(row, *, cached=False):
    return {
        "analysis_id": str(row.id),
        "candidate_id": str(row.candidate_id),
        "status": row.status,
        "attempt": row.attempt,
        "cached": cached,
        "retryable": row.retryable,
        "failure_code": row.failure_code,
        "result": deepcopy(row.result),
    }


def _generate(settings, packet, candidate_id, prompt_version):
    from boso_ai.backend import analyze_collected_policy
    from boso_ai.llm_client import GeminiClient, LLMSettings

    client = GeminiClient(
        LLMSettings(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_model,
            timeout_seconds=settings.policy_analysis_timeout_seconds,
            total_timeout_seconds=settings.policy_analysis_timeout_seconds,
            max_attempts=1,
            max_output_tokens=settings.policy_analysis_max_output_tokens,
        )
    )
    return analyze_collected_policy(
        client=client, packet=packet, candidate_id=str(candidate_id), prompt_version=prompt_version
    ).model_dump(mode="json")


def analyze_candidate(
    engine,
    candidate_id,
    *,
    settings=None,
    prompt_version="collected-policy-v1",
    retry=False,
    generate=None,
):
    """A success is reused. Explicit retry only for transient failures, at most 3 attempts."""
    settings = settings or PolicyAnalysisSettings()
    if not settings.gemini_api_key or not settings.gemini_model:
        raise PolicyImportError("POLICY_AI_NOT_CONFIGURED")
    if not isinstance(prompt_version, str) or not 1 <= len(prompt_version.strip()) <= 100:
        raise PolicyImportError("POLICY_AI_PROMPT_INVALID")
    candidate_id = UUID(str(candidate_id))
    config = {
        "model": settings.gemini_model,
        "prompt_version": prompt_version,
        "ai_commit": installed_ai_commit(),
        "contract_version": 1,
        "normalization_version": 1,
        "max_output_tokens": settings.policy_analysis_max_output_tokens,
        "timeout_seconds": settings.policy_analysis_timeout_seconds,
    }
    now = datetime.now(UTC)
    with Session(engine) as db, db.begin():
        candidate, _ = current_candidate(db, candidate_id)
        packet = candidate_packet(candidate)
        item = packet["items"][0]
        policy = published_policy(db, candidate.external_id)
        base = latest_version(db, policy)
        # A changed publication base requires a fresh analysis/review context.
        config["base_version_id"] = str(base.id) if base else None
        key = digest({"candidate_id": str(candidate_id), **config, **{k: item[k] for k in HASHES}})
        previous = db.scalar(
            select(PolicyAnalysisRun)
            .where(PolicyAnalysisRun.analysis_key == key)
            .order_by(PolicyAnalysisRun.attempt.desc())
            .limit(1)
        )
        if previous:
            if previous.status == "success":
                return run_summary(previous, cached=True)
            if previous.status == "running":
                expiry = (
                    previous.lease_until.replace(tzinfo=UTC)
                    if previous.lease_until.tzinfo is None
                    else previous.lease_until
                )
                if expiry > now:
                    return run_summary(previous, cached=True)
                # Do not automatically issue another paid request after an ambiguous crash.
                previous.status, previous.retryable = "failed", False
                previous.failure_code, previous.finished_at = "POLICY_AI_LEASE_EXPIRED", now
                return run_summary(previous, cached=True)
            if not retry:
                return run_summary(previous, cached=True)
            if not previous.retryable or previous.attempt >= 3:
                raise PolicyImportError("POLICY_AI_RETRY_FORBIDDEN")
            finished = previous.finished_at
            finished = finished.replace(tzinfo=UTC) if finished.tzinfo is None else finished
            if now < finished + timedelta(seconds=2 if previous.attempt == 1 else 8):
                raise PolicyImportError("POLICY_AI_RETRY_BACKOFF")
        row = PolicyAnalysisRun(
            candidate_id=candidate.id,
            analysis_key=key,
            attempt=previous.attempt + 1 if previous else 1,
            status="running",
            packet=packet,
            configuration=config,
            base_version_id=base.id if base else None,
            lease_until=now + timedelta(minutes=5),
        )
        db.add(row)
        db.flush()
        run_id = row.id
    # No database session or row lock survives across the external call.
    output, failure, retryable = None, None, False
    try:
        output = (generate or _generate)(settings, deepcopy(packet), candidate_id, prompt_version)
        validate_output(output, packet, config)
        status = output["status"]
        errors = [
            e
            for e in [output["error"], output["summary"]["error"], output["extraction"]["error"]]
            if e
        ]
        failure = errors[0]["code"] if errors else None
        retryable = bool(errors) and all(e["code"] in TRANSIENT and e["retryable"] for e in errors)
    except PolicyImportError as exc:
        status, output, failure = "failed", None, str(exc)
    except Exception:
        status, output, failure = "failed", None, "POLICY_AI_EXECUTION_FAILED"
    with Session(engine) as db, db.begin():
        row = db.scalar(
            select(PolicyAnalysisRun).where(PolicyAnalysisRun.id == run_id).with_for_update()
        )
        if row.status != "running" or datetime.now(UTC) > (
            row.lease_until.replace(tzinfo=UTC)
            if row.lease_until.tzinfo is None
            else row.lease_until
        ):
            raise PolicyImportError("POLICY_AI_CLAIM_LOST")
        row.status, row.result, row.failure_code, row.retryable = status, output, failure, retryable
        row.finished_at = datetime.now(UTC)
        db.flush()
        return run_summary(row)


def analyze_detection(engine, detection, **kwargs):
    """Use detection status, never re-analyze an unchanged observation."""
    results = []
    for item in detection["items"]:
        if detection.get("mode") == "detect" and item["status"] in {"new", "changed"}:
            results.append(analyze_candidate(engine, item["candidate_id"], **kwargs))
    return results
