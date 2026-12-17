"""NBA data from ESPN's public feeds: schedule+odds, box scores, injuries."""
import re
import sys
from datetime import date, datetime, timedelta

import common as C
import lineups as LU

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
POS_ORDER = ["G", "F", "C"]
METRICS = ["pts", "tpm", "reb", "ast", "pra"]
SHOW = 10          # rotation players shown per team
MAJOR_MIN = 18.0   # season minutes/game that makes an absence "major"


def norm_pos(abbr):
    a = (abbr or "F").upper()
    if a in ("PG", "SG", "G", "GF"):
        return "G"
    if a in ("C",):
        return "C"
    return "F"


def mdy(d):
    return f"{int(d[5:7])}/{int(d[8:10])}"


def season_start(today):
    year = today.year if today.month >= 9 else today.year - 1
    return date(year, 10, 1)


def ml_value(odds, side):
    """Moneyline as int or None, from either ESPN odds shape."""
    try:
        return int(odds["moneyline"][side]["close"]["odds"])
    except (KeyError, TypeError, ValueError):
        pass
    try:
        v = odds[f"{side}TeamOdds"]["moneyLine"]
        return int(v) if v is not None else None
    except (KeyError, TypeError, ValueError):
        return None


def parse_event(ev):
    comp = ev["competitions"][0]
    t = {c["homeAway"]: c for c in comp["competitors"]}
    if "home" not in t or "away" not in t:
        return None
    odds = (comp.get("odds") or [{}])[0]

    def rec(c):
        for r in c.get("records", []) or []:
            if r.get("type") == "total":
                return r.get("summary")
        return ""

    return {
        "id": ev["id"], "utc": ev["date"], "state": ev["status"]["type"]["state"],
        "stype": (ev.get("season") or {}).get("type"),
        "home": t["home"]["team"]["abbreviation"], "away": t["away"]["team"]["abbreviation"],
        "hname": t["home"]["team"].get("displayName", ""), "aname": t["away"]["team"].get("displayName", ""),
        "hrec": rec(t["home"]), "arec": rec(t["away"]),
        "total": odds.get("overUnder"), "spread": odds.get("details"),
        "hml": ml_value(odds, "home"), "aml": ml_value(odds, "away"),
        "hscore": t["home"].get("score"), "ascore": t["away"].get("score"),
    }


def et_parts(utc_iso):
    d = C.to_et(C.parse_utc(utc_iso))
    return d.strftime("%Y-%m-%d"), d.strftime("%H:%M")


def day_events(d, final_cache=True):
    """Parsed events for one ET date. Days before yesterday are immutable, so cached."""
    key = d.strftime("%Y%m%d")
    stale = d >= C.today_et() - timedelta(days=1)
    if final_cache and not stale:
        cached = C.cache_read("nba", "days", key + ".json")
        if cached is not None:
            return cached
    data = C.get_json(f"{ESPN}/scoreboard?dates={key}")
    evs = [e for e in (parse_event(x) for x in data.get("events", [])) if e]
    if not stale:
        C.cache_write(evs, "nba", "days", key + ".json")
    return evs


def parse_box(summary):
    """Compact player rows from an ESPN summary box score."""
    rows = []
    for tb in summary["boxscore"]["players"]:
        team = tb["team"]["abbreviation"]
        blk = tb["statistics"][0]
        names = blk["names"]
        ix = {n: i for i, n in enumerate(names)}
        for a in blk["athletes"]:
            ath = a["athlete"]
            stats = a.get("stats") or []
            if a.get("didNotPlay") or not stats:
                continue
            try:
                minutes = float(stats[ix["MIN"]])
            except (ValueError, KeyError):
                continue
            if minutes <= 0:
                continue
            tpm = int(str(stats[ix["3PT"]]).split("-")[0]) if "3PT" in ix else 0
            pts, reb, ast = (int(stats[ix[k]]) for k in ("PTS", "REB", "AST"))
            rows.append({
                "id": str(ath["id"]), "n": ath.get("displayName", ""),
                "pos": norm_pos((ath.get("position") or {}).get("abbreviation")),
                "team": team, "st": 1 if a.get("starter") else 0,
                "min": minutes, "pts": pts, "tpm": tpm, "reb": reb, "ast": ast,
            })
    return rows


