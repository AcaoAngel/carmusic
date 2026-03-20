"""
Sync the music library to a USB drive.

Copies all tagged files from your library to the USB drive, maintaining
the same Artist / Album / Track folder structure. Files already on the
USB that are up to date are skipped to make syncing fast.

The BMW 530 2010 iDrive reads both the folder structure and the embedded
ID3 tags, letting you browse by Artist, Album, or All Tracks on the display.

Usage:
    cm sync /media/yourname/USB_DRIVE_NAME

How to find your USB drive path on Linux:
    Plug in the USB, then run:  lsblk
    Or check:                   ls /media/$USER/
    It usually appears as:      /media/angel/USB_DRIVE_NAME

Files on the USB that no longer exist in the library are deleted by default,
keeping the USB an exact mirror. Use --no-clean to suppress this and only
add/update files without removing anything.

Recommendation for the car USB:
    Format the USB as FAT32 or exFAT. The BMW 530 2010 iDrive is
    known to work well with both. Avoid NTFS.
"""

from __future__ import annotations

import shutil
import unicodedata
from pathlib import Path

from mutagen.id3 import ID3, ID3NoHeaderError, TYER

from car_music.config import Config
from car_music.models import SyncResult


def sync_to_usb(usb_path: Path, config: Config, clean: bool = True) -> SyncResult:
    """
    Mirror the music library to a USB drive.

    Scans the library for all tagged MP3 files and copies any that are
    new or changed to the USB. Skips files already present and unchanged
    (checked by modification time).

    Each file copied to the USB is stripped of embedded cover art and its
    text tags are re-encoded as Latin-1. The BMW CCC iDrive 2010 only parses
    Latin-1 ID3 text frames; UTF-16 causes all metadata to appear blank.
    Cover art is never displayed by the CCC and makes the ID3 block 100–700 KB
    larger per file, slowing down the library scan dramatically.

    Args:
        usb_path: Mount point of the USB drive (e.g. /media/angel/CAR_USB).
        config: Loaded configuration.
        clean: If True, delete files from USB that no longer exist in the
            library. Also removes empty directories left behind. Default False.

    Returns:
        SyncResult with lists of copied, skipped, and deleted files.

    Raises:
        FileNotFoundError: If usb_path does not exist (drive not mounted).

    Example:
        result = sync_to_usb(Path("/media/angel/CAR_USB"), config)
        print(f"Copied  {len(result.copied)} new files")
        print(f"Skipped {len(result.skipped)} unchanged files")
    """
    if not usb_path.exists():
        raise FileNotFoundError(
            f"USB path not found: {usb_path}\n"
            "Make sure the USB drive is plugged in and mounted.\n"
            "Check available drives with: lsblk"
        )

    # Collect all MP3s in the library, excluding hidden directories (.staging, .review)
    all_mp3s = config.library_path.rglob("*.mp3")
    library_files = [
        f for f in all_mp3s
        if not any(part.startswith(".") for part in f.relative_to(config.library_path).parts)
    ]

    if not library_files:
        print("Library is empty. Run `cm tag` to add files first.")
        return SyncResult()

    print(f"Syncing {len(library_files)} file(s) to {usb_path}...\n")

    result = SyncResult()

    for lib_file in sorted(library_files):
        relative = lib_file.relative_to(config.library_path)
        usb_file = usb_path / relative

        if _is_up_to_date(lib_file, usb_file):
            result.skipped.append(usb_file)
            continue

        usb_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(lib_file, usb_file)
        _prepare_for_car(usb_file)
        print(f"  copy  {relative}")
        result.copied.append(usb_file)

    if clean:
        print("\nCleaning USB (removing files no longer in library)...")
        result.deleted = _clean_usb(usb_path, config.library_path)

    _sync_playlists(config.playlists_path, usb_path)

    return result


def _is_up_to_date(source: Path, dest: Path) -> bool:
    """
    Check if a USB file is already in sync with the library file.

    A file is considered up to date when both conditions hold:
      1. The ID3 block is small (≤ 10 KB), meaning cover art has been stripped.
         If it's larger, the file was synced with the old code and needs
         re-preparation even if the modification time looks current.
      2. The USB file's mtime is >= the library file's mtime. After copy +
         prepare, the USB file's mtime is "now", always newer than the library.
         If the library file is later re-tagged, its mtime advances past the
         USB copy's mtime, triggering a fresh copy.

    If the destination doesn't exist at all, returns False (needs copying).

    Args:
        source: The file in the library.
        dest: The corresponding file on the USB drive.

    Returns:
        True if dest exists, has been prepared (small ID3 block), and is current.
    """
    if not dest.exists():
        return False
    if _has_apic(dest):
        return False  # Cover art still present — needs preparation
    return source.stat().st_mtime <= dest.stat().st_mtime


