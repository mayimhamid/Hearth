"""Start script for the packaged executable."""

import os
import sys

# A windowed executable has no console streams, and some libraries write to them without checking.
for name in ("stdout", "stderr"):
    if getattr(sys, name) is None:
        setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))

from backend.main import main  # noqa: E402 - the streams must exist first

sys.exit(main())
