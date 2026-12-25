"""Auto-backup: zips source folders and saves timestamped archives."""
import os
import zipfile
from datetime import datetime
from pathlib import Path
from rich.console import Console
from rich.prompt import Prompt, Confirm
from rich.table import Table
from rich import box
from config import BACKUP_SOURCES, BACKUP_DEST, BACKUP_KEEP
from modules.backup_storage import create_archive, prune_archives
from modules.config_storage import update_config_file

console = Console()

def _zip_folder(src: Path, dest_dir: Path) -> Path:
    return create_archive(src, dest_dir)

def _prune_old_backups(dest_dir: Path, source: Path, protected: Path):
    """Keep only the N most recent backups for a given source."""
    for oldest in prune_archives(dest_dir, source, BACKUP_KEEP, protected=protected):
        console.print(f"  [dim]Pruned old backup: {oldest.name}[/dim]")

def run_backup(sources=None):
    dest = Path(BACKUP_DEST)

    targets = BACKUP_SOURCES if sources is None else sources
    if not targets:
        console.print("[yellow]No backup sources configured. Edit BACKUP_SOURCES in config.py[/yellow]")
        return
    if type(BACKUP_KEEP) is not int or BACKUP_KEEP < 1:
        console.print("[red]BACKUP_KEEP must be a positive integer.[/red]")
        return

    total_size = 0
    backed_up  = []

    for src_str in targets:
        src = Path(src_str)
        if not src.exists():
            console.print(f"  [yellow]Skipping (not found): {src}[/yellow]")
            continue
        console.print(f"  [cyan]Backing up:[/cyan] {src} ...")
        try:
            zip_path = _zip_folder(src, dest)
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            console.print(f"  [red]Backup failed for {src}:[/red] {exc}")
            continue
        size_kb  = zip_path.stat().st_size / 1024
        total_size += size_kb
        backed_up.append((src.name, zip_path.name, f"{size_kb:.1f} KB"))
        try:
            _prune_old_backups(dest, src, zip_path)
        except OSError as exc:
            console.print(f"  [yellow]Backup saved, but old backups could not be pruned:[/yellow] {exc}")

    if backed_up:
        table = Table(box=box.SIMPLE, show_header=True, header_style="bold magenta")
        table.add_column("Source",   style="cyan")
        table.add_column("Archive",  style="white")
        table.add_column("Size",     style="green")
        for row in backed_up:
            table.add_row(*row)
        console.print(table)
        console.print(f"[bold green]  Backup complete! {len(backed_up)} archive(s), {total_size:.1f} KB total -> {dest.resolve()}[/bold green]")
    else:
        console.print("[yellow]Nothing was backed up.[/yellow]")

def show_backups():
    dest = Path(BACKUP_DEST)
    if not dest.exists():
        console.print("[yellow]No backups directory yet.[/yellow]")
        return
    archives = sorted(dest.glob("*.zip"), key=os.path.getmtime, reverse=True)
    if not archives:
        console.print("[yellow]No backup archives found.[/yellow]")
        return
    table = Table(title=f"Backups in {dest}", box=box.ROUNDED, header_style="bold magenta")
    table.add_column("Archive",  style="cyan")
    table.add_column("Size",     style="green")
    table.add_column("Modified", style="white")
    for a in archives:
        mtime = datetime.fromtimestamp(a.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        size  = f"{a.stat().st_size/1024:.1f} KB"
        table.add_row(a.name, size, mtime)
    console.print(table)

def add_source_interactive():
    path = Prompt.ask("Enter the full path to the folder/file you want to back up").strip()
    if not path:
        console.print("[red]Please enter a path.[/red]")
        return
    src = Path(path)
    if not src.exists():
        console.print(f"[red]Path does not exist: {src}[/red]")
        return

    import config
    if path in config.BACKUP_SOURCES:
        console.print("[yellow]Already in backup sources.[/yellow]")
        return
    sources = [*config.BACKUP_SOURCES, path]
    try:
        update_config_file(config.__file__, {"BACKUP_SOURCES": sources})
    except (OSError, ValueError, SyntaxError) as exc:
        console.print(f"[red]Config was not saved:[/red] {exc}")
        return
    # Keep the list object used by run_backup and the menu up to date.
    config.BACKUP_SOURCES[:] = sources
    console.print(f"[green]Added '{src}' to backup sources.[/green]")
