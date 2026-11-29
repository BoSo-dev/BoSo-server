"""Collect Gov24 transport policy candidates without database writes."""

import argparse
import json
from pathlib import Path

from dotenv import dotenv_values

from app.modules.policies.collector import CollectionError, Gov24Client, collect


def bounded_int(value):
    number = int(value)
    if not 1 <= number <= 100:
        raise argparse.ArgumentTypeError("Must be between 1 and 100")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--keyword", action="append", help="Repeat to select multiple keywords")
    parser.add_argument("--max-pages", type=bounded_int, default=20)
    parser.add_argument("--max-policies", type=bounded_int, default=100)
    args = parser.parse_args(argv)
    try:
        import os

        key = os.environ.get("PUBLIC_DATA_API_KEY") or dotenv_values(".env").get(
            "PUBLIC_DATA_API_KEY"
        )
        if not key:
            raise CollectionError("PUBLIC_DATA_KEY_MISSING")
        keywords = args.keyword or ["교통비", "대중교통", "K-패스"]
        if any(not word.strip() or len(word) > 100 for word in keywords):
            raise CollectionError("PUBLIC_DATA_KEYWORD_INVALID")
        if args.output.exists():
            raise CollectionError("PUBLIC_DATA_OUTPUT_EXISTS")
        result = collect(Gov24Client(key), keywords, args.max_pages, args.max_policies)
        payload = json.dumps(result, ensure_ascii=False, indent=2)
        if len(payload.encode()) > 10 * 1024 * 1024:
            raise CollectionError("PUBLIC_DATA_OUTPUT_TOO_LARGE")
        # Exclusive create preserves existing review work.
        with args.output.open("x", encoding="utf-8") as target:
            target.write(payload + "\n")
        print(
            json.dumps(
                {
                    "status": "collected",
                    "candidates": len(result["candidates"]),
                    "database": "not_connected",
                    "review_required": True,
                }
            )
        )
        return 0
    except CollectionError as exc:
        print(json.dumps({"status": "failed", "code": str(exc)}))
    except Exception:
        print(json.dumps({"status": "failed", "code": "PUBLIC_DATA_COLLECTION_FAILED"}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
