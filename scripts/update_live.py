import json
import re
import subprocess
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
DETAIL_RE = re.compile(
    r"/(?:zapas/detail|detail/zapas)/[0-9a-fA-F-]{36}(?:$|[?#])"
)

# Oficiální identifikátory typů událostí z frontendového kódu ČSH.
EVENT_TYPES = {
    1: ("goal", "Gól"),
    2: ("goal_7m", "Gól ze sedmičky"),
    3: ("missed_7m", "Neproměněná sedmička"),
    4: ("two_minutes", "Vyloučení na 2 minuty"),
    5: ("yellow_card", "Žlutá karta"),
    6: ("red_card", "Červená karta"),
    7: ("red_card_plus", "Červená karta + diskvalifikace"),
    8: ("blue_card", "Modrá karta"),
    9: ("timeout", "Oddechový čas"),
}


def load_matches():
    data = json.loads(MATCHES_FILE.read_text(encoding="utf-8"))
    return data.get("matches", [])


def extract_detail_match(html):
    """Rozbalí veřejná Nuxt data ČSH, včetně kompletní časové osy utkání."""
    payload = re.search(
        r"window\.__NUXT__\s*=\s*(.*?)</script>",
        html,
        re.DOTALL
    )
    if not payload:
        return None

    expression = payload.group(1).strip().rstrip(";")
    node_code = r"""
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync(0, 'utf8');
const page = vm.runInNewContext('(' + source + ')', {}, {timeout:8000});
const match = page && page.data && page.data[0] && page.data[0].match;
if (!match || typeof match !== 'object') {
  throw new Error('Detail utkání neobsahuje data[0].match');
}
process.stdout.write(JSON.stringify(match));
"""
    result = subprocess.run(
        ["node", "-e", node_code],
        input=expression,
        text=True,
        capture_output=True,
        timeout=15
    )
    if result.returncode != 0:
        raise RuntimeError("ČSH Nuxt data: " + result.stderr[:1200])
    return json.loads(result.stdout)


def parse_match_time(value):
    """Převede čas ČSH 00:18:18 na sekundy od začátku poločasu a MM:SS."""
    value = str(value or "").strip()
    parts = value.split(":")
    if len(parts) == 3:
        hours, minutes, seconds = (int(part) for part in parts)
        total = hours * 3600 + minutes * 60 + seconds
    elif len(parts) == 2:
        minutes, seconds = (int(part) for part in parts)
        total = minutes * 60 + seconds
    else:
        return None, ""

    total_minutes, seconds = divmod(total, 60)
    return total, f"{total_minutes:02d}:{seconds:02d}"


def period_label(period_id):
    labels = {
        1: "1. POLOČAS",
        2: "2. POLOČAS",
        3: "PRODLOUŽENÍ",
        4: "PRODLOUŽENÍ",
        5: "ROZSTŘEL",
    }
    return labels.get(period_id, f"{period_id}. ČÁST" if period_id else "UTKÁNÍ")


def normalize_events(detail, now):
    raw_events = detail.get("events") or []
    home_id = str(detail.get("homeCompetitionTeamId") or "")
    away_id = str(detail.get("guestCompetitionTeamId") or "")
    home_name = str(detail.get("homeTeamName") or "")
    away_name = str(detail.get("guestTeamName") or "")

    events = []
    for raw in raw_events:
        try:
            event_type_id = int(raw.get("competitionMatchEventTypeId") or 0)
            period_id = int(raw.get("periodTypeId") or 0)
        except (TypeError, ValueError):
            continue

        event_type, label = EVENT_TYPES.get(
            event_type_id,
            ("other", "Další událost")
        )
        seconds, display_time = parse_match_time(raw.get("matchTime"))
        if seconds is None:
            continue

        team_id = str(raw.get("competitionTeamId") or "")
        if team_id and team_id == home_id:
            side, team_name = "home", home_name
        elif team_id and team_id == away_id:
            side, team_name = "away", away_name
        else:
            side, team_name = "", ""

        home_score = raw.get("homeTeamScore")
        away_score = raw.get("guestTeamScore")
        score = ""
        if event_type_id in (1, 2) and home_score is not None and away_score is not None:
            score = f"{home_score}:{away_score}"

        events.append({
            "id": str(raw.get("id") or ""),
            "period": period_id,
            "periodLabel": period_label(period_id),
            "seconds": seconds,
            "time": display_time,
            "type": event_type,
            "label": label,
            "team": team_name,
            "side": side,
            "player": str(raw.get("playerName") or ""),
            "number": raw.get("playerNumber"),
            "score": score,
        })

    events.sort(key=lambda event: (event["period"], event["seconds"]))
    if not events:
        return [], [], [], 0, "", ""

    current_period = max(event["period"] for event in events)
    current_period_events = [
        event for event in events if event["period"] == current_period
    ]
    latest = max(current_period_events, key=lambda event: event["seconds"])
    match_clock = latest["time"]

    timeouts = [
        {
            "id": event["id"],
            "team": event["team"],
            "player": event["player"],
            "time": event["time"],
            "period": event["period"],
        }
        for event in events if event["type"] == "timeout"
    ]

    # Aktivní tresty se odhadnou podle poslední zaznamenané akce.
    # ČSH v této struktuře neposkytuje samostatný běžící stav časomíry.
    penalties = []
    for event in current_period_events:
        if event["type"] != "two_minutes":
            continue
        elapsed = max(0, latest["seconds"] - event["seconds"])
        if elapsed >= 120:
            continue
        penalties.append({
            "id": event["id"],
            "team": event["team"],
            "player": event["player"],
            "number": event["number"],
            "time": event["time"],
            "period": event["period"],
            "durationSeconds": 120,
            "startedAt": now.timestamp() - elapsed,
            "estimated": True,
        })

    return (
        events,
        timeouts,
        penalties,
        current_period,
        period_label(current_period),
        match_clock
    )


