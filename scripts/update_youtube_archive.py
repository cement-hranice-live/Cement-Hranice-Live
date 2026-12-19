#!/usr/bin/env python3
"""Synchronizuje veřejné YouTube playlisty do archiv.json a odstraňuje smazaná videa."""
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import requests

PLAYLISTS = {
    "PLPLyQs5T_Fak": "liga",
    "PLKjCxWZsDjuY": "turnaje",
}
FEED_URL = "https://www.youtube.com/feeds/videos.xml?playlist_id={}"
OEMBED_URL = "https://www.youtube.com/oembed"
ARCHIVE_PATH = Path("archiv.json")
NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}


def video_id_from_url(value):
    match = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", str(value or ""))
    return match.group(1) if match else None


def video_date(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.date().isoformat()
    except (ValueError, AttributeError):
        return datetime.now().date().isoformat()


def remove_unavailable_videos(archive, session):
    """Odstraní jen videa, u nichž YouTube jednoznačně vrátí HTTP 404."""
    kept = []
    removed = []

    for item in archive:
        watch = str(item.get("watch", ""))
        video_id = video_id_from_url(watch)

        # Ne-YouTube záznamy (např. DCAST) ponecháme beze změny.
        if not video_id or "youtube" not in watch and "youtu.be" not in watch:
            kept.append(item)
            continue

        response = session.get(
            OEMBED_URL,
            params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
            timeout=25,
        )

        if response.status_code == 404:
            removed.append(video_id)
            print(f"Odstraněno nedostupné YouTube video: {video_id}")
        elif response.status_code == 200:
            kept.append(item)
        else:
            # Při dočasné chybě nebo omezení API raději nic nemažeme.
            response.raise_for_status()
            raise RuntimeError(
                f"Neočekávaná odpověď YouTube oEmbed pro {video_id}: "
                f"HTTP {response.status_code}"
            )

    return kept, removed


def main():
    if ARCHIVE_PATH.exists():
        archive = json.loads(ARCHIVE_PATH.read_text(encoding="utf-8"))
        if not isinstance(archive, list):
            raise ValueError("archiv.json musí obsahovat seznam záznamů.")
    else:
        archive = []

    session = requests.Session()
    session.headers.update({"User-Agent": "CementHraniceArchive/1.1"})

    # Nejdříve ověříme existující videa. Při chybě kontroly se archiv nezmění.
    archive, removed = remove_unavailable_videos(archive, session)

    by_id = {}
    for item in archive:
        video_id = video_id_from_url(item.get("watch", ""))
        if video_id:
            by_id[video_id] = item

    found = 0

    for playlist_id, category in PLAYLISTS.items():
        url = FEED_URL.format(playlist_id)
        response = session.get(url, timeout=30)
        response.raise_for_status()
        root = ET.fromstring(response.content)

        entries = root.findall("atom:entry", NS)
        print(f"Playlist {playlist_id}: {len(entries)} položek v RSS")

        for entry in entries:
            video_id = entry.findtext("yt:videoId", default="", namespaces=NS).strip()
            title = entry.findtext("atom:title", default="Záznam utkání", namespaces=NS).strip()
            published = entry.findtext("atom:published", default="", namespaces=NS).strip()
            if not video_id:
                continue

            date = video_date(published)
            date_label = datetime.fromisoformat(date).strftime("%d. %m. %Y").lstrip("0").replace(". 0", ". ")
            item = {
                "category": category,
                "title": title or "Záznam utkání",
                "date": date,
                "dateLabel": date_label,
                "watch": f"https://www.youtube.com/watch?v={video_id}",
            }
            if video_id in by_id:
                by_id[video_id].update(item)
            else:
                archive.append(item)
                by_id[video_id] = item
                found += 1

    archive.sort(key=lambda item: str(item.get("date", "")), reverse=True)
    ARCHIVE_PATH.write_text(
        json.dumps(archive, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"Archiv obsahuje {len(archive)} záznamů; "
        f"nově přidáno {found}, odstraněno {len(removed)}."
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Chyba synchronizace YouTube archivu: {exc}", file=sys.stderr)
        raise
