"""兼容源码入口。也可运行 python -m pdd_cs demo。"""
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pdd_cs.__main__ import main as cli_main  # noqa: E402
from pdd_cs.demo.session import SCENARIO, demo_session, run_demo  # noqa: E402

__all__ = ["SCENARIO", "demo_session", "run_demo", "main"]


def main() -> int:
    return cli_main(["demo", *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
