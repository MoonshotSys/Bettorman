"""Best Looks: ranked top-5 lists per sport, built once here; the page only displays them.

A "look" is a ranking, not a probability. Each candidate is scored by a few factors; every
factor is turned into a percentile among that day's candidates (so no factor dominates by
scale) and combined with fixed weights. Each row carries 'why' lines with the raw numbers.
"Over average" always means over the player's own season average, not a sportsbook line.
"""

TOP = 5
KEEP = 15        # rows stored per list; the page shows the top 5 among the games chosen with the time slider


def f1(x):
    return f"{x:.1f}"


def sgn(x):
    return f"{x:+.1f}"


def pcts(vals):
    """Percentile 0..1 for each value (ties share the average rank); None stays None."""
    idx = [i for i, v in enumerate(vals) if v is not None]
    n = len(idx)
    out = [None] * len(vals)
    if n == 0:
        return out
    if n == 1:
        out[idx[0]] = 0.5
        return out
    srt = sorted(idx, key=lambda i: vals[i])
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[srt[j + 1]] == vals[srt[i]]:
            j += 1
        for k in range(i, j + 1):
            out[srt[k]] = ((i + j) / 2) / (n - 1)
        i = j + 1
    return out


STEP_W = 0.20


def step_map(D, sport):
    """(team, player id) -> 1.0 UP / 0.7 ABOVE / 0.5 NEXT, plus the why-line, from the stepping-up card."""
    out = {}
    for gr in stepup(D, sport):
        for c in gr["cands"]:
            val = {"UP": 1.0, "ABOVE": 0.7, "NEXT": 0.5}.get(c["tag"], 0)
            key = (gr["team"], c["id"])
            if val > out.get(key, (0, ""))[0]:
                out[key] = (val, f"Stepping up ({c['tag']}): {gr['out']['n']} is {gr['out']['st'] or 'out'} - " + c["why"][0])
    return out


def rank(cands, comps):
    """Order candidates by weighted percentile score, best first."""
    if not cands:
        return []
    cols = [(w, pcts([fn(c) for c in cands])) for w, fn in comps]
    scored = []
    for i, c in enumerate(cands):
        num = den = 0.0
        for w, col in cols:
            if col[i] is not None:
                num += w * col[i]
                den += w
        scored.append((num / den if den else 0, c["p"]["n"], c))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [c for _, _, c in scored]


def row(c, hl, why):
    p = c["p"]
    return {"id": p["id"], "n": p["n"], "pos": p["pos"], "team": c["team"], "opp": c["opp"],
            "gid": c["gid"], "hl": hl, "why": why}


_STEP = {}          # set per sport in make(): (team, player id) -> (value, why-line)


def _stepval(c):
    return _STEP.get((c["team"], c["p"]["id"]), (0, ""))[0]


def section(key, title, sub, cands, comps, hl, why, top=KEEP, empty=None):
    comps = list(comps) + [(STEP_W, _stepval), (CTX_W["total"], ctx_total), (CTX_W["fav"], ctx_fav), (CTX_W["rest"], ctx_rest)]

    def why2(c):
        lines = list(why(c)) + ctx_why(c)
        s = _STEP.get((c["team"], c["p"]["id"]))
        if s and s[0] > 0:
            lines.append(s[1])
        return lines
    ranked = rank(cands, comps)[:top]
    return {"k": key, "title": title, "sub": sub + " Plus game total, favourite, rest, and a boost for teammates stepping up after an injury.",
            "rows": [row(c, hl(c), why2(c)) for c in ranked],
            "empty": empty or "Nothing qualifies in today's games."}


def team_map(D):
    m = {}
    for g in D["games"]:
        m[g["away"]] = (g["home"], g)
        m[g["home"]] = (g["away"], g)
    return m


def pool_of(D, grp_key):
    tm = team_map(D)
    pool = []
    for t, ps in (D.get("players") or {}).items():
        if t not in tm:
            continue
        opp, g = tm[t]
        for p in ps:
            pool.append({"p": p, "team": t, "opp": opp, "gid": g["id"], "grp": p[grp_key], "g": g})
    return pool


def matchup(D, c, metric):
    r = ((D["ranks"].get(c["opp"]) or {}).get(c["grp"]) or {}).get(metric)
    return r


def mu_val(D, metric):
    N = D.get("n") or 32

    def fn(c):
        r = matchup(D, c, metric)
        return None if r is None else (r - 1) / max(N - 1, 1)
    return fn


def mu_why(D, c, metric, label):
    r = matchup(D, c, metric)
    N = D.get("n") or 32
    return f"Opponent {c['opp']} rank vs {c['grp']} for {label}: {r}/{N} ({N} = weakest defense)" if r else None


