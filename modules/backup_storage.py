"""Filesystem-only backup creation and retention, usable without the CLI."""

import hashlib
import os
import re
import stat
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path


def _source_key(source: Path) -> str:
    resolved = source.resolve()
    label = re.sub(r"[^A-Za-z0-9_-]+", "_", resolved.name).strip("_-")[:48]
    identity = os.path.normcase(str(resolved)).encode("utf-8", errors="surrogatepass")
    digest = hashlib.sha256(identity).hexdigest()[:20]
    return f"{label or 'backup'}_{digest}"


def _raise_walk_error(error: OSError) -> None:
    raise error


def _write_source(archive: zipfile.ZipFile, source: Path) -> None:
    root_name = source.name or "root"
    if source.is_file():
        archive.write(source, root_name)
        return
    for folder, directories, filenames in os.walk(source, onerror=_raise_walk_error):
        current = Path(folder)
        # Do not traverse source links, including redirected directory paths.
        directories[:] = sorted(
            name for name in directories
            if not (current / name).is_symlink()
            and (current / name).resolve() == current / name
        )
        archive.write(current, str(Path(root_name) / current.relative_to(source)))
        for name in sorted(filenames):
            path = current / name
            if not path.is_symlink() and stat.S_ISREG(path.stat().st_mode):
                archive.write(path, str(Path(root_name) / path.relative_to(source)))


def create_archive(source: Path, destination: Path) -> Path:
    """Write and CRC-check a unique archive before exposing it as a ZIP."""
    source = Path(source)
    if source.is_symlink():
        raise ValueError("A backup source must not be a symbolic link.")
    source = source.resolve(strict=True)
    destination = Path(destination).resolve()
    if not (source.is_file() or source.is_dir()):
        raise ValueError("A backup source must be a regular file or directory.")
    if source.is_dir() and (source == destination or source in destination.parents):
        raise ValueError("The backup destination must be outside the source directory.")
    destination.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    # tempfile chooses an exclusive, random path even for simultaneous backups
    # of the same source. The file is closed before ZipFile opens it on Windows.
    with tempfile.NamedTemporaryFile(
        dir=destination,
        prefix=f"{_source_key(source)}_{timestamp}_",
        suffix=".part",
        delete=False,
    ) as handle:
        temporary = Path(handle.name)
    finished = temporary.with_suffix(".zip")
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            _write_source(archive, source)
        with zipfile.ZipFile(temporary, "r") as archive:
            bad_member = archive.testzip()
            if bad_member is not None:
                raise OSError(f"Archive CRC check failed for {bad_member}")
        if finished.exists() or finished.is_symlink():
            raise FileExistsError(f"Archive already exists: {finished.name}")
        temporary.replace(finished)
    finally:
        temporary.unlink(missing_ok=True)
    return finished


def prune_archives(
    destination: Path, source: Path, keep: int, *, protected: Path | None = None
) -> list[Path]:
    """Limit only this source's identified archives; never prune legacy ZIPs."""
    if type(keep) is not int or keep < 1:
        raise ValueError("BACKUP_KEEP must be a positive integer.")
    # Keep returned archive paths consistent with create_archive, including
    # Windows short-path aliases (e.g. the runner's temporary directory).
    destination = Path(destination).resolve()
    key = _source_key(Path(source))
    pattern = re.compile(
        rf"{re.escape(key)}_\d{{8}}_\d{{6}}_\d{{6}}_[a-zA-Z0-9_]+\.zip"
    )
    existing = [
        path for path in destination.iterdir()
        if pattern.fullmatch(path.name) and not path.is_symlink() and path.is_file()
    ]
    protected = Path(protected).resolve() if protected is not None else None
    existing.sort(
        key=lambda path: (path.resolve() == protected, path.stat().st_mtime_ns, path.name),
        reverse=True,
    )
    removed = []
    for path in existing[keep:]:
        path.unlink()
        removed.append(path)
    return removed
