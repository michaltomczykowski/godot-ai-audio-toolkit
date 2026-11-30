"""Set up a pristine released core and the toolkit in each temporary project."""
import os
from pathlib import Path
import shutil
from zipfile import ZipFile

import pytest


def godot_bin_or_skip():
    engine = os.environ.get("GODOT_BIN")
    if not engine or not os.environ.get("GODOT_AI_PLUGIN_ZIP"):
        pytest.skip("Set GODOT_BIN and GODOT_AI_PLUGIN_ZIP for native music tests")
    return engine


def install_addons(project: Path):
    root = Path(__file__).resolve().parents[2]
    with ZipFile(os.environ["GODOT_AI_PLUGIN_ZIP"]) as package:
        package.extractall(project)
    archive = os.environ.get("AUDIO_TOOLKIT_ZIP")
    if archive:
        with ZipFile(archive) as package:
            package.extractall(project)
        return
    source = root / "addons/godot_ai_audio_toolkit"
    shutil.copytree(source, project / "addons/godot_ai_audio_toolkit",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def isolate_capability_directory(monkeypatch, root: Path):
    key = "LOCALAPPDATA" if os.name == "nt" else "GODOT_AI_CAPABILITY_DIR"
    monkeypatch.setenv(key, str(root))
