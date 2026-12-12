
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

SOURCES = {
    "Mladší žáci": "https://www.handball.cz/souteze/muzi/olk-mladsi-zaci",
    "Starší žáci": "https://www.handball.cz/souteze/muzi/olk-starsi",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0"
}

for category, url in SOURCES.items():
    print("\n" + "=" * 50)
    print("SOUTĚŽ:", category)

    response = requests.get(url, headers=HEADERS, timeout=40)
    print("HTTP:", response.status_code)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    links = soup.find_all("a", href=True)

    found = set()

    for link in links:
        href = link["href"]

        if "/detail/zapas/" not in href:
            continue

        context = link
        for _ in range(5):
            if context.parent:
                context = context.parent

        text = context.get_text(" ", strip=True)

        if "cement" in text.lower() or "hranice" in text.lower():
            full_url = urljoin(url, href)
            if full_url not in found:
                found.add(full_url)
                print("ZÁPAS:", text[:300])
                print("ODKAZ:", full_url)

    print("POČET NALEZENÝCH ODKAZŮ:", len(found))

print("\nDIAGNOSTIKA DOKONČENA.")
