# Spolehlivé získávání individuálních odkazů na utkání z řádků ČSH.
# Zpracování podporuje oba veřejné tvary detailních URL používané ČSH.
# Spouští kontrolní běh po úpravě ukládání dat.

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

    # Místo přebíráme pouze z výslovně označeného sloupce/atributu ČSH.
    venue = ""
    table = row.find_parent("table")
    if table:
        headers = table.find_all("th")
        venue_index = next((i for i, th in enumerate(headers)
                            if re.search(r"místo|misto|hala|sportoviště|sportoviste|venue",
                                          th.get_text(" ", strip=True), re.I)), None)
        if venue_index is not None and venue_index < len(cells):
            venue = cells[venue_index].strip()
    if not venue:
        for element in [row] + row.find_all(True):
            for attr_name, attr_value in element.attrs.items():
                if re.search(r"venue|location|place|misto|místo", attr_name, re.I):
                    value = " ".join(attr_value) if isinstance(attr_value, list) else str(attr_value)
                    if value.strip():
                        venue = value.strip()
                        break
            if venue:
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

    # Detail utkání smíme převzít pouze z dat uvnitř konkrétního řádku.
    # Prohledáme i vnořené prvky, protože web může ukládat odkaz/ID
    # do data atributu nebo onclick místo běžného <a href>.
    # Nikdy nepřiřazujeme ID podle pořadí zápasů v tabulce.
    detail = source_url
    uuid_pattern = (
        r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
    )

    row_elements = [row] + row.find_all(True)

    for element in row_elements:
        for attr_name, attr_value in element.attrs.items():
            values = attr_value if isinstance(attr_value, list) else [attr_value]

            for value in values:
                value = str(value)

                # Přímý odkaz na detail zápasu má nejvyšší prioritu.
                detail_match = re.search(
                    r"(/(?:zapas/detail|detail/zapas)/" + uuid_pattern + r"(?:$|[?#]))",
                    value
                )
                if detail_match:
                    detail = urljoin(BASE, detail_match.group(1))
                    break

                # ID v datovém atributu přijmeme jen tehdy, když název
                # atributu jasně odkazuje na utkání/zápas.
                if re.search(r"(match|zapas|utkani)", attr_name, re.IGNORECASE):
                    id_match = re.fullmatch(uuid_pattern, value.strip())
                    if id_match:
                        detail = (
                            f"{BASE}/zapas/detail/{id_match.group(1)}"
                        )
                        break

            if detail != source_url:
                break
        if detail != source_url:
            break

    return {
        "category": category,
        "date": match_date.isoformat(),
        "time": match_time,
        "home": home,
        "away": away,
        "score": score,
        "venue": venue,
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

        diagnostic_done = False
        for row_index, row in enumerate(rows):
            if "cement" not in row.get_text(
                " ", strip=True
            ).lower():
                continue

            if not diagnostic_done:
                diagnostic_done = True
                print("\\nDIAGNOSTIKA ČSH – první řádek Cementu")
                print("ŘÁDEK:", str(row)[:5000])
                parent = row.parent
                for level in range(1, 4):
                    if parent is None:
                        break
                    print(f"RODIČ {level} ({parent.name}):", str(parent)[:7000])
                    parent = parent.parent
                uuids = re.findall(
                    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                    response.text
                )
                print("UUID NA STRÁNCE:", uuids[:40])
                print("KONTEXT PRVNÍCH UUID:")
                for uid in list(dict.fromkeys(uuids))[:12]:
                    pos = response.text.find(uid)
                    print("UUID KONTEXT:", uid, response.text[max(0, pos-500):pos+700])
                print("SCRIPT SOURCES:", [tag.get("src") for tag in soup.find_all("script") if tag.get("src")])
                for tag in soup.find_all("script", src=True):
                    src = tag.get("src", "")
                    js_response = session.get(urljoin(BASE, src), timeout=30)
                    js_text = js_response.text
                    print("BUNDLE URL:", src, "SIZE:", len(js_text))
                    for token in ["matches__row", "clickable-row", "detail/zapas", "detail/match", "matchId", "match_id", "sortedMatches", "getCompetitionMatch", "competitionMatch", "/api/public/competition", "match-detail"]:
                        positions = [m.start() for m in re.finditer(re.escape(token), js_text, re.I)]
                        if positions:
                            print("BUNDLE TOKEN", token, "COUNT", len(positions))
                            for pos in positions[:3]:
                                print("BUNDLE CONTEXT:", js_text[max(0,pos-220):pos+380])
                for token in ["__NUXT__", "matchId", "match_id", "matches", "zapas", "utkani", "competitionMatches", "matchUuid"]:
                    positions = [m.start() for m in re.finditer(re.escape(token), response.text, re.I)]
                    print("TOKEN", token, "COUNT", len(positions))
                    for pos in positions[:4]:
                        print("TOKEN CONTEXT:", response.text[max(0,pos-250):pos+500])
                print("ODKAZY V OKOLÍ:")
                for link in row.parent.find_all("a", href=True)[:80]:
                    print("LINK:", link.get("href"), link.get_text(" ", strip=True)[:120])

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
                        match["score"],
                        "Místo:", match.get("venue") or "neuvedeno"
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
