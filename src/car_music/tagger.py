"""
The main tagging engine — identifies songs and writes ID3 tags to MP3 files.

For each file in .staging/, this module runs a chain of identification methods,
from most to least reliable, until it finds a confident match:

    Step 1 — Existing embedded tags
        If the file already has complete, high-confidence tags (e.g. from a
        YouTube Music "Topic" channel download), use them directly.

    Step 2 — AcoustID audio fingerprinting
        Analyze the audio content (like Shazam) and match against 70M+ recordings.
        Most reliable method for identifying music from its sound.

    Step 3 — MusicBrainz text search
        Use the filename to search MusicBrainz by text.
        Less reliable, but works when fingerprinting doesn't.

    Step 4 — AI filename parsing + retry (optional, off by default)
        Ask Claude to parse the messy filename into structured artist/title,
        then retry MusicBrainz with the cleaner input.
        Enable with: cm tag --ai

    Step 5 — Review queue
        If all above fail, move the file to .review/ with any partial candidates
        saved in a JSON file. Run `cm review` to resolve these manually.

Once identified, files are:
    - Tagged with full ID3v2.3 tags (title, artist, album, track #, year, cover art)
    - Renamed to: "01 - Track Title.mp3"
    - Moved to: Library / Artist / Album (Year) / 01 - Track Title.mp3

ID3v2.3 is used instead of v2.4 for maximum compatibility with the
BMW 530 2010 iDrive and other older car stereo systems.

Run with:
    cm tag          # Standard run
    cm tag --ai     # Enable AI fallback for hard-to-identify files
"""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path

from mutagen.id3 import (
    APIC,
    ID3,
    TALB,
    TIT2,
    TPE1,
    TPE2,
    TRCK,
    TXXX,
    TYER,
    TCON,
    ID3NoHeaderError,
)

from car_music.ai_parser import parse_filename_with_ai
from car_music.config import Config
from car_music.fingerprint import AcoustIDAPIError, fingerprint_file
from car_music.models import TagResult, TrackMetadata
from car_music.musicbrainz import fetch_cover_art, lookup_by_recording_id, search_by_text


def tag_staging(config: Config, use_ai: bool = False) -> list[TagResult]:
    """
    Tag all MP3 files currently in .staging/.

    Runs the full identification pipeline on each file. Files that are
    successfully identified get moved to the main library. Files that
    can't be identified go to .review/.

    Prints a one-line summary at the end showing how many were tagged
    vs sent to review.

    Args:
        config: Loaded configuration.
        use_ai: If True, use Claude AI as a last resort. Requires an
            Anthropic API key in config.toml. Default is False.

    Returns:
        List of TagResult, one per file processed.

    Example:
        results = tag_staging(config, use_ai=False)
        tagged = [r for r in results if r.status == "tagged"]
        print(f"{len(tagged)} files added to library")
    """
    staging_files = sorted(
        list(config.staging_path.glob("*.mp3"))
        + list(config.staging_path.glob("*.MP3"))
    )

    if not staging_files:
        print("Nothing in staging. Run `cm download` or `cm import` first.")
        return []

    print(f"Tagging {len(staging_files)} file(s) in staging...\n")

    results = []
    skip_fingerprinting = False
    for file in staging_files:
        print(f"→ {file.name}")
        try:
            result = tag_file(file, config, use_ai=use_ai, skip_fingerprinting=skip_fingerprinting)
        except AcoustIDAPIError as e:
            is_network = "NameResolution" in str(e) or "Max retries" in str(e) or "ConnectionError" in str(e)
            print(f"\n  ✗ AcoustID error: {e}")
            if is_network:
                print("  This looks like a network issue — check your internet connection.")
            else:
                print("  If this is an API key error, fix it in ~/.config/car_music/config.toml")

            print("\n  [r] Retry this file")
            print("  [c] Continue without fingerprinting (text search only, less accurate)")
            print("  [s] Stop")

            while True:
                choice = input("  Choice [r/c/s]: ").strip().lower()
                if choice in ("r", "retry"):
                    try:
                        result = tag_file(file, config, use_ai=use_ai, skip_fingerprinting=False)
                        break
                    except AcoustIDAPIError as retry_e:
                        print(f"  ✗ Still failing: {retry_e}")
                        print("  [r] Retry again  [c] Continue without fingerprinting  [s] Stop")
                elif choice in ("c", "continue"):
                    skip_fingerprinting = True
                    result = tag_file(file, config, use_ai=use_ai, skip_fingerprinting=True)
                    break
                elif choice in ("s", "stop"):
                    print("Stopped. Run `cm tag` again to resume.")
                    _print_summary(results)
                    return results
        results.append(result)

        if result.status == "tagged":
            lib_rel = result.file.relative_to(config.library_path)
            print(f"  ✓ Tagged → {lib_rel}")
        elif result.status == "review":
            print("  ? Sent to review — run `cm review` to resolve")
        else:
            print(f"  ✗ Error: {result.error}")

    _print_summary(results)
    return results


