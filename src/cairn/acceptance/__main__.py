"""Read a private pinned acceptance plan. Never print scenario inputs or raw errors."""

import argparse
import json
import sys
from pathlib import Path

from ..binding import load
from ..errors import CairnError
from . import assess


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--plan-sha256", required=True)
    args = parser.parse_args()
    try:
        result = assess(load(args.config), args.policy, args.plan, args.plan_sha256)
    except CairnError as exc:
        error = exc
    except (ValueError, RecursionError, OverflowError):
        error = CairnError("INVALID_REQUEST")
    except (OSError, KeyError):
        error = CairnError("MEMORY_NOT_READY")
    else:
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["disposition"] == "PASSED" else 2
    print(json.dumps(error.public()), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
