#!/usr/bin/env python3
"""
youtube_best.py

Find the "best" YouTube video for an artist + title using yt-dlp + simple heuristics.

Usage:
    python youtube_best.py "Peaches" "Rock Show"
    python youtube_best.py "Kraftwerk" "Radioactivity - 2009 Remaster"
"""

import subprocess
import sys
import re
from typing import List, Dict, Optional

def clean_query(artist: str, title: str) -> str:
    """Remove common noise that hurts search quality."""
    junk = [
        r"\s*-\s*remastered.*",
        r"\s*\(remastered.*\)",
        r"\s*-\s*\d{4}\s*remaster.*",
        r"\s*\(re-?recorded\)",
        r"\s*\(rechargeable version\)",
        r"\s*-\s*remaster.*",
        r"\s*\(.*?version.*?\)",
    ]
    cleaned = title
    for pattern in junk:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return f"{artist} {cleaned}"

def search_top_n(query: str, n: int = 5) -> List[Dict]:
    """Return top N YouTube results as list of dicts."""
    cmd = [
        "yt-dlp",
        "--flat-playlist",
        "--print", "%(id)s\t%(title)s\t%(uploader)s\t%(channel)s",
        f"ytsearch{n}:{query}"
    ]
    try:
        output = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL).strip()
    except subprocess.CalledProcessError:
        return []

    results = []
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        vid_id, title, uploader = parts[0], parts[1], parts[2]
        channel = parts[3] if len(parts) > 3 else uploader
        results.append({
            "id": vid_id,
            "title": title,
            "uploader": uploader,
            "channel": channel,
            "url": f"https://www.youtube.com/watch?v={vid_id}",
        })
    return results

def score_result(result: Dict, artist: str) -> int:
    """Higher score = better match. Simple heuristic."""
    score = 0
    title = result["title"].lower()
    uploader = (result["uploader"] or "").lower()
    channel = (result["channel"] or "").lower()
    artist_l = artist.lower()

    # Strong positive signals
    if "official music video" in title or "official video" in title:
        score += 100
    elif "official audio" in title:
        score += 80
    elif "official" in title:
        score += 60

    if "topic" in uploader or "topic" in channel:
        score += 50          # YouTube Topic channels are usually clean
    if "vevo" in uploader or "vevo" in channel:
        score += 40

    # Artist name in uploader/channel is a good sign
    if artist_l in uploader or artist_l in channel:
        score += 30

    # Negative signals
    if any(x in title for x in ["cover", "karaoke", "live", "concert", "full album", "playlist"]):
        score -= 100
    if "lyrics" in title and "official" not in title:
        score -= 15

    # Prefer shorter, cleaner titles slightly
    if len(result["title"]) < 80:
        score += 5

    return score

def pick_best(results: List[Dict], artist: str) -> Optional[Dict]:
    if not results:
        return None
    scored = [(score_result(r, artist), r) for r in results]
    scored.sort(key=lambda x: x[0], reverse=True)
    best_score, best = scored[0]
    best["score"] = best_score
    return best

def main():
    if len(sys.argv) < 3:
        print("Usage: python youtube_best.py \"Artist\" \"Title\"")
        sys.exit(1)

    artist = sys.argv[1]
    title = " ".join(sys.argv[2:])

    query = clean_query(artist, title)
    print(f"Searching: {query}\n")

    results = search_top_n(query, n=5)
    if not results:
        print("No results found.")
        return

    best = pick_best(results, artist)
    print("Top results (scored):")
    for r in results:
        s = score_result(r, artist)
        marker = " ← best" if r["id"] == best["id"] else ""
        print(f"  [{s:3d}] {r['uploader'][:30]:30} | {r['title'][:60]}{marker}")

    print("\nBest pick:")
    print(f"  {best['uploader']}")
    print(f"  {best['title']}")
    print(f"  {best['url']}")
    print(f"  (score: {best['score']})")

if __name__ == "__main__":
    main()
    