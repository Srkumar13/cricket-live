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
        }
    }
    try:
        with open("filters.json", "r", encoding="utf-8") as f:
            user_filters = json.load(f)
            default_filters.update(user_filters)
    except Exception:
        pass
    return default_filters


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

    if includes:
        if not any(kw in lower_text for kw in includes):
            return False

    return True


def add_match_if_valid(matches, seen_keys, item, now_ms, max_ms, cfg):
    start_ts = item.get("startTs")
    if not is_valid_upcoming(start_ts, now_ms, max_ms, cfg.get("rule_3_auto_remove_started", True)):
        return

    title = item.get("title", "").strip()
    series = item.get("series", "").strip()
    if not title:
        return

    if not passes_keyword_filters(f"{title} {series}", cfg.get("rule_7_extra_filters", {})):
        return

    if cfg.get("rule_4_remove_duplicates", True):
        day_bucket = int(start_ts // (12 * 3600 * 1000))
        dedup_key = f"{normalize_match_key(title)}_{day_bucket}"
        if dedup_key in seen_keys:
            return
        seen_keys.add(dedup_key)

    matches.append(item)


def fetch_espn_7_days(matches, seen_keys, now_ms, max_ms, cfg):
    days = int(cfg.get("rule_1_upcoming_days", 7))
    base_utc = datetime.now(timezone.utc)

    # 1. Verified ESPN personalized header API for all cricket series & upcoming events
    header_url = "https://site.api.espn.com/apis/personalized/v2/scoreboard/header?sport=cricket&region=in&tz=Asia/Dhaka"
    try:
        res = requests.get(header_url, headers=HEADERS, timeout=15)
        print(f"ESPN Header API status: {res.status_code}")
        if res.status_code == 200:
            data = res.json()
            for sport_item in data.get("sports", []):
                for league_block in sport_item.get("leagues", []):
                    league_name = league_block.get("name", "ESPN Cricket")
                    for ev in league_block.get("events", []):
                        process_espn_event(ev, league_name, matches, seen_keys, now_ms, max_ms, cfg)
    except Exception as e:
        print("ESPN Header API error:", e)

    # 2. ESPN site scoreboard endpoint per date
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
        matches,
        seen_keys,
        {
            "source": "ESPNcricinfo",
            "series": series,
            "title": title,
            "startTs": start_ts,
            "link": link
        },
        now_ms,
        max_ms,
        cfg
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
                        matches,
                        seen_keys,
                        {
                            "source": "Cricbuzz",
                            "series": s_name,
                            "title": title,
                            "startTs": start_ts,
                            "link": link
                        },
                        now_ms,
                        max_ms,
                        cfg
                    )

        for v in obj.values():
            walk_cricbuzz_json(v, matches, seen_keys, now_ms, max_ms, cfg, current_series)

    elif isinstance(obj, list):
        for item in obj:
            walk_cricbuzz_json(item, matches, seen_keys, now_ms, max_ms, cfg, current_series)


def parse_cricbuzz_html_fallback(soup, matches, seen_keys, now_ms, max_ms, cfg):
    # Parse visible match links & embedded epoch timestamps if __NEXT_DATA__ is absent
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
            # Look for 13-digit epoch millisecond timestamps in attributes or scripts
            ts_matches = re.findall(r"\b(17\d{11}|18\d{11})\b", parent_html)
            for ts_str in ts_matches:
                val = int(ts_str)
                if now_ms < val <= max_ms:
                    start_ts = val
                    break

        if start_ts:
            link = "https://www.cricbuzz.com" + href if href.startswith("/") else href
            add_match_if_valid(
                matches,
                seen_keys,
                {
                    "source": "Cricbuzz",
                    "series": "Cricbuzz Schedule",
                    "title": title,
                    "startTs": start_ts,
                    "link": link
                },
                now_ms,
                max_ms,
                cfg
            )


def fetch_cricbuzz_pages(urls, matches, seen_keys, now_ms, max_ms, cfg):
    for url in urls:
        try:
            res = requests.get(url, headers=HEADERS, timeout=20)
            print(f"Cricbuzz ({url}) status: {res.status_code}")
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

    matches_json = json.dumps(matches, ensure_ascii=False)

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
            margin-bottom: 14px;
        }}
        h1 {{
            font-size: 17px;
            margin: 0;
            color: #111827;
        }}
        .sync-info {{
            font-size: 11px;
            color: #16a34a;
            font-weight: 600;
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
        .series {{
            font-size: 11px;
            font-weight: 600;
            color: #0369a1;
        }}
        .source {{
            font-size: 10px;
            color: #6b7280;
            background: #f3f4f6;
            padding: 2px 6px;
            border-radius: 4px;
            white-space: nowrap;
        }}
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
            margin-bottom: 6px;
        }}
        .link {{
            display: inline-block;
            font-size: 12px;
            color: #2563eb;
            text-decoration: none;
            font-weight: 600;
        }}
        .empty {{
            text-align: center;
            color: #6b7280;
            font-size: 14px;
            margin-top: 40px;
        }}
    </style>
</head>
<body>
    <div class="header">
        <h1>আগামী {days} দিনের ম্যাচ (<span id="count">0</span>)</h1>
        <span class="sync-info">● আপডেট: {now_str} {tz_label}</span>
    </div>
    <div id="list"></div>

    <script>
        const ALL_MATCHES = {matches_json};
        const TZ_OFFSET_MS = {tz_offset} * 3600 * 1000;
        const TZ_LABEL = "{tz_label}";
        const AUTO_REMOVE = {"true" if cfg.get("rule_3_auto_remove_started", True) else "false"};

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
            if (hrs < 24) {{
                return `শুরু হতে বাকি: ${{hrs}} ঘণ্টা ${{remMin}} মিনিট`;
            }}
            const days = Math.floor(hrs / 24);
            const remHrs = hrs % 24;
            return `শুরু হতে বাকি: ${{days}} দিন ${{remHrs}} ঘণ্টা`;
        }}

        function render() {{
            const now = Date.now();
            const listEl = document.getElementById("list");
            const countEl = document.getElementById("count");

            const active = ALL_MATCHES.filter(m => {{
                if (!m.startTs) return false;
                if (AUTO_REMOVE && m.startTs <= now) return false;
                return true;
            }});

            countEl.innerText = active.length;

            if (active.length === 0) {{
                listEl.innerHTML = '<div class="empty">এই মুহূর্তে কোনো আপকামিং ম্যাচ নেই।</div>';
                return;
            }}

            listEl.innerHTML = active.map(m => {{
                const diff = m.startTs - now;
                const timeStr = formatBST(m.startTs);
                const countdownStr = diff > 0 ? formatCountdown(diff) : "শুরু হচ্ছে...";
                return `
                    <div class="card">
                        <div class="top-row">
                            <span class="series">${{m.series}}</span>
                            <span class="source">${{m.source}}</span>
                        </div>
                        <div class="title">${{m.title}}</div>
                        <div class="time">${{timeStr}} • ${{countdownStr}}</div>
                        <a class="link" href="${{m.link}}" target="_blank">বিস্তারিত দেখুন →</a>
                    </div>
                `;
            }}).join("");
        }}

        render();
        setInterval(render, 1000);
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