# ---- game context: total, favourite, rest. Added to every list by section() ---------------------------
CTX_W = {"total": 0.12, "fav": 0.10, "rest": 0.05}


def _num(x):
    try:
        return float(str(x).replace("+", ""))
    except (TypeError, ValueError):
        return None


def _imp(ml):
    ml = _num(ml)
    if ml is None or ml == 0:
        return None
    return 100 / (ml + 100) if ml > 0 else -ml / (-ml + 100)


def win_prob(c):
    g = c["g"]
    a, h = _imp(g.get("aml")), _imp(g.get("hml"))
    if a is None or h is None:
        return None
    p = (a if c["team"] == g["away"] else h) / (a + h)
    return p


def ctx_total(c):
    return _num(c["g"].get("total"))


def ctx_fav(c):
    return win_prob(c)


def ctx_rest(c):
    r = c["g"].get("rest") or {}
    mine = r.get("away" if c["team"] == c["g"]["away"] else "home")
    theirs = r.get("home" if c["team"] == c["g"]["away"] else "away")
    if mine is None or theirs is None:
        return None
    return 0.5 + (0.35 if theirs == 0 else 0) - (0.35 if mine == 0 else 0)


def ctx_why(c):
    out = []
    t, p = ctx_total(c), win_prob(c)
    if t is not None:
        out.append(f"Game total {t:g}" + (f"; {c['team']} {'favored' if p >= 0.5 else 'underdog'} ({round(100 * p)}% implied win)" if p is not None else ""))
    elif p is not None:
        out.append(f"{c['team']} {'favored' if p >= 0.5 else 'underdog'} ({round(100 * p)}% implied win)")
    r = c["g"].get("rest") or {}
    mine = r.get("away" if c["team"] == c["g"]["away"] else "home")
    theirs = r.get("home" if c["team"] == c["g"]["away"] else "away")
    if mine == 0:
        out.append(f"{c['team']} is on a back-to-back (played yesterday)")
    if theirs == 0:
        out.append(f"{c['opp']} is on a back-to-back (played yesterday)")
    return out


def names_out(D, team):
    return [o["n"] for o in (D.get("outs") or {}).get(team, [])]


def clean(lst):
    return [x for x in lst if x]


# ------------------------------------------------------------------ NBA
NBA_OVER = [("pts", "Points", "PTS", 8.0), ("tpm", "3-pointers", "3PM", 1.0),
            ("ast", "Assists", "AST", 2.0), ("reb", "Rebounds", "REB", 3.5)]


