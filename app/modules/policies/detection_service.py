"""Gov24 source identity and review-only change detection; never publishes policies."""

import re
import unicodedata
from copy import deepcopy
from datetime import date

from sqlalchemy import select

from app.modules.policies.candidate_service import CandidateInput, digest, import_candidates
from app.modules.policies.collector import SOURCE_URL
from app.modules.policies.models import (
    Policy,
    PolicyCandidate,
    PolicyCollectionState,
    PolicySource,
    PolicyVersion,
)
from app.modules.policies.service import PolicyImportError, today_kst

NORMALIZATION_VERSION = 1
# An allowlist of non-business metadata. Unknown fields remain significant.
METADATA = {
    "수집일",
    "수집일시",
    "검수일",
    "검수일시",
    "수정일",
    "수정일시",
    "등록일시",
    "조회수",
    "collected_on",
    "collected_at",
    "reviewed_on",
    "reviewed_at",
    "updated_at",
    "created_at",
}


def normalize(value):
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items() if k not in METADATA}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if isinstance(value, str):
        return " ".join(unicodedata.normalize("NFC", value).split())
    return value


def business_payload(payload):
    value = {key: normalize(payload[key]) for key in ("listing", "detail", "support_conditions")}
    # Support-condition row ordering has no business meaning; preserve other arrays.
    value["support_conditions"].sort(key=digest)
    return value


def prepare_collection(collection):
    """Validate the entire file before any database writes; discard generated drafts."""
    if (
        collection.get("collection_schema_version") != 1
        or collection.get("review_required") is not True
        or collection.get("source_url") != SOURCE_URL
    ):
        raise PolicyImportError("POLICY_COLLECTION_SOURCE_INVALID")
    try:
        collected_on = date.fromisoformat(collection["collected_on"])
        if collected_on.isoformat() != collection["collected_on"] or collected_on > today_kst():
            raise ValueError
        rows = collection["candidates"]
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError
        prepared, seen = [], set()
        for row in rows:
            external_id = row["external_id"]
            if not isinstance(external_id, str) or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,64}", external_id
            ):
                raise ValueError
            if external_id in seen:
                raise PolicyImportError("POLICY_COLLECTION_DUPLICATE_ID")
            seen.add(external_id)
            payload = {
                key: deepcopy(row[key]) for key in ("listing", "detail", "support_conditions")
            }
            if (
                not isinstance(payload["listing"], dict)
                or not isinstance(payload["detail"], dict)
                or not isinstance(payload["support_conditions"], list)
                or payload["listing"].get("서비스ID") != external_id
                or payload["detail"].get("서비스ID") != external_id
                or any(
                    not isinstance(c, dict) or c.get("서비스ID") != external_id
                    for c in payload["support_conditions"]
                )
            ):
                raise ValueError
            title = payload["detail"].get("서비스명")
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
                raise ValueError
            prepared.append((external_id, collected_on, payload))
        return sorted(prepared, key=lambda row: row[0])
    except PolicyImportError:
        raise
    except (KeyError, ValueError, TypeError):
        raise PolicyImportError("POLICY_COLLECTION_INVALID") from None


def published_policy(db, external_id):
    ids = list(
        db.scalars(
            select(PolicySource.version_id).where(
                PolicySource.url == SOURCE_URL, PolicySource.external_id == external_id
            )
        )
    )
    policies = list(
        db.scalars(
            select(Policy)
            .join(PolicyVersion)
            .where(PolicyVersion.id.in_(ids), Policy.is_example.is_(False))
            .distinct()
        )
    )
    if len(policies) > 1:
        raise PolicyImportError("POLICY_COLLECTION_IDENTITY_CONFLICT")
    return policies[0] if policies else None


