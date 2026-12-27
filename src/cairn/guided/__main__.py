"""Read one Recall JSON object. Emit only the bounded local display."""

import argparse
import sys
from pathlib import Path

from ..binding import load
from ..dsh_recall import Recall
from ..errors import CairnError
from ..git import check_oid
from ..safety import MAX_FILE, canonical, scan
from ..service import MemoryService
from . import search


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--previous", help="full reviewed prior delivery commit, never a ref")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(MAX_FILE + 1)
        scan(raw)
        request = Recall.model_validate_json(raw)
        if args.previous is not None:
            check_oid(args.previous)
        service = MemoryService(load(args.config))
        result = search(service, request, Path.cwd(), previous=args.previous)
        visible = canonical(result["display"])
        scan(visible)
    except CairnError as exc:
        error = exc
    except (ValueError, RecursionError, OverflowError):
        error = CairnError("INVALID_REQUEST")
    except (OSError, KeyError):
        error = CairnError("MEMORY_NOT_READY")
    else:
        sys.stdout.buffer.write(visible + b"\n")
        return 0
    print(canonical(error.public()).decode(), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
