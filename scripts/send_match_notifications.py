#!/usr/bin/env python3
"""Odesílá časová upozornění na zápasy Cementu přes OneSignal."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

APP_ID = "32f9614a-25af-49bf-9d26-f4c3d4bbc6da"
API_URL = "https://api.onesignal.com/notifications"
SITE_URL = "https://cement-hranice-live.github.io/Cement-Hranice-Live/"
TIME_ZONE = ZoneInfo("Europe/Prague")
ROOT = Path(__file__).resolve().parents[1]
MATCHES_PATH = ROOT / "matches.json"
STATE_PATH = ROOT / ".github" / "onesignal-notification-state.json"
WEEK_WINDOW = timedelta(hours=6)
DAY_WINDOW = timedelta(hours=6)
LIVE_GRACE = timedelta(minutes=7)


def git(*args):
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )


def save_state(state):
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8"
    )
    git("add", ".github/onesignal-notification-state.json")
    staged = subprocess.run(
        ["git", "diff", "--cached", "--quiet"], cwd=ROOT
    )
    if staged.returncode == 0:
        return
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    git("commit", "-m", "Uložení stavu upozornění")
    git("push", "origin", "HEAD:main")


def load_state():
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    if state.get("version") != 1 or not isinstance(state.get("notifications"), dict):
        raise RuntimeError("onesignal-notification-state.json má neplatný formát.")
    return state


def match_identity(match, kickoff):
    stable = str(match.get("url") or "|".join([
        str(match.get("category", "")),
        str(match.get("home", "")),
        str(match.get("away", "")),
    ]))
    value = f"{stable}|{kickoff.isoformat()}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def make_payload(match, kind, event_key, idempotency_key, kickoff):
    date_text = kickoff.strftime("%d.%m.%Y")
    time_text = kickoff.strftime("%H:%M")
    home = str(match.get("home", "TJ Cement Hranice"))
    away = str(match.get("away", "Soupeř"))
    venue = str(match.get("venue") or "").strip()
    venue_text = f" Místo: {venue}." if venue else ""

    category = str(match.get("category") or "")
    category_key = "mladsi" if category == "Mladší žáci" else "starsi"
    category_label = "mladších žáků" if category_key == "mladsi" else "starších žáků"

    if kind == "week":
        heading = f"TJ Cement Hranice – {category_label}: zápas za týden"
        body = f"Za týden hrají {category_label}: {home} – {away}, {date_text} v {time_text}.{venue_text}"
        tag = f"cement_{category_key}_match_alerts"
        target_url = SITE_URL + "#rozpis"
        label = "7 dní před zápasem"
    elif kind == "day":
        heading = f"TJ Cement Hranice – {category_label}: zápas zítra"
        body = f"Zítra hrají {category_label}: {home} – {away}, {date_text} v {time_text}.{venue_text}"
        tag = f"cement_{category_key}_match_alerts"
        target_url = SITE_URL + "#rozpis"
        label = "1 den před zápasem"
    else:
        heading = f"TJ Cement Hranice – {category_label} za 15 minut"
        body = f"Za 15 minut začíná utkání {category_label}: {home} – {away}. Sledujte živý přenos na našem webu."
        tag = f"cement_{category_key}_live_alerts"
        target_url = SITE_URL + "#video"
        label = "LIVE 15 minut před zápasem"

    return {
        "app_id": APP_ID,
        "idempotency_key": idempotency_key,
        "name": f"cement-{kind}-{event_key[:16]}",
        "target_channel": "push",
        "filters": [
            {"field": "tag", "key": tag, "relation": "=", "value": "1"}
        ],
        "headings": {"cs": heading},
        "contents": {"cs": body},
        "url": target_url,
        "data": {
            "event": kind,
            "category": category,
            "match_date": kickoff.date().isoformat(),
            "match_time": time_text,
            "label": label,
        },
    }


def scheduled_events(matches, now):
    """Vrátí všechny platné budoucí události a jejich aktuální termíny."""
    scheduled = {}
    for match in matches:
        category = str(match.get("category", ""))
        if category not in ("Mladší žáci", "Starší žáci"):
            continue
        home = str(match.get("home", ""))
        away = str(match.get("away", ""))
        if "cement" not in (home + " " + away).casefold():
            continue
        if str(match.get("score") or "").strip():
            continue

        date_value = str(match.get("date") or "").strip()
        time_value = str(match.get("time") or "").strip()
        if not date_value or not time_value or time_value == "00:00":
            continue
        try:
            kickoff = datetime.strptime(
                f"{date_value} {time_value}", "%Y-%m-%d %H:%M"
            ).replace(tzinfo=TIME_ZONE)
        except ValueError:
            continue
        if kickoff <= now:
            continue

        identity = match_identity(match, kickoff)
        for kind, offset in (
            ("week", timedelta(days=7)),
            ("day", timedelta(days=1)),
            ("live", timedelta(minutes=15)),
        ):
            event_key = f"{identity}:{kind}"
            scheduled[event_key] = {
                "match": match,
                "kind": kind,
                "kickoff": kickoff,
                "target": kickoff - offset,
            }
    return scheduled


def reconcile_pending(state, scheduled, now):
    """Zruší čekající zprávy pro změněné/zrušené zápasy nebo prošlé LIVE okno."""
    changed = False
    for event_key, entry in state["notifications"].items():
        if entry.get("status") != "pending":
            continue
        kickoff = datetime.fromisoformat(entry["kickoff_at"])
        if now >= kickoff:
            entry["status"] = "expired"
            entry["finished_at"] = now.isoformat()
            changed = True
            continue
        current = scheduled.get(event_key)
        if current is None:
            entry["status"] = "cancelled"
            entry["finished_at"] = now.isoformat()
            entry["reason"] = "Zápas byl změněn nebo odstraněn z aktuálního rozpisu."
            changed = True
            continue
        window = (
            LIVE_GRACE if current["kind"] == "live"
            else WEEK_WINDOW if current["kind"] == "week"
            else DAY_WINDOW
        )
        if now - current["target"] > window:
            entry["status"] = "skipped_late"
            entry["finished_at"] = now.isoformat()
            entry["reason"] = (
                "Upozornění už by přišlo mimo povolené časové okno."
            )
            changed = True
    return changed


def due_events(scheduled, now, state):
    """Přidá nové události právě v povoleném časovém okně."""
    notifications = state["notifications"]
    due = []
    for event_key, item in scheduled.items():
        if event_key in notifications:
            continue
        kind = item["kind"]
        age = now - item["target"]
        window = LIVE_GRACE if kind == "live" else (
            WEEK_WINDOW if kind == "week" else DAY_WINDOW
        )
        if age < timedelta(0) or age > window:
            continue

        key = str(uuid.uuid4())
        payload = make_payload(
            item["match"], kind, event_key, key, item["kickoff"]
        )
        notifications[event_key] = {
            "status": "pending",
            "idempotency_key": key,
            "created_at": now.isoformat(),
            "kickoff_at": item["kickoff"].isoformat(),
            "payload": payload,
        }
        due.append(event_key)
    return due


def main():
    parser = argparse.ArgumentParser(description="Upozornění na zápasy TJ Cement Hranice.")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Vypíše plán bez odeslání, uložení stavu nebo potřeby API klíče."
    )
    parser.add_argument(
        "--at", help="Volitelný simulovaný čas ISO 8601 pro bezpečný test."
    )
    args = parser.parse_args()
    if args.at and not args.dry_run:
        parser.error("--at lze použít pouze společně s --dry-run.")

    api_key = os.environ.get("ONESIGNAL_REST_API_KEY", "").strip()
    if not args.dry_run and not api_key:
        raise RuntimeError("Chybí GitHub Actions Secret ONESIGNAL_REST_API_KEY.")

    if not args.dry_run:
        branch = git("branch", "--show-current").stdout.strip()
        if branch != "main":
            raise RuntimeError(
                f"Upozornění lze odesílat pouze z main, aktuální větev: {branch or '(detached)'}"
            )

    matches_data = json.loads(MATCHES_PATH.read_text(encoding="utf-8"))
    if matches_data.get("status") != "success" or not isinstance(matches_data.get("matches"), list):
        raise RuntimeError("matches.json nemá platný stav success.")

    state = load_state()
    if args.at:
        now = datetime.fromisoformat(args.at)
        if now.tzinfo is None:
            now = now.replace(tzinfo=TIME_ZONE)
        else:
            now = now.astimezone(TIME_ZONE)
    else:
        now = datetime.now(TIME_ZONE)

    scheduled = scheduled_events(matches_data["matches"], now)
    state_changed = reconcile_pending(state, scheduled, now)
    due = due_events(scheduled, now, state)
    state_changed = state_changed or bool(due)

    # Jediný seznam čekajících položek: nové události se tak nikdy
    # nepřidají podruhé k již načtené frontě.
    pending = [
        event_key for event_key, entry in state["notifications"].items()
        if entry.get("status") == "pending"
    ]

    if args.dry_run:
        print("DRY RUN – žádné upozornění nebude odesláno ani uložen stav.")
        if not pending:
            print("V tomto čase není žádné upozornění k odeslání.")
            return
        for event_key in pending:
            entry = state["notifications"][event_key]
            payload = entry["payload"]
            print(
                f"{event_key}: {payload['headings']['cs']} | "
                f"{payload['contents']['cs']}"
            )
        return

    if state_changed:
        # UUID a payload se uloží před síťovým požadavkem. Při timeoutu se
        # příští běh vrátí ke stejnému požadavku se stejným idempotency_key.
        save_state(state)

    if not pending:
        print("Není žádné upozornění k odeslání.")
        return

    changed = False
    for event_key in pending:
        entry = state["notifications"][event_key]
        response = requests.post(
            API_URL,
            headers={
                "Authorization": f"Key {api_key}",
                "Content-Type": "application/json; charset=utf-8",
            },
            json=entry["payload"],
            timeout=45,
        )
        if response.status_code == 429 or response.status_code >= 500:
            raise RuntimeError(
                f"OneSignal dočasně neodpovídá ({response.status_code}); "
                "požadavek zůstává připravený pro bezpečné opakování."
            )
        if 400 <= response.status_code < 500:
            entry["status"] = "failed"
            entry["error"] = response.text[:500]
            entry["finished_at"] = datetime.now(TIME_ZONE).isoformat()
            changed = True
            print(f"{event_key}: failed ({response.status_code})")
            continue

        response.raise_for_status()
        result = response.json()
        message_id = result.get("id")
        entry["status"] = "sent" if message_id else "no_recipients"
        entry["message_id"] = message_id
        entry["finished_at"] = datetime.now(TIME_ZONE).isoformat()
        changed = True
        print(f"{event_key}: {entry['status']}")

    if changed:
        save_state(state)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"CHYBA: {exc}", file=sys.stderr)
        raise