def tag_file(file: Path, config: Config, use_ai: bool = False, skip_fingerprinting: bool = False) -> TagResult:
    """
    Run the full identification pipeline on a single MP3 file.

    Tries each step in order, stopping as soon as it finds a confident match.
    Steps 0 and 1 use already-available metadata; steps 2–4 do network lookups.

    Args:
        file: Path to the MP3 file (typically in .staging/).
        config: Loaded configuration.
        use_ai: Whether to try the AI fallback if other methods fail.
        skip_fingerprinting: Skip AcoustID even if a key is configured.

    Returns:
        TagResult indicating what happened to the file.
    """
    candidates: list[TrackMetadata] = []

    # Load all sidecar data and embedded tags once up front.
    user_meta = _load_user_meta(file)
    yt_meta = _load_yt_info(file)
    embedded = _read_existing_tags(file)

    def _finalize(meta: TrackMetadata) -> TagResult:
        """
        Apply final overrides, then move the file to the library.

        Called by every successful identification step instead of calling
        apply_and_move directly, so overrides are always applied consistently.

        - Track number fallback: if the pipeline found track_number=0 but the
          embedded tags (from yt-dlp/YouTube Music) have a valid number, use it.
        - User metadata: fields from queue.txt annotations win over everything.
        """
        if meta.track_number == 0 and embedded and embedded.track_number > 0:
            # Only use the embedded track number if it's plausible — i.e. it
            # fits within the album's total tracks. If it doesn't, the number
            # is almost certainly a playlist position (yt-dlp embeds TRCK as
            # the playlist index), not a real album track number.
            fits = meta.total_tracks is None or embedded.track_number <= meta.total_tracks
            if fits:
                meta.track_number = embedded.track_number
                if meta.total_tracks is None:
                    meta.total_tracks = embedded.total_tracks

        if user_meta.get("artist"):
            meta.artist = user_meta["artist"]
            meta.album_artist = user_meta["artist"]
        if user_meta.get("genre"):
            meta.genre = user_meta["genre"]
        if user_meta.get("album"):
            meta.album = user_meta["album"]

        _cleanup_sidecars(file)
        return apply_and_move(file, meta, config)

    # ── Step 0: Sidecar metadata (yt-dlp info.json + user queue annotations) ──
    # yt-dlp's info.json separates the real artist from the uploader/channel.
    # This is the most reliable source for YouTube Music downloads, where the
    # filename artist is the channel name (e.g. "이수호") not the real artist.
    yt_artist = yt_meta.get("artist")
    yt_uploader = yt_meta.get("uploader")
    has_real_yt_artist = bool(yt_artist and yt_artist != yt_uploader)

    if (has_real_yt_artist or user_meta) and embedded and embedded.title:
        resolved_artist = (
            user_meta.get("artist")
            or (yt_artist if has_real_yt_artist else embedded.artist)
        )
        candidate = TrackMetadata(
            title=yt_meta.get("track") or embedded.title,
            artist=resolved_artist,
            album_artist=resolved_artist,
            album=user_meta.get("album") or embedded.album or yt_meta.get("album") or "",
            track_number=embedded.track_number,
            total_tracks=embedded.total_tracks,
            year=embedded.year or yt_meta.get("release_year"),
            genre=user_meta.get("genre") or embedded.genre,
            confidence=0.9,
            source="sidecar",
        )
        if candidate.is_complete():
            if not user_meta.get("artist") and _artist_is_suspicious(candidate.artist):
                # Artist string looks like it contains legal/real names — don't
                # auto-tag. Fall through so fingerprinting can try with a clean
                # MusicBrainz credited-as name, or the file goes to review.
                print(
                    f"  [step 0] Suspicious artist string ({candidate.artist!r})"
                    " — skipping auto-tag, will fingerprint instead"
                )
            else:
                source_label = "user queue annotation" if user_meta.get("artist") else "yt-dlp info"
                print(f"  [step 0] Using {source_label}: {candidate.artist} — {candidate.title}")
                return _finalize(candidate)

    # ── Step 1: Check existing embedded tags ──────────────────────────────────
    if embedded and embedded.is_complete() and embedded.confidence >= 0.8:
        print("  [step 1] Existing tags are complete and high-confidence — using them")
        if not embedded.cover_art and embedded.mb_release_id:
            embedded.cover_art = fetch_cover_art(embedded.mb_release_id)
        return _finalize(embedded)

    # Derive artist hint for steps 2–3.
    # Priority: queue annotation > yt-dlp info > filename parsing.
    # Suspicious strings (legal names mixed in) are discarded rather than used
    # as a hint — a bad hint is worse than no hint because it lets wrong matches
    # through the artist filter.
    _, filename_artist = _parse_filename_hint(file.stem)
    _yt_hint = yt_artist if has_real_yt_artist and not _artist_is_suspicious(yt_artist or "") else None
    _fn_hint = filename_artist if filename_artist and not _artist_is_suspicious(filename_artist) else None
    artist_hint = user_meta.get("artist") or _yt_hint or _fn_hint

    # ── Step 2: AcoustID fingerprinting ───────────────────────────────────────
    if config.acoustid_key and not skip_fingerprinting:
        print("  [step 2] Fingerprinting audio with AcoustID...")
        fp_result = fingerprint_file(file, config.acoustid_key)

        if fp_result:
            print(f"  [step 2] Best match confidence: {fp_result.confidence:.0%}")

            # Iterate through all results above the threshold, preferring the one
            # whose artist matches the hint. Covers and wrong releases are
            # rejected even at high confidence if the artist doesn't agree.
            for confidence, recording_id, acoustid_artist in fp_result.all_results:
                if confidence < config.acoustid_threshold:
                    break

                meta = lookup_by_recording_id(recording_id)
                if not meta:
                    continue

                meta.confidence = confidence

                if not meta.is_complete():
                    candidates.append(meta)
                    continue

                if _script_mismatch(file.stem, meta.artist):
                    print(
                        f"  [step 2] Skipping '{meta.artist}' — script mismatch"
                        f" with filename '{file.stem}'"
                    )
                    candidates.append(meta)
                    continue

                if not artist_hint:
                    # No artist to validate against — title-only match is too
                    # ambiguous to auto-accept. Keep as candidate for review.
                    print(
                        f"  [step 2] No artist hint — keeping '{meta.artist}' as"
                        " candidate only (needs manual review)"
                    )
                    candidates.append(meta)
                    continue

                if not _artist_matches(meta.artist, artist_hint):
                    print(
                        f"  [step 2] Skipping '{meta.artist}' — doesn't match"
                        f" artist hint '{artist_hint}'"
                    )
                    candidates.append(meta)
                    continue

                # Confidence and artist both agree — accept.
                if not meta.cover_art and meta.mb_release_id:
                    print("  [step 2] Fetching cover art...")
                    meta.cover_art = fetch_cover_art(meta.mb_release_id)
                return _finalize(meta)

            if not candidates:
                print("  [step 2] No fingerprint match found")
            else:
                print(
                    f"  [step 2] {len(candidates)} candidate(s) found but artist"
                    " unconfirmed — trying text search"
                )
        else:
            print("  [step 2] No fingerprint match found")
    else:
        print("  [step 2] Skipped — no AcoustID key in config")

    # ── Step 3: MusicBrainz text search ───────────────────────────────────────
    print("  [step 3] Searching MusicBrainz by filename...")
    title_hint, _ = _parse_filename_hint(file.stem)
    title_hint = yt_meta.get("track") or title_hint  # prefer yt-dlp track title

    if title_hint:
        mb_candidates = search_by_text(title_hint, artist=artist_hint)
        if mb_candidates:
            best = mb_candidates[0]
            candidates.extend(mb_candidates)
            print(f"  [step 3] Best text match: {best.confidence:.0%} confident")

            if best.confidence >= config.musicbrainz_threshold and best.is_complete():
                if not artist_hint:
                    print(
                        f"  [step 3] No artist hint — keeping '{best.artist}' as"
                        " candidate only (needs manual review)"
                    )
                else:
                    if not best.cover_art and best.mb_release_id:
                        print("  [step 3] Fetching cover art...")
                        best.cover_art = fetch_cover_art(best.mb_release_id)
                    return _finalize(best)
        else:
            print("  [step 3] No text search results")
    else:
        print(f"  [step 3] Could not extract title from filename: {file.stem!r}")

    # ── Step 4: AI filename parsing + retry ───────────────────────────────────
    if use_ai and config.anthropic_key:
        print("  [step 4] Trying AI filename parsing...")
        ai_info = parse_filename_with_ai(file.stem, config.anthropic_key)

        if ai_info and ai_info.title and ai_info.artist:
            print(f"  [step 4] AI suggests: {ai_info.artist} — {ai_info.title}")

            # Retry MusicBrainz with the AI-cleaned input
            ai_candidates = search_by_text(ai_info.title, artist=ai_info.artist)
            if ai_candidates:
                best = ai_candidates[0]
                for c in ai_candidates:
                    c.source = "ai"
                candidates.extend(ai_candidates)
                print(f"  [step 4] Best AI-assisted match: {best.confidence:.0%}")

                if best.confidence >= config.musicbrainz_threshold and best.is_complete():
                    if not best.cover_art and best.mb_release_id:
                        best.cover_art = fetch_cover_art(best.mb_release_id)
                    return _finalize(best)
        else:
            print("  [step 4] AI could not parse a useful artist/title from filename")
    elif use_ai and not config.anthropic_key:
        print("  [step 4] Skipped — no Anthropic API key in config")

    # ── Step 5: Send to review queue ─────────────────────────────────────────
    print("  [step 5] Sending to review queue")
    video_id = _read_video_id(file)
    _cleanup_sidecars(file)
    _send_to_review(file, candidates, config)
    if video_id:
        _update_library_index(video_id, config.review_path / file.name, config)
    return TagResult(file=config.review_path / file.name, status="review", candidates=candidates)


