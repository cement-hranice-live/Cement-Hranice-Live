
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timezone
import traceback
import sys

SOURCES = {
    "Mladší žáci": (
        "https://www.handball.cz/souteze/muzi/olk-mladsi-zaci"
    ),
    "Starší žáci": (
        "https://www.handball.cz/souteze/starsi-zaci/olk-starsi-zaci"
    ),
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
    )
}

def log(message):
    print(message, flush=True)

def check_page(category, url):
    log("\n" + "=" * 60)
    log("SOUTĚŽ: " + category)
    log("ADRESA: " + url)

    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=40
        )

        log("HTTP STATUS: " + str(response.status_code))
        log("VELIKOST ODPOVĚDI: " + str(len(response.text)))

        response.raise_for_status()

        soup = BeautifulSoup(
            response.text,
            "html.parser"
        )

        title = (
            soup.title.get_text(strip=True)
            if soup.title else "Nenalezen"
        )

        log("TITULEK STRÁNKY: " + title)

        text = soup.get_text(" ", strip=True)

        log("DÉLKA TEXTU: " + str(len(text)))

        club = "tj cement hranice"
        position = text.lower().find(club)

        if position == -1:
            log("KLUB V HTML TEXTU NENALEZEN.")
            log("UKÁZKA TEXTU:")
            log(text[:2000])
        else:
            log("KLUB NALEZEN!")
            start = max(0, position - 700)
            end = min(len(text), position + 2000)
            log("TEXT KOLEM KLUBU:")
            log(text[start:end])

        if len(text) < 100:
            log("VAROVÁNÍ: Stránka obsahuje velmi málo textu.")

        log("KONTROLA SOUTĚŽE DOKONČENA.")

    except Exception as error:
        log("CHYBA PŘI KONTROLE: " + category)
        log("TYP CHYBY: " + type(error).__name__)
        log("POPIS CHYBY: " + str(error))
        log("PODROBNÝ VÝPIS:")
        traceback.print_exc(file=sys.stdout)

def main():
    log("CEMENT HRANICE - DIAGNOSTIKA HANDBALL.CZ")
    log("ČAS UTC: " + datetime.now(
        timezone.utc
    ).isoformat())

    for category, url in SOURCES.items():
        check_page(category, url)

    log("\n" + "=" * 60)
    log("DIAGNOSTIKA DOKONČENA.")
    log("Soubor matches.json nebyl změněn.")

if __name__ == "__main__":
    main()
