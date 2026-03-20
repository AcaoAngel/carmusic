"""
Import existing music files into the staging area for tagging.

Use this when you already have MP3 files on your computer, USB drive, or
anywhere else, and you want to add them to your car music library.

Files are COPIED (not moved) — your originals are never touched or deleted.
After importing, run `cm tag` to identify and tag the files.

Supported formats: MP3 only (other formats are skipped with a warning).
The import scans subfolders too, so you can point it at a whole music folder.

Usage:
    cm import /path/to/folder          # Import all MP3s from a folder
    cm import /media/usb/MUSIC         # Import from a USB drive
    cm import ~/Downloads/new_music    # Import from Downloads
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from car_music.config import Config


@dataclass
class ImportResult:
    """
    The outcome of importing files from a folder.

    Attributes:
        imported: Files successfully copied into .staging/.
        skipped: Files that were not copied (already in staging, or wrong format).
        errors: Files that failed to copy, paired with the error message.
    """

    imported: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    errors: list[tuple[Path, str]] = field(default_factory=list)


def import_folder(folder: Path, config: Config) -> ImportResult:
    """
    Copy all MP3 files from a folder (including subfolders) into .staging/.

    Scans the given folder recursively. Files already in staging with the
    same name are skipped. Non-MP3 files are skipped with a notice.
    Original files are never modified or deleted.

    Args:
        folder: Path to the folder containing music files to import.
        config: Loaded configuration.

    Returns:
        ImportResult with counts of what was imported, skipped, and failed.

    Raises:
        FileNotFoundError: If the given folder does not exist.

    Example:
        result = import_folder(Path("/media/usb/MUSIC"), config)
        print(f"Imported {len(result.imported)} new files")
        print(f"Skipped  {len(result.skipped)} already in staging")
    """
    if not folder.exists():
        raise FileNotFoundError(f"Folder not found: {folder}")

    if not folder.is_dir():
        raise NotADirectoryError(f"Not a folder: {folder}")

    result = ImportResult()

    # Find all MP3 files (case-insensitive — handles both .mp3 and .MP3)
    all_files = list(folder.rglob("*"))
    mp3_files = [f for f in all_files if f.is_file() and f.suffix.lower() == ".mp3"]
    other_audio = [
        f for f in all_files
        if f.is_file() and f.suffix.lower() in (".flac", ".wav", ".aac", ".m4a", ".ogg", ".wma")
    ]

    if not mp3_files and not other_audio:
        print(f"No music files found in {folder}")
        return result

    if other_audio:
        print(f"Note: {len(other_audio)} non-MP3 file(s) found and skipped:")
        for f in other_audio[:5]:  # Show at most 5 to avoid flooding the output
            print(f"  (skipped) {f.name}")
        if len(other_audio) > 5:
            print(f"  ... and {len(other_audio) - 5} more")
        print("Only MP3 files are supported.\n")

    if not mp3_files:
        return result

    print(f"Found {len(mp3_files)} MP3 file(s) in {folder}")

    for source_file in sorted(mp3_files):
        try:
            dest = _destination(source_file, config.staging_path)

            if dest.exists():
                print(f"  skip  {source_file.name}  (already in staging)")
                result.skipped.append(source_file)
                continue

            shutil.copy2(source_file, dest)
            print(f"  copy  {source_file.name}")
            result.imported.append(dest)

        except OSError as e:
            print(f"  fail  {source_file.name}: {e}")
            result.errors.append((source_file, str(e)))

    return result


def _destination(source: Path, staging: Path) -> Path:
    """
    Compute the destination path in .staging/ for a source file.

    Normalizes the filename to remove characters that cause problems on
    some filesystems (especially USB drives formatted as FAT32).

    Args:
        source: The original file being imported.
        staging: The .staging/ directory path.

    Returns:
        Full destination path inside staging/.

    Example:
        >>> _destination(Path("/usb/Celia Cruz: Quimbara?.mp3"), Path("/music/.staging"))
        Path("/music/.staging/Celia Cruz_ Quimbara_.mp3")
    """
    clean_name = normalize_filename(source.stem) + source.suffix.lower()
    return staging / clean_name


def normalize_filename(name: str) -> str:
    """
    Clean a filename so it works on all filesystems (including USB FAT32 drives).

    Replaces characters that are illegal on Windows/FAT32 with underscores.
    Collapses multiple spaces into one. Strips leading/trailing whitespace.

    Characters replaced: \\ / : * ? " < > |

    Args:
        name: Filename stem (without extension) to clean.

    Returns:
        Cleaned filename stem safe for all filesystems.

    Example:
        >>> normalize_filename("Artist: Song?? (feat. Other*)")
        "Artist_ Song__ (feat. Other_)"
    """
    illegal = r'\/:*?"<>|'
    for char in illegal:
        name = name.replace(char, "_")

    # Collapse multiple spaces
    while "  " in name:
        name = name.replace("  ", " ")

    return name.strip()
