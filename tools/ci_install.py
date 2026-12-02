"""Qualify the install ZIP using official Godot and Godot AI releases."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from urllib.parse import quote
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
ENGINE = {
    "win32": (
        "Godot_v4.7.2-stable_win64.exe.zip",
        "Godot_v4.7.2-stable_win64.exe",
        "731980f9608d61333e5baf54a2ef17210acc7a538446c0cb9969f002aca1e953",
    ),
    "linux": (
        "Godot_v4.7.2-stable_linux.x86_64.zip",
        "Godot_v4.7.2-stable_linux.x86_64",
        "cadd3204e728a35d3f13adb7fd0d7902636b79f6b95c40c265eb73b6c35329e4",
    ),
}


def download(url, path, expected):
    with urlopen(url, timeout=90) as src, path.open("wb") as dest:
        shutil.copyfileobj(src, dest)
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != expected:
            raise ValueError(f"Checksum mismatch for {path.name}")


def main():
    asset, binary, digest = ENGINE[sys.platform]
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp)
        addon = ROOT / "dist/godot-ai-audio-toolkit.zip"
        release_tag = os.environ.get("AUDIO_TOOLKIT_RELEASE_TAG")
        if release_tag:
            base_url = (
                "https://github.com/michaltomczykowski/godot-ai-audio-toolkit/"
                f"releases/download/{quote(release_tag, safe='')}/"
            )
            with urlopen(base_url + addon.name + ".sha256", timeout=90) as response:
                checksum, filename = response.read(256).decode("ascii").split()
            if filename != addon.name:
                raise ValueError(f"Unexpected filename in release checksum: {filename}")
            published = dest / filename
            download(base_url + filename, published, checksum)
            with ZipFile(addon) as built, ZipFile(published) as public:
                if built.namelist() != public.namelist() or any(
                    built.read(name) != public.read(name) for name in built.namelist()
                ):
                    raise ValueError(
                        "Published ZIP differs from the tagged addon files"
                    )
            addon = published
            print(
                f"Testing downloaded {release_tag} {filename} SHA-256 {checksum}",
                flush=True,
            )
        archive = dest / asset
        download(
            "https://github.com/godotengine/godot-builds/releases/download/4.7.2-stable/"
            + asset,
            archive,
            digest,
        )
        with (
            ZipFile(archive) as z,
            z.open(binary) as src,
            (dest / binary).open("wb") as out,
        ):
            shutil.copyfileobj(src, out)
        if os.name != "nt":
            (dest / binary).chmod(0o755)
        core = dest / "godot-ai-v4-plugin.zip"
        download(
            "https://github.com/hi-godot/godot-ai/releases/download/v4.4.2/"
            + core.name,
            core,
            "93b976b68df03352073d36c30b6daa593cdc42322cd10f6dacdec10d049ac9a0",
        )
        args = [
            sys.executable,
            str(ROOT / "tools/clean_install.py"),
            "--core-zip",
            str(core),
            "--godot",
            str(dest / binary),
            "--core-src",
            str(ROOT / "_core"),
            "--addon-zip",
            str(addon),
        ]
        env = {
            **os.environ,
            "GODOT_BIN": str(dest / binary),
            "GODOT_AI_PLUGIN_ZIP": str(core),
            "AUDIO_TOOLKIT_ZIP": str(addon),
        }
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-sv",
                "--asyncio-mode=auto",
                "tests/music",
            ],
            cwd=ROOT,
            env=env,
            check=True,
        )
        for order in ([], ["--addon-first"]):
            subprocess.run([*args, *order], check=True)


if __name__ == "__main__":
    main()
