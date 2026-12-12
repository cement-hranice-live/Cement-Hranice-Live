
import json
import re
import sys
import traceback
from pathlib import Path
from datetime import date, datetime, timedelta
from html import unescape
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE = "https://www.handball.cz"

# Přímé stránky týmů TJ Cement Hranice
SOURCES = {
    "Mladší žáci": (
        f"{BASE}/souteze/muzi/olk-mladsi-zaci/"
        "detail/tym/df45a8cf-5d47-44bf-a9a0-4fee276bd3dd"
    ),
    "Starší žáci": (
        f"{BASE}/souteze/muzi/olk-starsi/"
        "detail/tym/c2801dfc-4ae4-44e4-91ae-7c3e4c23e25f"
    ),
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CementHraniceLive/1.0)"
}

DATE_RE = re.compile(
    r"(?:po|út|ut|st|čt|ct|pá|pa|so|ne)?\s*"
    r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})?",
    re.IGNORECASE
)

TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
SCORE_RE = re.compile(r"^\s*(\d{1,2})\s*:\s*(\d{1,2})\s*$")


def parse_date(text):
    text = re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()
    match = DATE_RE.search(text)

    if not match:
        raise ValueError(f"Nerozpoznané datum: {text}")

    day, month, year = match.groups()

    if year:
        return date(int(year), int(month), int(day))

    today = date.today()
    result = date(today.year, int(month), int(day))

    if result < today - timedelta(days=180):
        result = date(today.year + 1, int(month), int(day))
    elif result > today + timedelta(days=180):
        result = date(today.year - 1, int(month), int(day))

    return result


def decode_html(content):
    # Některé stránky vracejí HTML zakódované jako text.
    for _ in range(4):
        decoded = unescape(content)
        if decoded == content:
            break
        content = decoded
    return content


def get_match(row, category, source_url):
    cells = [
        cell.get_text(" ", strip=True)
        for cell in row.find_all("td")
    ]

    cells = [
        re.sub(r"\s+", " ", c.replace("\xa0", " ")).strip()
        for c in cells
    ]

    full_text = row.get_text(" ", strip=True)
    full_text = re.sub(r"\s+", " ", full_text.replace("\xa0", " "))

    if not cells:
        return None

    date_text = next(
        (c for c in cells if DATE_RE.search(c)),
        full_text
    )
    match_date = parse_date(date_text)

    time_match = TIME_RE.search(full_text)
    match_time = (
        f"{time_match.group(1).zfill(2)}:{time_match.group(2)}"
        if time_match else ""
    )

    score_index = None
    score = ""

    for i, cell in enumerate(cells):
        score_match = SCORE_RE.match(cell)
        if score_match:
            score_index = i
            score = (
                f"{score_match.group(1)}:{score_match.group(2)}"
            )
            break

    candidates = []

    for i, cell in enumerate(cells):
        if not cell or i == score_index:
            continue
        if DATE_RE.search(cell):
            continue
        if TIME_RE.fullmatch(cell):
            continue
        candidates.append((i, cell))

    cement = next(
        ((i, value) for i, value in candidates
         if "cement" in value.lower()),
        None
    )

    if cement is None:
        return None

    cement_index, cement_name = cement

    opponents = [
        (i, value)
        for i, value in candidates
        if i != cement_index
    ]

    if not opponents:
        return None

    opponent_index, opponent_name = min(
        opponents,
        key=lambda item: abs(item[0] - cement_index)
    )

    if cement_index < opponent_index:
        home, away = cement_name, opponent_name
    else:
        home, away = opponent_name, cement_name

    # Nula u budoucího zápasu znamená, že se ještě nehrálo.
    if score == "0:0" and match_date >= date.today():
        score = ""

    detail = source_url

    for link in row.find_all("a", href=True):
        href = link["href"]
        if any(word in href.lower() for word in (
            "utkani", "zapas", "zápas", "match"
        )):
            detail = urljoin(BASE, href)
            break

    return {
        "category": category,
        "date": match_date.isoformat(),
        "time": match_time,
        "home": home,
        "away": away,
        "score": score,
        "url": detail
    }


def main():
    all_matches = []

    session = requests.Session()
    session.headers.update(HEADERS)

    for category, url in SOURCES.items():
        print(f"\nNAČÍTÁM: {category}")
        print(f"Zdroj: {url}")

        response = session.get(url, timeout=40)
        print(f"HTTP stav: {response.status_code}")
        response.raise_for_status()

        html = decode_html(response.text)
        soup = BeautifulSoup(html, "html.parser")

        rows = soup.select(".matches__row")

        if not rows:
            rows = soup.find_all("tr")

        print(f"Nalezené řádky: {len(rows)}")

        found = []

        for row in rows:
            if "cement" not in row.get_text(
                " ", strip=True
            ).lower():
                continue

            try:
                match = get_match(row, category, url)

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
                        match["score"] or "zatím nehráno"
                    )

            except Exception as error:
                print("Zápas přeskočen:", error)

        if not found:
            raise RuntimeError(
                f"Nebyly nalezeny žádné zápasy: {category}. "
                "Původní matches.json zůstává zachován."
            )

        print(f"Úspěšně načteno: {len(found)}")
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

    all_matches = list(unique.values())
    all_matches.sort(key=lambda m: (m["date"], m["time"]))

    output = {
        "updatedAt": datetime.now().astimezone().isoformat(),
        "status": "success",
        "matches": all_matches
    }

    output_path = (
        Path(__file__).resolve().parent.parent / "matches.json"
    )

    temp_path = output_path.with_suffix(".tmp")

    temp_path.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    temp_path.replace(output_path)

    print("\n================================")
    print("AKTUALIZACE ÚSPĚŠNĚ DOKONČENA")
    print("Celkem zápasů:", len(all_matches))
    print("Mladší a starší žáci načteni.")
    print("Soubor:", output_path)
    print("================================")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("\nCHYBA AKTUALIZACE:", error)
        traceback.print_exc()
        sys.exit(1)
