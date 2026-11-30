"""Entrypoint for the editor running python -I -B audio_worker.py."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from worker.cli import main

if __name__ == "__main__":
    main()
