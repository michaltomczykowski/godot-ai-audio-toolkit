"""Validate native score construction and readback against the released plugin."""
import shutil
from pathlib import Path

import pytest

from ._interactive_preview_fixture import SCENE, write_capture_project, write_stereo_wav
from ._native_mcp_editor import _backend, _editor, _isolate_editor
from ._release_fixture import godot_bin_or_skip


@pytest.mark.asyncio
async def test_native_score_rule_matrix(tmp_path, monkeypatch):
    godot = godot_bin_or_skip()
    _isolate_editor(monkeypatch, tmp_path / "editor-profile", godot)
    project = tmp_path / "project"
    async with _backend() as (client, http, ws):
        write_capture_project(project, http, ws, rate=8000)
        tests = project / "tests"
        (tests / "fixtures").mkdir(parents=True)
        shutil.copyfile(Path(__file__).with_suffix(".gd"), tests / "test_music_rules.gd")
        (tests / "fixtures/wrong_type.tres").write_text('[gd_resource type="Resource" format=3]\n[resource]\n')
        write_stereo_wav(tests / "fixtures/import_settings.wav", 8000, [(8000, (250, 375))])
        async with _editor(client, godot, project, tmp_path / "rules.log") as (tool, _):
            await tool("filesystem_manage", op="scan", params={})
            await tool("scene_open", path=SCENE)
            result = await tool("test_run", suite="interactive_music")
            assert result["failed"] == result["skipped"] == 0, result.get("failures")
            assert result["passed"] == 23, result
