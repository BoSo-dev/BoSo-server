"""Backend-owned checks: never delegate trust decisions back to the AI package."""

import json
import re
from functools import lru_cache
from importlib.resources import files
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator, FormatChecker

from app.modules.policies.candidate_service import digest
from app.modules.policies.collector import SOURCE_URL
from app.modules.policies.detection_service import business_payload, prepare_collection
from app.modules.policies.schemas import EligibilityRules
from app.modules.policies.service import PolicyImportError
from app.modules.users.constants import REGION_CODES, REGION_LABELS

HASHES = ("before_hash", "after_hash", "before_raw_hash", "after_raw_hash")
# Other formal names contain the existing short label (e.g. 서울특별시, 강원특별자치도).
REGION_PATTERNS = dict(zip(REGION_CODES, REGION_LABELS, strict=True))
REGION_PATTERNS.update(
    chungbuk="충북|충청북도",
    chungnam="충남|충청남도",
    jeonbuk="전북|전라북도",
    jeonnam="전남|전라남도",
    gyeongbuk="경북|경상북도",
    gyeongnam="경남|경상남도",
)
TRANSIENT = {"AI_PROVIDER_TIMEOUT", "AI_PROVIDER_RATE_LIMITED", "AI_PROVIDER_UNAVAILABLE"}
MESSAGES = {
    "AI_INVALID_INPUT": "분석 입력 계약을 확인하세요.",
    "AI_INPUT_TOO_LARGE": "분석 입력 크기 제한을 초과했습니다.",
    "AI_NOT_CONFIGURED": "모델 설정을 확인하세요.",
    "AI_PROVIDER_AUTH_ERROR": "모델 접근 권한을 확인하세요.",
    "AI_PROVIDER_REQUEST_REJECTED": "모델 호출 설정을 확인하세요.",
    "AI_PROVIDER_RATE_LIMITED": "모델 호출 한도에 도달했습니다.",
    "AI_PROVIDER_TIMEOUT": "모델 호출 제한 시간을 초과했습니다.",
    "AI_PROVIDER_UNAVAILABLE": "모델에 연결하지 못했습니다.",
    "AI_PROVIDER_BLOCKED": "모델의 안전 정책으로 분석을 완료하지 못했습니다.",
    "AI_RESPONSE_INVALID": "분석 응답 형식을 확인할 수 없습니다.",
    "AI_EVIDENCE_INVALID": "분석 결과의 근거를 확인할 수 없습니다.",
    "AI_INTERNAL_ERROR": "분석을 완료하지 못했습니다.",
}