def nba(D):
    pool = pool_of(D, "pos")
    vac = {t: sum(o["min"] for o in os) for t, os in (D.get("outs") or {}).items()}
    secs = []

    # triple double (points / rebounds / assists only; steals and blocks aren't in the feed)
    def cl(p):
        return sorted(min(p[m] / 10, 1) for m in ("pts", "reb", "ast"))
    cands = [c for c in pool if c["p"]["min"] >= 20 and (c["p"]["td3"] > 0 or cl(c["p"])[1] >= 0.7)]
    secs.append(section(
        "td3", "Triple-double looks",
        "Games with 10+ pts, reb and ast (steals/blocks not tracked here), plus how close the averages are.",
        cands,
        [(0.18, lambda c: c["p"]["td3"] / max(c["p"]["g"], 1)),
         (0.12, lambda c: c["p"]["td3_l5"] / max(c["p"]["l5n"], 1)),
         (0.35, lambda c: sum(min(c["p"]["l5"][m] / 10, 1) for m in ("pts", "reb", "ast")) / 3),
         (0.15, lambda c: c["p"]["min"]),
         (0.20, lambda c: (mu_val(D, "pra")(c)))],
        lambda c: f"{c['p']['td3']} TD3 in {c['p']['g']} g",
        lambda c: [f"Triple-doubles (P/R/A): {c['p']['td3']} in {c['p']['g']} games, {c['p']['td3_l5']} in last {c['p']['l5n']}",
                   f"Last 5 avg: {f1(c['p']['l5']['pts'])} pts / {f1(c['p']['l5']['reb'])} reb / {f1(c['p']['l5']['ast'])} ast",
                   f"Season avg: {f1(c['p']['pts'])} / {f1(c['p']['reb'])} / {f1(c['p']['ast'])} in {f1(c['p']['min'])} min"]))

    for m, title, lbl, floor in NBA_OVER:
        cands = [c for c in pool if c["p"]["min"] >= 15 and c["p"][m] >= floor and c["p"]["l5n"] >= 3]
        secs.append(section(
            m, f"{title} over average",
            f"Last-5 {lbl} vs season average, opponent weakness, minutes trend and minutes vacated by injuries.",
            cands,
            [(0.25, lambda c, m=m: (c["p"]["l5"][m] - c["p"][m]) / c["p"][m]),
             (0.40, mu_val(D, m)),
             (0.10, lambda c: (c["p"]["l5"]["min"] - c["p"]["min"]) / max(c["p"]["min"], 1)),
             (0.10, lambda c: vac.get(c["team"], 0))],
            lambda c, m=m, lbl=lbl: f"L5 {f1(c['p']['l5'][m])} vs {f1(c['p'][m])} szn",
            lambda c, m=m, lbl=lbl: clean([
                f"Last 5 avg {f1(c['p']['l5'][m])} {lbl} vs season {f1(c['p'][m])} ({sgn(c['p']['l5'][m] - c['p'][m])})",
                mu_why(D, c, m, lbl),
                f"Minutes: last 5 {f1(c['p']['l5']['min'])} vs season {f1(c['p']['min'])}",
                ("Teammates out: " + ", ".join(names_out(D, c["team"]))) if names_out(D, c["team"]) else None])))

    # first basket
    fbx = {}
    for g in D["games"]:
        fbx[g["away"]] = (g.get("fbx") or {}).get("away")
        fbx[g["home"]] = (g.get("fbx") or {}).get("home")
    cands = [c for c in pool if c["p"].get("ps") and fbx.get(c["team"])]

    def rate(c, k):
        v = (fbx.get(c["team"]) or {}).get(k) or [0, 0]
        return v[0] / v[1] if v[1] else None
    secs.append(section(
        "fb", "First basket looks",
        "Projected starters only. First made field goal this season, team scores-first rate, tip-off wins, scoring.",
        cands,
        [(0.20, lambda c: c["p"].get("fb", 0) / max(c["p"]["g"], 1)),
         (0.20, lambda c: rate(c, "sf")), (0.10, lambda c: rate(c, "tip")),
         (0.30, lambda c: c["p"]["pts"]), (0.20, mu_val(D, "pts"))],
        lambda c: f"{c['p'].get('fb', 0)} 1st baskets",
        lambda c: [f"First basket of the game: {c['p'].get('fb', 0)} times in {c['p']['g']} games played",
                   f"{c['team']} scores first in {fbx[c['team']]['sf'][0]} of {fbx[c['team']]['sf'][1]} games, "
                   f"wins the tip in {fbx[c['team']]['tip'][0]}",
                   f"Projected starter, {f1(c['p']['pts'])} pts per game this season"],
        empty="No first-basket data in this build yet."))
    return secs


# ------------------------------------------------------------------ NHL
def opp_side(c):
    return "home" if c["opp"] == c["g"]["home"] else "away"


def gk_val(c):
    """0..1: how weak tonight's opposing goalie is (1 = weakest save %)."""
    x = ((c["g"].get("gl") or {}).get(opp_side(c)) or {})
    r = x.get("svr")
    return None if r is None else (r - 1) / max((c["g"].get("_gn") or 32) - 1, 1)


def gk_why(c):
    x = ((c["g"].get("gl") or {}).get(opp_side(c)) or {})
    if x.get("svr") is None:
        return None
    return f"Faces {x['n']} ({'confirmed' if x['cf'] else 'expected'}): {x['sv']:.3f} SV%, #{x['svr']} of {c['g'].get('_gn') or 32} (high = weak)"


def tm_sp(c, key, own=False):
    sp = c["g"].get("sp") or {}
    side = (("home" if c["team"] == c["g"]["home"] else "away") if own else opp_side(c))
    return (sp.get(side) or {}).get(key)


def pp_score_of(c):
    sp = c["g"].get("sp") or {}
    return (sp.get("home" if c["team"] == c["g"]["home"] else "away") or {}).get("score")


def pp_val(key, own):
    n = lambda c: (c["g"].get("_tn") or 32)

    def fn(c):
        r = tm_sp(c, key + "r", own)
        return None if r is None else (r - 1) / max(n(c) - 1, 1)
    return fn

