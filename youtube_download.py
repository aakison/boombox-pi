#!/usr/bin/env python3
"""
youtube_download.py

Find the best YouTube match for an artist + title, download it as MP3, and
copy it into the MPD library. When run as a script, also queue the track.

Usage:
    python youtube_download.py "pink floyd" "comfortably numb"
"""

import os
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, Optional

from youtube_best import clean_query, pick_best, search_top_n

MUSIC_DIR = "/srv/music"
YOUTUBE_DIR = os.path.join(MUSIC_DIR, "YouTube")


def find_best_match(artist: str, title: str) -> Optional[Dict]:
    """Search YouTube and return the highest-scoring match, or None."""
    query = clean_query(artist, title)
    results = search_top_n(query, n=5)
    return pick_best(results, artist)


def destination_path(artist: str, title: str) -> str:
    """Library path: /srv/music/YouTube/{artist}/{artist} - {title}.mp3"""
    filename = f"{artist} - {title}.mp3"
    return os.path.join(YOUTUBE_DIR, artist, filename)


def mpd_path(artist: str, title: str) -> str:
    """Path relative to MUSIC_DIR, using the separators MPD expects."""
    return f"YouTube/{artist}/{artist} - {title}.mp3"


def download_mp3(url: str, dest_path: str) -> str:
    """Download audio with yt-dlp and copy the MP3 to dest_path."""
    with tempfile.TemporaryDirectory(prefix="youtube_download_") as tmp:
        cmd = [
            "yt-dlp",
            "-x",
            "--audio-format", "mp3",
            "--audio-quality", "0",
            "--no-playlist",
            "--newline",
            "-o", os.path.join(tmp, "%(id)s.%(ext)s"),
            url,
        ]
        try:
            subprocess.run(cmd, check=True)
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"yt-dlp failed with exit {e.returncode}") from e
        except FileNotFoundError as e:
            raise RuntimeError("yt-dlp was not found. Install yt-dlp and ffmpeg.") from e

        mp3s = [name for name in os.listdir(tmp) if name.lower().endswith(".mp3")]
        if not mp3s:
            raise RuntimeError(f"yt-dlp did not produce an MP3 for {url}")

        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        shutil.copy2(os.path.join(tmp, mp3s[0]), dest_path)
    return dest_path


def download_best(artist: str, title: str) -> str:
    """Find the best match, download it, and return the library path."""
    print(f"Searching: {clean_query(artist, title)}")
    best = find_best_match(artist, title)
    if not best:
        raise RuntimeError(f"No YouTube match for {artist!r} / {title!r}")

    print(f"Best pick: {best['uploader']} | {best['title']}")
    print(f"  {best['url']} (score: {best['score']})")

    dest = destination_path(artist, title)
    print(f"Downloading to {dest}")
    return download_mp3(best["url"], dest)


def queue_track(artist: str, title: str) -> None:
    """Rescan the library, append the track, and start it with mpc play."""
    relative = mpd_path(artist, title)
    try:
        subprocess.run(["mpc", "update", "--wait"], check=True)
        before = subprocess.run(["mpc", "playlist"], check=True, capture_output=True, text=True)
        position = len([line for line in before.stdout.splitlines() if line.strip()]) + 1
        subprocess.run(["mpc", "add", relative], check=True)
        subprocess.run(["mpc", "play", str(position)], check=True)
    except subprocess.CalledProcessError as e:
        detail = getattr(e, "stderr", None) or getattr(e, "stdout", None)
        raise RuntimeError(f"mpc failed with exit {e.returncode}: {detail}") from e
    except FileNotFoundError as e:
        raise RuntimeError("mpc was not found. Install MPD/mpc.") from e
    print(f"Queued: {relative}")


def main():
    if len(sys.argv) < 3:
        print('Usage: python youtube_download.py "Artist" "Title"')
        sys.exit(1)

    artist = sys.argv[1]
    title = " ".join(sys.argv[2:])
    try:
        download_best(artist, title)
        queue_track(artist, title)
    except RuntimeError as e:
        print(f"Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
