"""Explicit review approval followed by a separate, idempotent publication transaction."""

from copy import deepcopy
from uuid import UUID

from pydantic import Field, StrictBool, model_validator
from sqlalchemy import select

from app.modules.policies import repository
from app.modules.policies.analysis_service import current_candidate, latest_version
from app.modules.policies.analysis_validation import validate_output, validate_packet
from app.modules.policies.candidate_service import digest
from app.modules.policies.collector import SOURCE_URL
from app.modules.policies.detection_service import normalize, published_policy
from app.modules.policies.models import Policy, PolicyAnalysisRun, PolicyReview
from app.modules.policies.schemas import PolicyImportFile, PolicyVersionInput, StrictModel
from app.modules.policies.service import (
    PolicyImportError,
    content_hash,
    import_policies,
    snapshot,
    validate_reviews,
)


class ReviewApprovalInput(StrictModel):
    schema_version: int = Field(strict=True, ge=1, le=1)
    analysis_id: UUID
    policy: PolicyVersionInput
    action_sources: dict[str, str]
    checks: dict[str, StrictBool]
    reviewer_notes: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def explicit_checks(self):
        expected = {"official_sources", "conditions", "benefits", "periods", "actions"}
        if set(self.checks) != expected or any(value is not True for value in self.checks.values()):
            raise ValueError("All review checks must be affirmed")
        if self.policy.is_example:
            raise ValueError("Only reviewed real-policy payloads use this workflow")
        return self


def load_analysis(db, analysis_id):
    row = db.get(PolicyAnalysisRun, analysis_id)
    if row is None or row.status != "success" or row.result is None:
        raise PolicyImportError("POLICY_ANALYSIS_NOT_SUCCESSFUL")
    validate_packet(row.packet, row.candidate_id)
    validate_output(row.result, row.packet, row.configuration)
    return row


def check_current(db, run):
    candidate, state = current_candidate(db, run.candidate_id)
    item = run.packet["items"][0]
    if (
        candidate.source_url != SOURCE_URL
        or candidate.external_id != item["external_id"]
        or state.content_hash != item["after_hash"]
    ):
        raise PolicyImportError("POLICY_REVIEW_INPUT_CHANGED")
    policy = published_policy(db, candidate.external_id)
    if policy:
        policy = db.scalar(
            select(Policy).where(Policy.id == policy.id).with_for_update(key_share=True)
        )
    latest = latest_version(db, policy)
    if (latest.id if latest else None) != run.base_version_id:
        raise PolicyImportError("POLICY_REVIEW_BASE_CHANGED")
    return candidate, state, policy, latest


def validate_review(run, approval, candidate, policy, latest):
    item = approval.policy
    validate_reviews(PolicyImportFile(schema_version=1, policies=[item]))
    if item.version != (latest.version + 1 if latest else 1):
        raise PolicyImportError("POLICY_VERSION_SEQUENCE")
    if policy and item.policy_key != policy.policy_key:
        raise PolicyImportError("POLICY_REVIEW_IDENTITY_CHANGED")
    if not any(
        source.kind == "public_api"
        and source.url == SOURCE_URL
        and source.external_id == candidate.external_id
        for source in item.sources
    ):
        raise PolicyImportError("POLICY_REVIEW_SOURCE_MISSING")
    proposed = {a["action_key"]: a for a in run.result["extraction"]["data"]["actions"]}
    if set(approval.action_sources) != {a.action_key for a in item.actions} or len(
        set(approval.action_sources.values())
    ) != len(approval.action_sources):
        raise PolicyImportError("POLICY_REVIEW_ACTION_MAPPING_INVALID")
    for key in approval.action_sources.values():
        if key not in proposed or proposed[key]["kind"] != "application":
            raise PolicyImportError("POLICY_CONFIRMATION_NOT_PUBLISHABLE")