def _has_apic(path: Path) -> bool:
    """
    Return True if the file's ID3 block contains an APIC (cover art) frame.

    Reads only the ID3 block (not the audio data) to scan for the APIC
    frame identifier. After stripping, the ID3 block is typically ~13 KB
    (mutagen preserves padding); with cover art it's 100 KB – 1 MB.
    Either way, only the ID3 portion is read, not the full MP3 audio.
    """
    try:
        with open(path, "rb") as f:
            header = f.read(10)
            if header[:3] != b"ID3":
                return False
            s = header[6:10]
            id3_size = (
                (s[0] & 0x7F) << 21
                | (s[1] & 0x7F) << 14
                | (s[2] & 0x7F) << 7
                | (s[3] & 0x7F)
            )
            return b"APIC" in f.read(id3_size)
    except OSError:
        return False


def _to_latin1(text: str) -> str:
    """
    Convert a Unicode string to Latin-1, replacing common non-Latin-1 chars
    with ASCII equivalents and dropping anything else.
    """
    replacements = {
        "\u2018": "'",   # left single quotation mark
        "\u2019": "'",   # right single quotation mark
        "\u201c": '"',   # left double quotation mark
        "\u201d": '"',   # right double quotation mark
        "\u2026": "...", # ellipsis
        "\u2013": "-",   # en dash
        "\u2014": "-",   # em dash
        "\u2015": "-",   # horizontal bar
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    text = unicodedata.normalize("NFC", text)
    return text.encode("latin-1", errors="ignore").decode("latin-1")


def _prepare_for_car(path: Path) -> None:
    """
    Strip APIC (cover art) frames and convert all text to Latin-1.

    BMW CCC iDrive 2010 issues:
    - Only parses Latin-1 (enc=0) text frames; UTF-16 causes metadata to
      appear blank even though the ID3v2.3 spec allows UTF-16.
    - Does not display embedded cover art at all (uses folder.jpg instead),
      but still has to seek past each APIC frame during library indexing.
      A 500 KB APIC × 980 files = 490 MB of data to skip — causing the
      "long loading time" and often incomplete metadata indexing.
    """
    try:
        tags = ID3(str(path))
    except (ID3NoHeaderError, Exception):
        return

    changed = False

    # Remove all cover art frames
    for key in [k for k in tags.keys() if k.startswith("APIC")]:
        del tags[key]
        changed = True

    # Fix year tag: mutagen reads TYER frames as TDRC internally, then writes
    # TDRC back on save — even with v2_version=3. BMW CCC only understands TYER.
    # Deleting TDRC and inserting a fresh TYER frame forces mutagen to write TYER.
    year_frame = tags.get("TDRC") or tags.get("TYER")
    if year_frame:
        year_str = str(year_frame)[:4]
        if year_str.isdigit():
            tags.pop("TDRC", None)
            tags.pop("TYER", None)
            tags["TYER"] = TYER(encoding=0, text=year_str)
            changed = True

    # Convert all text frames to Latin-1
    for frame in tags.values():
        if not hasattr(frame, "encoding"):
            continue
        if frame.encoding == 0:
            continue  # Already Latin-1

        if hasattr(frame, "text"):
            frame.text = [_to_latin1(str(t)) for t in frame.text]
        if hasattr(frame, "desc") and isinstance(frame.desc, str):
            frame.desc = _to_latin1(frame.desc)
        frame.encoding = 0
        changed = True

    if changed:
        tags.save(str(path), v2_version=3)


def _sync_playlists(playlists_path: Path, usb_path: Path) -> None:
    """
    Copy all .m3u files from .playlists/ to the USB root.

    Playlists store paths relative to the library root, which matches the
    folder structure sync copies to the USB — so no path rewriting needed.

    Args:
        playlists_path: The .playlists/ directory inside the library.
        usb_path: Root of the USB drive.
    """
    if not playlists_path.exists():
        return

    m3u_files = list(playlists_path.glob("*.m3u"))
    if not m3u_files:
        return

    print(f"\nSyncing {len(m3u_files)} playlist(s)...")
    for src in m3u_files:
        dest = usb_path / src.name
        shutil.copy2(src, dest)
        print(f"  playlist  {src.name}")


def _clean_usb(usb_path: Path, library_path: Path) -> list[Path]:
    """
    Delete MP3 files from the USB that no longer exist in the library.

    After deleting files, also removes any directories that are now empty.
    Only touches .mp3 files — does not delete anything else on the USB.

    Args:
        usb_path: Root of the USB drive.
        library_path: Root of the local music library.

    Returns:
        List of file paths that were deleted from the USB.
    """
    deleted = []

    usb_mp3s = [f for f in usb_path.rglob("*.mp3") if not f.name.startswith(".")]
    for usb_file in usb_mp3s:
        relative = usb_file.relative_to(usb_path)
        lib_file = library_path / relative
        if not lib_file.exists():
            usb_file.unlink()
            print(f"  del   {relative}")
            deleted.append(usb_file)

    # Remove directories that are now empty (deepest first)
    for dir_path in sorted(usb_path.rglob("*"), reverse=True):
        if dir_path.is_dir() and not any(dir_path.iterdir()):
            dir_path.rmdir()

    return deleted
