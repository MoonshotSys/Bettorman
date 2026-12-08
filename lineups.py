"""NBA starters for the lineup panel. Sources, best first:
  1. NBA.com live boxscore (starters + slots) - often 403 from cloud servers
  2. RotoWire lineups page: per team five starters with PG/SG/SF/PF/C slots, flagged Confirmed or Expected
  3. ESPN core roster `starter` flag (confirmed, but no slots) - set only ~15-25 min before tip
fetch() -> {canonical team code: {"nba": [(key, slot)], "rw": {"st": [(key, slot)], "conf": bool}, "espn": [ids]}}
resolve() turns that into starters for one team's player blobs. Never raises; any failure = stay projected."""
import html as _html
import re
import unicodedata
import urllib.request

import common as C

CDN = "https://cdn.nba.com/static/json/liveData"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events"
RW_URL = "https://www.rotowire.com/basketball/nba-lineups.php"
NBA_HDR = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
           "Referer": "https://www.nba.com/", "Origin": "https://www.nba.com", "Accept": "application/json, text/plain, */*",
           "Accept-Language": "en-US,en;q=0.9"}
CANON = {"GS": "GSW", "NY": "NYK", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX", "BKN": "BKN", "BRK": "BKN", "CHO": "CHA"}
SLOTS = ("PG", "SG", "SF", "PF", "C")


def canon(t):
    t = (t or "").upper()
    return CANON.get(t, t)


def nm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


def parse_rotowire(page):
    """-> {team: {"st": [(nm(full name), slot)], "conf": bool}} from RotoWire's lineup cards."""
    out = {}
    for box in page.split('<div class="lineup__box">')[1:]:
        abbrs = [canon(a) for a in re.findall(r'class="lineup__abbr">([A-Za-z]+)<', box)[:2]]
        lists = re.split(r'<ul class="lineup__list is-(?:visit|home)">', box)[1:3]
        if len(abbrs) != 2 or len(lists) != 2:
            continue
        for tri, ul in zip(abbrs, lists):
            conf = "lineup__status is-confirmed" in ul
            st = []
            for pos, name in re.findall(r'class="lineup__pos"\s*>\s*([A-Z]{1,2})\s*</div>\s*<a title="([^"]+)"', ul):
                st.append((nm(_html.unescape(name)), pos))
                if len(st) == 5:
                    break
            if len(st) == 5 and all(p in SLOTS for _, p in st):
                out[tri] = {"st": st, "conf": conf}
    return out


def fetch_rotowire(out):
    try:
        rq = urllib.request.Request(RW_URL, headers=NBA_HDR)
        page = urllib.request.urlopen(rq, timeout=25).read().decode("utf-8", "ignore")
        for tri, v in parse_rotowire(page).items():
            out.setdefault(tri, {})["rw"] = v
    except Exception as exc:
        print(f"lineups: RotoWire unavailable: {exc}")


def fetch_nba(out):
    try:
        sb = C.get_json(f"{CDN}/scoreboard/todaysScoreboard_00.json", retries=1, timeout=20, headers=NBA_HDR)
    except Exception as exc:
        print(f"lineups: NBA.com unavailable: {str(exc)[:80]}")
        return
    for g in sb.get("scoreboard", {}).get("games", []):
        if g.get("gameStatus") == 3:
            continue
        try:
            box = C.get_json(f"{CDN}/boxscore/boxscore_{g['gameId']}.json", retries=1, timeout=20, headers=NBA_HDR)["game"]
        except Exception:
            continue
        for side in ("homeTeam", "awayTeam"):
            t = box.get(side, {})
            st = [(nm(p.get("name") or (p.get("firstName", "") + p.get("familyName", ""))), (p.get("position") or "").upper())
                  for p in t.get("players", []) if str(p.get("starter")) == "1"]
            if len(st) == 5 and all(p in SLOTS for _, p in st):
                out.setdefault(canon(t.get("teamTricode")), {})["nba"] = st


def fetch_espn(out):
    try:
        day = C.today_et().strftime("%Y%m%d")
        sb = C.get_json(f"{ESPN}/scoreboard?dates={day}", retries=2, timeout=20)
    except Exception as exc:
        print(f"lineups: ESPN scoreboard unavailable: {exc}")
        return
    for e in sb.get("events", []):
        if e["status"]["type"]["state"] == "post":
            continue
        for t in e["competitions"][0]["competitors"]:
            try:
                r = C.get_json(f"{CORE}/{e['id']}/competitions/{e['id']}/competitors/{t['id']}/roster", retries=1, timeout=20)
            except Exception:
                continue
            st = [str(x["playerId"]) for x in r.get("entries", []) if x.get("starter")]
            if len(st) == 5:
                out.setdefault(canon(t["team"]["abbreviation"]), {})["espn"] = st


def fetch():
    out = {}
    fetch_nba(out)
    fetch_rotowire(out)
    fetch_espn(out)
    n = lambda k: sum(1 for v in out.values() if k in v)
    print(f"lineups: NBA.com {n('nba')} teams, RotoWire {n('rw')} ({sum(1 for v in out.values() if v.get('rw', {}).get('conf'))} confirmed), ESPN {n('espn')}")
    return out


def resolve(entry, blobs):
    """-> {"starters": [blob x5], "conf": bool, "slots": {id: slot}} or None when the five can't all be matched."""
    if not entry:
        return None

    def match(keys):
        hit = {}
        for b in blobs:
            k = nm(b["n"])
            if k in keys:
                hit[b["id"]] = keys[k]
        return hit if len(hit) == 5 else None

    byid = {str(b["id"]): b for b in blobs}
    if entry.get("nba"):
        h = match(dict(entry["nba"]))
        if h:
            return {"ids": list(h), "conf": True, "slots": h}
    rw = entry.get("rw")
    rwh = match(dict(rw["st"])) if rw else None
    if rwh and rw["conf"]:
        return {"ids": list(rwh), "conf": True, "slots": rwh}
    if entry.get("espn") and all(i in byid for i in entry["espn"]):
        ids = entry["espn"]
        # ESPN confirms who starts; borrow RotoWire's slots only if it lists the same five
        slots = rwh if rwh and set(map(str, rwh)) == set(ids) else {}
        return {"ids": ids, "conf": True, "slots": slots}
    if rwh:                                   # RotoWire's expected lineup: better than guessing from minutes
        return {"ids": list(rwh), "conf": False, "slots": rwh}
    return None


NHL_URL = "https://www.rotowire.com/hockey/nhl-lineups.php"
NHL_FIX = {"UTH": "UTA", "TB": "TBL", "NJ": "NJD", "SJ": "SJS", "LA": "LAK", "WAS": "WSH", "VEG": "VGK",
           "MON": "MTL", "WIN": "WPG", "CLB": "CBJ"}


def parse_rotowire_nhl(page):
    """-> {team: {"g": goalie full name, "gc": confirmed bool, "pp": {1: [nm..], 2: [nm..]}}}"""
    out = {}
    for box in page.split('<div class="lineup__box">')[1:]:
        abbrs = [NHL_FIX.get(a.upper(), a.upper()) for a in re.findall(r'class="lineup__abbr">([A-Za-z]+)<', box)[:2]]
        lists = re.split(r'<ul class="lineup__list is-(?:visit|home)">', box)[1:3]
        if len(abbrs) != 2 or len(lists) != 2:
            continue
        for tri, ul in zip(abbrs, lists):
            ent = {"pp": {}}
            m = re.search(r'lineup__player-highlight-name">\s*<a[^>]*>([^<]+)</a>', ul)
            if m:
                ent["g"] = _html.unescape(m.group(1)).strip()
                ent["gc"] = "is-confirmed" in ul.split("lineup__title")[0]
            for k in (1, 2):
                mm = re.search(r'POWER PLAY #%d</li>(.*?)(?=<li class="lineup__title|$)' % k, ul, re.S)
                if mm:
                    names = re.findall(r'<a title="([^"]+)"', mm.group(1))
                    if names:
                        ent["pp"][k] = [_html.unescape(n) for n in names[:5]]
            if ent.get("g") or ent["pp"]:
                out[tri] = ent
    return out


def fetch_nhl():
    try:
        rq = urllib.request.Request(NHL_URL, headers=NBA_HDR)
        page = urllib.request.urlopen(rq, timeout=25).read().decode("utf-8", "ignore")
        return parse_rotowire_nhl(page)
    except Exception as exc:
        print(f"lineups: RotoWire NHL unavailable: {exc}")
        return {}