def nhl(D):
    for g in D["games"]:
        g["_gn"], g["_tn"] = D.get("gn") or 32, D.get("tn") or 32
    pool = pool_of(D, "pg")
    secs = []
    LBL = {"g": "goals", "a": "assists", "pts": "points"}
    tl = lambda p: f"TOI L5 {p['l5']['toi']} vs szn {p['toi']}"

    secs.append(section(
        "goal", "Goal scorer looks", "Goals and shots per game, last-5 goals, opponent weakness at the position.",
        [c for c in pool if c["p"]["gpg"] >= 0.1],
        [(0.15, lambda c: c["p"]["goals"] / max(c["p"]["g"], 1)), (0.18, lambda c: c["p"]["sog"]),
         (0.22, mu_val(D, "g")), (0.10, lambda c: c["p"]["l5"]["g"]), (0.35, gk_val)],
        lambda c: f"{c['p']['goals']} G · {f1(c['p']['sog'])} SOG/g",
        lambda c: clean([f"{c['p']['goals']} goals in {c['p']['g']} games, {c['p']['sh']}% shooting, {c['p']['ppg']} on the power play",
                         f"Shots {f1(c['p']['sog'])} per game; last 5 goals/game {f1(c['p']['l5']['g'])}",
                         mu_why(D, c, "g", "goals"), gk_why(c)])))

    secs.append(section(
        "ast", "Assist looks", "Assists per game, last-5 assists, opponent weakness, ice time.",
        [c for c in pool if c["p"]["apg"] >= 0.2],
        [(0.18, lambda c: c["p"]["apg"]), (0.12, lambda c: c["p"]["l5"]["a"]),
         (0.25, mu_val(D, "a")), (0.10, lambda c: c["p"]["toi_s"]), (0.35, gk_val)],
        lambda c: f"{f1(c['p']['apg'])} A/g · L5 {f1(c['p']['l5']['a'])}",
        lambda c: clean([f"{f1(c['p']['apg'])} assists per game this season, {f1(c['p']['l5']['a'])} over the last 5",
                         mu_why(D, c, "a", "assists"), f"Ice time {c['p']['toi']} per game", gk_why(c)])))

    secs.append(section(
        "pts", "Points over average", "Last-5 points vs season average, opponent weakness, ice-time trend.",
        [c for c in pool if c["p"]["pts"] >= 0.5 and c["p"]["l5n"] >= 3],
        [(0.25, lambda c: (c["p"]["l5"]["pts"] - c["p"]["pts"]) / max(c["p"]["pts"], 0.3)),
         (0.25, mu_val(D, "pts")), (0.12, lambda c: c["p"]["l5s"] - c["p"]["toi_s"]), (0.38, gk_val)],
        lambda c: f"L5 {f1(c['p']['l5']['pts'])} vs {f1(c['p']['pts'])} szn",
        lambda c: clean([f"Last 5 avg {f1(c['p']['l5']['pts'])} pts vs season {f1(c['p']['pts'])} ({sgn(c['p']['l5']['pts'] - c['p']['pts'])})",
                         mu_why(D, c, "pts", "points"), tl(c["p"]), gk_why(c)])))

    secs.append(section(
        "multi", "Multi-goal and hat trick looks", "Count of 2+ goal games and hat tricks, shot volume, opponent weakness.",
        [c for c in pool if c["p"]["g2"] > 0],
        [(0.15, lambda c: c["p"]["g2"] / max(c["p"]["g"], 1)), (0.05, lambda c: c["p"]["ht"] / max(c["p"]["g"], 1)),
         (0.20, lambda c: c["p"]["sog"]), (0.22, mu_val(D, "g")), (0.38, gk_val)],
        lambda c: f"{c['p']['g2']} multi-G · {c['p']['ht']} HT",
        lambda c: clean([f"{c['p']['g2']} games with 2+ goals and {c['p']['ht']} hat tricks in {c['p']['g']} games",
                         f"Shots {f1(c['p']['sog'])} per game, {c['p']['goals']} goals total",
                         mu_why(D, c, "g", "goals")])))

    secs.append(section(
        "ppl", "Power play looks", "Power-play unit (PP1 over PP2), power-play goals, and one PP score for the matchup (own PP%, chances, opponent penalties, weak penalty kill), plus the opposing goalie.",
        [c for c in pool if c["p"].get("pp") and c["g"].get("sp")],
        [(0.18, lambda c: 1.0 if c["p"]["pp"] == 1 else 0.4), (0.10, lambda c: c["p"]["ppg"] / max(c["p"]["g"], 1)),
         (0.40, lambda c: pp_score_of(c)), (0.32, gk_val)],
        lambda c: f"PP{c['p']['pp']} · score {pp_score_of(c)}",
        lambda c: clean([f"On power-play unit {c['p']['pp']} (RotoWire lineup), {c['p']['ppg']} power-play goals in {c['p']['g']} games",
                         f"{c['team']} PP score {pp_score_of(c)}/100 tonight: PP {tm_sp(c, 'pp', True)}% (#{tm_sp(c, 'ppr', True)}), "
                         f"{c['opp']} gives {tm_sp(c, 'give')} PP/game (#{tm_sp(c, 'giver')}), their PK {tm_sp(c, 'pk')}% (#{tm_sp(c, 'pkr')})",
                         gk_why(c)]),
        empty="Needs RotoWire power-play units and the NHL special-teams stats; neither is in this build yet."))

    tfx = {}
    for g in D["games"]:
        tfx[g["away"]] = (g.get("fgx") or {}).get("away")
        tfx[g["home"]] = (g.get("fgx") or {}).get("home")

    def trate(team, k):
        v = (tfx.get(team) or {}).get(k) or [0, 0]
        return v[0] / v[1] if v[1] else None
    secs.append(section(
        "first", "First goal looks", "First-goal count, goals per game, team scores-first rate, opponent concedes-first rate.",
        [c for c in pool if tfx.get(c["team"]) and (c["p"].get("fg", 0) > 0 or c["p"]["gpg"] >= 0.3)],
        [(0.15, lambda c: c["p"].get("fg", 0) / max(c["p"]["g"], 1)), (0.25, lambda c: c["p"]["gpg"]),
         (0.15, lambda c: trate(c["team"], "sf")), (0.15, lambda c: trate(c["opp"], "cf")), (0.25, gk_val)],
        lambda c: f"{c['p'].get('fg', 0)} 1st goals",
        lambda c: [f"Scored his team's first goal {c['p'].get('fg', 0)} times in {c['p']['g']} games",
                   f"{c['team']} scores first in {tfx[c['team']]['sf'][0]} of {tfx[c['team']]['sf'][1]} games",
                   f"{c['opp']} gives up the first goal in {(tfx.get(c['opp']) or {}).get('cf', [0, 0])[0]} of {(tfx.get(c['opp']) or {}).get('cf', [0, 0])[1]}"],
        empty="No first-goal data in this build yet."))
    return secs


