"""NHL data: official NHL API for schedule + box scores, ESPN for odds + injuries."""
import re
import sys
import unicodedata
from datetime import date, datetime, timedelta

import common as C
from nba_data import et_parts, parse_event

NHL = "https://api-web.nhle.com/v1"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl"
POS_ORDER = ["C", "L", "R", "D"]
METRICS = ["sog", "g", "a", "pts"]
SHOW_F, SHOW_D = 8, 4
MIN_GP = 5
ESPN_TO_NHL = {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL"}


def ab(espn_abbrev):
    return ESPN_TO_NHL.get(espn_abbrev, espn_abbrev)


def pos_group(code):
    c = (code or "").upper()
    if c.startswith("C"):
        return "C"
    if c.startswith("D"):
        return "D"
    return "L" if c.startswith("L") else "R"


def toi_secs(s):
    try:
        m, sec = str(s).split(":")
        return int(m) * 60 + int(sec)
    except Exception:
        return 0


def mmss(secs):
    return f"{int(secs) // 60}:{int(secs) % 60:02d}"


def name_key(full):
    """'Roger McQueen' / 'R. McQueen' -> 'r mcqueen' (accents stripped)."""
    s = unicodedata.normalize("NFKD", full or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z ]", " ", s).split()
    return f"{s[0][0]} {s[-1]}" if s else ""


def mdy(d):
    return f"{int(d[5:7])}/{int(d[8:10])}"


def season_games(today):
    """All regular-season games so far, walking the NHL schedule week by week."""
    first = C.get_json(f"{NHL}/schedule/{today.strftime('%Y-%m-%d')}")
    start = first.get("regularSeasonStartDate") or f"{today.year if today.month >= 8 else today.year - 1}-10-01"
    cur, seen, games = start, set(), []
    while cur and cur <= today.strftime("%Y-%m-%d"):
        wk = C.get_json(f"{NHL}/schedule/{cur}")
        for w in wk.get("gameWeek", []):
            for g in w.get("games", []):
                if g.get("gameType") == 2 and g["id"] not in seen:
                    seen.add(g["id"])
                    off = g.get("easternUTCOffset", "-05:00")
                    utc = datetime.fromisoformat(g["startTimeUTC"].replace("Z", "+00:00"))
                    sign = -1 if off.startswith("-") else 1
                    hh, mm = int(off[1:3]), int(off[4:6])
                    local = utc + sign * timedelta(hours=hh, minutes=mm)
                    games.append({"id": str(g["id"]), "state": g["gameState"], "date": local.strftime("%Y-%m-%d"),
                                  "utc": g["startTimeUTC"], "away": g["awayTeam"]["abbrev"], "home": g["homeTeam"]["abbrev"],
                                  "ascore": g["awayTeam"].get("score"), "hscore": g["homeTeam"].get("score")})
        nxt = wk.get("nextStartDate")
        if not nxt or nxt <= cur:
            break
        cur = nxt
    return games


def parse_box(box):
    rows = []
    for side in ("awayTeam", "homeTeam"):
        team = box[side]["abbrev"]
        for grp in ("forwards", "defense"):
            for p in box["playerByGameStats"][side].get(grp, []):
                toi = toi_secs(p.get("toi"))
                if toi <= 0:
                    continue
                rows.append({"id": str(p["playerId"]), "n": p["name"]["default"], "pos": p["position"], "team": team,
                             "g": p.get("goals", 0), "a": p.get("assists", 0), "p": p.get("points", 0),
                             "sog": p.get("sog", 0), "toi": toi, "ppg": p.get("powerPlayGoals", 0)})
    return rows


def box_for(game):
    cached = C.cache_read("nhl", "box", game["id"] + ".json")
    if cached is not None:
        return cached
    rows = parse_box(C.get_json(f"{NHL}/gamecenter/{game['id']}/boxscore"))
    C.cache_write(rows, "nhl", "box", game["id"] + ".json")
    return rows


def team_code(x):
    if isinstance(x, dict):
        x = x.get("default", "")
    return x or ""


def parse_first_goal(landing):
    """First goal of the game from the NHL landing page's scoring summary. {} if 0-0 / unavailable."""
    for per in (landing.get("summary") or {}).get("scoring") or []:
        for g in per.get("goals") or []:
            pid = g.get("playerId")
            if pid:
                return {"fg": str(pid), "ft": team_code(g.get("teamAbbrev")),
                        "per": (per.get("periodDescriptor") or {}).get("number"),
                        "t": g.get("timeInPeriod", "")}
    return {}


_sample_saved = []


def first_for(game):
    cached = C.cache_read("nhl", "first", game["id"] + ".json")
    if cached is not None:
        return cached
    data = C.get_json(f"{NHL}/gamecenter/{game['id']}/landing")
    if not _sample_saved:       # one raw copy so the format can be checked later
        _sample_saved.append(1)
        try:
            C.cache_write(data, "samples", "nhl_landing_sample.json")
        except Exception:
            pass
    first = parse_first_goal(data)
    C.cache_write(first, "nhl", "first", game["id"] + ".json")
    return first


def load_injuries():
    """{(team_abbrev, name_key): (status, note)}"""
    out = {}
    try:
        stand = C.get_json(f"{NHL}/standings/now")
        name_to_ab = {r["teamName"]["default"]: r["teamAbbrev"]["default"] for r in stand["standings"]}
        data = C.get_json(f"{ESPN}/injuries")
        for t in data.get("injuries", []):
            team = name_to_ab.get(t.get("displayName"))
            if not team:
                continue
            for i in t.get("injuries", []):
                a = i.get("athlete", {})
                out[(team, name_key(a.get("displayName", "")))] = (i.get("status", ""), (i.get("shortComment") or "")[:120])
    except Exception as exc:
        print(f"warning: NHL injuries unavailable ({exc})", file=sys.stderr)
    return out


def build(today=None):
    today = today or C.today_et()
    try:
        sb = C.get_json(f"{ESPN}/scoreboard?dates={today.strftime('%Y%m%d')}")
    except Exception as exc:
        print(f"NHL scoreboard failed: {exc}", file=sys.stderr)
        return None
    slate = [e for e in (parse_event(x) for x in sb.get("events", [])) if e]
    if not slate:
        return None
    for e in slate:
        e["home"], e["away"] = ab(e["home"]), ab(e["away"])
    games = season_games(today)
    finals = [g for g in games if g["state"] in ("OFF", "FINAL")]

    def box(g):
        try:
            return g, box_for(g)
        except Exception as exc:
            print(f"warning: NHL box {g['id']} failed: {exc}", file=sys.stderr)
            return g, None

    todo = sum(1 for g in finals if C.cache_read("nhl", "box", g["id"] + ".json") is None)
    print(f"NHL: {len(finals)} finished games, {todo} box scores to download...", file=sys.stderr)
    boxes = [(g, r) for g, r in C.pmap(box, finals) if r]

    tally = {"ok": 0, "bad": 0}

    def fg(g):
        if tally["bad"] >= 8 and tally["ok"] == 0:      # endpoint is down; don't wait through 447 retries
            return g["id"], None
        try:
            r = first_for(g)
            tally["ok"] += 1
            return g["id"], r
        except Exception:
            tally["bad"] += 1
            return g["id"], None

    firsts = {gid: f for gid, f in C.pmap(fg, [g for g, _ in boxes]) if f is not None}
    print(f"NHL: first-goal data for {sum(1 for f in firsts.values() if f.get('fg'))}/{len(boxes)} games"
          + ("" if firsts else "  (feed unavailable; 1st-goal looks will be empty)"), file=sys.stderr)
    try:
        import lineups as LU
        lu = LU.fetch_nhl()
    except Exception as exc:
        print(f"NHL lineups skipped: {exc}", file=sys.stderr)
        lu = {}
    try:
        import nhl_special
        sp = nhl_special.fetch(today)
    except Exception as exc:
        print(f"NHL special teams skipped: {exc}", file=sys.stderr)
        sp = {}
    return aggregate(slate, finals, boxes, load_injuries(), today, firsts, lu, sp)


def season_label(today):
    yr = today.year if today.month >= 8 else today.year - 1
    return f"{yr}-{(yr + 1) % 100:02d}"


def result_text(e, team):
    try:
        us, them = (int(e["hscore"]), int(e["ascore"])) if team == e["home"] else (int(e["ascore"]), int(e["hscore"]))
    except (TypeError, ValueError):
        return ""
    return f"{'W' if us > them else 'L'} {us}-{them}"


def vs_rows(p, tg, opp, by_id, team):
    """This player's line in each earlier meeting of his team with tonight's opponent (most recent 4)."""
    out = []
    for d, o, gid in tg:
        if o != opp:
            continue
        r = p["log"].get(gid)
        base = {"d": mdy(d), "o": o, "r": result_text(by_id[gid], team)}
        out.append(dict(base, x=1) if not r else dict(base, s=[mmss(r["toi"]), r["sog"], r["g"], r["a"], r["p"]]))
    return out[-4:]


def aggregate(slate, finals, boxes, inj, today, firsts=None, lu=None, sp=None):
    firsts = firsts or {}
    lu = lu or {}
    sp = sp or {}
    finals = sorted(finals, key=lambda g: g["utc"])
    team_games, gp = {}, {}
    box_by_id = {g["id"]: (g, rows) for g, rows in boxes}
    for g in finals:
        team_games.setdefault(g["home"], []).append((g["date"], g["away"], g["id"]))
        team_games.setdefault(g["away"], []).append((g["date"], g["home"], g["id"]))
    for t in team_games:
        team_games[t].sort()

    players, allowed = {}, {}
    for g, rows in boxes:
        opp_of = {g["home"]: g["away"], g["away"]: g["home"]}
        for t in opp_of:
            gp[t] = gp.get(t, 0) + 1
        for r in rows:
            p = players.setdefault(r["id"], {"id": r["id"], "n": r["n"], "pos": r["pos"], "team": r["team"],
                                             "log": {}, "last_date": ""})
            p["log"][g["id"]] = r
            if g["date"] >= p["last_date"]:
                p["last_date"], p["team"], p["pos"] = g["date"], r["team"], r["pos"]
            opp = opp_of.get(r["team"])
            if opp is None:
                continue
            a = allowed.setdefault((opp, pos_group(r["pos"])), dict.fromkeys(METRICS, 0))
            a["sog"] += r["sog"]; a["g"] += r["g"]; a["a"] += r["a"]; a["pts"] += r["p"]

    teams = sorted(gp)
    ranks = {t: {pos: {} for pos in POS_ORDER} for t in teams}
    for pos in POS_ORDER:
        for m in METRICS:
            vals = {t: allowed.get((t, pos), {}).get(m, 0) / gp[t] for t in teams}
            for t, rk in C.rank_teams(vals).items():
                ranks[t][pos][m] = rk

    fg_count, tsf, tcf, tfn = {}, {}, {}, {}
    for g, _rows in boxes:
        f = firsts.get(g["id"]) or {}
        if not f.get("fg"):
            continue
        fg_count[f["fg"]] = fg_count.get(f["fg"], 0) + 1
        for t in (g["home"], g["away"]):
            tfn[t] = tfn.get(t, 0) + 1
            if t == f["ft"]:
                tsf[t] = tsf.get(t, 0) + 1
            else:
                tcf[t] = tcf.get(t, 0) + 1

    by_id = {e["id"]: e for e in finals}
    opp_of = {}
    for e in slate:
        opp_of[e["home"]], opp_of[e["away"]] = e["away"], e["home"]
    slate.sort(key=lambda e: e["utc"])
    slate_teams = sorted({t for e in slate for t in (e["home"], e["away"])})
    out_players, out_outs = {}, {}
    for t in slate_teams:
        tg = team_games.get(t, [])
        last_gid = tg[-1][2] if tg else None
        skaters = []
        for p in (x for x in players.values() if x["team"] == t):
            played = [p["log"][gid] for _, _, gid in tg if gid in p["log"]]
            if len(played) < MIN_GP:
                continue
            status, note = inj.get((t, name_key(p["n"])), ("", ""))
            skaters.append((p, played, status, note))
        skaters.sort(key=lambda x: sum(r["p"] for r in x[1]) / len(x[1]), reverse=True)
        major = {id(x[0]) for x in skaters[:10]}
        blobs, outs = [], []
        for p, played, status, note in skaters:
            blob = player_blob(p, tg, played, status, note, last_gid)
            blob["fg"] = fg_count.get(p["id"], 0)
            blob["vs"] = vs_rows(p, tg, opp_of.get(t), by_id, t)
            idx = [i for i, (_, _, gid) in enumerate(tg) if gid in p["log"]]
            blob["missed"] = len(tg) - 1 - idx[-1] if idx else 99
            if status in ("Out", "Injured Reserve", "Suspension"):
                if id(p) in major:
                    blob.pop("l5r", None)
                    outs.append(blob)
            elif blob["l5n"] > 0:
                blobs.append(blob)
        # ice time decides who is shown and the order: current usage (last-5 TOI) first
        fwd = sorted([b for b in blobs if b["pos"] != "D"], key=lambda b: b["l5s"], reverse=True)[:SHOW_F]
        dfn = sorted([b for b in blobs if b["pos"] == "D"], key=lambda b: b["l5s"], reverse=True)[:SHOW_D]
        out_players[t] = fwd + dfn
        try:
            pp = (lu.get(t) or {}).get("pp") or {}
            for b in out_players[t]:
                k = name_key(b["n"])
                for u in (1, 2):
                    if k in [name_key(x) for x in pp.get(u, [])]:
                        b["pp"] = u
                        break
        except Exception:
            pass
        out_outs[t] = outs

    rest = C.rest_days(finals, slate, et_parts)
    out_games = []
    for e in slate:
        met = [f for f in finals if {f["home"], f["away"]} == {e["home"], e["away"]}]
        d, tm = et_parts(e["utc"])
        out_games.append({
            "id": e["id"], "day": d, "time": tm, "state": e["state"],
            "away": e["away"], "home": e["home"], "arec": e["arec"], "hrec": e["hrec"],
            "total": e["total"], "aml": e["aml"], "hml": e["hml"], "spread": e["spread"], "div": False,
            "prior": [f"{f['date']}: {f['away']} {f['ascore']}-{f['hscore']} {f['home']}" for f in met],
            "gl": {side: goalie_entry(lu[e[side]], sp) for side in ("away", "home") if (lu.get(e[side]) or {}).get("g")} or None,
            "sp": pp_sides(e, sp),
            "rest": {side: rest.get(e[side]) for side in ("away", "home")},
            "fgx": {side: {"sf": [tsf.get(e[side], 0), tfn.get(e[side], 0)],
                           "cf": [tcf.get(e[side], 0), tfn.get(e[side], 0)]} for side in ("away", "home")}
                   if tfn else None,
        })
    return {
        "sport": "NHL", "season": season_label(today), "week": today.strftime("%b %-d"),
        "through": finals[-1]["date"] if finals else "", "injuries": bool(inj), "n": len(teams),
        "gn": sp.get("gn") or 0, "tn": sp.get("tn") or 0,
        "pos_order": POS_ORDER, "metrics": METRICS, "games": out_games,
        "ranks": {t: ranks[t] for t in slate_teams if t in ranks}, "players": out_players, "outs": out_outs,
    }


def pp_sides(e, sp):
    t = sp.get("teams") or {}
    a, h = t.get(e["away"]), t.get(e["home"])
    if not (a and h):
        return None
    import nhl_special
    tn = sp.get("tn") or 32
    a, h = dict(a), dict(h)
    a["score"], h["score"] = nhl_special.pp_score(a, h, tn), nhl_special.pp_score(h, a, tn)
    return {"away": a, "home": h}


def goalie_entry(ent, sp):
    out = {"n": ent["g"], "cf": bool(ent.get("gc"))}
    try:
        import nhl_special
        st = (sp.get("goalies") or {}).get(nhl_special.nm(ent["g"]))
        if st:
            out.update({"sv": st["sv"], "svr": st["svr"], "spg": st["spg"], "spr": st["spr"]})
    except Exception:
        pass
    return out


def player_blob(p, tg, played, status, note, last_gid):
    g = len(played)
    goals = sum(r["g"] for r in played)
    sog = sum(r["sog"] for r in played)
    last5 = tg[-5:]
    rows, l5played = [], []
    for d, opp, gid in last5:
        r = p["log"].get(gid)
        if not r:
            rows.append({"d": mdy(d), "o": opp, "x": 1})
        else:
            l5played.append(r)
            rows.append({"d": mdy(d), "o": opp, "s": [mmss(r["toi"]), r["sog"], r["g"], r["a"], r["p"]]})
    n5 = len(l5played)
    l5 = {"toi": mmss(C.avg(r["toi"] for r in l5played)) if n5 else "–",
          "sog": C.r1(C.avg(r["sog"] for r in l5played)), "g": C.r1(C.avg(r["g"] for r in l5played)),
          "a": C.r1(C.avg(r["a"] for r in l5played)), "pts": C.r1(C.avg(r["p"] for r in l5played))}
    season_toi = C.avg(r["toi"] for r in played)
    tags = []
    if n5 and C.avg(r["toi"] for r in l5played) - season_toi >= 120:
        tags.append(f"TOI +{mmss(C.avg(r['toi'] for r in l5played) - season_toi)}")
    back = bool(last_gid) and last_gid not in p["log"] and status not in ("Out", "Injured Reserve", "Suspension")
    return {
        "id": p["id"], "n": p["n"], "pos": p["pos"], "pg": pos_group(p["pos"]), "g": g,
        "sog": C.r1(sog / g), "gpg": C.r1(goals / g), "apg": C.r1(sum(r["a"] for r in played) / g),
        "pts": C.r1(sum(r["p"] for r in played) / g), "goals": goals,
        "pts_tot": sum(r["p"] for r in played),
        "sh": round(100 * goals / sog) if sog else 0,
        "ppg": sum(r["ppg"] for r in played),
        "ht": sum(1 for r in played if r["g"] >= 3), "g2": sum(1 for r in played if r["g"] >= 2),
        "toi": mmss(season_toi), "toi_s": round(season_toi), "l5s": round(C.avg(r["toi"] for r in l5played)) if n5 else 0,
        "l5": l5, "l5n": n5, "l5r": rows,
        "tags": tags, "back": back, "lastp": (p["last_date"] or "")[5:], "st": status, "inj": note,
    }
