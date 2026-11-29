"""Private source preservation, separate from reviewed policy publication."""

import hashlib
import json
from typing import Literal

from pydantic import Field, model_validator

from app.modules.policies.collector import SOURCE_URL
from app.modules.policies.models import PolicyCandidate
from app.modules.policies.schemas import IsoDate, StrictModel
from app.modules.policies.service import PolicyImportError, today_kst


class CandidateInput(StrictModel):
    source_url: Literal[SOURCE_URL]
    external_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    title: str = Field(min_length=1, max_length=200)
    collected_on: IsoDate
    assessed_on: IsoDate
    review_status: Literal["pending"] = "pending"
    review_reason: str = Field(min_length=1, max_length=10000)
    payload: dict

    @model_validator(mode="after")
    def valid_dates(self):
        if not self.collected_on <= self.assessed_on <= today_kst():
            raise ValueError("Invalid candidate dates")
        return self


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def prepare_candidates(collection, report):
    """Only explicitly held records whose source fingerprint matches the review."""
    if (
        collection.get("collection_schema_version") != 1
        or collection.get("review_required") is not True
        or collection.get("source_url") != SOURCE_URL
    ):
        raise PolicyImportError("POLICY_CANDIDATE_SOURCE_INVALID")
    candidates = {}
    for row in collection["candidates"]:
        external_id = row["external_id"]
        if external_id in candidates:
            raise PolicyImportError("POLICY_CANDIDATE_DUPLICATE_ID")
        candidates[external_id] = row
    seen = set()
    result = []
    for decision in report["decisions"]:
        external_id = decision["external_id"]
        if external_id in seen:
            raise PolicyImportError("POLICY_CANDIDATE_DUPLICATE_ID")
        seen.add(external_id)
        if decision["decision"] not in {"held", "approved", "existing_preserved"}:
            raise PolicyImportError("POLICY_CANDIDATE_DECISION_INVALID")
        if decision["decision"] != "held":
            continue
        row = candidates[external_id]
        detail = row["detail"]
        if (
            digest(detail) != decision["detail_sha256"]
            or detail.get("서비스ID") != external_id
            or row["listing"].get("서비스ID") != external_id
            or not isinstance(row["support_conditions"], list)
            or any(c.get("서비스ID") != external_id for c in row["support_conditions"])
        ):
            raise PolicyImportError("POLICY_CANDIDATE_SOURCE_MISMATCH")
        result.append(
            CandidateInput.model_validate(
                {
                    "source_url": SOURCE_URL,
                    "external_id": external_id,
                    "title": detail["서비스명"],
                    "collected_on": collection["collected_on"],
                    "assessed_on": report["reviewed_on"],
                    "review_reason": decision["reason"],
                    "payload": {
                        "listing": row["listing"],
                        "detail": detail,
                        "support_conditions": row["support_conditions"],
                        "evidence_urls": decision.get("evidence_urls", []),
                    },
                }
            )
        )
    if not result or len(result) > 100:
        raise PolicyImportError("POLICY_CANDIDATE_COUNT_INVALID")
    return result


def import_candidates(db, candidates):
    """Caller commits once; conflict-safe inserts preserve every prior snapshot."""
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif db.bind.dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise PolicyImportError("POLICY_CANDIDATE_DATABASE_UNSUPPORTED")
    counts = {"created": 0, "unchanged": 0}
    for candidate in sorted(candidates, key=lambda item: item.external_id):
        data = candidate.model_dump(mode="json")
        result = db.execute(
            insert(PolicyCandidate)
            .values(**candidate.model_dump(), content_hash=digest(data))
            .on_conflict_do_nothing(index_elements=["source_url", "external_id", "content_hash"])
            .returning(PolicyCandidate.id)
        )
        counts["created" if result.scalar_one_or_none() is not None else "unchanged"] += 1
    return counts
