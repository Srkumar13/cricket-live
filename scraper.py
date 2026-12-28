import json
import re
from datetime import datetime, timezone, timedelta
import urllib.request

BST = timezone(timedelta(hours=6))

def load_filters():
    with open("filters.json", "r", encoding="utf-8") as f:
        return json.load(f)

def simplify_tournament(name):
    mapping = {
        "Big Bash League": "BBL",
        "Bangladesh Premier League": "BPL",
        "Indian Premier League": "IPL",
        "Super Smash": "Super Smash",
        "President's Cup Grade-I": "President's Cup",
        "Vijay Hazare Trophy": "Vijay Hazare Trophy",
        "Jay Trophy Men's Elite Cup": "Jay Trophy",
        "Indian Street Premier League": "ISPL"
    }
    for k, v in mapping.items():
        if k.lower() in name.lower():
            return v
    return name

def fetch_espn_matches(now_bst, days=7):
    matches = []
    for d in range(days):
        dt = now_bst + timedelta(days=d)
        date_str = dt.strftime("%Y%m%d")
        url = f"https://site.api.espn.com/apis/site/v2/sports/cricket/scoreboard?dates={date_str}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                for event in data.get("events", []):
                    start_iso = event.get("date", "")
                    if not start_iso:
                        continue
                    start_dt = datetime.fromisoformat(start_iso.replace("Z", "+00:00")).astimezone(BST)
                    if start_dt <= now_bst:
                        continue
                    comp = event.get("competitions", [{}])[0]
                    competitors = comp.get("competitors", [])
                    if len(competitors) < 2:
                        continue
                    t1 = competitors[0].get("team", {}).get("displayName", "Team 1")
                    t2 = competitors[1].get("team", {}).get("displayName", "Team 2")
                    league = simplify_tournament(event.get("league", {}).get("name", "Cricket"))
                    matches.append({
                        "id": f"espn_{event.get('id')}",
                        "title": f"{t1} v {t2}",
                        "team1": t1,
                        "team2": t2,
                        "tournament": league,
                        "start_ts": int(start_dt.timestamp() * 1000),
                        "start_str": start_dt.strftime("%d %b, %I:%M %p BST"),
                        "source": "ESPNcricinfo",
                        "link": event.get("links", [{}])[0].get("href", "https://www.espncricinfo.com")
                    })
        except Exception:
            continue
    return matches