@lru_cache
def output_validator():
    resource = files("app.modules.policies").joinpath(
        "contracts/policy-ai-analysis-output-v1.schema.json"
    )
    schema = json.loads(resource.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def validate_packet(packet, candidate_id):
    try:
        json.dumps(packet, allow_nan=False)
        item = packet["items"][0]
        if (
            len(packet["items"]) != 1
            or packet["contract_version"] != 1
            or packet["normalization_version"] != 1
            or packet["mode"] != "detect"
            or packet["source_system"] != "gov24"
            or packet["source_url"] != SOURCE_URL
            or packet["review_required"] is not True
            or item["candidate_id"] != str(candidate_id)
            or item["status"] not in {"new", "changed"}
            or item["metadata_only"] is not False
            or item["comparison_kind"] != "source_comparison"
        ):
            raise ValueError
        expected_counts = {"new": 0, "changed": 0, "unchanged": 0}
        expected_counts[item["status"]] = 1
        if packet["counts"] != expected_counts:
            raise ValueError
        for side in ("before", "after"):
            raw = item[side]
            if raw is None:
                if (
                    side != "before"
                    or item["status"] != "new"
                    or item["before_hash"] is not None
                    or item["before_raw_hash"] is not None
                ):
                    raise ValueError
                continue
            prepare_collection(
                {
                    "collection_schema_version": 1,
                    "review_required": True,
                    "source_url": SOURCE_URL,
                    "collected_on": item["collected_on"],
                    "candidates": [{"external_id": item["external_id"], **raw}],
                }
            )
            if item[side + "_hash"] != digest(business_payload(raw)) or item[
                side + "_raw_hash"
            ] != digest(raw):
                raise ValueError
        if item["status"] == "changed" and item["before_hash"] == item["after_hash"]:
            raise ValueError
    except (KeyError, IndexError, ValueError, TypeError):
        raise PolicyImportError("POLICY_AI_INPUT_INVALID") from None


def pointer(value, path):
    if not isinstance(path, str) or not path.startswith("/") or re.search(r"~(?![01])", path):
        raise ValueError
    for token in path[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list):
            if not re.fullmatch(r"0|[1-9][0-9]*", token):
                raise ValueError
            value = value[int(token)]
        else:
            value = value[token]
    return value


def leaves(value, path=""):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from leaves(item, path + "/" + key.replace("~", "~0").replace("/", "~1"))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from leaves(item, path + "/" + str(i))
    elif value is not None and type(value) is not bool:
        yield path, value


def numbers(value):
    return set(re.findall(r"\d+(?:[,.]\d+)*", str(value)))


def validate_task(name, task, item):
    data, evidence = task["data"], task["evidence"]
    by_id = {}
    for entry in evidence:
        if (
            entry["evidence_id"] in by_id
            or entry["source_key"] != "gov24"
            or entry["source_url"] != SOURCE_URL
        ):
            raise ValueError
        by_id[entry["evidence_id"]] = entry
        raw = pointer(item[entry["side"]], entry["field_path"])
        if not isinstance(raw, str) or entry["quote"] not in raw:
            raise ValueError
        for target in entry["targets"]:
            pointer(data, target)
            comparison = target in {"/change_summary", "/changes"} or target.startswith("/changes/")
            if entry["side"] == "before" and not comparison:
                raise ValueError

    def require(path, value, side="after", exact=False):
        entries = [
            e
            for e in evidence
            if e["side"] == side
            and any(t == path or (not exact and path.startswith(t + "/")) for t in e["targets"])
        ]
        if not entries or not numbers(value) <= set().union(
            *(numbers(e["quote"]) for e in entries)
        ):
            raise ValueError
        return entries

    if item["before"] is None and (
        any(e["side"] == "before" for e in evidence)
        or (name == "summary" and data["change_summary"] is not None)
        or (name == "extraction" and data["changes"])
    ):
        raise ValueError
    if name == "summary":
        require("/summary", data["summary"])
        if data["change_summary"] is not None:
            refs = [e for e in evidence if "/change_summary" in e["targets"]]
            if {e["side"] for e in refs} != {"before", "after"} or not numbers(
                data["change_summary"]
            ) <= set().union(*(numbers(e["quote"]) for e in refs)):
                raise ValueError
        return

    rules = EligibilityRules.model_validate(data["eligibility"])
    if (
        not any(
            [
                rules.age_min is not None,
                rules.age_max is not None,
                rules.region_codes,
                rules.transport_cards,
                rules.transport_modes,
            ]
        )
        and not rules.requires_confirmation
    ):
        raise ValueError
    for field in (
        "target_description",
        "eligibility",
        "benefits",
        "effective_period",
        "application_period",
        "application_method",
    ):
        for path, value in leaves(data[field], "/" + field):
            entries = require(path, value)
            if path.startswith(
                (
                    "/eligibility/region_codes/",
                    "/eligibility/transport_cards/",
                    "/eligibility/transport_modes/",
                )
            ):
                label = REGION_PATTERNS.get(
                    value,
                    {
                        "k_pass": "K-패스|K패스|k_pass",
                        "climate_card": "기후동행카드|climate_card",
                        "bus": "버스|bus",
                        "subway": "지하철|subway",
                    }.get(value),
                )
                if not label or not any(re.search(label, e["quote"], re.I) for e in entries):
                    raise ValueError
    for field in ("effective_period", "application_period"):
        period = data[field]
        if (
            period["start_date"]
            and period["end_date"]
            and period["start_date"] > period["end_date"]
        ):
            raise ValueError
        for key in ("start_date", "end_date"):
            value = period[key]
            if value and not any(
                re.search(rf"(?<!\d){re.escape(value)}(?!\d)", e["quote"])
                for e in require(f"/{field}/{key}", value, exact=True)
            ):
                raise ValueError
    keys = set()
    for i, action in enumerate(data["actions"]):
        prefix = f"/actions/{i}"
        if action["action_key"] in keys:
            raise ValueError
        keys.add(action["action_key"])
        refs = [by_id[key] for key in action["evidence_ids"]]
        if not all(
            any(t == prefix or t.startswith(prefix + "/") for t in e["targets"]) for e in refs
        ):
            raise ValueError
        quotes = " ".join(e["quote"] for e in refs if e["side"] == "after")
        verbs = (
            "신청|등록|가입|발급|갱신|제출|접수|인증|변경"
            if action["kind"] == "application"
            else "확인|검토|조회|문의|점검|알아보"
        )
        if not re.search(verbs, quotes) or re.search(
            "할 필요가 없|필요하지 않|해야 할 사항.*없", quotes
        ):
            raise ValueError
        for key in ("title", "description"):
            require(prefix + "/" + key, action[key])
        if action["due_date"] and not any(
            e in refs and re.search(rf"(?<!\d){re.escape(action['due_date'])}(?!\d)", e["quote"])
            for e in require(prefix + "/due_date", action["due_date"], exact=True)
        ):
            raise ValueError
        if action["url"]:
            url = urlsplit(action["url"])
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username
                or url.password
                or url.port not in {None, 443}
                or url.query
                or url.fragment
                or "\\" in action["url"]
            ):
                raise ValueError
            if not any(
                e in refs and pointer(item["after"], e["field_path"]) == action["url"]
                for e in require(prefix + "/url", action["url"], exact=True)
            ):
                raise ValueError
    for i, change in enumerate(data["changes"]):
        if change["change_type"] == "modified" and change["before"] == change["after"]:
            raise ValueError
        for side in ("before", "after"):
            if change[side] is not None:
                refs = require(f"/changes/{i}/{side}", change[side], side)
                if change["change_type"] in {"added", "removed"}:
                    for e in refs:
                        try:
                            old = pointer(
                                item["after" if side == "before" else "before"], e["field_path"]
                            )
                        except (KeyError, IndexError):
                            continue
                        if old not in (None, "", [], {}):
                            raise ValueError
        description_path = f"/changes/{i}/description"
        # A parent target supports its subtree; side-specific facts were checked above.
        refs = [
            e
            for e in evidence
            if any(
                description_path == t or description_path.startswith(t + "/") for t in e["targets"]
            )
        ]
        if not refs or not numbers(change["description"]) <= set().union(
            *(numbers(e["quote"]) for e in refs)
        ):
            raise ValueError


def validate_output(output, packet, configuration):
    """Reject, rather than repair, malformed results and unsupported evidence."""
    if next(output_validator().iter_errors(output), None) is not None:
        raise PolicyImportError("POLICY_AI_RESPONSE_INVALID")
    item = packet["items"][0]
    if (
        output["candidate_id"] != item["candidate_id"]
        or output["normalization_version"] != 1
        or output["input_hashes"] != {key: item[key] for key in HASHES}
        or output["prompt_version"] != configuration["prompt_version"]
        or (
            output["model"] != configuration["model"]
            and not (output["model"] is None and output["error"])
        )
    ):
        raise PolicyImportError("POLICY_AI_BINDING_INVALID")
    try:
        for error in [output["error"], output["summary"]["error"], output["extraction"]["error"]]:
            if error and error["message"] != MESSAGES[error["code"]]:
                raise ValueError
        for name in ("summary", "extraction"):
            if output[name]["status"] == "success":
                validate_task(name, output[name], item)
    except (ValueError, KeyError, IndexError, TypeError, OverflowError):
        raise PolicyImportError("POLICY_AI_EVIDENCE_INVALID") from None
