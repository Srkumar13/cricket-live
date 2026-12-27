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

def extract_espn_events(data, matches, seen, now_ms):
    if isinstance(data, dict):
        events = data.get("events")
        if isinstance(events, list):
            for ev in events:
                if not isinstance(ev, dict):
                    continue
                status_obj = ev.get("status")
                type_obj = status_obj.get("type") if isinstance(status_obj, dict) else {}
                state = str(type_obj.get("state", "")).lower() if isinstance(type_obj, dict) else ""
                completed = bool(type_obj.get("completed")) if isinstance(type_obj, dict) else False

                date_str = ev.get("date", "")
                start_ts = None
                if date_str:
                    try:
                        dt = datetime.fromisoformat(str(date_str).replace("Z", "+00:00"))
                        start_ts = int(dt.timestamp() * 1000)
                    except Exception:
                        pass

                # কেবল শুরু হয়নি (state == "pre"), শেষ হয়নি এবং ভবিষ্যতের সময় হলে নেওয়া হবে
                if state == "pre" and not completed and start_ts and start_ts > now_ms:
                    title = str(ev.get("name") or ev.get("shortName") or "").strip()
                    league_obj = ev.get("league")
                    series = str(league_obj.get("name", "ESPN Cricket")).strip() if isinstance(league_obj, dict) else "ESPN Cricket"
                    links = ev.get("links")
                    link = "https://www.espncricinfo.com/live-cricket-match-schedule-fixtures"
                    if isinstance(links, list) and links and isinstance(links[0], dict):
                        link = str(links[0].get("href") or link)

                    key = re.sub(r"\s+", " ", title.lower())
                    if title and key not in seen:
                        seen.add(key)
                        matches.append({
                            "source": series or "ESPN Cricket",
                            "title": title,
                            "startTs": start_ts,
                            "timeLabel": "",
                            "link": link
                        })
        for v in data.values():
            extract_espn_events(v, matches, seen, now_ms)
    elif isinstance(data, list):
        for item in data:
            extract_espn_events(item, matches, seen, now_ms)

def parse_cricbuzz_next_data(soup, matches, seen, now_ms):
    script = soup.find("script", id="__NEXT_DATA__")
    if not script or not script.string:
        return
    try:
        data = json.loads(script.string)
    except Exception:
        return

    def walk(obj):
        if isinstance(obj, dict):
            match_info = obj.get("matchInfo") if isinstance(obj.get("matchInfo"), dict) else obj
            t1 = match_info.get("team1") if isinstance(match_info.get("team1"), dict) else {}
            t2 = match_info.get("team2") if isinstance(match_info.get("team2"), dict) else {}
            name1 = t1.get("teamName") or t1.get("teamSName")
            name2 = t2.get("teamName") or t2.get("teamSName")

            if name1 and name2:
                state = str(match_info.get("state", "")).lower()
                status = str(match_info.get("status", "")).lower()
                raw_start = match_info.get("startDate")
                start_ts = None
                if raw_start and str(raw_start).isdigit():
                    start_ts = int(raw_start)
                    if start_ts < 100000000000:
                        start_ts *= 1000

                # কেবল Upcoming বা Preview এবং ভবিষ্যতের সময় হলে নেওয়া হবে
                is_upcoming = state in ("upcoming", "preview") or ("starts" in status)
                if is_upcoming and start_ts and start_ts > now_ms:
                    series = str(match_info.get("seriesName") or "Cricbuzz").strip()
                    m_desc = str(match_info.get("matchDesc") or "").strip()
                    title = f"{name1} vs {name2}" + (f" ({m_desc})" if m_desc else "")
                    match_id = match_info.get("matchId")
                    link = f"https://www.cricbuzz.com/live-cricket-scores/{match_id}" if match_id else "https://www.cricbuzz.com/cricket-schedule/upcoming-series/all"

                    key = re.sub(r"\s+", " ", f"{name1} vs {name2}".lower())
                    if key not in seen:
                        seen.add(key)
                        matches.append({
                            "source": series,
                            "title": title,
                            "startTs": start_ts,
                            "timeLabel": "",
                            "link": link
                        })
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(data)

