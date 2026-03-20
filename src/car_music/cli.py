"""
car_music command-line interface — the `cm` command.

This is the entry point. Every command you run starts here.

Available commands:
    cm download [url]      Download music from YouTube
    cm import <folder>     Import existing MP3 files into staging
    cm tag [--ai]          Identify and tag files in staging, move to library
    cm sync <path>         Copy library to USB drive
    cm review              Interactively resolve untagged files
    cm status              Show library state and config warnings

Run `cm --help` for a summary, or `cm <command> --help` for full help.

Quick start (first time):
    1. Run `cm status` — it creates your config file and shows setup warnings
    2. Open ~/.config/car_music/config.toml and add your AcoustID API key
    3. Add YouTube URLs to queue.txt, then run `cm download`
    4. Run `cm tag` to identify and move files to your library
    5. Run `cm sync /media/you/USB_DRIVE` to copy to the car USB
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from car_music.config import load_config


def main() -> None:
    """
    Entry point for the `cm` command.

    Parses the command-line arguments, loads the config, and dispatches
    to the appropriate module.
    """
    parser = argparse.ArgumentParser(
        prog="cm",
        description="Manage music for your car USB drive.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_EPILOG,
    )
    parser.add_argument("--version", action="version", version="car_music 0.1.0")

    subparsers = parser.add_subparsers(dest="command", metavar="command")
    subparsers.required = True

    # ── download ──────────────────────────────────────────────────────────────
    download_p = subparsers.add_parser(
        "download",
        help="Download music from YouTube",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Download music from YouTube as MP3 (320kbps).\n"
            "Supports single videos, full playlists, and channel URLs.\n\n"
            "If no URL is given, reads from your queue.txt file and downloads\n"
            "every URL in it. Add URLs to queue.txt one per line.\n\n"
            "Downloaded files land in .staging/ and are ready for `cm tag`.\n"
            "Failed downloads are logged to failed_downloads.log.\n\n"
            "Examples:\n"
            "  cm download https://youtube.com/watch?v=abc123\n"
            "  cm download https://youtube.com/playlist?list=PLxxx\n"
            "  cm download        # processes all URLs in queue.txt"
        ),
    )
    download_p.add_argument(
        "url",
        nargs="?",
        help="YouTube URL to download. Leave empty to process queue.txt.",
    )

    # ── import ────────────────────────────────────────────────────────────────
    subparsers.add_parser(
        "import",
        help="Import existing MP3 files into staging",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Copy MP3 files from any folder into .staging/ for tagging.\n"
            "Searches the folder and all its subfolders.\n"
            "Original files are never modified or deleted.\n\n"
            "After importing, run `cm tag` to identify and tag the files.\n\n"
            "Examples:\n"
            "  cm import /media/usb/MUSIC\n"
            "  cm import ~/Downloads/new_music\n"
            "  cm import /path/to/any/folder"
        ),
    ).add_argument(
        "folder",
        nargs="?",
        help="Folder containing MP3 files to import. Omit to pick from connected devices.",
    )

    # ── tag ───────────────────────────────────────────────────────────────────
    tag_p = subparsers.add_parser(
        "tag",
        help="Identify and tag files in staging, move to library",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Run the full identification pipeline on all files in .staging/.\n\n"
            "For each file, tries these steps in order:\n"
            "  1. Check existing embedded tags (fast, reliable for YouTube Music)\n"
            "  2. AcoustID audio fingerprinting (requires AcoustID key in config)\n"
            "  3. MusicBrainz text search (uses filename as a hint)\n"
            "  4. AI filename parsing + retry  (requires --ai flag, off by default)\n"
            "  5. Sends to .review/ if all steps fail\n\n"
            "Successfully identified files are tagged and moved to the library.\n"
            "Unidentified files go to .review/ — run `cm review` to handle them.\n\n"
            "Examples:\n"
            "  cm tag          # Standard run\n"
            "  cm tag --ai     # Enable AI fallback for tricky filenames"
        ),
    )
    tag_p.add_argument(
        "--ai",
        action="store_true",
        default=False,
        help=(
            "Use the Claude AI as a last resort for files that can't be identified. "
            "Requires an Anthropic API key in config.toml. "
            "Off by default to avoid unnecessary API costs — run `cm status` first "
            "to see how many files would need it."
        ),
    )

    # ── sync ──────────────────────────────────────────────────────────────────
    sync_p = subparsers.add_parser(
        "sync",
        help="Copy library to USB drive",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Mirror your music library to a USB drive.\n"
            "Only copies new or changed files — skips files already on the USB.\n\n"
            "How to find your USB path:\n"
            "  Plug in the USB, then run:  lsblk\n"
            "  Or check:                   ls /media/$USER/\n\n"
            "Removes files from USB that are no longer in your library (default).\n"
            "Use --no-clean to keep old files on the USB instead.\n\n"
            "Examples:\n"
            "  cm sync /media/angel/CAR_USB\n"
            "  cm sync /media/angel/CAR_USB --no-clean"
        ),
    )
    sync_p.add_argument(
        "path",
        nargs="?",
        help="Mount point of the USB drive. Omit to pick from connected devices.",
    )
    sync_p.add_argument(
        "--no-clean",
        action="store_false",
        dest="clean",
        help="Keep files on USB even if they no longer exist in the library.",
    )

    # ── review ────────────────────────────────────────────────────────────────
    review_p = subparsers.add_parser(
        "review",
        help="Interactively resolve files that couldn't be auto-tagged",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Start an interactive session to resolve unidentified files.\n\n"
            "For each file you'll see the candidates found automatically\n"
            "and you can:\n"
            "  [1..N]  Pick a candidate from the list\n"
            "  [m]     Enter the details manually (takes ~10 seconds per file)\n"
            "  [s]     Skip this file and come back to it later\n"
            "  [d]     Delete the file (for duplicates or unwanted tracks)\n\n"
            "Examples:\n"
            "  cm review           # Interactive session\n"
            "  cm review --dry-run # Just list what's in the queue"
        ),
    )
    review_p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="List files in the review queue without starting an interactive session.",
    )

    # ── playlist ──────────────────────────────────────────────────────────────
    subparsers.add_parser(
        "playlist",
        help="Create and manage playlists",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Interactively create and manage .m3u playlists.\n\n"
            "Playlists are synced to your USB root automatically when you\n"
            "run `cm sync`, so the car can read them.\n\n"
            "In the add-songs flow:\n"
            "  [1-N]   Add that song to the playlist\n"
            "  [m]     Load the next page of results\n"
            "  [p]     Go back to the previous page\n"
            "  [/rock] Search for 'rock' (any text after /)\n"
            "  [b]     Back to the playlist view\n\n"
            "Recommendations are based on the genre, artist, and album of\n"
            "songs already in the playlist — each dimension weighted equally.\n\n"
            "Examples:\n"
            "  cm playlist"
        ),
    )

    # ── status ────────────────────────────────────────────────────────────────
    subparsers.add_parser(
        "status",
        help="Show library state and configuration warnings",
        description=(
            "Show a summary of your music library:\n"
            "  - How many files are in the library (fully tagged)\n"
            "  - How many are in staging (waiting to be tagged)\n"
            "  - How many are in review (waiting for manual resolution)\n\n"
            "Also shows warnings if any required configuration is missing\n"
            "(like the AcoustID API key).\n\n"
            "Good command to run first when something seems off."
        ),
    )

    # ── parse and dispatch ────────────────────────────────────────────────────
    args = parser.parse_args()
    config = load_config()
    config.ensure_dirs()

    if args.command == "download":
        from car_music.downloader import download_queue, download_single

        if args.url:
            result = download_single(args.url, config)
        else:
            result = download_queue(config)

        print(f"\nDownloaded {len(result.downloaded)} file(s)")
        if result.failed:
            print(f"{len(result.failed)} failed — see: {config.failed_log}")
        if result.downloaded:
            print("Run `cm tag` to identify and tag the downloaded files.")

    elif args.command == "import":
        from car_music.importer import import_folder

        chosen = Path(args.folder).expanduser() if args.folder else _pick_device("import")
        if chosen is None:
            sys.exit(0)
        try:
            result = import_folder(chosen, config)
        except (FileNotFoundError, NotADirectoryError) as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)

        print(f"\nImported {len(result.imported)} file(s) to staging")
        if result.skipped:
            print(f"Skipped  {len(result.skipped)} (already in staging)")
        if result.errors:
            print(f"Errors   {len(result.errors)} (check output above)")
        if result.imported:
            print("Run `cm tag` to identify and tag the imported files.")

    elif args.command == "tag":
        from car_music.tagger import tag_staging

        tag_staging(config, use_ai=args.ai)

    elif args.command == "sync":
        from car_music.syncer import sync_to_usb

        chosen = Path(args.path).expanduser() if args.path else _pick_device("sync")
        if chosen is None:
            sys.exit(0)
        try:
            result = sync_to_usb(chosen, config, clean=args.clean)
        except FileNotFoundError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)

        print(f"\nSync complete — {len(result.copied)} copied, {len(result.skipped)} skipped", end="")
        if result.deleted:
            print(f", {len(result.deleted)} deleted", end="")
        print()

    elif args.command == "review":
        from car_music.reviewer import run_review

        run_review(config, dry_run=args.dry_run)

    elif args.command == "playlist":
        from car_music.playlist import run_playlist

        run_playlist(config)

    elif args.command == "status":
        _show_status(config)


def _pick_device(purpose: str) -> Path | None:
    """
    Interactively select an external device or enter a path manually.

    Scans common Linux mount points for connected devices, shows each
    with its name and storage info, and lets the user pick one or type
    a path manually.

    Args:
        purpose: "import" or "sync" — shown in the prompt header.

    Returns:
        Selected Path, or None if the user cancelled.
    """
    devices = _detect_devices()

    print(f"\nSelect a device to {purpose}:")
    print("─" * 50)

    if devices:
        for i, (name, path, total, free) in enumerate(devices, 1):
            total_str = _fmt_size(total)
            free_str = _fmt_size(free)
            print(f"  [{i}] {name:<20} {total_str} total  {free_str} free")
            print(f"      {path}")
    else:
        print("  No external devices detected.")

    print("\n  [p] Enter path manually")
    print("  [q] Cancel")

    while True:
        raw = input("\nYour choice: ").strip().lower()

        if raw in ("q", "quit"):
            return None

        if raw in ("p", "path"):
            entered = input("Path: ").strip()
            if entered:
                return Path(entered).expanduser()
            print("  No path entered.")
            continue

        if raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < len(devices):
                _, path, _, _ = devices[idx]
                return path

        print("  Enter a number, [p] for manual path, or [q] to cancel.")


def _detect_devices() -> list[tuple[str, Path, int, int]]:
    """
    Scan common Linux mount points for connected external devices.

    Checks /media/$USER/, /media/, and /mnt/ for mounted directories.

    Returns:
        List of (name, path, total_bytes, free_bytes), sorted by name.
    """
    user = os.environ.get("USER", Path.home().name)
    roots = [Path(f"/media/{user}"), Path("/media"), Path("/mnt")]
    seen: set[Path] = set()
    devices: list[tuple[str, Path, int, int]] = []

    root_dev = Path("/").stat().st_dev

    for root in roots:
        if not root.exists():
            continue
        for entry in sorted(root.iterdir()):
            if not entry.is_dir() or entry in seen:
                continue
            # Skip the user subfolder itself (e.g. /media/angel) — only its children
            if entry == Path(f"/media/{user}"):
                continue
            try:
                # Exclude entries on the root filesystem (internal disks)
                if entry.stat().st_dev == root_dev:
                    continue
                usage = shutil.disk_usage(entry)
                devices.append((entry.name, entry, usage.total, usage.free))
                seen.add(entry)
            except (PermissionError, OSError):
                pass

    return devices


def _fmt_size(n: int) -> str:
    """Format a byte count as a human-readable string (GB or MB)."""
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.1f} GB"
    return f"{n / 1_000_000:.0f} MB"


def _show_status(config) -> None:
    """
    Print a summary of the current music library state.

    Shows file counts for: library (done), staging (waiting to tag),
    and review (waiting for manual resolution).

    Also checks for common configuration problems and prints warnings
    with instructions on how to fix them.
    """
    def count_mp3s(path: Path) -> int:
        if not path.exists():
            return 0
        return sum(1 for _ in path.rglob("*.mp3"))

    staging_count = count_mp3s(config.staging_path)
    review_count = count_mp3s(config.review_path)

    # Library count excludes .staging and .review subdirectories
    total_count = count_mp3s(config.library_path)
    library_count = total_count - staging_count - review_count

    print("\ncar_music status")
    print("─" * 50)
    print(f"  Library   {library_count:>5} files  {config.library_path}")
    print(f"  Staging   {staging_count:>5} files  run `cm tag` to process")
    print(f"  Review    {review_count:>5} files  run `cm review` to resolve")
    print("─" * 50)

    # Configuration warnings
    warnings = []

    if not config.acoustid_key:
        warnings.append(
            "AcoustID key not set — audio fingerprinting is disabled.\n"
            "  Get a free key at: https://acoustid.biz/login\n"
            "  Then add it to:    ~/.config/car_music/config.toml"
        )

    if not config.queue_file.exists():
        warnings.append(
            f"Queue file not found: {config.queue_file}\n"
            "  It will be created automatically when you run `cm download`."
        )

    if warnings:
        print()
        for w in warnings:
            print(f"⚠  {w}")

    if not warnings:
        print("\nConfiguration looks good.")

    if staging_count > 0:
        print(f"\n→ {staging_count} file(s) ready to tag. Run: cm tag")
    if review_count > 0:
        print(f"→ {review_count} file(s) need review. Run: cm review")


_EPILOG = """\
Typical workflow:
  1. Add YouTube URLs to queue.txt, then: cm download
     OR import existing files:            cm import /path/to/folder
  2. Tag everything:                      cm tag
  3. Resolve what couldn't be auto-tagged: cm review
  4. Create playlists (optional):         cm playlist
  5. Copy to car USB:                     cm sync /media/you/USB_DRIVE

Config: ~/.config/car_music/config.toml
"""

if __name__ == "__main__":
    main()
