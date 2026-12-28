import re
import json
import time
from datetime import datetime, timedelta, timezone
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9"
}

def load_filters():
    default_filters = {
        "rule_1_upcoming_days": 7,
        "rule_2_sources": {
            "espn_daily_scoreboard": True,
            "cricbuzz_schedule_pages": True,
            "cricbuzz_upcoming_list": True
        },
        "rule_3_auto_remove_started": True,
        "rule_4_remove_duplicates": True,
        "rule_5_sort_by_start_time": True,
        "rule_6_timezone_offset_hours": 6,
        "rule_6_timezone_label": "BST",
        "rule_7_extra_filters": {
            "exclude_keywords": [],
            "include_only_keywords": []
        },
        "rule_8_series_aliases": {},
        "rule_9_favorites_enabled": True,
        "rule_10_match_markets": {
            "enabled": True,
            "shared_sections": [],
            "team_specific_sections": {"team_1": [], "team_2": []}
        },
        "mission_2_auto_slip": {
            "enabled": True,
            "auto_generate": True,
            "strict_window_no_advance": True,
            "card_count_options": [5, 6, 7],
            "time_windows": [
                {"id": "4h", "label": "4h", "hours": 4, "min_matches": 3, "trigger_exact": True},
                {"id": "6h", "label": "6h", "hours": 6, "min_matches": 5, "trigger_exact": True},
                {"id": "12h", "label": "12h", "hours": 12, "min_matches": 5, "trigger_exact": True},
                {"id": "24h", "label": "24h", "hours": 24, "min_matches": 5, "trigger_exact": True},
                {"id": "7d", "label": "7d", "hours": 168, "min_matches": 5, "trigger_exact": False}
            ]
        }
    }
    try:
        with open("filters.json", "r", encoding="utf-8") as f:
            user_filters = json.load(f)
            default_filters.update(user_filters)
    except Exception:
        pass
    return default_filters

def map_series_alias(series_name, aliases):
    if not series_name:
        return "Cricket"
    s_lower = series_name.strip().lower()
    for raw_key, friendly_val in aliases.items():
        if raw_key.lower() in s_lower:
            return friendly_val
    return series_name.strip()

