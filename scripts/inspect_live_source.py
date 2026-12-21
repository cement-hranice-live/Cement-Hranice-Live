# Diagnostic only: this script inspects a completed public ČSH match without changing live.json.
import json
import re
import subprocess
from pathlib import Path
from html import unescape

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
MATCHES_FILE = ROOT / "matches.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; CementHraniceLive/1.0)"}
UUID_URL = re.compile(r"/(?:zapas/detail|detail/zapas)/[0-9a-fA-F-]{36}")

def main():
    data = json.loads(MATCHES_FILE.read_text(encoding="utf-8"))
    matches = data.get("matches", [])
    candidates = [
        m for m in matches
        if UUID_URL.search(m.get("url", "")) and m.get("score")
    ]
    if not candidates:
        raise RuntimeError("V matches.json není žádný dokončený zápas s detailním odkazem.")

    match = sorted(candidates, key=lambda m: (m.get("date", ""), m.get("time", "")))[-1]
    url = match["url"]
    print("DIAGNOSTIKA ČSH – vybraný zápas:", match.get("category"), match.get("date"),
          match.get("home"), "-", match.get("away"), match.get("score"))
    print("URL:", url)

    response = requests.get(url, headers=HEADERS, timeout=40)
    response.raise_for_status()
    html = response.text
    soup = BeautifulSoup(unescape(html), "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    print("TITLE:", title)
    print("HTML_BYTES:", len(html.encode("utf-8")))

    # Zjistíme, jaké časové/událostní proměnné ČSH skutečně posílá v HTML.
    needles = ("matchTime", "timeline", "event", "timeout", "penalt",
               "suspension", "goal", "score", "period", "half")
    seen = set()
    for needle in needles:
        count = html.lower().count(needle.lower())
        if count:
            print("SOURCE_TOKEN:", needle, "count=", count)
            if needle.lower() in ("matchtime", "timeline", "timeout", "penalt", "suspension"):
                for m in list(re.finditer(re.escape(needle), html, re.I))[:3]:
                    excerpt = re.sub(r"\s+", " ", html[max(0, m.start()-220):m.start()+420])
                    key = (needle, excerpt)
                    if key not in seen:
                        seen.add(key)
                        print("SOURCE_EXCERPT:", needle, excerpt[:700])

    # Prohlédneme stejno-origin JS balíčky ČSH: obsahují názvy typů akcí a API cesty.
    from urllib.parse import urljoin, urlparse
    script_urls = []
    for tag in soup.find_all("script", src=True):
        asset = urljoin(url, tag.get("src", ""))
        if urlparse(asset).netloc == urlparse(url).netloc and asset.endswith(".js"):
            script_urls.append(asset)
    print("SAME_ORIGIN_JS_ASSETS:", len(script_urls))
    for asset in script_urls[:15]:
        try:
            js_response = requests.get(asset, headers=HEADERS, timeout=15)
            if not js_response.ok:
                continue
            js = js_response.text
            for needle in ("competitionMatchEventTypeId", "competitionMatchEventType", "isTwoPunishment", "isTeamTimeout",
                           "isGoalFromSeven", "isMissedSeven", "isYellowCard",
                           "isRedCard", "isBlueCard", "timeout", "timeOut",
                           "matchEvents", "match/detail"):
                hits = list(re.finditer(re.escape(needle), js, re.I))
                if hits:
                    print("JS_TOKEN:", asset, needle, "count=", len(hits))
                    for hit in hits[:2]:
                        excerpt = re.sub(r"\\s+", " ", js[max(0,hit.start()-260):hit.start()+620])
                        print("JS_EXCERPT:", needle, excerpt[:900])
        except requests.RequestException as error:
            print("JS_FETCH_ERROR:", asset, str(error)[:180])

    # Struktura HTML uzlů obsahujících herní čas nebo známé typy událostí.
    time_re = re.compile(r"^\d{1,2}:\d{2}$")
    printed = 0
    for node in soup.find_all(string=time_re):
        parent = node.parent
        chain = []
        current = parent
        for _ in range(5):
            if current is None:
                break
            chain.append({
                "tag": current.name,
                "class": current.get("class", []),
                "id": current.get("id"),
                "text": re.sub(r"\s+", " ", current.get_text(" ", strip=True))[:180]
            })
            current = current.parent
        print("TIME_NODE:", json.dumps(chain, ensure_ascii=False))
        printed += 1
        if printed >= 12:
            break
    print("TIME_NODES_SHOWN:", printed)

    # Pokus o rozbalení serializovaných Nuxt dat stejným způsobem jako update_matches.py.
    payload = re.search(r"window\.__NUXT__\s*=\s*(.*?)</script>", html, re.S)
    if not payload:
        print("NUXT_PAYLOAD: not found")
        return
    expression = payload.group(1).strip().rstrip(";")
    node_code = r"""
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync(0, 'utf8');
const page = vm.runInNewContext('(' + source + ')', {}, {timeout:8000});
const root = page && page.data && page.data[0];
const match = root && root.match;
console.log('DETAIL_ROOT_KEYS', Object.keys(root || {}));
console.log('MATCH_KEYS', Object.keys(match || {}));
if (match && Array.isArray(match.events)) {
  const groups = {};
  for (const ev of match.events) {
    const id = String(ev.competitionMatchEventTypeId ?? 'null');
    (groups[id] ||= []).push(ev);
  }
  for (const [type, events] of Object.entries(groups)) {
    console.log('EVENT_TYPE_GROUP', type, 'count=', events.length,
      JSON.stringify(events.slice(0, 5)).slice(0, 3000));
  }
}
for (const [key, value] of Object.entries(root || {})) {
  if (/event|period|type|team/i.test(key)) {
    console.log('ROOT_MATCHING_FIELD', key,
      JSON.stringify(value).slice(0, 3000));
  }
}
const terms = /(event|timeline|matchtime|timeout|penalt|suspension|goal|score|period|half|clock|action)/i;
let shown = 0;
function walk(value, path, depth) {
  if (shown >= 100 || depth > 10 || value == null) return;
  if (Array.isArray(value)) {
    if (value.length && value.some(x => x && typeof x === 'object')) {
      const sample = value.slice(0, 2).map(x => {
        if (x && typeof x === 'object') {
          const out = {};
          for (const [k,v] of Object.entries(x).slice(0, 18)) {
            out[k] = (typeof v === 'string' && v.length > 180) ? v.slice(0,180) : v;
          }
          return out;
        }
        return x;
      });
      if (terms.test(path)) {
        console.log('NUXT_ARRAY', path, 'length=', value.length, JSON.stringify(sample).slice(0,1800));
        shown++;
      }
    }
    value.slice(0, 30).forEach((v,i)=>walk(v, path+'['+i+']', depth+1));
  } else if (typeof value === 'object') {
    for (const [key, child] of Object.entries(value)) {
      const next = path ? path+'.'+key : key;
      if (terms.test(key) && (child == null || typeof child !== 'object')) {
        console.log('NUXT_FIELD', next, JSON.stringify(child).slice(0,400));
        shown++;
      }
      walk(child, next, depth+1);
    }
  }
}
console.log('NUXT_ROOT_KEYS', Object.keys(page || {}));
walk(page, 'root', 0);
"""
    result = subprocess.run(
        ["node", "-e", node_code], input=expression, text=True,
        capture_output=True, timeout=15
    )
    if result.returncode:
        print("NUXT_PARSE_ERROR:", result.stderr[:2000])
    else:
        print("NUXT_INSPECTION_BEGIN")
        print(result.stdout[:18000])
        print("NUXT_INSPECTION_END")

if __name__ == "__main__":
    main()
