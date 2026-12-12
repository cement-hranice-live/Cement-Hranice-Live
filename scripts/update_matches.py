
import requests
from bs4 import BeautifulSoup
import re

SOURCES = {
    "Mladší žáci": "https://www.handball.cz/souteze/muzi/olk-mladsi-zaci",
    "Starší žáci": "https://www.handball.cz/souteze/muzi/olk-starsi",
}

HEADERS = {"User-Agent": "Mozilla/5.0"}

for category, url in SOURCES.items():
    print("\n" + "=" * 50)
    print("SOUTĚŽ:", category)

    response = requests.get(url, headers=HEADERS, timeout=40)
    response.raise_for_status()

    html = response.text

    for term in ["/detail/zapas/", "detail/zapas", "TJ Cement Hranice"]:
        print("\nHLEDÁNÍ:", term)
        positions = [
            m.start() for m in re.finditer(
                re.escape(term), html, re.IGNORECASE
            )
        ]
        print("POČET VÝSKYTŮ:", len(positions))

        for pos in positions[:3]:
            print("UKÁZKA:", html[max(0, pos-300):pos+500])

    soup = BeautifulSoup(html, "html.parser")
    print("\nODKAZY S TEXTEM CEMENT:")
    for a in soup.find_all("a", href=True):
        if "cement" in a.get_text(" ", strip=True).lower():
            print(a.get_text(" ", strip=True), a["href"])

print("\nKONEC DIAGNOSTIKY")
