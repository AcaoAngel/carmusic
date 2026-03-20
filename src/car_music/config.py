"""
Configuration management for car_music.

Reads settings from ~/.config/car_music/config.toml.

On the very first run, this module creates the config file automatically
with default values and a comment explaining every setting. You just need
to open it and fill in your API keys.

To edit your config:
    nano ~/.config/car_music/config.toml   (or any text editor)

To verify your config loaded correctly:
    cm status
"""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

# Where the config file lives on disk.
CONFIG_DIR = Path.home() / ".config" / "car_music"
CONFIG_FILE = CONFIG_DIR / "config.toml"

# The default config written on first run.
# Every setting has a comment explaining what it does and what values are valid.
_DEFAULT_CONFIG = """\
# car_music configuration
# ========================
# Edit this file to configure your music library and API keys.
# All paths support ~ for your home directory.
#
# After editing, run `cm status` to verify everything looks correct.

[library]
# Where your fully tagged, finished music lives.
# Files are organized as: Artist / Album (Year) / Track Number - Title.mp3
# This is the folder you'll sync to your USB drive.
path = "~/Music/CarMusic"

[api]
# AcoustID API key — used to identify songs by their audio content (like Shazam).
# FREE to obtain: https://acoustid.biz/login (just create an account, no payment).
# Without this key, audio fingerprinting is disabled and tagging relies only
# on filenames, which is less accurate.
acoustid_key = ""

# Anthropic API key — used as a last resort to parse tricky filenames using AI.
# Only needed if you run `cm tag --ai`.
# Get a key at: https://console.anthropic.com
# Leave empty if you don't plan to use the AI fallback.
anthropic_key = ""

[tagging]
# Minimum confidence (0.0 to 1.0) to automatically accept an AcoustID fingerprint match.
# - 0.9 = very strict, fewer auto-matches but very accurate
# - 0.7 = recommended balance
# - 0.5 = permissive, more auto-matches but some may be wrong
acoustid_threshold = 0.7

# Minimum confidence to automatically accept a MusicBrainz text search result.
# Text search is less reliable than fingerprinting, so this is set slightly higher.
musicbrainz_threshold = 0.6

[download]
# Path to the file where you add YouTube URLs to download.
# One URL per line. Lines starting with # are ignored.
queue_file = "~/Development/car_music/queue.txt"
"""


@dataclass
class Config:
    """
    All settings for car_music, loaded from config.toml.

    You do not create this directly — use load_config() instead.

    Attributes:
        library_path: Where fully tagged MP3s live (the "done" folder).
        staging_path: Temporary folder inside library for newly imported files.
            Files here are waiting to be tagged. (.staging/)
        review_path: Files that couldn't be auto-tagged land here. (.review/)
        failed_log: Text file listing download URLs that failed, with reasons.
        queue_file: The file you add YouTube URLs to for batch downloading.
        acoustid_key: API key for audio fingerprinting (AcoustID).
        anthropic_key: API key for AI fallback. None if not configured.
        acoustid_threshold: Min confidence to auto-accept a fingerprint match.
        musicbrainz_threshold: Min confidence to auto-accept a text search match.
    """

    library_path: Path
    staging_path: Path
    review_path: Path
    playlists_path: Path
    library_index: Path
    failed_log: Path
    queue_file: Path
    acoustid_key: str
    anthropic_key: str | None
    acoustid_threshold: float
    musicbrainz_threshold: float

    def ensure_dirs(self) -> None:
        """
        Create the library, staging, review, and playlists directories if they don't exist.

        Safe to call multiple times — won't fail if directories already exist.
        """
        for path in (self.library_path, self.staging_path, self.review_path, self.playlists_path):
            path.mkdir(parents=True, exist_ok=True)


def load_config() -> Config:
    """
    Load configuration from ~/.config/car_music/config.toml.

    If the config file does not exist yet, creates it with default values
    and exits with a message telling you to fill in your API keys.

    Returns:
        A fully loaded Config object.

    Raises:
        SystemExit: If the config file is missing (after creating it) or invalid.

    Example:
        config = load_config()
        print(config.library_path)  # ~/Music/CarMusic
    """
    if not CONFIG_FILE.exists():
        _create_default_config()
        print(f"Config file created at: {CONFIG_FILE}")
        print("Please open it and add your AcoustID API key, then run the command again.")
        print(f"\n  nano {CONFIG_FILE}")
        sys.exit(0)

    try:
        with open(CONFIG_FILE, "rb") as f:
            raw = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        print(f"Error reading config file: {e}")
        print(f"Fix the syntax in: {CONFIG_FILE}")
        sys.exit(1)

    library_path = Path(raw["library"]["path"]).expanduser()

    return Config(
        library_path=library_path,
        staging_path=library_path / ".staging",
        review_path=library_path / ".review",
        playlists_path=library_path / ".playlists",
        library_index=library_path / ".library_index.json",
        failed_log=library_path / "failed_downloads.log",
        queue_file=Path(raw["download"]["queue_file"]).expanduser(),
        acoustid_key=raw["api"].get("acoustid_key", "").strip(),
        anthropic_key=raw["api"].get("anthropic_key", "").strip() or None,
        acoustid_threshold=float(raw["tagging"].get("acoustid_threshold", 0.7)),
        musicbrainz_threshold=float(raw["tagging"].get("musicbrainz_threshold", 0.6)),
    )


def _create_default_config() -> None:
    """Write the default config template to disk on first run."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(_DEFAULT_CONFIG, encoding="utf-8")