def apply_and_move(file: Path, meta: TrackMetadata, config: Config) -> TagResult:
    """
    Write ID3 tags to a file and move it to its final place in the library.

    This is the final step after a successful identification. It:
        1. Writes all ID3v2.3 tags (title, artist, album, track #, year, cover art)
        2. Computes the destination path: Artist / Album (Year) / Track - Title.mp3
        3. Creates the destination directory if it doesn't exist
        4. Moves the file from .staging/ (or .review/) to the library

    Args:
        file: Path to the MP3 file to tag and move.
        meta: The metadata to write into the file.
        config: Loaded configuration (to find the library path).

    Returns:
        TagResult with status="tagged" and the new file path, or
        TagResult with status="error" if something went wrong.

    Example:
        # After a successful AcoustID match:
        result = apply_and_move(staging_file, metadata, config)
        if result.status == "tagged":
            print(f"Moved to: {result.file}")
    """
    try:
        video_id = _read_video_id(file)
        _write_id3_tags(file, meta, original_name=file.stem)
        dest = _library_path(meta, config)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(file), dest)
        if video_id:
            _update_library_index(video_id, dest, config)
        return TagResult(file=dest, status="tagged", metadata=meta)
    except Exception as e:
        return TagResult(file=file, status="error", error=str(e))


