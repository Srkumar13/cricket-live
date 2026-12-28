import json
import os
import re
import time
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup

BST = timezone(timedelta(hours=6))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/json, text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.espncricinfo.com/"
}

def load_filters():
    with open("filters.json", "r", encoding="utf-8") as f:
        return json.load(f)

def clean_tournament(name, aliases):
    if not name:
        return "Cricket Series"
    name = name.strip()
    if name in aliases:
        return aliases[name]
    for k, v in aliases.items():
        if k.lower() in name.lower():
            return v
    name = re.sub(r",?\s*20\d{2}(-\d{2})?$", "", name).strip()
    return name

def parse_iso_utc(dt_str):
    if not dt_str:
        return None
    try:
        s = str(dt_str).strip()
        if s.isdigit():
            val = int(s)
            if val > 1e12:
                val = val / 1000.0
            return datetime.fromtimestamp(val, tz=timezone.utc)
        s = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None

def normalize_key(t1, t2, dt_utc):
    a = re.sub(r"[^a-z0-9]", "", t1.lower())
    b = re.sub(r"[^a-z0-9]", "", t2.lower())
    teams = "_".join(sorted([a, b]))
    day_bucket = dt_utc.strftime("%Y%m%d")
    return f"{teams}_{day_bucket}"

def fetch_espncricinfo_api(aliases):
    matches = []
    urls = [
        "https://hs-consumer-api.espncricinfo.com/v1/pages/matches/upcoming?lang=en",
        "https://hs-consumer-api.espncricinfo.com/v1/pages/matches/current?lang=en"
    ]
    for url in urls:
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            if r.status_code != 200:
                continue
            data = r.json()
            raw_matches = data.get("matches", [])
            if not raw_matches and isinstance(data.get("content"), dict):
                raw_matches = data["content"].get("matches", [])
            for m in raw_matches:
                state = str(m.get("state", "")).upper()
                stage = str(m.get("stage", "")).upper()
                if state in ("LIVE", "POST") or stage == "RUNNING":
                    continue
                start_dt = parse_iso_utc(m.get("startTime") or m.get("startDate"))
                if not start_dt:
                    continue
                teams = m.get("teams", [])
                if len(teams) < 2:
                    continue
                t1 = teams[0].get("team", {}).get("longName") or teams[0].get("team", {}).get("name") or ""
                t2 = teams[1].get("team", {}).get("longName") or teams[1].get("team", {}).get("name") or ""
                if not t1 or not t2 or "TBA" in t1.upper() or "TBA" in t2.upper():
                    continue
                series_name = m.get("series", {}).get("longName") or m.get("series", {}).get("name") or ""
                slug = m.get("slug", "")
                series_slug = m.get("series", {}).get("slug", "")
                series_id = m.get("series", {}).get("objectId", "")
                match_id = m.get("objectId", "")
                link = f"https://www.espncricinfo.com/series/{series_slug}-{series_id}/{slug}-{match_id}/live-cricket-score" if match_id else "https://www.espncricinfo.com/live-cricket-match-schedule-fixtures"
                matches.append({
                    "team1": t1.strip(),
                    "team2": t2.strip(),
                    "tournament": clean_tournament(series_name, aliases),
                    "start_utc": start_dt,
                    "source": "ESPNcricinfo",
                    "url": link
                })
        except Exception:
            continue
    return matches

