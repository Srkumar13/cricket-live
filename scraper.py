import re, json, time, random
from datetime import datetime, timedelta, timezone
import requests
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

def load_filters():
    try:
        with open("filters.json", "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def map_series(name, aliases):
    if not name: return "Cricket"
    low = name.strip().lower()
    for k, v in aliases.items():
        if k.lower() in low: return v
    return name.strip()

def detect_format(title, series, desc=""):
    txt = f"{title} {series} {desc}".lower()
    if any(k in txt for k in ["t10", "10-over", "street premier", "ispl"]): return "T10"
    if any(k in txt for k in ["t20", "twenty20", "big bash", "bbl", "ipl", "bpl", "psl", "sa20", "ilt20", "super smash"]): return "T20"
    if any(k in txt for k in ["test", "4-day", "3-day", "first-class", "ranji", "sheffield", "plunket", "csa 4-day", "jay trophy"]): return "Test"
    if any(k in txt for k in ["odi", "one-day", "one day", "list a", "vijay hazare", "president's cup", "50-over"]): return "ODI"
    return "Cricket"

def extract_teams(title):
    clean = re.sub(r"\(.*?\)", "", title).strip()
    parts = re.split(r"\s+(?:vs|v)\s+", clean, maxsplit=1, flags=re.IGNORECASE)
    return (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else ("Team 1", "Team 2")

def norm_key(title):
    c = re.sub(r"\(.*?\)", "", title.lower())
    c = re.sub(r"[^a-z0-9\s]", " ", c)
    c = re.sub(r"\b(vs|v|and|women|men|xi|a)\b", " ", c)
    words = sorted(set(c.split()))
    return "_".join(words) if words else "match"

def add_match(matches, seen, item, now_ms, max_ms, cfg):
    ts = item.get("startTs")
    if not ts or (cfg.get("rule_3_auto_remove_started", True) and ts <= now_ms) or ts > max_ms:
        return
    title = item.get("title", "").strip()
    if not title: return
    raw_s = item.get("series", "").strip()
    item["series"] = map_series(raw_s, cfg.get("rule_8_series_aliases", {}))
    ext = cfg.get("rule_7_extra_filters", {})
    txt = f"{title} {raw_s} {item['series']}".lower()
    if any(k.lower() in txt for k in ext.get("exclude_keywords", []) if k.strip()): return
    inc = [k.lower() for k in ext.get("include_only_keywords", []) if k.strip()]
    if inc and not any(k in txt for k in inc): return
    key = f"{norm_key(title)}_{int(ts // 21600000)}"
    if cfg.get("rule_4_remove_duplicates", True):
        if key in seen: return
        seen.add(key)
    t1, t2 = extract_teams(title)
    fmt = item.get("format") or detect_format(title, raw_s)
    item.update({"id": key, "team1": t1, "team2": t2, "format": fmt})
    matches.append(item)

def fetch_espn(matches, seen, now_ms, max_ms, cfg):
    days = int(cfg.get("rule_1_upcoming_days", 7))
    base = datetime.now(timezone.utc)
    try:
        r = requests.get("https://site.api.espn.com/apis/personalized/v2/scoreboard/header?sport=cricket&region=in&tz=Asia/Dhaka", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            for sp in r.json().get("sports", []):
                for lg in sp.get("leagues", []):
                    for ev in lg.get("events", []):
                        parse_espn(ev, lg.get("name", "Cricket"), matches, seen, now_ms, max_ms, cfg)
    except Exception: pass
    for i in range(days + 1):
        dt_str = (base + timedelta(days=i)).strftime("%Y%m%d")
        try:
            r = requests.get(f"https://site.web.api.espn.com/apis/site/v2/sports/cricket/scorepanel?dates={dt_str}", headers=HEADERS, timeout=15)
            if r.status_code == 200:
                for sc in r.json().get("scores", []):
                    lgs = sc.get("leagues", [])
                    lname = lgs[0].get("name", "Cricket") if lgs else "Cricket"
                    for ev in sc.get("events", []):
                        parse_espn(ev, lname, matches, seen, now_ms, max_ms, cfg)
        except Exception: pass

def parse_espn(ev, def_s, matches, seen, now_ms, max_ms, cfg):
    st = ev.get("status", {})
    tp = st.get("type", {}) if isinstance(st, dict) else {}
    if tp.get("completed") or str(tp.get("state", st)).lower() in ("in", "post", "live", "final"): return
    ts = None
    if ev.get("date"):
        try: ts = int(datetime.fromisoformat(str(ev["date"]).replace("Z", "+00:00")).timestamp() * 1000)
        except Exception: pass
    links = ev.get("links", [])
    lnk = links[0].get("href") if isinstance(links, list) and links else "https://www.espncricinfo.com/live-cricket-match-schedule-fixtures"
    ev_type = str(ev.get("eventType") or (ev.get("class") or {}).get("generalClassCard") or "")
    title = str(ev.get("name") or ev.get("shortName") or "")
    fmt = detect_format(title, def_s, ev_type)
    add_match(matches, seen, {"source": "ESPNcricinfo", "series": def_s, "title": title, "startTs": ts, "link": lnk, "format": fmt}, now_ms, max_ms, cfg)

def walk_cb(obj, matches, seen, now_ms, max_ms, cfg, cur_s="Cricbuzz"):
    if isinstance(obj, dict):
        if isinstance(obj.get("seriesName"), str): cur_s = obj["seriesName"]
        mi = obj.get("matchInfo")
        if isinstance(mi, dict):
            n1 = (mi.get("team1") or {}).get("teamName") or (mi.get("team1") or {}).get("teamSName") or ""
            n2 = (mi.get("team2") or {}).get("teamName") or (mi.get("team2") or {}).get("teamSName") or ""
            if n1 and n2 and str(mi.get("state", "")).lower() not in ("in progress", "complete", "stumps", "innings break", "rain", "abandon"):
                ts = None
                if mi.get("startDate"):
                    try:
                        v = int(str(mi["startDate"]))
                        ts = v if v > 10**11 else v * 1000
                    except Exception: pass
                mid = mi.get("matchId", "")
                desc = mi.get("matchDesc", "")
                mfmt = mi.get("matchFormat", "")
                s_name = mi.get("seriesName") or cur_s
                title = f"{n1} vs {n2}" + (f" ({desc})" if desc else "")
                lnk = f"https://www.cricbuzz.com/live-cricket-scores/{mid}" if mid else "https://www.cricbuzz.com/cricket-schedule/upcoming-series/all"
                fmt = detect_format(title, s_name, f"{desc} {mfmt}")
                add_match(matches, seen, {"source": "Cricbuzz", "series": s_name, "title": title, "startTs": ts, "link": lnk, "format": fmt}, now_ms, max_ms, cfg)
        for v in obj.values(): walk_cb(v, matches, seen, now_ms, max_ms, cfg, cur_s)
    elif isinstance(obj, list):
        for x in obj: walk_cb(x, matches, seen, now_ms, max_ms, cfg, cur_s)

def fetch_cb(urls, matches, seen, now_ms, max_ms, cfg):
    for u in urls:
        try:
            r = requests.get(u, headers=HEADERS, timeout=20)
            if r.status_code != 200: continue
            soup = BeautifulSoup(r.text, "html.parser")
            sc = soup.find("script", id="__NEXT_DATA__")
            if sc and sc.string: walk_cb(json.loads(sc.string), matches, seen, now_ms, max_ms, cfg)
        except Exception: pass

def fmt_t_py(ts_ms, tz_h, tz_l):
    dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone(timedelta(hours=tz_h)))
    return dt.strftime(f"%d %b, %I:%M %p {tz_l}")

def fold_name_py(n):
    return "5-fold accumulator" if n == 5 else "4-fold accumulator" if n == 4 else "Treble" if n == 3 else "Double" if n == 2 else "Single"

def get_rand_pick_py(mkt):
    ts_sec = mkt.get("team_specific_sections") or {}
    pool = list(mkt.get("shared_sections") or []) + list(ts_sec.get("team_1") or []) + list(ts_sec.get("team_2") or [])
    if not pool: return "1X2: W1"
    sec = random.choice(pool)
    opt = random.choice(sec.get("options") or ["W1"])
    return f"{sec['name']}: {opt}"

def write_batches_md(batches, tz_h, tz_l):
    lines = [f"# Saved Auto Batches ({len(batches)})", ""]
    if not batches:
        lines.append("No saved batches yet.")
    else:
        for idx, b in enumerate(batches, 1):
            cards = b.get("cards") or []
            lines.append(f"## {idx}. {b.get('bktLabel', '')} • Triggered: {b.get('createdAt', '')} ({len(cards)} Cards)")
            lines.append("")
            for c_idx, c in enumerate(cards, 1):
                lines.append(f"### Card {c_idx}/{len(cards)} — {c.get('type', '')}")
                lines.append("| Match | Series & Format | Start Time | Pick |")
                lines.append("| :--- | :--- | :--- | :--- |")
                for l in c.get("legs") or []:
                    st_str = fmt_t_py(l["startTs"], tz_h, tz_l) if l.get("startTs") else ""
                    lines.append(f"| **{l.get('title', '')}** | {l.get('series', '')} [{l.get('format', 'Cricket')}] | {st_str} | `{l.get('pick', '')}` |")
                lines.append("")
            lines.append("---")
            lines.append("")
    try:
        with open("saved_batches.md", "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    except Exception:
        pass

def process_auto_slips_py(matches, cfg, now_ms):
    m2 = cfg.get("mission_2_auto_slips") or {}
    tz_h = cfg.get("rule_6_timezone_offset_hours", 6)
    tz_l = cfg.get("rule_6_timezone_label", "BST")
    try:
        with open("saved_batches.json", "r", encoding="utf-8") as f:
            batches = json.load(f)
            if not isinstance(batches, list): batches = []
    except Exception:
        batches = []

    if not m2.get("enabled"):
        write_batches_md(batches, tz_h, tz_l)
        return batches

    mkt = cfg.get("rule_10_match_markets") or {}
    bkts = m2.get("time_buckets") or []
    counts = m2.get("card_counts") or [5, 6, 7]
    seq_base = m2.get("fold_sequence_desc") or [5, 4, 3, 2, 5, 4, 3]
    existing_sigs = {b.get("sig") for b in batches if b.get("sig")}
    win_ms = 30 * 60 * 1000

    for bkt in bkts:
        target_ms = bkt["max_hours"] * 3600000
        trig_matches = [
            m for m in matches
            if m.get("startTs") and abs((m["startTs"] - now_ms) - target_ms) <= win_ms
        ]
        if not trig_matches:
            continue

        trig_matches.sort(key=lambda x: abs((x["startTs"] - now_ms) - target_ms))
        exact_trig_ts = trig_matches[0]["startTs"] - target_ms
        pool = [m for m in matches if m.get("startTs") and 0 < (m["startTs"] - exact_trig_ts) <= target_ms]
        if len(pool) < bkt.get("min_matches", 3):
            continue

        trig_ts_set = sorted({int(m["startTs"] // 60000) for m in pool})
        sig = f"{bkt['id']}|{'|'.join(map(str, trig_ts_set))}"
        if sig in existing_sigs:
            continue

        total_cards = random.choice(counts)
        seq = seq_base[:total_cards]
        cards = []
        for f_size in seq:
            sz = min(f_size, len(pool))
            chosen = random.sample(pool, sz)
            legs = [{
                "id": m["id"],
                "title": m["title"],
                "series": m["series"],
                "format": m.get("format", "Cricket"),
                "startTs": m["startTs"],
                "pick": get_rand_pick_py(mkt)
            } for m in chosen]
            cards.append({"type": fold_name_py(sz), "legs": legs})

        batches.insert(0, {
            "sig": sig,
            "bktId": bkt["id"],
            "bktLabel": bkt["label"],
            "createdAt": fmt_t_py(exact_trig_ts, tz_h, tz_l),
            "cards": cards
        })
        existing_sigs.add(sig)

    try:
        with open("saved_batches.json", "w", encoding="utf-8") as f:
            json.dump(batches, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    write_batches_md(batches, tz_h, tz_l)
    return batches

def build_html(matches, cfg, py_batches):
    tz_h = cfg.get("rule_6_timezone_offset_hours", 6)
    tz_l = cfg.get("rule_6_timezone_label", "BST")
    now_str = datetime.now(timezone(timedelta(hours=tz_h))).strftime("%d %b, %I:%M %p")
    days = cfg.get("rule_1_upcoming_days", 7)
    m_json = json.dumps(matches, ensure_ascii=False)
    mkt_json = json.dumps(cfg.get("rule_10_match_markets", {}), ensure_ascii=False)
    m2_json = json.dumps(cfg.get("mission_2_auto_slips", {}), ensure_ascii=False)
    py_b_json = json.dumps(py_batches, ensure_ascii=False)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Upcoming {days} Days Matches</title>
<style>
*{{box-sizing:border-box}}body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#fff;color:#111827;margin:0;padding:12px}}
.hdr{{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #e5e7eb;padding-bottom:8px;margin-bottom:10px}}
h1{{font-size:15px;margin:0}}.sync{{font-size:11px;color:#16a34a;font-weight:600}}
.fbtn{{font-size:11px;font-weight:700;padding:4px 8px;border-radius:6px;border:1px solid #d1d5db;background:#fff;cursor:pointer}}
.fbtn.act{{background:#fef3c7;border-color:#f59e0b;color:#b45309}}
.m2-box{{background:#f8fafc;border:1px solid #cbd5e1;border-radius:10px;padding:10px;margin-bottom:14px}}
.m2-top{{display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:8px;flex-wrap:wrap}}
.t-tabs{{display:flex;gap:5px;flex-wrap:wrap}}
.t-btn{{padding:5px 9px;font-size:11px;font-weight:700;border-radius:6px;border:1px solid #cbd5e1;background:#fff;color:#334155;cursor:pointer}}
.t-btn.act{{background:#111827;color:#fff;border-color:#111827}}
.hist-btn{{padding:5px 9px;font-size:11px;font-weight:700;border-radius:6px;border:1px solid #0284c7;background:#e0f2fe;color:#0369a1;cursor:pointer}}
.hist-btn.act{{background:#0369a1;color:#fff}}
.swipe-row{{display:flex;overflow-x:auto;gap:10px;scroll-snap-type:x mandatory;-webkit-overflow-scrolling:touch;padding-bottom:6px}}
.swipe-row::-webkit-scrollbar{{height:4px}}.swipe-row::-webkit-scrollbar-thumb{{background:#cbd5e1;border-radius:4px}}
.s-card{{flex:0 0 88%;max-width:88%;scroll-snap-align:start;background:#fff;border:1px solid #cbd5e1;border-radius:8px;padding:10px}}
.stack-col{{display:flex;flex-direction:column;gap:8px}}
.stack-col .s-card{{flex:none;max-width:100%;width:100%}}
.s-hdr{{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #e2e8f0;padding-bottom:6px;margin-bottom:8px}}
.s-type{{font-size:12px;font-weight:800;color:#111827}}.s-cnt{{font-size:10px;font-weight:700;background:#e0f2fe;color:#0369a1;padding:2px 6px;border-radius:4px}}
.s-leg{{border-bottom:1px dashed #e2e8f0;padding-bottom:6px;margin-bottom:6px}}.s-leg:last-child{{border-bottom:none;margin-bottom:0;padding-bottom:0}}
.s-mt{{font-size:12px;font-weight:700;color:#0f172a}}.s-sub{{font-size:10px;color:#64748b;margin:2px 0}}
.s-pick{{display:inline-block;font-size:11px;font-weight:700;background:#111827;color:#fff;padding:3px 7px;border-radius:4px;margin-top:2px}}
.clean-picks{{display:flex;flex-direction:column;gap:5px;margin-top:6px}}
.clean-picks .s-pick{{margin-top:0;width:fit-content}}
.split-grid{{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:6px}}
.split-col{{display:flex;flex-direction:column;gap:5px}}
.split-col.left{{border-right:1px dashed #cbd5e1;padding-right:6px}}
.split-hdr{{font-size:10px;font-weight:700;color:#475569;margin-bottom:2px}}
.split-col .s-pick{{margin-top:0;width:100%;word-break:break-word}}
.shared-row{{margin-top:8px;padding-top:6px;border-top:1px dashed #e2e8f0}}
.batch-blk{{border:1px solid #cbd5e1;background:#fff;border-radius:8px;padding:8px;margin-bottom:10px}}
.batch-hdr{{display:flex;justify-content:space-between;align-items:center;font-size:11px;font-weight:700;color:#0369a1;margin-bottom:6px}}
.del-btn{{font-size:10px;color:#dc2626;background:none;border:none;font-weight:700;cursor:pointer}}
.grp-bar{{display:flex;gap:6px;margin-bottom:8px;align-items:center;flex-wrap:wrap}}
.grp-sel{{padding:5px 8px;font-size:11px;font-weight:700;border-radius:6px;border:1px solid #cbd5e1;background:#fff;color:#111827;flex:1;min-width:160px}}
.grp-tag{{font-size:10px;font-weight:700;background:#fef3c7;color:#b45309;padding:2px 6px;border-radius:4px;border:1px solid #fde68a}}
.bkt-sub{{border-top:1px dashed #cbd5e1;padding-top:7px;margin-top:7px}}.bkt-sub:first-of-type{{border-top:none;padding-top:0;margin-top:0}}
.bkt-sub-hdr{{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px}}
.card{{background:#fff;border:1px solid #e5e7eb;border-radius:8px;padding:11px;margin-bottom:9px}}
.top-r{{display:flex;justify-content:space-between;align-items:center;margin-bottom:3px}}
.ser{{font-size:11px;font-weight:600;color:#0369a1}}
.fmt{{font-size:10px;font-weight:700;padding:2px 6px;border-radius:4px;background:#f1f5f9;color:#334155;border:1px solid #cbd5e1}}
.fmt.T20{{background:#dcfce7;color:#166534;border-color:#86efac}}
.fmt.ODI{{background:#fef3c7;color:#92400e;border-color:#fde68a}}
.fmt.Test{{background:#fee2e2;color:#991b1b;border-color:#fca5a5}}
.fmt.T10{{background:#f3e8ff;color:#6b21a8;border-color:#d8b4fe}}
.star{{background:none;border:none;font-size:17px;cursor:pointer;color:#9ca3af;padding:0 2px;margin-left:5px}}.star.on{{color:#f59e0b}}
.ttl{{font-size:14px;font-weight:700;margin:3px 0 5px}}.tm{{font-size:12px;color:#b45309;font-weight:600;margin-bottom:7px}}
.ftr{{display:flex;justify-content:space-between;align-items:center}}.lnk{{font-size:12px;color:#2563eb;text-decoration:none;font-weight:600}}
.mbtn{{font-size:11px;font-weight:700;padding:4px 9px;border-radius:6px;border:1px solid #d1d5db;background:#f9fafb;cursor:pointer}}
.mpnl{{display:none;margin-top:9px;padding-top:9px;border-top:2px solid #111827}}.mpnl.open{{display:block}}
.msec{{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:10px;margin-bottom:8px;box-shadow:0 1px 2px rgba(0,0,0,0.04)}}.msec:last-child{{margin-bottom:0}}
.mhdr{{display:flex;justify-content:space-between;align-items:center;cursor:pointer;user-select:none}}
.mttl{{font-size:12px;font-weight:700;color:#111827}}.marr{{font-size:10px;color:#1e3a8a;transition:transform 0.2s}}
.msec.collapsed .marr{{transform:rotate(180deg)}}.msec.collapsed .mbody{{display:none}}
.mbody{{margin-top:8px}}.g2{{display:grid;grid-template-columns:1fr 1fr;gap:6px}}.g3{{display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px}}
.pill{{background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:7px 4px;font-size:10px;font-weight:600;text-align:center;cursor:pointer;color:#1e293b}}
.pill.sel{{background:#111827;color:#fff;border-color:#111827}}.empty{{text-align:center;color:#64748b;font-size:12px;padding:12px}}
</style>
</head>
<body>
<div class="hdr">
<h1>Upcoming {days} Days Matches (<span id="cnt">0</span>)</h1>
<div style="display:flex;align-items:center;gap:6px">
<button id="favBtn" class="fbtn" onclick="togFavMode()">★ Favorites</button>
<span id="liveClk" class="sync">● {now_str} {tz_l}</span>
</div>
</div>
<div id="m2Area" class="m2-box"></div>
<div id="list"></div>
<script>
const MATCHES={m_json},MKT={mkt_json},M2={m2_json},PY_BATCHES={py_b_json},TZ={tz_h}*3600000,TZL="{tz_l}";
let favs=new Set(JSON.parse(localStorage.getItem("c_favs")||"[]")),onlyFav=false,openP=new Set(),colS=new Set(),picks=JSON.parse(localStorage.getItem("c_picks")||"{{}}");
let curBkt=(M2.time_buckets&&M2.time_buckets[0])?M2.time_buckets[0].id:"4h",histMode="batches",selMatchKey="ALL";
let savedBatches=JSON.parse(localStorage.getItem("c_m2_batches")||"[]");
let delSigs=new Set(JSON.parse(localStorage.getItem("c_m2_del_sigs")||"[]"));

(function mergePyBatches(){{
let changed=false;
const existing=new Set(savedBatches.map(b=>b.sig));
PY_BATCHES.forEach(pb=>{{
if(pb.sig && !existing.has(pb.sig) && !delSigs.has(pb.sig)){{
savedBatches.unshift(pb);
existing.add(pb.sig);
changed=true;
}}
}});
if(changed){{
localStorage.setItem("c_m2_batches",JSON.stringify(savedBatches));
}}
}})();

function fmtT(ts){{
const d=new Date(ts+TZ),ms=["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
let h=d.getUTCHours(),m=String(d.getUTCMinutes()).padStart(2,"0"),ap=h>=12?"PM":"AM";h=h%12||12;
return `${{String(d.getUTCDate()).padStart(2,"0")}} ${{ms[d.getUTCMonth()]}}, ${{String(h).padStart(2,"0")}}:${{m}} ${{ap}} ${{TZL}}`;
}}
function fmtC(df){{
const tm=Math.floor(df/60000);if(tm<60)return `Starts in: ${{tm}}m ${{Math.floor((df%60000)/1000)}}s`;
const h=Math.floor(tm/60),rm=tm%60;if(h<24)return `Starts in: ${{h}}h ${{rm}}m`;
return `Starts in: ${{Math.floor(h/24)}}d ${{h%24}}h`;
}}
function shuf(a){{let b=[...a];for(let i=b.length-1;i>0;i--){{let j=Math.floor(Math.random()*(i+1));[b[i],b[j]]=[b[j],b[i]];}}return b;}}
function foldName(n){{return n===5?"5-fold accumulator":n===4?"4-fold accumulator":n===3?"Treble":n===2?"Double":"Single";}}

function getRandPick(m){{
const pool=[...(MKT.shared_sections||[]),...((MKT.team_specific_sections&&MKT.team_specific_sections.team_1)||[]),...((MKT.team_specific_sections&&MKT.team_specific_sections.team_2)||[])];
if(!pool.length)return "1X2: W1";
const sec=pool[Math.floor(Math.random()*pool.length)];
const opt=sec.options[Math.floor(Math.random()*sec.options.length)];
return `${{sec.name}}: ${{opt}}`;
}}

function createBatch(bkt,pool,trigTs,sig){{
let found=savedBatches.find(x=>x.sig===sig);
if(found)return found;
const counts=M2.card_counts||[5,6,7];
const totalCards=counts[Math.floor(Math.random()*counts.length)];
const seq=(M2.fold_sequence_desc||[5,4,3,2,5,4,3]).slice(0,totalCards);
const cards=seq.map(fSize=>{{
const sz=Math.min(fSize,pool.length);
const chosen=shuf(pool).slice(0,sz);
return {{type:foldName(sz),legs:chosen.map(m=>({{id:m.id,title:m.title,series:m.series,format:m.format,startTs:m.startTs,pick:getRandPick(m)}}))}};
}});
const batch={{sig:sig,bktId:bkt.id,bktLabel:bkt.label,createdAt:fmtT(trigTs),cards:cards}};
savedBatches.unshift(batch);
localStorage.setItem("c_m2_batches",JSON.stringify(savedBatches));
return batch;
}}

function checkExactTriggers(now){{
const bkts=M2.time_buckets||[];
const tol=(M2.trigger_tolerance_seconds||2)*1000;
let changed=false;
bkts.forEach(bkt=>{{
const targetMs=bkt.max_hours*3600000;
const trigMatches=MATCHES.filter(m=>m.startTs>now && ((m.startTs-now)-targetMs)>=0 && ((m.startTs-now)-targetMs)<=tol);
if(trigMatches.length){{
const pool=MATCHES.filter(m=>m.startTs>now && (m.startTs-now)<=targetMs);
if(pool.length>=bkt.min_matches){{
const tsSet=[...new Set(pool.map(x=>Math.floor(x.startTs/60000)))].sort((a,b)=>a-b);
const sig=`${{bkt.id}}|${{tsSet.join("|")}}`;
if(!savedBatches.some(x=>x.sig===sig) && !delSigs.has(sig)){{
const exactTrigTs=trigMatches[0].startTs-targetMs;
createBatch(bkt,pool,exactTrigTs,sig);
changed=true;
}}
}}
}}
}});
return changed;
}}

function bktOrder(bktId){{
const idx=(M2.time_buckets||[]).findIndex(x=>x.id===bktId);
if(idx!==-1)return idx;
const n=parseInt(bktId,10);
return isNaN(n)?999:n;
}}

function extractTeamsJs(title){{
const clean=String(title||"").replace(/\(.*?\)/g,"").trim();
const parts=clean.split(/\s+(?:vs|v)\s+/i);
if(parts.length>=2)return [parts[0].trim(),parts[1].trim()];
return clean?[clean]:[];
}}

function getPickSide(pickText,t1,t2){{
const raw=String(pickText||"");
const low=raw.toLowerCase();
const cIdx=raw.indexOf(":");
const secName=(cIdx!==-1?raw.slice(0,cIdx):raw).trim().toLowerCase();
const optVal=(cIdx!==-1?raw.slice(cIdx+1):"").trim().toLowerCase();
const t1Secs=((MKT.team_specific_sections&&MKT.team_specific_sections.team_1)||[]).map(s=>String(s.name||"").toLowerCase());
const t2Secs=((MKT.team_specific_sections&&MKT.team_specific_sections.team_2)||[]).map(s=>String(s.name||"").toLowerCase());
if(t1Secs.includes(secName))return 1;
if(t2Secs.includes(secName))return 2;
if(optVal.indexOf("/team 1")!==-1)return 1;
if(optVal.indexOf("/team 2")!==-1)return 2;
if(optVal==="w1"||optVal==="team 1"||optVal==="1")return 1;
if(optVal==="w2"||optVal==="team 2"||optVal==="2")return 2;
if(low.indexOf("team 1")!==-1||low.indexOf("runs 1")!==-1||low.indexOf("total 1")!==-1||low.indexOf("w1")!==-1)return 1;
if(low.indexOf("team 2")!==-1||low.indexOf("runs 2")!==-1||low.indexOf("total 2")!==-1||low.indexOf("w2")!==-1)return 2;
const t1L=String(t1||"").toLowerCase(),t2L=String(t2||"").toLowerCase();
if(t1L && t1L!=="team 1" && low.indexOf(t1L)!==-1 && low.indexOf(t2L)===-1)return 1;
if(t2L && t2L!=="team 2" && low.indexOf(t2L)!==-1 && low.indexOf(t1L)===-1)return 2;
return 0;
}}

function isMainTimeBatch(bt,legStartTs){{
if(!bt || !bt.sig || !legStartTs)return true;
const parts=String(bt.sig).split("|").slice(1).map(Number).filter(n=>!isNaN(n));
if(!parts.length)return true;
const maxMin=Math.max(...parts);
const legMin=Math.floor(legStartTs/60000);
return Math.abs(maxMin-legMin)<=15;
}}

function getMergedByTeam(){{
const map=new Map();
savedBatches.forEach((bt,bIdx)=>{{
(bt.cards||[]).forEach((c,cIdx)=>{{
const legs=c.legs||[];
const seenTeamsInCard=new Set();
legs.forEach(l=>{{
if(!isMainTimeBatch(bt,l.startTs))return;
const teams=extractTeamsJs(l.title);
teams.forEach(tName=>{{
const tKey=tName.toLowerCase();
if(!tKey || seenTeamsInCard.has(tKey))return;
seenTeamsInCard.add(tKey);
if(!map.has(tKey)){{
map.set(tKey,{{key:tKey,team:tName,bktMap:new Map(),totalCards:0}});
}}
const tObj=map.get(tKey);
if(!tObj.bktMap.has(bt.bktId)){{
tObj.bktMap.set(bt.bktId,{{bktId:bt.bktId,bktLabel:bt.bktLabel,ord:bktOrder(bt.bktId),cards:[],seenSigs:new Set()}});
}}
const bGrp=tObj.bktMap.get(bt.bktId);
const teamLegs=legs.filter(x=>isMainTimeBatch(bt,x.startTs) && extractTeamsJs(x.title).some(tn=>tn.toLowerCase()===tKey));
if(!teamLegs.length)return;
const cardSig=teamLegs.map(x=>`${{x.title.toLowerCase()}}|${{Math.floor(x.startTs/60000)}}|${{x.pick.toLowerCase()}}`).join("||");
if(bGrp.seenSigs.has(cardSig))return;
bGrp.seenSigs.add(cardSig);
bGrp.cards.push({{
bktId:bt.bktId,
bktLabel:bt.bktLabel,
createdAt:bt.createdAt,
cardType:foldName(teamLegs.length),
legs:teamLegs,
bIdx:bIdx,
cIdx:cIdx
}});
tObj.totalCards+=1;
}});
}});
}});
}});
const list=[...map.values()].sort((a,b)=>a.team.localeCompare(b.team));
list.forEach(tObj=>{{
tObj.buckets=[...tObj.bktMap.values()].sort((a,b)=>a.ord-b.ord);
}});
return list;
}}

function renderCardsHtml(cards){{
return `<div class="swipe-row">`+cards.map((c,i)=>`
<div class="s-card">
<div class="s-hdr"><span class="s-type">${{c.type}}</span><span class="s-cnt">Card ${{i+1}}/${{cards.length}}</span></div>
${{c.legs.map(l=>`<div class="s-leg"><div class="s-mt">${{l.title}}</div><div class="s-sub">${{l.series}} [${{l.format||"Cricket"}}] • ${{fmtT(l.startTs)}}</div><div class="s-pick">${{l.pick}}</div></div>`).join("")}}
</div>`).join("")+`</div>`;
}}

function renderMergedTeamHtml(tObj){{
const bktsHtml=tObj.buckets.map(bGrp=>{{
const matchMap=new Map();
bGrp.cards.forEach(it=>{{
(it.legs||[]).forEach(l=>{{
const mKey=`${{l.title.toLowerCase()}}|${{Math.floor(l.startTs/60000)}}`;
if(!matchMap.has(mKey)){{
const pts=extractTeamsJs(l.title);
matchMap.set(mKey,{{title:l.title,series:l.series,format:l.format||"Cricket",startTs:l.startTs,t1:pts[0]||"Team 1",t2:pts[1]||"Team 2",picks:[],pickMap:new Map()}});
}}
const mObj=matchMap.get(mKey);
const pKey=l.pick.toLowerCase();
if(!mObj.pickMap.has(pKey)){{
const pObj={{text:l.pick,count:1,side:getPickSide(l.pick,mObj.t1,mObj.t2)}};
mObj.pickMap.set(pKey,pObj);
mObj.picks.push(pObj);
}}else{{
mObj.pickMap.get(pKey).count+=1;
}}
}});
}});
const cardsHtml=`<div class="stack-col">`+[...matchMap.values()].map(mObj=>{{
const p1=mObj.picks.filter(p=>p.side===1);
const p2=mObj.picks.filter(p=>p.side===2);
const p0=mObj.picks.filter(p=>p.side===0);
const fmtP=p=>`<div class="s-pick">${{p.text}}${{p.count>1?` (${{p.count}}x)`:""}}</div>`;
const leftHtml=p1.length?p1.map(fmtP).join(""):'<span class="s-sub">-</span>';
const rightHtml=p2.length?p2.map(fmtP).join(""):'<span class="s-sub">-</span>';
const sharedHtml=p0.length?`<div class="shared-row"><div class="split-hdr">Common / Shared</div><div class="clean-picks">${{p0.map(fmtP).join("")}}</div></div>`:"";
return `<div class="s-card">
<div class="s-mt">${{mObj.title}}</div>
<div class="s-sub">${{mObj.series}} [${{mObj.format}}] • ${{fmtT(mObj.startTs)}}</div>
<div class="split-grid">
<div class="split-col left"><div class="split-hdr">1 • ${{mObj.t1}}</div>${{leftHtml}}</div>
<div class="split-col"><div class="split-hdr">2 • ${{mObj.t2}}</div>${{rightHtml}}</div>
</div>
${{sharedHtml}}
</div>`;
}}).join("")+`</div>`;
return `<div class="bkt-sub"><div class="bkt-sub-hdr"><span class="grp-tag">${{bGrp.bktLabel}}</span><span class="s-cnt">${{bGrp.cards.length}} Cards</span></div>${{cardsHtml}}</div>`;
}}).join("");
return `<div class="batch-blk"><div class="batch-hdr"><span>${{tObj.team}}</span><span>Total ${{tObj.totalCards}} Cards</span></div>${{bktsHtml}}</div>`;
}}

function renderM2(now){{
const box=document.getElementById("m2Area");
if(!M2.enabled){{box.style.display="none";return;}}
checkExactTriggers(now);
const bkts=M2.time_buckets||[];
const tabsHtml=bkts.map(b=>`<button class="t-btn ${{(histMode==="none"&&curBkt===b.id)?"act":""}}" onclick="selBkt('${{b.id}}')">${{b.label}}</button>`).join("");
const histBtnHtml=`<button class="hist-btn ${{histMode==="batches"?"act":""}}" onclick="setHistMode('batches')">Saved Batches (${{savedBatches.length}})</button>`;
const mergeBtnHtml=`<button class="hist-btn ${{histMode==="merged"?"act":""}}" onclick="setHistMode('merged')">Team Cards</button>`;
let bodyHtml="";
if(histMode==="batches"){{
if(!savedBatches.length)bodyHtml=`<div class="empty">No saved batches yet.</div>`;
else bodyHtml=savedBatches.map((bt,idx)=>`<div class="batch-blk"><div class="batch-hdr"><span>${{bt.bktLabel}} • ${{bt.createdAt}}</span><button class="del-btn" onclick="delBatch(${{idx}})">Delete</button></div>${{renderCardsHtml(bt.cards)}}</div>`).join("");
}}else if(histMode==="merged"){{
const groups=getMergedByTeam();
if(!groups.length){{
bodyHtml=`<div class="empty">No saved cards to combine yet.</div>`;
}}else{{
if(selMatchKey!=="ALL" && !groups.some(g=>g.key===selMatchKey))selMatchKey="ALL";
const optsHtml=`<option value="ALL" ${{selMatchKey==="ALL"?"selected":""}}>All Teams (${{groups.length}})</option>`+groups.map(g=>`<option value="${{g.key.replace(/"/g,"&quot;")}}" ${{selMatchKey===g.key?"selected":""}}>${{g.team}} (${{g.totalCards}} Cards)</option>`).join("");
const shown=selMatchKey==="ALL"?groups:groups.filter(g=>g.key===selMatchKey);
bodyHtml=`<div class="grp-bar"><select class="grp-sel" onchange="setSelMatch(this.value)">${{optsHtml}}</select></div>`+shown.map(g=>renderMergedTeamHtml(g)).join("");
}}
}}else{{
const bkt=bkts.find(x=>x.id===curBkt)||bkts[0];
const bktBatches=savedBatches.filter(x=>x.bktId===bkt.id);
if(!bktBatches.length){{
bodyHtml=`<div class="empty">No batch triggered at exact ${{bkt.label}} (min ${{bkt.min_matches}} matches) yet.</div>`;
}}else{{
const latest=bktBatches[0];
bodyHtml=`<div class="batch-hdr"><span>Triggered: ${{latest.createdAt}}</span><span>${{latest.cards.length}} Cards</span></div>${{renderCardsHtml(latest.cards)}}`;
}}
}}
box.innerHTML=`<div class="m2-top"><div class="t-tabs">${{tabsHtml}}</div><div style="display:flex;gap:5px;flex-wrap:wrap">${{histBtnHtml}}${{mergeBtnHtml}}</div></div>${{bodyHtml}}`;
}}

function selBkt(id){{curBkt=id;histMode="none";render();}}
function setHistMode(mode){{histMode=(histMode===mode)?"none":mode;render();}}
function setSelMatch(k){{selMatchKey=k;render();}}
function delBatch(i){{const rm=savedBatches.splice(i,1);if(rm&&rm[0]&&rm[0].sig){{delSigs.add(rm[0].sig);localStorage.setItem("c_m2_del_sigs",JSON.stringify([...delSigs]));}}localStorage.setItem("c_m2_batches",JSON.stringify(savedBatches));render();}}
function togFav(id){{favs.has(id)?favs.delete(id):favs.add(id);localStorage.setItem("c_favs",JSON.stringify([...favs]));render();}}
function togFavMode(){{onlyFav=!onlyFav;document.getElementById("favBtn").classList.toggle("act",onlyFav);render();}}
function togPnl(id){{openP.has(id)?openP.delete(id):openP.add(id);render();}}
function togSec(sk){{colS.has(sk)?colS.delete(sk):colS.add(sk);render();}}
function togPill(k){{picks[k]?delete picks[k]:picks[k]=true;localStorage.setItem("c_picks",JSON.stringify(picks));render();}}

function renderSecs(mid,secs){{
return secs.map(s=>{{
const gc=s.cols===3?"g3":"g2",sk=`${{mid}}|${{s.name}}`,isC=colS.has(sk);
const ps=s.options.map(o=>{{const k=`${{mid}}|${{s.name}}|${{o}}`;return `<div class="pill ${{picks[k]?"sel":""}}" onclick="togPill('${{k.replace(/'/g,"\\'")}}')">${{o}}</div>`}}).join("");
return `<div class="msec ${{isC?"collapsed":""}}"><div class="mhdr" onclick="togSec('${{sk.replace(/'/g,"\\'")}}')"><span class="mttl">${{s.name}}</span><span class="marr">▲</span></div><div class="mbody"><div class="${{gc}}">${{ps}}</div></div></div>`;
}}).join("");
}}

function render(){{
const now=Date.now();
const clk=document.getElementById("liveClk");
if(clk)clk.innerText=`● ${{fmtT(now)}}`;
renderM2(now);
const act=MATCHES.filter(m=>m.startTs>now && (!onlyFav||favs.has(m.id)));
document.getElementById("cnt").innerText=act.length;
const el=document.getElementById("list");
if(!act.length){{el.innerHTML='<div class="empty">No matches available.</div>';return;}}
const showMkt=MKT.show_match_options_button!==false;
el.innerHTML=act.map(m=>{{
const isS=favs.has(m.id),isO=openP.has(m.id);
const allSecs=[...(MKT.shared_sections||[]),...((MKT.team_specific_sections&&MKT.team_specific_sections.team_1)||[]),...((MKT.team_specific_sections&&MKT.team_specific_sections.team_2)||[])];
const mBtnHtml=showMkt?`<button class="mbtn" onclick="togPnl('${{m.id}}')">${{isO?"Close ▲":"Match Options ▼"}}</button>`:"";
const pnl=(showMkt&&isO)?`<div class="mpnl open">${{renderSecs(m.id,allSecs)}}</div>`:"";
return `<div class="card"><div class="top-r"><span class="ser">${{m.series}}</span><div><span class="fmt ${{m.format}}">${{m.format}}</span><button class="star ${{isS?"on":""}}" onclick="togFav('${{m.id}}')">${{isS?"★":"☆"}}</button></div></div><div class="ttl">${{m.title}}</div><div class="tm">${{fmtT(m.startTs)}} • ${{fmtC(m.startTs-now)}}</div><div class="ftr"><a class="lnk" href="${{m.link}}" target="_blank">Details →</a>${{mBtnHtml}}</div>${{pnl}}</div>`;
}}).join("");
}}
render();
setInterval(()=>{{
const now=Date.now();
const clk=document.getElementById("liveClk");
if(clk)clk.innerText=`● ${{fmtT(now)}}`;
if(checkExactTriggers(now))renderM2(now);
if(!openP.size){{
const act=MATCHES.filter(m=>m.startTs>now && (!onlyFav||favs.has(m.id)));
document.querySelectorAll(".tm").forEach((el,i)=>{{if(act[i])el.innerText=`${{fmtT(act[i].startTs)}} • ${{fmtC(act[i].startTs-now)}}`;}});
}}
}},1000);
</script>
</body>
</html>"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html)

def main():
    cfg = load_filters()
    now_ms = int(time.time() * 1000)
    max_ms = now_ms + int(cfg.get("rule_1_upcoming_days", 7)) * 86400000
    matches, seen = [], set()
    src = cfg.get("rule_2_sources", {})
    if src.get("espn_daily_scoreboard", True): fetch_espn(matches, seen, now_ms, max_ms, cfg)
    urls = []
    if src.get("cricbuzz_schedule_pages", True):
        urls += ["https://www.cricbuzz.com/cricket-schedule/upcoming-series/" + x for x in ["all","international","domestic","league","women"]]
    if src.get("cricbuzz_upcoming_list", True):
        urls.append("https://www.cricbuzz.com/cricket-match/live-scores/upcoming-matches")
    if urls: fetch_cb(urls, matches, seen, now_ms, max_ms, cfg)
    if cfg.get("rule_5_sort_by_start_time", True):
        matches.sort(key=lambda x: x.get("startTs") or float("inf"))
    py_batches = process_auto_slips_py(matches, cfg, now_ms)
    build_html(matches, cfg, py_batches)

if __name__ == "__main__":
    main()
