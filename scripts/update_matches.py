# ČSH Nuxt data includes official match IDs and sportFieldName for venue lookup.
# Spolehlivé získávání individuálních odkazů na utkání z řádků ČSH.
# Zpracování podporuje oba veřejné tvary detailních URL používané ČSH.
# Spouští kontrolní běh po úpravě ukládání dat.

# Official ČSH match schedule source for the live score workflow.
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


def extract_nuxt_matches(html):
    """Vrátí oficiální seznam utkání ze serializovaných dat stránky ČSH."""
    payload = re.search(
        r"window\.__NUXT__\s*=\s*(.*?)</script>",
        html,
        re.DOTALL
    )
    if not payload:
        return []

    expression = payload.group(1).strip().rstrip(";")
    node_code = r"""
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync(0, 'utf8');
const page = vm.runInNewContext('(' + source + ')', {}, {timeout:8000});
const matches = page && page.data && page.data[0] && page.data[0].matches;
if (!Array.isArray(matches)) throw new Error('Pole data[0].matches nebylo nalezeno');
process.stdout.write(JSON.stringify(matches));
"""
    result = subprocess.run(
        ["node", "-e", node_code],
        input=expression,
        text=True,
        capture_output=True,
        timeout=12
    )
    if result.returncode != 0:
        raise RuntimeError("ČSH Nuxt data: " + result.stderr[:1000])
    return json.loads(result.stdout)




# Ověřená loga z oficiálních webů klubů. Ostatní kluby zůstávají bez loga,
# dokud se nepodaří dohledat jejich skutečný oficiální znak.
TEAM_LOGOS = {
    "hbc olomouc 1966": "assets/logos/club-logos-sprite.jpg",
    "tj rožnov p.r.": "assets/logos/club-logos-sprite.jpg",
    "tj rožnov p. r.": "assets/logos/club-logos-sprite.jpg",
    "tatran litovel": "assets/logos/club-logos-sprite.jpg",
    "fatra-slavia napajedla": "assets/logos/club-logos-sprite.jpg",
    "házená uničov": "https://0bd6f5133b.cbaul-cdnwnd.com/2b523b0d364cfe94c2b88f66e5b7e851/200000564-5bbac5bbaf/hl.JPG?ph=0bd6f5133b",
    "házená velká bystřice": "assets/logos/club-logos-sprite.jpg",
    "tj sokol osek n/b": "assets/logos/club-logos-sprite.jpg",
    "tj cement hranice": "assets/logos/club-logos-sprite.jpg",
    "tj slovácká slavia uh.hradiště": "assets/logos/club-logos-sprite.jpg",
    "tj slovácká slavia uh. hradiště": "assets/logos/club-logos-sprite.jpg",
    "tj slovácká slavia uherské hradiště": "assets/logos/club-logos-sprite.jpg",
    "hk valaši vsetín": "assets/logos/club-logos-sprite.jpg",
    "tj sokol centrum haná": "assets/logos/club-logos-sprite.jpg",
    "sk aktiv olomouc": "assets/logos/club-logos-sprite.jpg",
    "horka n.m. / aktiv olomouc": "assets/logos/club-logos-sprite.jpg",
    "sk žeravice": "assets/logos/club-logos-sprite.jpg",
}

