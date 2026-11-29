"""Gov24 collection only: never treats upstream records as reviewed policies."""

import json
import re
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.modules.policies.service import today_kst

BASE_URL = "https://api.odcloud.kr/api/gov24/v3/"
SOURCE_URL = "https://www.data.go.kr/data/15113968/openapi.do"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class CollectionError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the authorization header to another location.
        return None


class Gov24Client:
    def __init__(self, key, *, max_attempts=1, wait=sleep):
        if not 1 <= max_attempts <= 3:
            raise CollectionError("PUBLIC_DATA_ATTEMPTS_INVALID")
        self.max_attempts = max_attempts
        self.wait = wait
        self.requests = 0
        self.retries = 0
        self.key = unquote(key.strip())
        if not self.key or any(c.isspace() for c in self.key):
            raise CollectionError("PUBLIC_DATA_KEY_INVALID")

    def page(self, endpoint, page, params):
        if endpoint not in {"serviceList", "serviceDetail", "supportConditions"}:
            raise CollectionError("PUBLIC_DATA_ENDPOINT_INVALID")
        query = urlencode({"page": page, "perPage": 100, "returnType": "JSON", **params})
        request = Request(
            BASE_URL + endpoint + "?" + query, headers={"Authorization": "Infuser " + self.key}
        )
        try:
            for attempt in range(self.max_attempts):
                self.requests += 1
                try:
                    with build_opener(NoRedirect).open(request, timeout=15) as response:
                        raw = response.read(MAX_RESPONSE_BYTES + 1)
                    break
                except (HTTPError, URLError, TimeoutError, ConnectionError) as exc:
                    transient = (
                        not isinstance(exc, HTTPError) or exc.code == 429 or 500 <= exc.code < 600
                    )
                    if not transient or attempt + 1 == self.max_attempts:
                        raise
                    self.retries += 1
                    self.wait(2**attempt)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ValueError
            data = json.loads(raw)
            rows, total = data["data"], data.get("matchCount", data["totalCount"])
            if (
                not isinstance(rows, list)
                or len(rows) > 100
                or any(not isinstance(row, dict) for row in rows)
                or type(total) is not int
                or total < 0
            ):
                raise ValueError
            # Upstream bodies must never echo credentials into saved files.
            if self.key in json.dumps(rows, ensure_ascii=False):
                raise ValueError
            return rows, total
        except Exception:
            raise CollectionError("PUBLIC_DATA_REQUEST_FAILED") from None


def fetch_all(client, endpoint, params, max_pages):
    rows = []
    for page in range(1, max_pages + 1):
        batch, total = client.page(endpoint, page, params)
        rows.extend(batch)
        if len(rows) >= total:
            return rows
        if not batch:
            raise CollectionError("PUBLIC_DATA_PAGINATION_INVALID")
    raise CollectionError("PUBLIC_DATA_PAGE_LIMIT")


def collect(client, keywords, max_pages=20, max_policies=30):
    records = []
    for keyword in keywords:
        records.extend(
            fetch_all(client, "serviceList", {"cond[서비스명::LIKE]": keyword}, max_pages)
        )
    selected = {}
    for row in records:
        text = " ".join(str(row.get(k) or "") for k in ("서비스명", "서비스목적요약", "지원내용"))
        if not any(word.casefold() in text.casefold() for word in keywords):
            continue
        service_id = row.get("서비스ID")
        if not isinstance(service_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", service_id):
            raise CollectionError("PUBLIC_DATA_SERVICE_ID_INVALID")
        if service_id in selected and selected[service_id] != row:
            raise CollectionError("PUBLIC_DATA_DUPLICATE_ID_CONFLICT")
        selected[service_id] = row
    if len(selected) > max_policies:
        raise CollectionError("PUBLIC_DATA_POLICY_LIMIT")
    candidates = []
    for service_id, listing in sorted(selected.items()):
        params = {"cond[서비스ID::EQ]": service_id}
        detail = fetch_all(client, "serviceDetail", params, max_pages)
        conditions = fetch_all(client, "supportConditions", params, max_pages)
        if len(detail) != 1 or detail[0].get("서비스ID") != service_id:
            raise CollectionError("PUBLIC_DATA_DETAIL_INVALID")
        if any(row.get("서비스ID") != service_id for row in conditions):
            raise CollectionError("PUBLIC_DATA_CONDITIONS_INVALID")
        candidates.append(
            {
                "external_id": service_id,
                "listing": listing,
                "detail": detail[0],
                "support_conditions": conditions,
                "draft": {
                    "policy_key": "gov24-" + service_id.lower(),
                    "is_example": False,
                    "version": 1,
                    "title": detail[0].get("서비스명"),
                    "category": "transport_support",
                    "summary": listing.get("서비스목적요약"),
                    "content": detail[0].get("지원내용"),
                    "change_summary": None,
                    "lifecycle": None,
                    "effective_from": None,
                    "effective_until": None,
                    "reviewed_on": None,
                    "reviewed_by": None,
                    "eligibility": {
                        "requires_confirmation": True,
                        "additional_requirements": ["공식 지원대상·선정기준·신청기한 검수 필요"],
                    },
                    "sources": [
                        {
                            "source_key": "gov24",
                            "kind": "public_api",
                            "url": SOURCE_URL,
                            "title": "행정안전부 공공서비스(혜택) 정보",
                            "external_id": service_id,
                            "checked_on": today_kst().isoformat(),
                            "usage_note": "이용 범위 및 공식 자료 대조 필요",
                            "reuse_confirmed": False,
                        }
                    ],
                    "actions": [],
                },
            }
        )
    return {
        "collection_schema_version": 1,
        "review_required": True,
        "source_url": SOURCE_URL,
        "collected_on": today_kst().isoformat(),
        "keywords": keywords,
        "candidates": candidates,
    }
