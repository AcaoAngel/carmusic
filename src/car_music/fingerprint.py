"""
Audio fingerprinting using AcoustID and Chromaprint.

This is the most reliable way to identify a song — it "listens" to the
actual audio content rather than relying on filenames or existing tags.
It works the same way Shazam does: analyze the sound, match it to a database.

How it works:
    1. fpcalc (part of chromaprint) analyzes the audio waveform and produces
       a compact "fingerprint" — a unique signature of the sound.
    2. The fingerprint is sent to the AcoustID API over the internet.
    3. AcoustID matches it against 70+ million recordings in its database
       and returns a list of possible MusicBrainz recording IDs with confidence
       scores (0.0 to 1.0).
    4. We return the best match if its confidence is above your threshold.

Requirements:
    - AcoustID API key (FREE): https://acoustid.biz/login
      Add it to ~/.config/car_music/config.toml under [api] -> acoustid_key

    - chromaprint (fpcalc binary):
        Ubuntu/Debian:  sudo apt install libchromaprint-tools
        macOS:          brew install chromaprint

Coverage:
    AcoustID works well for mainstream music. Very obscure or regional music
    (some Cuban artists, local releases) may not be in the database.
    In those cases, the tagger falls back to text search.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import acoustid


class AcoustIDAPIError(Exception):
    """Raised when the AcoustID web service returns an error (bad key, network down, etc.)."""


@dataclass
class AcoustIDResult:
    """
    The result of fingerprinting a single audio file.

    Attributes:
        recording_id: Best-matching MusicBrainz recording ID.
            Use this with musicbrainz.lookup_by_recording_id() to get
            full track metadata (title, artist, album, year, etc.).
        confidence: How confident AcoustID is in this match (0.0 to 1.0).
            0.9+ = very reliable
            0.7+ = generally trustworthy (default threshold)
            below 0.5 = probably wrong, treat as a hint only
        all_results: All matches returned by AcoustID, sorted best-first.
            Each entry is (confidence, recording_id).
    """

    recording_id: str
    confidence: float
    # Each entry: (confidence, recording_id, artist) — artist may be empty string
    all_results: list[tuple[float, str, str]] = field(default_factory=list)


def fingerprint_file(file: Path, api_key: str) -> AcoustIDResult | None:
    """
    Fingerprint an audio file and look it up on AcoustID.

    Returns None in these cases (all logged to stdout):
        - fpcalc is not installed
        - The file is too short, corrupt, or not valid audio
        - No AcoustID key provided
        - AcoustID returns no matches for this audio

    Args:
        file: Path to the MP3 file to fingerprint.
        api_key: Your AcoustID API key (from acoustid.biz).

    Returns:
        AcoustIDResult with the best match, or None if identification failed.

    Example:
        result = fingerprint_file(Path("unknown.mp3"), api_key="your-key")
        if result and result.confidence > 0.7:
            print(f"Identified! Recording ID: {result.recording_id}")
            print(f"Confidence: {result.confidence:.0%}")
        elif result:
            print(f"Weak match ({result.confidence:.0%}) — will try text search")
        else:
            print("Could not fingerprint this file")
    """
    if not api_key:
        print("  [fingerprint] Skipped: no AcoustID key in config")
        return None

    if not _fpcalc_available():
        print("  [fingerprint] Skipped: chromaprint (fpcalc) is not installed")
        print("    Ubuntu/Debian: sudo apt install libchromaprint-tools")
        print("    macOS:         brew install chromaprint")
        return None

    try:
        # acoustid.match() calls fpcalc and queries the AcoustID API.
        # Returns tuples of (score, recording_id, title, artist).
        raw_results = list(acoustid.match(api_key, str(file)))

    except acoustid.NoBackendError:
        print("  [fingerprint] fpcalc binary not found. Install chromaprint.")
        return None

    except acoustid.FingerprintGenerationError:
        print(f"  [fingerprint] Could not read audio from: {file.name}")
        print("  The file may be corrupt, too short, or not valid audio.")
        return None

    except acoustid.WebServiceError as e:
        raise AcoustIDAPIError(str(e)) from e

    if not raw_results:
        return None

    # Sort by score descending so the best match is first
    scored = sorted(raw_results, key=lambda r: r[0], reverse=True)
    best_score = scored[0][0]
    best_id = scored[0][1]

    return AcoustIDResult(
        recording_id=best_id,
        confidence=best_score,
        all_results=[(r[0], r[1], r[3] if len(r) > 3 else "") for r in scored],
    )


def _fpcalc_available() -> bool:
    """
    Check if the fpcalc binary (from chromaprint) is installed and runnable.

    fpcalc is the command-line tool that generates audio fingerprints.
    It must be installed separately from the Python package.

    Returns:
        True if fpcalc is available, False otherwise.
    """
    try:
        subprocess.run(
            ["fpcalc", "-version"],
            capture_output=True,
            check=True,
        )
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False
