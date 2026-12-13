# Spolehlivé získávání individuálních odkazů na utkání z řádků ČSH.
# Zpracování podporuje oba veřejné tvary detailních URL používané ČSH.
# Spouští kontrolní běh po úpravě ukládání dat.

import json
import re
import sys
import subprocess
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


def extract_nuxt_match_records(html):
    """
    ČSH serializuje data soutěže do window.__NUXT__.
    V tomto objektu jsou i ID utkání a sportoviště použité klikacími řádky.
    """
    payload_match = re.search(
        r"window\.__NUXT__=(.*?)</script>",
        html,
        re.DOTALL
    )
    if not payload_match:
        print("Nuxt payload: nenalezen")
        return []

    expression = payload_match.group(1).strip().rstrip(";")
    print("Nuxt payload: nalezen, délka", len(expression))
    node_program = r"""
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync(0, 'utf8').replace(/;\s*$/, '');
const payload = vm.runInNewContext('(' + source + ')', Object.create(null), { timeout: 5000 });
const found = [];
function walk(value, path, depth) {
  if (!value || typeof value !== 'object' || depth > 12) return;
  if (Array.isArray(value)) {
    if (value.some(item => item && typeof item === 'object' &&
        typeof item.id === 'string' &&
        Object.prototype.hasOwnProperty.call(item, 'homeTeamName') &&
        Object.prototype.hasOwnProperty.call(item, 'guestTeamName'))) {
      found.push({ path, items: value });
    }
    value.forEach((item, index) => walk(item, path + '[' + index + ']', depth + 1));
    return;
  }
  for (const [key, child] of Object.entries(value)) {
    walk(child, path + '.' + key, depth + 1);
  }
}
walk(payload, '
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

        # Dočasná diagnostika: dohledání datové struktury klikacích řádků ČSH.
        if category == "Mladší žáci":
            payload_pos = response.text.find("window.__NUXT__=")
            if payload_pos >= 0:
                print("NUXT PAYLOAD TAIL:", response.text[-22000:])
            for token in ["matchStart", "homeTeamName", "matchEntities", "competitionPart", "venue"]:
                positions = [m.start() for m in re.finditer(re.escape(token), response.text, re.I)]
                print("PAYLOAD TOKEN:", token, positions[-8:])
                for pos in positions[-3:]:
                    print("PAYLOAD TOKEN CONTEXT:", response.text[max(0,pos-450):pos+950])
            for script_tag in soup.find_all("script", src=True):
                js_url = urljoin(BASE, script_tag.get("src", ""))
                js_response = session.get(js_url, timeout=30)
                js_text = js_response.text
                for token in ["matches__row", "clickable-row", "match.id", "matchId", "detail-zapas", "detail/zapas", "competitionMatch", "match.uuid", "match._id"]:
                    positions = [m.start() for m in re.finditer(re.escape(token), js_text, re.I)]
                    if positions:
                        print("JS FILE:", js_url, "TOKEN:", token, "COUNT:", len(positions))
                        for pos in positions[:3]:
                            print("JS CONTEXT:", js_text[max(0,pos-350):pos+650])

        nuxt_matches = extract_nuxt_match_records(response.text)
        if category == "Mladší žáci":
            print("NUXT MATCH RECORDS:", len(nuxt_matches))
            print("NUXT MATCH SAMPLE:", json.dumps(nuxt_matches[:4], ensure_ascii=False)[:5000])

        rows = soup.select("tr.matches__row")

        if not rows:
            rows = [
                row for row in soup.find_all("tr")
                if "cement" in row.get_text(" ", strip=True).lower()
            ]

        found = []

        for row_index, row in enumerate(rows):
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
, 0);
process.stdout.write(JSON.stringify(found));
"""
    try:
        result = subprocess.run(
            ["node", "-e", node_program],
            input=expression,
            text=True,
            capture_output=True,
            timeout=10,
            check=True
        )
        arrays = json.loads(result.stdout or "[]")
        records = []
        for item in arrays:
            records.extend(item.get("items", []))
        return records
    except Exception as error:
        print("Nuxt data nebyla rozpoznána:", error)
        return []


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

        # Dočasná diagnostika: dohledání datové struktury klikacích řádků ČSH.
        if category == "Mladší žáci":
            payload_pos = response.text.find("window.__NUXT__=")
            if payload_pos >= 0:
                print("NUXT PAYLOAD TAIL:", response.text[-22000:])
            for token in ["matchStart", "homeTeamName", "matchEntities", "competitionPart", "venue"]:
                positions = [m.start() for m in re.finditer(re.escape(token), response.text, re.I)]
                print("PAYLOAD TOKEN:", token, positions[-8:])
                for pos in positions[-3:]:
                    print("PAYLOAD TOKEN CONTEXT:", response.text[max(0,pos-450):pos+950])
            for script_tag in soup.find_all("script", src=True):
                js_url = urljoin(BASE, script_tag.get("src", ""))
                js_response = session.get(js_url, timeout=30)
                js_text = js_response.text
                for token in ["matches__row", "clickable-row", "match.id", "matchId", "detail-zapas", "detail/zapas", "competitionMatch", "match.uuid", "match._id"]:
                    positions = [m.start() for m in re.finditer(re.escape(token), js_text, re.I)]
                    if positions:
                        print("JS FILE:", js_url, "TOKEN:", token, "COUNT:", len(positions))
                        for pos in positions[:3]:
                            print("JS CONTEXT:", js_text[max(0,pos-350):pos+650])

        rows = soup.select("tr.matches__row")

        if not rows:
            rows = [
                row for row in soup.find_all("tr")
                if "cement" in row.get_text(" ", strip=True).lower()
            ]

        found = []

        for row_index, row in enumerate(rows):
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