def main():
    prague = ZoneInfo("Europe/Prague")
    now = datetime.now(prague)
    session = requests.Session()
    session.headers.update(HEADERS)

    candidates = []
    for match in load_matches():
        if not DETAIL_RE.search(match.get("url", "")):
            continue
        if not match.get("time") or match["time"] == "00:00":
            continue
        try:
            kickoff = datetime.fromisoformat(
                match["date"] + "T" + match["time"]
            ).replace(tzinfo=prague)
        except (ValueError, TypeError):
            continue
        if now - timedelta(minutes=150) <= kickoff <= now + timedelta(minutes=15):
            candidates.append((kickoff, match))

    result = {
        # Čas kontroly se mění při každém běhu; updatedAt zůstává časem
        # poslední skutečné změny živých dat.
        "checkedAt": now.isoformat(),
        "updatedAt": now.isoformat(),
        "status": "idle",
        "match": None
    }

    if candidates:
        _, match = min(
            candidates,
            key=lambda item: abs((item[0] - now).total_seconds())
        )
        response = session.get(match["url"], timeout=35)
        response.raise_for_status()

        title = ""
        title_match = re.search(
            r"<title[^>]*>(.*?)</title>",
            response.text,
            re.I | re.S
        )
        if title_match:
            title = re.sub(r"\s+", " ", title_match.group(1)).strip()

        score_match = re.search(r"\b(\d{1,2})\s*:\s*(\d{1,2})\b", title)
        score = (
            f"{score_match.group(1)}:{score_match.group(2)}"
            if score_match else match.get("score", "")
        )

        detail = None
        try:
            detail = extract_detail_match(response.text)
        except Exception as error:
            print("ČSH Nuxt parser – použiji bezpečný fallback:", str(error))

        events = []
        timeouts = []
        penalties = []
        period = ""
        period_text = ""
        match_clock = ""
        home_name = match.get("home", "")
        away_name = match.get("away", "")
        home_score = ""
        away_score = ""
        venue = match.get("venue", "")

        if detail:
            home_name = detail.get("homeTeamName") or home_name
            away_name = detail.get("guestTeamName") or away_name
            home_score = detail.get("homeTeamScore")
            away_score = detail.get("guestTeamScore")
            if home_score is not None and away_score is not None:
                score = f"{home_score}:{away_score}"
            venue = venue or detail.get("sportFieldName", "")

            (
                events,
                timeouts,
                penalties,
                period,
                period_text,
                match_clock
            ) = normalize_events(detail, now)

        # Záložní čtení staršího formátu, pokud ČSH Nuxt data neposkytne.
        if not events:
            event_times = re.findall(
                r'matchTime:"([^"]+)"',
                response.text
            )
            if event_times:
                _, match_clock = parse_match_time(event_times[0])

        latest_event = events[-1] if events else {}
        status = "score_available" if (
            events or (score and score != "0:0")
        ) else "waiting"

        result = {
            "updatedAt": now.isoformat(),
            "status": status,
            "match": {
                "category": match.get("category", ""),
                "date": match.get("date", ""),
                "scheduledTime": match.get("time", ""),
                "home": home_name,
                "away": away_name,
                "homeLogo": match.get("homeLogo", ""),
                "awayLogo": match.get("awayLogo", ""),
                "venue": venue,
                "score": score,
                "homeScore": home_score,
                "awayScore": away_score,
                "period": period,
                "periodLabel": period_text,
                "matchClock": match_clock,
                "clockDescription": "čas poslední zaznamenané akce",
                "lastEventTime": latest_event.get("time", match_clock),
                "eventsCount": len(events),
                "events": events,
                "timeouts": timeouts,
                "penalties": penalties,
                "detailUrl": match["url"]
            }
        }

    if LIVE_FILE.exists():
        try:
            previous = json.loads(LIVE_FILE.read_text(encoding="utf-8"))
            comparable_previous = {
                key: value for key, value in previous.items()
                if key not in ("updatedAt", "checkedAt")
            }
            comparable_result = {
                key: value for key, value in result.items()
                if key not in ("updatedAt", "checkedAt")
            }
            if comparable_previous == comparable_result:
                result["updatedAt"] = previous.get(
                    "updatedAt", result["updatedAt"]
                )
        except (ValueError, OSError):
            pass

    LIVE_FILE.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    print("LIVE DATA:", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
