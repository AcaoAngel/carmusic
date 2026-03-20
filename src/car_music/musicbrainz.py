"""
Fetch music metadata from MusicBrainz.

MusicBrainz (musicbrainz.org) is a free, community-maintained music encyclopedia.
It contains detailed data on millions of recordings, artists, albums, and releases —
similar to Wikipedia but focused entirely on music.

We use it in two ways:
    1. By recording ID (most reliable) — when AcoustID fingerprinting gives us
       a MusicBrainz recording ID, we look up that exact recording to get the
       full metadata: title, artist, album, year, track number, etc.

    2. By text search (fallback) — when we only have a filename or partial info,
       we search MusicBrainz by text and get back a ranked list of candidates.
       Less reliable, but better than nothing.

Cover art comes from the Cover Art Archive (coverartarchive.org), which stores
album cover images linked to MusicBrainz releases.

No API key required — MusicBrainz is free and open.

Rate limiting: MusicBrainz requires a maximum of 1 request per second.
This is enforced automatically by this module.
"""

from __future__ import annotations

import time
from pathlib import Path

import musicbrainzngs
import requests

from car_music.models import TrackMetadata

# Tell MusicBrainz who is making the requests (required by their terms of service).
# Format: app_name, version, contact_url
musicbrainzngs.set_useragent("car_music", "0.1.0", "https://github.com/local/car_music")

# Track the last request time to enforce 1-second rate limiting.
_last_request_time: float = 0.0


def lookup_by_recording_id(recording_id: str) -> TrackMetadata | None:
    """
    Fetch complete track metadata using a MusicBrainz recording ID.

    This is the most reliable lookup method. The recording ID comes from
    AcoustID fingerprinting and uniquely identifies a specific recording in
    the MusicBrainz database.

    Args:
        recording_id: A MusicBrainz recording UUID (e.g. "a1b2c3d4-e5f6-...").

    Returns:
        TrackMetadata with all available fields populated, or None if not found.

    Example:
        meta = lookup_by_recording_id("a1b2c3d4-e5f6-7890-abcd-ef1234567890")
        if meta:
            print(f"{meta.artist} — {meta.title} ({meta.year})")
            print(f"Album: {meta.album}, Track: {meta.track_number}")
    """
    _rate_limit()

    try:
        result = musicbrainzngs.get_recording_by_id(
            recording_id,
            includes=["artists", "releases"],
        )
    except musicbrainzngs.ResponseError as e:
        print(f"  [musicbrainz] Recording lookup failed: {e}")
        return None

    recording = result.get("recording", {})
    return _parse_recording(recording, source="acoustid")


def search_by_text(
    title: str,
    artist: str | None = None,
    album: str | None = None,
) -> list[TrackMetadata]:
    """
    Search MusicBrainz by title, artist, and/or album name.

    Returns up to 5 candidates sorted by MusicBrainz relevance score,
    converted to a 0.0–1.0 confidence scale.

    This is less reliable than fingerprinting because text matching can
    return false positives, especially for common song titles. Use the
    confidence score to decide how much to trust the result.

    Args:
        title: Song title to search for. Required.
        artist: Optional artist name to narrow results.
        album: Optional album name to narrow results.

    Returns:
        List of TrackMetadata candidates, best match first (up to 5 results).
        Empty list if the search fails or returns nothing.

    Example:
        candidates = search_by_text("Quimbara", artist="Celia Cruz")
        for c in candidates:
            print(f"{c.artist} — {c.title} — {c.album} ({c.confidence:.0%} confident)")
    """
    _rate_limit()

    # Build a MusicBrainz search query. The format is:
    # "Song Title artist:Artist Name release:Album Name"
    query = title
    if artist:
        query += f" artist:{artist}"
    if album:
        query += f" release:{album}"

    try:
        result = musicbrainzngs.search_recordings(query=query, limit=5)
    except musicbrainzngs.ResponseError as e:
        print(f"  [musicbrainz] Text search failed: {e}")
        return []

    recordings = result.get("recording-list", [])
    candidates = []

    for rec in recordings:
        meta = _parse_recording(rec, source="musicbrainz_text")
        if meta:
            # MusicBrainz scores are 0–100; convert to 0.0–1.0
            raw_score = int(rec.get("ext:score", 0))
            meta.confidence = raw_score / 100.0
            candidates.append(meta)

    return candidates


def fetch_cover_art(release_id: str) -> bytes | None:
    """
    Download the front cover image for a MusicBrainz release.

    Uses the Cover Art Archive (coverartarchive.org). Returns raw image bytes
    (usually JPEG) that can be embedded directly into the MP3 file.

    Args:
        release_id: A MusicBrainz release UUID.

    Returns:
        Raw image bytes, or None if no cover art is available or download fails.

    Example:
        art = fetch_cover_art("b1c2d3e4-f5a6-...")
        if art:
            print(f"Got {len(art)} bytes of album art")
        else:
            print("No cover art found")
    """
    url = f"https://coverartarchive.org/release/{release_id}/front"

    try:
        response = requests.get(url, timeout=10, allow_redirects=True)
        if response.status_code == 200:
            return response.content
        # 404 = no cover art for this release (normal, not an error)
    except requests.RequestException as e:
        print(f"  [cover art] Failed to download: {e}")

    return None


