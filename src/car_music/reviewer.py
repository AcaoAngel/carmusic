"""
Interactive review session for files that couldn't be auto-tagged.

When `cm tag` can't confidently identify a file, it moves it to .review/
along with a JSON sidecar file containing any partial candidates found.

Running `cm review` starts an interactive session that walks you through
each unresolved file one by one. For each file you see:
    - The original filename (often enough to recognize the song)
    - Any candidates found during automatic identification (with confidence %)
    - Options to pick a candidate, enter details manually, skip, or delete

After you make a choice, the file gets fully tagged and moved to the library.

Usage:
    cm review             # Start the interactive session
    cm review --dry-run   # Just list what's in the queue (no prompts)

Tips:
    - If you recognize the song from the filename, pick the matching candidate
      or enter manually — it only takes a few seconds per file.
    - If you're not sure, press [s] to skip and come back later.
    - If the file is a duplicate or you don't want it, press [d] to delete.
    - The confidence % next to each candidate shows how sure the system was.
      Anything above 70% is generally correct.
"""

from __future__ import annotations

import json
from pathlib import Path

from car_music.config import Config
from car_music.models import TrackMetadata
from car_music.musicbrainz import fetch_cover_art
from car_music.tagger import apply_and_move


def run_review(config: Config, dry_run: bool = False) -> None:
    """
    Start an interactive session to resolve files in the review queue.

    Walks through every .mp3 file in .review/ one at a time, showing
    candidates and prompting for a decision.

    In dry-run mode, just lists the files without prompting.

    Args:
        config: Loaded configuration.
        dry_run: If True, list files without starting an interactive session.

    Example:
        run_review(config)              # Full interactive session
        run_review(config, dry_run=True)  # Just show the queue
    """
    review_files = sorted(config.review_path.glob("*.mp3"))

    if not review_files:
        print("Review queue is empty — nothing to resolve.")
        return

    print(f"\n{len(review_files)} file(s) in the review queue.\n")

    if dry_run:
        for f in review_files:
            json_path = config.review_path / (f.stem + ".json")
            data = _load_review_data(json_path)
            candidate_count = len(data.get("candidates", []))
            hint = data.get("filename_hint", f.stem)
            print(f"  • {f.name}")
            print(f"    Hint: {hint}")
            print(f"    Candidates found: {candidate_count}")
        return

    resolved = 0
    for i, audio_file in enumerate(review_files, start=1):
        json_path = config.review_path / (audio_file.stem + ".json")
        review_data = _load_review_data(json_path)
        candidates = _load_candidates(review_data)

        print(f"\n{'━' * 60}")
        print(f"[{i}/{len(review_files)}] {audio_file.name}")
        print(f"Filename hint: {review_data.get('filename_hint', audio_file.stem)}")

        _show_candidates(candidates)

        choice = _prompt_choice(len(candidates))

        if choice == "skip":
            print("Skipped — file stays in review queue.")
            continue

        if choice == "delete":
            if _confirm("Delete this file permanently? This cannot be undone."):
                audio_file.unlink()
                if json_path.exists():
                    json_path.unlink()
                print("Deleted.")
            else:
                print("Cancelled — file kept in review queue.")
            continue

        # Get the metadata to apply
        if choice == "manual":
            meta = _get_manual_input()
        else:
            # User picked a numbered candidate (0-indexed)
            meta = candidates[choice]
            # Fetch cover art now if not already embedded
            if not meta.cover_art and meta.mb_release_id:
                print("  Fetching cover art...")
                meta.cover_art = fetch_cover_art(meta.mb_release_id)

        # Write tags and move to library
        result = apply_and_move(audio_file, meta, config)

        if result.status == "tagged":
            lib_rel = result.file.relative_to(config.library_path)
            print(f"  ✓ Moved to library: {lib_rel}")
            if json_path.exists():
                json_path.unlink()
            resolved += 1
        else:
            print(f"  ✗ Error: {result.error}")

    print(f"\n{'─' * 60}")
    remaining = len(review_files) - resolved
    print(f"Session complete — {resolved} resolved, {remaining} remaining in queue.")


def _show_candidates(candidates: list[TrackMetadata]) -> None:
    """
    Print the list of candidates for a file in a readable format.

    Shows artist, title, album, year, source, and confidence for each.
    If there are no candidates, prints a message explaining that.

    Args:
        candidates: List of TrackMetadata candidates to display.
    """
    if not candidates:
        print("\nNo candidates found by automatic identification.")
        print("You'll need to enter the details manually.")
        return

    print("\nCandidates found:")
    for i, c in enumerate(candidates, start=1):
        year_str = f" ({c.year})" if c.year else ""
        album_str = f" · {c.album}{year_str}" if c.album else ""
        source_label = {
            "acoustid": "AcoustID fingerprint",
            "musicbrainz_text": "MusicBrainz text search",
            "ai": "AI-assisted search",
            "embedded": "Embedded tags",
            "manual": "Manual entry",
        }.get(c.source, c.source)

        print(f"  [{i}] {c.artist} — {c.title}{album_str}")
        print(f"       Source: {source_label}  |  Confidence: {c.confidence:.0%}")


