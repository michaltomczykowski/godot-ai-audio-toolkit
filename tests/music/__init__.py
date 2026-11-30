"""Native Godot + released-core acceptance tests."""
import os

import pytest

if not os.environ.get("GODOT_BIN") or not os.environ.get("GODOT_AI_PLUGIN_ZIP"):
    pytest.skip("Native music tests require GODOT_BIN and GODOT_AI_PLUGIN_ZIP", allow_module_level=True)
