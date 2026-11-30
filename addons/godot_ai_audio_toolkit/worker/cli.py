"""Run one JSON request. Project selection comes from the editor adapter."""

import base64
import binascii
import json
import sys

from .assets import asset_path, project_root, read_asset, write_asset
from .errors import AudioError, ErrorCode
from .loop import find_pcm_wav_loops
from .pcm import WavEditError, edit_pcm_wav

MAX_SCORE_BYTES = 2 * 1024 * 1024
MAX_REQUEST_BYTES = 3 * 1024 * 1024


def dispatch(request: dict) -> dict:
    op = request["op"]
    params = request["params"]
    root = project_root(request["project_root"])
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    if op == "publish_score":
        destination = asset_path(params["path"], "path", ".tres", for_write=True)
        data = base64.b64decode(params["content_base64"], validate=True)
        if len(data) > MAX_SCORE_BYTES or not data.startswith(
            b'[gd_resource type="AudioStreamInteractive"'
        ):
            raise ValueError(
                "Expected a native AudioStreamInteractive resource of at most 2 MiB"
            )

        def write_score(stream):
            stream.write(data)
            return {}

        return write_asset(root, destination, write_score)
    source = asset_path(params["source_path"], "source_path", ".wav")
    if op == "wav_loop_find":
        options = {
            k: params[k]
            for k in (
                "start_seconds",
                "end_seconds",
                "min_loop_seconds",
                "max_candidates",
            )
            if k in params
        }
        # Godot's JSON parser carries integer-valued numbers as floats.
        count = options.get("max_candidates")
        if isinstance(count, float) and count.is_integer():
            options["max_candidates"] = int(count)
        with read_asset(root, source) as stream:
            return {
                "source_path": params["source_path"],
                **find_pcm_wav_loops(stream, **options),
            }
    if op == "wav_clip":
        destination = asset_path(params["path"], "path", ".wav", for_write=True)
        options = {
            k: params[k]
            for k in (
                "start_seconds",
                "end_seconds",
                "fade_in_seconds",
                "fade_out_seconds",
            )
            if k in params
        }

        def render(output):
            with read_asset(root, source) as stream:
                return {
                    "source_path": params["source_path"],
                    **edit_pcm_wav(stream, output, **options),
                }

        return write_asset(root, destination, render)
    raise ValueError("Unknown worker operation")


def main():
    try:
        raw = sys.stdin.buffer.readline(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise ValueError("Request exceeds the audio worker size limit")
        result = {"data": dispatch(json.loads(raw))}
    except AudioError as exc:
        result = {"error": {"code": exc.code, "message": str(exc), "data": exc.data}}
    except WavEditError as exc:
        result = {
            "error": {
                "code": ErrorCode.INVALID_PARAMS,
                "message": str(exc),
                "data": {"reason": exc.reason},
            }
        }
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        result = {"error": {"code": ErrorCode.INVALID_PARAMS, "message": str(exc)}}
    except OSError as exc:
        result = {
            "error": {
                "code": ErrorCode.INTERNAL_ERROR,
                "message": f"Audio file operation failed ({exc.errno})",
            }
        }
    print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
