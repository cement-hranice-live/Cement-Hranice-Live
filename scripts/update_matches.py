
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


def get_match(row, category, source_url):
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

        # Diagnostic output for public match identifiers and detail links.
        diagnostic_rows = [
            row for row in rows
            if "cement" in row.get_text(" ", strip=True).lower()
        ][:4]
        for diagnostic_row in diagnostic_rows:
            print("DIAGNOSTIC ROW:", diagnostic_row.get_text(" ", strip=True))
            print("ROW ATTRS:", diagnostic_row.attrs)
            for element in diagnostic_row.find_all(True):
                attrs = {
                    key: value for key, value in element.attrs.items()
                    if key == "href" or key == "onclick" or key == "id"
                    or key == "class" or key.startswith("data-")
                }
                if attrs:
                    print("ELEMENT ATTRS:", attrs)
            print("ROW HTML:", str(diagnostic_row)[:7000])

        uuids = re.findall(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            response.text
        )
        unique_uuids = list(dict.fromkeys(uuids))
        print("UUIDS IN PAGE:", unique_uuids[:40])
        match_array = re.search(
            r"matches:\\s*\\[(.*?)\\]\\s*,\\s*currentCompetitionPart",
            response.text,
            flags=re.DOTALL
        )
        match_ids = re.findall(
            r'id:"([0-9a-fA-F-]{36})"',
            match_array.group(1)
        ) if match_array else []
        print("MATCH ROWS / EMBEDDED MATCH IDS:", len(rows), len(match_ids))
        print("FIRST MATCH IDS:", match_ids[:8])
        if match_ids:
            test_detail = (
                f"{BASE}/souteze/muzi/{url.rsplit('/',1)[-1]}"
                f"/detail/zapas/{match_ids[0]}"
            )
            detail_response = session.get(test_detail, timeout=30)
            print("TEST DETAIL URL:", test_detail,
                  "STATUS:", detail_response.status_code,
                  "FINAL:", detail_response.url)
        for script_tag in soup.find_all("script", src=True):
            print("PAGE SCRIPT SRC:", script_tag.get("src"))
        for match_id in unique_uuids:
            if match_id in ("b556489b-87a2-4899-952f-903945aaa195",
                            "07b07dc5-303b-425f-82b1-4e4973cb2793"):
                position = response.text.find(match_id)
                print("KNOWN MATCH UUID CONTEXT:",
                      response.text[max(0, position-900):position+900])

        for script_tag in soup.find_all("script", src=True):
            src = script_tag.get("src", "")
            if "pages/souteze" in src:
                js_response = session.get(urljoin(BASE, src), timeout=30)
                js_text = js_response.text
                print("MATCH PAGE JS LENGTH:", len(js_text))
                for token in ("getMatchDetailLink", "detail/zapas", "zapas/detail",
                              "matchId", "match_id", "match.id", "match_uuid"):
                    pos = js_text.lower().find(token.lower())
                    if pos >= 0:
                        print("JS TOKEN CONTEXT", token,
                              js_text[max(0,pos-350):pos+650])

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
