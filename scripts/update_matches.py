
import requests
from bs4 import BeautifulSoup
from html import unescape

SOURCES = {
    "Mladší žáci": "https://www.handball.cz/souteze/muzi/olk-mladsi-zaci",
    "Starší žáci": "https://www.handball.cz/souteze/muzi/olk-starsi",
}

for category, url in SOURCES.items():
    print("\n" + "=" * 50)
    print("SOUTĚŽ:", category)

    response = requests.get(
        url,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=40
    )
    response.raise_for_status()

    soup = BeautifulSoup(
        unescape(response.text),
        "html.parser"
    )

    rows = soup.select("tr.matches__row")
    print("POČET ŘÁDKŮ:", len(rows))

    found = 0

    for row in rows:
        text = row.get_text(" ", strip=True)

        if "cement" in text.lower():
            found += 1
            print("\nZÁPAS:", text)
            print("ATRIBUTY:", row.attrs)
            print("HTML:", str(row)[:1800])

    print("\nZÁPASY CEMENTU:", found)

print("\nKONEC KONTROLY")
