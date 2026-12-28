import json
import os
import re
import urllib.request
from datetime import datetime, timezone, timedelta

BST = timezone(timedelta(hours=6))


def load_filters():
    if os.path.exists("filters.json"):
        with open("filters.json", "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def fetch_url(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json, text/html, */*"
        }
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def normalize_team(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def simplify_tournament(name, aliases):
    if not name:
        return "Cricket Series"
    for k, v in aliases.items():
        if k.lower() in name.lower():
            return v
    return name.strip()


def fetch_espn_matches(aliases, now_utc, max_utc):
    matches = []
    urls = [
        "https://hs-consumer-api.espncricinfo.com/v1/pages/matches/current?lang=en&latest=true",
        "https://hs-consumer-api.espncricinfo.com/v1/pages/matches/upcoming?lang=en"
    ]
    for url in urls:
        try:
            raw = fetch_url(url)
            data = json.loads(raw)
            items = data.get("matches", [])
            for m in items:
                state = str(m.get("state", "")).upper()
                if state not in ("PRE", "SCHEDULED", "UPCOMING"):
                    continue
                start_str = m.get("startTime") or m.get("startDate")
                if not start_str:
                    continue
                dt = datetime.fromisoformat(start_str.replace("Z", "+00:00"))
                if dt <= now_utc or dt > max_utc:
                    continue
                teams = m.get("teams", [])
                if len(teams) < 2:
                    continue
                t1 = teams[0].get("team", {}).get("longName") or teams[0].get("team", {}).get("name", "Team 1")
                t2 = teams[1].get("team", {}).get("longName") or teams[1].get("team", {}).get("name", "Team 2")
                series_name = m.get("series", {}).get("longName") or m.get("series", {}).get("name", "")
                slug = m.get("slug", "")
                obj_id = m.get("objectId", "")
                series_id = m.get("series", {}).get("objectId", "")
                link = f"https://www.espncricinfo.com/series/{series_id}/{slug}-{obj_id}" if slug and obj_id else "https://www.espncricinfo.com/live-cricket-match-schedule-fixtures"
                matches.append({
                    "id": f"espn_{obj_id or normalize_team(t1+t2)}_{int(dt.timestamp())}",
                    "team1": t1,
                    "team2": t2,
                    "tournament": simplify_tournament(series_name, aliases),
                    "start_ts": int(dt.timestamp() * 1000),
                    "source": "ESPNcricinfo",
                    "url": link
                })
        except Exception:
            continue
    return matches


def fetch_cricbuzz_matches(aliases, now_utc, max_utc):
    matches = []
    try:
        html_text = fetch_url("https://www.cricbuzz.com/cricket-schedule/upcoming-series/all")
        blocks = re.findall(r'(\d{13})[^>]*>.*?<a[^>]+href="(/live-cricket-scores/\d+/[^"]+)"[^>]*>([^<]+)</a>', html_text, re.S)
        for ts_str, href, title in blocks:
            ts_ms = int(ts_str)
            dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
            if dt <= now_utc or dt > max_utc:
                continue
            parts = re.split(r"\s+vs\s+|\s+v\s+", title.split(",")[0], flags=re.I)
            if len(parts) < 2:
                continue
            t1, t2 = parts[0].strip(), parts[1].strip()
            matches.append({
                "id": f"cb_{ts_ms}_{normalize_team(t1+t2)}",
                "team1": t1,
                "team2": t2,
                "tournament": simplify_tournament("Upcoming Match", aliases),
                "start_ts": ts_ms,
                "source": "Cricbuzz",
                "url": f"https://www.cricbuzz.com{href}"
            })
    except Exception:
        pass
    return matches


def deduplicate_and_sort(matches):
    seen = set()
    unique = []
    for m in sorted(matches, key=lambda x: x["start_ts"]):
        day_key = datetime.fromtimestamp(m["start_ts"] / 1000.0, tz=BST).strftime("%Y-%m-%d")
        pair = tuple(sorted([normalize_team(m["team1"]), normalize_team(m["team2"])]))
        key = (day_key, pair)
        if key in seen:
            continue
        seen.add(key)
        unique.append(m)
    return unique


def build_html(matches, filters):
    now_bst = datetime.now(BST).strftime("%d %b, %I:%M %p BST")
    matches_json = json.dumps(matches, ensure_ascii=False)
    filters_json = json.dumps(filters, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="bn">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Upcoming Cricket Matches</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  body {{ background: #ffffff; color: #111827; padding: 14px; max-width: 760px; margin: 0 auto; }}
  .topbar {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; gap: 8px; flex-wrap: wrap; }}
  .title {{ font-size: 18px; font-weight: 700; }}
  .badges {{ display: flex; align-items: center; gap: 6px; }}
  .badge {{ font-size: 12px; padding: 4px 10px; border-radius: 999px; border: 1px solid #e5e7eb; background: #f9fafb; cursor: pointer; }}
  .badge.active {{ background: #111827; color: #fff; border-color: #111827; }}
  .badge.time {{ background: #ecfdf5; color: #065f46; border-color: #a7f3d0; cursor: default; }}
  .m2-box {{ border: 1px solid #e5e7eb; border-radius: 12px; padding: 12px; margin-bottom: 16px; background: #f8fafc; }}
  .m2-header {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 10px; }}
  .time-tabs {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .t-btn {{ padding: 6px 12px; border-radius: 8px; border: 1px solid #d1d5db; background: #fff; font-size: 12px; font-weight: 600; cursor: pointer; }}
  .t-btn.active {{ background: #111827; color: #fff; border-color: #111827; }}
  .saved-btn {{ padding: 6px 12px; border-radius: 8px; border: 1px solid #bae6fd; background: #e0f2fe; color: #0369a1; font-size: 12px; font-weight: 600; cursor: pointer; }}
  .swipe-track {{ display: flex; gap: 12px; overflow-x: auto; scroll-snap-type: x mandatory; -webkit-overflow-scrolling: touch; padding-bottom: 6px; }}
  .swipe-track::-webkit-scrollbar {{ height: 5px; }}
  .swipe-track::-webkit-scrollbar-thumb {{ background: #cbd5e1; border-radius: 4px; }}
  .slip-card {{ flex: 0 0 88%; scroll-snap-align: start; background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px; }}
  .slip-head {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #f1f5f9; padding-bottom: 6px; margin-bottom: 8px; font-size: 13px; font-weight: 700; }}
  .slip-tag {{ background: #e0f2fe; color: #0369a1; padding: 2px 8px; border-radius: 999px; font-size: 11px; }}
  .slip-item {{ padding: 6px 0; border-bottom: 1px dashed #f1f5f9; }}
  .slip-item:last-child {{ border-bottom: none; }}
  .slip-match {{ font-size: 13px; font-weight: 600; }}
  .slip-sub {{ font-size: 11px; color: #64748b; margin: 2px 0 4px; }}
  .slip-pick {{ display: inline-block; background: #111827; color: #fff; font-size: 11px; font-weight: 600; padding: 3px 8px; border-radius: 5px; }}
  .empty-msg {{ text-align: center; font-size: 13px; color: #64748b; padding: 16px 8px; }}
  .match-card {{ border: 1px solid #e5e7eb; border-radius: 12px; padding: 12px; margin-bottom: 10px; background: #fff; }}
  .mc-top {{ display: flex; justify-content: space-between; font-size: 12px; color: #6b7280; margin-bottom: 4px; }}
  .star-btn {{ background: none; border: none; font-size: 18px; cursor: pointer; color: #9ca3af; line-height: 1; }}
  .star-btn.fav {{ color: #f59e0b; }}
  .mc-teams {{ font-size: 15px; font-weight: 700; margin-bottom: 4px; }}
  .mc-time {{ font-size: 12px; color: #d97706; font-weight: 600; margin-bottom: 8px; }}
  .mc-actions {{ display: flex; justify-content: space-between; align-items: center; }}
  .mc-link {{ font-size: 12px; color: #2563eb; text-decoration: none; font-weight: 600; }}
  .opt-toggle {{ font-size: 12px; padding: 5px 10px; border-radius: 6px; border: 1px solid #d1d5db; background: #f9fafb; cursor: pointer; font-weight: 600; }}
  .markets-panel {{ display: none; margin-top: 10px; border-top: 1px solid #f3f4f6; padding-top: 10px; }}
  .markets-panel.open {{ display: block; }}
  .team-tabs {{ display: flex; gap: 6px; margin-bottom: 10px; }}
  .team-tab {{ flex: 1; padding: 6px; border: 1px solid #d1d5db; border-radius: 6px; background: #f9fafb; font-size: 12px; font-weight: 600; cursor: pointer; }}
  .team-tab.active {{ background: #111827; color: #fff; border-color: #111827; }}
  .mkt-group {{ margin-bottom: 8px; }}
  .mkt-title {{ font-size: 12px; font-weight: 600; color: #374151; margin-bottom: 4px; }}
  .mkt-opts {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .mkt-btn {{ font-size: 11px; padding: 4px 10px; border: 1px solid #d1d5db; border-radius: 6px; background: #fff; cursor: pointer; }}
  .mkt-btn.sel {{ background: #111827; color: #fff; border-color: #111827; }}
  .saved-drawer {{ display: none; margin-top: 10px; border-top: 1px solid #e2e8f0; padding-top: 10px; }}
  .saved-drawer.open {{ display: block; }}
  .batch-box {{ background: #fff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 8px; margin-bottom: 8px; }}
  .batch-title {{ font-size: 12px; font-weight: 700; color: #0f172a; margin-bottom: 6px; display: flex; justify-content: space-between; }}
</style>
</head>
<body>
  <div class="topbar">
    <div class="title" id="matchCountTitle">আগামী 7 দিনের ম্যাচ (0)</div>
    <div class="badges">
      <button class="badge" id="favFilterBtn" onclick="toggleFavFilter()">★ ফেভারিট</button>
      <span class="badge time">• {now_bst}</span>
    </div>
  </div>

  <div class="m2-box">
    <div class="m2-header">
      <div class="time-tabs" id="timeTabs"></div>
      <button class="saved-btn" id="savedBatchBtn" onclick="toggleSavedDrawer()">সেভড ব্যাচ (0)</button>
    </div>
    <div id="slipContainer"></div>
    <div class="saved-drawer" id="savedDrawer"></div>
  </div>

  <div id="matchList"></div>

<script>
const RAW_MATCHES = {matches_json};
const FILTERS = {filters_json};
const M1 = FILTERS.mission_1 || {{}};
const M2 = FILTERS.mission_2 || {{}};

let favs = JSON.parse(localStorage.getItem("cricket_favs") || "[]");
let favOnly = false;
let activeTriggerId = "4h";
let savedBatches = JSON.parse(localStorage.getItem("cricket_saved_batches_v2") || "[]");

function formatBST(ts) {{
  const d = new Date(ts + 6 * 3600 * 1000);
  const months = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  const day = String(d.getUTCDate()).padStart(2, "0");
  const mon = months[d.getUTCMonth()];
  let hr = d.getUTCHours();
  const min = String(d.getUTCMinutes()).padStart(2, "0");
  const ampm = hr >= 12 ? "PM" : "AM";
  hr = hr % 12 || 12;
  return `${{day}} ${{mon}}, ${{String(hr).padStart(2,"0")}}:${{min}} ${{ampm}} BST`;
}}

function formatCountdown(diffMs) {{
  if (diffMs <= 0) return "শুরু হয়েছে";
  const mins = Math.floor(diffMs / 60000);
  const days = Math.floor(mins / 1440);
  const hrs = Math.floor((mins % 1440) / 60);
  const remMins = mins % 60;
  if (days > 0) return `${{days}} দিন ${{hrs}} ঘণ্টা`;
  return `${{hrs}}ঘ ${{remMins}}মি`;
}}

function shuffle(arr) {{
  const a = arr.slice();
  for (let i = a.length - 1; i > 0; i--) {{
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }}
  return a;
}}

function runAutoTriggers() {{
  const now = Date.now();
  const validMatches = RAW_MATCHES.filter(m => m.start_ts > now);
  const triggers = M2.time_triggers || [];
  const markets = M1.markets || [];
  const foldSeq = M2.fold_sequence || [5, 4, 3, 2, 5, 4, 3];
  let updated = false;

  triggers.forEach(tr => {{
    const targetMs = tr.hours * 3600 * 1000;
    const tolMs = (tr.tolerance_minutes || 15) * 60 * 1000;
    const eligible = validMatches.filter(m => Math.abs((m.start_ts - now) - targetMs) <= tolMs);

    if (eligible.length >= tr.min_matches) {{
      const matchIdsKey = eligible.map(x => x.id).sort().join("|");
      const batchKey = `${{tr.id}}_${{matchIdsKey}}`;
      const exists = savedBatches.some(b => b.batchKey === batchKey);
      if (!exists) {{
        const totalCards = Math.min(7, Math.max(5, [5, 6, 7][Math.floor(Math.random() * 3)]));
        const cards = [];
        for (let c = 0; c < totalCards; c++) {{
          const desiredFold = foldSeq[c % foldSeq.length];
          const foldSize = Math.min(desiredFold, eligible.length);
          const pickedMatches = shuffle(eligible).slice(0, foldSize);
          const items = pickedMatches.map(pm => {{
            const teamChoice = Math.random() < 0.5 ? pm.team1 : pm.team2;
            const mkt = markets[Math.floor(Math.random() * markets.length)] || {{category: "1X2", options: ["W1"]}};
            const opt = mkt.options[Math.floor(Math.random() * mkt.options.length)];
            return {{
              matchTitle: `${{pm.team1}} v ${{pm.team2}}`,
              sub: `${{pm.tournament}} • ${{formatBST(pm.start_ts)}}`,
              pick: `${{teamChoice}} • ${{mkt.category}}: ${{opt}}`
            }};
          }});
          const foldLabel = foldSize === 2 ? "Double" : foldSize === 3 ? "Treble" : `${{foldSize}}-fold accumulator`;
          cards.push({{ title: foldLabel, items }});
        }}
        savedBatches.unshift({{
          batchKey,
          triggerId: tr.id,
          triggerLabel: tr.label,
          createdAt: formatBST(now),
          cards
        }});
        updated = true;
      }}
    }}
  }});

  if (updated) {{
    localStorage.setItem("cricket_saved_batches_v2", JSON.stringify(savedBatches));
  }}
}}

function renderTimeTabs() {{
  const container = document.getElementById("timeTabs");
  const triggers = M2.time_triggers || [];
  container.innerHTML = triggers.map(tr => `
    <button class="t-btn ${{activeTriggerId === tr.id ? 'active' : ''}}" onclick="selectTrigger('${{tr.id}}')">${{tr.label}}</button>
  `).join("");
  document.getElementById("savedBatchBtn").textContent = `সেভড ব্যাচ (${{savedBatches.length}})`;
}}

function selectTrigger(id) {{
  activeTriggerId = id;
  renderTimeTabs();
  renderCurrentSlips();
}}

function renderCurrentSlips() {{
  const container = document.getElementById("slipContainer");
  const tr = (M2.time_triggers || []).find(x => x.id === activeTriggerId) || {{hours: 4, min_matches: 3}};
  const batch = savedBatches.find(b => b.triggerId === activeTriggerId);
  if (!batch) {{
    container.innerHTML = `<div class="empty-msg">ঠিক ${{tr.hours}} ঘণ্টা আগে ট্রিগার হওয়া (সর্বনিম্ন ${{tr.min_matches}}টি ম্যাচ) কোনো ব্যাচ এখনো তৈরি হয়নি।</div>`;
    return;
  }}
  container.innerHTML = `<div class="swipe-track">` + batch.cards.map((card, idx) => `
    <div class="slip-card">
      <div class="slip-head">
        <span>${{card.title}}</span>
        <span class="slip-tag">কার্ড ${{idx + 1}}/${{batch.cards.length}}</span>
      </div>
      ${{card.items.map(it => `
        <div class="slip-item">
          <div class="slip-match">${{it.matchTitle}}</div>
          <div class="slip-sub">${{it.sub}}</div>
          <div class="slip-pick">${{it.pick}}</div>
        </div>
      `).join("")}}
    </div>
  `).join("") + `</div>`;
}}

function toggleSavedDrawer() {{
  const drawer = document.getElementById("savedDrawer");
  drawer.classList.toggle("open");
  if (!drawer.classList.contains("open")) return;
  if (savedBatches.length === 0) {{
    drawer.innerHTML = `<div class="empty-msg">এখনো কোনো সেভড ব্যাচ জমা হয়নি।</div>`;
    return;
  }}
  drawer.innerHTML = savedBatches.map(b => `
    <div class="batch-box">
      <div class="batch-title">
        <span>${{b.triggerLabel}} ব্যাচ (${{b.cards.length}}টি কার্ড)</span>
        <span>${{b.createdAt}}</span>
      </div>
      <div class="swipe-track">
        ${{b.cards.map((card, idx) => `
          <div class="slip-card">
            <div class="slip-head">
              <span>${{card.title}}</span>
              <span class="slip-tag">কার্ড ${{idx + 1}}/${{b.cards.length}}</span>
            </div>
            ${{card.items.map(it => `
              <div class="slip-item">
                <div class="slip-match">${{it.matchTitle}}</div>
                <div class="slip-sub">${{it.sub}}</div>
                <div class="slip-pick">${{it.pick}}</div>
              </div>
            `).join("")}}
          </div>
        `).join("")}}
      </div>
    </div>
  `).join("");
}}

function toggleFav(id) {{
  if (favs.includes(id)) favs = favs.filter(x => x !== id);
  else favs.push(id);
  localStorage.setItem("cricket_favs", JSON.stringify(favs));
  renderMatches();
}}

function toggleFavFilter() {{
  favOnly = !favOnly;
  document.getElementById("favFilterBtn").classList.toggle("active", favOnly);
  renderMatches();
}}

function toggleMarkets(idx) {{
  document.getElementById(`mkt_${{idx}}`).classList.toggle("open");
}}

function switchTeamTab(idx, teamNum) {{
  document.getElementById(`tt1_${{idx}}`).classList.toggle("active", teamNum === 1);
  document.getElementById(`tt2_${{idx}}`).classList.toggle("active", teamNum === 2);
  document.getElementById(`tp1_${{idx}}`).style.display = teamNum === 1 ? "block" : "none";
  document.getElementById(`tp2_${{idx}}`).style.display = teamNum === 2 ? "block" : "none";
}}

function renderMarketsHTML(m, idx, teamNum) {{
  const markets = M1.markets || [];
  return markets.map(mkt => `
    <div class="mkt-group">
      <div class="mkt-title">${{mkt.category}}</div>
      <div class="mkt-opts">
        ${{mkt.options.map(opt => `<button class="mkt-btn" onclick="this.classList.toggle('sel')">${{opt}}</button>`).join("")}}
      </div>
    </div>
  `).join("");
}}

function renderMatches() {{
  const now = Date.now();
  let list = RAW_MATCHES.filter(m => m.start_ts > now);
  document.getElementById("matchCountTitle").textContent = `আগামী 7 দিনের ম্যাচ (${{list.length}})`;
  if (favOnly) list = list.filter(m => favs.includes(m.id));
  const container = document.getElementById("matchList");
  if (list.length === 0) {{
    container.innerHTML = `<div class="empty-msg">কোনো আসন্ন ম্যাচ পাওয়া যায়নি।</div>`;
    return;
  }}
  container.innerHTML = list.map((m, idx) => {{
    const isFav = favs.includes(m.id);
    return `
      <div class="match-card">
        <div class="mc-top">
          <span>${{m.tournament}}</span>
          <span>${{m.source}} <button class="star-btn ${{isFav ? 'fav' : ''}}" onclick="toggleFav('${{m.id}}')">${{isFav ? '★' : '☆'}}</button></span>
        </div>
        <div class="mc-teams">${{m.team1}} v ${{m.team2}}</div>
        <div class="mc-time">${{formatBST(m.start_ts)}} • বাকি: ${{formatCountdown(m.start_ts - now)}}</div>
        <div class="mc-actions">
          <a class="mc-link" href="${{m.url}}" target="_blank">বিস্তারিত দেখুন →</a>
          <button class="opt-toggle" onclick="toggleMarkets(${{idx}})">ম্যাচ অপশন ▼</button>
        </div>
        <div class="markets-panel" id="mkt_${{idx}}">
          <div class="team-tabs">
            <button class="team-tab active" id="tt1_${{idx}}" onclick="switchTeamTab(${{idx}}, 1)">${{m.team1}}</button>
            <button class="team-tab" id="tt2_${{idx}}" onclick="switchTeamTab(${{idx}}, 2)">${{m.team2}}</button>
          </div>
          <div id="tp1_${{idx}}">${{renderMarketsHTML(m, idx, 1)}}</div>
          <div id="tp2_${{idx}}" style="display:none;">${{renderMarketsHTML(m, idx, 2)}}</div>
        </div>
      </div>
    `;
  }}).join("");
}}

runAutoTriggers();
renderTimeTabs();
renderCurrentSlips();
renderMatches();
setInterval(() => {{
  runAutoTriggers();
  renderTimeTabs();
  renderCurrentSlips();
  renderMatches();
}}, 60000);
</script>
</body>
</html>"""


def main():
    filters = load_filters()
    m1 = filters.get("mission_1", {})
    aliases = m1.get("tournament_aliases", {})
    days_ahead = m1.get("days_ahead", 7)

    now_utc = datetime.now(timezone.utc)
    max_utc = now_utc + timedelta(days=days_ahead)

    espn = fetch_espn_matches(aliases, now_utc, max_utc)
    cb = fetch_cricbuzz_matches(aliases, now_utc, max_utc)
    all_matches = deduplicate_and_sort(espn + cb)

    html_output = build_html(all_matches, filters)
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html_output)
    print(f"Generated index.html with {len(all_matches)} matches.")


if __name__ == "__main__":
    main()