def lock_state(db, external_id):
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif db.bind.dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise PolicyImportError("POLICY_COLLECTION_DATABASE_UNSUPPORTED")
    db.execute(
        insert(PolicyCollectionState)
        .values(source_url=SOURCE_URL, external_id=external_id, revision=0)
        .on_conflict_do_nothing(index_elements=["source_url", "external_id"])
    )
    return db.scalar(
        select(PolicyCollectionState)
        .where(
            PolicyCollectionState.source_url == SOURCE_URL,
            PolicyCollectionState.external_id == external_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def seed_legacy(db, state):
    """Link existing held snapshots without modifying their hashes, status or reason."""
    row = db.scalar(
        select(PolicyCandidate)
        .where(
            PolicyCandidate.source_url == SOURCE_URL,
            PolicyCandidate.external_id == state.external_id,
        )
        .order_by(
            PolicyCandidate.collected_on.desc(),
            PolicyCandidate.created_at.desc(),
            PolicyCandidate.id.desc(),
        )
    )
    if row:
        payload = {key: row.payload[key] for key in ("listing", "detail", "support_conditions")}
        # Reuse the same structural checks as fresh files.
        prepare_collection(
            {
                "collection_schema_version": 1,
                "review_required": True,
                "source_url": SOURCE_URL,
                "collected_on": row.collected_on.isoformat(),
                "candidates": [{"external_id": state.external_id, **payload}],
            }
        )
        state.payload = deepcopy(payload)
        state.content_hash = digest(business_payload(payload))
        state.last_collected_on = row.collected_on
        state.candidate_id = row.id
        state.revision = 1


def detect_changes(db, collection, *, baseline=False):
    """Caller commits the whole batch. Baseline mode never creates review candidates."""
    rows = prepare_collection(collection)
    result = {
        "contract_version": 1,
        "normalization_version": NORMALIZATION_VERSION,
        "source_system": "gov24",
        "source_url": SOURCE_URL,
        "review_required": True,
        "mode": "baseline" if baseline else "detect",
        "counts": {"new": 0, "changed": 0, "unchanged": 0},
        "items": [],
    }
    for external_id, collected_on, payload in rows:
        state = lock_state(db, external_id)
        policy = published_policy(db, external_id)
        if state.policy_id is not None and (policy is None or state.policy_id != policy.id):
            raise PolicyImportError("POLICY_COLLECTION_IDENTITY_CONFLICT")
        if policy:
            state.policy_id = policy.id
        if state.revision == 0:
            seed_legacy(db, state)
        if baseline and state.revision:
            # A baseline may be repeated but must never rewind an established cursor.
            if state.content_hash != digest(business_payload(payload)):
                raise PolicyImportError("POLICY_COLLECTION_BASELINE_CONFLICT")
        if not baseline and state.revision == 0 and policy:
            # Published summaries cannot reconstruct the original source. Never guess equality.
            raise PolicyImportError("POLICY_COLLECTION_BASELINE_REQUIRED")
        if state.last_collected_on and collected_on < state.last_collected_on:
            raise PolicyImportError("POLICY_COLLECTION_STALE_INPUT")
        before = deepcopy(state.payload)
        before_hash = state.content_hash
        previous_collected_on = state.last_collected_on
        content = business_payload(payload)
        before_content = business_payload(before) if before is not None else None
        after_hash = digest(content)
        status = (
            "unchanged" if baseline or before_hash == after_hash else "changed" if before else "new"
        )
        changed_fields = (
            []
            if status == "unchanged"
            else [
                key
                for key in content
                if before_content is None or before_content[key] != content[key]
            ]
        )
        packet = {
            "external_id": external_id,
            "policy_id": str(policy.id) if policy else None,
            "policy_key": policy.policy_key if policy else None,
            "status": status,
            "comparison_kind": "baseline" if baseline else "source_comparison",
            "collected_on": collected_on.isoformat(),
            "before_hash": before_hash,
            "after_hash": after_hash,
            "before_raw_hash": digest(before) if before is not None else None,
            "after_raw_hash": digest(payload),
            "metadata_only": not baseline
            and status == "unchanged"
            and (before != payload or previous_collected_on != collected_on),
            "before": before,
            "after": deepcopy(payload),
            "changed_fields": changed_fields,
        }
        if status != "unchanged":
            state.revision += 1
            candidate = CandidateInput(
                source_url=SOURCE_URL,
                external_id=external_id,
                title=payload["detail"]["서비스명"],
                collected_on=collected_on,
                assessed_on=today_kst(),
                review_reason="수집 원본 신규·변경 검수 필요",
                payload={
                    **deepcopy(payload),
                    "change_detection": {
                        "contract_version": 1,
                        "normalization_version": NORMALIZATION_VERSION,
                        "revision": state.revision,
                        **packet,
                    },
                },
            )
            import_candidates(db, [candidate])
            state.candidate_id = db.scalar(
                select(PolicyCandidate.id).where(
                    PolicyCandidate.source_url == SOURCE_URL,
                    PolicyCandidate.external_id == external_id,
                    PolicyCandidate.content_hash == digest(candidate.model_dump(mode="json")),
                )
            )
        elif state.revision == 0:
            state.revision = 1
        state.content_hash = after_hash
        state.payload = deepcopy(payload)
        state.last_collected_on = collected_on
        packet.update(
            revision=state.revision,
            candidate_id=str(state.candidate_id) if state.candidate_id else None,
        )
        result["counts"][status] += 1
        result["items"].append(packet)
    db.flush()
    return result
