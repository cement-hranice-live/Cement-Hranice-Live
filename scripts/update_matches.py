
import json
import re
import sys
import traceback
from html import unescape
from pathlib import Path
from datetime import date, datetime, timedelta
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE = "https://www.handball.cz"

SOURCES = {
    "Mladší žáci": f"{BASE}/souteze/muzi/olk-mladsi-zaci",
    "Starší žáci": f"{BASE}/souteze/starsi-zaci/olk-starsi",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
}

DATE_RE = re.compile(
    r"(\d{1,2})\.\s*(\d{1,2})\.(?:\s*(\d{4}))?"
)
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
SCORE_RE = re.compile(r"^(\d{1,2})\s*:\s*(\d{1,2})$")


def parse_date(text):
    match = DATE_RE.search(text)

    if not match:
        raise ValueError(f"Nerozpoznané datum: {text}")

    day, month, year = match.groups()
    today = date.today()

    if year:
        return date(int(year), int(month), int(day))

    result = date(today.year, int(month), int(day))

    if result < today - timedelta(days=180):
        result = date(today.year + 1, int(month), int(day))
    elif result > today + timedelta(days=180):
        result = date(today.year - 1, int(month), int(day))

    return result


def decode_html(content):
    for _ in range(3):
        decoded = unescape(content)
        if decoded == content:
            break
        content = decoded
    return content


def clean_cell(cell):
    return re.sub(
        r"\s+", " ",
        cell.get_text(" ", strip=True).replace("\xa0", " ")
    ).strip()


def parse_row(row, category, source_url):
    cells = [
        clean_cell(cell)
        for cell in row.find_all("td")
    ]

    full_text = clean_cell(row)

    if "cement hranice" not in full_text.lower():
        return None

    date_cell = next(
        (value for value in cells if DATE_RE.search(value)),
        full_text
    )

    match_date = parse_date(date_cell)

    time = ""
    for value in cells:
        time_match = TIME_RE.search(date_text)
        if time_match:
            time = (
                time_match.group(1).zfill(2)
                + ":" + time_match.group(2)
            )
            break

    score = ""
    for value in cells:
        score_match = SCORE_RE.fullmatch(value)
        if score_match:
            score = (
                score_match.group(1)
                + ":" + score_match.group(2)
            )
            break

    teams = []

    for value in cells:
        if not value:
            continue
        if DATE_RE.search(value):
            continue
        if TIME_RE.fullmatch(value):
            continue
        if SCORE_RE.fullmatch(value):
            continue

        teams.append(value)

    # Odstranění případných duplicitních názvů buněk.
    unique_teams = []
    for team in teams:
        if team not in unique_teams:
            unique_teams.append(team)

    cement_index = next(
        (
            i for i, team in enumerate(unique_teams)
            if "cement hranice" in team.lower()
        ),
        None
    )

    if cement_index is None or len(unique_teams) < 2:
        return None

    # V soutěžním řádku jsou nejprve domácí a potom hosté.
    if len(unique_teams) >= 2:
        home = unique_teams[0]
        away = unique_teams[1]
    else:
        return None

    # Oficiální rozpis používá 0:0 jako neodehraný zápas.
    if score == "0:0":
        score = ""

    detail = source_url

    href = row.get("data-href")
    if href:
        detail = urljoin(BASE, href)
    else:
        link = row.find("a", href=True)
        if link:
            detail = urljoin(BASE, link["href"])

    return {
        "category": category,
        "date": match_date.isoformat(),
        "time": time,
        "home": home,
        "away": away,
        "score": score,
        "url": detail
    }


def main():
    session = requests.Session()
    session.headers.update(HEADERS)

    all_matches = []

    for category, url in SOURCES.items():
        print(f"\nNAČÍTÁM: {category}")
        print("Zdroj:", url)

        response = session.get(url, timeout=40)
        print("HTTP:", response.status_code)
        response.raise_for_status()

        html = decode_html(response.text)
        soup = BeautifulSoup(html, "html.parser")

        rows = soup.select("tr.matches__row")

        print("Nalezené zápasové řádky:", len(rows))

        if not rows:
            raise RuntimeError(
                f"Na stránce {category} nebyly nalezeny "
                "řádky tr.matches__row."
            )

        found = []

        for row in rows:
            if "cement hranice" not in row.get_text(
                " ", strip=True
            ).lower():
                continue

            try:
                match = parse_row(row, category, url)

                if match:
                    found.append(match)
                    print(
                        match["date"],
                        match["time"],
                        "|",
                        match["home"],
                        "-",
                        match["away"],
                        "|",
                        match["score"] or "bez výsledku"
                    )

            except Exception as error:
                print("Řádek přeskočen:", error)

        if not found:
            raise RuntimeError(
                f"Stránka obsahuje zápasy, ale nepodařilo se "
                f"zpracovat utkání Cementu: {category}."
            )

        print("Načteno zápasů:", len(found))
        all_matches.extend(found)

    # Odstranění duplicit.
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

    all_matches = list(unique.values())
    all_matches.sort(
        key=lambda item: (item["date"], item["time"])
    )

    output = {
        "updatedAt": datetime.now().astimezone().isoformat(),
        "status": "success",
        "matches": all_matches
    }

    root = Path(__file__).resolve().parent.parent
    output_path = root / "matches.json"
    temp_path = root / "matches.tmp"

    temp_path.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    temp_path.replace(output_path)

    print("\n================================")
    print("AKTUALIZACE DOKONČENA")
    print("Celkem zápasů:", len(all_matches))
    print("Soubor matches.json uložen.")
    print("================================")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("\nCHYBA AKTUALIZACE:", error)
        traceback.print_exc()
        sys.exit(1)