def _to_latin1(text: str) -> str:
    """
    Convert a Unicode string to Latin-1, replacing common non-Latin-1 chars
    with ASCII equivalents and dropping anything else.

    BMW CCC iDrive (2010) only reliably parses Latin-1 (ISO-8859-1) encoded
    ID3 text frames. UTF-16 frames are technically valid in ID3v2.3 but cause
    the CCC to display nothing for the entire file.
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
    # NFC normalization ensures composed forms (handles combining characters)
    text = unicodedata.normalize("NFC", text)
    return text.encode("latin-1", errors="ignore").decode("latin-1")


def _write_id3_tags(file: Path, meta: TrackMetadata, original_name: str = "") -> None:
    """
    Write ID3v2.3 tags to an MP3 file.

    Creates a completely fresh ID3 header — does NOT modify existing tags.
    This is critical for BMW CCC iDrive compatibility: yt-dlp writes ID3v2.4
    frames (TDRC, TSSE, multiple TXXX) that confuse older car stereo parsers
    when mixed into a v2.3 file. Starting fresh guarantees a clean v2.3 file
    with only the frames we explicitly write.

    Uses TYER for year (ID3v2.3) instead of TDRC (ID3v2.4).
    Uses Latin-1 encoding (encoding=0) for all text frames — BMW CCC 2010
    only reliably parses Latin-1; UTF-16 causes metadata to appear blank.

    Args:
        file: Path to the MP3 file to tag.
        meta: All the metadata to write.
        original_name: Original staging filename stem, stored as a custom
            TXXX:CAR_MUSIC_SOURCE tag for traceability and manual re-tagging.
    """
    # Preserve existing cover art if we don't have one from MusicBrainz.
    # Do this before creating the fresh tag object.
    existing_apic: APIC | None = None
    if not meta.cover_art:
        try:
            old_tags = ID3(str(file))
            for key, frame in old_tags.items():
                if key.startswith("APIC"):
                    existing_apic = frame
                    break
        except (ID3NoHeaderError, Exception):
            pass

    # Start completely fresh — no leftover yt-dlp ID3v2.4 frames survive.
    tags = ID3()

    # encoding=0 is Latin-1 (ISO-8859-1) — required for BMW CCC iDrive 2010.
    # UTF-16 (encoding=1/3) is valid per ID3v2.3 spec but not parsed by CCC.
    tags["TIT2"] = TIT2(encoding=0, text=_to_latin1(meta.title))
    tags["TPE1"] = TPE1(encoding=0, text=_to_latin1(meta.artist))
    tags["TPE2"] = TPE2(encoding=0, text=_to_latin1(meta.album_artist))
    tags["TALB"] = TALB(encoding=0, text=_to_latin1(meta.album))

    # Track number: "5" or "5/12" (track / total)
    track_str = str(meta.track_number)
    if meta.total_tracks:
        track_str += f"/{meta.total_tracks}"
    tags["TRCK"] = TRCK(encoding=0, text=track_str)

    # TYER is the ID3v2.3 year tag (ID3v2.4 uses TDRC — not read by older stereos)
    if meta.year:
        tags["TYER"] = TYER(encoding=0, text=str(meta.year))

    if meta.genre:
        tags["TCON"] = TCON(encoding=0, text=_to_latin1(meta.genre))

    if original_name:
        tags["TXXX:CAR_MUSIC_SOURCE"] = TXXX(
            encoding=0, desc="CAR_MUSIC_SOURCE", text=_to_latin1(original_name)
        )

    if meta.cover_art:
        tags["APIC:Cover"] = APIC(
            encoding=0,
            mime="image/jpeg",
            type=3,  # type=3 means "front cover"
            desc="Cover",
            data=meta.cover_art,
        )
    elif existing_apic:
        tags["APIC:Cover"] = existing_apic

    # Save as ID3v2.3 for car stereo compatibility
    tags.save(str(file), v2_version=3)


def _library_path(meta: TrackMetadata, config: Config) -> Path:
    """
    Compute the final destination path for a tagged file.

    Format: Library / Artist / Album (Year) / 01 - Track Title.mp3

    All path components are sanitized so they work on FAT32 USB drives
    (replaces characters like : / ? * " with underscores).

    Args:
        meta: The metadata for the track.
        config: Loaded configuration (to find library root).

    Returns:
        Full destination path inside the library.

    Example:
        # For Celia Cruz - Quimbara (track 5, album "Celia & Johnny", 1974):
        # ~/Music/CarMusic/Celia Cruz/Celia & Johnny (1974)/05 - Quimbara.mp3
    """
    artist_dir = _safe_name(meta.album_artist or meta.artist)
    album_dir = _safe_name(meta.album)
    if meta.year:
        album_dir += f" ({meta.year})"

    track_num = str(meta.track_number).zfill(2)  # "5" → "05"
    filename = f"{track_num} - {_safe_name(meta.title)}.mp3"

    return config.library_path / artist_dir / album_dir / filename


def _send_to_review(file: Path, candidates: list[TrackMetadata], config: Config) -> None:
    """
    Move a file to .review/ and save its candidates to a JSON sidecar file.

    The JSON is later read by `cm review` to present options to the user.
    The JSON contains the filename hint and all partial matches found,
    so the user has context when deciding what to do.

    Args:
        file: The unidentified MP3 file (in .staging/).
        candidates: Any partial matches found during identification attempts.
        config: Loaded configuration.
    """
    dest = config.review_path / file.name
    shutil.move(str(file), dest)

    review_data = {
        "file": file.name,
        "staged_at": datetime.now().isoformat(),
        "filename_hint": file.stem,
        "candidates": [_metadata_to_dict(c) for c in candidates],
    }

    json_path = config.review_path / (file.stem + ".json")
    json_path.write_text(json.dumps(review_data, indent=2, ensure_ascii=False), encoding="utf-8")


def _read_existing_tags(file: Path) -> TrackMetadata | None:
    """
    Read whatever ID3 tags are already embedded in a file.

    Returns None if the file has no tags or lacks both title and artist.

    Assigns higher confidence (0.85) if the tags appear to come from a
    YouTube Music / "Artist - Topic" channel, which produces clean metadata.
    Regular YouTube uploads get lower confidence (0.45).

    Args:
        file: Path to the MP3 file.

    Returns:
        TrackMetadata from existing tags, or None if tags are missing/incomplete.
    """
    try:
        tags = ID3(str(file))
    except (ID3NoHeaderError, Exception):
        return None

    title = _tag_str(tags, "TIT2")
    artist = _tag_str(tags, "TPE1")

    if not title or not artist:
        return None

    album = _tag_str(tags, "TALB")
    album_artist = _tag_str(tags, "TPE2") or artist
    year = _parse_year_tag(_tag_str(tags, "TYER") or _tag_str(tags, "TDRC"))
    track_number, total_tracks = _parse_trck(_tag_str(tags, "TRCK") or "0")
    genre = _tag_str(tags, "TCON") or None

    # YouTube Music "Topic" channels embed clean, structured metadata.
    # yt-dlp writes the source URL across several COMM frames; iterate all of
    # them because the key varies (e.g. "COMM:ID3v1 Comment:eng" not "COMM::eng").
    comment = ""
    for key in tags.keys():
        if key.startswith("COMM"):
            comment = str(tags[key])
            break
    is_music_source = "music.youtube.com" in comment or "- Topic" in comment
    confidence = 0.85 if is_music_source else 0.45

    return TrackMetadata(
        title=title,
        artist=artist,
        album_artist=album_artist,
        album=album,
        track_number=track_number,
        total_tracks=total_tracks,
        year=year,
        genre=genre,
        confidence=confidence,
        source="embedded",
    )


def _parse_filename_hint(stem: str) -> tuple[str, str | None]:
    """
    Try to split a filename into (title, artist) using common separators.

    Handles formats like:
        "Celia Cruz - Quimbara"          → ("Quimbara", "Celia Cruz")
        "Celia Cruz – Quimbara"          → ("Quimbara", "Celia Cruz")
        "Quimbara Celia Cruz Official"   → ("Quimbara Celia Cruz Official", None)

    Also strips common YouTube noise words (Official, Video, HD, etc.)
    from both the artist and title before returning.

    Args:
        stem: Filename without extension.

    Returns:
        Tuple of (title, artist_or_None). Title is always returned;
        artist is None if no separator was found.
    """
    for sep in (" - ", " – ", " — "):
        if sep in stem:
            parts = stem.split(sep, 1)
            artist = _strip_noise(parts[0])
            title = _strip_noise(parts[1])
            return title, artist

    # No separator found — treat the whole filename as the title
    return _strip_noise(stem), None


def _strip_noise(text: str) -> str:
    """
    Remove common YouTube title noise from a string.

    Removes patterns like "(Official Video)", "[HD]", "(Remastered 2019)",
    "1080p", "feat.", etc., so the remaining text is closer to the real title.

    Args:
        text: Input string (partial filename or title).

    Returns:
        Cleaned string.
    """
    noise_patterns = [
        r"\(official[^)]*\)",
        r"\[official[^]]*\]",
        r"\(lyrics[^)]*\)",
        r"\[lyrics[^]]*\]",
        r"\(audio[^)]*\)",
        r"\[audio[^]]*\]",
        r"\(video[^)]*\)",
        r"\[video[^]]*\]",
        r"\(hd\)",
        r"\[hd\]",
        r"\(hq\)",
        r"\[hq\]",
        r"\(remaster[^)]*\)",
        r"\[remaster[^]]*\]",
        r"\d{3,4}p",  # resolution like 1080p, 720p
        r"\bfeat\.?\b",
        r"\bft\.?\b",
    ]
    result = text
    for pattern in noise_patterns:
        result = re.sub(pattern, "", result, flags=re.IGNORECASE)

    # Clean up leftover punctuation and whitespace
    return result.strip(" -–—[]()_")


def _safe_name(name: str) -> str:
    """
    Replace filesystem-illegal characters in a path component.

    Replaces characters that are illegal on FAT32 (USB drives) and Windows.
    Also strips leading/trailing spaces and dots.

    Args:
        name: Directory or filename component to sanitize.

    Returns:
        Safe filename string.
    """
    for char in r'\/:*?"<>|':
        name = name.replace(char, "_")
    return name.strip(" .")


def _tag_str(tags: ID3, key: str) -> str:
    """Safely read a string value from an ID3 tag, returning empty string if missing."""
    tag = tags.get(key)
    return str(tag) if tag else ""


def _parse_year_tag(tag_str: str) -> int | None:
    """Extract a 4-digit year from an ID3 year tag string."""
    match = re.search(r"\d{4}", tag_str)
    return int(match.group()) if match else None


def _parse_trck(tag_str: str) -> tuple[int, int | None]:
    """Parse '5' or '5/12' into (track_number, total_tracks)."""
    match = re.match(r"(\d+)(?:/(\d+))?", tag_str.strip())
    if not match:
        return 0, None
    track = int(match.group(1))
    total = int(match.group(2)) if match.group(2) else None
    return track, total


def _metadata_to_dict(meta: TrackMetadata) -> dict:
    """
    Convert TrackMetadata to a JSON-serializable dict.

    Excludes cover_art bytes (too large for JSON, re-fetched during review).
    """
    return {
        "title": meta.title,
        "artist": meta.artist,
        "album_artist": meta.album_artist,
        "album": meta.album,
        "track_number": meta.track_number,
        "year": meta.year,
        "genre": meta.genre,
        "confidence": meta.confidence,
        "source": meta.source,
        "mb_recording_id": meta.mb_recording_id,
        "mb_release_id": meta.mb_release_id,
    }


def _script_mismatch(filename: str, artist: str) -> bool:
    """
    Return True if the artist uses a writing script absent from the filename.

    A reggaeton filename in Latin characters should never match a Japanese,
    Cyrillic, or Arabic artist — regardless of AcoustID confidence.

    Checks for: CJK (Chinese/Japanese/Korean), Cyrillic, Arabic, Hebrew,
    Thai, Korean Hangul.
    """
    non_latin_scripts = [
        r'\u4e00-\u9fff',   # CJK Unified Ideographs
        r'\u3040-\u30ff',   # Hiragana + Katakana
        r'\uac00-\ud7af',   # Korean Hangul
        r'\u0400-\u04ff',   # Cyrillic
        r'\u0600-\u06ff',   # Arabic
        r'\u0590-\u05ff',   # Hebrew
        r'\u0e00-\u0e7f',   # Thai
    ]
    pattern = "[" + "".join(non_latin_scripts) + "]"
    filename_has_foreign = bool(re.search(pattern, filename))
    artist_has_foreign = bool(re.search(pattern, artist))
    return not filename_has_foreign and artist_has_foreign


def _artist_matches(candidate_artist: str, filename_artist: str) -> bool:
    """
    Check if a candidate artist name agrees with the artist hint from the filename.

    Normalizes both to lowercase alphanumeric only before comparing, so
    "Queen Official", "queen", and "QUEEN" all match each other, and
    "TheCranberriesTV" matches "The Cranberries".

    Returns True if either name contains the other (handles prefixes, suffixes,
    and channel name noise like "Official", "TV", "Topic").

    Args:
        candidate_artist: Artist name from MusicBrainz.
        filename_artist: Artist hint parsed from the filename.

    Returns:
        True if the names are compatible, False if they clearly differ.
    """
    def normalize(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", s.lower())

    a = normalize(candidate_artist)
    b = normalize(filename_artist)

    if not a or not b:
        return True  # Can't tell — don't reject

    return a in b or b in a


def _read_video_id(file: Path) -> str | None:
    """
    Extract the YouTube video ID from the COMM (comment) tag embedded by yt-dlp.

    yt-dlp writes the source URL as a comment, e.g.:
        https://www.youtube.com/watch?v=dQw4w9WgXcQ

    Returns the 11-character video ID, or None if not found.
    """
    try:
        tags = ID3(str(file))
        for key in tags.keys():
            if key.startswith("COMM"):
                comment = str(tags[key])
                match = re.search(r"[?&]v=([a-zA-Z0-9_-]{11})", comment)
                if match:
                    return match.group(1)
    except Exception:
        pass
    return None


def _update_library_index(video_id: str, dest: Path, config: Config) -> None:
    """
    Record the final library path for a tagged file in the library index.

    Stores the path relative to library_path so the index stays portable
    if the library is ever moved.
    """
    import json

    index: dict[str, str | None] = {}
    if config.library_index.exists():
        try:
            index = json.loads(config.library_index.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass

    index[video_id] = str(dest.relative_to(config.library_path))
    config.library_index.write_text(
        json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def _print_summary(results: list[TagResult]) -> None:
    """Print a summary line after the tagging run completes."""
    tagged = sum(1 for r in results if r.status == "tagged")
    review = sum(1 for r in results if r.status == "review")
    errors = sum(1 for r in results if r.status == "error")

    print(f"\n{'─' * 50}")
    print(f"Done — {tagged} tagged, {review} sent to review, {errors} errors")
    if review > 0:
        print("Run `cm review` to resolve unidentified files.")
    if errors > 0:
        print("Check the output above for error details.")


def _load_user_meta(file: Path) -> dict:
    """
    Load user-supplied metadata from a .user_meta.json sidecar in staging.

    Written by the downloader when a queue entry has a metadata annotation.
    Fields present here override everything else (database lookups, yt-dlp).

    Returns an empty dict if no sidecar exists.
    """
    sidecar = file.with_name(file.stem + ".user_meta.json")
    if not sidecar.exists():
        return {}
    try:
        return json.loads(sidecar.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _load_yt_info(file: Path) -> dict:
    """
    Load yt-dlp metadata from a .info.json sidecar in staging.

    yt-dlp writes this when writeinfojson is enabled. It contains structured
    fields that yt-dlp extracts from YouTube (artist, track, album, etc.) —
    more reliable than what ends up in the embedded ID3 tags because yt-dlp
    parses YouTube Music metadata separately from the uploader/channel name.

    yt-dlp may name the file as <stem>.info.json or <stem>.mp3.info.json
    depending on the version; both are checked.

    Returns an empty dict if no sidecar exists or fields are missing.
    """
    candidates = [
        file.with_name(file.stem + ".info.json"),
        file.with_name(file.name + ".info.json"),
    ]
    for sidecar in candidates:
        if sidecar.exists():
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
                return {
                    "artist": data.get("artist"),
                    "track": data.get("track"),
                    "album": data.get("album"),
                    "release_year": data.get("release_year"),
                    "uploader": data.get("uploader"),
                }
            except (json.JSONDecodeError, OSError):
                pass
    return {}


_STAGE_NAME_CONNECTORS = frozenset({
    "el", "la", "los", "las", "de", "del", "y", "feat", "ft",
    "mc", "dj", "lil", "young", "big", "baby", "don",
})


def _artist_is_suspicious(artist: str) -> bool:
    """
    Return True if the artist string likely contains legal/real names mixed in.

    YouTube Music sometimes includes both the stage name and legal name as
    separate artist credits (e.g. "Bad Bunny, Benito Antonio Martínez Ocasio").
    yt-dlp joins them all, producing a string that looks wrong.

    Two signals, either triggers a flag:
      1. More than 5 comma-separated names — generous threshold to avoid
         flagging legitimate multi-artist collaborations (4 is fine, 6+ is not).
      2. Any individual name is 3+ all-letter words with no stage-name connectors
         (El/La/De/Del/…) and no digits — the Spanish legal name pattern of
         given name + paternal surname + maternal surname.

    When user_meta explicitly provides an artist, this check is bypassed —
    the user's annotation is always trusted.
    """
    names = [n.strip() for n in artist.split(",") if n.strip()]

    if len(names) > 5:
        return True

    for name in names:
        words = name.split()
        if len(words) < 3:
            continue
        all_letters = all(all(c.isalpha() or c in ("'", "-") for c in w) for w in words)
        has_connector = any(w.lower() in _STAGE_NAME_CONNECTORS for w in words)
        has_digits = any(any(c.isdigit() for c in w) for w in words)
        if all_letters and not has_connector and not has_digits:
            return True

    return False


def _cleanup_sidecars(file: Path) -> None:
    """Delete .user_meta.json and .info.json sidecars alongside a staging file."""
    for name in (
        file.stem + ".user_meta.json",
        file.stem + ".info.json",
        file.name + ".info.json",
    ):
        sidecar = file.with_name(name)
        if sidecar.exists():
            sidecar.unlink()
