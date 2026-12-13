
import json
import re
import sys
from pathlib import Path
from datetime import datetime, date, timedelta
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from html import unescape

BASE = "https://www.handball.cz"

SOURCES = {
    "Mladší žáci": f"{BASE}/souteze/muzi/olk-mladsi-zaci",
    "Starší žáci": f"{BASE}/souteze/muzi/olk-starsi",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CementHraniceLive/1.0)"
}

DATE_RE = re.compile(
    r"\b(?:po|út|ut|st|čt|ct|pá|pa|so|ne)\s*"
    r"(\d{1,2})\.\s*(\d{1,2})\.(?:\s*(\d{4}))?",
    re.IGNORECASE
)

TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
SCORE_RE = re.compile(r"^\s*(\d{1,2})\s*:\s*(\d{1,2})\s*$")


def parse_date(text):
    match = DATE_RE.search(text)

    if not match:
        match = re.search(
            r"\b(\d{1,2})\.\s*(\d{1,2})\.(?:\s*(\d{4}))?",
            text
        )

    if not match:
        raise ValueError("Datum zápasu nebylo rozpoznáno: " + text)

    day, month, year = match.groups()
    today = date.today()

    if year:
        return date(int(year), int(month), int(day))

    year = today.year
    result = date(year, int(month), int(day))

    if result < today - timedelta(days=180):
        result = date(year + 1, int(month), int(day))
    elif result > today + timedelta(days=180):
        result = date(year - 1, int(month), int(day))

    return result


def get_match(row, category, source_url, match_id=None):
    cells = [
        cell.get_text(" ", strip=True)
        for cell in row.find_all("td")
    ]

    cells = [re.sub(r"\s+", " ", c).strip() for c in cells]
    full_text = row.get_text(" ", strip=True)

    date_text = next(
        (c for c in cells if DATE_RE.search(c)),
        full_text
    )

    match_date = parse_date(date_text)

    # Nejdříve najdeme výsledek zápasu.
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

    # Čas hledáme mimo buňku s výsledkem.
    # Pokud je uveden přímo u data, použijeme ho přednostně.
    time_match = TIME_RE.search(date_text)

    if not time_match:
        for i, cell in enumerate(cells):
            if i == score_index:
                continue

            time_match = TIME_RE.search(cell)

            if time_match:
                break

    match_time = (
        f"{time_match.group(1).zfill(2)}:{time_match.group(2)}"
        if time_match else ""
    )

    candidates = []

    for i, cell in enumerate(cells):
        if not cell or i == score_index:
            continue

        if DATE_RE.search(cell):
            continue

        if TIME_RE.fullmatch(cell):
            continue

        candidates.append((i, cell))

    cement_index = next(
        (i for i, value in candidates if "cement" in value.lower()),
        None
    )

    if cement_index is None:
        return None

    opponents = [
        (i, value)
        for i, value in candidates
        if i != cement_index
    ]

    if not opponents:
        return None

    opponent_index, opponent = min(
        opponents,
        key=lambda item: abs(item[0] - cement_index)
    )

    cement_name = next(
        value for i, value in candidates if i == cement_index
    )

    if cement_index < opponent_index:
        home, away = cement_name, opponent
    else:
        home, away = opponent, cement_name

    # Budoucí utkání s výsledkem 0:0 ještě nemají odehraný výsledek.
    if score == "0:0" and match_date >= date.today():
        score = ""

    detail = (
        f"{source_url.rstrip('/')}/detail/zapas/{match_id}"
        if match_id else source_url
    )

    if not match_id:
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
        print(f"\nNačítám: {category}")

        response = session.get(url, timeout=40)
        response.raise_for_status()

        soup = BeautifulSoup(
            unescape(response.text),
            "html.parser"
        )

        rows = soup.select("tr.matches__row")

        if not rows:
            rows = [
                row for row in soup.find_all("tr")
                if "cement" in row.get_text(" ", strip=True).lower()
            ]

        found = []

        # Match IDs are embedded in the public Nuxt page data in the same
        # order as the rendered match rows. Fail safely if the structure changes.
        match_ids = re.findall(
            r'id:"([0-9a-fA-F-]{36})",competitionCode',
            response.text
        )
        if len(match_ids) != len(rows):
            raise RuntimeError(
                f"Nesouhlasí počet řádků a ID utkání pro {category}: "
                f"{len(rows)} řádků, {len(match_ids)} ID."
            )

        for row_index, row in enumerate(rows):
            if "cement" not in row.get_text(
                " ", strip=True
            ).lower():
                continue

            try:
                match = get_match(row, category, url, match_ids[row_index])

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
                print("Zápas přeskočen:", error)

        if not found:
            raise RuntimeError(
                f"Nepodařilo se načíst zápasy: {category}. "
                "Původní matches.json zůstává zachován."
            )

        print(f"Nalezeno: {len(found)}")
        all_matches.extend(found)

    # Inspect one public match detail to identify whether the page exposes
    # an official running clock/status, without estimating time ourselves.
    sample_detail = next(
        (m for m in reversed(all_matches) if m.get("score") and "/detail/zapas/" in m.get("url", "")),
        None
    )
    if sample_detail:
        detail_response = session.get(sample_detail["url"], timeout=40)
        detail_response.raise_for_status()
        detail_soup = BeautifulSoup(unescape(detail_response.text), "html.parser")
        detail_text = re.sub(r"\\s+", " ", detail_soup.get_text(" ", strip=True))
        print("DETAIL SAMPLE:", sample_detail["url"])
        print("DETAIL PAGE TITLE:", detail_soup.title.get_text(strip=True) if detail_soup.title else "")
        print("DETAIL PAGE TEXT:", detail_text[:5000])
        for token in ("matchTime", "currentTime", "timekeeping", "competitionMatchStateId",
                      "isLive", "live", "clock", "matchStart", "matchEnd"):
            positions = [m.start() for m in re.finditer(token, detail_response.text, re.IGNORECASE)]
            if positions:
                p = positions[0]
                print("DETAIL FIELD:", token, detail_response.text[max(0,p-180):p+260])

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

    output_path = Path(__file__).resolve().parent.parent / "matches.json"
    temp_path = output_path.with_suffix(".tmp")

    temp_path.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    temp_path.replace(output_path)

    print("\n------------------------------")
    print("AKTUALIZACE DOKONČENA")
    print("Celkem zápasů:", len(all_matches))
    print("Soubor:", output_path)
    print("------------------------------")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("CHYBA AKTUALIZACE:", error)
        sys.exit(1)
