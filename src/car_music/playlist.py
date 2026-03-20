"""
Interactive playlist manager for car_music.

Playlists are stored as .m3u files in library_path/.playlists/.
On `cm sync`, they are copied to the USB root so the car can read them.

Usage:
    cm playlist    # Open the interactive playlist manager
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from mutagen.easyid3 import EasyID3

from car_music.config import Config
from car_music.music_affinity import (
    artist_group_of,
    cross_culture_sim,
    language_of_genre,
    resolve_genre,
)

_ARTIST_MATCH_THRESHOLD = 0.7

PAGE_SIZE = 10


@dataclass
class Track:
    path: Path
    title: str
    artist: str
    album: str
    genre: str
    is_rec: bool = field(default=False, compare=False)

    def label(self) -> str:
        genre_str = f"  ({self.genre})" if self.genre else ""
        return f"{self.artist} — {self.title}{genre_str}"


def run_playlist(config: Config) -> None:
    """Entry point for `cm playlist`. Manages the top-level playlist menu."""
    all_tracks = _load_library_tracks(config)
    if not all_tracks:
        print("Library is empty. Run `cm tag` first.")
        return

    while True:
        playlist_path = _playlist_menu(config)
        if playlist_path is None:
            break
        _edit_playlist(playlist_path, config, all_tracks)


def _playlist_menu(config: Config) -> Path | None:
    """Show all playlists, let user pick one or create a new one."""
    playlists = sorted(config.playlists_path.glob("*.m3u"))

    print(f"\n{'━' * 50}")
    print("Playlists")
    print(f"{'━' * 50}")

    if playlists:
        for i, p in enumerate(playlists, 1):
            count = sum(
                1 for line in p.read_text(encoding="latin-1").splitlines()
                if line and not line.startswith("#")
            )
            print(f"  [{i}] {p.stem}  ({count} songs)")
    else:
        print("  No playlists yet.")

    print("\n  [n] New playlist  [q] Quit")

    while True:
        raw = input("\nYour choice: ").strip().lower()

        if raw in ("q", "quit"):
            return None

        if raw in ("n", "new"):
            name = input("Playlist name: ").strip()
            if not name:
                print("  Name is required.")
                continue
            safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in name).strip()
            path = config.playlists_path / f"{safe}.m3u"
            if path.exists():
                print(f"  Playlist '{safe}' already exists.")
                continue
            path.write_text("#EXTM3U\n", encoding="utf-8")
            print(f"  Created: {safe}")
            return path

        if raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < len(playlists):
                return playlists[idx]

        print("  Enter a number, [n] for new, or [q] to quit.")


def _edit_playlist(path: Path, config: Config, all_tracks: list[Track]) -> None:
    """Interactive session for a single playlist — add, remove, or quit."""
    while True:
        tracks = _load_playlist(path, config.library_path)

        print(f"\n{'━' * 50}")
        print(f"{path.stem}  —  {len(tracks)} songs")
        print(f"{'━' * 50}")

        if tracks:
            for i, t in enumerate(tracks, 1):
                print(f"  {i:>3}. {t.label()}")
        else:
            print("  (empty — add some songs!)")

        print("\n  [a] add  [r] remove  [q] back to playlists")

        raw = input("\nYour choice: ").strip().lower()

        if raw in ("q", "quit", "b", "back"):
            break

        if raw in ("a", "add"):
            new_tracks = _add_songs_flow(tracks, all_tracks)
            if new_tracks:
                _save_playlist(path, tracks + new_tracks, config.library_path)
                print(f"\n  ✓ Saved — {len(new_tracks)} song(s) added.")

        elif raw in ("r", "remove"):
            if not tracks:
                print("  Nothing to remove.")
                continue
            updated = _remove_songs_flow(tracks)
            if len(updated) != len(tracks):
                _save_playlist(path, updated, config.library_path)
                print(f"\n  ✓ Saved — {len(tracks) - len(updated)} song(s) removed.")


def _add_songs_flow(current_playlist: list[Track], all_tracks: list[Track]) -> list[Track]:
    """
    Interactive search + paginated recommendations.

    Each page holds up to PAGE_SIZE tracks. Picking a track removes it from
    the current page (so you see the same list minus what you picked).
    [m] loads the next page, [p] goes back, [/] starts a new search.

    Returns newly added tracks — the caller appends them to the playlist and saves.
    """
    in_playlist = {t.path for t in current_playlist}

    # pages[i] is a mutable list — items are removed in-place when picked.
    pages: list[list[Track]] = []
    page_idx = 0
    query = ""
    added: list[Track] = []

    print("\n  Type to search, or press Enter for recommendations.")
    print("  Use [/query] to search from the results prompt.")

    first = True
    while True:
        # Load a new page if we've advanced past what's been generated.
        if page_idx >= len(pages):
            shown = {t.path for page in pages for t in page}
            excluded = in_playlist | shown
            page = _generate_page(query, current_playlist + added, all_tracks, excluded)
            if page:
                pages.append(page)
            else:
                if pages:
                    print("  No more results.")
                    page_idx = len(pages) - 1
                else:
                    print("  No results found.")
                    # Reset so the user can try a new search.
                    pages = []
                    page_idx = 0
                    query = input("\n  Search: ").strip()
                    continue

        # On the very first iteration, offer the search prompt.
        if first:
            first = False
            raw_search = input("  Search (Enter for recommendations): ").strip()
            if raw_search:
                query = raw_search
                pages = []
                page_idx = 0
                continue  # Re-enter loop to generate the first page with the query.

        current = pages[page_idx]

        _display_page(current, query, page_idx, len(pages))

        has_more = _has_more(query, current_playlist + added, all_tracks, pages)
        parts = [f"[1-{len(current)}] add"]
        if has_more:
            parts.append("[m] more")
        if page_idx > 0:
            parts.append("[p] previous")
        parts.append("[/query] search")
        parts.append("[b] back")

        print("\n  " + "  ·  ".join(parts))
        raw = input("  Your choice: ").strip()

        if raw.lower() in ("b", "back"):
            break

        if raw.lower() in ("m", "more") and has_more:
            page_idx += 1
            continue

        if raw.lower() in ("p", "previous", "prev") and page_idx > 0:
            page_idx -= 1
            continue

        if raw.startswith("/"):
            query = raw[1:].strip()
            pages = []
            page_idx = 0
            continue

        if raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < len(current):
                track = current.pop(idx)
                added.append(track)
                in_playlist.add(track.path)
                print(f"\n  ✓ Added: {track.artist} — {track.title}")
                # Stay on same page — re-display the shrunken list.
                continue

        print("  Invalid choice.")

    return added


def _display_page(page: list[Track], query: str, page_idx: int, total_pages: int) -> None:
    """Print the current page of results."""
    print(f"\n{'─' * 50}")

    if query and all(t.is_rec for t in page):
        # Query results exhausted — showing remaining library tracks
        label = f'other tracks  (no more matches for "{query}")'
    elif query:
        label = f'"{query}"'
    else:
        label = "recommendations"

    page_label = f"  (page {page_idx + 1})" if total_pages > 1 or page_idx > 0 else ""
    print(f"  {label}{page_label}")
    print()

    for i, t in enumerate(page, 1):
        star = "★ " if t.is_rec else "  "
        print(f"  [{i}] {star}{t.label()}")


def _has_more(
    query: str,
    playlist: list[Track],
    all_tracks: list[Track],
    pages: list[list[Track]],
) -> bool:
    """Return True if any unseen library tracks remain (regardless of query match)."""
    shown = {t.path for page in pages for t in page}
    in_playlist = {t.path for t in playlist}
    return any(t.path not in shown and t.path not in in_playlist for t in all_tracks)


def _remove_songs_flow(tracks: list[Track]) -> list[Track]:
    """Let the user pick tracks to remove by number. Returns the updated list."""
    print("\n  Enter numbers to remove (comma-separated), or [b] to cancel:")
    for i, t in enumerate(tracks, 1):
        print(f"  [{i:>3}] {t.label()}")

    raw = input("\n  Remove: ").strip().lower()
    if raw in ("b", "back", ""):
        return tracks

    to_remove: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            idx = int(part) - 1
            if 0 <= idx < len(tracks):
                to_remove.add(idx)
                print(f"  ✗ Removed: {tracks[idx].artist} — {tracks[idx].title}")

    return [t for i, t in enumerate(tracks) if i not in to_remove]


def _generate_page(
    query: str,
    playlist: list[Track],
    all_tracks: list[Track],
    exclude: set[Path],
) -> list[Track]:
    """
    Build one page of up to PAGE_SIZE results.

    Search hits come first (if query is set), recommendations fill remaining
    slots. Tracks in `exclude` are never included.
    """
    candidates = [t for t in all_tracks if t.path not in exclude]

    if query:
        hits = _search(query, candidates)[:PAGE_SIZE]
        remaining = PAGE_SIZE - len(hits)
        if remaining > 0:
            hit_paths = {t.path for t in hits}
            rec_pool = [t for t in candidates if t.path not in hit_paths]
            recs = _score_recommendations(playlist, rec_pool)[:remaining]
            for r in recs:
                r.is_rec = True
            return hits + recs
        return hits

    # No query — pure recommendations.
    recs = _score_recommendations(playlist, candidates)[:PAGE_SIZE]
    for r in recs:
        r.is_rec = True
    return recs


def _search(query: str, tracks: list[Track]) -> list[Track]:
    """Case-insensitive substring search across title, artist, and album."""
    q = query.lower()
    return [
        t for t in tracks
        if q in t.title.lower() or q in t.artist.lower() or q in t.album.lower()
    ]


def _score_recommendations(playlist: list[Track], candidates: list[Track]) -> list[Track]:
    """
    Rank candidates by multi-layer affinity to the current playlist.

    All dimensions are normalised by playlist size (n) so no single one dominates.
    Tracks with zero total affinity still appear, sorted last.

    Scoring layers (per matching playlist track):

        Genre (three-tier hierarchy):
            Exact Level 2 tag match                → 1.00
            Same Level 2 parent (Level 3 variant)  → 0.85
            Same Level 1 culture group             → 0.50
            Related Level 1 groups (cross-culture) → see CROSS_CULTURE_SIMILARITY

        Artist group:
            Candidate artist in same named group
            as a playlist artist                   → 0.40 per matching track

        Fuzzy artist match:
            Direct name match (containment or
            ≥70% SequenceMatcher similarity)       → 1.00 per matching track

        Language:
            Candidate's genre maps to same language
            as playlist's dominant language        → 0.15 per matching track

        Album:
            Exact album name match                 → 1.00 per matching track
    """
    if not playlist:
        return candidates

    n = len(playlist)

    # ── Precompute playlist signals ───────────────────────────────────────────

    # Resolved genre info per playlist track: (level1, level2)
    playlist_genre_resolved: list[tuple[str | None, str | None]] = [
        resolve_genre(t.genre) if t.genre else (None, None) for t in playlist
    ]
    playlist_genres_raw: list[str] = [t.genre for t in playlist]

    # Artist group counts: group → number of playlist tracks with that group
    playlist_artist_groups: Counter[str] = Counter(
        g for t in playlist for g in [artist_group_of(t.artist)] if g
    )

    # Language frequency: language → count of playlist tracks with that language
    playlist_languages: Counter[str] = Counter(
        lang
        for t in playlist
        if t.genre
        for lang in [language_of_genre(t.genre)]
        if lang
    )

    playlist_artists = [t.artist for t in playlist if t.artist]
    album_counts: Counter[str] = Counter(t.album for t in playlist if t.album)

    # ── Scoring helpers ───────────────────────────────────────────────────────

    def _genre_score(track_genre: str) -> float:
        cand_l1, cand_l2 = resolve_genre(track_genre)
        total = 0.0
        for raw_pg, (pl_l1, pl_l2) in zip(playlist_genres_raw, playlist_genre_resolved):
            if raw_pg == track_genre:
                total += 1.0  # exact Level 2 match
            elif cand_l2 and pl_l2 and cand_l2 == pl_l2:
                total += 0.85  # same Level 2 parent (both are Level 3 variants)
            elif cand_l1 and pl_l1 and cand_l1 == pl_l1:
                total += 0.50  # same Level 1 culture group
            elif cand_l1 and pl_l1:
                sim = cross_culture_sim(cand_l1, pl_l1)
                if sim > 0:
                    total += sim
        return total / n

    def _artist_group_score(track_artist: str) -> float:
        group = artist_group_of(track_artist)
        if not group:
            return 0.0
        return playlist_artist_groups.get(group, 0) * 0.40 / n

    def _language_score(track_genre: str) -> float:
        lang = language_of_genre(track_genre)
        if not lang:
            return 0.0
        return playlist_languages.get(lang, 0) * 0.15 / n

    def score(track: Track) -> float:
        g = _genre_score(track.genre) if track.genre else 0.0
        ag = _artist_group_score(track.artist) if track.artist else 0.0
        fa = _fuzzy_artist_score(track.artist, playlist_artists) / n if track.artist else 0.0
        lang = _language_score(track.genre) if track.genre else 0.0
        b = album_counts.get(track.album, 0) / n if track.album else 0.0
        return g + ag + fa + lang + b

    return sorted(candidates, key=score, reverse=True)


def _fuzzy_artist_score(candidate_artist: str, playlist_artists: list[str]) -> float:
    """
    Sum how many playlist entries are a fuzzy match for the candidate artist.

    Uses containment first (fast path for featuring combinations like
    "Rihanna, Mikky Ekko" matching "Rihanna"), then falls back to
    SequenceMatcher ratio for close but non-contained names.

    Args:
        candidate_artist: Artist name from the candidate track.
        playlist_artists: List of artist names from the current playlist.

    Returns:
        Sum of match weights — each playlist entry contributes 1.0 if it
        matches, 0.0 if it doesn't. Used the same way as a raw count.
    """
    ca = candidate_artist.lower()
    total = 0.0
    for pa in playlist_artists:
        pa_lower = pa.lower()
        if pa_lower in ca or ca in pa_lower:
            total += 1.0
        elif SequenceMatcher(None, ca, pa_lower).ratio() >= _ARTIST_MATCH_THRESHOLD:
            total += 1.0
    return total


def _load_library_tracks(config: Config) -> list[Track]:
    """Read ID3 tags from all MP3s in the library, skipping hidden directories."""
    tracks = []
    for path in config.library_path.rglob("*.mp3"):
        if any(part.startswith(".") for part in path.relative_to(config.library_path).parts):
            continue
        track = _read_tags(path)
        if track:
            tracks.append(track)
    return tracks


def _read_tags(path: Path) -> Track | None:
    """Read ID3 tags from an MP3. Returns None if the file can't be read."""
    try:
        tags = EasyID3(path)
        return Track(
            path=path,
            title=(tags.get("title") or [""])[0],
            artist=(tags.get("artist") or [""])[0],
            album=(tags.get("album") or [""])[0],
            genre=(tags.get("genre") or [""])[0],
        )
    except Exception:
        return None


def _load_playlist(path: Path, library_path: Path) -> list[Track]:
    """Load tracks listed in an .m3u file. Missing files are silently skipped."""
    tracks = []
    for line in path.read_text(encoding="latin-1").splitlines():
        line = line.strip().replace("\\", "/")
        if not line or line.startswith("#"):
            continue
        abs_path = library_path / line
        if abs_path.exists():
            track = _read_tags(abs_path)
            if track:
                tracks.append(track)
    return tracks


def _save_playlist(path: Path, tracks: list[Track], library_path: Path) -> None:
    """Write tracks to an .m3u file with paths relative to library_path."""
    lines = ["#EXTM3U"]
    for t in tracks:
        rel = t.path.relative_to(library_path)
        lines.append(f"#EXTINF:-1,{t.artist} - {t.title}")
        lines.append(str(rel))
    path.write_text("\n".join(lines) + "\n", encoding="latin-1", errors="replace")
