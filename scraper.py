import json
import os
import random
from datetime import datetime, timezone, timedelta

BST = timezone(timedelta(hours=6))

def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default
    return default

def generate_html():
    filters = load_json("filters.json", {})
    saved_batches = load_json("saved_batches.json", [])
    now_str = datetime.now(BST).strftime("%d %b, %I:%M %p BST")

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Upcoming 7 Days Matches</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f4f6f9; margin: 0; padding: 12px; color: #1a202c; }}
  .header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; flex-wrap: wrap; gap: 8px; }}
  .title {{ font-size: 16px; font-weight: 700; }}
  .controls {{ display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }}
  .btn {{ padding: 6px 10px; border-radius: 6px; border: 1px solid #cbd5e1; background: #fff; font-size: 12px; font-weight: 600; cursor: pointer; }}
  .btn.active {{ background: #2563eb; color: #fff; border-color: #2563eb; }}
  .btn.fav-active {{ background: #f59e0b; color: #fff; border-color: #f59e0b; }}
  .badge-time {{ font-size: 11px; color: #16a34a; background: #dcfce7; padding: 4px 8px; border-radius: 12px; font-weight: 600; }}
  .toolbar {{ display: flex; justify-content: space-between; align-items: center; background: #fff; padding: 8px 10px; border-radius: 8px; margin-bottom: 10px; box-shadow: 0 1px 2px rgba(0,0,0,0.05); flex-wrap: wrap; gap: 6px; }}
  .select-team {{ width: 100%; padding: 8px; border-radius: 6px; border: 1px solid #cbd5e1; font-size: 13px; margin-bottom: 10px; background: #fff; }}
  .team-card {{ background: #fff; border-radius: 8px; padding: 12px; margin-bottom: 12px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); border: 1px solid #e2e8f0; }}
  .team-card-header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #e2e8f0; padding-bottom: 8px; margin-bottom: 10px; }}
  .team-name {{ font-size: 15px; font-weight: 700; color: #1d4ed8; }}
  .total-badge {{ font-size: 12px; font-weight: 600; color: #2563eb; background: #eff6ff; padding: 3px 8px; border-radius: 12px; }}
  .hour-block {{ margin-bottom: 12px; padding-bottom: 10px; border-bottom: 1px dashed #cbd5e1; }}
  .hour-block:last-child {{ border-bottom: none; margin-bottom: 0; padding-bottom: 0; }}
  .hour-header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }}
  .hour-tag {{ background: #fef3c7; color: #b45309; font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 4px; }}
  .match-info {{ margin-bottom: 8px; }}
  .match-title {{ font-size: 13px; font-weight: 700; color: #0f172a; }}
  .match-sub {{ font-size: 11px; color: #64748b; }}
  .split-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; border-top: 1px solid #f1f5f9; padding-top: 8px; }}
  .split-col {{ display: flex; flex-direction: column; gap: 6px; }}
  .split-col.left {{ border-right: 1px solid #e2e8f0; padding-right: 8px; }}
  .split-col.right {{ padding-left: 2px; }}
  .col-label {{ font-size: 11px; font-weight: 700; color: #475569; margin-bottom: 2px; text-transform: uppercase; }}
  .pick-pill {{ background: #1e293b; color: #fff; font-size: 12px; font-weight: 600; padding: 6px 8px; border-radius: 5px; line-height: 1.35; word-break: break-word; }}
  .pick-count {{ color: #fbbf24; font-weight: 700; margin-left: 4px; }}
  .empty-msg {{ text-align: center; padding: 20px; color: #64748b; font-size: 13px; background: #fff; border-radius: 8px; }}
</style>
</head>
<body>

<div class="header">
  <div class="title">Upcoming 7 Days Matches</div>
  <div class="controls">
    <button id="favToggleBtn" class="btn" onclick="toggleFavFilter()">★ Favorites</button>
    <span class="badge-time">● {now_str}</span>
  </div>
</div>

<div class="toolbar">
  <div style="display:flex; gap:4px;">
    <button class="btn" onclick="setTab('4h', this)">4 Hours</button>
    <button class="btn" onclick="setTab('6h', this)">6 Hours</button>
    <button class="btn" onclick="setTab('12h', this)">12 Hours</button>
    <button class="btn" onclick="setTab('24h', this)">24 Hours</button>
  </div>
  <div style="display:flex; gap:4px;">
    <button class="btn" onclick="setTab('saved', this)">Saved Batches</button>
    <button id="teamCardsBtn" class="btn active" onclick="setTab('teams', this)">Team Cards</button>
  </div>
</div>

<select id="teamDropdown" class="select-team" onchange="renderView()">
  <option value="ALL">All Teams</option>
</select>

<div id="contentArea"></div>

<script>
const savedBatches = {json.dumps(saved_batches, ensure_ascii=False)};
let favOnly = false;
let currentTab = 'teams';

function getFavorites() {{
  try {{
    return JSON.parse(localStorage.getItem('favorite_matches') || '[]');
  }} catch (e) {{
    return [];
  }}
}}

function toggleFavFilter() {{
  favOnly = !favOnly;
  const btn = document.getElementById('favToggleBtn');
  btn.classList.toggle('fav-active', favOnly);
  renderView();
}}

function setTab(tab, el) {{
  currentTab = tab;
  document.querySelectorAll('.toolbar .btn').forEach(b => b.classList.remove('active'));
  if (el) el.classList.add('active');
  renderView();
}}

function classifySide(pickText, team1, team2) {{
  const t = pickText.toLowerCase();
  const t1 = (team1 || '').toLowerCase();
  const t2 = (team2 || '').toLowerCase();

  if (t1 && t.includes(t1) && !t.includes(t2)) return 1;
  if (t2 && t.includes(t2) && !t.includes(t1)) return 2;

  if (/\b(team\s*1|w1|total\s*1|total\s*runs\s*1|1st\s*team)\b/i.test(pickText) || /\/team\s*1\b/i.test(pickText)) {{
    return 1;
  }}
  if (/\b(team\s*2|w2|total\s*2|total\s*runs\s*2|2nd\s*team)\b/i.test(pickText) || /\/team\s*2\b/i.test(pickText)) {{
    return 2;
  }}
  return 2;
}}

function getMergedByTeam() {{
  const favs = getFavorites();
  const teamMap = {{}};
  const hourOrder = ['4 Hours', '6 Hours', '12 Hours', '24 Hours'];

  savedBatches.forEach(batch => {{
    const hourLabel = batch.label || batch.window || '12 Hours';
    const cards = batch.cards || batch.slips || [];
    cards.forEach(card => {{
      const legs = card.legs || card.selections || [card];
      legs.forEach(leg => {{
        const matchName = leg.match || leg.event || '';
        if (!matchName) return;
        if (favOnly && favs.length > 0 && !favs.includes(matchName)) return;

        const parts = matchName.split(/\s+v\s+|\s+vs\s+/i);
        const team1 = (parts[0] || '').trim();
        const team2 = (parts[1] || '').trim();
        const pickText = leg.pick || leg.selection || leg.market || '';
        const subText = leg.tournament || leg.meta || '';
        if (!pickText) return;

        [team1, team2].filter(Boolean).forEach(team => {{
          if (!teamMap[team]) {{
            teamMap[team] = {{ team, hours: {{}} }};
          }}
          if (!teamMap[team].hours[hourLabel]) {{
            teamMap[team].hours[hourLabel] = {{
              matchName,
              subText,
              team1,
              team2,
              leftCounts: {{}},
              rightCounts: {{}}
            }};
          }}
          const hObj = teamMap[team].hours[hourLabel];
          const side = classifySide(pickText, team1, team2);
          if (side === 1) {{
            hObj.leftCounts[pickText] = (hObj.leftCounts[pickText] || 0) + 1;
          }} else {{
            hObj.rightCounts[pickText] = (hObj.rightCounts[pickText] || 0) + 1;
          }}
        }});
      }});
    }});
  }});

  return Object.values(teamMap).sort((a, b) => a.team.localeCompare(b.team)).map(tObj => {{
    const sortedHours = [];
    hourOrder.forEach(h => {{
      if (tObj.hours[h]) sortedHours.push({{ label: h, ...tObj.hours[h] }});
    }});
    Object.keys(tObj.hours).forEach(h => {{
      if (!hourOrder.includes(h)) sortedHours.push({{ label: h, ...tObj.hours[h] }});
    }});
    return {{ team: tObj.team, hours: sortedHours }};
  }});
}}

function renderView() {{
  const container = document.getElementById('contentArea');
  const dropdown = document.getElementById('teamDropdown');
  const teamsData = getMergedByTeam();

  const prevVal = dropdown.value;
  dropdown.innerHTML = `<option value="ALL">All Teams (${{teamsData.length}})</option>` +
    teamsData.map(t => `<option value="${{t.team}}">${{t.team}}</option>`).join('');
  if ([...dropdown.options].some(o => o.value === prevVal)) {{
    dropdown.value = prevVal;
  }}

  const selectedTeam = dropdown.value;
  const filtered = selectedTeam === 'ALL' ? teamsData : teamsData.filter(t => t.team === selectedTeam);

  if (!filtered.length) {{
    container.innerHTML = '<div class="empty-msg">No matching team cards found.</div>';
    return;
  }}

  container.innerHTML = filtered.map(tObj => {{
    let totalUnique = 0;
    const hoursHtml = tObj.hours.map(h => {{
      const leftEntries = Object.entries(h.leftCounts);
      const rightEntries = Object.entries(h.rightCounts);
      const count = leftEntries.length + rightEntries.length;
      totalUnique += count;

      const leftHtml = leftEntries.map(([txt, c]) =>
        `<div class="pick-pill">${{txt}}${{c > 1 ? `<span class="pick-count">(${{c}}x)</span>` : ''}}</div>`
      ).join('');

      const rightHtml = rightEntries.map(([txt, c]) =>
        `<div class="pick-pill">${{txt}}${{c > 1 ? `<span class="pick-count">(${{c}}x)</span>` : ''}}</div>`
      ).join('');

      return `
        <div class="hour-block">
          <div class="hour-header">
            <span class="hour-tag">${{h.label}}</span>
            <span class="total-badge">${{count}} Cards</span>
          </div>
          <div class="match-info">
            <div class="match-title">${{h.matchName}}</div>
            <div class="match-sub">${{h.subText}}</div>
          </div>
          <div class="split-grid">
            <div class="split-col left">
              <div class="col-label">1 • ${{h.team1}}</div>
              ${{leftHtml || '<div class="match-sub">—</div>'}}
            </div>
            <div class="split-col right">
              <div class="col-label">2 • ${{h.team2}}</div>
              ${{rightHtml || '<div class="match-sub">—</div>'}}
            </div>
          </div>
        </div>
      `;
    }}).join('');

    return `
      <div class="team-card">
        <div class="team-card-header">
          <span class="team-name">${{tObj.team}}</span>
          <span class="total-badge">Total ${{totalUnique}} Cards</span>
        </div>
        ${{hoursHtml}}
      </div>
    `;
  }}).join('');
}}

renderView();
</script>
</body>
</html>
"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html_content)

if __name__ == "__main__":
    generate_html()