def find_team_logo(item, side, team_name):
    """Najde URL loga, pokud je obsažena ve veřejných datech ČSH."""
    side_keys = {
        "home": ("homelogo", "home_logo", "hometeamlogo", "hometeamimage", "hometeamlogourl", "hometeamimageurl"),
        "away": ("awaylogo", "away_logo", "guestteamlogo", "guestteamimage", "guestteamlogourl", "guestteamimageurl")
    }[side]
    name_keys = {"name", "teamname", "clubname", "shortname", "hometeamname", "guestteamname"}
    logo_keys = re.compile(r"(logo|crest|emblem|badge|team.?image|club.?image)", re.I)
    wanted = re.sub(r"\s+", " ", str(team_name or "")).strip().casefold()

    def valid(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if logo_keys.search(str(key)):
                    found = valid(child)
                    if found:
                        return found
        elif isinstance(value, str):
            value = value.strip()
            if value.startswith(("https://", "http://", "/")) and not re.search(
                r"default-team-picture|placeholder|no-image", value, re.I
            ):
                return urljoin(BASE, value)
        return ""

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if str(key).casefold() in side_keys:
                    found = valid(value)
                    if found:
                        return found
            names = [
                str(value).strip().casefold()
                for key, value in node.items()
                if str(key).casefold() in name_keys and isinstance(value, (str, int))
            ]
            if wanted and wanted in names and len(names) == 1:
                for key, value in node.items():
                    if logo_keys.search(str(key)):
                        found = valid(value)
                        if found:
                            return found
            for value in node.values():
                found = walk(value)
                if found:
                    return found
        elif isinstance(node, list):
            for value in node:
                found = walk(value)
                if found:
                    return found
        return ""

    found = walk(item)
    if found:
        return found
    normalized_name = re.sub(r"\\s+", " ", str(team_name or "")).strip().casefold()
    return TEAM_LOGOS.get(normalized_name, "")


def display_venue(value):
    """Zkrátí oficiální název sportoviště na lokalitu, pokud ji lze určit."""
    value = re.sub(r"\s+", " ", str(value or "")).strip(" ,.")
    if not value:
        return ""
    if "," in value:
        return value.split(",")[-1].strip(" ,.")
    value = re.sub(
        r"^(?:městská\s+)?sportovní\s+hala\s+|^(?:městská\s+)?hala\s+|^hala\s+",
        "",
        value,
        flags=re.IGNORECASE
    ).strip()
    if re.search(r"\bv\s+Litovli$", value, re.IGNORECASE):
        return "Litovel"
    if value.lower().startswith("dhk zora "):
        return value[len("DHK Zora "):].strip()
    if value.lower().startswith("sokolka "):
        return value[len("Sokolka "):].strip()
    return value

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

        nuxt_matches = extract_nuxt_matches(response.text)
        found = []

        for item in nuxt_matches:
            home = re.sub(
                r"\s+", " ", str(item.get("homeTeamName", "")).strip()
            )
            away = re.sub(
                r"\s+", " ", str(item.get("guestTeamName", "")).strip()
            )

            if "cement" not in (home + " " + away).lower():
                continue

            match_start = str(item.get("matchStart", ""))
            if len(match_start) < 16:
                print("Utkání přeskočeno – chybí datum/čas:", item.get("id"))
                continue

            match_date = match_start[:10]
            match_time = match_start[11:16]

            try:
                datetime.strptime(match_date, "%Y-%m-%d")
                datetime.strptime(match_time, "%H:%M")
            except ValueError:
                print("Utkání přeskočeno – neplatné datum/čas:", match_start)
                continue

            home_score = item.get("homeTeamScore")
            away_score = item.get("guestTeamScore")
            score = ""
            if home_score is not None and away_score is not None:
                score = f"{home_score}:{away_score}"
                if score == "0:0" and date.fromisoformat(match_date) >= date.today():
                    score = ""

            match_id = str(item.get("id", "")).strip()
            if re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                match_id
            ):
                detail_url = f"{url.rstrip('/')}/detail/zapas/{match_id}"
            else:
                detail_url = url

            venue = display_venue(item.get("sportFieldName", ""))

            match = {
                "category": category,
                "date": match_date,
                "time": match_time,
                "home": home,
                "away": away,
                "homeLogo": find_team_logo(item, "home", home),
                "awayLogo": find_team_logo(item, "away", away),
                "score": score,
                "venue": venue,
                "url": detail_url
            }
            found.append(match)

            print(
                match["date"],
                match["time"],
                match["home"],
                "-",
                match["away"],
                match["score"],
                "Místo:", match["venue"] or "neuvedeno",
                "Detail:", match_id or "bez ID"
            )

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
