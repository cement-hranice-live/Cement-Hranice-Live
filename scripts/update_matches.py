
import json
import re
import sys
from pathlib import Path
from datetime import datetime, date
from html import unescape

import requests
from bs4 import BeautifulSoup

BASE = "https://handball.cz"

SOURCES = {
    "Mladší žáci": (
        BASE + "/souteze/muzi/olk-mladsi-zaci/"
        "detail/tym/df45a8cf-5d47-44bf-a9a0-4fee276bd3dd"
    ),
    "Starší žáci": (
        BASE + "/souteze/muzi/olk-starsi/"
        "detail/tym/c2801dfc-4ae4-44e4-91ae-7c3e4c23e25f"
    ),
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36"
}


def clean(value):
    return re.sub(r"\s+", " ", unescape(value)).strip()


def parse_date(value):
    match = re.search(
        r"(\d{1,2})\.\s*(\d{1,2})\.(?:\s*(\d{4}))?",
        value
    )

    if not match:
        raise ValueError("Datum nenalezeno: " + value)

    day, month, year = match.groups()
    today = date.today()

    if year:
        return date(int(year), int(month), int(day))

    result = date(today.year, int(month), int(day))

    if result < today.replace(month=1, day=1) - __import__("datetime").timedelta(days=180):
        result = date(today.year + 1, int(month), int(day))

    return result


def read_match(row, category, source):
    cells = row.find_all("td")

    if len(cells) < 2:
        return None

    date_text = clean(cells[0].get_text(" ", strip=True))
    match_date = parse_date(date_text)

    time_match = re.search(
        r"\b([01]?\d|2[0-3]):([0-5]\d)\b",
        row.get_text(" ", strip=True)
    )

    match_time = (
        time_match.group(1).zfill(2) + ":" + time_match.group(2)
        if time_match else ""
    )

    teams = []

    for span in row.find_all("span"):
        name = clean(span.get_text(" ", strip=True))

        if (
            name
            and "cement" not in name.lower()
            and len(name) > 2
            and name not in teams
        ):
            teams.append(name)

    cement_span = [
        clean(span.get_text(" ", strip=True))
        for span in row.find_all("span")
        if "cement" in clean(span.get_text(" ", strip=True)).lower()
    ]

    if not cement_span:
        return None

    cement = cement_span[0]

    # Vybereme soupeře z textových částí řádku.
    team_candidates = []

    for element in row.find_all(["span", "b", "strong"]):
        name = clean(element.get_text(" ", strip=True))

        if (
            name
            and len(name) > 2
            and not re.search(r"\d{1,2}\.\s*\d{1,2}\.", name)
            and not re.search(r"\d{1,2}:\d{2}", name)
            and not re.fullmatch(r"\d+\s*:\s*\d+", name)
        ):
            if name not in team_candidates:
                team_candidates.append(name)

    team_candidates = [
        name for name in team_candidates
        if not re.search(r"cement", name, re.I) or name == cement
    ]

    opponents = [name for name in team_candidates if name != cement]

    if not opponents:
        # Záložní čtení názvů z buněk tabulky.
        for cell in cells[1:]:
            name = clean(cell.get_text(" ", strip=True))
            if (
                name
                and "cement" not in name.lower()
                and not re.search(r"\d{1,2}:\d{2}", name)
                and not re.fullmatch(r"\d+\s*:\s*\d+", name)
            ):
                opponents.append(name)

    if not opponents:
        return None

    opponent = opponents[0]

    # Určení domácího a hostujícího týmu podle pořadí v řádku.
    spans = [
        clean(span.get_text(" ", strip=True))
        for span in row.find_all("span")
    ]

    spans = [s for s in spans if s]

    if cement in spans and opponent in spans:
        home, away = (
            (cement, opponent)
            if spans.index(cement) < spans.index(opponent)
            else (opponent, cement)
        )
    else:
        home, away = opponent, cement

    score = ""

    for element in row.find_all(["td", "span", "b", "strong"]):
        value = clean(element.get_text(" ", strip=True))
        score_match = re.fullmatch(r"(\d{1,2})\s*:\s*(\d{1,2})", value)

        if score_match:
            score = (
                score_match.group(1) + ":" + score_match.group(2)
            )
            break

    if score == "0:0" and match_date >= date.today():
        score = ""

    return {
        "category": category,
        "date": match_date.isoformat(),
        "time": match_time,
        "home": home,
        "away": away,
        "score": score,
        "url": source
    }


def main():
    session = requests.Session()
    session.headers.update(HEADERS)

    all_matches = []

    for category, url in SOURCES.items():
        print("\nSOUTĚŽ:", category)

        response = session.get(url, timeout=40)
        response.raise_for_status()

        html = response.text

        # Odstranění případného vícenásobného HTML kódování.
        for _ in range(3):
            decoded = unescape(html)
            if decoded == html:
                break
            html = decoded

        soup = BeautifulSoup(html, "html.parser")

        rows = soup.select("tr.matches__row")

        print("ŘÁDKY TABULKY:", len(rows))

        if not rows:
            raise RuntimeError(
                "Stránka neobsahuje rozpoznatelné řádky zápasů."
            )

        found = []

        for row in rows:
            try:
                match = read_match(row, category, url)

                if match:
                    found.append(match)
                    print(
                        match["date"],
                        match["time"],
                        match["home"],
                        "-",
                        match["away"],
                        match["score"]
                    )
            except Exception as error:
                print("Přeskočen řádek:", error)

        print("NAČTENO:", len(found))

        if not found:
            raise RuntimeError(
                "Nebyl rozpoznán žádný zápas v kategorii " + category
            )

        all_matches.extend(found)

    unique = {}

    for match in all_matches:
        key = (
            match["category"],
            match["date"],
            match["time"],
            match["home"],
            match["away"]
        )
        unique[key] = match

    matches = list(unique.values())
    matches.sort(key=lambda m: (m["date"], m["time"]))

    output = {
        "updatedAt": datetime.now().astimezone().isoformat(),
        "status": "success",
        "matches": matches
    }

    path = Path(__file__).resolve().parent.parent / "matches.json"
    temp = path.with_suffix(".tmp")

    temp.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    temp.replace(path)

    print("\nCELKEM ZÁPASŮ:", len(matches))
    print("AKTUALIZACE DOKONČENA")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("CHYBA:", error)
        sys.exit(1)
