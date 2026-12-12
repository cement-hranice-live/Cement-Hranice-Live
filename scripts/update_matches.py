

import requests
from bs4 import BeautifulSoup
from datetime import datetime, timezone

SOURCES = {
    "Mladší žáci": "https://www.handball.cz/souteze/muzi/olk-mladsi-zaci",
    "Starší žáci": "https://www.handball.cz/souteze/starsi-zaci/olk-starsi-zaci",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CementHraniceLive/1.0)"
}

def check_page(category, url):
    print("\n" + "=" * 55)
    print(category)
    print(url)

    response = requests.get(
        url,
        headers=HEADERS,
        timeout=30
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    print("HTTP:", response.status_code)
    print("Titulek:", soup.title.get_text(strip=True) if soup.title else "Nenalezen")
    print("Velikost HTML:", len(response.text), "znaků")

    text = soup.get_text(" ", strip=True)
    position = text.lower().find("tj cement hranice")

    if position == -1:
        print("Upozornění: název klubu nebyl v textu nalezen.")
        print(text[:1500])
    else:
        start = max(0, position - 700)
        end = min(len(text), position + 1800)
        print("Text kolem zápasů Cementu:")
        print(text[start:end])

    print("Kontrola dokončena.")

def main():
    print("KONTROLA DAT HANDBALL.CZ")
    print("Čas:", datetime.now(timezone.utc).isoformat())

    for category, url in SOURCES.items():
        check_page(category, url)

    print("\nKontrola obou soutěží dokončena.")
    print("Zatím nebyl změněn soubor matches.json.")

if __name__ == "__main__":
    main()
