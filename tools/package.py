"""Build the install ZIP from versioned addon sources."""

import hashlib
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
ADDON = Path("addons/godot_ai_audio_toolkit")


def build():
    out = ROOT / "dist"
    out.mkdir(exist_ok=True)
    archive = out / "godot-ai-audio-toolkit.zip"
    tracked = (
        subprocess.check_output(
            ["git", "ls-tree", "-r", "--name-only", "-z", "HEAD", "--", ADDON.as_posix()], cwd=ROOT
        )
        .decode("utf8")
        .split("\0")
    )
    files = [Path(name) for name in tracked if name]
    if ADDON / "plugin.gd" not in files:
        raise ValueError("Missing tracked editor plugin entry point")
    with ZipFile(archive, "w") as package:
        for source, target in [(p, p) for p in files] + [
            (Path("LICENSE"), ADDON / "LICENSE")
        ]:
            entry = ZipInfo(target.as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            entry.create_system = 3  # Store the Unix file mode on every build host.
            entry.external_attr = 0o100644 << 16
            package.writestr(
                entry, subprocess.check_output(["git", "cat-file", "blob", f"HEAD:{source.as_posix()}"], cwd=ROOT), compress_type=ZIP_DEFLATED
            )
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_text(
        f"{digest}  {archive.name}\n", encoding="ascii"
    )
    print(f"{digest}  {archive}")


if __name__ == "__main__":
    build()
