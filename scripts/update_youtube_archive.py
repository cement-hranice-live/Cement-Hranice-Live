#!/usr/bin/env python3
"""Synchronizuje dvě veřejné YouTube playlisty do archiv.json."""
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from email.utils import parsedate_to_datetime

import requests

PLAYLISTS = {
    "PLPLyQs5T_Fak": "liga",
    "PLKjCxWZsDjuY": "turnaje",
}
FEED_URL = "https://www.youtube.com/feeds/videos.xml?playlist_id={}"
ARCHIVE_PATH = Path("archiv.json")
NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}


def video_date(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.date().isoformat()
    except (ValueError, AttributeError):
        return datetime.now().date().isoformat()


def main():
    if ARCHIVE_PATH.exists():
        archive = json.loads(ARCHIVE_PATH.read_text(encoding="utf-8"))
        if not isinstance(archive, list):
            raise ValueError("archiv.json musí obsahovat seznam záznamů.")
    else:
        archive = []

    # Stávající záznamy ponecháme; nová videa doplníme podle ID.
    by_id = {}
    for item in archive:
        watch = str(item.get("watch", ""))
        match = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", watch)
        if match:
            by_id[match.group(1)] = item

    session = requests.Session()
    session.headers.update({"User-Agent": "CementHraniceArchive/1.0"})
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
                # Aktualizujeme zařazení, ale zachováme ostatní ručně doplněná data.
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
    print(f"Archiv obsahuje {len(archive)} videí; nově přidáno {found}.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Chyba synchronizace YouTube archivu: {exc}", file=sys.stderr)
        raise
