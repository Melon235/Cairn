"""Import local Python history in verified batches, reusing only confirmed no-op results."""

import argparse
import json
import sys
from pathlib import Path

from ..binding import load
from ..errors import CairnError
from . import build


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--source-root", required=True)
    parser.add_argument("--tests-root", default="tests")
    parser.add_argument("--commits", type=int, default=1800)
    parser.add_argument("--package-tests", action="store_true")
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Ignore the previous summary and recompute from the checkout.",
    )
    args = parser.parse_args()
    try:
        result = build(
            load(args.config),
            args.source_root,
            args.tests_root,
            args.commits,
            package_tests=args.package_tests,
            refresh=args.refresh,
        )
    except CairnError as exc:
        error = exc
    except (ValueError, RecursionError, OverflowError):
        error = CairnError("INVALID_REQUEST")
    except (OSError, KeyError):
        error = CairnError("MEMORY_NOT_READY")
    else:
        print(json.dumps(result))
        return 0
    print(json.dumps(error.public()), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
