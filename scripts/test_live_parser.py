from collections import Counter
from datetime import datetime
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from update_live import extract_detail_match, normalize_events

URL = (
    "https://www.handball.cz/souteze/muzi/olk-starsi/detail/zapas/"
    "6e08e213-b50a-46d7-ae64-e141d80e39a5"
)

def main():
    response = requests.get(
        URL,
        headers={"User-Agent": "Mozilla/5.0 (compatible; CementHraniceLive/1.0)"},
        timeout=40
    )
    response.raise_for_status()
    detail = extract_detail_match(response.text)
    if not detail:
        raise RuntimeError("ČSH nevrátila serializovaná data utkání.")

    events, timeouts, penalties, period, label, clock = normalize_events(
        detail, datetime.now(ZoneInfo("Europe/Prague"))
    )
    counts = Counter(event["type"] for event in events)

    assert len(events) >= 60, f"Příliš málo událostí: {len(events)}"
    for required in ("goal", "goal_7m", "two_minutes", "yellow_card", "timeout"):
        assert counts[required] > 0, f"Chybí typ události: {required}"
    assert all(event["team"] for event in events), "Některé události nemají přiřazený tým."
    assert all(event["time"] for event in events), "Některé události nemají herní čas."

    print("ČSH LIVE PARSER TEST: OK")
    print("Počet událostí:", len(events))
    print("Typy:", dict(counts))
    print("Time-outy:", len(timeouts))
    print("Aktivní odhadem:", len(penalties))
    print("Poslední poločas / čas:", label, clock)
    print("První událost:", events[0])
    print("Poslední událost:", events[-1])

if __name__ == "__main__":
    main()
