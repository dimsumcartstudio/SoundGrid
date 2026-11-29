#!/usr/bin/env python3
"""SoundGrid — Cross-platform minimalist audio version manager for GMS2 & Godot."""

from __future__ import annotations

import sys
from pathlib import Path

from ssm.ui import SoundSetMasterApp


def main() -> None:
    app_dir = Path(__file__).resolve().parent
    initial_folder = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
    app = SoundSetMasterApp(app_dir=app_dir, initial_folder=initial_folder)
    app.run()


if __name__ == "__main__":
    main()
