import re, json, time, requests
from datetime import datetime, timedelta, timezone
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0.0.0 Safari/537.36"}

def load_filters():
    try:
        with open("filters.json", "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def map_alias(s, aliases):
    if not s: return "Cricket"
    sl = s.strip().lower()
    for k, v in aliases.items():
        if k.lower() in sl: return v
    return s.strip()

def get_teams(title):
    c = re.sub(r"\(.*?\)", "", title).strip()
    p = re.split(r"\s+(?:vs|v)\s+", c, maxsplit=1, flags=re.I)
    return (p[0].strip(), p[1].strip()) if len(p) == 2 else ("Team 1", "Team 2")

def norm_key(title):
    c = re.sub(r"\(.*?\)", "", title.lower())
    c = re.sub(r"[^a-z0-9\s]", " ", c)
    return re.sub(r"\s+", " ", re.sub(r"\b(vs|v|and)\b", "vs", c)).strip()

def add_match(matches, seen, item, now_ms, max_ms, cfg):
    ts = item.get("startTs")
    if not ts or (cfg.get("rule_3_auto_remove_started", True) and ts <= now_ms) or ts > max_ms:
        return
    title = item.get("title", "").strip()
    if not title: return
    raw_s = item.get("series", "").strip()
    series = map_alias(raw_s, cfg.get("rule_8_series_aliases", {}))
    item["series"] = series

    ex = cfg.get("rule_7_extra_filters", {})
    txt = f"{title} {raw_s} {series}".lower()
    if any(k.lower() in txt for k in ex.get("exclude_keywords", []) if k.strip()): return
    inc = [k.lower() for k in ex.get("include_only_keywords", []) if k.strip()]
    if inc and not any(k in txt for k in inc): return

    key = f"{norm_key(title)}_{int(ts // 43200000)}"
    if cfg.get("rule_4_remove_duplicates", True):
        if key in seen: return
        seen.add(key)

    t1, t2 = get_teams(title)
    item.update({"id": key, "team1": t1, "team2": t2})
    matches.append(item)

def parse_espn_ev(ev, def_s, matches, seen, now_ms, max_ms, cfg):
    if not isinstance(ev, dict): return
    st = ev.get("status", {})
    if isinstance(st, dict):
        t = st.get("type", {})
        if t.get("completed") or str(t.get("state", "")).lower() in ("in", "post", "live", "final"): return
    elif str(st).lower() in ("in", "post", "live", "final"): return

    ts = None
    if ev.get("date"):
        try: ts = int(datetime.fromisoformat(str(ev["date"]).replace("Z", "+00:00")).timestamp() * 1000)
        except Exception: pass
    title = str(ev.get("name") or ev.get("shortName") or "").strip()
    lg = ev.get("league", {})
    series = str(lg.get("name", def_s)) if isinstance(lg, dict) else def_s
    links = ev.get("links", [])
    link = links[0].get("href") if isinstance(links, list) and links and isinstance(links[0], dict) else str(ev.get("link") or "https://www.espncricinfo.com/live-cricket-match-schedule-fixtures")
    add_match(matches, seen, {"source": "ESPNcricinfo", "series": series, "title": title, "startTs": ts, "link": link}, now_ms, max_ms, cfg)

def fetch_espn(matches, seen, now_ms, max_ms, cfg):
    days = int(cfg.get("rule_1_upcoming_days", 7))
    base = datetime.now(timezone.utc)
    try:
        r = requests.get("https://site.api.espn.com/apis/personalized/v2/scoreboard/header?sport=cricket&region=in&tz=Asia/Dhaka", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            for sp in r.json().get("sports", []):
                for lg in sp.get("leagues", []):
                    for ev in lg.get("events", []):
                        parse_espn_ev(ev, lg.get("name", "ESPN Cricket"), matches, seen, now_ms, max_ms, cfg)
    except Exception: pass

    for i in range(days + 1):
        dt = (base + timedelta(days=i)).strftime("%Y%m%d")
        try:
            r = requests.get(f"https://site.web.api.espn.com/apis/site/v2/sports/cricket/scorepanel?dates={dt}", headers=HEADERS, timeout=15)
            if r.status_code == 200:
                for sc in r.json().get("scores", []):
                    lgs = sc.get("leagues", [])
                    ln = lgs[0].get("name", "ESPN Cricket") if lgs and isinstance(lgs[0], dict) else "ESPN Cricket"
                    for ev in sc.get("events", []):
                        parse_espn_ev(ev, ln, matches, seen, now_ms, max_ms, cfg)
        except Exception: pass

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
                title = f"{n1} vs {n2}" + (f" ({desc})" if desc else "")
                link = f"https://www.cricbuzz.com/live-cricket-scores/{mid}" if mid else "https://www.cricbuzz.com/cricket-schedule/upcoming-series/all"
                add_match(matches, seen, {"source": "Cricbuzz", "series": mi.get("seriesName") or cur_s, "title": title, "startTs": ts, "link": link}, now_ms, max_ms, cfg)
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

def build_html(matches, cfg):
    tz_off = cfg.get("rule_6_timezone_offset_hours", 6)
    tz_lbl = cfg.get("rule_6_timezone_label", "BST")
    now_str = datetime.now(timezone(timedelta(hours=tz_off))).strftime("%d %b, %I:%M %p")
    days = cfg.get("rule_1_upcoming_days", 7)
    fav_en = "true" if cfg.get("rule_9_favorites_enabled", True) else "false"
    mkts = json.dumps(cfg.get("rule_10_match_markets", {}), ensure_ascii=False)
    m2 = json.dumps(cfg.get("mission_2_auto_slip", {}), ensure_ascii=False)
    m_json = json.dumps(matches, ensure_ascii=False)

    html = f"""<!DOCTYPE html><html lang="bn"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><meta http-equiv="refresh" content="300"><title>ক্রিকেট ম্যাচ শিডিউল</title><style>
*{{box-sizing:border-box}}body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#fff;color:#111827;margin:0;padding:12px}}
.hdr{{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #e5e7eb;padding-bottom:8px;margin-bottom:10px}}
h1{{font-size:15px;margin:0}}.sync{{font-size:11px;color:#16a34a;font-weight:600}}
.fbtn{{font-size:11px;font-weight:700;padding:4px 8px;border-radius:6px;border:1px solid #d1d5db;background:#fff;cursor:pointer}}.fbtn.act{{background:#fef3c7;border-color:#f59e0b;color:#b45309}}
.m2-box{{background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;padding:10px;margin-bottom:12px}}
.t-tabs{{display:flex;gap:6px;overflow-x:auto;margin-bottom:8px}}.t-tab{{padding:5px 10px;font-size:11px;font-weight:700;border:1px solid #cbd5e1;border-radius:6px;background:#fff;cursor:pointer;white-space:nowrap}}.t-tab.act{{background:#0f172a;color:#fff;border-color:#0f172a}}
.slips{{display:flex;gap:8px;overflow-x:auto;scroll-snap-type:x mandatory;padding-bottom:4px}}
.slip{{min-width:86%;max-width:86%;scroll-snap-align:start;background:#fff;border:1px solid #94a3b8;border-radius:8px;padding:10px}}
.s-hdr{{display:flex;justify-content:space-between;font-size:12px;font-weight:700;border-bottom:1px solid #e2e8f0;padding-bottom:6px;margin-bottom:6px;color:#0f172a}}
.s-item{{padding:6px 0;border-bottom:1px dashed #e2e8f0;font-size:12px}}.s-item:last-child{{border-bottom:none}}
.s-pick{{display:inline-block;margin-top:3px;background:#111827;color:#fff;font-size:10px;font-weight:600;padding:3px 7px;border-radius:4px}}
.card{{border:1px solid #e5e7eb;border-radius:8px;padding:11px;margin-bottom:9px}}
.top{{display:flex;justify-content:space-between;align-items:center;margin-bottom:4px}}.ser{{font-size:11px;font-weight:600;color:#0369a1}}
.src{{font-size:10px;color:#6b7280;background:#f3f4f6;padding:2px 6px;border-radius:4px}}.star{{background:none;border:none;font-size:18px;cursor:pointer;color:#9ca3af;padding:0 2px}}.star.on{{color:#f59e0b}}
.ttl{{font-size:14px;font-weight:700;margin:3px 0 5px}}.tm{{font-size:12px;color:#b45309;font-weight:600;margin-bottom:7px}}
.ft{{display:flex;justify-content:space-between;align-items:center}}.lnk{{font-size:12px;color:#2563eb;text-decoration:none;font-weight:600}}
.mbtn{{font-size:11px;font-weight:700;padding:4px 9px;border-radius:6px;border:1px solid #d1d5db;background:#f9fafb;cursor:pointer}}
.mpnl{{display:none;margin-top:9px;padding-top:9px;border-top:2px solid #111827}}.mpnl.op{{display:block}}
.ttabs{{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-bottom:9px}}.ttab{{padding:6px;font-size:11px;font-weight:700;border:1px solid #d1d5db;border-radius:6px;background:#f3f4f6;cursor:pointer}}.ttab.act{{background:#111827;color:#fff}}
.msec{{border-bottom:1px solid #1f2937;padding-bottom:8px;margin-bottom:8px}}.mttl{{font-size:12px;font-weight:700;margin-bottom:6px}}
.g2{{display:grid;grid-template-columns:1fr 1fr;gap:5px}}.g3{{display:grid;grid-template-columns:1fr 1fr 1fr;gap:5px}}
.pill{{background:#f3f4f6;border:1px solid #e5e7eb;border-radius:5px;padding:6px 4px;font-size:10px;font-weight:600;text-align:center;cursor:pointer}}.pill.sel{{background:#111827;color:#fff}}
.emp{{text-align:center;color:#6b7280;font-size:13px;padding:12px}}
</style></head><body>
<div class="hdr"><h1>আগামী {days} দিনের ম্যাচ (<span id="cnt">0</span>)</h1><div style="display:flex;gap:6px;align-items:center">
{"<button id='fb' class='fbtn' onclick='tFavF()'>★ ফেভারিট</button>" if cfg.get("rule_9_favorites_enabled", True) else ""}
<span class="sync">● {now_str} {tz_lbl}</span></div></div>
<div id="m2"></div><div id="list"></div>
<script>
const M={m_json},MK={mkts},M2={m2},TZO={tz_off}*3600000,TZL="{tz_lbl}",AR={"true" if cfg.get("rule_3_auto_remove_started", True) else "false"},FE={fav_en};
let favs=new Set(JSON.parse(localStorage.getItem("cf")||"[]")),onlyF=false,opP=new Set(),tTab={{}},picks=JSON.parse(localStorage.getItem("cp")||"{{}}"),curB="4h";
const fNames={{5:"5-fold accumulator",4:"4-fold accumulator",3:"Treble",2:"Double"}};

function shuf(a){{let b=[...a];for(let i=b.length-1;i>0;i--){{let j=Math.floor(Math.random()*(i+1));[b[i],b[j]]=[b[j],b[i]];}}return b;}}
function randPick(m){{
  let tKey=Math.random()<0.5?"team_1":"team_2",tName=tKey==="team_1"?m.team1:m.team2;
  let pool=[...(MK.shared_sections||[]),...((MK.team_specific_sections&&MK.team_specific_sections[tKey])||[])];
  if(!pool.length)return tName;
  let sec=pool[Math.floor(Math.random()*pool.length)],opt=sec.options[Math.floor(Math.random()*sec.options.length)];
  return `${{tName}} • ${{sec.name}}: ${{opt}}`;
}}

function getSlips(bucket, validMatches){{
  let mins=bucket.min_hours*3600000, maxs=bucket.max_hours*3600000, now=Date.now();
  let pool=validMatches.filter(m=>{{let d=m.startTs-now; return d>mins && d<=maxs;}});
  if(pool.length < bucket.min_matches) return null;
  let sig=pool.map(x=>x.id).sort().join(",");
  let store=JSON.parse(localStorage.getItem("m2_slips_v1")||"{{}}");
  if(store[bucket.id] && store[bucket.id].sig===sig) return store[bucket.id].cards;

  let seq=M2.accumulator_sequence||[5,4,3,2,5,4,3];
  let cards=[];
  for(let f of seq){{
    let take=Math.min(f, pool.length);
    let chosen=shuf(pool).slice(0, take);
    cards.push({{fold:f, label:fNames[take]||(take+"-fold"), items:chosen.map(m=>({{id:m.id,title:m.title,series:m.series,startTs:m.startTs,pick:randPick(m)}}))}});
  }}
  store[bucket.id]={{sig:sig, cards:cards}};
  localStorage.setItem("m2_slips_v1", JSON.stringify(store));
  return cards;
}}

function tFav(id){{favs.has(id)?favs.delete(id):favs.add(id);localStorage.setItem("cf",JSON.stringify([...favs]));render();}}
function tFavF(){{onlyF=!onlyF;document.getElementById("fb")?.classList.toggle("act",onlyF);render();}}
function tPnl(id){{opP.has(id)?opP.delete(id):opP.add(id);render();}}
function sTab(id,k){{tTab[id]=k;render();}}
function tPil(k){{picks[k]?delete picks[k]:picks[k]=1;localStorage.setItem("cp",JSON.stringify(picks));render();}}
function sBkt(id){{curB=id;render();}}

function fBST(ts){{let d=new Date(ts+TZO),ms=["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"],h=d.getUTCHours(),ap=h>=12?"PM":"AM";h=h%12||12;return `${{String(d.getUTCDate()).padStart(2,"0")}} ${{ms[d.getUTCMonth()]}}, ${{String(h).padStart(2,"0")}}:${{String(d.getUTCMinutes()).padStart(2,"0")}} ${{ap}} ${{TZL}}`;}}
function fCD(df){{let tm=Math.floor(df/60000);if(tm<60)return `বাকি: ${{tm}}মি ${{Math.floor((df%60000)/1000)}}সে`;let h=Math.floor(tm/60),rm=tm%60;if(h<24)return `বাকি: ${{h}}ঘ ${{rm}}মি`;return `বাকি: ${{Math.floor(h/24)}}দিন ${{h%24}}ঘ`;}}

function rM2(valid){{
  let el=document.getElementById("m2");
  if(!M2.enabled||!M2.time_buckets){{el.innerHTML="";return;}}
  let tabs=M2.time_buckets.map(b=>`<button class="t-tab ${{curB===b.id?"act":""}}" onclick="sBkt('${{b.id}}')">${{b.label}}</button>`).join("");
  let bObj=M2.time_buckets.find(b=>b.id===curB)||M2.time_buckets[0];
  let cards=getSlips(bObj, valid);
  let body=!cards?`<div class="emp">${{bObj.label}} রেঞ্জে সর্বনিম্ন ${{bObj.min_matches}}টি ম্যাচ নেই।</div>`:`<div class="slips">${{cards.map((c,i)=>`<div class="slip"><div class="s-hdr"><span>${{c.label}}</span><span>কার্ড ${{i+1}}/${{cards.length}}</span></div>${{c.items.map(it=>`<div class="s-item"><b>${{it.title}}</b><div style="font-size:10px;color:#475569">${{it.series}} • ${{fBST(it.startTs)}}</div><span class="s-pick">${{it.pick}}</span></div>`).join("")}}</div>`).join("")}}</div>`;
  el.innerHTML=`<div class="m2-box"><div class="t-tabs">${{tabs}}</div>${{body}}</div>`;
}}

function rSecs(mid,tk,secs){{return secs.map(s=>`<div class="msec"><div class="mttl">${{s.name}}</div><div class="${{s.cols===3?"g3":"g2"}}">${{s.options.map(o=>{{let k=`${{mid}}|${{tk}}|${{s.name}}|${{o}}`;return `<div class="pill ${{picks[k]?"sel":""}}" onclick="tPil('${{k.replace(/'/g,"\\'")}}')">${{o}}</div>`;}}).join("")}}</div></div>`).join("");}}

function render(){{
  let now=Date.now(),valid=M.filter(m=>m.startTs&&(!AR||m.startTs>now));
  rM2(valid);
  let shown=valid.filter(m=>!onlyF||favs.has(m.id));
  document.getElementById("cnt").innerText=shown.length;
  let lEl=document.getElementById("list");
  if(!shown.length){{lEl.innerHTML='<div class="emp">কোনো ম্যাচ নেই।</div>';return;}}
  lEl.innerHTML=shown.map(m=>{{
    let isS=favs.has(m.id),isO=opP.has(m.id),ct=tTab[m.id]||"team_1";
    let pnl=(MK.enabled&&isO)?`<div class="mpnl op"><div class="ttabs"><button class="ttab ${{ct==="team_1"?"act":""}}" onclick="sTab('${{m.id}}','team_1')">Team 1: ${{m.team1}}</button><button class="ttab ${{ct==="team_2"?"act":""}}" onclick="sTab('${{m.id}}','team_2')">Team 2: ${{m.team2}}</button></div>${{rSecs(m.id,ct,MK.shared_sections||[])}}${{rSecs(m.id,ct,(MK.team_specific_sections&&MK.team_specific_sections[ct])||[])}}</div>`:"";
    return `<div class="card"><div class="top"><span class="ser">${{m.series}}</span><div><span class="src">${{m.source}}</span>${{FE?`<button class="star ${{isS?"on":""}}" onclick="tFav('${{m.id}}')">${{isS?"★":"☆"}}</button>`:""}}</div></div><div class="ttl">${{m.title}}</div><div class="tm">${{fBST(m.startTs)}} • ${{fCD(m.startTs-now)}}</div><div class="ft"><a class="lnk" href="${{m.link}}" target="_blank">বিস্তারিত →</a>${{MK.enabled?`<button class="mbtn" onclick="tPnl('${{m.id}}')">${{isO?"বন্ধ করুন ▲":"ম্যাচ অপশন ▼"}}</button>`:""}}</div>${{pnl}}</div>`;
  }}).join("");
}}
render();setInterval(()=>{{if(!opP.size)render();}},1000);
</script></body></html>"""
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
        urls += ["https://www.cricbuzz.com/cricket-schedule/upcoming-series/" + x for x in ("all","international","domestic","league","women")]
    if src.get("cricbuzz_upcoming_list", True):
        urls.append("https://www.cricbuzz.com/cricket-match/live-scores/upcoming-matches")
    if urls: fetch_cb(urls, matches, seen, now_ms, max_ms, cfg)
    if cfg.get("rule_5_sort_by_start_time", True): matches.sort(key=lambda x: x.get("startTs") or float("inf"))
    build_html(matches, cfg)

if __name__ == "__main__":
    main()