def parse_first(summary):
    """First made field goal (scorer, team) and who won the opening tip, from play-by-play.
    Returns {} when the feed has no plays."""
    ids = {}
    for tb in summary["boxscore"]["players"]:
        ids[str(tb["team"].get("id"))] = tb["team"]["abbreviation"]
    plays = sorted(summary.get("plays") or [], key=lambda p: int(p.get("sequenceNumber") or 0))
    out = {}
    for p in plays:
        txt = (p.get("type") or {}).get("text", "")
        if "tip" not in out and txt == "Jumpball" and (p.get("team") or {}).get("id"):
            out["tip"] = ids.get(str(p["team"]["id"]), "")
        if "fb" not in out and p.get("scoringPlay") and "Free Throw" not in txt and p.get("participants"):
            out["fb"] = str(p["participants"][0]["athlete"]["id"])
            out["ft"] = ids.get(str((p.get("team") or {}).get("id")), "")
        if "fb" in out and "tip" in out:
            break
    return out


def load_game(ev):
    """(rows, first) for one finished game. One download feeds both caches."""
    rows = C.cache_read("nba", "box", ev["id"] + ".json")
    first = C.cache_read("nba", "first", ev["id"] + ".json")
    if rows is None or first is None:
        summ = C.get_json(f"{ESPN}/summary?event={ev['id']}")
        if rows is None:
            rows = parse_box(summ)
            C.cache_write(rows, "nba", "box", ev["id"] + ".json")
        first = parse_first(summ)
        C.cache_write(first, "nba", "first", ev["id"] + ".json")
    return rows, first


def box_for(ev):
    return load_game(ev)[0]


def athlete_id_from_links(ath):
    for l in ath.get("links", []) or []:
        m = re.search(r"/id/(\d+)", l.get("href", ""))
        if m:
            return m.group(1)
    return None


def load_injuries(name_to_abbrev):
    """{athlete_id: (status, note)} plus team abbreviation."""
    out = {}
    try:
        data = C.get_json(f"{ESPN}/injuries")
        for t in data.get("injuries", []):
            ab = name_to_abbrev.get(t.get("displayName"))
            for i in t.get("injuries", []):
                aid = athlete_id_from_links(i.get("athlete", {}))
                if aid:
                    out[aid] = (i.get("status", ""), (i.get("shortComment") or "")[:120], ab)
    except Exception as exc:
        print(f"warning: NBA injuries unavailable ({exc})", file=sys.stderr)
    return out


def season_label(today):
    yr = today.year if today.month >= 9 else today.year - 1
    return f"{yr}-{(yr + 1) % 100:02d}"


def build(today=None):
    today = today or C.today_et()
    start = season_start(today)
    days = [start + timedelta(days=i) for i in range((today - start).days + 1)]

    def one(d):
        try:
            return day_events(d)
        except Exception as exc:
            print(f"warning: NBA scoreboard {d} failed: {exc}", file=sys.stderr)
            return []

    all_events = [e for evs in C.pmap(one, days) for e in evs]
    regular = [e for e in all_events if e["stype"] in (2, None)]
    finals = [e for e in regular if e["state"] == "post"]
    slate = [e for e in all_events if et_parts(e["utc"])[0] == today.strftime("%Y-%m-%d")]
    if not slate:
        return None
    for e in finals:
        e["date"], e["tm"] = et_parts(e["utc"])
    finals.sort(key=lambda e: e["utc"])

    def box(e):
        try:
            return (e,) + load_game(e)
        except Exception as exc:
            print(f"warning: NBA box {e['id']} failed: {exc}", file=sys.stderr)
            return e, None, None

    todo = sum(1 for e in finals if C.cache_read("nba", "box", e["id"] + ".json") is None
               or C.cache_read("nba", "first", e["id"] + ".json") is None)
    print(f"NBA: {len(finals)} finished games, {todo} to download (first run is the slow one)...", file=sys.stderr)
    res = [r for r in C.pmap(box, finals) if r[1]]
    boxes = [(e, rows) for e, rows, _ in res]
    firsts = {e["id"]: f for e, _, f in res if f}
    print(f"NBA: first-basket data for {sum(1 for f in firsts.values() if f.get('fb'))}/{len(boxes)} games", file=sys.stderr)
    try:
        confirmed = LU.fetch()
    except Exception as exc:
        print(f"lineups skipped: {exc}")
        confirmed = {}
    return aggregate(slate, finals, boxes, today, firsts, confirmed)


