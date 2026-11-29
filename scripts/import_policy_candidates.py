"""Preserve held source snapshots privately; --apply explicitly writes to the DB."""

import argparse
import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import make_engine
from app.modules.policies.candidate_service import import_candidates, prepare_candidates
from app.modules.policies.service import PolicyImportError
from scripts.import_policies import unique_keys


def read_json(path):
    with path.open("rb") as source:
        raw = source.read(10 * 1024 * 1024 + 1)
    if len(raw) > 10 * 1024 * 1024:
        raise PolicyImportError("POLICY_CANDIDATE_FILE_TOO_LARGE")
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("collection", type=Path)
    parser.add_argument("--decisions", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    engine = None
    try:
        candidates = prepare_candidates(read_json(args.collection), read_json(args.decisions))
        if not args.apply:
            print(
                json.dumps(
                    {
                        "status": "valid",
                        "candidates": len(candidates),
                        "database": "not_connected",
                        "review_status": "pending",
                    }
                )
            )
            return 0
        engine = make_engine(get_settings().get_database_url(), null_pool=True)
        with Session(engine) as db, db.begin():
            counts = import_candidates(db, candidates)
        print(json.dumps({"status": "ok", "review_status": "pending", **counts}))
        return 0
    except PolicyImportError as exc:
        print(json.dumps({"status": "failed", "code": str(exc)}))
    except Exception:
        # Neither upstream payloads nor DB credentials/driver errors are printed.
        print(json.dumps({"status": "failed", "code": "POLICY_CANDIDATE_IMPORT_FAILED"}))
    finally:
        if engine is not None:
            engine.dispose()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
