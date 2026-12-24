"""Entry point for the portable Python embedded runtime."""

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from uoc2_mcp.server import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
