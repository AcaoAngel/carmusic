"""
AI-assisted metadata parsing using the Anthropic Claude API.

This is the last-resort fallback in the tagging pipeline. When fingerprinting
and MusicBrainz text search both fail to produce a confident match, Claude
can often make a good guess about the artist and title from a messy filename.

What this does:
    Sends the filename (and any partial tags) to Claude and asks it to
    extract the artist name and song title in a structured format. The
    result is then used to retry MusicBrainz text search with cleaner input.

Examples of filenames it handles well:
    "Celia Cruz Quimbara Official Video HQ.mp3"
        → artist: "Celia Cruz", title: "Quimbara"

    "ibrahim ferrer feat compay segundo - chanchullo [remastered 2000].mp3"
        → artist: "Ibrahim Ferrer", title: "Chanchullo"

    "03 - Buena Vista Social Club - Chan Chan.mp3"
        → artist: "Buena Vista Social Club", title: "Chan Chan"

This step is DISABLED by default to avoid unnecessary API costs.
Enable it with the --ai flag when running cm tag:
    cm tag --ai

Before enabling, run `cm status` to see how many files are in the review
queue. If it's a small number, you may prefer to resolve them manually.

Cost: Fractions of a cent per file using the claude-haiku model (cheapest).

Setup: Add your Anthropic API key to ~/.config/car_music/config.toml:
    [api]
    anthropic_key = "sk-ant-..."
Get a key at: https://console.anthropic.com
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

# Import anthropic at module level so we can check if it's available.
# The try/except means the rest of the program works fine even if this
# package is somehow not installed.
try:
    import anthropic
    _ANTHROPIC_AVAILABLE = True
except ImportError:
    _ANTHROPIC_AVAILABLE = False

# Use the fastest and cheapest Claude model.
# We only need simple JSON extraction, not complex reasoning.
_MODEL = "claude-haiku-4-5-20251001"

# Cap token output — we only need a short JSON response.
_MAX_TOKENS = 150


@dataclass
class ParsedInfo:
    """
    Structured music info extracted from a messy filename by the AI.

    These are educated guesses, not confirmed facts. They feed back into
    the MusicBrainz text search to try to find a real match.

    Attributes:
        title: Best guess for the song title.
        artist: Best guess for the primary artist name.
        album: Best guess for the album name (often not inferrable from filename).
        confidence: How confident the AI is: "low", "medium", or "high".
            Even "high" AI confidence should still be verified by MusicBrainz.
    """

    title: str
    artist: str
    album: str | None = None
    confidence: str = "low"  # "low", "medium", or "high"


def parse_filename_with_ai(filename: str, api_key: str) -> ParsedInfo | None:
    """
    Ask Claude to extract artist and title from a messy filename.

    Only the filename text is sent to the API — no audio content, no file
    bytes. This keeps the request tiny and very cheap.

    Returns None if:
        - The anthropic package is not installed
        - No API key is provided
        - The API call fails (wrong key, network error, etc.)
        - The response can't be parsed as valid JSON

    Args:
        filename: The MP3 filename stem (without .mp3 extension).
        api_key: Your Anthropic API key.

    Returns:
        ParsedInfo with artist/title guesses, or None on any failure.

    Example:
        info = parse_filename_with_ai(
            "Celia Cruz Quimbara Official Video HQ",
            api_key="sk-ant-..."
        )
        if info:
            print(f"AI thinks: {info.artist} — {info.title}")
            print(f"Confidence: {info.confidence}")
    """
    if not _ANTHROPIC_AVAILABLE:
        print("  [ai] anthropic package not found. Run: uv pip install anthropic")
        return None

    if not api_key:
        print("  [ai] No API key configured. Add anthropic_key to config.toml.")
        return None

    prompt = _build_prompt(filename)

    try:
        client = anthropic.Anthropic(api_key=api_key)
        message = client.messages.create(
            model=_MODEL,
            max_tokens=_MAX_TOKENS,
            messages=[{"role": "user", "content": prompt}],
        )
        response_text = message.content[0].text
        return _parse_response(response_text)

    except anthropic.AuthenticationError:
        print("  [ai] Invalid API key. Check anthropic_key in config.toml.")
        return None

    except anthropic.RateLimitError:
        print("  [ai] Rate limit hit. Will retry on next run.")
        return None

    except anthropic.APIError as e:
        print(f"  [ai] API error: {e}")
        return None


def _build_prompt(filename: str) -> str:
    """
    Build a short, token-efficient prompt for artist/title extraction.

    Instructs Claude to:
    - Ignore noise words (Official, Video, HD, Remastered, etc.)
    - Return only a JSON object (no explanation text)
    - Include a confidence rating

    Args:
        filename: MP3 filename stem to parse.

    Returns:
        Prompt string to send to Claude.
    """
    return (
        "Extract the music artist and song title from this filename. "
        "Ignore: official, video, audio, lyrics, hd, hq, remastered, "
        "feat, ft, live, cover, full album, and year numbers. "
        "Reply with ONLY a JSON object, no extra text:\n"
        '{"artist": "...", "title": "...", "album": null or "...", '
        '"confidence": "low" or "medium" or "high"}\n\n'
        f"Filename: {filename}"
    )


def _parse_response(response_text: str) -> ParsedInfo | None:
    """
    Parse Claude's JSON response into a ParsedInfo object.

    Handles cases where Claude adds extra text around the JSON,
    and cases where the JSON is malformed.

    Args:
        response_text: Raw text response from Claude.

    Returns:
        ParsedInfo if parsing succeeds, None otherwise.
    """
    # Find the JSON object in the response (Claude sometimes adds a sentence before it)
    json_match = re.search(r"\{[^}]+\}", response_text, re.DOTALL)
    if not json_match:
        return None

    try:
        data = json.loads(json_match.group())
        title = data.get("title", "").strip()
        artist = data.get("artist", "").strip()

        # Both title and artist are required for the result to be useful
        if not title or not artist:
            return None

        return ParsedInfo(
            title=title,
            artist=artist,
            album=data.get("album") or None,
            confidence=data.get("confidence", "low"),
        )

    except (json.JSONDecodeError, AttributeError):
        return None