# ------------------------------------------------------------------ NFL
def nfl(D):
    pool = [c for c in pool_of(D, "pos") if c["p"]["g"] >= 4]     # rates need a few games behind them
    for c in pool:
        g = c["g"]
        c["imp"] = g.get("aimp") if c["team"] == g["away"] else g.get("himp")
    secs = []
    td_key = lambda c: "rush" if c["grp"] == "QB" else "TD"
    rz = lambda p: (p["rzc"] + p["rztgt"]) / max(p["g"], 1)
    tdn = lambda p: p["rtd"] if p["pos"] == "QB" else p["td"]
    imp_why = lambda c: f"Team expected points: {c['imp']}" if c["imp"] else None

    def mu_td(c):
        r = matchup(D, c, td_key(c))
        return None if r is None else (r - 1) / 31

    def why_td(c):
        r = matchup(D, c, td_key(c))
        return f"Opponent {c['opp']} rank vs {c['grp']} for {'rush yards' if c['grp'] == 'QB' else 'TDs allowed'}: {r}/32 (32 = weakest)" if r else None

    secs.append(section(
        "td", "Anytime TD looks", "TDs per game, red-zone touches, opponent weakness, team expected points.",
        [c for c in pool if tdn(c["p"]) >= 1],
        [(0.15, lambda c: tdn(c["p"]) / max(c["p"]["g"], 1)), (0.18, lambda c: rz(c["p"])),
         (0.37, mu_td), (0.20, lambda c: c["imp"])],
        lambda c: f"{tdn(c['p'])} TD in {c['p']['g']} g",
        lambda c: clean([f"{tdn(c['p'])} touchdowns in {c['p']['g']} games",
                         f"Red-zone touches {c['p']['rzc'] + c['p']['rztgt']} ({c['p']['rzs']}% of team red-zone plays), goal-line carries {c['p']['glc']}",
                         why_td(c), imp_why(c)])))

    secs.append(section(
        "mtd", "Multi-TD looks", "Games with 2+ TDs, TDs per game, red-zone touches, opponent weakness.",
        [c for c in pool if c["p"].get("mtd", 0) >= 1],
        [(0.12, lambda c: c["p"]["mtd"] / max(c["p"]["g"], 1)), (0.15, lambda c: tdn(c["p"]) / max(c["p"]["g"], 1)),
         (0.18, lambda c: rz(c["p"])), (0.35, mu_td), (0.20, lambda c: c["imp"])],
        lambda c: f"{c['p']['mtd']} multi-TD game{'s' if c['p']['mtd'] != 1 else ''}",
        lambda c: clean([f"{c['p']['mtd']} games with 2+ TDs out of {c['p']['g']}; {tdn(c['p'])} TDs total",
                         f"Red-zone touches {c['p']['rzc'] + c['p']['rztgt']}, goal-line carries {c['p']['glc']}", why_td(c)])))

    secs.append(section(
        "ftd", "First TD looks", "First-TD count, red-zone touches, team expected points, opponent weakness.",
        [c for c in pool if c["p"]["ftd"] >= 1],
        [(0.15, lambda c: c["p"]["ftd"] / max(c["p"]["g"], 1)), (0.18, lambda c: rz(c["p"])),
         (0.22, lambda c: c["imp"]), (0.35, mu_td)],
        lambda c: f"{c['p']['ftd']} 1st TD",
        lambda c: clean([f"Scored the game's first TD {c['p']['ftd']} times in {c['p']['g']} games",
                         f"Red-zone share {c['p']['rzs']}% of team red-zone plays", imp_why(c), why_td(c)])))

    def l5avg(p, i):
        v = [r["s"][i] for r in p["l5r"] if not r.get("x")]
        return sum(v) / len(v) if v else None

    qbs = [c for c in pool if c["p"]["pos"] == "QB" and c["p"]["rush"] >= 8]
    secs.append(section(
        "qbr", "QB rush yards over average", "Last-5 rush yards vs season, season rushing, opponent QB-rush weakness.",
        qbs,
        [(0.25, lambda c: (l5avg(c["p"], 3) or 0) - c["p"]["rush"]), (0.20, lambda c: c["p"]["rush"]),
         (0.55, mu_val(D, "rush"))],
        lambda c: f"L5 {f1(l5avg(c['p'], 3) or 0)} vs {f1(c['p']['rush'])} szn",
        lambda c: clean([f"Rush yards: last 5 avg {f1(l5avg(c['p'], 3) or 0)} vs season {f1(c['p']['rush'])}",
                         mu_why(D, c, "rush", "rush yards"), f"{c['p']['rtd']} rushing TDs this season"])))

    rbs = [c for c in pool if c["p"]["pos"] == "RB" and c["p"]["recy"] >= 10]
    secs.append(section(
        "rbrec", "RB receiving yards over average", "Last-5 receiving yards vs season, targets, opponent RB-receiving weakness.",
        rbs,
        [(0.25, lambda c: ((l5avg(c["p"], 3) or 0) - c["p"]["recy"]) / c["p"]["recy"]), (0.15, lambda c: c["p"]["tgt"]),
         (0.50, mu_val(D, "rec")), (0.10, lambda c: c["p"]["rec"])],
        lambda c: f"L5 {f1(l5avg(c['p'], 3) or 0)} vs {f1(c['p']['recy'])} szn",
        lambda c: clean([f"Receiving yards: last 5 avg {f1(l5avg(c['p'], 3) or 0)} vs season {f1(c['p']['recy'])}",
                         f"{f1(c['p']['tgt'])} targets and {f1(c['p']['rec'])} catches per game",
                         mu_why(D, c, "rec", "receiving yards")])))

    wrte = [c for c in pool if c["p"]["pos"] in ("WR", "TE")]
    secs.append(section(
        "yhi", "High yards, low receptions", "Big-play pass catchers: most yards per catch. Suits yards over / receptions under.",
        [c for c in wrte if c["p"]["rec"] >= 2.5],
        [(0.30, lambda c: c["p"]["ypr"]), (0.20, lambda c: c["p"]["recy"]), (0.50, mu_val(D, "yds"))],
        lambda c: f"{f1(c['p']['ypr'])} y/r · {f1(c['p']['rec'])} rec/g",
        lambda c: clean([f"{f1(c['p']['ypr'])} yards per catch on {f1(c['p']['rec'])} catches ({f1(c['p']['recy'])} yds) per game",
                         mu_why(D, c, "yds", "receiving yards")])))

    secs.append(section(
        "rhi", "High receptions, low yards", "Volume catchers: lowest yards per catch with real catch volume. Suits receptions over / yards under.",
        [c for c in wrte if c["p"]["rec"] >= 3],
        [(0.25, lambda c: c["p"]["rec"]), (0.25, lambda c: -c["p"]["ypr"]), (0.50, mu_val(D, "rec"))],
        lambda c: f"{f1(c['p']['rec'])} rec/g · {f1(c['p']['ypr'])} y/r",
        lambda c: clean([f"{f1(c['p']['rec'])} catches per game at only {f1(c['p']['ypr'])} yards per catch ({f1(c['p']['tgt'])} targets)",
                         mu_why(D, c, "rec", "receptions")])))
    return secs


