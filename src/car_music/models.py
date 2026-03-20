"""
Shared data structures used throughout car_music.

These are simple containers (dataclasses) that carry information between
the different modules. Think of them as structured "forms" that get filled
in as the program processes each file.

Nothing in this file does any work — it just defines the shapes of data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


@dataclass
class TrackMetadata:
    """
    All the information about a single music track.

    This is what eventually gets written into the MP3 file as ID3 tags.
    Fields set to None mean the information was not found.

    Attributes:
        title: Song title (e.g. "Quimbara").
        artist: Performing artist (e.g. "Celia Cruz").
        album_artist: Artist credited on the album — often the same as artist,
            but different for compilations (e.g. "Various Artists").
        album: Album name (e.g. "Celia & Johnny").
        track_number: Position of this song on the album (e.g. 5).
        total_tracks: Total number of tracks on the album (e.g. 12). Optional.
        year: Release year (e.g. 1974). Optional.
        genre: Music genre (e.g. "Salsa"). Optional.
        cover_art: Raw image bytes to embed in the MP3 as album art. Optional.
        mb_recording_id: MusicBrainz internal ID for this recording. Kept for
            reference but not written to the MP3.
        mb_release_id: MusicBrainz ID for the release (album). Used to fetch
            cover art from the Cover Art Archive.
        confidence: How sure we are this is the right match (0.0 to 1.0).
            1.0 = certain (manual entry), 0.0 = complete guess.
        source: Where the metadata came from: "acoustid", "musicbrainz_text",
            "ai", "embedded", or "manual".

    Example:
        metadata = TrackMetadata(
            title="Quimbara",
            artist="Celia Cruz",
            album_artist="Celia Cruz",
            album="Celia & Johnny",
            track_number=5,
            year=1974,
            confidence=0.95,
            source="acoustid",
        )
        if metadata.is_complete():
            print("Ready to tag!")
    """

    title: str
    artist: str
    album_artist: str
    album: str
    track_number: int
    total_tracks: int | None = None
    year: int | None = None
    genre: str | None = None
    cover_art: bytes | None = None
    mb_recording_id: str | None = None
    mb_release_id: str | None = None
    confidence: float = 0.0
    source: str = "unknown"

    def is_complete(self) -> bool:
        """
        Return True if all required fields are filled in.

        Required: title, artist, album_artist, album.
        Optional (won't block promotion to library): track_number, year, genre, cover_art.

        Example:
            meta = TrackMetadata(title="Song", artist="Artist",
                                 album_artist="Artist", album="Album",
                                 track_number=1, year=2000)
            assert meta.is_complete() is True
        """
        return bool(self.title and self.artist and self.album_artist and self.album)


@dataclass
class TagResult:
    """
    The outcome of trying to tag a single file.

    Attributes:
        file: Path to the file after processing (may have moved).
        status: What happened:
            "tagged"  — Fully tagged and moved to the main library. Done.
            "review"  — Moved to .review/ for manual handling.
            "error"   — Something went wrong. Check the `error` field.
        metadata: The metadata that was applied (only set when status="tagged").
        candidates: Any partial matches found (shown during `cm review`).
        error: Error message if status="error".
    """

    file: Path
    status: Literal["tagged", "review", "error"]
    metadata: TrackMetadata | None = None
    candidates: list[TrackMetadata] = field(default_factory=list)
    error: str | None = None


@dataclass
class DownloadResult:
    """
    The outcome of a download operation (single URL or full queue).

    Attributes:
        downloaded: Files successfully downloaded and placed in .staging/.
        failed: List of (url, reason) for downloads that didn't work.
            These are also written to failed_downloads.log.
    """

    downloaded: list[Path] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def total(self) -> int:
        """Total number of URLs attempted."""
        return len(self.downloaded) + len(self.failed)


@dataclass
class SyncResult:
    """
    The outcome of syncing the library to a USB drive.

    Attributes:
        copied: Files newly added to the USB (weren't there before).
        skipped: Files already on the USB and up to date (not re-copied).
        deleted: Files removed from USB (only populated when --clean is used).
    """

    copied: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    deleted: list[Path] = field(default_factory=list)