def extract_teams(title):
    clean = re.sub(r"\(.*?\)", "", title).strip()
    parts = re.split(r"\s+(?:vs|v)\s+", clean, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return "Team 1", "Team 2"

def normalize_match_key(title):
    cleaned = re.sub(r"\(.*?\)", "", title.lower())
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned)
    cleaned = re.sub(r"\b(vs|v|and)\b", "vs", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned

def is_valid_upcoming(start_ts, now_ms, max_ms, rule_3_enabled):
    if not start_ts:
        return False
    if rule_3_enabled and start_ts <= now_ms:
        return False
    if start_ts > max_ms:
        return False
    return True

def passes_keyword_filters(text, extra_filters):
    lower_text = text.lower()
    excludes = [k.lower().strip() for k in extra_filters.get("exclude_keywords", []) if k.strip()]
    includes = [k.lower().strip() for k in extra_filters.get("include_only_keywords", []) if k.strip()]
    for kw in excludes:
        if kw in lower_text:
            return False
    if includes and not any(kw in lower_text for kw in includes):
        return False
    return True

def add_match_if_valid(matches, seen_keys, item, now_ms, max_ms, cfg):
    start_ts = item.get("startTs")
    if not is_valid_upcoming(start_ts, now_ms, max_ms, cfg.get("rule_3_auto_remove_started", True)):
        return

    title = item.get("title", "").strip()
    if not title:
        return

    raw_series = item.get("series", "").strip()
    friendly_series = map_series_alias(raw_series, cfg.get("rule_8_series_aliases", {}))
    item["series"] = friendly_series

    if not passes_keyword_filters(f"{title} {raw_series} {friendly_series}", cfg.get("rule_7_extra_filters", {})):
        return

    day_bucket = int(start_ts // (12 * 3600 * 1000))
    norm_key = f"{normalize_match_key(title)}_{day_bucket}"

    if cfg.get("rule_4_remove_duplicates", True):
        if norm_key in seen_keys:
            return
        seen_keys.add(norm_key)

    t1, t2 = extract_teams(title)
    item["id"] = norm_key
    item["team1"] = t1
    item["team2"] = t2
    matches.append(item)

def fetch_espn_7_days(matches, seen_keys, now_ms, max_ms, cfg):
    days = int(cfg.get("rule_1_upcoming_days", 7))
    base_utc = datetime.now(timezone.utc)

    header_url = "https://site.api.espn.com/apis/personalized/v2/scoreboard/header?sport=cricket&region=in&tz=Asia/Dhaka"
    try:
        res = requests.get(header_url, headers=HEADERS, timeout=15)
        if res.status_code == 200:
            data = res.json()
            for sport_item in data.get("sports", []):
                for league_block in sport_item.get("leagues", []):
                    league_name = league_block.get("name", "ESPN Cricket")
                    for ev in league_block.get("events", []):
                        process_espn_event(ev, league_name, matches, seen_keys, now_ms, max_ms, cfg)
    except Exception as e:
        print("ESPN Header API error:", e)

    for offset in range(days + 1):
        target_date = (base_utc + timedelta(days=offset)).strftime("%Y%m%d")
        url = f"https://site.web.api.espn.com/apis/site/v2/sports/cricket/scorepanel?dates={target_date}"
        try:
            res = requests.get(url, headers=HEADERS, timeout=15)
            if res.status_code != 200:
                continue
            data = res.json()
            for score_block in data.get("scores", []):
                leagues = score_block.get("leagues", [])
                league_name = leagues[0].get("name", "ESPN Cricket") if leagues and isinstance(leagues[0], dict) else "ESPN Cricket"
                for ev in score_block.get("events", []):
                    process_espn_event(ev, league_name, matches, seen_keys, now_ms, max_ms, cfg)
        except Exception as e:
            print(f"ESPN scorepanel {target_date} error:", e)

def process_espn_event(ev, default_series, matches, seen_keys, now_ms, max_ms, cfg):
    if not isinstance(ev, dict):
        return
    status_val = ev.get("status", "")
    state = ""
    completed = False
    if isinstance(status_val, dict):
        type_obj = status_val.get("type", {})
        if isinstance(type_obj, dict):
            state = str(type_obj.get("state", "")).lower()
            completed = bool(type_obj.get("completed", False))
    elif isinstance(status_val, str):
        state = status_val.lower()

    if completed or state in ("in", "post", "live", "final"):
        return

    date_str = ev.get("date", "")
    start_ts = None
    if date_str:
        try:
            dt = datetime.fromisoformat(str(date_str).replace("Z", "+00:00"))
            start_ts = int(dt.timestamp() * 1000)
        except Exception:
            pass

    title = str(ev.get("name") or ev.get("shortName") or "").strip()
    league_obj = ev.get("league", {})
    series = str(league_obj.get("name", default_series)) if isinstance(league_obj, dict) else default_series
    links = ev.get("links", [])
    link = "https://www.espncricinfo.com/live-cricket-match-schedule-fixtures"
    if isinstance(links, list) and links and isinstance(links[0], dict):
        link = links[0].get("href") or link
    elif ev.get("link"):
        link = str(ev.get("link"))

    add_match_if_valid(
        matches, seen_keys,
        {"source": "ESPNcricinfo", "series": series, "title": title, "startTs": start_ts, "link": link},
        now_ms, max_ms, cfg
    )

def walk_cricbuzz_json(obj, matches, seen_keys, now_ms, max_ms, cfg, current_series="Cricbuzz"):
    if isinstance(obj, dict):
        if "seriesName" in obj and isinstance(obj["seriesName"], str):
            current_series = obj["seriesName"]
        if "matchInfo" in obj and isinstance(obj["matchInfo"], dict):
            mi = obj["matchInfo"]
            t1 = mi.get("team1", {}) if isinstance(mi.get("team1"), dict) else {}
            t2 = mi.get("team2", {}) if isinstance(mi.get("team2"), dict) else {}
            n1 = t1.get("teamName") or t1.get("teamSName") or ""
            n2 = t2.get("teamName") or t2.get("teamSName") or ""
            if n1 and n2:
                state = str(mi.get("state", "")).lower()
                if state not in ("in progress", "complete", "stumps", "innings break", "rain", "abandon"):
                    raw_start = mi.get("startDate")
                    start_ts = None
                    if raw_start:
                        try:
                            val = int(str(raw_start))
                            start_ts = val if val > 10**11 else val * 1000
                        except Exception:
                            pass
                    match_id = mi.get("matchId", "")
                    s_name = mi.get("seriesName") or current_series
                    m_desc = mi.get("matchDesc", "")
                    title = f"{n1} vs {n2}" + (f" ({m_desc})" if m_desc else "")
                    link = f"https://www.cricbuzz.com/live-cricket-scores/{match_id}" if match_id else "https://www.cricbuzz.com/cricket-schedule/upcoming-series/all"
                    add_match_if_valid(
                        matches, seen_keys,
                        {"source": "Cricbuzz", "series": s_name, "title": title, "startTs": start_ts, "link": link},
                        now_ms, max_ms, cfg
                    )
        for v in obj.values():
            walk_cricbuzz_json(v, matches, seen_keys, now_ms, max_ms, cfg, current_series)
    elif isinstance(obj, list):
        for item in obj:
            walk_cricbuzz_json(item, matches, seen_keys, now_ms, max_ms, cfg, current_series)

def parse_cricbuzz_html_fallback(soup, matches, seen_keys, now_ms, max_ms, cfg):
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "/live-cricket-scores/" not in href:
            continue
        title = a.get_text(" ", strip=True)
        if not title or " vs " not in title.lower():
            continue
        parent = a.find_parent(["div", "li"])
        start_ts = None
        if parent:
            parent_html = str(parent)
            ts_matches = re.findall(r"\b(17\d{11}|18\d{11})\b", parent_html)
            for ts_str in ts_matches:
                val = int(ts_str)
                if now_ms < val <= max_ms:
                    start_ts = val
                    break
        if start_ts:
            link = "https://www.cricbuzz.com" + href if href.startswith("/") else href
            add_match_if_valid(
                matches, seen_keys,
                {"source": "Cricbuzz", "series": "Cricbuzz Schedule", "title": title, "startTs": start_ts, "link": link},
                now_ms, max_ms, cfg
            )

def fetch_cricbuzz_pages(urls, matches, seen_keys, now_ms, max_ms, cfg):
    for url in urls:
        try:
            res = requests.get(url, headers=HEADERS, timeout=20)
            if res.status_code != 200:
                continue
            soup = BeautifulSoup(res.text, "html.parser")
            script = soup.find("script", id="__NEXT_DATA__")
            before_count = len(matches)
            if script and script.string:
                data = json.loads(script.string)
                walk_cricbuzz_json(data, matches, seen_keys, now_ms, max_ms, cfg)
            if len(matches) == before_count:
                parse_cricbuzz_html_fallback(soup, matches, seen_keys, now_ms, max_ms, cfg)
        except Exception as e:
            print(f"Cricbuzz error ({url}):", e)

def build_html(matches, cfg):
    tz_offset = cfg.get("rule_6_timezone_offset_hours", 6)
    tz_label = cfg.get("rule_6_timezone_label", "BST")
    local_tz = timezone(timedelta(hours=tz_offset))
    now_str = datetime.now(local_tz).strftime("%d %b, %I:%M %p")
    days = cfg.get("rule_1_upcoming_days", 7)
    fav_enabled = "true" if cfg.get("rule_9_favorites_enabled", True) else "false"
    markets_cfg = cfg.get("rule_10_match_markets", {"enabled": True, "shared_sections": [], "team_specific_sections": {"team_1": [], "team_2": []}})
    mission_2_cfg = cfg.get("mission_2_auto_slip", {
        "enabled": True,
        "auto_generate": True,
        "strict_window_no_advance": True,
        "card_count_options": [5, 6, 7],
        "time_windows": [
            {"id": "4h", "label": "4h", "hours": 4, "min_matches": 3, "trigger_exact": True},
            {"id": "6h", "label": "6h", "hours": 6, "min_matches": 5, "trigger_exact": True},
            {"id": "12h", "label": "12h", "hours": 12, "min_matches": 5, "trigger_exact": True},
            {"id": "24h", "label": "24h", "hours": 24, "min_matches": 5, "trigger_exact": True},
            {"id": "7d", "label": "7d", "hours": 168, "min_matches": 5, "trigger_exact": False}
        ]
    })

    matches_json = json.dumps(matches, ensure_ascii=False)
    markets_json = json.dumps(markets_cfg, ensure_ascii=False)
    mission_2_json = json.dumps(mission_2_cfg, ensure_ascii=False)

    html = f"""<!DOCTYPE html>
<html lang="bn">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="refresh" content="300">
    <title>আগামী {days} দিনের আপকামিং ক্রিকেট ম্যাচ</title>
    <style>
        * {{ box-sizing: border-box; }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            background-color: #ffffff;
            color: #111827;
            margin: 0;
            padding: 14px;
        }}
        .header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-bottom: 1px solid #e5e7eb;
            padding-bottom: 10px;
            margin-bottom: 10px;
            gap: 8px;
        }}
        h1 {{ font-size: 16px; margin: 0; color: #111827; }}
        .header-right {{ display: flex; align-items: center; gap: 8px; }}
        .sync-info {{ font-size: 11px; color: #16a34a; font-weight: 600; white-space: nowrap; }}
        .fav-filter-btn {{
            font-size: 11px;
            font-weight: 700;
            padding: 4px 8px;
            border-radius: 6px;
            border: 1px solid #d1d5db;
            background: #ffffff;
            color: #374151;
            cursor: pointer;
        }}
        .fav-filter-btn.active {{
            background: #fef3c7;
            border-color: #f59e0b;
            color: #b45309;
        }}
        .m2-box {{
            background: #ffffff;
            border: 1px solid #111827;
            border-radius: 10px;
            padding: 12px;
            margin-bottom: 14px;
        }}
        .m2-top {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 8px;
            gap: 6px;
        }}
        .m2-title {{
            font-size: 13px;
            font-weight: 800;
            color: #111827;
        }}
        .m2-badge {{
            font-size: 10px;
            font-weight: 700;
            background: #f3f4f6;
            color: #111827;
            padding: 2px 7px;
            border-radius: 4px;
        }}
        .m2-windows {{
            display: grid;
            grid-template-columns: repeat(5, 1fr);
            gap: 5px;
            margin-bottom: 10px;
        }}
        .win-btn {{
            padding: 6px 4px;
            font-size: 12px;
            font-weight: 700;
            border: 1px solid #d1d5db;
            border-radius: 6px;
            background: #f9fafb;
            color: #374151;
            cursor: pointer;
            text-align: center;
        }}
        .win-btn.active {{
            background: #111827;
            color: #ffffff;
            border-color: #111827;
        }}
        .swipe-track {{
            display: flex;
            overflow-x: auto;
            scroll-snap-type: x mandatory;
            gap: 10px;
            padding-bottom: 6px;
            scrollbar-width: thin;
        }}
        .slip-card {{
            flex: 0 0 92%;
            scroll-snap-align: start;
            background: #ffffff;
            border: 1px solid #d1d5db;
            border-radius: 8px;
            padding: 10px;
        }}
        .slip-head {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-bottom: 1px solid #e5e7eb;
            padding-bottom: 6px;
            margin-bottom: 8px;
        }}
        .slip-fold {{
            font-size: 12px;
            font-weight: 800;
            color: #111827;
        }}
        .slip-idx {{
            font-size: 11px;
            font-weight: 700;
            color: #0369a1;
            background: #e0f2fe;
            padding: 2px 6px;
            border-radius: 4px;
        }}
        .slip-leg {{
            padding: 6px 0;
            border-bottom: 1px dashed #e5e7eb;
        }}
        .slip-leg:last-child {{ border-bottom: none; padding-bottom: 0; }}
        .leg-match {{
            font-size: 12px;
            font-weight: 700;
            color: #111827;
        }}
        .leg-meta {{
            font-size: 10px;
            color: #6b7280;
            margin: 2px 0;
        }}
        .leg-pick {{
            display: inline-block;
            font-size: 11px;
            font-weight: 700;
            background: #111827;
            color: #ffffff;
            padding: 2px 7px;
            border-radius: 4px;
            margin-top: 2px;
        }}
        .m2-skip-msg {{
            text-align: center;
            font-size: 12px;
            font-weight: 600;
            color: #b91c1c;
            background: #fef2f2;
            border: 1px solid #fecaca;
            border-radius: 6px;
            padding: 10px;
        }}
        .card {{
            background-color: #ffffff;
            border: 1px solid #e5e7eb;
            border-radius: 8px;
            padding: 12px;
            margin-bottom: 10px;
        }}
        .top-row {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 8px;
            margin-bottom: 4px;
        }}
        .series {{ font-size: 11px; font-weight: 600; color: #0369a1; }}
        .top-actions {{ display: flex; align-items: center; gap: 6px; }}
        .source {{
            font-size: 10px;
            color: #6b7280;
            background: #f3f4f6;
            padding: 2px 6px;
            border-radius: 4px;
            white-space: nowrap;
        }}
        .star-btn {{
            background: none;
            border: none;
            font-size: 18px;
            line-height: 1;
            cursor: pointer;
            padding: 0 2px;
            color: #9ca3af;
        }}
        .star-btn.starred {{ color: #f59e0b; }}
        .title {{
            font-size: 15px;
            font-weight: 700;
            color: #111827;
            margin: 4px 0 6px 0;
        }}
        .time {{
            font-size: 12px;
            color: #b45309;
            font-weight: 600;
            margin-bottom: 8px;
        }}
        .card-footer {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 8px;
        }}
        .link {{
            font-size: 12px;
            color: #2563eb;
            text-decoration: none;
            font-weight: 600;
        }}
        .market-toggle-btn {{
            font-size: 11px;
            font-weight: 700;
            padding: 5px 10px;
            border-radius: 6px;
            border: 1px solid #d1d5db;
            background: #f9fafb;
            color: #111827;
            cursor: pointer;
        }}
        .market-panel {{
            display: none;
            margin-top: 10px;
            padding-top: 10px;
            border-top: 2px solid #111827;
        }}
        .market-panel.open {{ display: block; }}
        .team-tabs {{
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 6px;
            margin-bottom: 10px;
        }}
        .team-tab {{
            padding: 7px 8px;
            font-size: 12px;
            font-weight: 700;
            border: 1px solid #d1d5db;
            border-radius: 6px;
            background: #f3f4f6;
            color: #374151;
            cursor: pointer;
            text-align: center;
        }}
        .team-tab.active {{
            background: #111827;
            color: #ffffff;
            border-color: #111827;
        }}
        .mkt-sec {{
            border-bottom: 2px solid #1f2937;
            padding-bottom: 10px;
            margin-bottom: 10px;
        }}
        .mkt-sec:last-child {{ border-bottom: none; margin-bottom: 0; padding-bottom: 0; }}
        .mkt-title {{
            font-size: 13px;
            font-weight: 700;
            color: #111827;
            margin-bottom: 7px;
        }}
        .mkt-grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }}
        .mkt-grid-3 {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 6px; }}
        .mkt-pill {{
            background: #f3f4f6;
            border: 1px solid #e5e7eb;
            border-radius: 6px;
            padding: 7px 6px;
            font-size: 11px;
            font-weight: 600;
            color: #111827;
            text-align: center;
            cursor: pointer;
            user-select: none;
        }}
        .mkt-pill.selected {{
            background: #111827;
            color: #ffffff;
            border-color: #111827;
        }}
        .empty {{ text-align: center; color: #6b7280; font-size: 14px; margin-top: 40px; }}
    </style>
</head>
<body>
    <div class="header">
        <h1>আগামী {days} দিনের ম্যাচ (<span id="count">0</span>)</h1>
        <div class="header-right">
            {"<button id='favFilterBtn' class='fav-filter-btn' onclick='toggleFavFilter()'>★ ফেভারিট</button>" if cfg.get("rule_9_favorites_enabled", True) else ""}
            <span class="sync-info">● {now_str} {tz_label}</span>
        </div>
    </div>

    <div id="mission2Container"></div>
    <div id="list"></div>

    <script>
        const ALL_MATCHES = {matches_json};
        const MARKETS_CFG = {markets_json};
        const M2_CFG = {mission_2_json};
        const TZ_OFFSET_MS = {tz_offset} * 3600 * 1000;
        const TZ_LABEL = "{tz_label}";
        const AUTO_REMOVE = {"true" if cfg.get("rule_3_auto_remove_started", True) else "false"};
        const FAV_ENABLED = {fav_enabled};

        let favorites = new Set(JSON.parse(localStorage.getItem("cric_favs") || "[]"));
        let onlyFavs = false;
        let openPanels = new Set();
        let activeTeamTab = {{}};
        let selectedPills = JSON.parse(localStorage.getItem("cric_picks") || "{{}}");

        let activeWindowId = null;
        let generatedSlips = [];
        let lastTriggerBucket = "";

        function saveFavs() {{
            localStorage.setItem("cric_favs", JSON.stringify([...favorites]));
        }}

        function savePicks() {{
            localStorage.setItem("cric_picks", JSON.stringify(selectedPills));
        }}

        function toggleFav(id) {{
            if (favorites.has(id)) favorites.delete(id);
            else favorites.add(id);
            saveFavs();
            render();
        }}

        function toggleFavFilter() {{
            onlyFavs = !onlyFavs;
            const btn = document.getElementById("favFilterBtn");
            if (btn) btn.classList.toggle("active", onlyFavs);
            render();
        }}

        function togglePanel(id) {{
            if (openPanels.has(id)) openPanels.delete(id);
            else openPanels.add(id);
            render();
        }}

        function setTeamTab(id, teamKey) {{
            activeTeamTab[id] = teamKey;
            render();
        }}

        function togglePill(pickKey) {{
            if (selectedPills[pickKey]) delete selectedPills[pickKey];
            else selectedPills[pickKey] = true;
            savePicks();
            render();
        }}

        function shuffleArray(arr) {{
            const a = arr.slice();
            for (let i = a.length - 1; i > 0; i--) {{
                const j = Math.floor(Math.random() * (i + 1));
                [a[i], a[j]] = [a[j], a[i]];
            }}
            return a;
        }}

        function getRandomPickForMatch(match) {{
            const teamKey = Math.random() < 0.5 ? "team_1" : "team_2";
            const teamName = teamKey === "team_1" ? match.team1 : match.team2;
            const shared = MARKETS_CFG.shared_sections || [];
            const specific = (MARKETS_CFG.team_specific_sections && MARKETS_CFG.team_specific_sections[teamKey]) || [];
            const pool = [...shared, ...specific];
            if (pool.length === 0) return `${{teamName}} • 1X2: W1`;
            const sec = pool[Math.floor(Math.random() * pool.length)];
            const opt = sec.options[Math.floor(Math.random() * sec.options.length)];
            return `${{teamName}} • ${{sec.name}}: ${{opt}}`;
        }}

        function getFoldLabel(n) {{
            if (n === 1) return "Single";
            if (n === 2) return "Double";
            if (n === 3) return "Treble";
            return `${{n}}-fold accumulator`;
        }}

        function selectWindow(winId) {{
            activeWindowId = winId;
            autoBuildSlips(true);
            renderMission2();
        }}

        function detectAutoWindow(now) {{
            const windows = M2_CFG.time_windows || [];
            for (const w of windows) {{
                const maxDiff = w.hours * 3600 * 1000;
                const count = ALL_MATCHES.filter(m => m.startTs > now && (m.startTs - now) <= maxDiff).length;
                if (count >= w.min_matches) return w.id;
            }}
            return windows.length ? windows[windows.length - 1].id : "7d";
        }}

        function autoBuildSlips(forceRebuild) {{
            if (!M2_CFG.enabled) return;
            const now = Date.now();
            if (!activeWindowId) {{
                activeWindowId = detectAutoWindow(now);
            }}
            const winObj = (M2_CFG.time_windows || []).find(w => w.id === activeWindowId);
            if (!winObj) return;

            const bucket = `${{activeWindowId}}_${{Math.floor(now / 60000)}}`;
            if (!forceRebuild && bucket === lastTriggerBucket && generatedSlips.length > 0) return;
            lastTriggerBucket = bucket;

            const maxDiff = winObj.hours * 3600 * 1000;
            const eligible = ALL_MATCHES.filter(m => m.startTs > now && (m.startTs - now) <= maxDiff);

            if (eligible.length < winObj.min_matches) {{
                generatedSlips = [];
                return;
            }}

            const cardOpts = M2_CFG.card_count_options || [5, 6, 7];
            const numCards = cardOpts[Math.floor(Math.random() * cardOpts.length)];
            const maxFold = Math.min(5, eligible.length);
            const minFold = Math.min(2, maxFold);

            const slips = [];
            for (let c = 0; c < numCards; c++) {{
                const foldSize = Math.floor(Math.random() * (maxFold - minFold + 1)) + minFold;
                const pickedMatches = shuffleArray(eligible).slice(0, foldSize);
                const legs = pickedMatches.map(m => ({{
                    match: m,
                    pickText: getRandomPickForMatch(m)
                }}));
                slips.push({{
                    foldLabel: getFoldLabel(foldSize),
                    legs: legs
                }});
            }}
            generatedSlips = slips;
        }}

        function formatBST(ts) {{
            const d = new Date(ts + TZ_OFFSET_MS);
            const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
            const day = String(d.getUTCDate()).padStart(2, "0");
            const mon = months[d.getUTCMonth()];
            let hrs = d.getUTCHours();
            const mins = String(d.getUTCMinutes()).padStart(2, "0");
            const ampm = hrs >= 12 ? "PM" : "AM";
            hrs = hrs % 12;
            hrs = hrs ? hrs : 12;
            return `${{day}} ${{mon}}, ${{String(hrs).padStart(2, "0")}}:${{mins}} ${{ampm}} ${{TZ_LABEL}}`;
        }}

        function formatCountdown(diffMs) {{
            const totalMin = Math.floor(diffMs / 60000);
            if (totalMin < 60) {{
                const secs = Math.floor((diffMs % 60000) / 1000);
                return `শুরু হতে বাকি: ${{totalMin}} মিনিট ${{secs}} সেকেন্ড`;
            }}
            const hrs = Math.floor(totalMin / 60);
            const remMin = totalMin % 60;
            if (hrs < 24) return `শুরু হতে বাকি: ${{hrs}} ঘণ্টা ${{remMin}} মিনিট`;
            const days = Math.floor(hrs / 24);
            const remHrs = hrs % 24;
            return `শুরু হতে বাকি: ${{days}} দিন ${{remHrs}} ঘণ্টা`;
        }}

        function renderMission2() {{
            const container = document.getElementById("mission2Container");
            if (!M2_CFG.enabled) {{
                container.innerHTML = "";
                return;
            }}
            const now = Date.now();
            const windows = M2_CFG.time_windows || [];
            const winObj = windows.find(w => w.id === activeWindowId) || windows[0];
            const maxDiff = winObj ? winObj.hours * 3600 * 1000 : 0;
            const eligibleCount = ALL_MATCHES.filter(m => m.startTs > now && (m.startTs - now) <= maxDiff).length;

            const winButtonsHtml = windows.map(w => {{
                const wMax = w.hours * 3600 * 1000;
                const wCnt = ALL_MATCHES.filter(m => m.startTs > now && (m.startTs - now) <= wMax).length;
                const isAct = w.id === activeWindowId ? "active" : "";
                return `<button class="win-btn ${{isAct}}" onclick="selectWindow('${{w.id}}')">${{w.label}} (${{wCnt}})</button>`;
            }}).join("");

            let bodyHtml = "";
            if (!winObj || eligibleCount < winObj.min_matches || generatedSlips.length === 0) {{
                bodyHtml = `<div class="m2-skip-msg">${{winObj ? winObj.label : ""}} সময়ের ভেতরে মাত্র ${{eligibleCount}}টি ম্যাচ আছে (সর্বনিম্ন ${{winObj ? winObj.min_matches : 3}}টি প্রয়োজন) — তাই কার্ড তৈরি বাদ দেওয়া হয়েছে।</div>`;
            }} else {{
                const cardsHtml = generatedSlips.map((slip, idx) => {{
                    const legsHtml = slip.legs.map(leg => `
                        <div class="slip-leg">
                            <div class="leg-match">${{leg.match.title}}</div>
                            <div class="leg-meta">${{leg.match.series}} • ${{formatBST(leg.match.startTs)}}</div>
                            <div class="leg-pick">${{leg.pickText}}</div>
                        </div>
                    `).join("");
                    return `
                        <div class="slip-card">
                            <div class="slip-head">
                                <span class="slip-fold">${{slip.foldLabel}}</span>
                                <span class="slip-idx">কার্ড ${{idx + 1}} / ${{generatedSlips.length}}</span>
                            </div>
                            ${{legsHtml}}
                        </div>
                    `;
                }}).join("");
                bodyHtml = `<div class="swipe-track">${{cardsHtml}}</div>`;
            }}

            container.innerHTML = `
                <div class="m2-box">
                    <div class="m2-top">
                        <span class="m2-title">অটো স্লিপ কার্ড (${{generatedSlips.length}}টি)</span>
                        <span class="m2-badge">Auto • Random Shuffle</span>
                    </div>
                    <div class="m2-windows">${{winButtonsHtml}}</div>
                    ${{bodyHtml}}
                </div>
            `;
        }}

        function renderSections(matchId, teamKey, sections) {{
            return sections.map(sec => {{
                const gridClass = sec.cols === 3 ? "mkt-grid-3" : "mkt-grid-2";
                const pillsHtml = sec.options.map(opt => {{
                    const pickKey = `${{matchId}}|${{teamKey}}|${{sec.name}}|${{opt}}`;
                    const isSel = selectedPills[pickKey] ? "selected" : "";
                    return `<div class="mkt-pill ${{isSel}}" onclick="togglePill('${{pickKey.replace(/'/g, "\\'")}}')">${{opt}}</div>`;
                }}).join("");
                return `
                    <div class="mkt-sec">
                        <div class="mkt-title">${{sec.name}}</div>
                        <div class="${{gridClass}}">${{pillsHtml}}</div>
                    </div>
                `;
            }}).join("");
        }}

        function render() {{
            const now = Date.now();
            const listEl = document.getElementById("list");
            const countEl = document.getElementById("count");

            const active = ALL_MATCHES.filter(m => {{
                if (!m.startTs) return false;
                if (AUTO_REMOVE && m.startTs <= now) return false;
                if (onlyFavs && !favorites.has(m.id)) return false;
                return true;
            }});

            countEl.innerText = active.length;

            if (active.length === 0) {{
                listEl.innerHTML = '<div class="empty">এই মুহূর্তে কোনো ম্যাচ নেই।</div>';
                return;
            }}

            listEl.innerHTML = active.map(m => {{
                const diff = m.startTs - now;
                const timeStr = formatBST(m.startTs);
                const countdownStr = diff > 0 ? formatCountdown(diff) : "শুরু হচ্ছে...";
                const isStarred = favorites.has(m.id);
                const starHtml = FAV_ENABLED ? `<button class="star-btn ${{isStarred ? "starred" : ""}}" onclick="toggleFav('${{m.id}}')">${{isStarred ? "★" : "☆"}}</button>` : "";

                const isOpen = openPanels.has(m.id);
                const curTab = activeTeamTab[m.id] || "team_1";
                const teamSections = (MARKETS_CFG.team_specific_sections && MARKETS_CFG.team_specific_sections[curTab]) || [];
                const sharedSections = MARKETS_CFG.shared_sections || [];

                const marketBtnHtml = MARKETS_CFG.enabled
                    ? `<button class="market-toggle-btn" onclick="togglePanel('${{m.id}}')">${{isOpen ? "অপশন বন্ধ করুন ▲" : "ম্যাচ অপশন ▼"}}</button>`
                    : "";

                const marketPanelHtml = (MARKETS_CFG.enabled && isOpen) ? `
                    <div class="market-panel open">
                        <div class="team-tabs">
                            <button class="team-tab ${{curTab === "team_1" ? "active" : ""}}" onclick="setTeamTab('${{m.id}}', 'team_1')">Team 1: ${{m.team1}}</button>
                            <button class="team-tab ${{curTab === "team_2" ? "active" : ""}}" onclick="setTeamTab('${{m.id}}', 'team_2')">Team 2: ${{m.team2}}</button>
                        </div>
                        ${{renderSections(m.id, curTab, sharedSections)}}
                        ${{renderSections(m.id, curTab, teamSections)}}
                    </div>
                ` : "";

                return `
                    <div class="card">
                        <div class="top-row">
                            <span class="series">${{m.series}}</span>
                            <div class="top-actions">
                                <span class="source">${{m.source}}</span>
                                ${{starHtml}}
                            </div>
                        </div>
                        <div class="title">${{m.title}}</div>
                        <div class="time">${{timeStr}} • ${{countdownStr}}</div>
                        <div class="card-footer">
                            <a class="link" href="${{m.link}}" target="_blank">বিস্তারিত দেখুন →</a>
                            ${{marketBtnHtml}}
                        </div>
                        ${{marketPanelHtml}}
                    </div>
                `;
            }}).join("");
        }}

        autoBuildSlips(true);
        renderMission2();
        render();

        setInterval(() => {{
            autoBuildSlips(false);
            if (openPanels.size === 0) render();
        }}, 1000);
    </script>
</body>
</html>
"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html)

def main():
    cfg = load_filters()
    now_ms = int(time.time() * 1000)
    days = int(cfg.get("rule_1_upcoming_days", 7))
    max_ms = now_ms + (days * 24 * 3600 * 1000)

    matches = []
    seen_keys = set()
    sources = cfg.get("rule_2_sources", {})

    if sources.get("espn_daily_scoreboard", True):
        fetch_espn_7_days(matches, seen_keys, now_ms, max_ms, cfg)

    cb_urls = []
    if sources.get("cricbuzz_schedule_pages", True):
        cb_urls.extend([
            "https://www.cricbuzz.com/cricket-schedule/upcoming-series/all",
            "https://www.cricbuzz.com/cricket-schedule/upcoming-series/international",
            "https://www.cricbuzz.com/cricket-schedule/upcoming-series/domestic",
            "https://www.cricbuzz.com/cricket-schedule/upcoming-series/league",
            "https://www.cricbuzz.com/cricket-schedule/upcoming-series/women"
        ])
    if sources.get("cricbuzz_upcoming_list", True):
        cb_urls.append("https://www.cricbuzz.com/cricket-match/live-scores/upcoming-matches")

    if cb_urls:
        fetch_cricbuzz_pages(cb_urls, matches, seen_keys, now_ms, max_ms, cfg)

    if cfg.get("rule_5_sort_by_start_time", True):
        matches.sort(key=lambda x: x.get("startTs") or float("inf"))

    build_html(matches, cfg)
    print(f"Total verified upcoming matches saved: {len(matches)}")

if __name__ == "__main__":
    main()
