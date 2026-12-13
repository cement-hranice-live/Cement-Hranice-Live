import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
MATCHES_FILE = ROOT / "matches.json"
LIVE_FILE = ROOT / "live.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CementHraniceLive/1.0)"
}


def load_matches():
    data = json.loads(MATCHES_FILE.read_text(encoding="utf-8"))
    return data.get("matches", [])


def main():
    prague = ZoneInfo("Europe/Prague")
    now = datetime.now(prague)
    session = requests.Session()
    session.headers.update(HEADERS)

    candidates = []
    for match in load_matches():
        if not re.search(r"/(?:zapas/detail|detail/zapas)/[0-9a-fA-F-]{36}(?:$|[?#])", match.get("url", "")):
            continue
        if not match.get("time") or match["time"] == "00:00":
            continue
        try:
            kickoff = datetime.fromisoformat(
                match["date"] + "T" + match["time"]
            ).replace(tzinfo=prague)
        except ValueError:
            continue
        if now - timedelta(minutes=150) <= kickoff <= now + timedelta(minutes=15):
            candidates.append((kickoff, match))

    result = {
        "updatedAt": now.isoformat(),
        "status": "idle",
        "match": None
    }

    if candidates:
        _, match = min(candidates, key=lambda item: abs((item[0] - now).total_seconds()))
        response = session.get(match["url"], timeout=35)
        response.raise_for_status()

        title = ""
        title_match = re.search(r"<title[^>]*>(.*?)</title>", response.text, re.I | re.S)
        if title_match:
            title = re.sub(r"\s+", " ", title_match.group(1)).strip()

        score_match = re.search(r"\b(\d{1,2})\s*:\s*(\d{1,2})\b", title)
        score = (
            f"{score_match.group(1)}:{score_match.group(2)}"
            if score_match else match.get("score", "")
        )

        event_times = re.findall(
            r'matchTime:"([^"]+)"',
            response.text
        )
        last_event = event_times[-1] if event_times else ""
        if last_event:
            parts = last_event.split(":")
            last_event = ":".join(parts[-2:]) if len(parts) >= 2 else last_event

        result = {
            "updatedAt": now.isoformat(),
            "status": "score_available" if (event_times or (score and score != "0:0")) else "waiting",
            "match": {
                "category": match.get("category", ""),
                "date": match.get("date", ""),
                "scheduledTime": match.get("time", ""),
                "home": match.get("home", ""),
                "away": match.get("away", ""),
                "homeLogo": match.get("homeLogo", ""),
                "awayLogo": match.get("awayLogo", ""),
                "venue": match.get("venue", ""),
                "score": score,
                "lastEventTime": last_event,
                "eventsCount": len(event_times),
                "detailUrl": match["url"]
            }
        }

    # Keep the previous timestamp when the published state has not changed,
    # avoiding unnecessary commits and page rebuilds every five minutes.
    if LIVE_FILE.exists():
        try:
            previous = json.loads(LIVE_FILE.read_text(encoding="utf-8"))
            comparable_previous = {k: v for k, v in previous.items() if k != "updatedAt"}
            comparable_result = {k: v for k, v in result.items() if k != "updatedAt"}
            if comparable_previous == comparable_result:
                result["updatedAt"] = previous.get("updatedAt", result["updatedAt"])
        except (ValueError, OSError):
            pass

    LIVE_FILE.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    print("LIVE DATA:", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