# ------------------------------------------------------------------ all green
def l5_pairs(p, sport):
    """[(season, last-5, tolerance)] for the stats on his card, same rule as the green/yellow L5 line."""
    if sport == "NBA":
        l = p["l5"]
        return [(p["min"], l["min"], .05), (p["pts"], l["pts"], .05), (p["tpm"], l["tpm"], .05), (p["reb"], l["reb"], .05), (p["ast"], l["ast"], .05)]
    if sport == "NHL":
        l = p["l5"]
        return [(p["toi_s"], p["l5s"], 1), (p["sog"], l["sog"], .05), (p["gpg"], l["g"], .05), (p["apg"], l["a"], .05), (p["pts"], l["pts"], .05)]
    a = p.get("l5a")
    if not a:
        return []
    keys = {"QB": ("att", "yds", "rush"), "RB": ("car", "rush", "rec", "recy")}.get(p["pos"], ("tgt", "rec", "recy"))
    return [(p[k], a[k], .05) for k in keys if a.get(k) is not None]


def green_lift(p, sport):
    """Mean relative lift of last 5 over season when EVERY stat is green; None otherwise."""
    pairs = l5_pairs(p, sport)
    lifts = []
    for sz, l5, tol in pairs:
        if sz == 0 and l5 == 0:
            continue                      # nothing to compare (a centre's 3-pointers)
        if l5 - sz < tol:
            return None
        lifts.append(min((l5 - sz) / max(abs(sz), 0.3), 1.0))
    return sum(lifts) / len(lifts) if len(lifts) >= 3 else None


