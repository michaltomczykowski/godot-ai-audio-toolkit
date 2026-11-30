"""Stage a project-local audio asset and publish it without replacing a file."""

from __future__ import annotations

import errno
import logging
import os
import re
import secrets
import stat
import tempfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, TYPE_CHECKING

from .directory import DirectoryAnchor, is_link, linux_mount_id
from .errors import AudioError, ErrorCode

if TYPE_CHECKING:
    from .windows_stage import WindowsStage

logger = logging.getLogger(__name__)

_STAGE_PREFIX = ".godot-ai-audio-"
_WINDOWS_SHORT_NAME = re.compile(r"^[^.~]{0,6}~[0-9]+(?:\.[^.]{0,3})?$")
_WINDOWS_DEVICE = re.compile(
    r"(?:CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.I
)
_UNSUPPORTED_ERRNOS = {errno.EXDEV, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP}


@dataclass(frozen=True)
class _StageFile:
    parent: DirectoryAnchor
    name: str
    fd: int
    windows: WindowsStage | None = None


@dataclass(frozen=True)
class _StagedAsset:
    anchor: DirectoryAnchor
    stage: _StageFile
    file_info: os.stat_result


def asset_path(
    value: str, parameter: str, suffix: str, *, for_write: bool = False
) -> Path:
    if not isinstance(value, str):
        raise AudioError(ErrorCode.INVALID_PARAMS, f"{parameter} must be a res:// path")
    relative = value.removeprefix("res://")
    segments = relative.split("/")
    if (
        not value.startswith("res://")
        or not relative.lower().endswith(suffix)
        or any(segment in {"", ".", ".."} for segment in segments)
        or any(
            ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF or char in '\\<>:"|?*\ufffd'
            for char in relative
        )
    ):
        raise AudioError(
            ErrorCode.VALUE_OUT_OF_RANGE,
            f"{parameter} must be a project-relative res:// {suffix} path: {value!r}",
        )
    folded = [segment.casefold() for segment in segments]
    if for_write and (
        ".godot" in folded
        or folded[:2] in (["addons", "godot_ai"], ["addons", "godot_ai_audio_toolkit"])
    ):
        raise AudioError(
            ErrorCode.VALUE_OUT_OF_RANGE,
            f"{parameter} is under a protected project directory: {value!r}",
        )
    if os.name == "nt" and any(
        segment.endswith((".", " "))
        or _WINDOWS_SHORT_NAME.fullmatch(segment)
        or _WINDOWS_DEVICE.match(segment)
        for segment in segments
    ):
        raise AudioError(
            ErrorCode.VALUE_OUT_OF_RANGE,
            f"{parameter} is not a supported path: {value!r}",
        )
    return Path(*segments)


def _entry_error(error: OSError, relative: Path, label: str) -> AudioError:
    path = f"res://{relative.as_posix()}"
    if error.errno == errno.ELOOP:
        return AudioError(
            ErrorCode.VALUE_OUT_OF_RANGE,
            f"asset paths must stay inside the project without links: {path}",
            {"reason": "linked_project_path"},
        )
    return _path_length_error(error, path) or AudioError(
        ErrorCode.RESOURCE_NOT_FOUND, f"{label} not accessible: {path}"
    )


def _open_project_directory(
    root: Path | DirectoryAnchor, relative: Path, *, label: str
) -> DirectoryAnchor:
    try:
        if isinstance(root, DirectoryAnchor):
            return root.child(relative)
        return DirectoryAnchor.open(root / relative)
    except OSError as exc:
        raise _entry_error(exc, relative, label) from exc


def _regular_file_info(
    anchor: DirectoryAnchor, relative: Path, label: str
) -> os.stat_result:
    try:
        info = anchor.stat(relative.name)
        if is_link(info):
            raise OSError(errno.ELOOP, "Linked file")
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "Expected a regular file")
        return info
    except OSError as exc:
        raise _entry_error(exc, relative, label) from exc


def _same_file(expected: os.stat_result, current: os.stat_result) -> bool:
    return (
        os.path.samestat(expected, current)
        and not is_link(current)
        and stat.S_ISREG(current.st_mode)
        and (expected.st_size, expected.st_mtime_ns)
        == (current.st_size, current.st_mtime_ns)
    )


def _destination_exists(path: str) -> AudioError:
    return AudioError(
        ErrorCode.INVALID_PARAMS,
        f"Destination already exists: {path}",
        {"reason": "destination_exists", "path": path},
    )


def _path_length_error(error: OSError, path: str) -> AudioError | None:
    if error.errno == errno.ENAMETOOLONG or getattr(error, "winerror", None) == 206:
        return AudioError(
            ErrorCode.VALUE_OUT_OF_RANGE, f"asset path is too long: {path}"
        )
    return None