def fetch_espn_scoreboard(aliases):
    matches = []
    now_utc = datetime.now(timezone.utc)
    for d in range(0, 8):
        dt_str = (now_utc + timedelta(days=d)).strftime("%Y%m%d")
        url = f"https://site.web.api.espn.com/apis/site/v2/sports/cricket/scoreboard?dates={dt_str}"
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                continue
            data = r.json()
            for ev in data.get("events", []):
                status_type = ev.get("status", {}).get("type", {}).get("state", "").lower()
                if status_type in ("in", "post"):
                    continue
                start_dt = parse_iso_utc(ev.get("date"))
                if not start_dt:
                    continue
                comps = ev.get("competitions", [])
                if not comps:
                    continue
                competitors = comps[0].get("competitors", [])
                if len(competitors) < 2:
                    continue
                t1 = competitors[0].get("team", {}).get("displayName") or competitors[0].get("team", {}).get("name") or ""
                t2 = competitors[1].get("team", {}).get("displayName") or competitors[1].get("team", {}).get("name") or ""
                if not t1 or not t2 or "TBA" in t1.upper() or "TBA" in t2.upper():
                    continue
                league_name = ev.get("league", {}).get("name") or ev.get("shortName") or ""
                link = ""
                for l in ev.get("links", []):
                    if l.get("href"):
                        link = l["href"]
                        break
                matches.append({
                    "team1": t1.strip(),
                    "team2": t2.strip(),
                    "tournament": clean_tournament(league_name, aliases),
                    "start_utc": start_dt,
                    "source": "ESPNcricinfo",
                    "url": link or "https://www.espncricinfo.com/live-cricket-match-schedule-fixtures"
                })
        except Exception:
            continue
    return matches

def fetch_cricbuzz(aliases):
    matches = []
    urls = [
        "https://www.cricbuzz.com/cricket-schedule/upcoming-series/all",
        "https://www.cricbuzz.com/cricket-schedule/upcoming-series/international",
        "https://www.cricbuzz.com/cricket-schedule/upcoming-series/domestic",
        "https://www.cricbuzz.com/cricket-schedule/upcoming-series/league",
        "https://www.cricbuzz.com/cricket-schedule/upcoming-series/women"
    ]
    for url in urls:
        try:
            r = requests.get(url, headers={**HEADERS, "Referer": "https://www.cricbuzz.com/"}, timeout=15)
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.find_all("a", href=re.compile(r"/live-cricket-scores/\d+/")):
                title = a.get_text(" ", strip=True)
                if " vs " not in title.lower() and " v " not in title.lower():
                    continue
                parts = re.split(r"\s+vs\s+|\s+v\s+", title, flags=re.IGNORECASE)
                if len(parts) < 2:
                    continue
                t1 = parts[0].strip()
                t2 = re.split(r",|\(|-", parts[1])[0].strip()
                if not t1 or not t2 or "TBA" in t1.upper() or "TBA" in t2.upper():
                    continue
                parent = a.find_parent("div")
                ts_ms = None
                series_name = "Cricket Series"
                if parent:
                    ts_el = parent.find(attrs={"timestamp": True}) or parent.find(attrs={"ng-bind": re.compile(r"\d{10,13}")})
                    if ts_el and ts_el.get("timestamp"):
                        ts_ms = ts_el.get("timestamp")
                    prev_h = parent.find_previous(["h2", "h3", "a"])
                    if prev_h and "/cricket-series/" in str(prev_h.get("href", "")):
                        series_name = prev_h.get_text(" ", strip=True)
                start_dt = parse_iso_utc(ts_ms)
                if not start_dt:
                    continue
                href = a.get("href", "")
                full_url = f"https://www.cricbuzz.com{href}" if href.startswith("/") else href
                matches.append({
                    "team1": t1,
                    "team2": t2,
                    "tournament": clean_tournament(series_name, aliases),
                    "start_utc": start_dt,
                    "source": "Cricbuzz",
                    "url": full_url
                })
        except Exception:
            continue
    return matches