def green(D, sport):
    pool = pool_of(D, "pos" if sport != "NHL" else "pg")
    if sport == "NFL":
        pool = [c for c in pool if c["p"]["g"] >= 4]
    elif sport == "NBA":
        pool = [c for c in pool if c["p"]["min"] >= 15 and c["p"]["l5n"] >= 3]
    else:
        pool = [c for c in pool if c["p"]["pts"] >= 0.3 and c["p"]["l5n"] >= 3]
    for c in pool:
        c["lift"] = green_lift(c["p"], sport)
    cands = [c for c in pool if c["lift"] is not None]
    mu = {"NBA": "pts", "NHL": "pts"}.get(sport)
    mfn = (lambda c: mu_val(D, "pts")(c)) if mu else (lambda c: mu_val(D, {"QB": "pass", "RB": "rush"}.get(c["grp"], "yds"))(c))
    comps = [(0.40, lambda c: c["lift"]), (0.35, mfn)] + ([(0.25, gk_val)] if sport == "NHL" else [])
    sec = section("green", "All green", "Every last-5 stat on his card is above his season average. Ranked by how far above, then matchup, goalie and game context.",
                  cands, comps,
                  lambda c: f"+{round(100 * c['lift'])}% over szn (L5)",
                  lambda c: clean([f"All {len(l5_pairs(c['p'], sport))} last-5 stats are above season average (average lift +{round(100 * c['lift'])}%)",
                                   (gk_why(c) if sport == "NHL" else None)]),
                  empty="Nobody has every last-5 stat green today.")
    return sec


# ------------------------------------------------------------------ stepping up
def secs(s):
    try:
        m, sec = str(s).split(":")
        return int(m) * 60 + int(sec)
    except ValueError:
        return None


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


STEP = {
    # sport: (max games missed, usage fn(blob), usage-row fn(row), min gain to count as "stepping up", label, fmt)
    "NBA": (4, lambda p: p["min"], lambda r: r["s"][0], 2.0, "min", lambda v: f"{v:.1f}"),
    "NHL": (4, lambda p: p["toi_s"], lambda r: secs(r["s"][0]), 60, "TOI",
            lambda v: f"{int(v // 60)}:{int(round(v % 60)):02d}"),
    "NFL": (2, lambda p: (p["att"] if p["pos"] == "QB" else p["car"] + p["rec"] if p["pos"] == "RB" else p["tgt"]),
            lambda r: None, 0, "", f1),
}


def nfl_row_usage(p, r):
    s = r["s"]
    return s[0] if p["pos"] in ("QB", "WR", "TE") else s[0] + s[2]      # att / targets / carries + catches


def unit(p):
    return "attempts" if p["pos"] == "QB" else "touches" if p["pos"] == "RB" else "targets"


