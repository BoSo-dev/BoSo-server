"""Compare collected Gov24 files privately; publication remains a separate reviewed import."""

import argparse
import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import make_engine
from app.modules.policies.detection_service import detect_changes, prepare_collection
from app.modules.policies.service import PolicyImportError
from scripts.import_policy_candidates import read_json


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("collection", type=Path)
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="Initialize known historical raw source; no candidate creation",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Write private comparison state and review candidates"
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Exclusive-create private AI review packet JSON; required with --apply",
    )
    args = parser.parse_args(argv)
    engine, output = None, None
    committed = False
    try:
        collection = read_json(args.collection)
        rows = prepare_collection(collection)
        if not args.apply:
            print(
                json.dumps(
                    {
                        "status": "valid",
                        "records": len(rows),
                        "database": "not_connected",
                        "comparison_performed": False,
                    }
                )
            )
            return 0
        if args.output is None:
            raise PolicyImportError("POLICY_COLLECTION_OUTPUT_REQUIRED")
        # Reserve a new file before writing DB state; never overwrite review work.
        output = args.output.open("x", encoding="utf-8")
        engine = make_engine(get_settings().get_database_url(), null_pool=True)
        with Session(engine) as db, db.begin():
            result = detect_changes(db, collection, baseline=args.baseline)
            output.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
            output.flush()
        committed = True
        print(
            json.dumps(
                {
                    "status": "ok",
                    "mode": result["mode"],
                    **result["counts"],
                    "review_required": True,
                }
            )
        )
        return 0
    except FileExistsError:
        print(json.dumps({"status": "failed", "code": "POLICY_COLLECTION_OUTPUT_EXISTS"}))
    except PolicyImportError as exc:
        print(json.dumps({"status": "failed", "code": str(exc)}))
    except Exception:
        print(json.dumps({"status": "failed", "code": "POLICY_COLLECTION_DETECTION_FAILED"}))
    finally:
        if output is not None:
            output.close()
            if not committed:
                args.output.unlink(missing_ok=True)
        if engine is not None:
            engine.dispose()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