def get_all_upcoming_matches():
    matches = []
    seen = set()
    now_ms = int(time.time() * 1000)
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y%m%d")
    tomorrow_str = (now_utc + timedelta(days=1)).strftime("%Y%m%d")

    # ১. ESPN পাবলিক API (আজ ও আগামীকালের সব আন্তর্জাতিক ও ঘরোয়া লিগ)
    espn_urls = [
        "https://site.api.espn.com/apis/personalized/v2/scoreboard/header?sport=cricket&region=in&tz=Asia/Dhaka",
        "https://site.api.espn.com/apis/site/v2/sports/cricket/scorepanel",
        f"https://site.api.espn.com/apis/site/v2/sports/cricket/scoreboard?dates={today_str}",
        f"https://site.api.espn.com/apis/site/v2/sports/cricket/scoreboard?dates={tomorrow_str}"
    ]
    for url in espn_urls:
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code == 200:
                extract_espn_events(r.json(), matches, seen, now_ms)
        except Exception as e:
            print("ESPN error:", e)

    # ২. Cricbuzz Schedule (International, Domestic, T20 Leagues, Women)
    cb_urls = [
        "https://www.cricbuzz.com/cricket-schedule/upcoming-series/all",
        "https://www.cricbuzz.com/cricket-schedule/upcoming-series/domestic",
        "https://www.cricbuzz.com/cricket-schedule/upcoming-series/league",
        "https://www.cricbuzz.com/cricket-schedule/upcoming-series/international",
        "https://www.cricbuzz.com/cricket-schedule/upcoming-series/women"
    ]
    bad_words = [
        "live", "won by", "stumps", "lunch", "tea", "innings break",
        "opt to", "trail by", "lead by", "need ", "abandoned", "no result", "drawn", "tied"
    ]

    for cb_url in cb_urls:
        try:
            r = requests.get(cb_url, headers=HEADERS, timeout=20)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                parse_cricbuzz_next_data(soup, matches, seen, now_ms)

                # ব্যাকআপ HTML পার্সার (যদি কোনো ম্যাচ __NEXT_DATA__ এর বাইরে থাকে)
                for a in soup.find_all("a", href=re.compile(r"/live-cricket-scores/|/cricket-scores/")):
                    title = a.get_text(" ", strip=True)
                    if not title or "vs" not in title.lower():
                        continue
                    container = a.find_parent(["div", "li"])
                    block_text = container.get_text(" ", strip=True) if container else title
                    if any(w in block_text.lower() for w in bad_words):
                        continue

                    start_ts = None
                    if container:
                        m_ts = re.search(r"\b(17\d{11}|18\d{11})\b", str(container))
                        if m_ts:
                            start_ts = int(m_ts.group(1))

                    if not start_ts or start_ts <= now_ms:
                        continue

                    clean_title = title.split(",")[0].strip() if "," in title else title
                    key = re.sub(r"\s+", " ", clean_title.lower())
                    if key not in seen:
                        seen.add(key)
                        href = a["href"]
                        full_link = href if href.startswith("http") else "https://www.cricbuzz.com" + href
                        matches.append({
                            "source": "Cricbuzz Schedule",
                            "title": clean_title,
                            "startTs": start_ts,
                            "timeLabel": "",
                            "link": full_link
                        })
        except Exception as e:
            print("Cricbuzz error:", e)

    matches.sort(key=lambda x: x["startTs"] if x["startTs"] else 9999999999999)
    return matches

def build_html(matches):
    matches_json = json.dumps(matches, ensure_ascii=False)
    bd_time = (datetime.now(timezone.utc) + timedelta(hours=6)).strftime("%d %b, %I:%M %p")

    return f"""<!DOCTYPE html>
<html lang="bn">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="refresh" content="60">
    <title>আপকামিং ক্রিকেট ম্যাচ</title>
    <style>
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
        .header h2 {{ margin: 0; font-size: 18px; color: #111827; }}
        .sync-info {{ font-size: 11px; color: #059669; font-weight: 600; }}
        .match-item {{
            background-color: #ffffff;
            border: 1px solid #e5e7eb;
            border-radius: 8px;
            padding: 12px;
            margin-bottom: 10px;
        }}
        .match-meta {{
            display: flex;
            justify-content: space-between;
            font-size: 12px;
            color: #6b7280;
            margin-bottom: 4px;
        }}
        .series-name {{ color: #059669; font-weight: 600; }}
        .match-title {{ font-size: 15px; font-weight: 600; color: #111827; margin-bottom: 6px; }}
        .match-time {{ font-size: 13px; color: #d97706; font-weight: 600; margin-bottom: 6px; }}
        .match-link {{ font-size: 13px; color: #2563eb; text-decoration: none; font-weight: 500; }}
        .empty-msg {{ text-align: center; color: #6b7280; font-size: 14px; margin-top: 30px; }}
    </style>
</head>
<body>
    <div class="header">
        <h2>আপকামিং ক্রিকেট ম্যাচ (<span id="upCount">0</span>)</h2>
        <span class="sync-info">● আপডেট: {bd_time}</span>
    </div>

    <div id="matchContainer"></div>

    <script>
        const allUpcoming = {matches_json};

        function formatTime(m) {{
            if (!m.startTs) return m.timeLabel || "আসন্ন সময়সূচি";
            const d = new Date(m.startTs);
            const diffMin = Math.round((m.startTs - Date.now()) / 60000);
            const tStr = d.toLocaleTimeString('bn-BD', {{ hour: '2-digit', minute: '2-digit' }});
            const dStr = d.toLocaleDateString('bn-BD', {{ day: 'numeric', month: 'short' }});
            if (diffMin > 0 && diffMin <= 180) {{
                return `শুরু হতে বাকি: ${{diffMin}} মিনিট (${{tStr}})`;
            }}
            return `শুরু হবে: ${{dStr}}, ${{tStr}}`;
        }}

        function renderMatches() {{
            const container = document.getElementById('matchContainer');
            const now = Date.now();

            // ম্যাচ শুরু হওয়ার নির্ধারিত সময় পার হয়ে গেলে অটোমেটিক তালিকা থেকে মুছে যাবে
            const active = allUpcoming.filter(m => {{
                if (!m.startTs || m.startTs <= now) return false;
                return true;
            }});

            document.getElementById('upCount').innerText = active.length;
            container.innerHTML = "";

            if (active.length === 0) {{
                container.innerHTML = '<div class="empty-msg">এই মুহূর্তে কোনো আপকামিং ম্যাচ নেই।</div>';
                return;
            }}

            active.forEach(m => {{
                const div = document.createElement('div');
                div.className = 'match-item';
                div.innerHTML = `
                    <div class="match-meta">
                        <span class="series-name">${{m.source}}</span>
                        <span>আপকামিং</span>
                    </div>
                    <div class="match-title">${{m.title}}</div>
                    <div class="match-time">${{formatTime(m)}}</div>
                    <a class="match-link" href="${{m.link}}" target="_blank">বিস্তারিত দেখুন →</a>
                `;
                container.appendChild(div);
            }});
        }}

        renderMatches();
        setInterval(renderMatches, 1000);
    </script>
</body>
</html>"""

if __name__ == "__main__":
    matches = get_all_upcoming_matches()
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(build_html(matches))
    print(f"Successfully generated index.html with {len(matches)} verified upcoming matches.")