def deduplicate_and_sort(matches):
    seen = set()
    unique = []
    for m in sorted(matches, key=lambda x: x["start_ts"]):
        key = re.sub(r"[^a-z0-9]", "", m["title"].lower()) + str(m["start_ts"] // 3600000)
        if key not in seen:
            seen.add(key)
            unique.append(m)
    return unique

def build_html(matches, filters):
    now_bst = datetime.now(BST)
    gen_time = now_bst.strftime("%d %b, %I:%M %p BST")
    matches_json = json.dumps(matches, ensure_ascii=False)
    filters_json = json.dumps(filters, ensure_ascii=False)

    html = f"""<!DOCTYPE html>
<html lang="bn">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Cricket Live Schedule & Auto Slips</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  body {{ background: #f8fafc; color: #0f172a; padding: 12px; max-width: 600px; margin: 0 auto; }}
  .header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }}
  .header h1 {{ font-size: 16px; font-weight: 700; }}
  .header-right {{ display: flex; gap: 6px; align-items: center; font-size: 11px; }}
  .fav-btn {{ background: #fff; border: 1px solid #cbd5e1; padding: 4px 8px; border-radius: 6px; cursor: pointer; font-weight: 600; }}
  .fav-btn.active {{ background: #fef08a; border-color: #eab308; }}
  .badge-time {{ background: #dcfce7; color: #166534; padding: 4px 8px; border-radius: 6px; font-weight: 600; }}
  .slip-box {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 12px; margin-bottom: 14px; }}
  .tabs {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 10px; flex-wrap: wrap; }}
  .time-tabs {{ display: flex; gap: 6px; }}
  .tab-btn {{ background: #f1f5f9; border: none; padding: 6px 10px; border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer; }}
  .tab-btn.active {{ background: #0f172a; color: #fff; }}
  .saved-btn {{ background: #e0f2fe; color: #0369a1; border: 1px solid #bae6fd; padding: 6px 10px; border-radius: 6px; font-size: 12px; font-weight: 700; cursor: pointer; }}
  .saved-btn.active {{ background: #0284c7; color: #fff; }}
  .swipe-container {{ display: flex; overflow-x: auto; scroll-snap-type: x mandatory; gap: 12px; -webkit-overflow-scrolling: touch; scrollbar-width: none; }}
  .swipe-container::-webkit-scrollbar {{ display: none; }}
  .fold-card {{ flex: 0 0 92%; scroll-snap-align: start; border: 1px solid #cbd5e1; border-radius: 10px; padding: 10px; background: #fff; }}
  .fold-header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #f1f5f9; padding-bottom: 6px; margin-bottom: 8px; }}
  .fold-title {{ font-size: 13px; font-weight: 700; }}
  .fold-count {{ background: #e0f2fe; color: #0369a1; font-size: 11px; padding: 2px 6px; border-radius: 4px; font-weight: 600; }}
  .pick-item {{ background: #f8fafc; border-radius: 6px; padding: 6px 8px; margin-bottom: 6px; }}
  .pick-match {{ font-size: 12px; font-weight: 700; }}
  .pick-sub {{ font-size: 10px; color: #64748b; margin-bottom: 4px; }}
  .pick-badge {{ display: inline-block; background: #0f172a; color: #fff; font-size: 10px; padding: 3px 6px; border-radius: 4px; font-weight: 600; }}
  .empty-msg {{ text-align: center; color: #64748b; font-size: 12px; padding: 16px 0; }}
  .match-card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px; margin-bottom: 10px; }}
  .m-top {{ display: flex; justify-content: space-between; font-size: 11px; color: #0284c7; font-weight: 600; margin-bottom: 4px; }}
  .star {{ cursor: pointer; font-size: 16px; color: #94a3b8; }}
  .star.fav {{ color: #eab308; }}
  .m-title {{ font-size: 14px; font-weight: 700; margin-bottom: 4px; }}
  .m-time {{ font-size: 12px; color: #d97706; font-weight: 600; margin-bottom: 8px; }}
  .m-actions {{ display: flex; justify-content: space-between; align-items: center; }}
  .m-link {{ font-size: 12px; color: #2563eb; text-decoration: none; font-weight: 600; }}
  .opt-toggle {{ background: #f1f5f9; border: 1px solid #cbd5e1; padding: 4px 10px; border-radius: 6px; font-size: 11px; font-weight: 600; cursor: pointer; }}
  .markets-panel {{ display: none; margin-top: 10px; border-top: 1px solid #e2e8f0; padding-top: 8px; }}
  .team-tabs {{ display: flex; gap: 6px; margin-bottom: 8px; }}
  .t-tab {{ flex: 1; padding: 5px; font-size: 11px; font-weight: 700; border: 1px solid #cbd5e1; background: #f8fafc; border-radius: 6px; cursor: pointer; }}
  .t-tab.active {{ background: #0f172a; color: #fff; }}
  .mkt-group {{ margin-bottom: 8px; }}
  .mkt-name {{ font-size: 11px; font-weight: 700; color: #475569; margin-bottom: 4px; }}
  .mkt-btns {{ display: flex; flex-wrap: wrap; gap: 4px; }}
  .mkt-btn {{ font-size: 10px; padding: 4px 8px; border: 1px solid #cbd5e1; background: #fff; border-radius: 4px; }}
  .batch-header {{ font-size: 11px; font-weight: 700; color: #0369a1; background: #f0f9ff; padding: 6px 8px; border-radius: 6px; margin: 8px 0; }}
</style>
</head>
<body>
<div class="header">
  <h1>আগামী 7 দিনের ম্যাচ (<span id="mCount">{len(matches)}</span>)</h1>
  <div class="header-right">
    <button class="fav-btn" id="favFilterBtn" onclick="toggleFavFilter()">★ ফেভারিট</button>
    <span class="badge-time">● {gen_time}</span>
  </div>
</div>

<div class="slip-box">
  <div class="tabs">
    <div class="time-tabs">
      <button class="tab-btn active" onclick="selectTab(4, this)">4 Hours</button>
      <button class="tab-btn" onclick="selectTab(6, this)">6 Hours</button>
      <button class="tab-btn" onclick="selectTab(12, this)">12 Hours</button>
      <button class="tab-btn" onclick="selectTab(24, this)">24 Hours</button>
    </div>
    <button class="saved-btn" id="savedBtn" onclick="showSavedBatches()">সেভড ব্যাচ (<span id="savedCount">0</span>)</button>
  </div>
  <div id="slipDisplay"></div>
</div>

<div id="matchList"></div>

<script>
const MATCHES = {matches_json};
const FILTERS = {filters_json};
let activeHour = 4;
let showingSaved = false;
let favOnly = false;
let favs = JSON.parse(localStorage.getItem("cricket_favs") || "[]");
let savedBatches = JSON.parse(localStorage.getItem("cricket_exact_batches") || "[]");

function getFoldName(n) {{
  if (n === 5) return "5-fold accumulator";
  if (n === 4) return "4-fold accumulator";
  if (n === 3) return "Treble";
  if (n === 2) return "Double";
  return "Single";
}}

function pickRandomMarket(match) {{
  const mkts = Object.entries(FILTERS.mission_1.markets);
  const [mName, opts] = mkts[Math.floor(Math.random() * mkts.length)];
  const opt = opts[Math.floor(Math.random() * opts.length)];
  const team = Math.random() > 0.5 ? match.team1 : match.team2;
  const label = mName.replace("Team 1/2", team).replace("1/2", team);
  return `${{team}} • ${{label}}: ${{opt}}`;
}}

function checkExactTriggers() {{
  const now = Date.now();
  const winMs = (FILTERS.mission_2.trigger_window_minutes || 15) * 60 * 1000;
  let updated = false;

  FILTERS.mission_2.exact_trigger_hours.forEach(hr => {{
    const targetMs = hr * 3600 * 1000;
    const exactMatches = MATCHES.filter(m => {{
      const diff = m.start_ts - now;
      return diff > 0 && Math.abs(diff - targetMs) <= winMs;
    }});

    const minReq = FILTERS.mission_2.min_matches[String(hr)] || 5;
    if (exactMatches.length >= minReq) {{
      const matchSig = exactMatches.map(m => m.id).sort().join("_");
      const batchId = `${{hr}}h_${{matchSig}}`;
      if (!savedBatches.some(b => b.id === batchId)) {{
        const seqs = FILTERS.mission_2.fold_sequences;
        const chosenSeq = seqs[Math.floor(Math.random() * seqs.length)];
        const cards = [];
        chosenSeq.forEach(foldSize => {{
          if (exactMatches.length >= foldSize) {{
            const shuffled = [...exactMatches].sort(() => Math.random() - 0.5).slice(0, foldSize);
            cards.push({{
              foldName: getFoldName(foldSize),
              picks: shuffled.map(m => ({{
                title: m.title,
                sub: `${{m.tournament}} • ${{m.start_str}}`,
                pick: pickRandomMarket(m)
              }}))
            }});
          }}
        }});
        if (cards.length > 0) {{
          savedBatches.unshift({{
            id: batchId,
            hour: hr,
            createdAt: new Date().toLocaleTimeString("en-US", {{ hour: "2-digit", minute: "2-digit" }}),
            cards: cards
          }});
          updated = true;
        }}
      }}
    }}
  }});

  if (updated) {{
    localStorage.setItem("cricket_exact_batches", JSON.stringify(savedBatches));
  }}
  document.getElementById("savedCount").innerText = savedBatches.length;
}}

function renderCardsHTML(cards) {{
  return `<div class="swipe-container">` + cards.map((c, idx) => `
    <div class="fold-card">
      <div class="fold-header">
        <span class="fold-title">${{c.foldName}}</span>
        <span class="fold-count">কার্ড ${{idx + 1}}/${{cards.length}}</span>
      </div>
      ${{c.picks.map(p => `
        <div class="pick-item">
          <div class="pick-match">${{p.title}}</div>
          <div class="pick-sub">${{p.sub}}</div>
          <span class="pick-badge">${{p.pick}}</span>
        </div>
      `).join("")}}
    </div>
  `).join("") + `</div>`;
}}

function selectTab(hr, btn) {{
  activeHour = hr;
  showingSaved = false;
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
  document.getElementById("savedBtn").classList.remove("active");
  if (btn) btn.classList.add("active");

  const hrBatches = savedBatches.filter(b => b.hour === hr);
  const display = document.getElementById("slipDisplay");
  if (hrBatches.length === 0) {{
    const minReq = FILTERS.mission_2.min_matches[String(hr)];
    display.innerHTML = `<div class="empty-msg">ঠিক ${{hr}} ঘণ্টা আগে ট্রিগার হওয়া (সর্বনিম্ন ${{minReq}}টি ম্যাচ) কোনো ব্যাচ এখনো তৈরি হয়নি।</div>`;
  }} else {{
    display.innerHTML = renderCardsHTML(hrBatches[0].cards);
  }}
}}

function showSavedBatches() {{
  showingSaved = true;
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
  document.getElementById("savedBtn").classList.add("active");
  const display = document.getElementById("slipDisplay");
  if (savedBatches.length === 0) {{
    display.innerHTML = `<div class="empty-msg">এখনো কোনো সেভড ব্যাচ জমা হয়নি।</div>`;
    return;
  }}
  display.innerHTML = savedBatches.map(b => `
    <div class="batch-header">${{b.hour}} Hours ট্রিগার ব্যাচ • সেভ সময়: ${{b.createdAt}}</div>
    ${{renderCardsHTML(b.cards)}}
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
  const el = document.getElementById("mkt_" + idx);
  el.style.display = el.style.display === "block" ? "none" : "block";
}}

function switchTeam(idx, teamIdx, btn) {{
  const card = document.getElementById("mkt_" + idx);
  card.querySelectorAll(".t-tab").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");
  card.querySelector(".team-1-mkts").style.display = teamIdx === 1 ? "block" : "none";
  card.querySelector(".team-2-mkts").style.display = teamIdx === 2 ? "block" : "none";
}}

function renderMarketList(teamName) {{
  return Object.entries(FILTERS.mission_1.markets).map(([mName, opts]) => `
    <div class="mkt-group">
      <div class="mkt-name">${{mName.replace("Team 1/2", teamName).replace("1/2", teamName)}}</div>
      <div class="mkt-btns">${{opts.map(o => `<span class="mkt-btn">${{o}}</span>`).join("")}}</div>
    </div>
  `).join("");
}}

function formatCountdown(ms) {{
  if (ms <= 0) return "শুরু হয়েছে";
  const mins = Math.floor(ms / 60000);
  const hrs = Math.floor(mins / 60);
  const days = Math.floor(hrs / 24);
  if (days > 0) return `${{days}} দিন ${{hrs % 24}} ঘণ্টা`;
  return `${{hrs}}ঘ ${{mins % 60}}মি`;
}}

function renderMatches() {{
  const now = Date.now();
  const list = MATCHES.filter(m => m.start_ts > now && (!favOnly || favs.includes(m.id)));
  document.getElementById("mCount").innerText = list.length;
  document.getElementById("matchList").innerHTML = list.map((m, idx) => `
    <div class="match-card">
      <div class="m-top">
        <span>${{m.tournament}}</span>
        <span>${{m.source}} <span class="star ${{favs.includes(m.id) ? "fav" : ""}}" onclick="toggleFav('${{m.id}}')">★</span></span>
      </div>
      <div class="m-title">${{m.title}}</div>
      <div class="m-time">${{m.start_str}} • বাকি: ${{formatCountdown(m.start_ts - now)}}</div>
      <div class="m-actions">
        <a class="m-link" href="${{m.link}}" target="_blank">বিস্তারিত →</a>
        <button class="opt-toggle" onclick="toggleMarkets(${{idx}})">ম্যাচ অপশন ▼</button>
      </div>
      <div class="markets-panel" id="mkt_${{idx}}">
        <div class="team-tabs">
          <button class="t-tab active" onclick="switchTeam(${{idx}}, 1, this)">${{m.team1}}</button>
          <button class="t-tab" onclick="switchTeam(${{idx}}, 2, this)">${{m.team2}}</button>
        </div>
        <div class="team-1-mkts">${{renderMarketList(m.team1)}}</div>
        <div class="team-2-mkts" style="display:none;">${{renderMarketList(m.team2)}}</div>
      </div>
    </div>
  `).join("");
}}

checkExactTriggers();
selectTab(4, document.querySelector(".tab-btn"));
renderMatches();
setInterval(() => {{
  checkExactTriggers();
  renderMatches();
}}, 60000);
</script>
</body>
</html>"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html)

if __name__ == "__main__":
    filters = load_filters()
    now = datetime.now(BST)
    raw = fetch_espn_matches(now, filters["mission_1"]["upcoming_days"])
    cleaned = deduplicate_and_sort(raw)
    build_html(cleaned, filters)