def _require_new_destination(anchor: DirectoryAnchor, name: str, path: str) -> None:
    try:
        anchor.stat(name)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise (
            _path_length_error(exc, path)
            or AudioError(
                ErrorCode.INTERNAL_ERROR, f"Could not inspect asset path: {path}"
            )
        ) from exc
    raise _destination_exists(path)


def _remove_stage(anchor: DirectoryAnchor, name: str, expected: os.stat_result) -> None:
    try:
        # POSIX stages live in a directory that protects their names from
        # other accounts. The check also detects known replacements.
        current = anchor.stat(name)
        if os.path.samestat(expected, current) and not is_link(current):
            anchor.unlink(name)
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning(
            "Could not clean owned audio staging file %s", anchor.path / name
        )


def _close_windows_stage(stage: WindowsStage) -> None:
    try:
        stage.close()
    except OSError:
        logger.warning("Could not clean owned audio staging handle", exc_info=True)


def _reserve_stage(parent: DirectoryAnchor, cleanup: ExitStack) -> _StageFile:
    for _ in range(8):
        # Hidden, non-audio staging files stay out of Godot's importer.
        name = f"{_STAGE_PREFIX}{secrets.token_hex(12)}.tmp"
        try:
            if os.name == "nt":
                from .windows_stage import WindowsStage

                windows = WindowsStage.open(parent.path, name)
                cleanup.callback(_close_windows_stage, windows)
                return _StageFile(parent, name, windows.fd, windows)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            fd = parent.open_file(name, flags)
        except FileExistsError:
            continue
        cleanup.callback(os.close, fd)
        cleanup.callback(_remove_stage, parent, name, os.fstat(fd))
        return _StageFile(parent, name, fd)
    raise OSError(errno.EEXIST, "Could not reserve a private audio staging file")


def _protected_stage(
    candidate: DirectoryAnchor,
    destination: DirectoryAnchor,
    cleanup: ExitStack,
    *,
    destination_mount: int | None = None,
) -> _StageFile | None:
    info = candidate.info
    if info.st_dev != destination.info.st_dev or info.st_uid not in {0, os.geteuid()}:
        return None
    # A trusted owner can protect stage names even in a shared sticky directory.
    if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and not info.st_mode & stat.S_ISVTX:
        return None
    # Bind mounts can share st_dev even though Linux forbids linking across them.
    if destination_mount is not None:
        candidate_mount = linux_mount_id(candidate.fd)
        if candidate_mount is not None and candidate_mount != destination_mount:
            return None
    try:
        return _reserve_stage(candidate, cleanup)
    except OSError as exc:
        if exc.errno not in {errno.EACCES, errno.EPERM, errno.EROFS}:
            raise
        return None


def _temporary_stage_paths() -> Iterator[Path]:
    # tempfile.gettempdir() may probe by creating and deleting files before
    # we have checked the directory's ownership and sharing permissions.
    configured = (
        tempfile.tempdir,
        *(os.getenv(name) for name in ("TMPDIR", "TEMP", "TMP")),
    )
    seen: set[Path] = set()
    for value in (*configured, "/tmp", "/var/tmp", "/usr/tmp"):
        if not value:
            continue
        path = Path(os.fsdecode(value))
        if not path.is_absolute():
            continue
        try:
            path = path.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if path not in seen:
            seen.add(path)
            yield path


def _new_stage(
    project: DirectoryAnchor, destination: DirectoryAnchor, cleanup: ExitStack
) -> _StageFile:
    if os.name == "nt":
        return _reserve_stage(destination, cleanup)

    stage = _protected_stage(destination, destination, cleanup)
    if stage is not None:
        return stage
    destination_mount = linux_mount_id(destination.fd)

    for ancestor in destination.path.relative_to(project.path).parents:
        with ExitStack() as attempt:
            try:
                candidate = project.child(ancestor) if ancestor.parts else project
            except OSError:
                continue
            if candidate is not project:
                attempt.callback(candidate.close)
            stage = _protected_stage(
                candidate, destination, attempt, destination_mount=destination_mount
            )
            if stage is not None:
                cleanup.callback(attempt.pop_all().close)
                return stage

    for path in _temporary_stage_paths():
        with ExitStack() as attempt:
            try:
                candidate = DirectoryAnchor.open(path)
            except OSError:
                continue
            attempt.callback(candidate.close)
            stage = _protected_stage(
                candidate, destination, attempt, destination_mount=destination_mount
            )
            if stage is not None:
                cleanup.callback(attempt.pop_all().close)
                return stage

    raise AudioError(
        ErrorCode.INTERNAL_ERROR,
        "No writable protected staging directory is available on the asset destination filesystem.",
        {"reason": "protected_staging_unavailable"},
    )


def _publication_path_changed(path: str, *, committed: bool = False) -> AudioError:
    return AudioError(
        ErrorCode.INVALID_PARAMS,
        (
            f"Could not verify the asset at its requested path after publication: {path}"
            if committed
            else f"The destination directory or staged file changed before publication: {path}"
        ),
        {
            "reason": "publication_path_changed",
            "path": path,
            "disk_committed": committed,
        },
    )