def _prompt_choice(num_candidates: int) -> int | str:
    """
    Prompt the user to pick an action for the current file.

    Options:
        1..N  — Pick a numbered candidate from the list
        m     — Enter metadata manually
        s     — Skip this file (leave it in the review queue)
        d     — Delete this file permanently

    Args:
        num_candidates: Number of candidates available to pick from.

    Returns:
        An int (0-based index) for a candidate pick, or "manual", "skip", "delete".
    """
    options_str = "/".join(str(i) for i in range(1, num_candidates + 1))
    parts = []
    if options_str:
        parts.append(f"[{options_str}] pick candidate")
    parts.append("[m] enter manually")
    parts.append("[s] skip")
    parts.append("[d] delete")

    print("\n" + "  ·  ".join(parts))

    while True:
        raw = input("Your choice: ").strip().lower()

        if raw in ("s", "skip"):
            return "skip"
        if raw in ("d", "delete"):
            return "delete"
        if raw in ("m", "manual"):
            return "manual"
        if raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < num_candidates:
                return idx

        if num_candidates > 0:
            print(f"Enter a number (1–{num_candidates}), m, s, or d.")
        else:
            print("Enter m (manual), s (skip), or d (delete).")


def _get_manual_input() -> TrackMetadata:
    """
    Prompt the user to type in the track metadata manually.

    All required fields (title, artist, album) must be filled in.
    Optional fields (album artist, track number, year, genre) can be
    left blank to use defaults.

    Returns:
        TrackMetadata filled in with user-provided values.
    """
    print("\nEnter track details (press Enter to skip optional fields):\n")

    title = _prompt_required("Title")
    artist = _prompt_required("Artist")
    album = _prompt_required("Album")
    album_artist = input(f"Album Artist [default: same as artist — {artist}]: ").strip()
    album_artist = album_artist or artist

    track_raw = input("Track number [default: 0]: ").strip()
    track_number = int(track_raw) if track_raw.isdigit() else 0

    year_raw = input("Year (4 digits, optional): ").strip()
    year = int(year_raw) if year_raw.isdigit() and len(year_raw) == 4 else None

    genre = input("Genre (optional): ").strip() or None

    return TrackMetadata(
        title=title,
        artist=artist,
        album_artist=album_artist,
        album=album,
        track_number=track_number,
        year=year,
        genre=genre,
        confidence=1.0,
        source="manual",
    )


def _prompt_required(field: str) -> str:
    """
    Prompt for a required field, re-asking until the user provides a value.

    Args:
        field: Field name to show in the prompt (e.g. "Title").

    Returns:
        Non-empty string entered by the user.
    """
    while True:
        value = input(f"{field}: ").strip()
        if value:
            return value
        print(f"  {field} is required — please enter a value.")


def _confirm(message: str) -> bool:
    """
    Ask a yes/no question. Only 'y' or 'yes' (case-insensitive) returns True.

    Args:
        message: The question to ask.

    Returns:
        True if the user answered yes, False otherwise.
    """
    answer = input(f"{message} [y/N]: ").strip().lower()
    return answer in ("y", "yes")


def _load_review_data(json_path: Path) -> dict:
    """
    Load the review sidecar JSON file for a file in .review/.

    Returns an empty dict if the file doesn't exist or contains invalid JSON.

    Args:
        json_path: Path to the .json file alongside the .mp3.

    Returns:
        Parsed JSON data as a dict, or empty dict on any failure.
    """
    if not json_path.exists():
        return {}
    try:
        return json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _load_candidates(review_data: dict) -> list[TrackMetadata]:
    """
    Reconstruct TrackMetadata objects from the review JSON's candidates list.

    Silently skips any malformed candidate entries.

    Args:
        review_data: Parsed review JSON dict (from _load_review_data).

    Returns:
        List of TrackMetadata objects, one per valid candidate in the JSON.
    """
    candidates = []
    for c in review_data.get("candidates", []):
        try:
            candidates.append(
                TrackMetadata(
                    title=c.get("title", ""),
                    artist=c.get("artist", ""),
                    album_artist=c.get("album_artist", ""),
                    album=c.get("album", ""),
                    track_number=c.get("track_number", 0),
                    year=c.get("year"),
                    genre=c.get("genre"),
                    confidence=c.get("confidence", 0.0),
                    source=c.get("source", "unknown"),
                    mb_recording_id=c.get("mb_recording_id"),
                    mb_release_id=c.get("mb_release_id"),
                )
            )
        except (KeyError, TypeError):
            continue
    return candidates
