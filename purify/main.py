"""PURIFY CLI/GUI entry point."""

from __future__ import annotations

import os
import sys


def main(argv: list[str] | None = None) -> int:
    # Refuse running the GUI as root to enforce our privilege boundary.
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        sys.stderr.write(
            "PURIFY refuses to run its GUI as root. Run as a normal user instead.\n"
        )
        return 1

    from purify.application import PurifyApplication

    app = PurifyApplication()
    return app.run(argv if argv is not None else sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
