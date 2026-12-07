"""List documents stuck mid-pipeline (Part 15). Reads only; changes nothing.

A document is listed when its status is uploaded or processing, pipeline_finished_at
is null and it was created more than 10 minutes ago.

    cd backend && python scripts/find_stuck.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import SessionLocal  # noqa: E402
from recovery import STUCK_AFTER, find_stuck  # noqa: E402


def main() -> int:
    with SessionLocal() as db:
        docs = find_stuck(db)
        print(f"Stuck documents (status uploaded/processing, unfinished, older than "
              f"{int(STUCK_AFTER.total_seconds() // 60)} minutes): {len(docs)}")
        for d in docs:
            print(f"  id={d.id} status={d.status} step={d.pipeline_step or '-'} created_at={d.created_at} "
                  f"filename={d.filename!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
