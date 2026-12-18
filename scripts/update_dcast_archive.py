#!/usr/bin/env python3
"""Build the public match archive from completed DCAST stream recordings."""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = "https://api.dcast.pro/api/v1"
TOKEN = os.environ.get("DCAST_API_TOKEN", "")
USER_AGENT = "Cement-Hranice-Live/1.0"
ARCHIVE_PATH = "archiv.json"
MONTHS = (
    "ledna", "února", "března", "dubna", "května", "června",
    "července", "srpna", "září", "října", "listopadu", "prosince",
)
# The permanent public player is deliberately excluded. Its training video
# is already kept as a manually curated archive entry.
PERMANENT_STREAM_ID = "fddfa14e1c19452a08d8b777f69fa212"


def api_get(path):
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT,
               "Authorization": "Bearer " + TOKEN}
    request = urllib.request.Request(BASE + path, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("success") is False:
        raise RuntimeError("DCAST API returned success=false for " + path)
    return payload.get("data") or {}


def parse_date(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except (TypeError, ValueError):
        return None


def date_label(value):
    parsed = parse_date(value)
    if not parsed:
        return "Záznam utkání"
    return f"{parsed.day}. {MONTHS[parsed.month - 1]} {parsed.year}"


def category_for_title(title):
    """Classify a recording from the agreed MLŽ/STŽ title prefix."""
    if re.match(r"^STŽ(?:\s|[-–—:])", title, flags=re.IGNORECASE):
        return "starsi"
    if re.match(r"^MLŽ(?:\s|[-–—:])", title, flags=re.IGNORECASE):
        return "mladsi"
    return "ostatni"


def valid_watch_url(value):
    if not isinstance(value, str):
        return False
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != "https" or parsed.query or parsed.fragment:
        return False
    if parsed.netloc not in ("dcast.tv", "www.dcast.tv", "auth.dcast.tv"):
        return False
    return bool(re.fullmatch(r"/watch/[A-Za-z0-9]+|/s/[A-Za-z0-9]+", parsed.path))


def update_live_stream(streams):
    """Point the website player at the currently live MLŽ/STŽ stream."""
    candidates = []
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        stream_id = str(stream.get("id") or "")
        title = str(stream.get("title") or "").strip()
        live = stream.get("isLive") is True or str(stream.get("status", "")).upper() == "LIVE"
        if not stream_id or stream_id == PERMANENT_STREAM_ID or not live:
            continue
        if category_for_title(title) in ("mladsi", "starsi"):
            candidates.append(stream)
    candidates.sort(key=lambda item: str(item.get("startedAt") or item.get("createdAt") or ""), reverse=True)
    if candidates:
        selected = candidates[0]
        stream_id = str(selected["id"])
        config = {
            "active": True,
            "streamId": stream_id,
            "title": str(selected.get("title") or "Živé utkání"),
            "embed": "https://auth.dcast.tv/embed/" + stream_id,
        }
        print("Website live player: ON - " + config["title"])
    else:
        config = {"active": False, "embed": ""}
        print("Website live player: OFF - no live MLŽ/STŽ stream.")
    with open("live-stream.json", "w", encoding="utf-8") as file:
        json.dump(config, file, ensure_ascii=False, indent=2)
        file.write("\n")


def main():
    if not TOKEN:
        raise RuntimeError("GitHub Secret DCAST_API_TOKEN is missing.")
    with open(ARCHIVE_PATH, "r", encoding="utf-8") as file:
        archive = json.load(file)
    if not isinstance(archive, list):
        raise RuntimeError("archiv.json must contain a JSON array.")

    existing_by_id = {
        str(item.get("streamId")): item
        for item in archive
        if isinstance(item, dict) and item.get("streamId")
    }
    added_or_updated = 0
    scanned = 0
    live_streams = []

    page = 1
    while True:
        data = api_get(f"/streams?page={page}&limit=100")
        streams = data.get("streams", [])
        pagination = data.get("pagination", {})
        if not isinstance(streams, list):
            raise RuntimeError("Unexpected DCAST streams response.")
        live_streams.extend(streams)
        for stream in streams:
            if not isinstance(stream, dict):
                continue
            scanned += 1
            stream_id = str(stream.get("id") or "")
            title = str(stream.get("title") or "Záznam utkání").strip()
            print("STREAM DIAGNOSTIC: id=" + (stream_id or "(missing)")
                  + " | title=" + title[:120]
                  + " | status=" + str(stream.get("status"))
                  + " | isLive=" + str(stream.get("isLive"))
                  + " | recording=" + str(stream.get("recording"))
                  + " | watchUrl=" + str(stream.get("watchUrl"))
                  + " | startedAt=" + str(stream.get("startedAt"))
                  + " | endedAt=" + str(stream.get("endedAt")))
            if not stream_id:
                print("  ARCHIVE SKIP: missing stream ID")
                continue
            if stream_id == PERMANENT_STREAM_ID:
                # Diagnostic only: inspect whether DCAST exposes a downloadable
                # recording for the permanent player, but never add it to the
                # match archive (it may contain the manually curated training video).
                try:
                    permanent_status = api_get(
                        "/streams/" + urllib.parse.quote(stream_id, safe="") + "/record/status"
                    )
                    permanent_download = permanent_status.get("download") or {}
                    permanent_stream_status = permanent_status.get("stream") or {}
                    recording_id = permanent_download.get("recordingId")
                    print("  PERMANENT STREAM RECORD STATUS: download.ready="
                          + str(permanent_download.get("ready"))
                          + " | download.onDemand=" + str(permanent_download.get("onDemand"))
                          + " | recordingId=" + str(recording_id)
                          + " | completedAt=" + str(permanent_download.get("completedAt"))
                          + " | sizeBytes=" + str(permanent_download.get("sizeBytes"))
                          + " | downloadUrlHost="
                          + str(urllib.parse.urlparse(str(permanent_download.get("url") or "")).netloc or "(none)")
                          + " | downloadUrlPath="
                          + str(urllib.parse.urlparse(str(permanent_download.get("url") or "")).path or "(none)")
                          + " | qualitiesUrlHost="
                          + str(urllib.parse.urlparse(str(permanent_download.get("qualitiesUrl") or "")).netloc or "(none)")
                          + " | transcodingStatus="
                          + str(permanent_stream_status.get("transcodingStatus"))
                          + " | downloadFields=" + ",".join(sorted(permanent_download.keys()))
                          + " | streamFields=" + ",".join(sorted(permanent_stream_status.keys()))
                          + " | mkvPath=" + repr(permanent_stream_status.get("mkvPath")))

                    # Inspect documented stream-card settings and recording qualities.
                    try:
                        stream_details = api_get(
                            "/streams/" + urllib.parse.quote(stream_id, safe="")
                        )
                        print("  PERMANENT STREAM SETTINGS: newCardPerBroadcast="
                              + str(stream_details.get("newCardPerBroadcast"))
                              + " | responseFields=" + ",".join(sorted(stream_details.keys())))
                    except urllib.error.HTTPError as error:
                        print("  PERMANENT STREAM SETTINGS: HTTP " + str(error.code))

                    try:
                        quality_data = api_get(
                            "/streams/" + urllib.parse.quote(stream_id, safe="")
                            + "/recording/qualities"
                        )
                        qualities = quality_data.get("qualities", [])
                        print("  PERMANENT RECORDING QUALITIES: count="
                              + str(len(qualities) if isinstance(qualities, list) else "unknown")
                              + " | responseFields=" + ",".join(sorted(quality_data.keys())))
                        if isinstance(qualities, list):
                            for quality in qualities:
                                if not isinstance(quality, dict):
                                    continue
                                url = urllib.parse.urlparse(str(quality.get("downloadUrl") or ""))
                                print("    QUALITY: name=" + str(quality.get("quality"))
                                      + " | height=" + str(quality.get("height"))
                                      + " | ready=" + str(quality.get("ready"))
                                      + " | sizeBytes=" + str(quality.get("sizeBytes"))
                                      + " | downloadHost=" + (url.netloc or "(none)")
                                      + " | downloadPath=" + (url.path or "(none)")
                                      + " | fields=" + ",".join(sorted(quality.keys())))
                    except urllib.error.HTTPError as error:
                        print("  PERMANENT RECORDING QUALITIES: HTTP " + str(error.code))
                except urllib.error.HTTPError as error:
                    print("  PERMANENT STREAM RECORD STATUS: HTTP " + str(error.code))
                print("  ARCHIVE SKIP: permanent player preserved; diagnostic only")
                continue
            if stream.get("isLive") is True or str(stream.get("status", "")).upper() == "LIVE":
                print("  ARCHIVE SKIP: stream is live")
                continue
            if stream.get("recording") is not True:
                print("  ARCHIVE SKIP: recording flag is not true")
                continue

            watch_url = stream.get("watchUrl")
            if not valid_watch_url(watch_url):
                print("  ARCHIVE SKIP: unsupported or missing watchUrl")
                continue

            try:
                status_data = api_get(
                    "/streams/" + urllib.parse.quote(stream_id, safe="") + "/record/status"
                )
            except urllib.error.HTTPError as error:
                if error.code in (404, 409):
                    continue
                raise

            download = status_data.get("download") or {}
            stream_status = status_data.get("stream") or {}
            transcode_status = str(stream_status.get("transcodingStatus") or "").lower()
            print("  RECORD STATUS: download.ready=" + str(download.get("ready"))
                  + " | download.onDemand=" + str(download.get("onDemand"))
                  + " | transcodingStatus=" + str(stream_status.get("transcodingStatus"))
                  + " | downloadFields=" + ",".join(sorted(download.keys()))
                  + " | streamFields=" + ",".join(sorted(stream_status.keys())))
            if download.get("ready") is not True or download.get("onDemand") is not True:
                print("  ARCHIVE SKIP: on-demand recording is not ready")
                continue
            # DCAST may leave transcodingStatus empty even when the on-demand
            # recording is ready. Reject only an explicit failed state.
            if transcode_status == "failed":
                print("  ARCHIVE SKIP: DCAST reports transcoding failure")
                continue

            date_value = stream.get("endedAt") or stream.get("startedAt") or stream.get("createdAt")
            parsed = parse_date(date_value)
            if not parsed:
                continue
            entry = {
                "streamId": stream_id,
                "title": title,
                "date": parsed.date().isoformat(),
                "dateLabel": "Záznam • " + date_label(date_value),
                "watch": watch_url,
                "category": category_for_title(title),
                "source": "dcast",
            }
            previous = existing_by_id.get(stream_id)
            if previous != entry:
                existing_by_id[stream_id] = entry
                added_or_updated += 1

        total_pages = pagination.get("pages", page) if isinstance(pagination, dict) else page
        if page >= int(total_pages or page) or not streams:
            break
        page += 1

    update_live_stream(live_streams)

    # Diagnostic-only inspection of DCAST's separate video library.
    # Do not publish or alter archive entries until the API response schema
    # and playback URLs have been verified.
    try:
        video_data = api_get("/videos?page=1&limit=100")
        print("DCAST VIDEO LIBRARY: responseFields=" + ",".join(sorted(video_data.keys())))
        video_lists = [
            (key, value) for key, value in video_data.items()
            if isinstance(value, list) and all(isinstance(item, dict) for item in value)
        ]
        if not video_lists:
            print("DCAST VIDEO LIBRARY: no video list found on first page")
        for list_name, videos in video_lists:
            print("DCAST VIDEO LIBRARY: list=" + list_name + " | count=" + str(len(videos)))
            for video in videos:
                safe_fields = (
                    "id", "title", "name", "status", "state", "createdAt",
                    "updatedAt", "duration", "watchUrl", "playbackUrl", "url",
                )
                details = []
                for field in safe_fields:
                    value = video.get(field)
                    if value is not None and not isinstance(value, (dict, list)):
                        details.append(field + "=" + str(value)[:240])
                print("  DCAST VIDEO: " + " | ".join(details)
                      + " | fields=" + ",".join(sorted(video.keys())))
    except urllib.error.HTTPError as error:
        print("DCAST VIDEO LIBRARY: HTTP " + str(error.code))
    except (ValueError, RuntimeError) as error:
        print("DCAST VIDEO LIBRARY: diagnostic failed: "
              + type(error).__name__ + " " + str(error)[:200])

    # Preserve manually curated items (including the training video).
    manual_items = [
        item for item in archive
        if isinstance(item, dict) and not item.get("streamId")
    ]
    combined = manual_items + list(existing_by_id.values())
    combined.sort(key=lambda item: str(item.get("date", "")), reverse=True)
    with open(ARCHIVE_PATH, "w", encoding="utf-8") as file:
        json.dump(combined, file, ensure_ascii=False, indent=2)
        file.write("\n")

    print(f"DCAST streams scanned: {scanned}")
    print(f"Completed recordings in archive: {len(existing_by_id)}")
    print(f"New or updated entries: {added_or_updated}")
    print(f"Manual archive entries preserved: {len(manual_items)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("Archive update failed:", type(exc).__name__, str(exc)[:300])
        sys.exit(1)