def _entry_exists(anchor: DirectoryAnchor, name: str) -> bool:
    try:
        anchor.stat(name)
        return True
    except OSError:
        return False


def _publish_asset(root: Path, destination: Path, clip: _StagedAsset) -> None:
    path = f"res://{destination.as_posix()}"
    anchor = clip.anchor
    stage = clip.stage
    try:
        current = _open_project_directory(
            root, destination.parent, label="Destination directory"
        )
    except AudioError as exc:
        raise _publication_path_changed(path) from exc
    try:
        with closing(current):
            staged_info = (
                os.fstat(stage.fd)
                if stage.windows is not None
                else stage.parent.stat(stage.name)
            )
            if not os.path.samestat(anchor.info, current.info) or not _same_file(
                clip.file_info, staged_info
            ):
                raise _publication_path_changed(path)
            if stage.windows is not None:
                stage.windows.publish(anchor.path / destination.name)
            else:
                anchor.publish(stage.name, destination.name, source=stage.parent)
    except (OSError, NotImplementedError) as exc:
        if isinstance(exc, FileExistsError) or _entry_exists(anchor, destination.name):
            raise _destination_exists(path) from exc
        if isinstance(exc, OSError):
            path_error = _path_length_error(exc, path)
            if path_error is not None:
                raise path_error from exc
        unsupported = (
            isinstance(exc, NotImplementedError)
            or getattr(exc, "errno", None) in _UNSUPPORTED_ERRNOS
            or (os.name != "nt" and getattr(exc, "errno", None) == errno.EPERM)
            or getattr(exc, "winerror", None) in {1, 17, 50}
        )
        reason = (
            "atomic_publish_unsupported" if unsupported else "atomic_publish_failed"
        )
        raise AudioError(
            ErrorCode.INTERNAL_ERROR,
            f"Could not publish the audio asset without replacing a file: {path}",
            {"reason": reason, "path": path},
        ) from exc
    # POSIX allows a held directory to be moved. Reopen the logical path
    # after publishing and verify both its directory and the published WAV.
    try:
        with closing(
            _open_project_directory(
                root, destination.parent, label="Destination directory"
            )
        ) as published:
            verified = os.path.samestat(anchor.info, published.info) and _same_file(
                clip.file_info, published.stat(destination.name)
            )
    except (AudioError, OSError) as exc:
        raise _publication_path_changed(path, committed=True) from exc
    if not verified:
        raise _publication_path_changed(path, committed=True)


def project_root(value: str) -> Path:
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise AudioError(
            ErrorCode.INVALID_PARAMS, "An absolute editor project root is required"
        )
    root = Path(value).resolve(strict=True)
    with closing(DirectoryAnchor.open(root)) as project:
        _regular_file_info(project, Path("project.godot"), "Project manifest")
    return root


@contextmanager
def read_asset(root: Path, source: Path) -> Iterator[BinaryIO]:
    """Keep the opened file and the named project entry consistent across the read."""
    with ExitStack() as stack:
        project = stack.enter_context(closing(DirectoryAnchor.open(root)))
        inputs = stack.enter_context(
            closing(
                _open_project_directory(
                    project, source.parent, label="Source directory"
                )
            )
        )
        expected = _regular_file_info(inputs, source, "Source asset")
        flags = (
            os.O_RDONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        stream = stack.enter_context(
            os.fdopen(inputs.open_file(source.name, flags), "rb")
        )
        if not _same_file(expected, os.fstat(stream.fileno())):
            raise AudioError(ErrorCode.INVALID_PARAMS, "Source changed before reading")
        yield stream
        with closing(
            _open_project_directory(root, source.parent, label="Source directory")
        ) as current:
            if (
                not os.path.samestat(inputs.info, current.info)
                or not _same_file(expected, os.fstat(stream.fileno()))
                or not _same_file(expected, current.stat(source.name))
            ):
                raise AudioError(
                    ErrorCode.INVALID_PARAMS, "Source changed while reading"
                )


def write_asset(
    root: Path, destination: Path, render: Callable[[BinaryIO], dict]
) -> dict:
    """Publish an owned stage without replacing an existing destination."""
    path = "res://" + destination.as_posix()
    with ExitStack() as cleanup:
        project = cleanup.enter_context(closing(DirectoryAnchor.open(root)))
        anchor = cleanup.enter_context(
            closing(
                _open_project_directory(
                    project, destination.parent, label="Destination directory"
                )
            )
        )
        _require_new_destination(anchor, destination.name, path)
        stage = _new_stage(project, anchor, cleanup)
        with os.fdopen(stage.fd, "wb", closefd=False) as out:
            metadata = render(out)
        asset = _StagedAsset(anchor, stage, os.fstat(stage.fd))
        _publish_asset(root, destination, asset)
    return {"path": path, "undoable": False, **metadata}