def aggregate(slate, finals, boxes, today, firsts=None, confirmed=None):
    firsts = firsts or {}
    name_to_ab = {}
    for e in finals + slate:
        name_to_ab[e["hname"]] = e["home"]
        name_to_ab[e["aname"]] = e["away"]

    team_games = {}          # team -> [(date, opp, eid)]
    for e in finals:
        team_games.setdefault(e["home"], []).append((e["date"], e["away"], e["id"]))
        team_games.setdefault(e["away"], []).append((e["date"], e["home"], e["id"]))
    for t in team_games:
        team_games[t].sort()

    players, allowed, gp = {}, {}, {}
    for e, rows in boxes:
        sides = {e["home"]: e["away"], e["away"]: e["home"]}
        for t in sides:
            gp[t] = gp.get(t, 0) + 1
        agg = {}
        for r in rows:
            p = players.setdefault(r["id"], {"id": r["id"], "n": r["n"], "pos": r["pos"], "team": r["team"],
                                             "log": {}, "last_date": ""})
            p["log"][e["id"]] = r
            if e["date"] >= p["last_date"]:
                p["last_date"], p["team"], p["pos"] = e["date"], r["team"], r["pos"]
            opp = sides.get(r["team"])
            if opp is None:
                continue
            a = agg.setdefault((opp, r["pos"]), dict.fromkeys(METRICS, 0))
            for m in ("pts", "tpm", "reb", "ast"):
                a[m] += r[m]
            a["pra"] += r["pts"] + r["reb"] + r["ast"]
        for (opp, pos), a in agg.items():
            tot = allowed.setdefault((opp, pos), dict.fromkeys(METRICS, 0))
            for m in METRICS:
                tot[m] += a[m]

    teams = sorted(gp)
    ranks = {t: {pos: {} for pos in POS_ORDER} for t in teams}
    for pos in POS_ORDER:
        for m in METRICS:
            vals = {t: allowed.get((t, pos), {}).get(m, 0) / gp[t] for t in teams}
            for t, rk in C.rank_teams(vals).items():
                ranks[t][pos][m] = rk

    fb_count, tsf, ttip, tn = {}, {}, {}, {}
    for e, _rows in boxes:
        f = firsts.get(e["id"]) or {}
        if not f.get("fb"):
            continue
        fb_count[f["fb"]] = fb_count.get(f["fb"], 0) + 1
        for t in (e["home"], e["away"]):
            tn[t] = tn.get(t, 0) + 1
        tsf[f["ft"]] = tsf.get(f["ft"], 0) + 1
        if f.get("tip"):
            ttip[f["tip"]] = ttip.get(f["tip"], 0) + 1

    by_id = {e["id"]: e for e in finals}
    opp_of = {}
    for e in slate:
        opp_of[e["home"]], opp_of[e["away"]] = e["away"], e["home"]

    inj = load_injuries(name_to_ab)
    slate.sort(key=lambda e: e["utc"])
    slate_teams = sorted({t for e in slate for t in (e["home"], e["away"])})
    out_players, out_outs = {}, {}
    for t in slate_teams:
        tg = team_games.get(t, [])
        last5 = tg[-5:]
        last_eid = tg[-1][2] if tg else None
        roster = [p for p in players.values() if p["team"] == t]
        blobs, outs = [], []
        for p in roster:
            played = [p["log"][eid] for _, _, eid in tg if eid in p["log"]]
            if len(played) < 3:
                continue
            season_min = C.avg(r["min"] for r in played)
            status, note, _ = inj.get(p["id"], ("", "", None))
            blob = player_blob(p, tg, last5, played, season_min, status, note, last_eid)
            blob["fb"] = fb_count.get(p["id"], 0)
            blob["vs"] = vs_rows(p, tg, opp_of.get(t), by_id, t)
            idx = [i for i, (_, _, eid) in enumerate(tg) if eid in p["log"]]
            blob["missed"] = len(tg) - 1 - idx[-1] if idx else 99      # team games since he last played
            if status == "Out" and season_min >= MAJOR_MIN:
                outs.append(blob)
            elif blob["l5n"] > 0:
                blobs.append(blob)
        # projected starting five: most starts in the team's last 5 games (Out players are
        # already excluded), then started last game, then season start rate, then minutes
        def start_key(b):
            # rate among games he actually played in the last 5 (a player just back from
            # injury isn't penalized for the games he missed), then started-last-game
            rows = [r for r in b["l5r"] if not r.get("x")]
            rate = sum(r.get("st", 0) for r in rows) / len(rows) if rows else 0
            season = b["starts"] / max(b["g"], 1)
            # blend recent and season start rates so a rested regular (or a one-game spot
            # starter) isn't over- or under-rated
            return (round(0.6 * rate + 0.4 * season, 2), rows[-1].get("st", 0) if rows else 0,
                    season, b["l5"]["min"])
        res = LU.resolve((confirmed or {}).get(LU.canon(t)), blobs)
        ids = {str(i) for i in res["ids"]} if res else set()
        pool = [b for b in blobs if b["l5"]["min"] >= 10 or str(b["id"]) in ids]
        pool.sort(key=start_key, reverse=True)
        starters = pool[:5]
        if res:
            starters = [b for b in pool if str(b["id"]) in ids]
            for b in starters:
                if res["conf"]:
                    b["cf"] = 1
                if res["slots"].get(b["id"]) or res["slots"].get(str(b["id"])):
                    b["slot"] = res["slots"].get(b["id"]) or res["slots"].get(str(b["id"]))
        for b in pool:
            b["ps"] = 1 if any(b is s for s in starters) else 0
        if res and any(b.get("slot") for b in starters):
            order = {"PG": 0, "SG": 1, "SF": 2, "PF": 3, "C": 4, "G": 0, "F": 3}
            starters.sort(key=lambda b: order.get(b.get("slot"), 5))
        else:
            starters.sort(key=lambda b: b["l5"]["min"], reverse=True)
        bench = sorted([b for b in pool if not any(b is x for x in starters)], key=lambda b: b["l5"]["min"], reverse=True)
        out_players[t] = (starters + bench)[:SHOW]
        outs.sort(key=lambda b: b["min"], reverse=True)
        for b in outs:
            b.pop("l5r", None)
        out_outs[t] = outs

    # slot matchups: starter vs the opposing starter at the same lineup slot (PG/SG/SF/PF/C).
    # SIZE G < F < C; a smaller defender is a possible advantage, a bigger one a tougher matchup.
    SIZE = {"G": 0, "F": 1, "C": 2}
    SLOT_GRP = {"PG": "G", "SG": "G", "SF": "F", "PF": "F", "C": "C"}
    for plist in out_players.values():           # defence ranks use the slot's group (PG/SG=G, SF/PF=F, C=C)
        for p in plist:
            if p.get("ps") and p.get("slot") in SLOT_GRP:
                p["rg"] = SLOT_GRP[p["slot"]]
    for e in slate:
        for a, b in ((e["home"], e["away"]), (e["away"], e["home"])):
            opp = {x["slot"]: x for x in out_players.get(b, []) if x.get("ps") and x.get("slot")}
            for p in out_players.get(a, []):
                o = opp.get(p.get("slot")) if p.get("ps") else None
                if o and o.get("pos") in SIZE and p.get("pos") in SIZE and o["pos"] != p["pos"]:
                    p["mm"] = {"o": o["n"], "t": o["pos"], "s": p["slot"]}

    rest = C.rest_days(finals, slate, et_parts)
    games = []
    for e in slate:
        met = [f for f in finals if {f["home"], f["away"]} == {e["home"], e["away"]}]
        d, tm = et_parts(e["utc"])
        games.append({
            "id": e["id"], "day": d, "time": tm, "state": e["state"],
            "away": e["away"], "home": e["home"], "arec": e["arec"], "hrec": e["hrec"],
            "total": e["total"], "aml": e["aml"], "hml": e["hml"], "spread": e["spread"], "div": False,
            "rest": {side: rest.get(e[side]) for side in ("away", "home")},
            "prior": [f"{f['date']}: {f['away']} {f['ascore']}-{f['hscore']} {f['home']}" for f in met],
            "fbx": {side: {"sf": [tsf.get(e[side], 0), tn.get(e[side], 0)],
                           "tip": [ttip.get(e[side], 0), tn.get(e[side], 0)]} for side in ("away", "home")}
                   if tn else None,
        })
    return {
        "sport": "NBA", "season": season_label(today),
        "week": today.strftime("%b %-d"), "through": finals[-1]["date"] if finals else "",
        "injuries": bool(inj), "n": len(teams), "pos_order": POS_ORDER, "metrics": METRICS,
        "games": games, "ranks": {t: ranks[t] for t in slate_teams if t in ranks},
        "players": out_players, "outs": out_outs,
    }