def _rate_limit() -> None:
    """
    Pause if necessary to stay within MusicBrainz's 1-request-per-second limit.

    Called before every API request. If less than 1 second has passed since
    the last request, sleeps for the remaining time.
    """
    global _last_request_time
    elapsed = time.time() - _last_request_time
    if elapsed < 1.0:
        time.sleep(1.0 - elapsed)
    _last_request_time = time.time()


def _parse_recording(recording: dict, source: str) -> TrackMetadata | None:
    """
    Extract a TrackMetadata object from a raw MusicBrainz API response dict.

    MusicBrainz responses can be incomplete — not all recordings have
    every field. This handles missing data gracefully with None values.

    Args:
        recording: The raw recording dict from the MusicBrainz API.
        source: Where this data came from ("acoustid" or "musicbrainz_text").

    Returns:
        TrackMetadata if we got at least a title, None otherwise.
    """
    if not recording:
        return None

    title = recording.get("title", "").strip()
    if not title:
        return None

    # Build artist name from the artist-credit list
    artist_credits = recording.get("artist-credit", [])
    artist = _join_artists(artist_credits)

    # Pick the best release to get album info
    releases = recording.get("release-list", [])
    release = _pick_best_release(releases)

    album = ""
    album_artist = artist
    year = None
    track_number = 0
    total_tracks = None
    mb_release_id = None

    if release:
        album = release.get("title", "").strip()
        mb_release_id = release.get("id")

        # Release date is "YYYY-MM-DD", "YYYY-MM", or just "YYYY"
        date_str = release.get("date", "")
        if date_str:
            year = _parse_year(date_str)

        # Track position within the album
        medium_list = release.get("medium-list", [])
        if medium_list:
            track_list = medium_list[0].get("track-list", [])
            if track_list:
                # "position" is always an integer; "number" is the printed label
                # (e.g. "A1" for vinyl) and is unreliable for ordering.
                raw_pos = track_list[0].get("position", 0)
                track_number = raw_pos if isinstance(raw_pos, int) and raw_pos > 0 else 0
                total_tracks = int(medium_list[0].get("track-count", 0)) or None

        # Album artist from the release group (may differ from track artist)
        rg = release.get("release-group", {})
        rg_credits = rg.get("artist-credit", artist_credits)
        album_artist = _join_artists(rg_credits) or artist

    return TrackMetadata(
        title=title,
        artist=artist,
        album_artist=album_artist,
        album=album,
        track_number=track_number,
        total_tracks=total_tracks,
        year=year,
        mb_recording_id=recording.get("id"),
        mb_release_id=mb_release_id,
        source=source,
    )


def _join_artists(artist_credits: list) -> str:
    """
    Combine a MusicBrainz artist-credit list into a single display string.

    MusicBrainz stores artist credits as a list of dicts that may include
    join phrases like " feat. " or " & ". We just join the names with ", ".

    Args:
        artist_credits: Raw artist-credit list from MusicBrainz API.

    Returns:
        A single string like "Celia Cruz" or "Ibrahim Ferrer, Compay Segundo".
    """
    parts = []
    for credit in artist_credits:
        if isinstance(credit, dict):
            # Prefer the "credited as" name (stage name on this release) over the
            # official MusicBrainz artist name, which is sometimes the legal name.
            name = credit.get("name") or credit.get("artist", {}).get("name", "")
            if name:
                parts.append(name.strip())
    return ", ".join(parts)


def _pick_best_release(releases: list) -> dict | None:
    """
    From all releases for a recording, pick the most informative one.

    Prefers official releases over bootlegs/promos, and earliest
    release date over later reissues (to get the original album year).

    Args:
        releases: List of release dicts from MusicBrainz API.

    Returns:
        The best release dict, or None if the list is empty.
    """
    if not releases:
        return None

    # Prefer "Official" status releases over promotional or bootleg
    official = [r for r in releases if r.get("status") == "Official"]
    candidates = official if official else releases

    # Sort by date ascending to prefer the original release over reissues
    def sort_key(r: dict) -> str:
        return r.get("date", "9999")

    return sorted(candidates, key=sort_key)[0]


def _parse_year(date_str: str) -> int | None:
    """
    Extract the 4-digit year from a MusicBrainz date string.

    MusicBrainz dates can be "YYYY", "YYYY-MM", or "YYYY-MM-DD".
    We only need the year.

    Args:
        date_str: Date string from MusicBrainz.

    Returns:
        Year as integer, or None if the string doesn't start with 4 digits.

    Example:
        >>> _parse_year("1974-03-15")
        1974
        >>> _parse_year("1974")
        1974
    """
    if not date_str or len(date_str) < 4:
        return None
    try:
        return int(date_str[:4])
    except ValueError:
        return None