def approve_review(db, approval):
    """Caller commits. Approval never publishes or alters any existing source candidate."""
    payload = approval.model_dump(mode="json")
    approved_hash = digest(payload)
    run = load_analysis(db, approval.analysis_id)
    existing = db.scalar(
        select(PolicyReview).where(
            PolicyReview.analysis_id == run.id, PolicyReview.approval_hash == approved_hash
        )
    )
    if existing:
        return {"approval_id": str(existing.id), "status": existing.status, "created": False}
    candidate, _, policy, latest = check_current(db, run)
    # Recheck after candidate lock: concurrent identical approvals must converge.
    existing = db.scalar(
        select(PolicyReview).where(
            PolicyReview.analysis_id == run.id, PolicyReview.approval_hash == approved_hash
        )
    )
    if existing:
        return {"approval_id": str(existing.id), "status": existing.status, "created": False}
    if not policy and db.scalar(
        select(Policy.id).where(Policy.policy_key == approval.policy.policy_key)
    ):
        raise PolicyImportError("POLICY_REVIEW_KEY_CONFLICT")
    validate_review(run, approval, candidate, policy, latest)
    row = PolicyReview(
        analysis_id=run.id, approval_hash=approved_hash, payload=payload, status="approved"
    )
    db.add(row)
    db.flush()
    return {"approval_id": str(row.id), "status": row.status, "created": True}


def publication_hash(item):
    """Ignore review metadata and generated summaries; preserve substantive public facts."""
    data = item.model_dump(mode="json")
    for key in ("version", "reviewed_on", "reviewed_by", "change_summary", "summary"):
        data.pop(key)
    for source in data["sources"]:
        for key in ("checked_on", "usage_note", "reuse_confirmed"):
            source.pop(key)
    return digest(normalize(data))


def publish_review(db, approval_id, batch):
    """Publish exactly the explicitly approved payload using the existing import service."""
    review = db.scalar(select(PolicyReview).where(PolicyReview.id == approval_id).with_for_update())
    if review is None:
        raise PolicyImportError("POLICY_APPROVAL_REQUIRED")
    approval = ReviewApprovalInput.model_validate(deepcopy(review.payload))
    if digest(approval.model_dump(mode="json")) != review.approval_hash:
        raise PolicyImportError("POLICY_APPROVAL_TAMPERED")
    if len(batch.policies) != 1 or content_hash(batch.policies[0]) != content_hash(approval.policy):
        raise PolicyImportError("POLICY_APPROVAL_PAYLOAD_MISMATCH")
    if review.status in {"published", "unchanged"}:
        return {
            "created": 0,
            "unchanged": 1,
            "approval_id": str(review.id),
            "version_id": str(review.published_version_id),
        }
    run = load_analysis(db, review.analysis_id)
    candidate, state, policy, latest = check_current(db, run)
    validate_review(run, approval, candidate, policy, latest)
    item = approval.policy
    if latest:
        previous = snapshot(db, latest, latest.effective_from)
        old = PolicyVersionInput.model_validate(
            previous.model_dump(exclude={"policy_id", "version_id", "reference_date", "state"})
            | {"actions": [a.model_dump(exclude={"id"}) for a in previous.actions]}
        )
        if publication_hash(old) == publication_hash(item):
            review.status, review.published_version_id = "unchanged", latest.id
            db.flush()
            return {
                "created": 0,
                "unchanged": 1,
                "approval_id": str(review.id),
                "version_id": str(latest.id),
            }
    if not policy:
        if db.scalar(select(Policy.id).where(Policy.policy_key == item.policy_key)):
            raise PolicyImportError("POLICY_REVIEW_KEY_CONFLICT")
        policy = repository.lock_policy(db, item.policy_key, False)
    from app.modules.policies.impact_service import apply_publication, context_at
    from app.modules.policies.service import today_kst

    reference_date = today_kst()
    before = context_at(db, policy.id, reference_date)
    counts = import_policies(db, batch)
    latest = latest_version(db, policy)
    state.policy_id = policy.id
    review.status, review.published_version_id = "published", latest.id
    db.flush()
    impact = apply_publication(db, policy.id, before, reference_date=reference_date)
    return {**counts, "approval_id": str(review.id), "version_id": str(latest.id), "impact": impact}