def result_text(e, team):
    """'W 112-104' from the given team's side; '' if the score is missing."""
    try:
        us, them = (int(e["hscore"]), int(e["ascore"])) if team == e["home"] else (int(e["ascore"]), int(e["hscore"]))
    except (TypeError, ValueError):
        return ""
    return f"{'W' if us > them else 'L'} {us}-{them}"


def vs_rows(p, tg, opp, by_id, team):
    """This player's line in each earlier meeting of his team with tonight's opponent (most recent 4)."""
    out = []
    for d, o, eid in tg:
        if o != opp:
            continue
        r = p["log"].get(eid)
        base = {"d": mdy(d), "o": o, "r": result_text(by_id[eid], team)}
        if not r:
            out.append(dict(base, x=1))
        else:
            out.append(dict(base, st=r["st"], s=[round(r["min"]), r["pts"], r["tpm"], r["reb"], r["ast"],
                                                 r["pts"] + r["reb"] + r["ast"]]))
    return out[-4:]


def player_blob(p, tg, last5, played, season_min, status, note, last_eid):
    g = len(played)
    seas = {m: C.r1(C.avg(r[m] for r in played)) for m in ("min", "pts", "tpm", "reb", "ast")}
    seas["pra"] = C.r1(C.avg(r["pts"] + r["reb"] + r["ast"] for r in played))
    rows, l5played = [], []
    for d, opp, eid in last5:
        r = p["log"].get(eid)
        if not r:
            rows.append({"d": mdy(d), "o": opp, "x": 1})
        else:
            l5played.append(r)
            rows.append({"d": mdy(d), "o": opp, "st": r["st"],
                         "s": [round(r["min"]), r["pts"], r["tpm"], r["reb"], r["ast"],
                               r["pts"] + r["reb"] + r["ast"]]})
    l5 = {m: C.r1(C.avg(r[m] for r in l5played)) for m in ("min", "pts", "tpm", "reb", "ast")}
    l5["pra"] = C.r1(C.avg(r["pts"] + r["reb"] + r["ast"] for r in l5played))
    appearances = [p["log"][eid] for _, _, eid in tg if eid in p["log"]]
    td3 = lambda r: r["pts"] >= 10 and r["reb"] >= 10 and r["ast"] >= 10
    tags = []
    last3 = appearances[-3:]
    prior = appearances[:-3]
    if len(last3) == 3 and all(r["st"] for r in last3) and len(prior) >= 3 and C.avg(r["st"] for r in prior) <= 0.34:
        tags.append("NEW STARTER")
    if l5played and l5["min"] - season_min >= 3.5:
        tags.append(f"MIN +{C.r1(l5['min'] - season_min)}")
    back = bool(last_eid) and last_eid not in p["log"] and status not in ("Out",)
    return {
        "id": p["id"], "n": p["n"], "pos": p["pos"], "g": g, "starts": sum(r["st"] for r in appearances),
        "min": seas["min"], "pts": seas["pts"], "tpm": seas["tpm"], "reb": seas["reb"],
        "ast": seas["ast"], "pra": seas["pra"],
        "td3": sum(1 for r in appearances if td3(r)), "td3_l5": sum(1 for r in l5played if td3(r)), "l5": l5, "l5n": len(l5played), "l5r": rows,
        "tags": tags, "back": back, "lastp": (p["last_date"] or "")[5:],
        "st": status, "inj": note,
    }
