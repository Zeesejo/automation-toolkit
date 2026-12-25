"""File Organizer: sorts files in a target folder by extension."""
import shutil
from pathlib import Path
from config import INBOX_FOLDER

EXTENSION_MAP = {
    "Images":     [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg", ".webp"],
    "Videos":     [".mp4", ".mov", ".avi", ".mkv", ".wmv"],
    "Documents":  [".pdf", ".docx", ".doc", ".txt", ".xlsx", ".pptx", ".csv"],
    "Code":       [".py", ".js", ".ts", ".html", ".css", ".json", ".yaml", ".yml"],
    "Archives":   [".zip", ".tar", ".gz", ".rar", ".7z"],
    "Audio":      [".mp3", ".wav", ".flac", ".aac"],
}

def _move_without_overwrite(source: Path, dest_dir: Path) -> Path:
    """Reserve a new name exclusively, then copy before removing the source."""
    number = 0
    while True:
        name = source.name if number == 0 else f"{source.stem} ({number}){source.suffix}"
        destination = dest_dir / name
        number += 1
        if destination.exists() or destination.is_symlink():
            continue
        try:
            target = destination.open("xb")
        except FileExistsError:
            # Another writer claimed this name since the existence check.
            continue
        try:
            with target, source.open("rb") as original:
                shutil.copyfileobj(original, target)
            shutil.copystat(source, destination)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        # If removing the original fails, keep both complete copies and let
        # the caller report the failure rather than risk losing either file.
        source.unlink()
        return destination


def organize_folder(folder_path: str = INBOX_FOLDER, *, console=None):
    if console is None:
        from rich.console import Console

        console = Console()
    folder = Path(folder_path)
    if not folder.exists():
        folder.mkdir(parents=True)
        console.print(f"[yellow]Created folder:[/yellow] {folder.resolve()}")
        console.print("[dim]Drop files into the 'inbox' folder and re-run to organize them.[/dim]")
        return

    moved = 0
    skipped = 0
    root = folder.resolve()
    for file in list(folder.iterdir()):
        if file.is_symlink():
            console.print(f"  [yellow]Skipped symbolic link:[/yellow] {file.name}")
            skipped += 1
            continue
        if file.is_file():
            category = "Others"
            for cat, exts in EXTENSION_MAP.items():
                if file.suffix.lower() in exts:
                    category = cat
                    break
            dest_dir = folder / category
            try:
                dest_dir.mkdir(exist_ok=True)
                if dest_dir.is_symlink() or dest_dir.resolve() != root / category:
                    raise OSError("Category is a link or redirects outside the expected path.")
                destination = _move_without_overwrite(file, dest_dir)
            except OSError as exc:
                console.print(f"  [yellow]Could not organize {file.name}:[/yellow] {exc}")
                skipped += 1
                continue
            console.print(f"  [green]Moved[/green] {file.name} → {category}/{destination.name}")
            moved += 1

    if moved == 0 and skipped == 0:
        console.print("[dim]No files to organize.[/dim]")
    elif moved:
        console.print(f"[bold green]✔ Organized {moved} file(s).[/bold green]")
    if skipped:
        console.print(f"[yellow]Skipped or could not organize {skipped} item(s). Check the messages above.[/yellow]")