def main():
    cfg = load_filters()
    m1 = cfg.get("mission_1", {})
    m2 = cfg.get("mission_2", {})
    aliases = m1.get("tournament_aliases", {})
    days_ahead = m1.get("days_ahead", 7)

    now_utc = datetime.now(timezone.utc)
    max_utc = now_utc + timedelta(days=days_ahead)

    all_raw = []
    all_raw.extend(fetch_espncricinfo_api(aliases))
    all_raw.extend(fetch_espn_scoreboard(aliases))
    all_raw.extend(fetch_cricbuzz(aliases))

    seen = {}
    for item in all_raw:
        dt = item["start_utc"]
        if dt <= now_utc + timedelta(minutes=1):
            continue
        if dt > max_utc:
            continue
        key = normalize_key(item["team1"], item["team2"], dt)
        if key not in seen:
            seen[key] = item
        else:
            if item["source"] == "ESPNcricinfo" and seen[key]["source"] != "ESPNcricinfo":
                seen[key] = item

    sorted_matches = sorted(seen.values(), key=lambda x: x["start_utc"])

    serialized_matches = []
    for idx, m in enumerate(sorted_matches):
        dt_bst = m["start_utc"].astimezone(BST)
        serialized_matches.append({
            "id": f"m_{int(m['start_utc'].timestamp())}_{idx}",
            "team1": m["team1"],
            "team2": m["team2"],
            "tournament": m["tournament"],
            "start_ts": int(m["start_utc"].timestamp() * 1000),
            "bst_str": dt_bst.strftime("%d %b, %I:%M %p BST"),
            "source": m["source"],
            "url": m["url"]
        })

    updated_bst = now_utc.astimezone(BST).strftime("%d %b, %I:%M %p BST")

    html = f"""<!DOCTYPE html>
<html lang="bn">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>আগামী 7 দিনের ম্যাচ</title>
<style>
* {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
body {{ background: #f4f6f9; color: #111827; padding: 12px; max-width: 680px; margin: 0 auto; }}
.topbar {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; flex-wrap: wrap; gap: 8px; }}
.title {{ font-size: 18px; font-weight: 700; color: #111827; }}
.badges {{ display: flex; align-items: center; gap: 6px; }}
.fav-filter {{ background: #fff; border: 1px solid #d1d5db; padding: 5px 10px; border-radius: 8px; font-size: 12px; font-weight: 600; cursor: pointer; }}
.fav-filter.active {{ background: #fef3c7; border-color: #f59e0b; color: #92400e; }}
.updated {{ background: #dcfce7; color: #166534; padding: 5px 10px; border-radius: 8px; font-size: 11px; font-weight: 600; }}
.m2-box {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 12px; padding: 12px; margin-bottom: 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); }}
.m2-header {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; flex-wrap: wrap; }}
.time-tabs {{ display: flex; gap: 6px; flex-wrap: wrap; }}
.t-btn {{ background: #f3f4f6; border: 1px solid #e5e7eb; padding: 6px 11px; border-radius: 8px; font-size: 12px; font-weight: 600; cursor: pointer; color: #374151; }}
.t-btn.active {{ background: #111827; color: #fff; border-color: #111827; }}
.saved-btn {{ background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe; padding: 6px 10px; border-radius: 8px; font-size: 12px; font-weight: 600; cursor: pointer; }}
.saved-btn.active {{ background: #1d4ed8; color: #fff; }}
.swipe-track {{ display: flex; gap: 10px; overflow-x: auto; scroll-snap-type: x mandatory; -webkit-overflow-scrolling: touch; padding-bottom: 6px; }}
.swipe-track::-webkit-scrollbar {{ height: 4px; }}
.swipe-track::-webkit-scrollbar-thumb {{ background: #cbd5e1; border-radius: 4px; }}
.acc-card {{ flex: 0 0 88%; scroll-snap-align: start; background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 10px; padding: 10px; }}
.acc-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; padding-bottom: 6px; border-bottom: 1px solid #e2e8f0; }}
.acc-type {{ font-size: 13px; font-weight: 700; color: #0f172a; }}
.acc-idx {{ background: #e0f2fe; color: #0369a1; font-size: 11px; font-weight: 700; padding: 2px 7px; border-radius: 6px; }}
.leg {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 7px 9px; margin-bottom: 6px; }}
.leg:last-child {{ margin-bottom: 0; }}
.leg-teams {{ font-size: 12px; font-weight: 700; color: #1e293b; }}
.leg-meta {{ font-size: 10.5px; color: #64748b; margin: 2px 0 4px; }}
.leg-pick {{ display: inline-block; background: #111827; color: #fff; font-size: 11px; font-weight: 600; padding: 3px 8px; border-radius: 5px; }}
.empty-msg {{ text-align: center; color: #6b7280; font-size: 12.5px; padding: 14px 8px; background: #f9fafb; border-radius: 8px; }}
.saved-panel {{ margin-top: 8px; }}
.batch-group {{ border: 1px solid #dbeafe; background: #f8fafc; border-radius: 10px; padding: 8px; margin-bottom: 10px; }}
.batch-title {{ font-size: 11.5px; font-weight: 700; color: #1e40af; margin-bottom: 6px; display: flex; justify-content: space-between; }}
.match-card {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 12px; padding: 12px; margin-bottom: 10px; }}
.mc-top {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px; }}
.mc-tour {{ font-size: 12px; font-weight: 700; color: #2563eb; }}
.mc-src {{ font-size: 11px; color: #6b7280; display: flex; align-items: center; gap: 6px; }}
.star-btn {{ background: none; border: none; font-size: 18px; cursor: pointer; color: #9ca3af; line-height: 1; }}
.star-btn.fav {{ color: #f59e0b; }}
.mc-teams {{ font-size: 14.5px; font-weight: 700; color: #111827; margin-bottom: 4px; }}
.mc-time {{ font-size: 12px; font-weight: 600; color: #d97706; margin-bottom: 8px; }}
.mc-actions {{ display: flex; justify-content: space-between; align-items: center; }}
.mc-link {{ font-size: 12px; font-weight: 600; color: #2563eb; text-decoration: none; }}
.opt-toggle {{ background: #f3f4f6; border: 1px solid #d1d5db; padding: 5px 10px; border-radius: 7px; font-size: 12px; font-weight: 600; cursor: pointer; }}
.markets-box {{ display: none; margin-top: 10px; padding-top: 10px; border-top: 1px solid #e5e7eb; }}
.markets-box.open {{ display: block; }}
.team-tabs {{ display: flex; gap: 6px; margin-bottom: 8px; }}
.tt-btn {{ flex: 1; padding: 6px; border: 1px solid #d1d5db; background: #f9fafb; border-radius: 7px; font-size: 12px; font-weight: 700; cursor: pointer; }}
.tt-btn.active {{ background: #111827; color: #fff; border-color: #111827; }}
.mkt-sec {{ margin-bottom: 8px; }}
.mkt-name {{ font-size: 11.5px; font-weight: 700; color: #374151; margin-bottom: 4px; }}
.mkt-opts {{ display: flex; flex-wrap: wrap; gap: 5px; }}
.m-chip {{ background: #f3f4f6; border: 1px solid #e5e7eb; padding: 4px 8px; border-radius: 6px; font-size: 11px; color: #1f2937; }}
</style>
</head>
<body>

<div class="topbar">
  <div class="title" id="matchCountTitle">আগামী 7 দিনের ম্যাচ ({len(serialized_matches)})</div>
  <div class="badges">
    <button class="fav-filter" id="favFilterBtn" onclick="toggleFavFilter()">★ ফেভারিট</button>
    <div class="updated">● {updated_bst}</div>
  </div>
</div>

<div class="m2-box">
  <div class="m2-header">
    <div class="time-tabs" id="timeTabs"></div>
    <button class="saved-btn" id="savedToggleBtn" onclick="toggleSavedView()">সেভড ব্যাচ (0)</button>
  </div>
  <div id="m2Content"></div>
</div>

<div id="matchList"></div>

<script>
const MATCHES = {json.dumps(serialized_matches, ensure_ascii=False)};
const CONFIG = {json.dumps({"m1": m1, "m2": m2}, ensure_ascii=False)};

const STORAGE_KEY_BATCHES = "cricket_m2_saved_batches_v3";
const STORAGE_KEY_FAVS = "cricket_m1_favs_v1";

let activeTriggerId = "4h";
let showSavedMode = false;
let onlyFavs = false;
let favSet = new Set(JSON.parse(localStorage.getItem(STORAGE_KEY_FAVS) || "[]"));

function getSavedBatches() {{
  try {{ return JSON.parse(localStorage.getItem(STORAGE_KEY_BATCHES) || "[]"); }}
  catch(e) {{ return []; }}
}}

function saveBatches(batches) {{
  localStorage.setItem(STORAGE_KEY_BATCHES, JSON.stringify(batches));
  updateSavedCount();
}}

function updateSavedCount() {{
  const batches = getSavedBatches();
  document.getElementById("savedToggleBtn").textContent = `সেভড ব্যাচ (${{batches.length}})`;
}}

function seededRandom(seed) {{
  let h = 2166136261 >>> 0;
  for (let i = 0; i < seed.length; i++) {{
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }}
  return function() {{
    h += h << 13; h ^= h >>> 7;
    h += h << 3;  h ^= h >>> 17;
    h += h << 5;
    return (h >>> 0) / 4294967296;
  }};
}}

function shuffleWithRng(arr, rng) {{
  const copy = arr.slice();
  for (let i = copy.length - 1; i > 0; i--) {{
    const j = Math.floor(rng() * (i + 1));
    [copy[i], copy[j]] = [copy[j], copy[i]];
  }}
  return copy;
}}

function foldSizeFromLabel(label) {{
  if (label.startsWith("5-fold")) return 5;
  if (label.startsWith("4-fold")) return 4;
  if (label === "Treble") return 3;
  if (label === "Double") return 2;
  return 2;
}}

function buildCardsForPool(pool, batchSeed) {{
  const rng = seededRandom(batchSeed);
  const countChoices = CONFIG.m2.card_count_choices || [5, 6, 7];
  const targetCards = countChoices[Math.floor(rng() * countChoices.length)];
  const seq = (CONFIG.m2.fold_sequence || ["5-fold accumulator","4-fold accumulator","Treble","Double","5-fold accumulator","4-fold accumulator","Treble"]).slice(0, targetCards);
  const markets = CONFIG.m1.markets || [];

  const cards = [];
  seq.forEach((foldLabel, idx) => {{
    const wantSize = Math.min(foldSizeFromLabel(foldLabel), pool.length);
    const chosenMatches = shuffleWithRng(pool, rng).slice(0, wantSize);
    const legs = chosenMatches.map(m => {{
      const teamChoice = rng() < 0.5 ? m.team1 : m.team2;
      const mkt = markets[Math.floor(rng() * markets.length)];
      const opt = mkt.options[Math.floor(rng() * mkt.options.length)];
      return {{
        matchId: m.id,
        teams: `${{m.team1}} v ${{m.team2}}`,
        meta: `${{m.tournament}} • ${{m.bst_str}}`,
        pick: `${{teamChoice}} • ${{mkt.category}}: ${{opt}}`
      }};
    }});
    cards.push({{
      foldLabel,
      indexLabel: `কার্ড ${{idx + 1}}/${{seq.length}}`,
      legs
    }});
  }});
  return cards;
}}

function evaluateExactTriggers() {{
  const now = Date.now();
  const triggers = CONFIG.m2.time_triggers || [];
  let batches = getSavedBatches();
  let changed = false;

  triggers.forEach(tr => {{
    const targetMs = tr.hours * 3600 * 1000;
    const winMs = (tr.window_minutes || 45) * 60 * 1000;
    const eligible = MATCHES.filter(m => {{
      const diff = m.start_ts - now;
      return diff > 0 && Math.abs(diff - targetMs) <= winMs;
    }});

    if (eligible.length >= tr.min_matches) {{
      const matchSig = eligible.map(x => x.id).sort().join("|");
      const batchKey = `${{tr.id}}::${{matchSig}}`;
      const exists = batches.some(b => b.batchKey === batchKey);
      if (!exists) {{
        const bstNow = new Date(now + 6 * 3600 * 1000);
        const hh = String(bstNow.getUTCHours()).padStart(2, "0");
        const mm = String(bstNow.getUTCMinutes()).padStart(2, "0");
        const cards = buildCardsForPool(eligible, batchKey);
        batches.unshift({{
          batchKey,
          triggerId: tr.id,
          triggerLabel: tr.label,
          createdAtStr: `${{hh}}:${{mm}} BST`,
          matchCount: eligible.length,
          cards
        }});
        changed = true;
      }}
    }}
  }});

  if (changed) {{
    saveBatches(batches);
  }} else {{
    updateSavedCount();
  }}
}}

function renderCardsTrack(cards) {{
  return `<div class="swipe-track">${{cards.map(c => `
    <div class="acc-card">
      <div class="acc-head">
        <span class="acc-type">${{c.foldLabel}}</span>
        <span class="acc-idx">${{c.indexLabel}}</span>
      </div>
      ${{c.legs.map(l => `
        <div class="leg">
          <div class="leg-teams">${{l.teams}}</div>
          <div class="leg-meta">${{l.meta}}</div>
          <div class="leg-pick">${{l.pick}}</div>
        </div>
      `).join("")}}
    </div>
  `).join("")}}</div>`;
}}

function renderM2() {{
  const tabsEl = document.getElementById("timeTabs");
  const triggers = CONFIG.m2.time_triggers || [];
  tabsEl.innerHTML = triggers.map(tr => `
    <button class="t-btn ${{!showSavedMode && activeTriggerId === tr.id ? "active" : ""}}" onclick="selectTrigger('${{tr.id}}')">${{tr.label}}</button>
  `).join("");

  const savedBtn = document.getElementById("savedToggleBtn");
  savedBtn.classList.toggle("active", showSavedMode);

  const contentEl = document.getElementById("m2Content");
  const batches = getSavedBatches();

  if (showSavedMode) {{
    if (!batches.length) {{
      contentEl.innerHTML = `<div class="empty-msg">এখনো কোনো সেভড ব্যাচ জমা হয়নি।</div>`;
      return;
    }}
    contentEl.innerHTML = `<div class="saved-panel">${{batches.map(b => `
      <div class="batch-group">
        <div class="batch-title">
          <span>${{b.triggerLabel}} ব্যাচ (${{b.matchCount}}টি ম্যাচ)</span>
          <span>ট্রিগার: ${{b.createdAtStr}}</span>
        </div>
        ${{renderCardsTrack(b.cards)}}
      </div>
    `).join("")}}</div>`;
    return;
  }}

  const tr = triggers.find(t => t.id === activeTriggerId) || triggers[0];
  const matchingBatches = batches.filter(b => b.triggerId === tr.id);
  if (!matchingBatches.length) {{
    contentEl.innerHTML = `<div class="empty-msg">ঠিক ${{tr.hours}} ঘণ্টা আগে ট্রিগার হওয়া (সর্বনিম্ন ${{tr.min_matches}}টি ম্যাচ) কোনো ব্যাচ এখনো তৈরি হয়নি।</div>`;
    return;
  }}
  contentEl.innerHTML = renderCardsTrack(matchingBatches[0].cards);
}}

function selectTrigger(id) {{
  showSavedMode = false;
  activeTriggerId = id;
  renderM2();
}}

function toggleSavedView() {{
  showSavedMode = !showSavedMode;
  renderM2();
}}

function formatCountdown(ms) {{
  if (ms <= 0) return "শুরু হয়েছে";
  const totalSec = Math.floor(ms / 1000);
  const d = Math.floor(totalSec / 86400);
  const h = Math.floor((totalSec % 86400) / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (d > 0) return `বাকি: ${{d}}দি ${{h}}ঘ ${{m}}মি`;
  return `বাকি: ${{h}}ঘ ${{m}}মি ${{s}}সে`;
}}

function toggleFav(id) {{
  if (favSet.has(id)) favSet.delete(id);
  else favSet.add(id);
  localStorage.setItem(STORAGE_KEY_FAVS, JSON.stringify([...favSet]));
  renderMatches();
}}

function toggleFavFilter() {{
  onlyFavs = !onlyFavs;
  document.getElementById("favFilterBtn").classList.toggle("active", onlyFavs);
  renderMatches();
}}

function toggleMarkets(id) {{
  const box = document.getElementById("mkt_" + id);
  if (box) box.classList.toggle("open");
}}

function switchTeamTab(id, teamIdx) {{
  const b1 = document.getElementById(`tt_${{id}}_1`);
  const b2 = document.getElementById(`tt_${{id}}_2`);
  if (b1 && b2) {{
    b1.classList.toggle("active", teamIdx === 1);
    b2.classList.toggle("active", teamIdx === 2);
  }}
}}

function renderMatches() {{
  const now = Date.now();
  const activeMatches = MATCHES.filter(m => m.start_ts > now);
  document.getElementById("matchCountTitle").textContent = `আগামী 7 দিনের ম্যাচ (${{activeMatches.length}})`;

  const visible = onlyFavs ? activeMatches.filter(m => favSet.has(m.id)) : activeMatches;
  const listEl = document.getElementById("matchList");
  if (!visible.length) {{
    listEl.innerHTML = `<div class="empty-msg">কোনো ম্যাচ পাওয়া যায়নি।</div>`;
    return;
  }}

  const marketsHtml = (CONFIG.m1.markets || []).map(mk => `
    <div class="mkt-sec">
      <div class="mkt-name">${{mk.category}}</div>
      <div class="mkt-opts">${{mk.options.map(o => `<span class="m-chip">${{o}}</span>`).join("")}}</div>
    </div>
  `).join("");

  listEl.innerHTML = visible.map(m => `
    <div class="match-card">
      <div class="mc-top">
        <span class="mc-tour">${{m.tournament}}</span>
        <span class="mc-src">${{m.source}} <button class="star-btn ${{favSet.has(m.id) ? "fav" : ""}}" onclick="toggleFav('${{m.id}}')">${{favSet.has(m.id) ? "★" : "☆"}}</button></span>
      </div>
      <div class="mc-teams">${{m.team1}} v ${{m.team2}}</div>
      <div class="mc-time">${{m.bst_str}} • <span class="cd" data-ts="${{m.start_ts}}">${{formatCountdown(m.start_ts - now)}}</span></div>
      <div class="mc-actions">
        <a class="mc-link" href="${{m.url}}" target="_blank" rel="noopener">বিস্তারিত →</a>
        <button class="opt-toggle" onclick="toggleMarkets('${{m.id}}')">ম্যাচ অপশন ▼</button>
      </div>
      <div class="markets-box" id="mkt_${{m.id}}">
        <div class="team-tabs">
          <button class="tt-btn active" id="tt_${{m.id}}_1" onclick="switchTeamTab('${{m.id}}', 1)">${{m.team1}}</button>
          <button class="tt-btn" id="tt_${{m.id}}_2" onclick="switchTeamTab('${{m.id}}', 2)">${{m.team2}}</button>
        </div>
        ${{marketsHtml}}
      </div>
    </div>
  `).join("");
}}

evaluateExactTriggers();
renderM2();
renderMatches();

setInterval(() => {{
  const now = Date.now();
  document.querySelectorAll(".cd").forEach(el => {{
    const ts = Number(el.getAttribute("data-ts"));
    el.textContent = formatCountdown(ts - now);
  }});
  evaluateExactTriggers();
}}, 1000);
</script>
</body>
</html>"""

with open("index.html", "w", encoding="utf-8") as f:
    f.write(html)

if __name__ == "__main__":
    main()
