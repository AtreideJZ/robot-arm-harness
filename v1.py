"""Entry point for the robot-arm Harness v1.0 unified CLI."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path[:1]:
    sys.path.insert(0, str(ROOT))

from delivery.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