def stepup(D, sport):
    maxmiss, usage, rowuse, gain, lbl, fmt = STEP[sport]
    tm = team_map(D)
    cls = (lambda p: "D" if p["pos"] == "D" else "F") if sport == "NHL" else (lambda p: p["pos"])
    groups = []
    # usage is only comparable within a role (QB attempts vs WR targets), so rank absences by
    # how big each is relative to the biggest same-role player on the slate
    top = {}
    for lst in list((D.get("players") or {}).values()) + list((D.get("outs") or {}).values()):
        for q in lst:
            try:
                top[cls(q)] = max(top.get(cls(q), 0), usage(q))
            except Exception:
                pass
    for t, outs in (D.get("outs") or {}).items():
        if t not in tm:
            continue
        opp, g = tm[t]
        mates = (D.get("players") or {}).get(t, [])
        for o in outs:
            miss = o.get("missed")
            if miss is None or miss > maxmiss:
                continue
            o_use = usage(o)
            ups, nexts, aboves = [], [], []
            for p in mates:
                base = usage(p)
                rows = [r for r in (p.get("l5r") or [])[-miss:] if not r.get("x")] if miss > 0 else []
                same = sport == "NBA" or cls(p) == cls(o)       # NFL/NHL: the role is taken by the same kind of player
                if rows and same:
                    vals = [nfl_row_usage(p, r) if sport == "NFL" else rowuse(r) for r in rows]
                    now = _avg(vals)
                    d = (now - base) if now is not None else None
                    need = max(1.5, 0.2 * base) if sport == "NFL" else gain
                    if d is not None and d >= need:
                        why = [f"Last {len(rows)} game{'s' if len(rows) != 1 else ''} without {o['n']}: "
                               + (f"{fmt(now)} {lbl} vs {fmt(base)} season (+{fmt(d)})" if sport != "NFL"
                                  else f"{f1(now)} {'attempts' if p['pos'] == 'QB' else 'touches' if p['pos'] == 'RB' else 'targets'} per game vs {f1(base)} season")]
                        ups.append((d / max(base, 1), p, why, f"{fmt(now)} {lbl}".strip() if sport != "NFL" else f"{f1(now)}/g vs {f1(base)}"))
                        continue
                if cls(p) == cls(o):
                    (nexts if base < o_use else aboves).append((base, p))
            ups.sort(key=lambda x: -x[0])
            nexts.sort(key=lambda x: -x[0])
            aboves.sort(key=lambda x: -x[0])
            cands = [{"id": p["id"], "n": p["n"], "pos": p["pos"], "tag": "UP", "hl": hl, "why": why} for _, p, why, hl in ups[:3]]
            seen = {c["id"] for c in cands}
            for base, p in [x for x in aboves if x[1]["id"] not in seen][:2]:      # the stars above him soak up work too
                cands.append({"id": p["id"], "n": p["n"], "pos": p["pos"], "tag": "ABOVE",
                              "hl": f"{fmt(base)} {lbl}".strip() if sport != "NFL" else f"{f1(base)}/g",
                              "why": [f"Already ahead of {o['n']} at {p['pos']}: {fmt(base)} {lbl or unit(p)}{' per game' if sport == 'NFL' else ''} "
                                      f"(vs {fmt(o_use)}) - first in line to absorb his usage"]})
            for base, p in nexts[: max(0, 5 - len(cands))]:
                cands.append({"id": p["id"], "n": p["n"], "pos": p["pos"], "tag": "NEXT",
                              "hl": f"{fmt(base)} {lbl}".strip() if sport != "NFL" else f"{f1(base)}/g",
                              "why": [f"Next in line at {p['pos']}: {fmt(base)} {lbl or unit(p)}{' per game' if sport == 'NFL' else ''} (the absent {o['n']} averages {fmt(o_use)})"]})
            if cands:
                groups.append({"team": t, "opp": opp, "gid": g["id"], "use": o_use / max(top.get(cls(o), 0) or 1, 1e-9),
                               "out": {"n": o["n"], "pos": o["pos"], "st": o.get("st", ""), "inj": o.get("inj", ""), "missed": miss},
                               "cands": cands})
    groups.sort(key=lambda x: -x["use"])
    for x in groups:
        x.pop("use")
    return groups[:12]


def make(sport, D):
    _STEP.clear()
    try:
        _STEP.update(step_map(D, sport))
    except Exception as exc:
        print(f"warning: step-up factor skipped: {exc}")
    secs_ = {"NFL": nfl, "NBA": nba, "NHL": nhl}[sport](D)
    step = {"k": "step", "title": "Stepping up",
            "sub": ("Major players recently out (" + ("up to 2 games" if sport == "NFL" else "up to 4 games") +
                    ") and the teammates taking over the role. UP = already playing more since he left; NEXT = next in line."),
            "groups": stepup(D, sport), "rows": [], "empty": "No major players are recently out for today's teams."}
    gsec = None
    try:
        gsec = green(D, sport)
    except Exception as exc:
        print(f"warning: all-green section skipped: {exc}")
    return [step] + ([gsec] if gsec else []) + secs_
