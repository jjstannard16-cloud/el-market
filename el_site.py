#!/usr/bin/env python3
"""
el_site.py - turn el_bots.db into a browsable web page.

Reads the database made by el_bots.py and writes index.html: a searchable
market browser with cheapest sellers, best buyers, and a profit table ranked
by what you can actually make rather than per-unit spread.

Usage:
    python el_site.py                 # writes index.html
    python el_site.py --open          # writes it and opens it in your browser
    python el_site.py --out docs/index.html
"""

import argparse
import json
import os
import re
import sqlite3
import sys
import webbrowser
from datetime import datetime, timedelta, timezone

DB_PATH = "el_bots.db"
OUT_PATH = "index.html"
IMG_BASE = "img/"   # our own copies; see el_images.py

# Which landmass each map sits on. Bots report locations like
# "White Stone - Tirnwood Vale", so we match on the part before the dash.
# The order here is the order the site lists maps in, so it is kept as
# a route round each land rather than as the order they were typed. To
# change where a map appears, move its line. Nothing may be dropped:
# these are also the keys that decide which land a map belongs to.
CONTINENTS = {
    "Seridia": [
        "isla prima", "white stone", "whitestone", "desert pines",
        "crystal cavern", "crystal caverns",   # caves inside Desert Pines
        "valley of the dwarves", "tarsengaard", "portland", "nordcarn",
        "morcraven marsh", "naralik", "grubani peninsula",
        "tahraji desert", "kilaran field", "north kilaran",
        "ruins of tirnym",
    ],
    "Irilion": [
        "melinis", "palon vertas", "iscarlith", "thelinor", "zirakinbar",
        "glacmor", "irinveron", "sedicolis", "idaloran", "hurquin",
        "trassian", "willowvine forest", "emerald valley", "kusamura",
        "yarris", "egratia point", "imbroglio islands", "aeth aelfan",
        "isle of the forgotten", "bethel", "irsis", "north redmoon",
        "south redmoon", "hulda",
    ],
}
MAP_TO_CONTINENT = {m: c for c, maps in CONTINENTS.items() for m in maps}

# What moves the experience a mix gives. From the wiki, read on
# 30 November 2026; the days are not here because they are read off the
# days we already hold, in exp_days().
#
#   Rationality  "1 extra experience in mixing skills - Rationality/2"
#                (Attributes, Related formulas). Flat, not a multiplier:
#                everything on a one-point mix, nothing on a four
#                thousand point one.
#   A god        "Each rank of worship grants you a 4% increase in the
#                amount of <skill> experience you receive." Identical on
#                all twelve god pages. Ranks run -2 to 5 and -2 is where
#                you start, so a new worshipper loses experience until
#                rank 1.
#   A day        one at a time, and no more. The bots sell nine day
#                stones, so a day can be summoned rather than waited
#                for, but a summoned day does not run alongside a
#                natural one - confirmed in game by stann, 30 November
#                2026. So the 6x case the arithmetic below could
#                otherwise produce, a Day of Schools stone on top of a
#                skill's own day, cannot happen. The picker takes one
#                day for that reason and the sums never multiply two.
#   A school     "you mix any item of the appropriate skill, and instead
#                of receiving the item, you receive double the
#                experience ... The item you mix must have a recommended
#                level greater than 0." Triple on a Day of Schools.
#                Summoning has no school - its arenas halve mana - and
#                neither do attack, defence, harvesting or magic.
#
# One thing the wiki does not settle: whether Rationality is added
# before the multipliers or after. Taken as before, which is how
# "double the experience" reads - double what you would have got. On a
# thousand point mix the two readings differ by 24 points; on a one
# point mix it is 50 against 26, so the page says which way it went.
EXP_RULES = {
    "ratPer": 0.5,
    "godStep": 4, "godMin": -2, "godMax": 5,
    "schoolX": 2,
    "schoolSkills": ["Alchemy", "Potion", "Crafting", "Manufacturing",
                     "Engineering", "Tailoring"],
    "source": "the wiki's Attributes, School and twelve god pages",
}

# What a moderator types when they are announcing an invasion in a
# hurry. Nobody writes "Grubani Peninsula" at three in the morning.
# Wrong guesses are cheap here because the broadcast is always shown
# underneath in the moderator's own words.
MAP_SHORT = {
    "ip": "Isla Prima", "ws": "White Stone", "dp": "Desert Pines",
    "votd": "Valley of the Dwarves", "votd main": "Valley of the Dwarves",
    "tg": "Tarsengaard", "nc": "Nordcarn", "mm": "Morcraven Marsh",
    "gp": "Grubani Peninsula", "td": "Tahraji Desert",
    # SKF is Southern Kilaran, which is its own map one exit south of
    # Kilaran Field - not a way of writing KF. It pointed at Kilaran
    # Field for 557 broadcasts. There is no northern Kilaran at all, so
    # "nkf" is gone rather than guessed at.
    "kf": "Kilaran Field", "skf": "Southern Kilaran",
    "rot": "Ruins of Tirnym", "cc": "Crystal Caverns",
    "mel": "Melinis", "pv": "Palon Vertas", "isca": "Iscalrith",
    "zi": "Zirakinbar", "zira": "Zirakinbar", "irin": "Irinveron",
    "sedi": "Sedicolis", "ida": "Idaloran", "hur": "Hurquin",
    # EVTR is the Emerald Valley Trade Route, which is the map's whole
    # name; the valley on its own is not a map, so bare "ev" is gone.
    "wv": "Willowvine Forest",
    "evtr": "Emerald Valley Trade Route", "ku": "Kusamura Jungle",
    "ep": "Egratia Point",
    "ii": "Imbroglio Islands", "aa": "Aeth Aelfan",
    "iotf": "Isle of the Forgotten", "nrm": "North Redmoon",
    "srm": "South Redmoon",
}


SPECIAL_DAYS_FILE = "specialdays.json"
QUESTS_FILE = "quests.json"
DAILIES_FILE = "dailies.json"
ALIASES_FILE = "item_aliases.json"
MAPS_FILE = "maps.json"
MAP_IMAGES_FILE = "map_images.json"
GODS_FILE = "gods.json"
CREATURES_FILE = "creatures.json"
INSTANCES_FILE = "instances.json"
CREATURE_IMG_FILE = "creature_images.json"
BADGES_FILE = "badges.json"
NPC_IMG_FILE = "npc_images.json"
NPC_IMG_BASE = "img/n/"   # our own copies; see el_npc_images.py
MAP_IMG_BASE = "img/m/"   # our own copies; see el_map_images.py
INSTANCE_IMAGES_FILE = "instance_images.json"
INSTANCE_IMG_BASE = "img/i/"   # our own copies; see el_instance_images.py
BADGE_BASE = "img/a/"   # our own copies; see el_badges.py
# The wiki and the game do not spell every achievement the same way.
BADGE_ALIAS = {"mothernaturehatesme": "naturehatesme",
               "professorofpotioning": "professorofpotions"}
CREATURE_IMG_BASE = "img/c/"   # our own copies; see el_creature_images.py


def load_special_days():
    """What each day does. Missing file just means no explanations."""
    try:
        with open(SPECIAL_DAYS_FILE, encoding="utf-8") as f:
            return json.load(f).get("days", {})
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"  could not read {SPECIAL_DAYS_FILE}: {e}")
        return {}


def split_location(loc):
    """'White Stone - Tirnwood Vale' -> ('White Stone', 'Irilion'|'Seridia'|None)"""
    if not loc:
        return None, None
    base = loc.split(" - ")[0].strip()
    return base, MAP_TO_CONTINENT.get(base.lower())


def load(db_path):
    if not os.path.exists(db_path):
        sys.exit(f"No database at {db_path}. Run: python el_bots.py scrape")

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    unknown_maps = set()

    # Capacity columns arrived later. A database written by an older scraper
    # does not have them, and this reader must not fail on that or alter it.
    bot_cols = {r["name"] for r in con.execute("PRAGMA table_info(bot)")}
    slots = "b.slots" if "slots" in bot_cols else "NULL"
    emu = "b.emu" if "emu" in bot_cols else "NULL"

    bots = [dict(r) for r in con.execute(f"""
        SELECT b.name, b.location, b.map_x, b.map_y, b.owner,
               {slots} AS slots, {emu} AS emu, b.last_seen,
               (SELECT COUNT(*) FROM listing l
                 WHERE l.bot=b.name AND l.side='sell') AS sells,
               (SELECT COUNT(*) FROM listing l
                 WHERE l.bot=b.name AND l.side='buy')  AS buys
        FROM bot b ORDER BY b.name COLLATE NOCASE
    """)]

    for b in bots:
        b["map"], b["continent"] = split_location(b["location"])
        if b["map"] and not b["continent"]:
            unknown_maps.add(b["map"])

    rows = con.execute(f"""
        SELECT i.item_id, i.name AS item, i.image,
               l.side, l.price, l.quantity, l.bot,
               b.location, b.map_x, b.map_y,
               {slots} AS slots, {emu} AS emu
        FROM listing l
        JOIN item i ON i.item_id = l.item_id
        LEFT JOIN bot b ON b.name = l.bot
        ORDER BY i.name COLLATE NOCASE, l.price
    """).fetchall()

    items = {}
    for r in rows:
        it = items.setdefault(r["item_id"], {
            "id": r["item_id"], "name": r["item"], "img": r["image"],
            "sell": [], "buy": [],
        })
        loc = r["location"] or ""
        mp, cont = split_location(loc)
        if mp and not cont:
            unknown_maps.add(mp)
        if r["map_x"] is not None:
            loc = f"{loc} [{r['map_x']},{r['map_y']}]"
        it[r["side"]].append({
            "bot": r["bot"], "loc": loc.strip(), "map": mp, "cont": cont,
            "qty": r["quantity"] or 0, "price": r["price"],
            "slots": r["slots"], "emu": r["emu"],
        })

    # Recipes are optional: the tables only exist once el_recipes.py has run.
    tables = {r["name"] for r in
              con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    recipes, harvestables = [], {}
    if {"recipe", "recipe_ingredient"} <= tables:
        ings = {}
        for r in con.execute("""SELECT item, ingredient, amount
                                FROM recipe_ingredient ORDER BY position"""):
            ings.setdefault(r["item"], []).append(
                {"n": r["ingredient"], "a": r["amount"]})
        for r in con.execute("SELECT * FROM recipe"):
            recipes.append({
                "item": r["item"], "skill": r["skill"] or "?",
                "level": r["level"], "exp": r["exp"] or 0,
                "tool": r["tool"], "food": r["food"],
                "vendor": r["vendor_pays"],
                # 307 of the 462 recipes want a nexus as well as the
                # skill, and without it the level alone says you can
                # make something you cannot.
                "nexus": r["nexus"], "nexusLvl": r["nexus_level"],
                "knows": r["knowledge"],
                "makes": r["makes"] if "makes" in r.keys()
                         and r["makes"] else 1,
                "ings": ings.get(r["item"], []),
            })
    if "harvestable" in tables:
        hcols = {r["name"] for r in con.execute("PRAGMA table_info(harvestable)")}
        extra = ", ".join(c if c in hcols else f"NULL AS {c}"
                          for c in ("tool", "nexus_level"))
        for r in con.execute(f"SELECT name, level, {extra} FROM harvestable"):
            harvestables[r["name"].lower()] = {
                "lvl": r["level"], "tool": r["tool"],
                "nexus": r["nexus_level"],
            }

    # Players are optional too: only present once el_players.py has run.
    players, skills, movers = [], [], []
    if "player" in tables:
        stats = {}
        if "player_stat" in tables:
            for r in con.execute("""SELECT name, kind, stat, level
                                    FROM player_stat"""):
                stats.setdefault(r["name"], {})[r["stat"]] = {
                    "k": r["kind"], "v": r["level"]}
                if r["kind"] == "skill" and r["stat"] not in skills:
                    skills.append(r["stat"])
        pcols = {r["name"] for r in con.execute("PRAGMA table_info(player)")}
        priv = "private" if "private" in pcols else "NULL"
        miss = "missing" if "missing" in pcols else "NULL"
        # A week of PK figures, to show movement.
        week = {}
        if "pk_snapshot" in tables:
            for r in con.execute("""SELECT name, fights, won FROM pk_snapshot
                                    WHERE day <= date('now', '-7 day')
                                    GROUP BY name HAVING day = MAX(day)"""):
                week[r["name"]] = {"f": r["fights"], "w": r["won"]}
        for r in con.execute(f"""SELECT name, overall, pk_score, pk_fights,
                                 pk_won, pk_lost, achievements, source,
                                 {priv} AS private, {miss} AS missing,
                                 last_read FROM player"""):
            if r["missing"]:
                continue
            w = week.get(r["name"], {})
            players.append({
                "name": r["name"], "overall": r["overall"],
                "private": bool(r["private"]),
                "pk": None if not r["pk_fights"] else {
                    "score": r["pk_score"], "f": r["pk_fights"],
                    "w": r["pk_won"], "l": r["pk_lost"],
                    "wasF": w.get("f"), "wasW": w.get("w"),
                },
                "ach": r["achievements"],
                "stats": stats.get(r["name"], {}),
            })
        if "level_change" in tables:
            for r in con.execute("""SELECT name, stat, was, now, at
                                    FROM level_change
                                    ORDER BY at DESC, name LIMIT 300"""):
                movers.append({"name": r["name"], "stat": r["stat"],
                               "was": r["was"], "now": r["now"],
                               "at": r["at"][:10]})

    # What a mix is worth in experience. The recipes carry a base
    # figure, and four things move it. Read off the days we already
    # hold rather than written out here, so that a day whose wording
    # changes in the game changes here too - and so that the absence
    # of a Day of Crafting and a Day of Potions is a fact the page
    # discovers rather than one somebody forgot to record.
    god_pct = {}

    def exp_days(ref):
        out = {}
        for name, one in (ref or {}).items():
            said = one.get("what") or ""
            hit = re.search(r"(\d+)\s*x\s+([a-z]+)\s+experience", said, re.I)
            if hit:
                out[name] = {"skill": hit.group(2).title(),
                             "x": float(hit.group(1)), "says": said}
            elif re.search(r"school experience is\s*(\d+)x", said, re.I):
                out[name] = {"skill": None, "x": 1.0, "says": said,
                             "schoolX": float(re.search(
                                 r"school experience is\s*(\d+)x",
                                 said, re.I).group(1))}
        return out

    # Where a broadcast says the monsters are. Used by the invasion
    # boards and by the live reading - which is the whole point of a
    # count: 4,270 still up tells nobody where to go.
    #
    # The names come from the wiki's own list rather than from the
    # hand-kept CONTINENTS above, which holds 41 of the 170 maps. That
    # list was doing three things wrong at once: 136 maps could not be
    # recognised at all; seven of its 41 names are not maps; and the
    # match returned name.title(), so writing "valley of the dwarves"
    # out in full produced "Valley Of The Dwarves" and a link to
    # nothing. Reading the real list fixes all three, and lets the
    # shorthand be checked against it instead of trusted.
    map_rows = []
    if os.path.exists(MAPS_FILE):
        with open(MAPS_FILE, encoding="utf-8") as f:
            map_rows = json.load(f).get("maps", [])
    real_map = {m["name"].lower(): m["name"] for m in map_rows}
    for low_name in MAP_TO_CONTINENT:
        real_map.setdefault(low_name, low_name.title())
    words = sorted(real_map, key=len, reverse=True)

    # A shorthand is only worth as much as the map it names. Five of
    # the 34 named maps that do not exist - "Crystal Cavern" for
    # Crystal Caverns, "Iscarlith" for Iscalrith - so every invasion
    # tagged with one linked nowhere. Any that still does not resolve
    # is dropped here and said out loud, rather than left to rot.
    short_map = {k: real_map[v.lower()] for k, v in MAP_SHORT.items()
                 if v.lower() in real_map}
    gone = sorted(set(MAP_SHORT) - set(short_map))
    if gone:
        print("  shorthand naming no map, ignored: "
              + ", ".join(f"{k} -> {MAP_SHORT[k]}" for k in gone))

    def maps_in(text):
        """Every map a broadcast names, full names and shorthand."""
        low = " " + re.sub(r"[^a-z0-9 ]", " ", text.lower()) + " "
        found = []
        for word in words:
            if f" {word} " in low and real_map[word] not in found:
                found.append(real_map[word])
        if not found:
            for short, real in short_map.items():
                if f" {short} " in low and real not in found:
                    found.append(real)
        return found

    # The things that happen to everyone: pears and jokers found,
    # invasions, treasure, donations. Aggregates only - 51,000 broadcasts
    # are not going into the page.
    finders, invasions, event_log, event_totals = [], [], [], None
    invasion_total = invasion_ended = 0
    donors, speakers = [], []
    if "event_log" in tables:
        for r in con.execute("""
                SELECT who name,
                  SUM(CASE WHEN what='pear'  THEN IFNULL(amount,1) ELSE 0 END) pears,
                  SUM(CASE WHEN what='joker' THEN IFNULL(amount,1) ELSE 0 END) jokers,
                  SUM(IFNULL(amount,1)) n, MIN(at) first, MAX(at) last,
                  MIN(CASE WHEN what='pear'  THEN at END) pf,
                  MAX(CASE WHEN what='pear'  THEN at END) pl,
                  MIN(CASE WHEN what='joker' THEN at END) jf,
                  MAX(CASE WHEN what='joker' THEN at END) jl
                FROM event_log
                WHERE what IN ('pear','joker') AND who IS NOT NULL
                GROUP BY LOWER(who)
                ORDER BY n DESC, LOWER(who)"""):
            cut = lambda v: (v or "")[:10]
            finders.append({"name": r["name"], "pears": r["pears"],
                            "jokers": r["jokers"], "n": r["n"],
                            "first": cut(r["first"]), "last": cut(r["last"]),
                            # Each board shows its own dates: the first
                            # pear is not the first joker.
                            "pearFirst": cut(r["pf"]), "pearLast": cut(r["pl"]),
                            "jokerFirst": cut(r["jf"]),
                            "jokerLast": cut(r["jl"])})
        # Gold given to keep the project running, and who the game's
        # broadcasts actually come from.
        for r in con.execute("""
                SELECT who name, COUNT(*) n, SUM(amount) gold,
                       MIN(at) first, MAX(at) last
                FROM event_log WHERE what = 'donation' AND who IS NOT NULL
                GROUP BY LOWER(who) ORDER BY gold DESC, LOWER(who)"""):
            donors.append({"name": r["name"], "n": r["n"], "gold": r["gold"],
                           "first": (r["first"] or "")[:10],
                           "last": (r["last"] or "")[:10]})
        for r in con.execute("""
                SELECT who name, COUNT(*) n, MIN(at) first, MAX(at) last
                FROM event_log
                WHERE what IN ('message', 'mod invasion', 'invaders left')
                  AND who IS NOT NULL
                GROUP BY LOWER(who) ORDER BY n DESC, LOWER(who)"""):
            speakers.append({"name": r["name"], "n": r["n"],
                             "first": (r["first"] or "")[:10],
                             "last": (r["last"] or "")[:10]})
        # An invasion is not a warning and it is not a place. It is a
        # run of waves that moves around - a wave inside the Gold Mine
        # second cave, then one in the Gold Mine six minutes later -
        # and the game closes it with "the invasion is over". So the
        # log is walked in time order and each run between those
        # markers is one invasion, counted once for every place it
        # touched. A run with no closing message is cut off after two
        # hours so a missed marker cannot swallow the next one.
        episodes, current, started = [], set(), None
        warn = {}
        names, last_of = {}, {}
        for r in con.execute("""SELECT what, who, at FROM event_log
                                WHERE what IN ('invasion', 'invasion over')
                                  AND at IS NOT NULL ORDER BY at"""):
            try:
                at = datetime.fromisoformat(r["at"])
            except (TypeError, ValueError):
                continue
            if r["what"] == "invasion over":
                if current:
                    episodes.append(current)
                current, started = set(), None
                continue
            if started and (at - started).total_seconds() > 2 * 3600:
                if current:
                    episodes.append(current)
                current, started = set(), None
            if r["who"]:
                key = r["who"].lower()
                names[key] = r["who"]
                warn[key] = warn.get(key, 0) + 1
                last_of[key] = max(last_of.get(key, ""), r["at"])
                current.add(key)
            started = started or at
        if current:
            episodes.append(current)

        hit = {}
        for places in episodes:
            for key in places:
                hit[key] = hit.get(key, 0) + 1
        for key, n in sorted(hit.items(), key=lambda kv: -kv[1])[:20]:
            invasions.append({"place": names.get(key, key), "n": n,
                              "warnings": warn.get(key, 0),
                              "last": (last_of.get(key) or "")[:10]})
        # The invasions players turn out for are not these. GIWS runs
        # the scheduled ones - the caves, the two dragons - on a timer;
        # a moderator runs the ones worth money, by hand, announced in
        # their own words. Those broadcasts are grouped here into one
        # invasion apiece: a run of them with no two-hour gap inside it.
        mod_runs = []
        run = []
        for r in con.execute("""SELECT what, who, amount, message, at
                                FROM event_log
                                WHERE what IN ('mod invasion', 'invaders left')
                                  AND at IS NOT NULL ORDER BY at"""):
            try:
                at = datetime.fromisoformat(r["at"])
            except (TypeError, ValueError):
                continue
            if run and (at - run[-1][0]).total_seconds() > 2 * 3600:
                mod_runs.append(run)
                run = []
            run.append((at, dict(r)))
        if run:
            mod_runs.append(run)

        # Only the recent ones carry their broadcasts: the whole history
        # is three thousand invasions and nobody scrolls that far.
        mod_invasions = []
        for one in mod_runs[-80:][::-1]:
            lines, who, places, left = [], [], [], None
            for at, r in one:
                text = re.sub(r"^(?:#Message from\s+)?[\w\-]{2,20}:\s*", "",
                              r["message"]).strip()
                lines.append({"who": r["who"], "at": r["at"][:16],
                              "said": text[:220],
                              "left": r["amount"]
                              if r["what"] == "invaders left" else None})
                if r["who"] and r["who"] not in who:
                    who.append(r["who"])
                for m in maps_in(r["message"]):
                    if m not in places:
                        places.append(m)
                if r["what"] == "invaders left":
                    left = {"n": r["amount"], "at": r["at"][:16]}
            mod_invasions.append({
                "from": one[0][1]["at"][:16], "to": one[-1][1]["at"][:16],
                "mods": who, "maps": places, "left": left,
                "said": lines})
        mod_total = len(mod_runs)
        mod_by = {}
        for one in mod_runs:
            for _, r in one:
                if r["who"]:
                    mod_by[r["who"]] = mod_by.get(r["who"], 0) + 1

        # The game announces the end of every invasion, so that count is
        # the real one. Ours is lower because some invasions' warnings
        # are among the broadcasts we cannot read.
        invasion_total = len(episodes)
        invasion_ended = con.execute("""SELECT COUNT(*) FROM event_log
            WHERE what = 'invasion over'""").fetchone()[0]
        for r in con.execute("""SELECT what, who, amount, message, at
                                FROM event_log WHERE what IS NOT NULL
                                ORDER BY at DESC LIMIT 50"""):
            event_log.append({"what": r["what"], "who": r["who"],
                              "amount": r["amount"],
                              "message": r["message"][:200],
                              "at": (r["at"] or "")[:16].replace("T", " ")})
        kinds = {r["what"]: r["n"] for r in con.execute(
            """SELECT what, COUNT(*) n FROM event_log
               WHERE what IS NOT NULL GROUP BY what""")}
        read, total = con.execute("""SELECT SUM(what IS NOT NULL), COUNT(*)
                                     FROM event_log""").fetchone()
        since = con.execute("SELECT MIN(at) FROM event_log").fetchone()[0]
        gold = con.execute("""SELECT SUM(amount) FROM event_log
                              WHERE what='donation'""").fetchone()[0]
        event_totals = {"kinds": kinds, "read": read, "all": total,
                        "modInvasions": mod_total,
                        "modsRunning": sorted(mod_by.items(),
                                              key=lambda kv: -kv[1])[:12],
                        "invasions": invasion_total,
                        "invasionsEnded": invasion_ended,
                        "since": (since or "")[:4], "finders": len(finders),
                        "donated": gold or 0}
        print(f"  {total} broadcasts, {read} read, {len(finders)} finders")

    # Who is in the game. Read hourly, so the figure is a recent reading
    # rather than a live one, and the page says so.
    online = None
    if "online_count" in tables:
        last = con.execute("""SELECT at, n, bots FROM online_count
                              ORDER BY at DESC LIMIT 1""").fetchone()
        if last:
            by_hour = [{"h": r["hour"], "avg": round(r["avg"]),
                        "peak": r["peak"], "n": r["seen"]}
                       for r in con.execute("""
                SELECT hour, AVG(n) avg, MAX(n) peak, COUNT(*) seen
                FROM online_count GROUP BY hour ORDER BY hour""")]
            # Who was in the game at that last reading. The tally keeps
            # last_seen, so matching it against the newest reading gives
            # the list back without storing a row per player per read.
            now_players = [r[0] for r in con.execute(
                "SELECT name FROM online_player WHERE last_seen = ? "
                "ORDER BY LOWER(name)", (last["at"],))]
            priced = {r[0].lower() for r in con.execute("SELECT name FROM bot")}
            now_bots = []
            for r in con.execute("""SELECT o.name, b.location, b.map_x, b.map_y
                                    FROM online_bot o
                                    LEFT JOIN bot b
                                      ON LOWER(b.name) = LOWER(o.name)
                                    WHERE o.last_seen = ?
                                    ORDER BY LOWER(o.name)""", (last["at"],)):
                where, land = split_location(r["location"])
                now_bots.append({"name": r["name"], "where": r["location"],
                                 "map": where, "land": land,
                                 "at": [r["map_x"], r["map_y"]]
                                       if r["map_x"] is not None else None,
                                 "trades": r["name"].lower() in priced})

            regulars = [{"name": r["name"], "n": r["readings"],
                         "last": (r["last_seen"] or "")[:16].replace("T", " ")}
                        for r in con.execute("""
                SELECT name, readings, last_seen FROM online_player
                ORDER BY readings DESC, LOWER(name) LIMIT 400""")]
            readings, lo, hi = con.execute(
                "SELECT COUNT(*), MIN(n), MAX(n) FROM online_count").fetchone()
            online = {"at": last["at"], "n": last["n"], "bots": last["bots"],
                      "readings": readings, "lo": lo, "hi": hi,
                      "seen": con.execute(
                          "SELECT COUNT(*) FROM online_player").fetchone()[0],
                      "byHour": by_hour, "regulars": regulars,
                      "players": now_players, "botList": now_bots,
                      "trading": sum(1 for b in now_bots if b["trades"])}
            print(f"  {last['n']} players and {last['bots']} bots online at "
                  f"the last reading, {readings} readings so far")

    # Achievements, which the game awards in tiers. The tier is the
    # interesting part: everyone has Herbalist, but the third tier of it
    # means a different amount of work from the first.
    ach_players, ach_kinds = [], []
    rows = con.execute("""SELECT name, achievements FROM player
                          WHERE achievements IS NOT NULL
                            AND achievements <> ''""").fetchall()
    badges = {}
    if os.path.exists(BADGES_FILE):
        with open(BADGES_FILE, encoding="utf-8") as f:
            badges = json.load(f).get("badges", {})

    def badge_for(base, tier):
        k = re.sub(r"[^a-z0-9]", "", base.lower())
        entry = badges.get(k) or badges.get(BADGE_ALIAS.get(k, ""))
        if not entry or not entry.get("tiers"):
            return None
        tiers = entry["tiers"]
        return tiers[min(tier or 1, len(tiers)) - 1]

    if rows:
        TIERS = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5}
        strip_tier = lambda t: re.sub(r"\s*\([IVX]+\)\s*$", "", t).strip()

        # Before a fix to the separator, a player's achievements were
        # stored as one unbroken line. Those rows were being dropped
        # from the rankings entirely rather than shown wrong, which is
        # why nobody noticed. The rows that did store properly name
        # every achievement the game has, so they are used to break the
        # others apart rather than waiting for all 500 to be read again.
        known = set()
        for r in rows:
            if "|" in (r["achievements"] or ""):
                for raw in r["achievements"].split("|"):
                    base = strip_tier(raw.strip())
                    if base:
                        known.add(base)
        run_on = re.compile(
            "(" + "|".join(re.escape(n) for n in
                           sorted(known, key=len, reverse=True))
            + r")\s*(?:\(([IVX]+)\))?", re.I) if known else None

        def parts_of(text):
            if "|" in text:
                return [p.strip() for p in text.split("|") if p.strip()]
            if run_on:
                return [m.group(0).strip() for m in run_on.finditer(text)]
            return [text.strip()]

        counts, holders, repaired = {}, {}, 0
        for r in rows:
            got, score = [], 0
            if "|" not in (r["achievements"] or ""):
                repaired += 1
            for raw in parts_of(r["achievements"]):
                name = raw.strip()
                if not name:
                    continue
                tier_match = re.search(r"\(([IVX]+)\)\s*$", name)
                tier = TIERS.get(tier_match.group(1)) if tier_match else None
                base = re.sub(r"\s*\([IVX]+\)\s*$", "", name).strip()
                entry = {"name": base, "tier": tier}
                img = badge_for(base, tier)
                if img:
                    entry["img"] = img
                got.append(entry)
                score += tier or 1
                counts[base] = counts.get(base, 0) + 1
                holders.setdefault(base, set()).add(r["name"].lower())
            if got:
                ach_players.append({"name": r["name"], "n": len(got),
                                    "score": score, "got": got})
        ach_players.sort(key=lambda p: (-p["score"], -p["n"],
                                        p["name"].lower()))
        total = len(ach_players)
        ach_kinds = sorted(
            ({"name": k, "n": len(v),
              "img": badge_for(k, None),
              "share": round(100 * len(v) / total, 1)}
             for k, v in holders.items()), key=lambda x: x["n"])
        print(f"  {total} players with achievements, "
              f"{len(ach_kinds)} different ones")

    # Creatures and what they drop. The drops are joined to what bots
    # pay, which is the whole point: nothing else puts a price on a kill.
    creatures = []
    # What the bots pay for each item, built once and wanted twice:
    # by the creature drops and by the daily quest tasks.
    pays = {}
    if os.path.exists(CREATURES_FILE):
        with open(CREATURES_FILE, encoding="utf-8") as f:
            creatures = json.load(f).get("creatures", [])
        # The wiki keeps a picture for most of them under four different
        # naming habits; el_creature_images.py works out which and
        # leaves the answer here. A creature without one shows no box.
        art = {}
        if os.path.exists(CREATURE_IMG_FILE):
            with open(CREATURE_IMG_FILE, encoding="utf-8") as f:
                art = json.load(f).get("images", {})
        for c in creatures:
            a = art.get(c["name"])
            if a:
                c["img"] = a["file"]
                c["imgThumb"] = a.get("thumb") or a["file"]
                c["imgSmall"] = bool(a.get("small"))
                # An invasion variant borrows the ordinary creature's
                # picture, and the page says so rather than implying
                # the artwork is of this exact spawn.
                if a.get("of"):
                    c["imgOf"] = a["of"]
        for r in con.execute("""
                SELECT LOWER(i.name) n, i.name real, MAX(l.price) p,
                       (SELECT bot FROM listing x WHERE x.item_id = i.item_id
                         AND x.side='buy' AND IFNULL(x.quantity,0) <> 0
                        ORDER BY x.price DESC LIMIT 1) b
                FROM item i JOIN listing l ON l.item_id = i.item_id
                WHERE l.side='buy' AND IFNULL(l.quantity,0) <> 0
                GROUP BY i.item_id"""):
            pays[r["n"]] = {"price": r["p"], "bot": r["b"],
                            "name": r["real"]}
        # Every item the bots have ever carried, not only the ones
        # somebody is buying today. A daily can ask for something with
        # no live offer, and that item still has a name and a picture.
        known_items = {}
        for r in con.execute("SELECT name FROM item"):
            known_items[r["name"].lower()] = r["name"]

        def how_many(text):
            """
            The most a drop count can mean. The wiki writes a number
            however it likes - "4", "0-35", "2,800", "~200k-835k" - and
            a Castellan's whole worth is in the k.

            None where it has written "??" instead of a number. That is
            not one: a Meltean's gold is simply not recorded, and
            counting it as a single coin put a wave of thirty of them
            at thirty gold.
            """
            top = str(text or "1").split("-")[-1].strip().lower()
            mult = 1
            if top.endswith("k"):
                mult, top = 1_000, top[:-1]
            elif top.endswith("m"):
                mult, top = 1_000_000, top[:-1]
            top = top.replace(",", "").replace(" ", "")
            try:
                return int(float(top) * mult)
            except ValueError:
                return None if "?" in top else 1

        def price_drops(rows, skip=None):
            """
            What a drop is worth, and the most it can be worth, since
            a drop of "0-35 Gold coins" is a range rather than a number.

            A creature that fights in both an instance and an invasion
            has a drop table for each, and the two must not be added
            together: skip says which fight is not being counted.
            """
            worth = 0
            for d in rows:
                name = (d.get("item") or "").lower()
                # The wiki writes plurals; bots do not.
                hit = pays.get(name) or pays.get(name.rstrip("s"))
                if name in ("gold coins", "gold coin"):
                    hit = {"price": 1, "bot": None}
                if not hit:
                    continue
                d["pays"] = hit["price"]
                d["bot"] = hit["bot"]
                many = how_many(d.get("n"))
                # An item with no amount against it means one of it.
                # Gold is the exception: nothing drops a single coin,
                # so a gold line with no number is a number nobody has
                # written down.
                if name in ("gold coins", "gold coin") and not d.get("n"):
                    many = None
                if many is None:
                    # Priced, but nobody has written down how many.
                    d["unknown"] = True
                    continue
                d["most"] = hit["price"] * many
                if d.get("where") != skip:
                    worth += d["most"]
            return worth

        priced = 0
        for c in creatures:
            # Two figures, because the same creature pays differently
            # inside an instance. They are equal for everything whose
            # page lists one drop table, which is nearly everything.
            c["worth"] = price_drops(c.get("drops", []), skip="instance")
            c["worthInst"] = price_drops(c.get("drops", []), skip="invasion")
            price_drops(c.get("rare", []))
            # Something it drops has no recorded amount, so every figure
            # for this creature is a floor rather than a total.
            if any(d.get("unknown") for d in c.get("drops", [])):
                c["more"] = True
            if c["worth"] or c["worthInst"]:
                priced += 1
        print(f"  {len(creatures)} creatures, {priced} with a price on "
              f"their drops")

    # What is behind each instance door, wave by wave, from the wiki's
    # Instances page. The creature pages name which instances a creature
    # turns up in, but not how many spawn, nor who may go in, and the
    # order they implied was wrong - the Second Swamp is for 100-120 and
    # the Second Mountain for 120-140, not the other way about.
    instances, instance_how = [], {}
    if os.path.exists(INSTANCES_FILE):
        with open(INSTANCES_FILE, encoding="utf-8") as f:
            held = json.load(f)
        instances = held.get("instances", [])
        instance_how = held.get("how", {})
        by_name = {c["name"]: c for c in creatures}
        creatures_in = 0
        for one in instances:
            for wave in one.get("waves", []):
                for opt in wave:
                    c = by_name.get(opt["creature"])
                    if not c:
                        continue
                    creatures_in += 1
                    # Enough to draw the row without carrying the whole
                    # creature again; the link goes to the full page.
                    opt["worth"] = c.get("worthInst") or c.get("worth") or 0
                    if c.get("more"):
                        opt["more"] = True
                    opt["health"] = c.get("material")
                    opt["att"] = c.get("attack")
                    opt["def"] = c.get("defense")
                    if c.get("imgThumb"):
                        opt["img"] = c["imgThumb"]
        # The photograph of the place. Keyed by file rather than by
        # instance because two of the six run on the swamp map and two
        # on the mountain, so four pictures cover all six.
        if os.path.exists(INSTANCE_IMAGES_FILE):
            with open(INSTANCE_IMAGES_FILE, encoding="utf-8") as f:
                shots = json.load(f).get("shots", {})
            for one in instances:
                shot = shots.get(one.get("pic") or "")
                if shot:
                    one["img"] = shot["file"]
                    one["thumb"] = shot["thumb"]

        waves = sum(len(one.get("waves", [])) for one in instances)
        print(f"  {len(instances)} instances, {waves} waves, "
              f"{creatures_in} creature slots priced, "
              f"{sum(1 for i in instances if i.get('img'))} with a photograph")

    # The maps. Every page lists what harvests there, what hunts there,
    # who stands where and which maps it leads to; this joins that to
    # what we already hold - what a harvestable is worth at a bot, what
    # a creature is worth to kill, which NPC starts a quest - because
    # the joining is the only part the wiki cannot do for itself.
    # Guild rosters. Who is in which guild is not published anywhere, so
    # this comes from guild.txt, which someone keeps by hand.
    guilds = []
    try:
        import el_players
        rosters = el_players.read_guilds("guild.txt")
    except Exception as e:
        rosters = {}
        print(f"  could not read guild.txt: {e}")
    for tag, g in rosters.items():
        guilds.append({"tag": tag, "name": g["name"],
                       "colour": g.get("colour"),
                       "members": g["members"]})
    if guilds:
        print("  " + ", ".join(f"{g['name']} [{g['tag']}] {len(g['members'])}"
                               for g in guilds))

    # The quest guide, already parsed by el_quests.py. Missing is fine:
    # the tab simply does not appear.
    quests, quest_sections = [], []
    if os.path.exists(QUESTS_FILE):
        with open(QUESTS_FILE, encoding="utf-8") as f:
            qd = json.load(f)
        quests = qd.get("quests", [])
        quest_sections = qd.get("sections", [])

        # The guide never says which items a rank of worship wants, nor
        # whether they go in your inventory or your storage. The wiki
        # does, so those tables are attached to the god write-ups.
        if os.path.exists(GODS_FILE):
            with open(GODS_FILE, encoding="utf-8") as f:
                by_god = {g["god"].lower(): g
                          for g in json.load(f).get("gods", [])}
            attached = 0
            for q in quests:
                m = re.search(r"\(([^)]+)\)", q.get("name", ""))
                hit = by_god.get(m.group(1).strip().lower()) if m else None
                if hit:
                    q["ranks"] = hit["ranks"]
                    q["rankColumns"] = hit["columns"]
                    attached += 1
            print(f"  rank tables on {attached} god pages")
            # The same tables say what each rank is worth, which the
            # experience sums need. Read rather than assumed, because
            # the gods are not uniform: "Unlike the other gods, Zarin
            # has a maximum rank of 4 and offers only up to +16%".
            for one in by_god.values():
                skill = (one.get("title") or "").split()[0]
                col = next((c for c in one.get("columns") or []
                            if "experience" in c.lower()), None)
                if not skill or not col:
                    continue
                pct = {}
                for row in one.get("ranks") or []:
                    try:
                        pct[int(str(row.get("Rank", "")).strip())] = float(
                            re.sub(r"[^\d.+-]", "", str(row.get(col, ""))) or 0)
                    except ValueError:
                        continue
                if pct:
                    god_pct[skill] = {"god": one["god"], "pct": pct,
                                      "max": max(pct), "min": min(pct)}
            print(f"  {len(god_pct)} skills have a god, "
                  + ", ".join(f"{s} to +{int(v['pct'][v['max']])}%"
                              for s, v in sorted(god_pct.items())
                              if v["pct"][v["max"]] != 20) + " and the rest to +20%")

        # The guide names who a quest starts with but has no pictures.
        # The wiki has a portrait for nearly all of them. The guide
        # writes "Elle, Valley of the Dwarves", so the name is cut at
        # the first comma or bracket to match.
        if os.path.exists(NPC_IMG_FILE):
            with open(NPC_IMG_FILE, encoding="utf-8") as f:
                faces = json.load(f).get("npcs", {})
            drawn = 0
            for q in quests:
                who = re.split(r"\s*[,\[(]", q.get("npc") or "")[0].strip()
                hit = faces.get(who)
                if hit:
                    q["npcImg"] = hit["file"]
                    q["npcName"] = who
                    drawn += 1
            print(f"  portraits on {drawn} of {len(quests)} quests")

        # The guide says a daily "provides a number of furs, skins and
        # other creature parts", which is true and no use. The lists do
        # exist and el_dailies.py fetches them. Each task is priced at
        # what the bots are paying, which is the one thing the lists
        # cannot tell you and the thing that decides whether a task is
        # worth doing.
        if os.path.exists(DAILIES_FILE):
            with open(DAILIES_FILE, encoding="utf-8") as f:
                dailies = json.load(f).get("dailies", {})

            # "Chain Mail" and "chainmail", "Lily" and the game's
            # own "Lilly", "Defence" and "Defense": the quest pages and
            # the bots do not spell alike, so names are matched with
            # the punctuation and spacing taken out and a few known
            # disagreements folded together first.
            def squash(text):
                low = re.sub(r"[^a-z0-9 ]", " ", (text or "").lower())
                low = low.replace("defence", "defense")
                low = low.replace("raccoon", "racoon")
                return "".join(low.split())

            def forms(text):
                """
                The spellings a task's wording might be filed under.

                A job often carries where to do it - "imps in sewers",
                "Armed Skeleton in Ruby Mine" - and that belongs in
                the place column, not in the creature's name. No EL
                creature or item has " in " inside its name.
                """
                plain = re.sub(r"[^a-z0-9 ]", " ", (text or "").lower())
                plain = re.sub(r"\s+in\s+\w.*$", "", plain)
                words = plain.split()
                if not words:
                    return []
                out = [" ".join(words)]
                last = words[-1]
                stems = []
                if last.endswith("ies") and len(last) > 4:
                    stems += [last[:-3] + "y", last[:-3] + "ly"]
                if last.endswith("ves") and len(last) > 4:
                    stems += [last[:-3] + "f", last[:-3] + "fe"]
                if last.endswith("es") and len(last) > 3:
                    stems.append(last[:-2])
                if last.endswith("s") and len(last) > 3:
                    stems.append(last[:-1])
                out += [" ".join(words[:-1] + [s]) for s in stems]
                return out

            def index_of(names):
                by_key, by_bag = {}, {}
                for real in names:
                    by_key.setdefault(squash(real), real)
                    bag = tuple(sorted(w.rstrip("s") for w in
                                       re.sub(r"[^a-z0-9 ]", " ",
                                              real.lower()).split()))
                    if len(bag) >= 3:
                        by_bag.setdefault(bag, real)
                return by_key, by_bag

            item_key, item_bag = index_of(known_items.values())
            beast_key, beast_bag = index_of(c["name"] for c in creatures)

            def match(text, by_key, by_bag):
                """A task's wording to a name we hold, or None."""
                for one in forms(text):
                    hit = by_key.get(squash(one))
                    if hit:
                        return hit
                # Last resort: the same words in another order. "little
                # dragon blue scales" is a Little Blue Dragon Scale.
                # Three words or more only, where two different things
                # sharing a word bag is unlikely.
                for one in forms(text):
                    bag = tuple(sorted(w.rstrip("s") for w in one.split()))
                    if len(bag) >= 3 and bag in by_bag:
                        return by_bag[bag]
                return None

            tasks = priced_tasks = named = 0
            for quest, one in dailies.items():
                for row in one.get("asks", []):
                    tasks += 1
                    # Haidir sends you to kill things; everyone else
                    # wants things handed over.
                    beast = match(row.get("what"), beast_key, beast_bag)
                    if beast:
                        row["creature"] = beast
                        named += 1
                        continue
                    name = match(row.get("what"), item_key, item_bag)
                    if not name:
                        continue
                    # The bots' own spelling, not the quest page's.
                    row["item"] = name
                    named += 1
                    hit = pays.get(name.lower())
                    if not hit:
                        continue
                    row["each"] = hit["price"]
                    if row.get("n"):
                        row["cost"] = hit["price"] * row["n"]
                        priced_tasks += 1
            for q in quests:
                if q["name"] in dailies:
                    q["asks"] = dailies[q["name"]]["asks"]
                    q["asksSkill"] = dailies[q["name"]]["skill"]
                    q["asksFrom"] = dailies[q["name"]]["source"]
            print(f"  {len(dailies)} dailies with their lists, {tasks} "
                  f"tasks, {named} matched to an item or creature, "
                  f"{priced_tasks} priced at today's bots")

    # What the wiki calls a thing against what the game calls it, so a
    # recipe's ingredients can be found in the bots' own item list.
    aliases = {}
    if os.path.exists(ALIASES_FILE):
        with open(ALIASES_FILE, encoding="utf-8") as f:
            aliases = json.load(f).get("aliases", {})
        print(f"  {len(aliases)} item names mapped to the game's spelling")

    npc_pics = {}
    if os.path.exists(NPC_IMG_FILE):
        with open(NPC_IMG_FILE, encoding="utf-8") as f:
            npc_pics = {k: v["file"] for k, v in
                        json.load(f).get("npcs", {}).items() if v.get("file")}

    maps = map_rows          # read further up, to check the shorthand
    if maps:
        pics = {}
        if os.path.exists(MAP_IMAGES_FILE):
            with open(MAP_IMAGES_FILE, encoding="utf-8") as f:
                pics = json.load(f).get("maps", {})
        beasts = {c["name"].lower(): c for c in creatures}
        quest_npc = {}
        for q in quests:
            bare = re.split(r"\s*[,\[(]", q.get("npc") or "")[0].strip()
            if bare:
                quest_npc.setdefault(bare.lower(), q["name"])
        # Which bots stand on which map. A bot's location is the map
        # name, sometimes with the town after a dash.
        here = {}
        for r in con.execute("""SELECT name, location, map_x, map_y, online
                                FROM bot WHERE location IS NOT NULL"""):
            key = r["location"].split(" - ")[0].strip().lower()
            here.setdefault(key, []).append(
                {"name": r["name"], "where": r["location"],
                 "x": r["map_x"], "y": r["map_y"], "online": r["online"]})

        joined = 0
        for m in maps:
            art = pics.get(m["name"])
            if art:
                m["img"], m["thumb"] = art["file"], art["thumb"]
            for h in m.get("harvest", []):
                low = h["name"].lower()
                known = harvestables.get(low)
                if known:
                    h["lvl"] = known.get("lvl")
                    joined += 1
                hit = pays.get(low) or pays.get(low.rstrip("s"))
                if hit:
                    h["pays"] = hit["price"]
                    h["item"] = hit.get("name") or h["name"]
            for c in m.get("creatures", []):
                beast = beasts.get(c["name"].lower())
                if not beast:
                    continue
                joined += 1
                c["att"] = beast.get("attack")
                c["def"] = beast.get("defense")
                c["health"] = beast.get("material")
                c["worth"] = max(beast.get("worth") or 0,
                                 beast.get("worthInst") or 0)
                if beast.get("imgThumb"):
                    c["img"] = beast["imgThumb"]
            for n in m.get("npcs", []):
                got = quest_npc.get(n["name"].lower())
                if got:
                    n["quest"] = got
                    joined += 1
            m["bots"] = here.get(m["name"].lower(), [])
            # A storage NPC is the thing everybody is actually walking
            # towards, so it is worth saying out loud.
            m["storage"] = [n for n in m.get("npcs", [])
                            if re.search(r"\bstorage\b",
                                         n.get("what") or "", re.I)]
        print(f"  {len(maps)} maps, {joined} of their entries joined to "
              f"something we already knew, "
              f"{sum(1 for m in maps if m.get('img'))} with a drawing")

        print(f"  {len(quests)} quests in {len(quest_sections)} sections")

    # What each special day does, and what a stone to start it costs.
    # A day you can summon is only useful if you know the price, so the
    # cheapest sell listing for each stone is attached here.
    effects = load_special_days()
    cheapest = {r["n"]: {"price": r["p"], "bot": r["b"]} for r in
                con.execute("""
        SELECT LOWER(i.name) n, MIN(l.price) p,
               (SELECT bot FROM listing x WHERE x.item_id = i.item_id
                 AND x.side='sell' AND IFNULL(x.quantity,0) <> 0
                ORDER BY x.price LIMIT 1) b
        FROM item i JOIN listing l ON l.item_id = i.item_id
        WHERE l.side='sell' AND IFNULL(l.quantity,0) <> 0
        GROUP BY i.item_id""")}
    for _name, _v in effects.items():
        for _field in ("stone", "removal"):
            _item = _v.get(_field)
            if _item:
                _v[_field + "Price"] = cheapest.get(_item.lower())
    missing_stones = sorted({v[f] for v in effects.values()
                             for f in ("stone", "removal")
                             if v.get(f) and not v.get(f + "Price")})
    if missing_stones:
        print(f"  {len(missing_stones)} day stones no bot is selling: "
              + ", ".join(missing_stones[:4])
              + (" ..." if len(missing_stones) > 4 else ""))

    # Mercator's log of every special day ever recorded: when it ran, and
    # whether it came round naturally or a player paid for a stone. This is
    # what turns the reference table into a record of how the game actually
    # behaves.
    day_log, day_stats, summoners = [], {}, []
    day_totals, day_ranks = None, None
    clock = None
    if "special_day_log" in tables:
        # Mercator records the same announcement more than once - twice at
        # the same minute, or a minute apart - so a run of the same day
        # close together is one event as far as a reader is concerned.
        prev_name, prev_at = None, None
        for r in con.execute("""SELECT name, donated_by, game_day, game_month,
                                game_year, game_time, at FROM special_day_log
                                ORDER BY at DESC, id DESC LIMIT 200"""):
            if len(day_log) >= 60:
                break
            try:
                at = datetime.fromisoformat(r["at"]) if r["at"] else None
            except ValueError:
                at = None
            if (r["name"] == prev_name and at and prev_at
                    and abs((prev_at - at).total_seconds()) < 900):
                continue
            prev_name, prev_at = r["name"], at
            by = (r["donated_by"] or "").strip()
            day_log.append({
                "name": r["name"],
                "by": None if by.lower() in ("natural", "") else by,
                "when": (r["game_day"] and
                         f"{r['game_day']}-{str(r['game_month']).zfill(2)}-"
                         f"{str(r['game_year']).zfill(4)}"),
                "clock": r["game_time"],
                "at": (r["at"] or "")[:16].replace("T", " "),
            })
        for r in con.execute("""
                SELECT name, COUNT(*) times,
                       SUM(CASE WHEN LOWER(IFNULL(donated_by,'')) = 'natural'
                                THEN 1 ELSE 0 END) natural_times,
                       MAX(at) last
                FROM special_day_log GROUP BY LOWER(name)"""):
            day_stats[r["name"].lower()] = {
                "times": r["times"],
                "natural": r["natural_times"],
                "summoned": r["times"] - r["natural_times"],
                "last": (r["last"] or "")[:10],
            }
        # Everyone who has ever put a day stone down, with the day they
        # reach for most often.
        favourite = {}
        for r in con.execute("""
                SELECT LOWER(donated_by) who, name, COUNT(*) c
                FROM special_day_log
                WHERE LOWER(IFNULL(donated_by,'')) NOT IN ('natural','')
                GROUP BY LOWER(donated_by), LOWER(name)
                ORDER BY c DESC"""):
            favourite.setdefault(r["who"], {"day": r["name"], "n": r["c"]})
        for r in con.execute("""
                SELECT donated_by name, LOWER(donated_by) who, COUNT(*) c,
                       MIN(at) first, MAX(at) last
                FROM special_day_log
                WHERE LOWER(IFNULL(donated_by,'')) NOT IN ('natural','')
                GROUP BY LOWER(donated_by)
                ORDER BY c DESC, LOWER(donated_by)"""):
            fav = favourite.get(r["who"], {})
            summoners.append({"name": r["name"], "n": r["c"],
                              "fav": fav.get("day"), "favN": fav.get("n"),
                              "first": (r["first"] or "")[:10],
                              "last": (r["last"] or "")[:10]})

        # Which days turn up most, which get paid for most, and how the
        # whole thing has gone year by year.
        day_ranks = {"common": [], "paid": [], "years": []}
        for r in con.execute("""
                SELECT name, COUNT(*) c,
                       SUM(CASE WHEN LOWER(IFNULL(donated_by,'')) = 'natural'
                                THEN 0 ELSE 1 END) paid
                FROM special_day_log GROUP BY LOWER(name)"""):
            row = {"name": r["name"], "n": r["c"], "paid": r["paid"]}
            day_ranks["common"].append(row)
        day_ranks["paid"] = sorted(day_ranks["common"],
                                   key=lambda x: -x["paid"])[:8]
        day_ranks["common"] = sorted(day_ranks["common"],
                                     key=lambda x: -x["n"])[:8]
        for r in con.execute("""
                SELECT substr(at, 1, 4) y, COUNT(*) c,
                       SUM(CASE WHEN LOWER(IFNULL(donated_by,'')) = 'natural'
                                THEN 0 ELSE 1 END) paid
                FROM special_day_log WHERE at IS NOT NULL
                GROUP BY y ORDER BY y"""):
            if r["y"] and r["y"].isdigit():
                day_ranks["years"].append({"y": r["y"], "n": r["c"],
                                           "paid": r["paid"]})

        # Headline numbers for the panel above the table.
        tot, nat = con.execute("""
            SELECT COUNT(*), SUM(CASE WHEN LOWER(IFNULL(donated_by,''))
                 = 'natural' THEN 1 ELSE 0 END) FROM special_day_log""").fetchone()
        since = con.execute(
            "SELECT MIN(at) FROM special_day_log").fetchone()[0]
        day_totals = {"all": tot, "paid": tot - (nat or 0),
                      "players": len(summoners),
                      "since": (since or "")[:4],
                      "centurions": sum(1 for x in summoners if x["n"] >= 100)}
        for name, v in effects.items():
            st = day_stats.get(name.lower())
            if st:
                v["seen"] = st

    # The game capitalises its own day names inconsistently ("Leonard's
    # day" one place, "Leonard's Day" another), so they are matched
    # without case.
    by_lower = {k.lower(): v for k, v in effects.items()}

    # The last reading of the game clock. A game day is six real hours -
    # measured off 19,000 announcements, not assumed - so the page can run
    # the clock forward from here and only needs a fresh reading to correct
    # for the server having been down.
    clock = None
    if "game_clock" in tables:
        c = con.execute("""SELECT at, day, month, year, hour, minute,
                           warning, monsters FROM game_clock
                           ORDER BY at DESC LIMIT 1""").fetchone()
        if c and c["hour"] is not None:
            clock = {"at": c["at"], "day": c["day"], "month": c["month"],
                     "year": c["year"], "h": c["hour"], "m": c["minute"],
                     "warning": c["warning"], "monsters": c["monsters"]}
            # Mercator leaves the last warning in place long after the
            # invasion is over, so what matters is when the text first
            # appeared, not that it is there now. An old one is dropped.
            if c["warning"]:
                since = c["at"]
                for prev in con.execute("""SELECT at, warning FROM game_clock
                                           WHERE at < ? ORDER BY at DESC
                                           LIMIT 48""", (c["at"],)):
                    if (prev["warning"] or "") != c["warning"]:
                        break
                    since = prev["at"]
                clock["warnSince"] = since

            # A count on its own is no use. "4,270 still up" does not
            # say where to go, and the warning beside it cannot say
            # either: through Friday night the count climbed to 5,427
            # while the warning still read "the invasion is over" - it
            # is the scheduled system's text, and a moderator placing
            # monsters by hand does not touch it.
            #
            # So the place comes from the only source that has it: the
            # moderator's own broadcast. The count is walked back to
            # the reading where it first rose above zero, and the
            # broadcasts over that span are read for a map name. When
            # none of them named one - a moderator can place monsters
            # and say nothing - the page says so rather than guessing.
            if c["monsters"]:
                spell = [dict(c)]
                floor = c["at"]
                for prev in con.execute("""SELECT at, monsters FROM game_clock
                                           WHERE at < ? ORDER BY at DESC
                                           LIMIT 60""", (c["at"],)):
                    floor = prev["at"]
                    if not prev["monsters"]:
                        break
                    spell.append(dict(prev))
                spell.reverse()
                clock["upSince"] = spell[0]["at"]
                clock["upFirst"] = spell[0]["monsters"]
                clock["readings"] = [[r["at"][11:16], r["monsters"]]
                                     for r in spell]
                # Back to the last reading that saw nothing, less a
                # quarter of an hour, because a moderator announces the
                # place before the monsters are there to be counted.
                try:
                    look = (datetime.fromisoformat(floor)
                            - timedelta(minutes=15)).isoformat()
                except (TypeError, ValueError):
                    look = floor
                # Named apart from the maps list this file already
                # holds: "maps" here would quietly replace all 170 of
                # them with the one this invasion is in.
                up_maps, up_mods, up_said = [], [], []
                if "event_log" in tables:
                    for r in con.execute("""SELECT who, message, at
                            FROM event_log
                            WHERE what IN ('mod invasion', 'invaders left')
                              AND at >= ? AND at <= ? ORDER BY at""",
                                         (look, c["at"])):
                        for one in maps_in(r["message"] or ""):
                            if one not in up_maps:
                                up_maps.append(one)
                        if r["who"] and r["who"] not in up_mods:
                            up_mods.append(r["who"])
                        up_said.append({
                            "who": r["who"], "at": (r["at"] or "")[:16],
                            "said": re.sub(
                                r"^(?:#Message from\s+)?[\w\-]{2,20}:\s*",
                                "", r["message"] or "").strip()[:220]})
                clock["where"] = up_maps
                clock["upMods"] = up_mods
                clock["upSaid"] = up_said[-4:]

    # The in-game calendar, and what today's day actually does.
    today, recent_days = None, []
    if "game_day" in tables:
        gcols = {r["name"] for r in con.execute("PRAGMA table_info(game_day)")}
        src_col = "source" if "source" in gcols else "NULL AS source"
        row = con.execute(f"""SELECT day, month, year, special, first_seen,
                              last_seen, {src_col} FROM game_day
                              ORDER BY last_seen DESC, id DESC
                              LIMIT 1""").fetchone()
        if row:
            held = (datetime.fromisoformat(row["last_seen"])
                    - datetime.fromisoformat(row["first_seen"])).total_seconds()
            # Mercator publishes the clock live, so a reading from there is
            # good on sight. The bot site's header is not: it has shown the
            # same date for days, so a reading from it is only trusted once
            # we have watched it move.
            dates = con.execute("""SELECT COUNT(*) FROM
                (SELECT DISTINCT day, month, year FROM game_day)""").fetchone()[0]
            ticked = row["source"] == "mercator" or dates > 1
            stale = not ticked and held > 8 * 3600
            info = by_lower.get((row["special"] or "").lower(), {})
            today = {"day": row["day"], "month": row["month"],
                     "year": row["year"], "special": row["special"],
                     "kind": info.get("kind", "unknown"),
                     "what": info.get("what"), "seen": row["last_seen"],
                     "stale": stale, "ticked": ticked,
                     "heldHours": round(held / 3600, 1)}
            if not ticked:
                print(f"  the in-game date has read the same for "
                      f"{held / 3600:.0f} hours and has never changed, "
                      f"so it is shown as unconfirmed")
        for r in con.execute("""SELECT day, month, year, special, last_seen
                                FROM game_day
                                ORDER BY last_seen DESC, id DESC LIMIT 25"""):
            e = by_lower.get((r["special"] or "").lower(), {})
            recent_days.append({"day": r["day"], "month": r["month"],
                                "year": r["year"], "special": r["special"],
                                "kind": e.get("kind", "unknown"),
                                "what": e.get("what"),
                                "seen": r["last_seen"][:16].replace("T", " ")})
        if effects:
            known = {k.lower() for k in effects}
            seen = {(r["special"] or "").lower() for r in con.execute(
                "SELECT DISTINCT special FROM game_day")}
            for odd in sorted(seen - known):
                print(f"  special day not in {SPECIAL_DAYS_FILE}: {odd!r}")


    # What has moved since yesterday, worked out here so the page gets a
    # short answer rather than the whole history.
    movements, span_hours = [], None
    first_run = con.execute("""SELECT MIN(started_at) FROM run
                               WHERE finished_at IS NOT NULL""").fetchone()[0]
    if first_run:
        day_ago = (datetime.now(timezone.utc)
                   - timedelta(hours=24)).isoformat(timespec="seconds")
        ref = max(day_ago, first_run)
        span_hours = round((datetime.now(timezone.utc)
                            - datetime.fromisoformat(ref)).total_seconds()
                           / 3600, 1)
        then = {r["item_id"]: r["p"] for r in con.execute("""
            SELECT item_id, MIN(price) p FROM price_history
            WHERE side='sell' AND first_seen <= ? AND last_seen >= ?
            GROUP BY item_id""", (ref, ref))}
        now_cheapest = {r["item_id"]: r["p"] for r in con.execute("""
            SELECT item_id, MIN(price) p FROM listing
            WHERE side='sell' AND IFNULL(quantity,0) <> 0
            GROUP BY item_id""")}
        iname = {r["item_id"]: r["name"]
                 for r in con.execute("SELECT item_id, name FROM item")}
        for iid, was in then.items():
            now_p = now_cheapest.get(iid)
            if now_p is None or not was or now_p == was:
                continue
            pct = (now_p - was) / was * 100
            if abs(pct) >= 1:
                movements.append({"item": iname.get(iid, "?"), "was": was,
                                  "now": now_p, "pct": pct})
        movements.sort(key=lambda mv: -abs(mv["pct"]))
        movements = movements[:40]

    # price history, for a sparkline / "changed recently" flag later
    hist_count = con.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]
    runs = con.execute("""SELECT COUNT(*) FROM run
                          WHERE finished_at IS NOT NULL""").fetchone()[0]
    last = con.execute("""SELECT MAX(last_seen) FROM listing""").fetchone()[0]

    con.close()

    for it in items.values():
        it["sell"].sort(key=lambda x: x["price"])
        it["buy"].sort(key=lambda x: -x["price"])

    return {
        "items": sorted(items.values(), key=lambda x: x["name"].lower()),
        "bots": bots,
        "recipes": sorted(recipes, key=lambda r: r["item"].lower()),
        "players": sorted(players, key=lambda p: p["name"].lower()),
        "skills": skills,
        "movers": movers,
        "moves": movements,
        "today": today,
        "days": recent_days,
        "dayLog": day_log,
        "summoners": summoners,
        "dayTotals": day_totals,
        "clock": clock,
        "finders": finders,
        "donors": donors,
        "speakers": speakers,
        "modInvasions": mod_invasions,
        "invasions": invasions,
        "eventLog": event_log,
        "eventTotals": event_totals,
        "online": online,
        "creatures": creatures,
        "instances": instances,
        "instanceHow": instance_how,
        "maps": maps,
        "aliases": aliases,
        "npcPics": npc_pics,
        "achPlayers": ach_players,
        "achKinds": ach_kinds,
        "guilds": guilds,
        "quests": quests,
        "questSections": quest_sections,
        "dayRanks": day_ranks,
        "dayRef": effects,
        "expDays": exp_days(effects),
        "expRules": EXP_RULES,
        "godPct": god_pct,
        "harvestables": harvestables,
        "meta": {
            "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "lastScrape": last,
            "runs": runs,
            "botCount": len(bots),
            "itemCount": len(items),
            "listingCount": sum(len(i["sell"]) + len(i["buy"])
                                for i in items.values()),
            "historyRows": hist_count,
            "imgBase": IMG_BASE,
            "beastImgBase": CREATURE_IMG_BASE,
            "badgeBase": BADGE_BASE,
            "mapOrder": [m for maps in CONTINENTS.values() for m in maps],
            "npcBase": NPC_IMG_BASE,
            "mapBase": MAP_IMG_BASE,
            "instBase": INSTANCE_IMG_BASE,
            "unknownMaps": sorted(unknown_maps),
            "recipeCount": len(recipes),
            "playerCount": sum(1 for p in players if not p["private"]),
            "privateCount": sum(1 for p in players if p["private"]),
            "moveSpanHours": span_hours,
        },
    }


HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EL Headquarters</title>
<!-- Without these the tab shows the browser's grey globe. The SVG is
     what every current browser uses; the PNG is for the ones that will
     not take an SVG, and for a bookmark or a phone home screen. -->
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/favicon.png" sizes="32x32" type="image/png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="theme-color" content="#0f1512">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,600;9..144,700&family=Archivo:wght@400;500;600&display=swap" rel="stylesheet">
<style>
  :root {
    --ground:  #0f1512;
    --panel:   #172019;
    --raised:  #1e2922;
    --line:    #2e3a31;
    --line-2:  #42513f;
    --ink:     #ece7d8;
    --muted:   #a3a08c;
    --dim:     #7f7d6c;
    --brass:   #dcb04a;
    --brass-d: #6b5420;
    --patina:  #6fa79b;
    --patina-d:#2c4a45;
    --rust:    #b4603f;
    --t-xs: 11.5px;   /* column labels, chips          */
    --t-sm: 13px;     /* secondary lines under a value */
    --t-md: 14.5px;   /* tables and body               */
    --t-lg: 16px;     /* section headings              */
    --display: "Fraunces", Georgia, serif;
    --ui: "Archivo", system-ui, -apple-system, "Segoe UI", sans-serif;
  }
  * { box-sizing: border-box; }
  html { -webkit-text-size-adjust: 100%; }
  body {
    margin: 0; background: var(--ground); color: var(--ink);
    font: 400 15px/1.5 var(--ui);
  }
  .wrap { max-width: 1240px; margin: 0 auto; padding: 0 22px; }
  .num, th.num { font-variant-numeric: tabular-nums; }

  /* masthead ------------------------------------------------------- */
  .mast { border-bottom: 1px solid var(--line); }
  .mast { background: linear-gradient(180deg,
            rgba(220, 176, 74, .045), transparent 70%); }
  .mast .wrap {
    display: flex; align-items: flex-end; justify-content: space-between;
    gap: 24px; flex-wrap: wrap; padding-top: 28px; padding-bottom: 20px;
  }
  .mark { font-family: var(--display); font-size: 34px; font-weight: 600;
          line-height: 1; letter-spacing: -.015em; color: var(--ink);
          text-decoration: none; display: inline-block; }
  .mark:hover em { color: var(--ink); }
  .mark em { font-style: normal; color: var(--brass); }
  .ledger { display: flex; gap: 26px; }
  .ledger div { text-align: right; }
  .ledger .n { font-family: var(--display); font-size: 19px; font-weight: 600;
               line-height: 1.1; font-variant-numeric: tabular-nums; }
  .ledger .k { font-size: 12px; color: var(--muted); }

  /* the floor ------------------------------------------------------ */
  .floor { border-bottom: 1px solid var(--line); background: var(--panel); }
  .floor .wrap { padding-top: 18px; padding-bottom: 20px; }
  .floor h2 { font-family: var(--display); font-weight: 400;
              font-size: var(--t-lg); margin: 0 0 12px; color: var(--muted); }

  /* controls ------------------------------------------------------- */
  .bar { border-bottom: 1px solid var(--line); }
  .bar .wrap { display: flex; align-items: center; gap: 18px;
               flex-wrap: wrap; padding-top: 0; }
  nav { display: flex; }
  nav button {
    background: none; border: 0; border-bottom: 2px solid transparent;
    color: var(--muted); padding: 14px 0; margin-right: 22px; cursor: pointer;
    font: 500 var(--t-md) var(--ui); transition: color .12s;
    display: inline-flex; align-items: center; gap: 7px;
  }
  .sprite { position: absolute; width: 0; height: 0; overflow: hidden; }
  .ic { width: 16px; height: 16px; flex: none; fill: none;
        stroke: currentColor; stroke-width: 1.6;
        stroke-linecap: round; stroke-linejoin: round; }
  /* The icon is a second way to read a label that is already there, so
     it is never the only thing carrying the meaning. */
  nav button .ic { opacity: .72; }
  nav button:hover .ic, nav button.on .ic { opacity: 1; }
  nav button:hover { color: var(--ink); }
  nav button.on { color: var(--brass); border-bottom-color: var(--brass); }
  .spacer { flex: 1; }
  /* Sits in the space the search box leaves on its own row, so it is on
     every page without taking a line of its own or asking to be read. */
  .saysomething { margin-left: auto; font-size: var(--t-sm);
                  color: var(--dim); white-space: nowrap; }
  .saysomething b { font-weight: 500; color: var(--brass); }
  /* Eleven tabs do not fit a phone. They scroll sideways rather than
     wrapping into two rows, and the search box drops below them. */
  @media (max-width: 860px) {
    .bar .wrap { gap: 10px; }
    nav { flex: 1 1 100%; overflow-x: auto; scrollbar-width: none;
          -webkit-overflow-scrolling: touch; }
    nav::-webkit-scrollbar { display: none; }
    nav button { margin-right: 18px; white-space: nowrap; padding: 12px 0; }
    nav button:last-child { margin-right: 2px; }
    input[type=search] { width: 100%; }
    .spacer { display: none; }
    /* On a phone it goes under the search box rather than beside it,
       and loses the half of the sentence that was only politeness. */
    .saysomething { margin-left: 0; flex: 1 1 100%; white-space: normal;
                    font-size: var(--t-xs); padding-bottom: 8px; }
  }
  input[type=search] {
    width: 260px; padding: 7px 11px; border-radius: 3px;
    border: 1px solid var(--line-2); background: var(--ground);
    color: var(--ink); font: 400 14px var(--ui);
  }
  input[type=search]::placeholder { color: #6a6a5c; }
  .walk { display: none; gap: 7px; align-items: center; color: var(--muted);
          font-size: 13.5px; cursor: pointer; user-select: none; }
  .walk input { accent-color: var(--brass); }
  .modes { display: none; align-items: center; gap: 0; font-size: 13px; }
  .modes .lbl { color: var(--muted); margin-right: 10px; }
  .modes button {
    background: none; border: 1px solid var(--line-2); border-right: 0;
    color: var(--muted); padding: 5px 11px; cursor: pointer;
    font: 400 12.5px var(--ui);
  }
  .modes button:first-of-type { border-radius: 3px 0 0 3px; }
  .modes button:last-of-type { border-right: 1px solid var(--line-2);
                               border-radius: 0 3px 3px 0; }
  .modes button:hover { color: var(--ink); }
  /* The experience controls. Laid out as labelled fields rather than
     the mode strip's segmented buttons, because these are four
     different questions rather than one choice of three. */
  .modes.xp { gap: 12px; flex-wrap: wrap; }
  .modes.xp label { display: inline-flex; align-items: center; gap: 5px;
    color: var(--muted); }
  .modes.xp input, .modes.xp select {
    background: var(--panel); color: var(--ink);
    border: 1px solid var(--line-2); border-radius: 3px;
    padding: 4px 6px; font: inherit; font-size: 13px; }
  .modes.xp input { width: 52px; }
  .modes.xp button { border-radius: 3px;
    border-right: 1px solid var(--line-2); }
  .modes.xp button.on { color: var(--ink); }
  .expnote { margin: 0 0 14px; font-size: 13px; color: var(--muted);
    max-width: 68ch; }
  .expnote b { color: var(--ink); font-weight: 500; }
  .modes button.on { color: var(--ground); background: var(--brass);
                     border-color: var(--brass); }
  .gathered { color: var(--patina); }
  .pills { display: flex; flex-wrap: wrap; gap: 7px; margin: 0 0 18px; }
  .pills .pill { background: none; border: 1px solid var(--line-2);
    color: var(--muted); padding: 5px 12px; border-radius: 3px;
    cursor: pointer; font: 400 12.5px var(--ui); }
  .pills .pill:hover { color: var(--ink); border-color: var(--brass); }
  .pills .pill.on { color: var(--ground); background: var(--brass);
                    border-color: var(--brass); }
  .namegrid { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 26px; }
  /* Two hundred names wrapped by their own widths is a jumble: nothing
     lines up and the eye has no column to follow. A grid of equal cells
     gives it rows and columns to read down instead. */
  /* Two hundred names want to be a list, not two hundred boxes: a box
     each is mostly border and padding and runs off the bottom of the
     screen. Plain names in columns fit on one. */
  .names { display: grid; gap: 0 14px; margin-bottom: 4px;
           grid-template-columns: repeat(auto-fill, minmax(106px, 1fr)); }
  .names.big { grid-template-columns: repeat(auto-fill, minmax(118px, 1fr));
               margin-bottom: 26px; }
  /* The names are the content here, not a note about it, so they are
     ink. At muted they sat at exactly the weight of the sentence above
     explaining them, which is the wrong way round. Brass was tried and
     is too much: 196 gold names is a wall, and brass means something
     elsewhere on the page - spending it here would cheapen it. */
  .names > * { font-size: var(--t-sm); line-height: 1.75; color: var(--ink);
               text-decoration: none; white-space: nowrap; overflow: hidden;
               text-overflow: ellipsis; padding: 0 3px; border-radius: 2px; }
  .names a:hover { color: var(--brass); background: var(--panel); }
  .names span { color: var(--dim); }
  /* The map label sits beside its bots, not above them: most maps have
     only a few bots on, and a heading of its own doubled their height. */
  .land { margin-bottom: 18px; }
  .land > h3 { font-family: var(--display); font-weight: 500;
               font-size: var(--t-lg); color: var(--ink);
               margin: 0 0 6px; padding-bottom: 5px;
               border-bottom: 1px solid var(--line); }
  .land > h3 em { font-style: normal; font-family: var(--ui);
                  font-size: var(--t-xs); color: var(--dim);
                  letter-spacing: .06em; margin-left: 5px; }
  .land > h3 .count { color: var(--dim); font-size: var(--t-sm);
                      font-weight: 400; margin-left: 7px; }
  .maprow { display: grid; grid-template-columns: 136px 1fr; gap: 0 18px;
            align-items: baseline; padding: 3px 0; }
  .maprow h4 { font-family: var(--ui); font-size: var(--t-xs);
               font-weight: 500; letter-spacing: .04em; color: var(--dim);
               margin: 0; text-align: right; white-space: nowrap; }
  .maprow h4 span { color: var(--line-2); margin-left: 5px; }
  @media (max-width: 760px) {
    .maprow { grid-template-columns: 1fr; gap: 0; }
    .maprow h4 { text-align: left; margin-bottom: 1px; }
  }
  @media (max-width: 620px) {
    .names, .names.big {
      grid-template-columns: repeat(auto-fill, minmax(96px, 1fr)); }
  }
  /* A badge is a small drawing, so it is smoothed, and the chip turns
     into a row so the picture and the name sit beside each other. */
  .namegrid .chip:has(.badge) { display: inline-flex; align-items: center;
                                gap: 7px; padding: 4px 10px 4px 5px; }
  .badge { width: 26px; height: 26px; object-fit: contain; flex: none; }
  /* An NPC portrait is a drawing at 96 square, so it is smoothed. */
  .nm img.face { width: 28px; height: 28px; border-radius: 3px;
                 image-rendering: auto; }
  .qhead { display: flex; align-items: center; gap: 14px; margin: 0 0 4px; }
  .qhead img { width: 64px; height: 64px; border-radius: 4px; flex: none;
               background: var(--panel); border: 1px solid var(--line); }
  .qhead h2 { margin: 0; }
  .namegrid .chip { font-family: var(--sans); font-size: var(--t-sm);
          color: var(--muted); border: 1px solid var(--line-2);
          border-radius: 3px; padding: 5px 10px; text-decoration: none;
          line-height: 1.3; }
  .namegrid a.chip:hover { color: var(--ink); border-color: var(--brass);
                           background: var(--raised); }
  .namegrid .chip.trades { color: var(--ink); }
  .namegrid .chip span { display: block; font-size: var(--t-xs);
                         color: var(--dim); margin-top: 1px; }
  .evkind { font-family: var(--sans); font-size: 11px; letter-spacing: .03em;
            color: var(--muted); border: 1px solid var(--line-2);
            border-radius: 2px; padding: 2px 7px; white-space: nowrap;
            display: inline-flex; align-items: center; gap: 5px; }
  .evkind .ic { width: 12px; height: 12px; stroke-width: 1.8; }
  table.ranktable { width: 100%; border-collapse: collapse;
                   font-size: 13.5px; margin-bottom: 10px; }
  @media (max-width: 620px) {
    table.ranktable { font-size: 12px; }
    table.ranktable th, table.ranktable td { padding-right: 6px; }
    table.ranktable th:nth-child(4), table.ranktable td:nth-child(4) {
      display: none; }
  }
  table.ranktable th { font-family: var(--sans); font-size: 11px;
    font-weight: 500; letter-spacing: .04em; color: var(--muted);
    text-align: left; padding: 0 10px 6px 0;
    border-bottom: 1px solid var(--line); }
  table.ranktable td { padding: 7px 10px 7px 0;
                       border-bottom: 1px solid var(--line); }
  .put { font-family: var(--sans); font-size: 11px; letter-spacing: .03em;
         border: 1px solid var(--line-2); border-radius: 2px;
         padding: 2px 7px; white-space: nowrap; }
  .put.inventory { color: var(--brass); border-color: var(--brass); }
  .put.storage { color: var(--patina, var(--muted)); }
  .qnpc { font-size: 14.5px; margin: 2px 0 12px; }
  /* The item page's tables are narrow lists of two or three columns, so
     they are laid out to the content rather than stretched to the page. */
  table.itab { border-collapse: collapse; font-size: var(--t-md);
               margin-bottom: 4px; min-width: 340px; max-width: 620px; }
  table.itab th { text-align: left; color: var(--dim); font-weight: 500;
                  font-size: var(--t-sm); padding: 0 16px 7px 0;
                  border-bottom: 1px solid var(--line); white-space: nowrap; }
  table.itab td { padding: 8px 16px 8px 0;
                  border-bottom: 1px solid var(--line); }
  table.itab th.num, table.itab td.num { text-align: right;
                  font-variant-numeric: tabular-nums; }
  table.itab .wide { width: 99%; }
  table.itab th:last-child, table.itab td:last-child { padding-right: 0; }
  @media (max-width: 620px) {
    table.itab { min-width: 0; width: 100%; }
    table.itab th, table.itab td { padding-right: 9px; }
  }
  .note { color: var(--muted); font-size: var(--t-md); line-height: 1.55;
          max-width: 74ch; margin: -2px 0 14px; }
  .note b { color: var(--ink); }
  a.iname { color: inherit; text-decoration: none;
            border-bottom: 1px solid var(--line-2); }
  a.iname:hover { color: var(--brass); border-bottom-color: var(--brass); }
  .qnpc b { color: var(--brass); font-weight: 500; }
  .coord { font-family: var(--mono, monospace); font-size: 12.5px;
           color: var(--muted); }
  .qintro { font-size: 14.5px; max-width: 70ch; color: var(--ink);
            margin: 0 0 14px; }
  .qblock { margin-bottom: 26px; }
  .qblock h3 { font-family: var(--display); font-weight: 500;
               font-size: var(--t-lg); margin: 0 0 10px; color: var(--ink); }
  ul.plain { margin: 0; padding-left: 18px; font-size: 13.5px; }
  ul.plain li { padding: 3px 0; }
  ol.steps { margin: 0; padding-left: 20px; font-size: 14px;
             max-width: 78ch; }
  ol.steps > li { padding: 5px 0; line-height: 1.55; }
  ol.sub { list-style: lower-alpha; margin: 6px 0 2px; padding-left: 20px;
           font-size: 13.5px; color: var(--muted); }
  /* The guide's tables are set in spaces and some are very wide, so the
     block scrolls on its own rather than stretching the page. */
  .qblock { min-width: 0; }
  pre.guide { font: 12px/1.5 var(--mono, ui-monospace, monospace);
    color: var(--ink); background: var(--panel, rgba(255,255,255,.02));
    border: 1px solid var(--line); border-radius: 3px; padding: 12px 14px;
    overflow-x: auto; white-space: pre; max-width: 100%; }
  table.quests { table-layout: fixed; width: 100%; }
  table.quests td, table.quests th { overflow-wrap: anywhere; }
  @media (max-width: 620px) {
    /* Six columns do not fit a phone, so the dates go and the counts stay. */
    table.finders td:nth-child(n+5), table.finders th:nth-child(n+5) {
      display: none; }
    table.quests td:nth-child(4), table.quests th:nth-child(4) { display: none; }
    table.quests td:nth-child(3), table.quests th:nth-child(3) {
      font-size: 12px; }
    pre.guide { font-size: 10.5px; }
    ol.steps { padding-left: 16px; }
  }
  .pick { display: none; padding: 5px 9px; border-radius: 3px;
          border: 1px solid var(--line-2); background: var(--ground);
          color: var(--ink); font: 400 13px var(--ui); }
  .caveat { color: var(--muted); font-size: 12.5px; margin: -2px 0 12px; }
  .hidden-row td { color: var(--muted); }
  .rank { color: var(--muted); font-variant-numeric: tabular-nums; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; }
  .chips .tag { font-size: var(--t-xs); border: 1px solid var(--line-2);
          border-radius: 10px; padding: 2px 9px; color: var(--muted); }
  /* A wave number is one character wide and the three figures beside
     it are short, so left to itself the table hands them a third of the
     page each and the creatures end up squeezed into the middle with a
     gutter in front of them. The narrow columns are pinned and the
     creatures take what is left. */
  /* There are six to ten rows behind a door and a column 800 pixels
     wide to put them in, so the creatures are worth looking at here
     rather than squinting at a 20 pixel thumbnail. */
  .waves .nm { gap: 12px; }
  .waves .nm img, .waves .nm .noimg { width: 46px; height: 46px; }
  .waves td { vertical-align: middle; }
  .waves th:first-child, .waves td:first-child { width: 58px; }
  .waves th:nth-child(3), .waves td:nth-child(3) { width: 120px; }
  .waves th:last-child, .waves td:last-child { width: 130px; }
  /* The handful of facts that decide whether you can go in at all:
     level range, how many people, how long, how often. */
  .facts { display: flex; flex-wrap: wrap; gap: 6px; margin: -6px 0 10px; }
  /* maps ------------------------------------------------------------
     A map is a picture first: somebody opening one wants to see the
     shape of the place, then what is on it. */
  .mapgrid { display: grid; gap: 14px; margin-bottom: 8px;
             grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); }
  .mapcard { display: flex; flex-direction: column; gap: 3px;
             padding: 10px; text-decoration: none; color: inherit;
             border: 1px solid var(--line); border-radius: 3px;
             background: var(--panel); }
  .mapcard:hover { border-color: var(--brass); }
  .mapcard img, .mapcard .maptile { width: 100%; height: 108px;
            object-fit: cover; border-radius: 2px; margin-bottom: 5px;
            background: var(--ground); display: block; }
  .mapcard .mapname { font-family: var(--display); font-size: 16px; }
  .insidegrid { display: grid; gap: 18px 30px; margin-bottom: 8px;
                grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); }
  .insidecol h3 { font-family: var(--display); font-weight: 500;
                  font-size: 15px; margin: 0 0 4px;
                  padding-bottom: 4px;
                  border-bottom: 1px solid var(--line); }
  .insideone { display: flex; justify-content: space-between; gap: 10px;
               padding: 4px 0; text-decoration: none; color: var(--ink);
               font-size: var(--t-sm); border-bottom: 1px solid var(--line); }
  .insideone:hover { color: var(--brass); }
  /* An instance's photograph sits beside what it is worth, because
     the two answer the same question - is this one worth the walk to
     Ilie. The picture is of the place, not of a map, so it is given
     more room than a map drawing gets. */
  .insttop { display: flex; gap: 22px; align-items: flex-start;
             flex-wrap: wrap; margin-bottom: 14px; }
  .instshot { width: min(100%, 300px); border: 1px solid var(--line-2);
              border-radius: 3px; display: block; }
  .instside { flex: 1 1 340px; min-width: 0; }
  /* How an instance works is fifteen rules deep. Worth having and not
     worth reading twice, so it is folded away behind its own summary
     rather than set above six instances that most readers came for. */
  .howbox { margin: 0 0 20px; border: 1px solid var(--line);
            border-radius: 3px; background: var(--panel); }
  .howbox > summary { padding: 10px 14px; cursor: pointer;
                      color: var(--ink); font-size: var(--t-sm); }
  .howbox > summary:hover { color: var(--brass); }
  .howbox[open] > summary { border-bottom: 1px solid var(--line); }
  .howin { display: flex; flex-wrap: wrap; gap: 24px; padding: 14px; }
  .howcol { flex: 1 1 260px; min-width: 0; }
  .howcol h4 { margin: 0 0 7px; font-size: var(--t-sm); color: var(--brass);
               font-weight: 600; }
  .howcol ul { margin: 0; padding-left: 17px; font-size: 13px;
               color: var(--muted); }
  .howcol li { margin-bottom: 5px; }
  .maphead { display: flex; align-items: baseline; gap: 14px;
             flex-wrap: wrap; margin: 2px 0 16px; }
  .maphead h2 { font-family: var(--display); font-weight: 600;
                font-size: 26px; margin: 0; }
  /* The drawing and the description read together, so they sit
     together; the drawing is capped because past about 560px it stops
     telling you anything more. */
  .maptop { display: flex; gap: 26px; align-items: flex-start;
            margin-bottom: 22px; flex-wrap: wrap; }
  .mapbig { width: min(100%, 560px); border: 1px solid var(--line-2);
            border-radius: 3px; display: block; }
  .mapside { flex: 1 1 320px; min-width: 0; }
  /* Without a drawing there is nothing for the description to sit
     beside, and holding it to a column leaves a hole where a reader
     looks for the map. It runs wider instead. Nothing is written in
     the gap: 99 of the 170 have no drawing, and a line saying so on
     every one of them is 99 lines nobody asked for. */
  .maptop.nopic .mapabout, .maptop.nopic .mapnotes { max-width: 86ch; }
  .mapabout { max-width: 62ch; margin-bottom: 14px; }
  .mapnotes { max-width: 62ch; margin: 0 0 14px; padding-left: 18px;
              font-size: var(--t-sm); color: var(--muted); }
  .mapnotes li { margin-bottom: 4px; }
  .mapt td, .mapt th { padding: 6px 12px 6px 0; }
  .mapt .nm img, .mapt .nm .noimg { width: 26px; height: 26px; }
  /* A coordinate is read as a pair of numbers, so it is set as one. */
  .tile { font-family: var(--mono, ui-monospace, SFMono-Regular, Menlo,
          monospace); font-size: 12px; color: var(--muted); }
  /* The invasion board. Everywhere else on this site is brass on
     near-black and deliberately calm; this is the one page where
     something is on fire, so it gets the rust the special days use for
     a bad day, and nothing else does. */
  .invstate { display: flex; align-items: center; gap: 18px;
              border: 1px solid var(--line-2); border-left: 3px solid
              var(--brass); border-radius: 4px; padding: 16px 20px;
              background: var(--panel); margin: 2px 0 14px; }
  /* Solid, not outlined: a crescent drawn in 1.6px strokes at 40px
     reads as a scribble. The small ones in the chips keep the outline
     the rest of the icons use. */
  .invstate .moon { width: 40px; height: 40px; flex: none;
                    color: var(--brass); fill: currentColor;
                    stroke: none; }
  .invstate .big { font-family: var(--display); font-size: 30px;
                   line-height: 1; color: var(--brass);
                   font-variant-numeric: tabular-nums; }
  .invstate .says { color: var(--muted); font-size: var(--t-sm);
                    margin-top: 5px; }
  .invstate.up { border-left-color: var(--rust); }
  .invstate.up .moon { color: var(--rust); }
  .invstate.up .big { color: var(--rust); }
  /* The place, which is the part people act on. Set below the count
     and above everything else, because a number without a map is a
     fact nobody can use. */
  .where { margin-top: 7px; font-size: 15px; color: var(--ink); }
  .where a { font-weight: 500; }
  .wheresaid { margin-top: 6px; font-size: 13px; color: var(--muted); }
  /* No quote marks added: a moderator writing >wave 2 bethel - "soon"<
     already has a pair, and two sets read as a typo. */
  .wheresaid .qq { color: var(--ink); }
  .invstate .where { font-size: 18px; }
  /* A chip with a picture in it: a map pin, a clock, a megaphone. */
  .fact .ic { width: 12px; height: 12px; margin-right: 5px;
              vertical-align: -1px; opacity: .75; }
  /* What a moderator actually said, set apart from the clerical
     columns beside it so the page reads as a transcript. */
  .said .what { color: var(--ink); }
  .said tr td:first-child { width: 130px; }
  .said tr td:nth-child(2) { width: 110px; }
  /* On a phone those two columns leave the broadcast itself three
     words wide, so the time and the name give their width back. */
  @media (max-width: 620px) {
    .said tr td:first-child, .said tr td:nth-child(2) { width: auto; }
    .said tr td:first-child { white-space: normal; }
    .invstate { gap: 12px; padding: 14px; }
    .invstate .moon { width: 30px; height: 30px; }
    .invstate .big { font-size: 24px; }
  }
  /* One past invasion: its facts and then what was said, with air
     above so a run of them does not read as one long list. */
  .sess { margin-top: 20px; padding-top: 16px;
          border-top: 1px solid var(--line-2); }
  .sess:first-of-type { border-top: 0; }
  .facts .fact { font-size: var(--t-xs); border: 1px solid var(--line-2);
                 border-radius: 3px; padding: 3px 9px; color: var(--muted);
                 background: var(--panel); }
  /* "130x" in front of a creature. Lining figures, so a wave of 130
     and a wave of 1 line up down the column. */
  /* A daily's task list: long and read by scanning down one column,
     so the rows are tight and the place is small. */
  .asks td, .asks th { padding: 7px 10px; vertical-align: top; }
  .asks td:first-child { width: 42%; }
  .asks .nm img, .asks .nm .noimg { width: 26px; height: 26px; }
  .asks td.num { text-align: right; }
  .asks td.sm { font-size: var(--t-sm); color: var(--muted);
                text-align: left; max-width: 260px; }
  .many { color: var(--brass); font-variant-numeric: tabular-nums;
          margin-right: 1px; white-space: nowrap; }
  h2.group { font-family: var(--display); font-weight: 500; font-size: 19px;
             color: var(--ink); margin: 34px 0 12px; letter-spacing: -.01em;
             border-bottom: 1px solid var(--line); padding-bottom: 8px; }
  h2.group:first-child { margin-top: 6px; }
  h2.group .count { color: var(--dim); font-size: var(--t-sm);
                    font-weight: 400; }
  h2.group.withicon { display: flex; align-items: center; gap: 10px; }
  h2.group.withicon .ic { width: 19px; height: 19px; color: var(--brass); }
  h2.group.withicon img { width: 24px; height: 24px; object-fit: contain;
                          image-rendering: pixelated; }
  /* The day and the invasion, side by side: both answer "what is going
     on right now", and the day is the wider of the two because it is
     a sentence and the invasion is a number. */
  .toprow { display: flex; gap: 18px; align-items: flex-start; }
  .toprow > .today { flex: 1 1 auto; min-width: 0; margin-bottom: 0; }
  .invbox { flex: 0 0 290px; border: 1px solid var(--line-2);
            border-left: 3px solid var(--brass); border-radius: 3px;
            padding: 13px 16px; background: var(--panel); margin: 2px 0 6px; }
  .invbox h3 { display: flex; align-items: center; gap: 7px; margin: 0;
               font-family: var(--sans); font-size: 11px; font-weight: 500;
               letter-spacing: .09em; text-transform: uppercase;
               color: var(--muted); }
  .invbox h3 .ic { width: 13px; height: 13px; fill: currentColor;
                   stroke: none; color: var(--brass); }
  .invbox .state { font-family: var(--display); font-size: 23px;
                   line-height: 1.1; margin-top: 7px; color: var(--brass); }
  .invbox .lastone { margin-top: 11px; padding-top: 10px;
                     border-top: 1px solid var(--line); font-size: 13px; }
  .invbox .seeall { margin-top: 10px; }
  .invbox.up { border-left-color: var(--rust); }
  .invbox.up h3 .ic, .invbox.up .state { color: var(--rust); }
  @media (max-width: 760px) {
    .toprow { display: block; }
    .invbox { flex: none; margin-top: 14px; }
  }
  .today { border: 1px solid var(--line-2); border-left-width: 3px;
           border-radius: 3px; padding: 15px 18px; margin: 2px 0 6px;
           background: var(--panel); }
  .today .dayname { font-family: var(--display); font-size: 25px;
                    font-weight: 600; line-height: 1.1; }
  .today .daywhat { margin-top: 5px; font-size: 14px; max-width: 62ch; }
  .today .daywhen { margin-top: 7px; font-size: 12.5px; color: var(--muted); }
  .k-good     { border-left-color: var(--patina); }
  .k-good .dayname { color: var(--patina); }
  .k-bad      { border-left-color: var(--rust); }
  .k-bad .dayname  { color: var(--rust); }
  .k-mixed    { border-left-color: var(--brass); }
  .k-mixed .dayname { color: var(--brass); }
  .dayic { width: 17px; height: 17px; flex: none; margin-top: 2px; }
  .dayic.k-good { color: var(--patina); }
  .dayic.k-bad { color: var(--rust); }
  .dayic.k-mixed { color: var(--brass); }
  .dayic.k-ordinary, .dayic.k-unknown { color: var(--dim); }
  .k-ordinary, .k-unknown { border-left-color: var(--line-2); }
  .k-ordinary .dayname, .k-unknown .dayname { color: var(--ink); }
  .daylog td:first-child { white-space: nowrap; }
  .daylog td { vertical-align: top; }
  .daydot { display: inline-block; width: 7px; height: 7px; border-radius: 4px;
            margin-right: 9px; vertical-align: 1px;
            background: var(--line-2); }
  .daydot.k-good { background: var(--patina); }
  .daydot.k-bad { background: var(--rust); }
  .daydot.k-mixed { background: var(--brass); }
  .stonecell { white-space: nowrap; text-align: right; }
  .daylog thead th { font-family: var(--sans); font-size: 11px;
    font-weight: 500; letter-spacing: .05em; color: var(--muted);
    text-align: left; padding-bottom: 6px; border-bottom: 1px solid var(--line);}
  .daylog thead th.stonecell { text-align: right; }
  .grouphint { font-size: var(--t-md); color: var(--muted);
               margin: -4px 0 16px; max-width: 78ch; line-height: 1.55; }
  .seen { font-family: var(--sans); font-size: 11.5px; color: var(--muted);
          margin-top: 3px; }
  .pos { display: inline-block; min-width: 24px; color: var(--dim);
         font-size: var(--t-sm); font-variant-numeric: tabular-nums; }
  .pos.medal { color: var(--brass); font-weight: 600; }
  .more { font-family: var(--sans); font-size: 13px; color: var(--muted);
          background: none; border: 1px solid var(--line-2);
          border-radius: 3px; padding: 7px 14px; margin-top: 14px;
          cursor: pointer; }
  .more:hover { color: var(--ink); border-color: var(--brass); }
  .panelhint { font-family: var(--sans); font-size: 11.5px;
               color: var(--muted); margin: -8px 0 10px; }
  table.ranks td { padding: 5px 8px 5px 0; font-size: 13.5px; }
  table.ranks td:first-child { width: 45%; }
  .barcell { width: 40%; }
  /* Named meter, not bar: ".bar" is the navigation strip, and sharing
     the name clipped the whole navigation to seven pixels. */
  .meter { display: block; height: 7px; background: var(--line);
           border-radius: 1px; overflow: hidden; }
  .meter i { display: block; height: 100%; background: var(--brass);
             opacity: .62; }
  .years { margin-top: 30px; }
  .years h3, .ranks + h3 { font-family: var(--display); font-weight: 500;
                           font-size: 17px; color: var(--ink); margin: 0 0 4px; }
  @media (max-width: 620px) {
    /* Twenty-four labelled bars will not fit a phone whatever the font,
       so the chart scrolls inside its own box rather than the page. */
    .yearbars { height: 84px; gap: 3px; overflow-x: auto; padding-bottom: 2px; }
    .yb { flex: 0 0 26px; }
    .yb b { font-size: 9.5px; }
    .yb span { font-size: 9px; }
    table.ranks td:first-child { width: auto; }
    .barcell { display: none; }
  }
  .yearbars { display: flex; align-items: flex-end; gap: 6px; height: 110px;
              margin-top: 10px; }
  /* A flex child will not shrink below its own content unless it is
     told it may, so the hour labels were holding the chart wider than
     the screen once there were enough of them to matter. */
  .yb { flex: 1 1 0; min-width: 0; display: flex; flex-direction: column;
        align-items: center; justify-content: flex-end; height: 100%; }
  .ybstack { width: 100%; max-width: 46px; background: var(--brass);
             opacity: .62; border-radius: 2px 2px 0 0; min-height: 2px; }
  .yb.partial .ybstack { opacity: .3; }
  .yb b { font-family: var(--sans); font-size: 11px; font-weight: 500;
          color: var(--muted); margin-bottom: 4px;
          font-variant-numeric: tabular-nums; }
  .yb span { font-family: var(--sans); font-size: 10.5px;
             color: var(--muted); margin-top: 6px; }
  .stone { display: inline-block; font-size: 12.5px; color: var(--brass); }
  .stone.sm { color: var(--muted); }
  .gclock { font-variant-numeric: tabular-nums; color: var(--ink);
            letter-spacing: .02em; }
  .today .warning { font-family: var(--sans); font-size: 13px;
    color: var(--rust); margin-top: 10px; padding-top: 10px;
    border-top: 1px solid var(--line); }
  .tier { font-family: var(--sans); font-size: 10px; letter-spacing: .08em;
          color: var(--brass); padding: 0 1px; vertical-align: 1px; }
  /* In a chip the tier sits under the name, where a box around it read
     as an empty text field rather than a rank. */
  .namegrid .chip .tier { display: block; margin-top: 1px;
                          letter-spacing: .14em; }
  /* The game draws a guild's tag above its members' heads, so it reads
     as a badge rather than as a word in a sentence. */
  .gtag { display: inline-block; font-family: var(--mono, ui-monospace,
          SFMono-Regular, Menlo, monospace); font-size: 12.5px;
          letter-spacing: .04em; color: var(--brass);
          border: 1px solid var(--line-2); border-radius: 3px;
          padding: 1px 7px; background: rgba(0,0,0,.25);
          white-space: nowrap; vertical-align: 1px; }
  .gtag.big { font-size: 15px; padding: 3px 10px; letter-spacing: .06em; }
  .unsure { font-family: var(--sans); font-size: 11px; font-weight: 500;
            letter-spacing: .04em; color: var(--muted);
            border: 1px solid var(--line-2); border-radius: 2px;
            padding: 1px 5px; vertical-align: 2px; }
  .today a { color: inherit; text-decoration: underline;
             text-underline-offset: 3px; }
  /* An index of the site, not a row of cards: the count is the reason
     to click, so it is the thing that carries colour, and the rule down
     the left does the work a border box was doing. */
  .sections { display: grid; gap: 0 34px;
              grid-template-columns: repeat(auto-fit, minmax(290px, 1fr)); }
  .sec { display: block; padding: 13px 14px 14px; text-decoration: none;
         color: inherit; border-left: 2px solid var(--line-2);
         border-bottom: 1px solid var(--line); }
  .sec:hover { border-left-color: var(--brass); background: var(--panel); }
  .sec .sechead { display: flex; align-items: baseline; gap: 12px;
                  justify-content: space-between; }
  .sec .nm2 { font-family: var(--display); font-size: var(--t-lg);
              color: var(--ink); display: inline-flex; align-items: center;
              gap: 9px; }
  .secic { width: 17px; height: 17px; color: var(--brass); opacity: .75; }
  .sec:hover .secic { opacity: 1; }
  .sec .sm { display: block; line-height: 1.45; color: var(--muted);
             margin-top: 3px; max-width: 40ch; font-size: var(--t-sm); }
  .sec .tally2 { font-size: var(--t-sm); color: var(--brass);
                 white-space: nowrap; font-variant-numeric: tabular-nums; }
  .skillgrid { display: grid; gap: 26px 30px;
               grid-template-columns: repeat(auto-fill, minmax(255px, 1fr)); }
  .skillcol h3 { font-family: var(--display); font-weight: 400; font-size: 16px;
                 margin: 0 0 6px; color: var(--brass); }
  .skillcol table { font-size: 13.5px; }
  .skillcol td { padding: 3px 10px 3px 0; border-bottom: 1px solid var(--line); }
  .skillcol td:first-child { width: 2rem; }
  .skillcol td:last-child { text-align: right; padding-right: 0; }
  button.more { margin-top: 8px; background: none; border: 0; padding: 0;
                color: var(--muted); font: 400 12.5px var(--ui);
                cursor: pointer; border-bottom: 1px solid var(--line-2); }
  button.more:hover { color: var(--brass); border-bottom-color: var(--brass); }
  /* The nexus is a second gate on making something, and the skill level
     on its own reads as the only one. */
  .nx { display: block; font-family: var(--sans); font-size: var(--t-xs);
        color: var(--dim); letter-spacing: .02em; margin-top: 1px; }
  .gate { font-size: 11.5px; color: var(--rust); border: 1px solid #4e2e26;
          border-radius: 10px; padding: 1px 7px; white-space: nowrap; }
  .ing { display: grid; grid-template-columns: 2.4rem 1fr auto auto;
         gap: 4px 14px; align-items: baseline; font-size: 13.5px;
         max-width: 620px; }
  .ing .amt { color: var(--muted); text-align: right; }
  .ing .each, .ing .sub { text-align: right; font-variant-numeric: tabular-nums; }
  .ing .rule { grid-column: 1 / -1; border-top: 1px solid var(--line-2);
               margin: 5px 0 1px; }

  /* tables --------------------------------------------------------- */
  main .wrap { padding-top: 16px; padding-bottom: 56px; }
  .meta-line { color: var(--muted); font-size: var(--t-sm);
               margin-bottom: 10px; }
  .scroller { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse;
          font-size: var(--t-md); line-height: 1.45; }
  th {
    text-align: left; padding: 9px 12px; color: var(--dim);
    font-weight: 500; font-size: var(--t-sm);
    border-bottom: 1px solid var(--line-2);
    position: sticky; top: 0; background: var(--ground); cursor: pointer;
    white-space: nowrap;
  }
  th:hover { color: var(--ink); }
  th.num, td.num { text-align: right; }
  td { padding: 10px 12px; border-bottom: 1px solid var(--line);
       vertical-align: top; }
  /* The roomier rows are for a desk. On a phone the same padding pushes
     every wide table off the side of the screen. */
  @media (max-width: 620px) {
    table { font-size: var(--t-sm); }
    th, td { padding: 8px 7px; }
    th:first-child, td:first-child { padding-left: 0; }
    th:last-child, td:last-child { padding-right: 0; }
  }
  /* A table laid out automatically hands its spare width to whichever
     column holds the widest content, which here is the item name - so
     a short name ended up marooned half a screen from its own price.
     Naming the shares puts the slack in the two columns that vary, the
     seller and the buyer, and brings the prices back to the names. */
  table.mkt th:nth-child(1) { width: 26%; }
  table.mkt th:nth-child(2), table.mkt th:nth-child(5) { width: 10%; }
  table.mkt th:nth-child(3), table.mkt th:nth-child(6) { width: 17%; }
  table.mkt th:nth-child(4), table.mkt th:nth-child(7) { width: 8%; }
  @media (max-width: 860px) {
    table.mkt th { width: auto; }
  }
  /* Long tables are easier to track across with a faint banding than
     with a border alone, which at this contrast all but disappears. */
  tbody tr:nth-child(even) > td { background: rgba(255, 255, 255, .017); }
  tbody tr:hover > td { background: var(--panel); }
  tr.item { cursor: pointer; }
  tr.item.open > td { background: var(--raised); }
  .nm { display: flex; align-items: center; gap: 10px; }
  .nm img, .nm .noimg { width: 20px; height: 20px; object-fit: contain;
            flex: none; image-rendering: pixelated; }
  /* A creature thumbnail is a drawing, not a sprite; let it smooth. */
  .nm img.beast { image-rendering: auto; border-radius: 2px; }
  .sm { color: var(--muted); font-size: var(--t-sm); }
  .muted { color: var(--muted); }
  .brass { color: var(--brass); }
  .patina { color: var(--patina); }
  a.lnk { color: var(--ink); text-decoration: none;
          border-bottom: 1px solid var(--line-2); cursor: pointer; }
  a.lnk:hover { color: var(--brass); border-bottom-color: var(--brass); }

  .trip { font-size: 12px; white-space: nowrap; }
  .t-map  { color: var(--patina); }
  .t-cont { color: var(--ink); }
  .t-sea  { color: var(--rust); }

  /* expanded item -------------------------------------------------- */
  .detail > td { background: var(--panel); padding: 0;
                 border-bottom: 1px solid var(--line-2); }
  .dwrap { padding: 16px 14px 20px; }
  .verdict { font-size: 14px; margin-bottom: 16px; }
  .verdict b { font-weight: 600; }

  .axis { margin: 0 6px 20px; }
  .track { position: relative; height: 3px; background: var(--line);
           border-radius: 2px; }
  .overlap { position: absolute; top: 0; height: 3px; background: var(--patina-d); }
  .pin { position: absolute; width: 2px; border-radius: 1px;
         transform: translateX(-1px); }
  .pin.s { top: -7px; height: 17px; background: var(--brass); }
  .pin.b { top: -7px; height: 17px; background: var(--patina); }
  .ends { display: flex; justify-content: space-between; margin-top: 12px;
          font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
  .legend { font-size: 12px; color: var(--muted); margin-top: 7px; }
  .swatch { display: inline-block; width: 2px; height: 10px;
            vertical-align: -1px; margin-right: 5px; }

  .cols { display: flex; gap: 36px; align-items: flex-start; flex-wrap: wrap; }
  .cols > div { flex: 1 1 320px; min-width: 0; }
  .cols h3 { font-family: var(--display); font-weight: 500; font-size: 17px;
             margin: 0 0 7px; color: var(--ink); }
  .cols h3 span { color: var(--muted); font-size: var(--t-sm);
                  font-family: var(--ui); font-weight: 400; }
  .cols table { font-size: var(--t-md); }
  .nowrap { white-space: nowrap; }
  .seeall { display: inline-block; margin-top: 10px; font-family: var(--sans);
            font-size: 12.5px; color: var(--muted); text-decoration: none; }
  .seeall:hover { color: var(--brass); }
  .cols td { padding: 4px 12px 4px 0; border-bottom: 1px solid var(--line); }

  /* bot page ------------------------------------------------------- */
  .bothead { display: flex; align-items: baseline; gap: 16px; flex-wrap: wrap;
             margin: 2px 0 22px; }
  .bothead h2 { font-family: var(--display); font-weight: 600; font-size: 26px;
                margin: 0; }
  .bothead .where { color: var(--muted); font-size: 13.5px; }
  /* The artwork is a 32px game sprite. Doubling it with smoothing turns
     it to mush, so it is kept on the pixel grid and shown as drawn. */
  .bothead.withpic { align-items: center; }
  /* With a full portrait the name reads as the artwork's title, so it
     sits on the picture's foot rather than floating halfway up it. */
  .bothead.bigpic { align-items: flex-end; }
  .bothead.bigpic h2 { line-height: 1; }
  .bothead .pic { width: 64px; height: 64px; flex: none; padding: 7px;
                  object-fit: contain; image-rendering: pixelated;
                  background: var(--panel); border: 1px solid var(--line);
                  border-radius: 3px; }
  /* A creature portrait is a real drawing, not a sprite, so it is
     smoothed and given room; the 25px thumbnails stay on the grid. */
  .bothead .pic.photo { width: auto; height: auto; max-height: 200px;
                        max-width: min(360px, 100%); padding: 0;
                        object-fit: contain; image-rendering: auto;
                        border-radius: 4px; }
  .bothead .pic.tiny { width: 46px; height: 46px; padding: 5px; }
  @media (max-width: 620px) {
    .bothead .pic.photo { max-height: 150px; }
  }
  .back { background: none; border: 1px solid var(--line-2); color: var(--muted);
          padding: 5px 11px; border-radius: 3px; cursor: pointer;
          font: 400 13px var(--ui); }
  .back:hover { color: var(--ink); border-color: var(--muted); }

  .empty { padding: 56px 0; text-align: center; color: var(--muted); }
  footer { border-top: 1px solid var(--line); }
  footer .wrap { padding-top: 20px; padding-bottom: 44px;
                 color: var(--muted); font-size: 12.5px; line-height: 1.65; }
  .footgrid { display: grid; gap: 18px 36px;
              grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); }
  .footgrid b { color: var(--ink); font-weight: 600; }
  code { font-family: ui-monospace, Menlo, Consolas, monospace;
         background: var(--panel); padding: 1px 5px; border-radius: 2px;
         font-size: 12px; color: var(--ink); }
  a { color: var(--brass); }
  :focus-visible { outline: 2px solid var(--brass); outline-offset: 2px; }
  @media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
  @media (max-width: 860px) {
    .mast .wrap { padding-bottom: 14px; }
    .ledger { gap: 18px; }
    input[type=search] { width: 100%; }
    .hide-sm { display: none; }
  }
</style>
</head>
<body>

<!-- Drawn here rather than fetched, so the page stays one file with
     nothing to load. They are plain shapes of our own: the game's own
     item art belongs to Eternal Lands and is not copied. Every one is a
     stroke on a 24-grid inheriting currentColor, so a tab's icon turns
     brass with its label. -->
<svg class="sprite" aria-hidden="true"><defs>
  <symbol id="i-home" viewBox="0 0 24 24">
    <path d="M4 21h16M6 21V9l6-4 6 4v12M10 21v-6h4v6"/></symbol>
  <symbol id="i-market" viewBox="0 0 24 24">
    <path d="M12 4.2v15.6M8 19.8h8M4.6 7.6h14.8"/>
    <path d="M4.6 7.6L2 13.4h5.2zM19.4 7.6l-2.6 5.8H22z"/></symbol>
  <symbol id="i-craft" viewBox="0 0 24 24">
    <path d="M2.5 6.5h11.5l6 3-6 2.5H2.5z"/>
    <path d="M8.5 12v2.6c0 2.3-1.7 3.4-3.9 4.1h14.8c-2.2-.7-3.9-1.8-3.9-4.1V12"/>
    </symbol>
  <symbol id="i-fight" viewBox="0 0 24 24">
    <path d="M18.5 3.5h2v2L9.5 16.5l-2.5.5.5-2.5z"/>
    <path d="M5.5 3.5h-2v2l11 11 2.5.5-.5-2.5z"/></symbol>
  <symbol id="i-players" viewBox="0 0 24 24">
    <circle cx="12" cy="8" r="3.6"/>
    <path d="M5 20.5c0-3.9 3.1-7 7-7s7 3.1 7 7"/></symbol>
  <symbol id="i-quests" viewBox="0 0 24 24">
    <path d="M7 3h10v15a3 3 0 003 3H7a3 3 0 01-3-3V6a3 3 0 013-3z"/>
    <path d="M10 8h5M10 12h4"/></symbol>
  <symbol id="i-events" viewBox="0 0 24 24">
    <path d="M4 9.5v5h3.5l6 4.5v-14l-6 4.5z"/>
    <path d="M17 9.2a4 4 0 010 5.6M19.6 6.6a8 8 0 010 10.8"/></symbol>
  <!-- "The moon is turning red" is how a moderator says an invasion is
       coming, in those words, every time. It is the one image this
       game already has for the thing, so the board is built on it. -->
  <symbol id="i-maps" viewBox="0 0 24 24">
    <path d="M9 4.5L3.5 6.8v12.7L9 17.2l6 2.3 5.5-2.3V4.5L15 6.8z"/>
    <path d="M9 4.5v12.7M15 6.8v12.7"/></symbol>
  <!-- A door. An instance is six to eight people behind one, which is
       the whole shape of the thing. -->
  <symbol id="i-instances" viewBox="0 0 24 24">
    <path d="M6 3.2h12v17.6H6z"/>
    <path d="M14.4 12.4v1.2"/></symbol>
  <symbol id="i-moon" viewBox="0 0 24 24">
    <path d="M20 14.6A8.6 8.6 0 019.4 4 8.6 8.6 0 1020 14.6z"/></symbol>
  <symbol id="i-pin" viewBox="0 0 24 24">
    <path d="M12 21.5c4.2-5 6.3-8.4 6.3-11.3a6.3 6.3 0 10-12.6 0c0 2.9
             2.1 6.3 6.3 11.3z"/>
    <circle cx="12" cy="10" r="2.3"/></symbol>
  <symbol id="i-guilds" viewBox="0 0 24 24">
    <path d="M12 3l8 3v6c0 4.4-3.3 8.2-8 9.4C7.3 20.2 4 16.4 4 12V6z"/></symbol>
  <symbol id="i-online" viewBox="0 0 24 24">
    <circle cx="12" cy="12" r="2.8"/>
    <path d="M6.6 6.6a7.6 7.6 0 000 10.8M17.4 17.4a7.6 7.6 0 000-10.8"/></symbol>
  <symbol id="i-days" viewBox="0 0 24 24">
    <circle cx="12" cy="12" r="4.2"/>
    <path d="M12 2.4v2.3M12 19.3v2.3M2.4 12h2.3M19.3 12h2.3M5.2 5.2l1.6 1.6
             M17.2 17.2l1.6 1.6M18.8 5.2l-1.6 1.6M6.8 17.2l-1.6 1.6"/></symbol>
  <symbol id="i-leaf" viewBox="0 0 24 24">
    <path d="M20.5 3.5c0 9.5-5.5 15.5-13.5 16.5 0-9.5 5.5-15.5 13.5-16.5z"/>
    <path d="M6 21c2.2-5.5 5.4-9 9.5-11.2"/></symbol>
  <symbol id="i-flask" viewBox="0 0 24 24">
    <path d="M10 3v6.5l-5 8.3A2 2 0 006.7 21h10.6a2 2 0 001.7-3.2L14 9.5V3"/>
    <path d="M9 3h6M7.6 14.5h8.8"/></symbol>
  <symbol id="i-magic" viewBox="0 0 24 24">
    <path d="M3.5 20.5L14 10"/>
    <path d="M17.8 3l1.1 2.6 2.6 1.1-2.6 1.1-1.1 2.6-1.1-2.6L14.1 6.7l2.6-1.1z"/>
    <path d="M6 4.2l.6 1.4 1.4.6-1.4.6L6 8.2l-.6-1.4L4 6.2l1.4-.6z"/></symbol>
  <symbol id="i-book" viewBox="0 0 24 24">
    <path d="M4 5.5A2.5 2.5 0 016.5 3H20v14.5H6.5A2.5 2.5 0 004 20z"/>
    <path d="M20 17.5H6.5a2.5 2.5 0 000 3.5H20"/></symbol>
  <symbol id="i-food" viewBox="0 0 24 24">
    <path d="M12 8.2c-1.7-1.6-4-1.7-5.6-.3C4.3 9.6 4 13 5.6 16c1.3 2.5 3 4.3 4.4 4.3.8 0 1.4-.4 2-.4s1.2.4 2 .4c1.4 0 3.1-1.8 4.4-4.3 1.6-3 1.3-6.4-.8-8.1-1.6-1.4-3.9-1.3-5.6.3z"/>
    <path d="M12 8.2c0-2.3 1.4-4 3.6-4.4"/></symbol>
  <symbol id="i-heart" viewBox="0 0 24 24">
    <path d="M12 20.3S3.8 15.2 3.8 9.8A4.2 4.2 0 0112 7.6a4.2 4.2 0 018.2 2.2c0 5.4-8.2 10.5-8.2 10.5z"/></symbol>
  <symbol id="i-clock" viewBox="0 0 24 24">
    <circle cx="12" cy="12" r="8.6"/><path d="M12 6.8V12l3.7 2.2"/></symbol>
  <symbol id="i-bow" viewBox="0 0 24 24">
    <path d="M3.6 20.4L20 4M20 4h-6.2M20 4v6.2"/>
    <path d="M3.6 20.4l1.6-4.6 3 3z"/></symbol>
  <symbol id="i-warn" viewBox="0 0 24 24">
    <path d="M12 3.4l9.6 16.6H2.4z"/>
    <path d="M12 9.6v4.6M12 17.1v.1"/></symbol>
  <symbol id="i-find" viewBox="0 0 24 24">
    <path d="M12 2.8l2 6.2 6.2 2-6.2 2-2 6.2-2-6.2-6.2-2 6.2-2z"/></symbol>
  <symbol id="i-joker" viewBox="0 0 24 24">
    <path d="M12 2.6l5.4 9.4-5.4 9.4-5.4-9.4z"/></symbol>
  <symbol id="i-chest" viewBox="0 0 24 24">
    <rect x="3" y="9.5" width="18" height="10.5" rx="1.6"/>
    <path d="M3 13.4h18M12 11.6v3.6"/>
    <path d="M4.6 9.5a7.4 7.4 0 0114.8 0"/></symbol>
  <symbol id="i-coin" viewBox="0 0 24 24">
    <circle cx="12" cy="12" r="8.2"/><circle cx="12" cy="12" r="3.2"/></symbol>
  <symbol id="i-bots" viewBox="0 0 24 24">
    <rect x="4" y="8" width="16" height="11" rx="2.6"/>
    <path d="M12 8V5M10.4 3.6h3.2M2.4 12v3M21.6 12v3"/>
    <circle cx="9.2" cy="13.4" r="1.2"/><circle cx="14.8" cy="13.4" r="1.2"/>
  </symbol>
</defs></svg>
<div class="mast"><div class="wrap">
  <a class="mark" href="#home">EL <em>Headquarters</em></a>
  <div class="ledger" id="ledger"></div>
</div></div>

<div class="bar"><div class="wrap">
  <nav>
    <button class="on" data-tab="home"><svg class="ic"><use href="#i-home"/></svg>Home</button>
    <button data-tab="market"><svg class="ic"><use href="#i-market"/></svg>Market</button>
    <button data-tab="craft"><svg class="ic"><use href="#i-craft"/></svg>Craft</button>
    <button data-tab="fight"><svg class="ic"><use href="#i-fight"/></svg>Fight</button>
    <button data-tab="instances"><svg class="ic"><use href="#i-instances"/></svg>Instances</button>
    <button data-tab="maps"><svg class="ic"><use href="#i-maps"/></svg>Maps</button>
    <button data-tab="players"><svg class="ic"><use href="#i-players"/></svg>Players</button>
    <button data-tab="quests"><svg class="ic"><use href="#i-quests"/></svg>Quests</button>
    <button data-tab="events"><svg class="ic"><use href="#i-events"/></svg>Events</button>
    <button data-tab="guilds"><svg class="ic"><use href="#i-guilds"/></svg>Guilds</button>
    <button data-tab="online"><svg class="ic"><use href="#i-online"/></svg>Online</button>
    <button data-tab="days"><svg class="ic"><use href="#i-days"/></svg>Days</button>
    <button data-tab="bots"><svg class="ic"><use href="#i-bots"/></svg>Bots</button>
  </nav>
  <div class="spacer"></div>
  <span class="modes" id="viewwrap">
    <button data-pview="skills" class="on">Skills</button>
    <button data-pview="pk">PK</button>
    <button data-pview="movers">Level-ups</button>
    <button data-pview="ach">Achievements</button>
  </span>
  <select id="skillpick" class="pick"></select>
  <span class="modes" id="modewrap">
    <span class="lbl">Gathered materials</span>
    <button data-mode="value" class="on">worth what bots pay</button>
    <button data-mode="free">free</button>
    <button data-mode="buy">bought, not gathered</button>
  </span>
  <span class="modes xp" id="expwrap">
    <span class="lbl">You</span>
    <label>Rationality
      <input type="number" id="xrat" min="4" max="57" step="1"
             placeholder="4-57" title="Reasoning and Will, halved. 52 is
             the most you can buy; both potions add five more.">
    </label>
    <label>God rank <select id="xgod"></select></label>
    <label>Day <select id="xday"></select></label>
    <button id="xschool">At a school</button>
  </span>
  <span id="toolbar" style="display:contents">
    <input type="search" id="q" placeholder="Item, bot, map or player">
  </span>
  <span class="saysomething">Something wrong, or missing?
    Tell <b>stann</b> in game.</span>
</div></div>

<main><div class="wrap">
  <div class="meta-line" id="count"></div>
  <div id="view"></div>
</div></main>

<footer><div class="wrap" id="foot"></div></footer>

<script src="data.js"></script>
<script>
if (typeof DATA === "undefined") {
  document.getElementById("view").innerHTML =
    `<div class="empty">Could not load data.js.<br>
     <span class="sm">It must sit next to index.html. Rebuild with
     <code>python el_site.py</code>.</span></div>`;
  throw new Error("data.js missing");
}
const m = DATA.meta;
let tab = "market", sortKey = null, sortDir = 1, focusBot = null;
const openIds = new Set();
const AUTO_OPEN_UPTO = 5;

const UNLIMITED = -1;
const cap = q => q === UNLIMITED ? Infinity : q;
const qty = q => q === UNLIMITED ? "no limit" : q.toLocaleString("en-GB");
const fmt = n => n == null ? "–" : n === Infinity ? "∞"
  : (Math.abs(n) >= 1000 ? Math.round(n).toLocaleString("en-GB")
                         : (+n.toFixed(2)).toLocaleString("en-GB"));
/* A number to so many places, or a dash. Some of these are genuinely
   absent - a PK score for someone the game has not ranked, a change
   with nothing to compare against - and calling toFixed on null throws.
   One such throw stopped the whole page rendering rather than spoiling
   one cell, which left 202 player pages completely blank. */
const dec = (v, places) =>
  (typeof v === "number" && isFinite(v)) ? v.toFixed(places) : "\u2013";

const esc = s => String(s).replace(/[&<>"]/g,
  c => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;" }[c]));

/* derived figures ---------------------------------------------------- */
for (const it of DATA.items) {
  const s = it.sell.filter(x => x.qty !== 0)[0] || null;
  const b = it.buy.filter(x => x.qty !== 0)[0] || null;
  it.best = { sell: s, buy: b };
}

const BOTS = {};
for (const b of DATA.bots) BOTS[b.name] = { info: b, sell: [], buy: [] };
for (const it of DATA.items)
  for (const side of ["sell", "buy"])
    for (const l of it[side])
      (BOTS[l.bot] ||= { info: { name: l.bot }, sell: [], buy: [] })[side]
        .push({ item: it, qty: l.qty, price: l.price });

const botLink = n => `<a class="lnk" data-bot="${esc(n)}">${esc(n)}</a>`;

/* crafting ------------------------------------------------------------
   An ingredient you gather is not free: if a bot buys it, using one costs
   you that sale. "value" prices gathered materials at what bots pay,
   which is the number that says whether crafting beats selling the raw
   materials. "free" ignores that, "buy" refuses to gather at all.        */
// Where the wiki lives, for the handful of places the site points at
// a page it has not copied - an instance guide, say.
const WIKI = "https://el-wiki.holy-eternalland.de/index.php?title=";

let craftMode = "value";

/* What a mix is worth to you, rather than to nobody in particular.
   The recipes carry a base figure and four things move it; the rules
   are in EXP_RULES and DATA.expDays, read off the wiki and off the
   days themselves rather than written out twice.

   These four are remembered in this browser because a player sets
   their Rationality once and then wants every later visit costed for
   their own character. It is a per-viewer convenience and nothing
   depends on it, so a browser that refuses to store it just starts
   from zero again. */
let rat = 0, godRank = 0, expDay = "", atSchool = false;
const XP = DATA.expRules || {};
const XP_DAYS = DATA.expDays || {};
const GOD = DATA.godPct || {};
const SCHOOL_SKILLS = new Set(XP.schoolSkills || []);
// The skills this table actually holds recipes for, so a note about
// the gods talks about Crafting and not about Ranging.
const MIX_SKILLS = new Set((DATA.recipes || []).map(r => r.skill));
// Rationality is the half-sum of Reasoning and Will, both of which a
// character can take to 52, so 52 is the ceiling you can buy. A Potion
// of Reasoning and a Potion of Will add five each for a few minutes,
// which is five more Rationality and the reason the wiki recommends
// drinking both before a long run of cheap mixes: the bonus is flat,
// so it lands once per mix and a cheap mix is one you do thousands of.
const RAT_MAX = 57, RAT_MIN = 4;

try {
  const saved = JSON.parse(localStorage.getItem("el-hq-xp") || "{}");
  if (Number.isFinite(saved.rat) && saved.rat)
    rat = Math.max(RAT_MIN, Math.min(RAT_MAX, saved.rat));
  if (Number.isFinite(saved.god)) godRank =
    Math.max(XP.godMin ?? -2, Math.min(XP.godMax ?? 5, saved.god));
  if (typeof saved.day === "string" && (saved.day === "" || XP_DAYS[saved.day]))
    expDay = saved.day;
  atSchool = !!saved.school;
} catch (e) { /* private window, blocked storage - start from zero */ }

const rememberXp = () => {
  try {
    localStorage.setItem("el-hq-xp", JSON.stringify(
      { rat, god: godRank, day: expDay, school: atSchool }));
  } catch (e) { /* nothing here is load-bearing */ }
};

/* The experience one mix gives, and whether it cost you the item.

   Rationality adds flat - half a point per point of Rationality - so
   it is the whole story on a one-point Thread and nothing at all on a
   four thousand point helm. A god multiplies by 4% a rank. A school
   doubles, three times on a Day of Schools, and takes the item. A
   skill's own day doubles; the game's own wording settles that a day
   and a school multiply rather than add, because Day of Manufacturing
   reads "2x manufacturing experience, 4x at school".

   Whether Rationality lands before the multipliers or after is the one
   thing the wiki does not say. Before, here, which is how "double the
   experience" reads. The note under the table says so. */
function expFor(r) {
  const base = r.exp || 0;
  if (!base) return { exp: 0, base: 0, school: false, x: 1 };
  const day = XP_DAYS[expDay];
  const school = atSchool && SCHOOL_SKILLS.has(r.skill) && (r.level || 0) > 0;
  // Each god publishes its own table and they do not agree: "Unlike
  // the other gods, Zarin has a maximum rank of 4 and offers only up
  // to +16%". So the rank is looked up in that skill's own table and
  // clamped to what its god actually offers, rather than multiplied
  // out at 4% a step and quietly promising a crafter 20%.
  const g = GOD[r.skill];
  const rank = g ? Math.max(g.min, Math.min(g.max, godRank)) : godRank;
  const pct = g ? (g.pct[rank] ?? 0) : godRank * (XP.godStep || 4);
  let x = 1 + pct / 100;
  if (day && day.skill === r.skill) x *= day.x;
  if (school) x *= (day && day.schoolX) || XP.schoolX || 2;
  // Halved and rounded down. The wiki is clear that odd attributes are
  // wasteful - "the very worst is to have attributes with odd values"
  // - which only follows if the game throws the half away.
  return { exp: (base + Math.floor(rat * (XP.ratPer ?? 0.5))) * x,
           base, school, x, pct, rank, god: g && g.god,
           capped: g ? godRank > g.max : false,
           day: day && day.skill === r.skill ? day : null };
}
let pview = "skills", pskill = "", focusPlayer = null;   // "" = every skill
let focusQuest = null, qsection = "";                    // "" = every section
let findersShown = 25, eboard = "found";
let focusBeast = null, fkind = "";
let focusItem = null;
let focusMap = null, mland = "";   // "" = both continents
let focusGuild = null, gskill = "";       // "" = the roster, not one skill
const PRICE = {};
for (const it of DATA.items) {
  const k = it.name.toLowerCase();
  PRICE[k] = {
    sell: (it.sell.filter(x => x.qty !== 0)[0] || {}).price ?? null,
    sellBot: (it.sell.filter(x => x.qty !== 0)[0] || {}).bot ?? null,
    buy: (it.buy.filter(x => x.qty !== 0)[0] || {}).price ?? null,
    buyBot: (it.buy.filter(x => x.qty !== 0)[0] || {}).bot ?? null,
  };
}
const HARVEST = DATA.harvestables || {};

/* The wiki tidies the game's spelling and the bots do not, so a recipe
   asking for an "Arrow bolt head" met a bot selling an "Arrow/bolt
   head" and matched nothing. Punctuation and spacing are ignored
   first; where that is not enough - "Bone Powder" against the game's
   "Bones Powder" - el_aliases.py works the pair out from Mercator's
   recipes, which keep the game's own spelling. */
const squash = s => String(s || "").toLowerCase().replace(/[^a-z0-9]/g, "");
const ALIAS = DATA.aliases || {};
const BY_SQUASH = {};
for (const k of Object.keys(PRICE)) BY_SQUASH[squash(k)] ??= k;
for (const k of Object.keys(HARVEST)) BY_SQUASH[squash(k)] ??= k;

function sameThing(name) {
  const low = String(name || "").toLowerCase();
  if (low in PRICE || low in HARVEST) return low;
  const said = (ALIAS[low] || "").toLowerCase();
  if (said && (said in PRICE || said in HARVEST)) return said;
  return BY_SQUASH[squash(low)] || low;
}

function cost(r, mode) {
  let total = 0;
  const lines = [], missing = [], tools = [];
  let anyGathered = false, gate = 0;
  for (const g of r.ings) {
    const k = sameThing(g.n);
    const p = PRICE[k] || {};
    if (p.sell != null) {
      total += p.sell * g.a;
      lines.push({ ...g, each: p.sell, from: p.sellBot, how: "buy" });
    } else if (k in HARVEST && mode !== "buy") {
      anyGathered = true;
      const worth = mode === "value" ? (p.buy || 0) : 0;
      total += worth * g.a;
      const h = HARVEST[k] || {};
      lines.push({ ...g, each: worth, how: "gather",
                   lvl: h.lvl, tool: h.tool, nexus: h.nexus });
      if (h.nexus) gate = Math.max(gate, h.nexus);
      if (h.tool && !tools.includes(h.tool)) tools.push(h.tool);
    } else {
      missing.push(g.n);
      lines.push({ ...g, each: null, how: "none" });
    }
  }
  const p = PRICE[r.item.toLowerCase()] || {};
  let each = p.buy, where = "bot", who = p.buyBot;
  if (each == null && r.vendor != null) { each = r.vendor; where = "vendor"; who = null; }
  if (each == null) { each = 0; where = "nobody"; }
  // A mix of magic arrows takes fifty of each ingredient and gives back
  // seventy-five arrows. The cost above is for the whole mix, so what it
  // is worth has to be for the whole mix too; comparing it with the
  // price of one arrow had the tab reporting a 45,000 loss on a batch
  // that sells for 2,625. The wiki calls the number resamount, and a
  // recipe without one makes a single item.
  const makes = r.makes > 1 ? r.makes : 1;
  // At a school you get the experience instead of the item. So the mix
  // still costs what it costs and sells for nothing, and the gold a
  // point of experience costs is the whole cost of the mix. That is
  // the number that decides whether the walk to a school is worth it,
  // and it is not the same ranking as the one for mixing to sell.
  const e = expFor(r);
  const sells = e.school ? 0 : each * makes;
  const profit = sells - total;
  // An ingredient nobody sells and nobody harvests counts as nothing
  // above, so the total is an understatement rather than a figure. The
  // experience beside it is unaffected - that comes from the recipe -
  // so the row is still worth showing, with the money left blank.
  const priced = !missing.length;
  return {
    cost: total, lines, missing, gathered: anyGathered, priced,
    gate, tools, sells, each, makes, where, who, profit, xp: e,
    margin: priced && total > 0 ? profit / total * 100 : null,
    perXp: priced && e.exp > 0 ? -profit / e.exp : null,
  };
}
const icon = it => it.img
  ? `<img src="${m.imgBase}${it.img}" loading="lazy" alt="">`
  : `<span class="noimg"></span>`;

/* masthead ----------------------------------------------------------- */
document.getElementById("ledger").innerHTML = [
  [m.botCount, "bots"], [m.itemCount, "items"], [m.listingCount, "offers"],
  ...(m.playerCount ? [[m.playerCount, "players"]] : []),
  ...(DATA.online ? [[DATA.online.n, "online"]] : []),
  [m.lastScrape ? new Date(m.lastScrape).toLocaleTimeString("en-GB",
     { hour: "2-digit", minute: "2-digit" }) : "–", "last read"],
].map(([n, k]) => `<div><div class="n">${
  typeof n === "number" ? n.toLocaleString("en-GB") : n
}</div><div class="k">${k}</div></div>`).join("");

document.getElementById("foot").innerHTML = `
  <div class="footgrid">
    <div>
      <b>EL Headquarters</b> collects what the trade bots are buying and
      selling, what everything costs to craft, and where players stand,
      and puts it in one place. Prices are read every hour.
    </div>
    <div>
      Prices from <a href="https://bots.el-services.net/">bots.el-services.net</a>.
      Recipes and harvestables from the
      <a href="https://el-wiki.holy-eternalland.de/">EL wiki</a>.
      Player stats from <a href="https://www.eternal-lands.com/">eternal-lands.com</a>.
      The in-game calendar and the record of every special day come from
      <a href="https://mercator.holy-eternalland.de/">Mercator</a>.
      Item artwork is from Eternal Lands; the creature and achievement
      pictures are the wiki's. All of it is copied here so visiting this
      site costs them nothing. Thanks to everyone who maintains them.
    </div>
    <div>
      Prices last read ${m.lastScrape
        ? new Date(m.lastScrape).toLocaleString("en-GB",
            { day: "numeric", month: "short", hour: "2-digit",
              minute: "2-digit" })
        : "\u2013"}.
      ${m.privateCount ? `${m.privateCount} players have privacy mode on and
        are left out of the rankings.` : ""}
      <br>A community project, not affiliated with Eternal Lands.
      Spotted something wrong? Tell stann in game.
    </div>
  </div>`;

/* home ---------------------------------------------------------------
   What has changed since you last looked, then a way into each section.
   Everything on this page links somewhere.                             */
const EVICON = { invasion: "fight", "invasion over": "fight",
                 pulled: "fight", message: "events", joker: "joker",
                 lottery: "chest", treasure: "chest", donation: "coin" };

function evIcon(what) {
  const id = EVICON[what] || (what ? "find" : null);
  return id ? `<svg class="ic"><use href="#i-${id}"/></svg>` : "";
}

const SECTIONS = [
  { id: "market", name: "Market",
    what: "Every item, who sells it cheapest and who pays most",
    n: () => `${DATA.items.length} items` },
  { id: "fight", name: "Fight",
    what: "Every creature, what it drops, and what the drops are worth",
    n: () => `${(DATA.creatures || []).length} creatures` },
  { id: "craft", name: "Craft",
    what: "What a craft costs at today's prices, and what a level costs",
    n: () => `${DATA.meta.recipeCount} recipes` },
  { id: "instances", name: "Instances",
    what: "What is behind each door, what a clear pays, and how to get in",
    n: () => `${(DATA.instances || []).length} instances` },
  { id: "maps", name: "Maps",
    what: "Every map: what harvests there, what hunts there, who stands where",
    n: () => `${(DATA.maps || []).length} maps` },
  { id: "players", name: "Players",
    what: "Skill rankings with real levels, PK records and level-ups",
    n: () => `${DATA.meta.playerCount} players` },
  { id: "quests", name: "Quests",
    what: "Every quest written up: who starts it, what it needs, what it pays",
    n: () => `${(DATA.quests || []).length} quests` },
  { id: "online", name: "Online",
    what: "Who is in the game right now, and which bots are up",
    n: () => DATA.online
      ? `${fmt(DATA.online.n)} players, ${fmt(DATA.online.bots)} bots`
      : "not read yet" },
  { id: "guilds", name: "Guilds",
    what: "Rosters, and how a guild's members rank against each other",
    n: () => {
      const g = DATA.guilds || [];
      return g.length === 1 ? `${g[0].name}, ${g[0].members.length} members`
                            : `${g.length} guilds`;
    } },
  { id: "events", name: "Events",
    what: "Who finds the pears and jokers, and where the invasions land",
    n: () => `${fmt((DATA.eventTotals || {}).all || 0)} broadcasts` },
  { id: "days", name: "Days",
    what: "What today's special day does, and every day the game can throw",
    n: () => `${Object.keys(DATA.dayRef || {}).length} special days` },
  { id: "bots", name: "Bots",
    what: "Every trade bot, where it stands and what room it has left",
    n: () => `${DATA.bots.length} bots` },
];

// A day lasts about six hours, and the only clock we can read is the one
// in the bot site's header. When that header stops moving, the honest
// thing is to say we cannot tell, not to print a date from last week.
function todayBanner() {
  const t = DATA.today;
  if (!t) return "";
  if (t.stale) return `<div class="today k-unknown">
    <div class="dayname">We cannot tell you what day it is</div>
    <div class="daywhat">Special days last about six hours. The clock we
      read, in the header of the bot site, has shown the same reading for
      ${Math.round(t.heldHours)} hours, so it is not keeping time. Type
      <b>#day</b> in game for the real answer.</div>
    <div class="daywhen">Everything below is still accurate: what each day
      does, and what it costs to start one yourself.</div>
  </div>`;
  // Mercator gives the month as a number and nobody publishes the names,
  // so the date is written the way the game writes it.
  const numeric = /^\d+$/.test(String(t.month || ""));
  const when = numeric
    ? `${t.day}-${t.month}-${String(t.year).padStart(4, "0")}`
    : [t.day ? ordinal(t.day) : null, t.month ? "of " + t.month : null,
       t.year != null ? "year " + String(t.year).padStart(4, "0") : null]
      .filter(Boolean).join(" ");
  const g = gameNow();
  return `<div class="today k-${esc(t.ticked ? t.kind : "unknown")}">
    <div class="dayname">${esc(t.special)}${
      t.ticked ? "" : ` <span class="unsure">unconfirmed</span>`}</div>
    ${t.what ? `<div class="daywhat">${esc(t.what)}</div>` : ""}
    ${g && !g.stale
      ? `<div class="daywhen"><span id="gclock" class="gclock">${
          gameDate(g)} \u00b7 ${g.h}:${String(g.m).padStart(2, "0")}</span>
         <span class="muted">game time, running</span></div>`
      : when ? `<div class="daywhen">${esc(when)}${
          t.ticked ? "" : ` \u2014 this is what the bot site header says, but
          we have not yet watched it change, so check with <b>#day</b> in
          game`}</div>` : ""}
    ${g && g.warning ? `<div class="warning">${esc(g.warning)}${
      g.monsters ? ` <span class="muted">${fmt(g.monsters)} monsters</span>`
      : ""}</div>` : ""}
  </div>`;
}

// A game day is six real hours and the clock runs 0:00 to 5:59, measured
// off fifteen years of announcements rather than assumed. So the page can
// run the clock on from the last reading; the hourly reading only has to
// correct for the server having been down.
const GAME_DAY_MINUTES = 360;
const REAL_MS_PER_GAME_MINUTE = 60000;

function gameNow() {
  const c = DATA.clock;
  if (!c) return null;
  const read = Date.parse(c.at);
  if (!read) return null;
  const elapsed = Math.floor((Date.now() - read) / REAL_MS_PER_GAME_MINUTE);
  // A reading much older than an hour means the scrape is not running,
  // and a clock that has drifted for days is worse than no clock.
  const stale = Date.now() - read > 3 * 3600 * 1000;
  let total = c.h * 60 + c.m + Math.max(0, elapsed);
  const rolled = Math.floor(total / GAME_DAY_MINUTES);
  total %= GAME_DAY_MINUTES;
  let day = (c.day || 1) + rolled, month = c.month || 1, year = c.year || 0;
  while (day > 30) { day -= 30; month += 1; }
  while (month > 12) { month -= 12; year += 1; }
  return {
    h: Math.floor(total / 60), m: total % 60, day, month, year, stale,
    readAt: read,
    // Shown only while it is still news: Mercator keeps the text up long
    // after the invasion, so the clock goes by when it first appeared.
    warning: (Date.now() - Date.parse(c.warnSince || c.at) < 25 * 60 * 1000
              && !/invasion is over/i.test(c.warning || ""))
      ? c.warning : null,
    monsters: c.monsters,
  };
}

function gameDate(g) {
  return `${g.day}-${String(g.month).padStart(2, "0")}-`
       + `${String(g.year).padStart(4, "0")}`;
}

// Redrawing the whole tab every minute would fight with scrolling and
// typing, so the clock writes into its own element.
let clockTimer = null;
function startClock() {
  if (clockTimer) clearInterval(clockTimer);
  const tick = () => {
    const el = document.getElementById("gclock");
    const g = gameNow();
    if (!el || !g) { clearInterval(clockTimer); clockTimer = null; return; }
    el.textContent = `${gameDate(g)} \u00b7 ${g.h}:${String(g.m).padStart(2, "0")}`;
  };
  tick();
  clockTimer = setInterval(tick, 10000);
}

// Mercator spells the days slightly differently from our own reference
// table ("Leonard's day" against "Leonard's Day"), so names are matched
// without case.
function kindOf(name) {
  const ref = DATA.dayRef || {};
  const hit = Object.keys(ref).find(k =>
    k.toLowerCase() === String(name || "").toLowerCase());
  return hit ? ref[hit].kind : "unknown";
}

// How often this day has actually turned up, and how much of that was
// players paying for it rather than the game.
function seenLine(v) {
  const s = v.seen;
  if (!s) return "";
  const bits = [`seen ${fmt(s.times)}\u00d7`];
  if (s.summoned) bits.push(`${fmt(s.summoned)} paid for`);
  return `<div class="seen">${bits.join(" \u00b7 ")}</div>`;
}

// Most good days can be started on demand with a stone, and most bad ones
// cleared with one. Only the ones a bot is actually selling get a price.
function stoneLine(v) {
  if (v.stonePrice) return `<span class="stone">${
    fmt(v.stonePrice.price)}</span><br><span class="sm">${
    botLink(v.stonePrice.bot)}</span>`;
  if (v.stone) return `<span class="sm">no bot has one</span>`;
  return "";
}
const ordinal = n => n + (["th","st","nd","rd"][
  (n % 100 - 20) % 10] || ["th","st","nd","rd"][n % 100] || "th");

/* Beside the day, because the two answer the same question - what is
   going on in the game right now - and a player checking one wants the
   other in the same glance. Short on purpose: the state, who ran the
   last one and where, and a way through to the rest. */
function invasionBox() {
  const clock = DATA.clock || {};
  const last = (DATA.modInvasions || [])[0];
  const read = (clock.at || "").slice(0, 16).replace("T", " ");
  if (clock.monsters == null && !last) return "";
  const ago = last
    ? Math.round((Date.now() - Date.parse(last.to + "Z")) / 60000) : null;
  return `<aside class="invbox${clock.monsters ? " up" : ""}">
    <h3><svg class="ic"><use href="#i-moon"/></svg>Invasion</h3>
    <div class="state">${clock.monsters == null ? "Not known"
      : clock.monsters ? `${fmt(clock.monsters)} still up` : "All quiet"}</div>
    ${whereNow(clock)}
    <div class="sm muted" style="margin-top:7px">${clock.monsters == null
      ? "the game did not say"
      : `when we last looked<br>${esc(read)} UTC`}</div>
    ${last && !clock.monsters ? `<div class="lastone">
      <div class="sm muted">Last one a moderator ran</div>
      <div>${last.mods.map(playerLink).join(", ")}${last.maps.length
        ? ` \u00b7 ${last.maps.map(mapLink).join(", ")}` : ""}</div>
      <div class="sm muted">${ago != null && ago >= 0
        ? gapWords(ago) + " ago" : esc(last.from.replace("T", " "))}</div>
    </div>` : ""}
    <a class="seeall" href="#events/invasions">Every invasion \u2192</a>
  </aside>`;
}

function renderHome(view, count) {
  count.textContent = "";
  const moves = (DATA.moves || []).slice(0, 8);
  const ups = (DATA.movers || []).slice(0, 8);
  const span = DATA.meta.moveSpanHours;

  const movesPanel = `<div><h3>Prices that moved${
    span ? ` <span class="sm">in the last ${
      span < 24 ? span + " hours" : "day"}</span>` : ""}</h3>
    ${moves.length ? `<table>${moves.map(mv => `<tr>
      <td>${esc(mv.item)}</td>
      <td class="num sm">${fmt(mv.was)} \u2192 ${fmt(mv.now)}</td>
      <td class="num ${mv.pct > 0 ? "t-sea" : "patina"}">${
        typeof mv.pct === "number" && isFinite(mv.pct)
          ? `${mv.pct > 0 ? "+" : ""}${mv.pct.toFixed(0)}%`
          : "\u2013"}</td></tr>`).join("")}</table>`
      : `<div class="caveat">Nothing has shifted by more than 1%.</div>`}</div>`;

  const upsPanel = `<div><h3>Levelled up <span class="sm">recently</span></h3>
    ${ups.length ? `<table>${ups.map(u => `<tr>
      <td>${playerLink(u.name)}</td><td>${esc(u.stat)}</td>
      <td class="num brass">${u.now}</td>
      <td class="num sm">${esc(u.at.slice(5))}</td></tr>`).join("")}</table>`
      : `<div class="caveat">No level-ups yet. They appear once players have
         been read on two different days.</div>`}</div>`;

  // The day-stone board belongs on the front page: it is the one ranking
  // here that measures what someone has given the server rather than what
  // they have taken out of it.
  const stones = (DATA.summoners || []).slice(0, 10);
  const stonesPanel = !stones.length ? "" : `<div>
    <h3>Most day stones used <span class="sm">all time</span></h3>
    <table>${stones.map((pl, i) => `<tr>
      <td class="nowrap"><span class="pos${i < 3 ? " medal" : ""}">${
        i + 1}</span>${playerLink(pl.name)}</td>
      <td class="num brass">${fmt(pl.n)}</td>
    </tr>`).join("")}</table>
    <a class="seeall" href="#days">All ${
      fmt((DATA.summoners || []).length)} of them \u2192</a></div>`;

  const box = invasionBox();
  view.innerHTML = (box
      ? `<div class="toprow">${todayBanner()}${box}</div>`
      : todayBanner())
    + `<div class="cols" style="margin-top:26px">${movesPanel}${upsPanel}${
        stonesPanel}</div>`
    + `<h2 class="group">Everything here</h2>
       <div class="sections">${SECTIONS.map(sec => `
         <a class="sec" href="#${sec.id}">
           <span class="sechead"><span class="nm2"><svg class="ic secic"
             ><use href="#i-${sec.id}"/></svg>${sec.name}</span>
             <span class="tally2">${sec.n()}</span></span>
           <span class="sm">${sec.what}</span></a>`).join("")}</div>`;

  wirePlayerLinks();
}

/* navigation ----------------------------------------------------------
   The address bar carries where you are, so a page can be pasted into
   game chat: #craft, #players/stann, #bots/Keruma.                     */
const TABS = ["home", "market", "craft", "fight", "instances", "maps",
              "players", "quests", "events", "guilds", "online", "days",
              "bots"];

function go(tab, sub) {
  const want = "#" + tab + (sub ? "/" + encodeURIComponent(sub) : "");
  if (location.hash === want) applyRoute(); else location.hash = want;
}

function applyRoute() {
  const raw = decodeURIComponent(location.hash.replace(/^#/, ""));
  const [t, ...rest] = raw.split("/");
  const sub = rest.join("/");
  // The profit tab is gone, but links to it are not, so it lands on the
  // market, which is the nearest thing to what it showed.
  tab = TABS.includes(t) ? t : (t === "profit" ? "market" : "home");
  focusBot = tab === "bots" && sub ? sub : null;
  focusPlayer = tab === "players" && sub ? sub : null;
  focusQuest = tab === "quests" && sub ? sub : null;
  focusGuild = tab === "guilds" && sub ? sub : null;
  focusBeast = tab === "fight" && sub ? sub : null;
  focusItem = tab === "market" && sub ? sub : null;
  focusMap = tab === "maps" && sub ? sub : null;
  // #events/invasions opens the invasion board rather than a leaderboard,
  // so the front page can link straight to it.
  if (tab === "events") eboard = sub === "invasions" ? "_inv"
    : (sub || eboard);
  sortKey = null;
  document.querySelectorAll("nav button").forEach(b =>
    b.classList.toggle("on", b.dataset.tab === tab));
  window.scrollTo({ top: 0 });
  render();
}

const setTab = t => go(t);
window.addEventListener("hashchange", applyRoute);

document.querySelectorAll("nav button").forEach(btn =>
  btn.onclick = () => {
    document.getElementById("q").value = "";
    go(btn.dataset.tab);
  });
document.getElementById("q").oninput = () => {
  focusBot = null; focusPlayer = null; focusQuest = null;
  focusGuild = null; focusBeast = null; focusItem = null;
  focusMap = null; render();
};
// Scoped to #modewrap. As ".modes button" it also caught the Players
// view buttons, which carry no data-mode, so looking at Achievements
// quietly set the Craft tab's pricing to undefined - which priced
// gathered materials at nothing.
document.querySelectorAll("#modewrap button").forEach(b => b.onclick = () => {
  document.querySelectorAll("#modewrap button").forEach(x =>
    x.classList.remove("on"));
  b.classList.add("on"); craftMode = b.dataset.mode; render();
});

/* The experience controls. Kept in the toolbar rather than inside the
   view so that render() never rebuilds them - typing a Rationality
   into a box that is about to be replaced loses the caret on the
   first keystroke. */
{
  const god = document.getElementById("xgod");
  for (let i = XP.godMin ?? -2; i <= (XP.godMax ?? 5); i++) {
    const pct = i * (XP.godStep || 4);
    god.insertAdjacentHTML("beforeend", `<option value="${i}">${
      i === 0 ? "none" : (i > 0 ? "+" + i : i)}${
      pct ? ` (${pct > 0 ? "+" : ""}${pct}%)` : ""}</option>`);
  }
  const day = document.getElementById("xday");
  day.insertAdjacentHTML("beforeend", `<option value="">ordinary day</option>`);
  for (const name of Object.keys(XP_DAYS).sort())
    day.insertAdjacentHTML("beforeend",
      `<option value="${esc(name)}">${esc(name)}</option>`);

  const rt = document.getElementById("xrat");
  const sc = document.getElementById("xschool");
  rt.value = rat || ""; god.value = godRank; day.value = expDay;
  sc.classList.toggle("on", atSchool);

  // An empty box is not Rationality zero, which no character has - it
  // means the reader has not said, so the table shows the figure the
  // wiki prints and nothing is quietly added to it.
  rt.oninput = () => {
    rat = rt.value.trim() === "" ? 0
      : Math.max(RAT_MIN, Math.min(RAT_MAX, Math.round(+rt.value || 0)));
    rememberXp(); render();
  };
  god.onchange = () => { godRank = +god.value; rememberXp(); render(); };
  day.onchange = () => { expDay = day.value; rememberXp(); render(); };
  sc.onclick = () => {
    atSchool = !atSchool; sc.classList.toggle("on", atSchool);
    rememberXp(); render();
  };
}

function openBot(name) { go("bots", name); }

const wireBotLinks = () =>
  document.querySelectorAll("a.lnk[data-bot]").forEach(a =>
    a.onclick = e => { e.stopPropagation(); openBot(a.dataset.bot); });

/* price spread ------------------------------------------------------- */
function axis(it) {
  const all = [...it.sell, ...it.buy].map(l => l.price);
  if (all.length < 2) return "";
  const lo = Math.min(...all), hi = Math.max(...all);
  if (hi === lo) return "";
  const log = hi / Math.max(lo, 0.01) > 40;
  const at = p => {
    const f = log ? (Math.log(p) - Math.log(lo)) / (Math.log(hi) - Math.log(lo))
                  : (p - lo) / (hi - lo);
    // hi and lo are equal when every price is the same, and the
    // fraction is then 0/0.
    return isFinite(f) ? (f * 100).toFixed(2) : "0.00";
  };
  const s = it.best.sell, b = it.best.buy;
  const gap = s && b && b.price > s.price
    ? `<div class="overlap" style="left:${at(s.price)}%;width:${
        at(b.price) - at(s.price)}%"></div>` : "";
  const pins = side => it[side].map(l =>
    `<div class="pin ${side[0]}" style="left:${at(l.price)}%" title="${
      esc(l.bot)} ${fmt(l.price)}"></div>`).join("");
  return `<div class="axis">
    <div class="track">${gap}${pins("sell")}${pins("buy")}</div>
    <div class="ends"><span>${fmt(lo)}</span><span>${fmt(hi)}</span></div>
    <div class="legend">
      <span class="swatch" style="background:var(--brass)"></span>on sale
      &nbsp;&nbsp;<span class="swatch" style="background:var(--patina)"></span>wanted
      ${log ? "&nbsp;&nbsp;log scale" : ""}</div>
  </div>`;
}

function detailRow(it, span) {
  const col = (rows, title, cls) => `
    <div><h3>${title} <span>${rows.length}</span></h3>
    ${rows.length ? `<table>${rows.map(l => `<tr>
      <td class="num ${cls}">${fmt(l.price)}</td>
      <td class="num sm">${qty(l.qty)}</td>
      <td>${botLink(l.bot)}</td>
      <td class="sm">${esc(l.loc)}</td></tr>`).join("")}</table>`
      : `<div class="sm">Nobody.</div>`}</div>`;
  const s = it.best.sell, b = it.best.buy;
  let verdict;
  if (s && b) {
    const d = b.price - s.price;
    verdict = d > 0
      ? `Buy at <b class="brass">${fmt(s.price)}</b> from ${botLink(s.bot)},
         sell at <b class="patina">${fmt(b.price)}</b> to ${botLink(b.bot)}
         — <b>${fmt(d)}</b> a unit.`
      : `Cheapest is <b class="brass">${fmt(s.price)}</b>, best buyer pays
         <b class="patina">${fmt(b.price)}</b>. No money in it.`;
    if (d > 0 && b.emu === 0)
      verdict += ` <span class="t-sea">${esc(b.bot)} has no EMU free,
        so it may not be able to take any.</span>`;
  } else if (s) { verdict = "On sale, nobody buying."; }
  else if (b)   { verdict = "Wanted, nobody selling."; }
  else          { verdict = "Nothing live."; }
  return `<tr class="detail"><td colspan="${span}"><div class="dwrap">
    <div class="verdict">${verdict}</div>
    ${axis(it)}
    <div class="cols">
      ${col(it.sell, "On sale", "brass")}
      ${col(it.buy, "Wanted", "patina")}
    </div></div></td></tr>`;
}

const isOpen = (it, n, q) => openIds.has(it.id) || (q && n <= AUTO_OPEN_UPTO);

/* rendering ---------------------------------------------------------- */
function head(cols) {
  return "<thead><tr>" + cols.map(c =>
    `<th class="${c.num ? "num " : ""}${c.hide ? "hide-sm" : ""}" data-k="${
      c.k || ""}">${c.t}${sortKey === c.k && c.k
        ? (sortDir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")
    + "</tr></thead>";
}
function sortRows(rows, def) {
  const k = sortKey || def, dir = sortKey ? sortDir : 1;
  return rows.sort((a, b) => {
    const x = typeof k === "function" ? k(a) : a[k];
    const y = typeof k === "function" ? k(b) : b[k];
    if (typeof x === "string" || typeof y === "string")
      return dir * String(x ?? "").localeCompare(String(y ?? ""));
    return dir * ((x ?? -Infinity) < (y ?? -Infinity) ? 1 : -1);
  });
}
function wireSort() {
  document.querySelectorAll("th[data-k]").forEach(th => {
    if (!th.dataset.k) return;
    th.onclick = () => {
      const k = th.dataset.k;
      if (sortKey === k) sortDir *= -1; else { sortKey = k; sortDir = 1; }
      render();
    };
  });
}
function wireRows() {
  document.querySelectorAll("tr.item").forEach(tr => tr.onclick = () => {
    const id = +tr.dataset.id;
    openIds.has(id) ? openIds.delete(id) : openIds.add(id);
    render();
  });
}
function matches(it, q) {
  if (!q) return true;
  if (it.name.toLowerCase().includes(q)) return true;
  return [...it.sell, ...it.buy].some(l =>
    l.bot.toLowerCase().includes(q) || (l.loc || "").toLowerCase().includes(q));
}

function render() {
  const q = document.getElementById("q").value.trim().toLowerCase();
  const view = document.getElementById("view");
  const count = document.getElementById("count");
  document.getElementById("toolbar").style.visibility =
    tab === "home" ? "hidden" : "visible";
  document.getElementById("modewrap").style.display =
    tab === "craft" ? "flex" : "none";
  document.getElementById("expwrap").style.display =
    tab === "craft" ? "flex" : "none";
  document.getElementById("viewwrap").style.display =
    tab === "players" && !focusPlayer ? "flex" : "none";
  document.getElementById("skillpick").style.display =
    tab === "players" && !focusPlayer && pview === "skills"
      ? "inline-block" : "none";

  if (tab === "bots" && focusBot) return renderBot(view, count);
  if (tab === "bots")   return renderBotList(view, count, q);
  if (tab === "home")   return renderHome(view, count);
  if (tab === "online") return renderOnline(view, count, q);
  if (tab === "guilds") return focusGuild
    ? renderOneGuild(view, count, q) : renderGuilds(view, count);
  if (tab === "events") return eboard === "_inv"
    ? renderInvasions(view, count, q) : renderEvents(view, count, q);
  if (tab === "quests" && focusQuest) return renderOneQuest(view, count);
  if (tab === "quests") return renderQuests(view, count, q);
  if (tab === "days")   return renderDays(view, count, q);
  if (tab === "maps" && focusMap) return renderOneMap(view, count);
  if (tab === "maps")   return renderMaps(view, count, q);
  if (tab === "fight" && focusBeast) return renderOneBeast(view, count);
  if (tab === "fight")  return renderFight(view, count, q);
  if (tab === "instances") return renderInstances(view, count, q);
  if (tab === "market" && focusItem)
    return renderOneItem(view, count, focusItem);
  if (tab === "craft")  return renderCraft(view, count, q);
  if (tab === "players") return renderPlayers(view, count, q);

  const items = DATA.items.filter(it => matches(it, q));
  if (!items.length) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">Nothing matches that.</div>`;
    return;
  }
  return renderMarket(view, count, items, q);
}

/* one item, everything ------------------------------------------------
   The market knows what an item costs, the wiki knows what drops it, the
   recipes know what it makes and what makes it, and the quest guide
   knows who wants it. Each of those already travels with the page, so
   the join happens here rather than in the data: it costs nothing to
   ship and is built once, the first time somebody opens an item.      */
const ikey = s => (s || "").toLowerCase().replace(/[^a-z0-9]/g, "")
                           .replace(/s$/, "");

/* Place names that begin with the name of an item: a quest sending you
   to Emerald Valley is not a quest about emeralds. Map names are mostly
   two words, so the first two of a longer one count as a place too.   */
let PLACES = null;
function places() {
  if (PLACES) return PLACES;
  const out = new Set();
  const add = name => {
    if (!name) return;
    const low = String(name).toLowerCase().trim();
    if (low) out.add(low);
    const words = low.split(/\s+/);
    if (words.length > 2) out.add(words.slice(0, 2).join(" "));
  };
  (DATA.creatures || []).forEach(c => (c.places || []).forEach(pl => {
    add(pl.where); add(pl.region); }));
  (DATA.bots || []).forEach(b => {
    add(b.map); add(String(b.location || "").split(" - ")[0]); });
  PLACES = [...out];
  return PLACES;
}

/* A plain substring would have Bone matching Bonefish and Sword matching
   Swordsman, so the characters on either side have to be non-letters. */
function hasWord(hay, needle) {
  let at = 0;
  for (;;) {
    const i = hay.indexOf(needle, at);
    if (i < 0) return false;
    const before = i === 0 ? " " : hay[i - 1];
    const after = hay[i + needle.length] || " ";
    const clean = !/[a-z0-9]/.test(before) && !/[a-z0-9]/.test(after);
    // Something longer and place-shaped starting right here wins.
    const isPlace = clean && places().some(pl =>
      pl.length > needle.length && hay.startsWith(pl, i));
    if (clean && !isPlace) return true;
    at = i + 1;
  }
}

let IDX = null;
function itemIndex() {
  if (IDX) return IDX;
  const drops = {}, made = {}, uses = {}, inQuest = {};
  const push = (map, key, val) => {
    const k = ikey(key);
    if (k) (map[k] = map[k] || []).push(val);
  };
  (DATA.creatures || []).forEach(c => {
    (c.drops || []).forEach(d => push(drops, d.item,
      { who: c.name, n: d.n, rare: 0 }));
    (c.rare || []).forEach(d => push(drops, d.item,
      { who: c.name, n: d.n, rare: 1 }));
  });
  (DATA.recipes || []).forEach(r => {
    made[ikey(r.item)] = r;
    (r.ings || []).forEach(g => push(uses, g.n, { item: r.item, a: g.a }));
  });
  // Short names throw up too much noise to be worth matching on.
  const named = DATA.items.filter(i => i.name.length >= 5)
                          .map(i => [i.name.toLowerCase(), i.name]);
  // A quest's text is not all strings: a reward is {amount, what} and a
   // step is {n, text, sub}. Joining those gives "[object Object]" and
   // loses the steps, which is exactly where the items are named. So
   // every string anywhere inside the quest is collected instead, which
   // also survives the shape changing again.
  const allText = (v, out) => {
    if (v == null) return out;
    if (typeof v === "string") out.push(v);
    else if (Array.isArray(v)) v.forEach(x => allText(x, out));
    else if (typeof v === "object") Object.values(v).forEach(x => allText(x, out));
    return out;
  };
  (DATA.quests || []).forEach(qu => {
    const blob = allText(qu, []).join(" ").toLowerCase();
    named.forEach(([low, real]) => {
      if (hasWord(blob, low)) push(inQuest, real, qu.name);
    });
  });
  IDX = { drops, made, uses, inQuest };
  return IDX;
}

const itemByKey = name =>
  DATA.items.find(i => ikey(i.name) === ikey(name));

/* An icon for an item we only know the name of, which is how the craft
   tab and the drop lists refer to them. Built once; a name with no
   artwork gets an empty space the same size, so names stay lined up. */
let IMG_BY_NAME = null;
function nameIcon(name) {
  if (!IMG_BY_NAME) {
    IMG_BY_NAME = {};
    DATA.items.forEach(i => { if (i.img) IMG_BY_NAME[ikey(i.name)] = i.img; });
  }
  const file = IMG_BY_NAME[ikey(name)];
  return file
    ? `<img src="${m.imgBase}${file}" loading="lazy" alt="">`
    : `<span class="noimg"></span>`;
}

function itemLink(name) {
  const it = itemByKey(name);
  return it ? `<a href="#market/${encodeURIComponent(it.name)}">${
    esc(name)}</a>` : esc(name);
}

function renderOneItem(view, count, name) {
  const it = itemByKey(name);
  if (!it) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">No item called ${esc(name)}.
      <a href="#market">Back to the market</a>.</div>`;
    return;
  }
  const X = itemIndex(), k = ikey(it.name);
  const drops = X.drops[k] || [], made = X.made[k];
  const uses = X.uses[k] || [], quests = X.inQuest[k] || [];
  const harvest = (DATA.harvestables || {})[it.name];
  const s = it.best.sell, b = it.best.buy;
  count.textContent = `${it.sell.length + it.buy.length} offer${
    it.sell.length + it.buy.length === 1 ? "" : "s"}`;

  // A popular stone has thirty bots wanting it, and what drops it
  // matters more than the thirtieth offer, so the lists are cut off.
  const OFFERS_SHOWN = 12;
  const side = (rows, title, cls, empty) => `
    <div><h3>${title} <span>${rows.length}</span></h3>
      ${rows.length ? `<table>${rows.slice(0, OFFERS_SHOWN).map(l => `<tr>
        <td class="num ${cls}">${fmt(l.price)}</td>
        <td class="num sm">${qty(l.qty)}</td>
        <td>${botLink(l.bot)}</td>
        <td class="sm">${esc(l.loc)}</td></tr>`).join("")}</table>
        ${rows.length > OFFERS_SHOWN ? `<p class="note">and ${
          rows.length - OFFERS_SHOWN} more.</p>` : ""}`
        : `<div class="sm">${empty}</div>`}</div>`;
  const money = `<div class="cols">
    ${side(it.sell, "On sale", "brass", "Nobody is selling it.")}
    ${side(it.buy, "Wanted", "patina", "No bot is buying it.")}</div>`;

  const dropBlock = !drops.length ? "" : `
    <h2 class="group">What drops it</h2>
    <table class="itab"><thead><tr><th class="wide">Creature</th>
      <th class="num">Drops</th><th></th></tr></thead>
    <tbody>${drops.slice().sort((a, b2) =>
      a.rare - b2.rare || a.who.localeCompare(b2.who)).map(d => `<tr>
      <td><a href="#fight/${encodeURIComponent(d.who)}">${esc(d.who)}</a></td>
      <td class="num sm">${d.n ? esc(d.n) : ""}</td>
      <td>${d.rare
        ? `<span class="evkind"><svg class="ic"><use href="#i-find"/></svg
           >rare</span>` : ""}</td></tr>`).join("")}</tbody></table>`;

  const madeBlock = !made ? "" : `
    <h2 class="group">How it is made</h2>
    <p class="note">${esc(made.skill)} level ${made.level}${
      made.nexus ? `, <b>${esc(made.nexus)} nexus ${made.nexusLvl}</b>` : ""}${
      made.exp ? `, ${fmt(made.exp)} experience` : ""}${
      made.makes > 1 ? `. One mix makes <b>${fmt(made.makes)}</b>` : ""}${
      made.vendor ? `. A vendor pays ${fmt(made.vendor)} each.` : "."}
      ${made.tool || made.food || made.knows ? `Needs ${[
        made.tool ? `a <b>${esc(made.tool)}</b>` : null,
        made.food ? `<b>${Math.round(made.food)} food</b> a mix` : null,
        made.knows ? `<b>${esc(made.knows)}</b> read first` : null,
      ].filter(Boolean).join(", ")}.` : ""}</p>
    <table class="itab"><thead><tr><th class="num">Need</th>
      <th class="wide">Ingredient</th>
      <th class="num">At cheapest</th></tr></thead>
    <tbody>${(made.ings || []).map(g => {
      const sub = itemByKey(g.n);
      const line = sub && sub.best.sell ? sub.best.sell.price * g.a : null;
      return `<tr><td class="num sm">${g.a}</td>
      <td><div class="nm">${nameIcon(g.n)}<span>${itemLink(g.n)}</span></div></td>
      <td class="num ${line ? "brass" : "sm"}">${
        line ? fmt(line) : "no bot sells it"}</td></tr>`;
    }).join("")}</tbody></table>
    ${(() => {
      const cost = (made.ings || []).reduce((t, g) => {
        const sub = itemByKey(g.n);
        return sub && sub.best.sell ? t + sub.best.sell.price * g.a : t;
      }, 0);
      const known = (made.ings || []).every(g => {
        const sub = itemByKey(g.n);
        return sub && sub.best.sell; });
      if (!cost) return "";
      // The cost above is for one mix, so what the mix is worth has to
      // be the price of everything the mix gives back, not of one of it.
      const n = made.makes > 1 ? made.makes : 1;
      const take = b ? b.price * n : null;
      return `<p class="note">${known ? "" : "At least "}<b>${fmt(cost)}</b>
        in ingredients at today's cheapest${take
          ? `, against <b class="patina">${fmt(take)}</b> a bot pays for the
             ${n > 1 ? `${fmt(n)} you get` : "one you get"}.` : "."}</p>`;
    })()}`;

  // A bar goes into dozens of things. Show enough to be useful and say
  // how many more there are rather than running down the page.
  const USES_SHOWN = 15;
  const sortedUses = uses.slice().sort((a, b2) =>
    a.item.localeCompare(b2.item));
  const usesBlock = !uses.length ? "" : `
    <h2 class="group">What it goes into <span class="count">${
      uses.length}</span></h2>
    <table class="itab"><thead><tr><th class="wide">Recipe</th>
      <th class="num">Needs</th></tr></thead>
    <tbody>${sortedUses.slice(0, USES_SHOWN).map(u => `<tr>
      <td><div class="nm">${nameIcon(u.item)}<span>${
        itemLink(u.item)}</span></div></td>
      <td class="num sm">${u.a}</td></tr>`).join("")}</tbody></table>
    ${uses.length > USES_SHOWN ? `<p class="note">and ${
      uses.length - USES_SHOWN} more.</p>` : ""}`;

  const harvestBlock = !harvest ? "" : `
    <h2 class="group">Harvesting it</h2>
    <p class="note">${esc(harvest.kind || "Harvestable")}${
      harvest.level ? `, level ${harvest.level}` : ""}${
      harvest.exp ? `, ${harvest.exp} experience each` : ""}.${
      harvest.needs_item ? ` Needs ${esc(harvest.needs_item)}.` : ""}</p>`;

  const questBlock = !quests.length ? "" : `
    <h2 class="group">Quests that mention it</h2>
    <div class="namegrid">${[...new Set(quests)].map(n =>
      `<a class="chip" href="#quests/${encodeURIComponent(n)}">${esc(n)}</a>`
      ).join("")}</div>`;

  const nothing = !drops.length && !made && !uses.length && !harvest
    && !quests.length;

  view.innerHTML = `
    <div class="bothead withpic">
      <button class="back">All items</button>
      ${it.img ? `<img class="pic" src="${m.imgBase}${it.img}" alt="">` : ""}
      <h2>${esc(it.name)}</h2>
    </div>
    <div class="qnpc">${s && b
      ? `Cheapest is <b class="brass">${fmt(s.price)}</b> from ${
          botLink(s.bot)}; the best buyer is ${botLink(b.bot)} at
         <b class="patina">${fmt(b.price)}</b>.`
      : s ? `On sale from <b class="brass">${fmt(s.price)}</b>. No bot is
             buying it.`
      : b ? `No bot is selling it. ${botLink(b.bot)} pays
             <b class="patina">${fmt(b.price)}</b>.`
      : "No bot is trading it right now."}</div>
    ${money}${dropBlock}${madeBlock}${usesBlock}${harvestBlock}${questBlock}
    ${nothing ? `<p class="note">Nothing else is known about this one:
      no creature on the wiki drops it, no recipe makes it, and no quest
      names it.</p>` : ""}`;
  view.querySelector(".back").onclick = () => go("market");
  wireBotLinks();
}

function renderMarket(view, count, items, q) {
  items = sortRows(items, "name");
  count.textContent = `${items.length} item${items.length === 1 ? "" : "s"}`;
  view.innerHTML = `<div class="scroller"><table class="mkt">${head([
    { t: "Item", k: "name" },
    { t: "Cheapest", k: it => it.best.sell?.price, num: 1 },
    { t: "Seller" },
    { t: "Stock", k: it => cap(it.best.sell?.qty ?? 0), num: 1, hide: 1 },
    { t: "Best buyer", k: it => it.best.buy?.price, num: 1 },
    { t: "Buyer" },
    { t: "Offers", k: it => it.sell.length + it.buy.length, num: 1, hide: 1 },
  ])}<tbody>${items.map(it => {
    const s = it.best.sell, b = it.best.buy;
    const who = l => l ? `${botLink(l.bot)}<br><span class="sm">${
      esc(l.map || "")}</span>` : "–";
    return `<tr class="item ${isOpen(it, items.length, q) ? "open" : ""}"
        data-id="${it.id}">
      <td><div class="nm">${icon(it)}<a class="iname"
        href="#market/${encodeURIComponent(it.name)}">${esc(it.name)}</a></div></td>
      <td class="num brass">${s ? fmt(s.price) : "–"}</td>
      <td>${who(s)}</td>
      <td class="num sm hide-sm">${s ? qty(s.qty) : "–"}</td>
      <td class="num patina">${b ? fmt(b.price) : "–"}</td>
      <td>${who(b)}</td>
      <td class="num sm hide-sm">${it.sell.length + it.buy.length}</td></tr>
      ${isOpen(it, items.length, q) ? detailRow(it, 7) : ""}`;
  }).join("")}</tbody></table></div>`;
  wireRows(); wireSort(); wireBotLinks();
}

/* players -------------------------------------------------------------
   About a third of players have privacy mode on, so every table here is
   of players with public stats rather than of the game. Say so.         */
const PLAYERS = DATA.players || [];
const PUBLIC = PLAYERS.filter(p => !p.private);
const SKILLS = (DATA.skills || []).slice().sort((a, b) =>
  a === "Overall" ? -1 : b === "Overall" ? 1 : a.localeCompare(b));
/* Composite rankings. The official page has these and they are the ones
   people argue about. Combat and non-combat are split the way the game
   groups them; say so, since it is a judgement call at the edges.      */
const COMBAT = ["Attack", "Defense", "Defence", "Ranging", "Summoning",
                "Magic"];
const NONCOMBAT = ["Harvest", "Harvesting", "Alchemy", "Potion",
                   "Manufacture", "Manufacturing", "Crafting",
                   "Engineering", "Tailoring"];
const realSkills = p => Object.entries(p.stats)
  .filter(([n, v]) => v.k === "skill" && n !== "Overall");

const COMPOSITES = {
  "Combat total": {
    note: "Attack, Defense, Ranging, Summoning and Magic added together",
    of: p => {
      const v = realSkills(p).filter(([n]) => COMBAT.includes(n));
      return v.length ? v.reduce((t, [, x]) => t + x.v, 0) : null;
    },
  },
  "Non-combat total": {
    note: "the gathering and making skills added together",
    of: p => {
      const v = realSkills(p).filter(([n]) => NONCOMBAT.includes(n));
      return v.length ? v.reduce((t, [, x]) => t + x.v, 0) : null;
    },
  },
  "All skills total": {
    note: "every skill added together, Overall excluded",
    of: p => {
      const v = realSkills(p);
      return v.length ? v.reduce((t, [, x]) => t + x.v, 0) : null;
    },
  },
  "Jack of all trades": {
    note: "your lowest skill - rewards being well rounded rather than "
        + "specialised",
    of: p => {
      const v = realSkills(p);
      return v.length ? Math.min(...v.map(([, x]) => x.v)) : null;
    },
  },
};
const COMPOSITE_NAMES = Object.keys(COMPOSITES);

function statOf(p, key) {
  if (COMPOSITES[key]) return COMPOSITES[key].of(p);
  return p.stats[key] ? p.stats[key].v : null;
}

const pickEl = document.getElementById("skillpick");
if (pickEl && SKILLS.length) {
  pickEl.innerHTML = `<option value="">Every skill</option>`
    + `<optgroup label="Skill">`
    + SKILLS.map(s => `<option value="${esc(s)}">${esc(s)}</option>`).join("")
    + `</optgroup><optgroup label="Combined">`
    + COMPOSITE_NAMES.map(s =>
        `<option value="${esc(s)}">${esc(s)}</option>`).join("")
    + `</optgroup>`;
  pickEl.value = pskill;
  pickEl.onchange = () => { pskill = pickEl.value; render(); };
}
document.querySelectorAll("#viewwrap button").forEach(b => b.onclick = () => {
  document.querySelectorAll("#viewwrap button").forEach(x =>
    x.classList.remove("on"));
  b.classList.add("on"); pview = b.dataset.pview; focusPlayer = null; render();
});
const playerLink = n =>
  `<a class="lnk" data-player="${esc(n)}">${esc(n)}</a>`;
const wirePlayerLinks = () =>
  document.querySelectorAll("a.lnk[data-player]").forEach(a =>
    a.onclick = e => { e.stopPropagation(); go("players", a.dataset.player); });

const caveat = `<div class="caveat">${
  DATA.meta.playerCount} players with public stats. ${
  DATA.meta.privateCount} have privacy mode on, so they are not shown
  here \u2014 any of them could be top of this table.</div>`;

// The leaderboard runs to several hundred names, so it opens short.
let summonersShown = 25;

/* fight ---------------------------------------------------------------
   Creature stats and drop tables from the wiki, with what the bots pay
   for each drop. The money figure is a ceiling, not an average: a drop
   written "0-35 Gold coins" is priced at 35, and rare drops are not
   counted towards it at all.                                         */

// Wiki figures arrive as text, sometimes with a unit: "26 seconds",
// "105/90". Sorting needs the number in front of it.
const num = v => {
  const m = /-?\d+(?:\.\d+)?/.exec(String(v == null ? "" : v));
  return m ? parseFloat(m[0]) : -1;
};

const beastBy = name => (DATA.creatures || []).find(c =>
  c.name.toLowerCase() === String(name || "").toLowerCase());

const KINDS = { animal: "Animals", monster: "Monsters",
                instance: "Instance", invance: "Invance",
                invasion: "Invasion", other: "Other" };

function beastMatches(c, q) {
  if (!q) return true;
  return [c.name, (c.kinds || []).join(" "),
          (c.places || []).map(p => p.where).join(" "),
          (c.instances || []).join(" "),
          (c.drops || []).map(d => d.item).join(" "),
          (c.rare || []).map(d => d.item).join(" ")]
    .join(" ").toLowerCase().includes(q);
}

/* An instance is a fixed set of creatures behind one door, which is
   why people ask what is in one rather than what a Blue Dragon is worth
   on its own. The wiki names which instances each creature appears in,
   so the question is answerable by turning that round. */
// The instances have their own tab. This row filters creatures by
// what kind of thing they are, and "Instance" here still means a
// creature you only meet inside one.
function fightPicker() {
  const all = DATA.creatures || [];
  return `<div class="pills">
    <button class="pill${fkind ? "" : " on"}" data-fkind="">Everything</button>
    ${Object.entries(KINDS).map(([k, label]) => {
      const n = all.filter(c => (c.kinds || []).includes(k)).length;
      return n ? `<button class="pill${fkind === k ? " on" : ""}"
        data-fkind="${k}">${esc(label)}</button>` : "";
    }).join("")}</div>`;
}

function wireFightPicker(view) {
  view.querySelectorAll("[data-fkind]").forEach(b => b.onclick = () => {
    fkind = b.dataset.fkind; render();
  });
}

/* An instance is six to eight people behind one door against five
   waves of whatever the game picks, so the question is never what a
   Blue Dragon is worth on its own. It is what is in there, how many,
   and whether the clear pays. The wiki's Instances page says all three;
   el_instances.py reads it. */
function countTop(text) {
  // "1-2" means at most two, "150" means 150.
  const last = String(text == null ? "" : text).split("-").pop();
  const n = parseInt(last.replace(/[^0-9]/g, ""), 10);
  return isFinite(n) ? n : 1;
}

function instanceWorth(inst) {
  /* The game picks one option per wave when the instance starts, so a
     clear is worth somewhere between the cheapest run of choices and
     the richest. Both are "at most", since a drop written 0-35 gold is
     counted at 35. */
  let low = 0, high = 0, known = false, more = false;
  (inst.waves || []).forEach(wave => {
    const each = wave.map(o => countTop(o.count) * (o.worth || 0));
    if (each.some(v => v > 0)) known = true;
    if (wave.some(o => o.more)) more = true;
    low += Math.min(...each);
    high += Math.max(...each);
  });
  return known ? { low, high, more } : null;
}

function instanceRares(inst) {
  const byName = new Map((DATA.creatures || []).map(c => [c.name, c]));
  const best = new Map();
  (inst.waves || []).forEach(wave => wave.forEach(o => {
    const c = byName.get(o.creature);
    (c && c.rare || []).forEach(d => {
      const was = best.get(d.item);
      if (!was || (d.most || 0) > (was.most || 0)) best.set(d.item, d);
    });
  }));
  return [...best.values()].sort((a, b) => (b.most || 0) - (a.most || 0));
}

function whoMayEnter(inst) {
  if (!inst.adFrom) return "";
  if (inst.adTo) return `${inst.adFrom}–${inst.adTo} a/d`;
  return `${inst.adFrom}+ a/d`;
}

function instanceMatches(inst, q) {
  if (!q) return true;
  return [inst.player, inst.name, inst.nick, inst.short,
          (inst.waves || []).flat().map(o => o.creature).join(" ")]
    .join(" ").toLowerCase().includes(q);
}

/* What happens in one, as opposed to what is in one: how a group gets
   through the door, what a death costs, and what cuts the wait. All
   of it is the wiki's, read by el_instances.py rather than written
   here, so a rule the game changes changes here too. Folded away
   because it is fifteen rules long and true of all six. */
function instanceHow() {
  const how = DATA.instanceHow || {};
  const cols = [["Getting in", how.entering], ["Inside", how.inside],
                ["Leaving", how.leaving], ["Worth knowing", how.notes]]
    .filter(([, lines]) => (lines || []).length);
  const offers = how.offers || [];
  if (!cols.length && !offers.length) return "";
  return `<details class="howbox"><summary>How an instance works \u2014
      getting a group in, what dying costs, and cutting the wait</summary>
    <div class="howin">
      ${cols.map(([head, lines]) => `<div class="howcol"><h4>${esc(head)}</h4>
        <ul>${lines.map(l => `<li>${esc(l)}</li>`).join("")}</ul></div>`).join("")}
      ${offers.length ? `<div class="howcol"><h4>Cutting the wait</h4>
        <ul>${offers.map(o => `<li>${o.count} ${itemLink(o.item)} takes
          <b class="brass">${o.hours} hours</b> off</li>`).join("")}${
          (how.offerNote || []).map(n => `<li>${esc(n)}</li>`).join("")}</ul>
        </div>` : ""}
    </div></details>`;
}

function renderInstances(view, count, q) {
  const all = (DATA.instances || []).filter(i => instanceMatches(i, q));
  count.textContent = `${all.length} instance${all.length === 1 ? "" : "s"}`;
  if (!all.length) {
    view.innerHTML = `<div class="empty">${(DATA.instances || []).length
      ? "Nothing matches that."
      : "No instance data yet."}</div>`;
    return;
  }
  view.innerHTML = instanceHow() + `
    <div class="grouphint">Five waves behind every door, in the order
      the game sends them, easiest instance first. A wave written with
      "or" is a choice the game makes when the instance starts, so a
      clear is worth somewhere between the two. Everything is priced at
      what bots pay today, before rare drops, and a drop written
      0–35 gold is counted at 35.</div>
    ${all.map(inst => {
      const money = instanceWorth(inst);
      const rare = instanceRares(inst).slice(0, 3);
      const facts = [
        whoMayEnter(inst),
        inst.people ? `${inst.people} people` : "",
        inst.minutes ? `${inst.minutes} minutes to clear it` : "",
        inst.wait ? `${inst.wait} hours between visits` : "",
      ].filter(Boolean);
      return `
      <h2 class="group">${esc(inst.player || inst.name)}
        <span class="count">${esc(inst.name)} map${inst.nick
          && inst.nick.toLowerCase() !== (inst.player || "").toLowerCase()
          ? `, the ${esc(inst.nick)}` : ""}</span></h2>
      <div class="insttop">
        ${inst.thumb ? `<a href="${DATA.meta.instBase}${inst.img}"
          target="_blank" rel="noopener"><img class="instshot" loading="lazy"
          src="${DATA.meta.instBase}${inst.thumb}"
          alt="The ${esc(inst.name)} instance map"></a>` : ""}
        <div class="instside">
          <div class="facts">${facts.map(f =>
            `<span class="fact">${esc(f)}</span>`).join("")}</div>
          ${(inst.notes || []).length ? `<div class="grouphint">${
            inst.notes.map(esc).join(" ")}</div>` : ""}
          ${inst.guide ? `<div class="grouphint">Guide on the wiki:
            <a href="${WIKI}${encodeURIComponent(
              inst.guide.replace(/ /g, "_"))}" target="_blank"
              rel="noopener">${esc(inst.guide)}</a></div>` : ""}
          ${money ? `<div class="grouphint">A clear carries <b
            class="brass">${money.low === money.high ? fmt(money.high)
              : `${fmt(money.low)}–${fmt(money.high)}`}${money.more ? "+" : ""
              }</b> gold at most, before rare drops.${money.more
            ? " The plus is for the creatures in here whose gold the wiki has"
              + " never written down." : ""}${rare.length ? ` Best rare drop in
            here: ${rare.map(d => `${itemLink(d.item)}${d.most
              ? ` at <b class="brass">${fmt(d.most)}</b>` : ""}`)
              .join(", ")}.` : ""}</div>` : ""}
        </div>
      </div>
      <div class="scroller"><table class="waves"><thead><tr>
        <th class="num">Wave</th><th>What comes through</th>
        <th class="num hide-sm">Health each</th>
        <th class="num">Worth</th>
      </tr></thead><tbody>${(inst.waves || []).map((wave, i) =>
        wave.map((o, j) => `<tr>
          <td class="num sm">${j ? `<span class="sm">or</span>` : i + 1}</td>
          <td><div class="nm">${o.img
            ? `<img class="beast" src="${m.beastImgBase}${o.img}"
                 loading="lazy" alt="">` : `<span class="noimg"></span>`
            }<span class="many">${esc(o.count || "?")}×</span>
            <a class="lnk blnk" href="#fight/${
              encodeURIComponent(o.creature)}">${esc(o.creature)}</a></div></td>
          <td class="num sm hide-sm">${esc(o.health || "–")}</td>
          <td class="num ${o.worth ? "brass" : "sm"}">${
            worthText(countTop(o.count) * (o.worth || 0), o.more)}</td>
        </tr>`).join("")).join("")}</tbody></table></div>`;
    }).join("")}`;
}

/* A creature that fights in an instance and in an invasion has a drop
   table for each, and they are not the same table: a Castellan killed
   in the Dungeon carries about 835,000 gold, and the same Castellan in
   an invasion about 340,000. Listing both as one run of rows read as
   one creature dropping everything twice. */
function killWorth(c) {
  return Math.max(c.worth || 0, c.worthInst || 0);
}

/* A figure with something unpriced inside it is a floor, not a total.
   The wiki records no amount at all for some gold drops - a Meltean's
   is written "??" - so those creatures are worth at least what is
   shown and nobody can say how much more. */
function worthText(value, more) {
  if (!value) return more ? "?" : "\u2013";
  return fmt(value) + (more ? "+" : "");
}

function dropGroups(drops) {
  const LABEL = { instance: "Drops in an instance",
                  invasion: "Drops in an invasion" };
  const kinds = [...new Set(drops.map(d => d.where || ""))];
  if (kinds.length < 2) return drops.length ? [["Drops", drops]] : [];
  return ["instance", "invasion", ""].filter(k => kinds.includes(k))
    .map(k => [LABEL[k] || "Drops", drops.filter(d => (d.where || "") === k)]);
}

/* maps ----------------------------------------------------------------
   The wiki keeps a page per map and they are all laid out alike, so
   el_maps.py reads the lot: what harvests there, what hunts there, who
   stands where, and which maps it leads to. What this adds is the join
   - a lilac is worth something at a bot, a wolf is worth something to
   kill, and the map page cannot know either.                         */

/* Where a map sits in the walk round the world. The wiki spells a few
   of them differently from the list - Kusamura Jungle for Kusamura,
   Crystal Caverns for Crystal Cavern - so a name counts as a match
   when either one starts with the other. */
function walkRank(name) {
  const order = (DATA.meta || {}).mapOrder || [];
  const low = String(name || "").toLowerCase();
  let best = order.length;
  order.forEach((m, i) => {
    if ((low.startsWith(m) || m.startsWith(low)) && i < best) best = i;
  });
  return best;
}

function byWalk(a, b) {
  // Seridia is where everybody starts, so it comes first.
  if (a.land !== b.land) return a.land === "Seridia" ? -1 : 1;
  const ra = walkRank(a.name), rb = walkRank(b.name);
  return ra - rb || a.name.localeCompare(b.name);
}

const mapBy = name => (DATA.maps || []).find(m =>
  m.name.toLowerCase() === String(name || "").toLowerCase());

const mapLink = name => mapBy(name)
  ? `<a class="lnk mlnk" href="#maps/${encodeURIComponent(name)}">${
      esc(name)}</a>`
  : esc(name || "");

// "[84,39]" for one, "[84,39] and 3 more" for a handful. The wiki marks
// its own pick in bold and that is the one worth leading with.
function spotList(at) {
  if (!at || !at.length) return "";
  const pick = at.find(p => p.pick) || at[0];
  const rest = at.length - 1;
  return `<span class="tile">[${pick.x},${pick.y}]</span>${rest
    ? ` <span class="sm muted">and ${rest} more</span>` : ""}`;
}

function renderMaps(view, count, q) {
  const all = (DATA.maps || []).filter(m => {
    if (mland && m.land !== mland) return false;
    if (!q) return true;
    return [m.name, m.short, m.land, m.about,
            (m.harvest || []).map(h => h.name).join(" "),
            (m.creatures || []).map(c => c.name).join(" "),
            (m.npcs || []).map(n => n.name).join(" ")]
      .join(" ").toLowerCase().includes(q);
  });
  count.textContent = `${all.length} map${all.length === 1 ? "" : "s"}`;
  const pills = `<div class="pills">${
    [["", "Everywhere"], ["Seridia", "Seridia"], ["Irilion", "Irilion"]]
      .map(([k, label]) => `<button class="pill${mland === k ? " on" : ""}"
        data-land="${k}">${label}</button>`).join("")}</div>`;
  if (!all.length) {
    view.innerHTML = pills + `<div class="empty">${(DATA.maps || []).length
      ? "Nothing matches that." : "No map data yet."}</div>`;
    wireLand(view);
    return;
  }
  /* Walk order, not alphabetical. The same list the bots are grouped
     by: Isla Prima, White Stone, Desert Pines and on round, because
     that is the order a player holds the world in their head and an
     alphabet puts Naralik between Morcraven and Nordcarn by accident.
     A map the list has never heard of goes after the ones it has,
     alphabetically, rather than at the front. */
  const outside = all.filter(m => !m.inside_of).sort(byWalk);
  const inside = all.filter(m => m.inside_of)
    .sort((a, b) => byWalk(mapBy(a.inside_of) || a, mapBy(b.inside_of) || b)
                    || a.name.localeCompare(b.name));
  const card = m => `<a class="mapcard" href="#maps/${
    encodeURIComponent(m.name)}">
    ${m.thumb ? `<img src="${m.mapBase || DATA.meta.mapBase}${m.thumb}"
        loading="lazy" alt="">`
      : `<span class="noimg maptile"></span>`}
    <span class="mapname">${esc(m.name)}${m.short
      ? ` <span class="sm muted">${esc(m.short)}</span>` : ""}</span>
    <span class="sm muted">${[
      (m.harvest || []).length ? `${(m.harvest || []).length} to harvest` : "",
      (m.creatures || []).length ? `${(m.creatures || []).length} creatures` : "",
      (m.npcs || []).length ? `${(m.npcs || []).length} NPCs` : "",
    ].filter(Boolean).join(" · ") || "nothing listed yet"}</span>
    ${m.inside_of ? `<span class="sm muted">inside ${esc(m.inside_of)}</span>`
      : ""}</a>`;
  const byLand = land => outside.filter(m => m.land === land);
  const block = (land, rows) => !rows.length ? "" : `
    ${mland ? "" : `<h2 class="group">${esc(land)} <span class="count">${
      rows.length} maps</span></h2>`}
    <div class="mapgrid">${rows.map(card).join("")}</div>`;
  view.innerHTML = pills
    + block("Seridia", byLand("Seridia"))
    + block("Irilion", byLand("Irilion"))
    + insideBlock(inside);
  wireLand(view);
}

/* A hundred and twenty caves, mines, temples and sewers. Most have no
   drawing, so as cards they are a wall of empty tiles; grouped under
   the map you walk in from, they are a list you can actually use. */
function insideBlock(inside) {
  if (!inside.length) return "";
  const byParent = new Map();
  inside.forEach(m => {
    const key = m.inside_of || "Somewhere else";
    if (!byParent.has(key)) byParent.set(key, []);
    byParent.get(key).push(m);
  });
  return `<h2 class="group">Caves, buildings and the underworld
      <span class="count">${inside.length}</span></h2>
    <div class="insidegrid">${[...byParent.entries()].map(([parent, rows]) => `
      <div class="insidecol">
        <h3>${mapLink(parent)}</h3>
        ${rows.map(m => `<a class="insideone" href="#maps/${
          encodeURIComponent(m.name)}">${esc(m.name)}${
          (m.creatures || []).length ? `<span class="sm muted">${
            m.creatures.length} creature${
            m.creatures.length === 1 ? "" : "s"}</span>` : ""}</a>`).join("")}
      </div>`).join("")}</div>`;
}

function wireLand(view) {
  view.querySelectorAll("[data-land]").forEach(b => b.onclick = () => {
    mland = b.dataset.land; render();
  });
}

/* The one number on the wiki that answers "is it worth going" - how
   long you walk from a storage to the nearest patch of the stuff, and
   which storage that is when it is not this map's own. */
function walkCell(h) {
  const say = (w, where) => `<span class="tile">[${w.x},${w.y}]</span>${
    w.walk ? ` <b>${esc(w.walk)}</b>` : ""}${where
    ? ` <span class="sm muted">to ${mapLink(where)}</span>` : ""}`;
  const bits = [];
  if (h.near) bits.push(say(h.near, null));
  if (h.off) bits.push(say(h.off, h.off.map));
  // The wiki works this out by hand and has not got to every row.
  return bits.join("<br>") || `<span class="sm muted">\u2013</span>`;
}

function renderOneMap(view, count) {
  const m = mapBy(focusMap);
  if (!m) {
    view.innerHTML = `<div class="empty">No map by that name.</div>`;
    count.textContent = "";
    return;
  }
  count.textContent = "";
  const base = DATA.meta.mapBase;
  const faces = DATA.npcPics || {};

  const harvest = !(m.harvest || []).length ? "" : `
    <h2 class="group withicon"><svg class="ic"><use href="#i-leaf"/></svg>
      <span>What harvests here</span>
      <span class="count">${m.harvest.length}</span></h2>
    <div class="scroller"><table class="mapt"><thead><tr>
      <th>What</th><th class="num">Level</th><th>Spots</th>
      <th>Closest to a storage</th><th class="num">Bots pay</th>
    </tr></thead><tbody>${m.harvest.map(h => `<tr>
      <td><div class="nm">${nameIcon(h.item || h.name)}${
        h.item ? itemLink(h.item) : esc(h.name)}</div></td>
      <td class="num sm">${h.lvl != null ? fmt(h.lvl) : "–"}</td>
      <td class="sm">${spotList(h.at)}${h.what
        ? ` <span class="sm muted">${esc(h.what)}</span>` : ""}</td>
      <td class="sm">${walkCell(h)}</td>
      <td class="num ${h.pays ? "brass" : "sm muted"}">${h.pays
        ? fmt(h.pays) : "no bot buys it"}</td>
    </tr>`).join("")}</tbody></table></div>
    ${m.harvest.some(h => (h.near || {}).walk || h.off) ? `<div
      class="caveat">The walk is from this map's storage unless another
      is named.</div>` : ""}`;

  const beasts = !(m.creatures || []).length ? "" : `
    <h2 class="group withicon"><svg class="ic"><use href="#i-fight"/></svg>
      <span>What hunts here</span>
      <span class="count">${m.creatures.length}</span></h2>
    <div class="scroller"><table class="mapt"><thead><tr>
      <th>Creature</th><th class="num">Att</th><th class="num">Def</th>
      <th class="num">Health</th><th class="num">A kill is worth</th>
      <th>Seen at</th>
    </tr></thead><tbody>${m.creatures.map(c => `<tr>
      <td><div class="nm">${c.img
        ? `<img class="beast" src="${DATA.meta.beastImgBase}${c.img}"
             loading="lazy" alt="">` : `<span class="noimg"></span>`}
        <a class="lnk blnk" href="#fight/${encodeURIComponent(c.name)}">${
          esc(c.name)}</a></div></td>
      <td class="num sm">${c.att != null ? c.att : "–"}</td>
      <td class="num sm">${c.def != null ? c.def : "–"}</td>
      <td class="num sm">${c.health != null ? c.health : "–"}</td>
      <td class="num ${c.worth ? "brass" : "sm muted"}">${c.worth
        ? fmt(c.worth) : "–"}</td>
      <td class="sm">${spotList(c.at)}</td>
    </tr>`).join("")}</tbody></table></div>`;

  const people = !(m.npcs || []).length ? "" : `
    <h2 class="group withicon"><svg class="ic"><use href="#i-players"/></svg>
      <span>Who is here</span><span class="count">${m.npcs.length}</span></h2>
    <div class="scroller"><table class="mapt"><tbody>${m.npcs.map(n => `<tr>
      <td><div class="nm">${faces[n.name]
        ? `<img class="face sm" src="${DATA.meta.npcBase}${faces[n.name]}"
             loading="lazy" alt="">` : `<span class="noimg"></span>`}
        <span>${esc(n.name)}</span></div></td>
      <td class="sm">${esc(n.what || "")}${n.quest
        ? ` · ${questLink(n.quest)}` : ""}</td>
      <td class="sm nowrap">${spotList(n.at)}</td>
    </tr>`).join("")}</tbody></table></div>`;

  const ways = !(m.exits || []).length ? "" : `
    <h2 class="group withicon"><svg class="ic"><use href="#i-maps"/></svg>
      <span>Where you can go from here</span></h2>
    <div class="scroller"><table class="mapt"><tbody>${m.exits.map(x => `<tr>
      <td><div class="nm">${mapLink(x.name)}${x.pk
        ? ` <span class="gate">PK</span>` : ""}</div></td>
      <td class="sm">${esc(x.how)}</td>
      <td class="sm nowrap">${spotList(x.at)}</td>
    </tr>`).join("")}</tbody></table></div>`;

  const within = !(m.inside || []).length ? "" : `
    <h2 class="group">Inside this map</h2>
    <div class="scroller"><table class="mapt"><tbody>${m.inside.map(x => `<tr>
      <td>${mapLink(x.name)}</td>
      <td class="sm nowrap">${spotList(x.at)}</td></tr>`).join("")}
    </tbody></table></div>`;

  const extras = !(m.specials || []).length ? "" : `
    <h2 class="group">Worth knowing about</h2>
    <div class="scroller"><table class="mapt"><tbody>${
      m.specials.map(x => `<tr><td>${esc(x.name)}</td>
        <td class="sm">${esc(x.what || "")}</td>
        <td class="sm nowrap">${spotList(x.at)}</td></tr>`).join("")}
    </tbody></table></div>`;

  const traders = !(m.bots || []).length ? "" : `
    <h2 class="group withicon"><svg class="ic"><use href="#i-bots"/></svg>
      <span>Bots standing here</span></h2>
    <div class="facts">${m.bots.map(b =>
      `<span class="fact"><a class="lnk" data-bot="${esc(b.name)}"
        href="#bots/${encodeURIComponent(b.name)}">${esc(b.name)}</a>${
        b.x != null ? ` <span class="tile">[${b.x},${b.y}]</span>` : ""
        }</span>`).join("")}</div>`;

  view.innerHTML = `
    <div class="maphead">
      <a class="pill" href="#maps">All maps</a>
      <h2>${esc(m.name)}</h2>
      ${m.short ? `<span class="count">${esc(m.short)}</span>` : ""}
      <span class="count">${esc(m.land)}</span>
      ${m.inside_of ? `<span class="count">inside ${
        mapLink(m.inside_of)}</span>` : ""}
    </div>
    <div class="maptop${m.img ? "" : " nopic"}">
      ${m.img ? `<img class="mapbig" src="${base}${m.img}" alt="Map of ${
        esc(m.name)}">` : ""}
      <div class="mapside">
        ${m.about ? `<div class="mapabout">${esc(m.about)}</div>` : ""}
        ${(m.notes || []).length ? `<ul class="mapnotes">${m.notes.map(n =>
          `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
        <div class="facts">
          ${(m.storage || []).map(s =>
            `<span class="fact"><svg class="ic"><use href="#i-chest"/></svg>
              Storage at ${spotList(s.at) || esc(s.name)}</span>`).join("")}
          ${(m.exits || []).length ? `<span class="fact"><svg class="ic">
            <use href="#i-maps"/></svg>${m.exits.length} way${
            m.exits.length === 1 ? "" : "s"} out</span>` : ""}
          ${(m.bots || []).length ? `<span class="fact"><svg class="ic">
            <use href="#i-bots"/></svg>${m.bots.length} bot${
            m.bots.length === 1 ? "" : "s"}</span>` : ""}
        </div>
      </div>
    </div>
    ${harvest}${beasts}${people}${extras}${within}${traders}${ways}
    <div class="caveat">Written up by the Eternal Lands community on the
      wiki. The levels, prices and what a kill is worth are ours.</div>`;
  wireBotLinks();
}

function renderFight(view, count, q) {

  const all = DATA.creatures || [];
  if (!all.length) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">No creature data yet.</div>`;
    return;
  }
  let list = all.filter(c => beastMatches(c, q));
  if (fkind) list = list.filter(c => (c.kinds || []).includes(fkind));
  list = sortRows(list, killWorth);

  count.textContent = `${fmt(list.length)} creature${
    list.length === 1 ? "" : "s"}${fkind && KINDS[fkind]
    ? ", " + KINDS[fkind].toLowerCase() : ""}`;

  const picker = fightPicker();

  view.innerHTML = picker + `<div class="scroller"><table>${head([
    { t: "Creature", k: "name" },
    { t: "Att", k: c => num(c.attack), num: 1, hide: 1 },
    { t: "Def", k: c => num(c.defense), num: 1, hide: 1 },
    { t: "Health", k: c => num(c.material), num: 1, hide: 1 },
    { t: "Respawn", k: c => num(c.respawn), num: 1, hide: 1 },
    { t: "Drops" },
    { t: "Worth", k: killWorth, num: 1 },
  ])}<tbody>${list.map(c => `<tr>
      <td><div class="nm">${c.img
          ? `<img class="beast" src="${m.beastImgBase}${c.imgThumb}"
               loading="lazy" alt="">`
          : `<span class="noimg"></span>`}<a class="lnk blnk"
          href="#fight/${encodeURIComponent(c.name)}">${
        esc(c.name)}</a></div>${(c.kinds || []).length
        ? `<div class="seen">${(c.kinds || []).map(k => esc(KINDS[k] || k))
            .join(" \u00b7 ")}</div>` : ""}</td>
      <td class="num sm hide-sm">${esc(c.attack || "")}</td>
      <td class="num sm hide-sm">${esc(c.defense || "")}</td>
      <td class="num sm hide-sm">${esc(c.material || "")}</td>
      <td class="num sm hide-sm">${esc(c.respawn || "")}</td>
      <td class="sm">${(c.drops || []).slice(0, 3).map(d =>
        `${d.n ? esc(d.n) + " " : ""}${esc(d.item)}`).join(", ")}${
        (c.drops || []).length > 3 ? " \u2026" : ""}</td>
      <td class="num brass">${killWorth(c) || c.more
        ? worthText(killWorth(c), c.more) : ""}</td>
    </tr>`).join("")}</tbody></table></div>
    ${list.length ? `<div class="caveat">Worth is the most a kill can be
      carrying, not an average: a drop written 0-35 gold coins is counted
      at 35, and rare drops are not counted at all. Stats and drops come
      from the EL wiki, prices from the bots.</div>`
      : `<div class="empty">Nothing matches that.</div>`}`;
  wireSort();
  wireFightPicker(view);
}

function renderOneBeast(view, count) {
  const c = beastBy(focusBeast);
  count.textContent = "";
  if (!c) {
    view.innerHTML = `<div class="empty">No such creature.</div>`;
    return;
  }
  const stats = Object.entries(c.stats || {});
  const dropTable = rows => !rows.length ? "" : `<table>${rows.map(d => `<tr>
      <td><div class="nm">${nameIcon(d.item)}<span>${
        d.n ? `<span class="sm muted">${esc(d.n)}</span> ` : ""}${
        itemLink(d.item)}${d.note
          ? ` <span class="sm muted">(${esc(d.note)})</span>` : ""
        }</span></div></td>
      <td class="num ${d.pays && !d.unknown ? "brass" : "sm muted"}">${
        !d.pays ? "no bot buys it"
        : d.unknown ? "how many is not recorded" : fmt(d.most)}</td>
      <td class="sm">${d.bot ? botLink(d.bot) : ""}</td>
    </tr>`).join("")}</table>`;

  view.innerHTML = `
    <div class="bothead${c.img ? " withpic" : ""}${
      c.img && !c.imgSmall ? " bigpic" : ""}">
      <button class="back">All creatures</button>
      ${c.img ? `<img class="pic${c.imgSmall ? " tiny" : " photo"}"
        src="${m.beastImgBase}${c.img}"
        title="${c.imgOf ? `Picture of an ordinary ${esc(c.imgOf)}`
                         : esc(c.name)}" alt="">` : ""}
      <h2>${esc(c.name)}</h2>
      <span class="where">${(c.kinds || []).map(k => esc(KINDS[k] || k))
        .join(" \u00b7 ")}</span>
    </div>
    ${c.imgOf ? `<p class="note">This is an invasion's version of an
      ordinary <a href="#fight/${encodeURIComponent(c.imgOf)}">${
      esc(c.imgOf)}</a>, whose picture it is borrowing; it has none of
      its own.</p>` : ""}
    ${c.worth || c.worthInst ? `<div class="qnpc">A kill is carrying at
      most <b>${fmt(killWorth(c))}</b> gold, before rare drops.${c.more
        ? " And more than that: one of the things it drops has no amount"
          + " written down on the wiki." : ""}${c.worthInst && c.worth
        && c.worthInst !== c.worth ? ` That is inside an instance; in an
      invasion it carries ${fmt(Math.min(c.worth, c.worthInst))}.` : ""
      }</div>` : ""}
    <div class="cols">
      <div>
        ${stats.length ? `<div class="qblock"><h3>Statistics</h3>
          <table>${stats.map(([k, v]) => `<tr><td>${esc(k)}</td>
            <td class="sm">${esc(v)}</td></tr>`).join("")}</table></div>` : ""}
        ${(c.places || []).length ? `<div class="qblock"><h3>Found in</h3>
          <ul class="plain">${c.places.map(p => `<li>${esc(p.where)}${
            p.region ? ` <span class="sm muted">${esc(p.region)}</span>`
            : ""}</li>`).join("")}</ul></div>` : ""}
        ${(c.instances || []).length ? `<div class="qblock">
          <h3>Instances</h3><ul class="plain">${c.instances.map(i =>
            `<li>${esc(i)}</li>`).join("")}</ul></div>` : ""}
      </div>
      <div style="flex: 2 1 420px">
        ${dropGroups(c.drops || []).map(([label, rows]) =>
          `<div class="qblock"><h3>${esc(label)}</h3>
            ${dropTable(rows)}</div>`).join("")}
        ${(c.rare || []).length ? `<div class="qblock"><h3>Rare drops</h3>
          <div class="panelhint">Players confirm these on the wiki as they
            find them, so the list grows and nobody knows the odds.</div>
          ${dropTable(c.rare)}</div>` : ""}
      </div>
    </div>
    <div class="caveat">Stats and drops from the EL wiki, prices from the
      bots. A drop written as a range is priced at the top of it.</div>`;

  wireBotLinks();
  const back = view.querySelector(".back");
  if (back) back.onclick = () => go("fight");
}

/* guilds --------------------------------------------------------------
   Who is in which guild is published nowhere, so this comes from
   guild.txt, kept by hand. A guild page is the same rankings as the
   players tab, narrowed to one roster, which is the only way to see
   where someone stands among the people they actually play with.    */

/* What a day does, as a picture. The rules read the day's own
   description rather than its name, because the names say nothing: the
   Day of Aleksei Stakhanov is a harvesting day and the Day of Joule is
   a manufacturing one, and only the effect text tells you so. Order
   matters - eating is checked before fighting, or the Day of Bones
   would be a combat day on the strength of "creatures drop more". */
const DAY_ICONS = [
  // Weather first: an acid rain day destroys worn items, which would
  // otherwise read as a manufacturing day.
  [/acid rain|solar flare/, "warn"],
  [/ranging/, "bow"],
  [/summon/, "magic"],
  // "No book knowledge needed for harvesting, manufacturing, alchemy"
  // is about books, not any of the three skills it lists.
  [/book knowledge/, "book"],
  // Narrow: the Day of Fasting stops regeneration, which is a day
  // about not eating rather than a day about healing.
  [/healing|health restored/, "heart"],
  // The named skill beats the "4x at school" tacked on the end of it,
  // or every skill day would come out as a school day.
  [/tailor|manufactur|engineer/, "craft"],
  [/alchem|potion|\bmana\b/, "flask"],
  [/\bmagic\b/, "magic"],
  [/harvest/, "leaf"],
  // \b matters: without it "eat" is inside "creatures" and the Day of
  // Faster Respawns becomes a day about food. Food comes before books
  // because the Day of Fasting stops research as a side effect.
  [/\beat\b|\beating\b|\bfood\b|hunger|bones|mushroom|toadstool|fasting/,
   "food"],
  [/book|school|knowledge|read|scholar|scientist|research|print/, "book"],
  [/mixing|mix window|craft|ingredient|rare result|recycl|used items|break|destroyed/, "craft"],
  [/attack|defen[cs]e|combat|armour|armor|invasion|monster|animal|flee|fight|respawn|dies|drops|weapon|kill/, "fight"],
  [/cooldown|action point|twice as fast|faster|horses|beam|last longer/,
   "clock"],
];

function dayIcon(name, what, kind) {
  const text = `${name} ${what || ""}`.toLowerCase();
  for (const [re, id] of DAY_ICONS) {
    if (re.test(text)) return id;
  }
  if (kind === "bad") return "warn";
  return "days";
}

/* The league tables and the reference disagree on capitals - one says
   "Reconstruction day" and the other "Reconstruction Day" - so looking
   a day up by its exact name silently found nothing and drew the blank
   fallback icon. */
let DAY_BY_NAME = null;
function dayRefOf(name) {
  if (!DAY_BY_NAME) {
    DAY_BY_NAME = {};
    Object.entries(DATA.dayRef || {}).forEach(([k, v]) => {
      DAY_BY_NAME[k.toLowerCase()] = v;
    });
  }
  return DAY_BY_NAME[String(name || "").toLowerCase()] || {};
}

const dayMark = (name, v) => `<svg class="ic dayic k-${
  esc(v.kind || "unknown")}"><use href="#i-${
  dayIcon(name, v.what, v.kind)}"/></svg>`;

const guildTag = g => `<span class="gtag"${g.colour
  ? ` style="color:${esc(g.colour)};border-color:${esc(g.colour)}44"` : ""
  }>${esc(g.tag)}</span>`;

const guildBy = tag => (DATA.guilds || []).find(g =>
  g.tag.toLowerCase() === String(tag || "").toLowerCase());

// A roster is a list of names; the stats live with the players.
function guildMembers(g) {
  const want = new Map((g.members || []).map(n => [n.toLowerCase(), n]));
  const found = PLAYERS.filter(p => want.has(p.name.toLowerCase()));
  const seen = new Set(found.map(p => p.name.toLowerCase()));
  const missing = [...want.entries()].filter(([k]) => !seen.has(k))
                                     .map(([, n]) => n);
  return { found, missing };
}

function renderGuilds(view, count) {
  const gs = DATA.guilds || [];
  count.textContent = `${gs.length} guild${gs.length === 1 ? "" : "s"}`;
  if (!gs.length) {
    view.innerHTML = `<div class="empty">No guild is being followed yet.
      <br><span class="sm">Add one to <code>guild.txt</code>.</span></div>`;
    return;
  }
  view.innerHTML = `
    <div class="grouphint">Guild membership is not published anywhere we
      could find, so these rosters are kept by hand. To have a guild
      added, send its member list.</div>
    <div class="scroller"><table class="daylog"><thead><tr><th>Guild</th><th>Tag</th>
      <th class="stonecell">Members</th>
      <th class="stonecell">With stats</th></tr></thead>
    <tbody>${gs.map(g => {
      const { found } = guildMembers(g);
      const open = found.filter(p => !p.private).length;
      return `<tr>
        <td><a class="lnk glnk" href="#guilds/${encodeURIComponent(g.tag)}">${
          esc(g.name)}</a></td>
        <td>${guildTag(g)}</td>
        <td class="num">${fmt(g.members.length)}</td>
        <td class="num sm">${fmt(open)}</td></tr>`;
    }).join("")}</tbody></table></div>`;
}

function renderOneGuild(view, count, q) {
  const g = guildBy(focusGuild);
  if (!g) { count.textContent = ""; 
    view.innerHTML = `<div class="empty">No such guild.</div>`; return; }

  const { found, missing } = guildMembers(g);
  const open = found.filter(p => !p.private);
  const hidden = found.length - open.length;

  // Ranked by the chosen skill, or by overall when none is chosen.
  const key = gskill || "Overall";
  let rows = open
    .map(p => ({ p, lvl: statOf(p, key) }))
    .filter(x => x.lvl != null)
    .filter(x => !q || x.p.name.toLowerCase().includes(q))
    .sort((a, b) => b.lvl - a.lvl || a.p.name.localeCompare(b.p.name));

  count.textContent = `${esc(g.name)}, ${fmt(g.members.length)} members`;

  const picker = `<div class="pills">
    <button class="pill${gskill ? "" : " on"}" data-gskill="">Overall</button>
    ${SKILLS.filter(sk => sk !== "Overall").map(sk =>
      `<button class="pill${gskill === sk ? " on" : ""}"
        data-gskill="${esc(sk)}">${esc(sk)}</button>`).join("")}</div>`;

  // The guild's own total, which is the number a guild actually argues
  // about. Private members are not in it, so it is a floor.
  const total = open.reduce((a, p) => a + (statOf(p, key) || 0), 0);
  const best = rows[0];

  let rank = 0, last = null;
  view.innerHTML = `
    <div class="bothead">
      <button class="back">All guilds</button>
      <h2>${esc(g.name)}</h2>
      <span class="where">${guildTag(g).replace('class="gtag"',
        'class="gtag big"')}</span>
    </div>
    ${picker}
    <div class="grouphint">${fmt(open.length)} of ${fmt(g.members.length)}
      members have public stats${hidden ? `, ${fmt(hidden)} have privacy
      mode on` : ""}${missing.length ? `, ${fmt(missing.length)} have not
      been read yet` : ""}. Between them they hold
      <b>${fmt(total)}</b> ${esc(key.toLowerCase())}${best
        ? `, and ${playerLink(best.p.name)} leads on ${fmt(best.lvl)}` : ""}.
      Private members are left out, so that total is a floor.</div>
    ${rows.length ? `<div class="scroller"><table>
      <thead><tr><th class="num">#</th><th>Player</th>
        <th class="num">${esc(key)}</th>
        ${gskill ? `<th class="num hide-sm">Overall</th>` : ""}</tr></thead>
      <tbody>${rows.map(x => {
        if (x.lvl !== last) { rank = rows.indexOf(x) + 1; last = x.lvl; }
        return `<tr>
          <td class="num sm">${rank}</td>
          <td>${playerLink(x.p.name)}</td>
          <td class="num brass">${fmt(x.lvl)}</td>
          ${gskill ? `<td class="num sm hide-sm">${
            fmt(statOf(x.p, "Overall") || 0)}</td>` : ""}
        </tr>`; }).join("")}</tbody></table></div>`
      : `<div class="empty">Nobody in this guild has a public ${
          esc(key.toLowerCase())}.</div>`}
    ${missing.length ? `<div class="caveat">Not read yet: ${
      missing.slice(0, 12).map(esc).join(", ")}${
      missing.length > 12 ? ` and ${fmt(missing.length - 12)} more` : ""}.
      They are picked up on the next daily read.</div>` : ""}`;

  wirePlayerLinks();
  const back = view.querySelector(".back");
  if (back) back.onclick = () => go("guilds");
  view.querySelectorAll("[data-gskill]").forEach(b => b.onclick = () => {
    gskill = b.dataset.gskill; render();
  });
}

/* events --------------------------------------------------------------
   Mercator relays what the game broadcasts to everyone. Pears and jokers
   are found by players; invasions happen to places. The same column
   carries both, because that is how the broadcasts are written.       */

/* GIWS runs the scheduled invasions on a timer and they are the same
   caves every week. The ones players drop everything for are the ones
   a moderator starts by hand, and the only way to know one happened is
   that a moderator said so. So this is their broadcasts, grouped, with
   the time we last looked said plainly - nobody can see further back
   than the last read, and a stale number is worth more than none. */
function renderInvasions(view, count, q) {
  const all = (DATA.modInvasions || []).filter(s => !q
    || JSON.stringify([s.mods, s.maps, s.said.map(l => l.said)])
         .toLowerCase().includes(q));
  const t = DATA.eventTotals || {};
  /* Mercator publishes a live count of invaded monsters with the game
     clock, and that is the only number anywhere that answers "how many
     are left". It is read when the site is built, and the browser is
     not allowed to ask Mercator for a fresher one - the feed sends no
     allow-origin header - so what the page can honestly offer is the
     last reading and the minute it was taken. */
  const clock = DATA.clock || {};
  const read = (clock.at || "").slice(0, 16).replace("T", " ");
  count.textContent = `${fmt(t.modInvasions || 0)} run by a moderator`;
  if (!all.length) {
    view.innerHTML = eventPicker() + `<div class="empty">${
      (DATA.modInvasions || []).length ? "Nothing matches that."
      : "No moderator invasion has been broadcast yet."}</div>`;
    wireEventPicker(view);
    return;
  }
  const last = all[0];
  const minsSince = clock.at && last
    ? Math.round((new Date(clock.at) - new Date(last.to + "Z")) / 60000)
    : null;
  const fresh = minsSince != null && minsSince >= 0 && minsSince < 90;
  view.innerHTML = eventPicker() + `
    <div class="grouphint">${fmt(t.modInvasions || 0)} invasions a
      moderator started by hand, in their own words. The scheduled ones
      GIWS calls are on the other boards.</div>
    <div class="invstate${clock.monsters ? " up" : ""}">
      <svg class="moon"><use href="#i-moon"/></svg>
      <div>
        <div class="big">${clock.monsters == null ? "Not known"
          : clock.monsters ? `${fmt(clock.monsters)} still up`
          : "All quiet"}</div>
        <div class="says">${clock.monsters
          ? "invaded monsters were alive when we last looked"
          : clock.monsters === 0
          ? "nothing invaded was alive when we last looked"
          : "the game did not say"}, at ${esc(read || "?")} UTC</div>
        ${whereNow(clock)}
      </div>
    </div>
    <h2 class="group withicon"><svg class="ic"><use href="#i-fight"/></svg>
      <span>${fresh ? "Going on now, or just finished"
        : "The last one a moderator ran"}</span>
      <span class="count">${esc(last.from.replace("T", " "))}</span></h2>
    ${invFacts(last)}
    ${saidTable(last)}
    ${minsSince != null && minsSince >= 0
      ? `<div class="caveat">That was ${gapWords(minsSince)} before we
         last looked.</div>` : ""}
    ${all.length < 2 ? "" : `<h2 class="group">Before that</h2>
      ${all.slice(1, 40).map(s => `
        <div class="sess">${invFacts(s, true)}${saidTable(s)}</div>`)
        .join("")}`}`;
  wirePlayerLinks();
  wireEventPicker(view);
}

/* Where. A count on its own is a fact nobody can act on: "4,270 still
   up" sends no one anywhere. The game publishes the number and never
   the place, and the warning beside it belongs to the scheduled system
   - through Friday night it read "the invasion is over" while the
   count climbed past five thousand. So the place comes from whatever
   the moderator broadcast while the count has been up, and when none
   of them named a map the page says so. A guessed map is a ten-minute
   walk to an empty field. */
function whereNow(clock) {
  if (!clock.monsters) return "";
  const where = clock.where || [];
  const said = (clock.upSaid || []).slice(-1)[0];
  const mins = clock.upSince
    ? Math.round((Date.now() - Date.parse(clock.upSince)) / 60000) : null;
  // "at 5,427" beside a time reads as another clock, so the count is
  // said as a count.
  const run = mins != null && mins >= 0
    ? `first seen ${gapWords(mins)} ago${
        clock.upFirst && clock.upFirst !== clock.monsters
          ? `, ${fmt(clock.upFirst)} of them` : ""}` : "";
  return `<div class="where">${where.length
      ? `in ${where.map(mapLink).join(", ")}`
      : `<span class="muted">nobody broadcast where</span>`}</div>
    ${run ? `<div class="sm muted">${esc(run)}</div>` : ""}
    ${said ? `<div class="wheresaid">${playerLink(said.who || "")}
      at ${esc(said.at.slice(11))} \u2014 <span class="qq">${
      esc(said.said)}</span></div>` : ""}`;
}

// "40 minutes", "3 hours", "4 days" - a gap in words, because 5,452
// minutes is a number nobody converts in their head.
function gapWords(mins) {
  if (mins < 1) return "less than a minute";
  if (mins < 90) return `${fmt(mins)} minute${mins === 1 ? "" : "s"}`;
  const hours = Math.round(mins / 60);
  if (hours < 36) return `${hours} hour${hours === 1 ? "" : "s"}`;
  const days = Math.round(hours / 24);
  return `${days} day${days === 1 ? "" : "s"}`;
}

// Who ran it, where, and how many were still up: the three things
// worth knowing before reading a word of what was said.
function invFacts(s, withDate) {
  return `<div class="facts">
    ${withDate ? `<span class="fact"><svg class="ic"><use href="#i-clock"/>
      </svg>${esc(s.from.replace("T", " "))}</span>` : ""}
    ${s.mods.map(m => `<span class="fact"><svg class="ic">
      <use href="#i-events"/></svg>${playerLink(m)}</span>`).join("")}
    ${s.maps.map(m => `<span class="fact"><svg class="ic">
      <use href="#i-pin"/></svg>${mapLink(m)}</span>`).join("")}
    ${s.left ? `<span class="fact"><svg class="ic"><use href="#i-moon"/>
      </svg><b class="brass">${fmt(s.left.n)}</b> left${withDate ? ""
      : ` at ${esc(s.left.at.slice(11))}`}</span>` : ""}
  </div>`;
}

function saidTable(s) {
  return `<div class="scroller"><table class="daylog said"><tbody>${
    s.said.map(l => `<tr>
      <td class="sm nowrap">${esc(l.at.replace("T", " "))}</td>
      <td class="sm nowrap">${playerLink(l.who || "")}</td>
      <td class="sm what">${l.left != null
        ? `<b class="brass">${fmt(l.left)} left.</b> ` : ""}${esc(l.said)}</td>
      </tr>`).join("")}</tbody></table></div>`;
}

function renderEvents(view, count, q) {
  const t = DATA.eventTotals;
  const all = DATA.finders || [];

  // Five ways of being first at something. Each board is the same shape
  // - a name, a number, and when they started and last managed it - so
  // switching between them does not rearrange the page.
  const BOARDS = {
    found:  { label: "Most found", unit: "Found", who: "finders",
              sym: "find",
              hint: "Pears and jokers together.",
              rows: all, value: f => f.n,
              first: f => f.first, last: f => f.last },
    pears:  { label: "Most pears", unit: "Pears", who: "have found one",
              item: "Pear",
              hint: "Pears alone.",
              rows: all.filter(f => f.pears), value: f => f.pears,
              first: f => f.pearFirst, last: f => f.pearLast },
    jokers: { label: "Most jokers", unit: "Jokers", who: "have found one",
              sym: "joker",
              hint: "Jokers alone. Some players have found hundreds of "
                    + "these and never a single pear.",
              rows: all.filter(f => f.jokers), value: f => f.jokers,
              first: f => f.jokerFirst, last: f => f.jokerLast },
    gold:   { label: "Most generous", unit: "Gold given", who: "donors",
              sym: "coin",
              hint: "Gold given to keep the project running.",
              rows: DATA.donors || [], value: d => d.gold,
              first: d => d.first, last: d => d.last },
    said:   { label: "Most broadcasts", unit: "Broadcasts", who: "speakers",
              sym: "events",
              hint: "Whose name the game's own announcements come from. "
                    + "These are the game's Moderators: making the "
                    + "announcements is part of the job, so this is as "
                    + "close to a list of them as the broadcasts can give.",
              rows: DATA.speakers || [], value: m => m.n,
              first: m => m.first, last: m => m.last },
  };
  const board = BOARDS[eboard] || BOARDS.found;
  const ranked = [...board.rows].sort((a, b) => board.value(b) - board.value(a));
  const place = new Map(ranked.map((r, i) => [r.name, i + 1]));
  const hits = q ? ranked.filter(r => r.name.toLowerCase().includes(q)) : ranked;
  const shown = hits.slice(0, findersShown);

  count.textContent = t
    ? `${fmt(t.all)} broadcasts, ${fmt(ranked.length)} ${board.who}` : "";

  const k = (t && t.kinds) || {};
  const headline = !t ? "" : `
    <div class="grouphint">Everything the game has shouted at everyone
      since ${esc(t.since)}: ${fmt(k.pear || 0)} pears and ${
      fmt(k.joker || 0)} jokers found, ${fmt(k.invasion || 0)} invasion
      warnings, ${fmt(k.treasure || 0)} treasures and ${
      fmt(k.donation || 0)} donations worth ${fmt(t.donated)} gold.
      ${t.invasionsEnded ? `The game announced the end of ${
        fmt(t.invasionsEnded)} invasions, and ${fmt(t.invasions)} of those
        we can put on a map.` : ""}
      ${fmt(t.all - t.read)} broadcasts are worded in ways we cannot read
      yet and are left out of the counts.</div>`;

  const picker = eventPicker();

  const finders = !ranked.length ? "" : `
    ${picker}
    ${headline}
    <h2 class="group withicon">${board.item ? nameIcon(board.item)
      : board.sym ? `<svg class="ic"><use href="#i-${board.sym}"/></svg>`
      : ""}<span>${esc(board.label)}</span></h2>
    <div class="grouphint">${esc(board.hint)}</div>
    <div class="scroller"><table class="daylog sortable finders"><thead><tr><th>Player</th>
      <th class="stonecell">${esc(board.unit)}</th>
      ${eboard === "found" ? `<th class="stonecell">Pears</th>
        <th class="stonecell">Jokers</th>` : ""}
      ${eboard === "gold" ? `<th class="stonecell">Gifts</th>` : ""}
      <th>First</th><th>Last</th></tr></thead>
    <tbody>${shown.map(r => {
      const pos = place.get(r.name);
      return `<tr>
        <td class="nowrap"><span class="pos${pos <= 3 ? " medal" : ""}">${
          pos}</span>${playerLink(r.name)}</td>
        <td class="num brass">${fmt(board.value(r))}</td>
        ${eboard === "found" ? `<td class="num sm">${
            r.pears ? fmt(r.pears) : ""}</td>
          <td class="num sm">${r.jokers ? fmt(r.jokers) : ""}</td>` : ""}
        ${eboard === "gold" ? `<td class="num sm">${fmt(r.n)}</td>` : ""}
        <td class="sm">${esc(board.first(r))}</td>
        <td class="sm">${esc(board.last(r))}</td></tr>`; }).join("")}</tbody></table></div>
    ${hits.length > shown.length ? `<button class="more" id="morefinders">
      Show the other ${fmt(hits.length - shown.length)}</button>` : ""}
    ${hits.length ? "" : `<div class="caveat">Nobody by that name is on
      this board.</div>`}`;

  const inv = (DATA.invasions || []).slice(0, 12);
  const invMax = Math.max(...inv.map(i => i.n), 1);
  const places = (!inv.length || q) ? "" : `
    <h2 class="group">Where the invasions land</h2>
    <div class="grouphint">${t && t.invasions
      ? `How many invasions reached each place. An invasion is a run of
         waves that moves about — one inside the Gold Mine second
         cave, then one in the Gold Mine six minutes later — so it
         counts once for every place it touched, and the same invasion
         can appear on two rows. ${fmt(t.invasions)} invasions, out of
         the ${fmt(t.invasionsEnded)} the game announced the end of.`
      : "Invasions by place."}</div>
    <table class="ranks">${inv.map(i => `<tr>
      <td>${esc(i.place)}</td>
      <td class="barcell"><span class="meter"><i style="width:${
        Math.max(2, Math.round(100 * i.n / invMax))}%"></i></span></td>
      <td class="num">${fmt(i.n)}</td>
      <td class="num sm muted">${i.warnings
        ? fmt(i.warnings) + " warnings" : ""}</td></tr>`).join("")}</table>`;

  const log = (DATA.eventLog || []).filter(e =>
    !q || (e.message || "").toLowerCase().includes(q));
  const recent = !log.length ? "" : `
    <h2 class="group">Lately</h2>
    <div class="scroller"><table class="daylog"><tbody>${log.slice(0, 30).map(e => `<tr>
      <td class="sm nowrap">${esc(e.at)}</td>
      <td class="sm"><span class="evkind">${evIcon(e.what)}${
        esc(e.what)}</span></td>
      <td class="sm">${esc(e.message)}</td></tr>`).join("")}</tbody></table></div>`;

  view.innerHTML = finders + places + recent
    + (finders || recent ? "" : `<div class="empty">Nothing matches that.</div>`);
  wirePlayerLinks();
  const more = document.getElementById("morefinders");
  if (more) more.onclick = () => { findersShown += 200; render(); };
  wireEventPicker(view);
}

/* The boards and the invasions share one row of pills, so that both
   halves of this tab are reachable from either. */
function eventPicker() {
  const labels = { found: "Most found", pears: "Most pears",
                   jokers: "Most jokers", gold: "Most generous",
                   said: "Most broadcasts" };
  return `<div class="pills">${Object.entries(labels).map(
    ([key, label]) => `<button class="pill${eboard === key ? " on" : ""}"
      data-board="${key}">${esc(label)}</button>`).join("")
    }<button class="pill${eboard === "_inv" ? " on" : ""}"
      data-board="_inv">Invasions</button></div>`;
}

function wireEventPicker(view) {
  view.querySelectorAll("[data-board]").forEach(b => b.onclick = () => {
    eboard = b.dataset.board; findersShown = 25;
    // Written into the address so the board can be linked to and comes
    // back on a reload, without going through the router.
    history.replaceState(null, "", eboard === "_inv"
      ? "#events/invasions" : eboard === "found" ? "#events"
      : `#events/${eboard}`);
    render();
  });
}

/* quests --------------------------------------------------------------
   Parsed out of the community quest guide by el_quests.py. The guide is
   a player's work, so the write-ups are shown as written.              */

const questBy = name => (DATA.quests || []).find(x =>
  x.name.toLowerCase() === String(name || "").toLowerCase());

const questLink = name =>
  `<a class="lnk qlnk" href="#quests/${encodeURIComponent(name)}">${
    esc(name)}</a>`;

// What a quest pays, in one line: "75,000 Attack · 75,000 Defense".
function questPay(qu) {
  const paid = (qu.reward || []).filter(r => r.amount);
  // The guide's own cross-reference does not say reliably which skill a
  // daily pays, so a daily says only that it varies.
  if (!paid.length) {
    return qu.varies ? `<span class="muted">varies with your level</span>` : "";
  }
  return paid.slice(0, 3).map(r => `${esc(r.amount)} ${esc(r.what)}`)
    .join(" \u00b7 ") + (paid.length > 3 ? " \u2026" : "");
}

function questMatches(qu, q) {
  if (!q) return true;
  const hay = [qu.name, qu.npc, qu.where, qu.section,
               (qu.items || []).join(" "),
               (qu.reward || []).map(r => r.what).join(" "),
               (qu.requirements || []).join(" ")].join(" ").toLowerCase();
  return hay.includes(q);
}

function renderQuests(view, count, q) {
  const all = DATA.quests || [];
  const secs = DATA.questSections || [];
  let list = all.filter(qu => questMatches(qu, q));
  if (qsection) list = list.filter(qu => qu.section === qsection);

  count.textContent = `${fmt(list.length)} quest${list.length === 1 ? "" : "s"}`
    + (qsection ? ` in ${qsection.toLowerCase()}` : "");

  const picker = `<div class="pills">
    <button class="pill${qsection ? "" : " on"}" data-qsec="">Everything</button>
    ${secs.map(sec => `<button class="pill${qsection === sec ? " on" : ""}"
      data-qsec="${esc(sec)}">${esc(sec.replace(/ Quests$/, ""))}</button>`)
      .join("")}</div>`;

  const rows = list.map(qu => `<tr>
    <td>${questLink(qu.name)}${qu.status
      ? ` <span class="unsure">${esc(qu.status)}</span>` : ""}
      <div class="seen">${esc(qu.section.replace(/ Quests$/, ""))}</div></td>
    <td class="sm">${qu.npc
      ? `<div class="nm">${qu.npcImg
          ? `<img class="face" src="${m.npcBase}${qu.npcImg}"
               loading="lazy" alt="">` : `<span class="noimg"></span>`
        }<span>${esc(qu.npc)}${qu.where
          ? `<div class="seen">${esc(qu.where)}${
            qu.at ? ` [${qu.at[0]},${qu.at[1]}]` : ""}</div>` : ""}</span></div>`
      : ""}</td>
    <td class="sm brass">${questPay(qu)}</td>
    <td class="num sm">${qu.steps && qu.steps.length
      ? `${qu.steps.length} step${qu.steps.length === 1 ? "" : "s"}` : ""}</td>
  </tr>`).join("");

  view.innerHTML = picker + (list.length ? `
    <div class="scroller"><table class="daylog quests"><thead><tr><th>Quest</th><th>Starts with</th>
      <th>Pays</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`
    : `<div class="empty">No quest matches that.</div>`);

  view.querySelectorAll("[data-qsec]").forEach(b => b.onclick = () => {
    qsection = b.dataset.qsec; render();
  });
}

/* A daily never asks the same thing twice running, so the guide says
   only that it wants "a number of furs, skins and other creature
   parts". The whole list is known and el_dailies.py fetches it. What
   nobody else can tell you is the part this site holds: what those
   furs would have fetched at a bot, which is what the experience is
   really costing. */
function asksTable(qu) {
  const asks = qu.asks || [];
  if (!asks.length) return "";
  const has = key => asks.some(r => r[key] != null && r[key] !== "");
  const kill = /combat/i.test(qu.name);
  /* Haidir's table carries two places: where the person who wants the
     job is, and where the creatures are. They are not the same place
     and putting both under "Where" was useless. */
  const place = r => r.spawns || (r.npc ? "" : r.where) || "";
  const show = { npc: has("npc"), gc: has("gc"), cost: has("cost"),
                 needs: has("needs"),
                 place: asks.some(r => place(r)) };
  const head = [
    "What", show.npc ? "For" : "",
    show.place ? (kill ? "Where they are" : "Where") : "",
    `Experience${qu.asksSkill ? ` (${esc(qu.asksSkill)})` : ""}`,
    show.gc ? "Gold" : "", show.cost ? "Worth at bots" : "",
    show.needs ? "Needs" : "",
  ];
  const xpOf = r => {
    const per = r.xpPer ? `${fmt(r.xpPer)} a level` : "";
    const base = r.xpBase ? fmt(r.xpBase) : "";
    if (base && per) return `${base} <span class="sm muted">+ ${per}</span>`;
    return per ? `<span class="sm">${per}</span>` : base || "\u2013";
  };
  return `<table class="asks"><thead><tr>${head.filter(Boolean)
    .map((h, i) => `<th${i ? ` class="num"` : ""}>${h}</th>`).join("")
    }</tr></thead><tbody>${asks.map(r => `<tr>
    <td><div class="nm">${r.item ? nameIcon(r.item) : ""}${r.n
      ? `<span class="many">${esc(String(r.n))}\u00d7</span>` : ""}
      ${kill ? `<a class="lnk blnk" href="#fight/${
          encodeURIComponent(r.what)}">${esc(r.what)}</a>`
        : r.item ? itemLink(r.item) : esc(r.what)}</div></td>
    ${show.npc ? `<td class="num sm">${esc(r.npc || "")}${r.npc && r.where
      ? `<div class="sm muted">${esc(r.where)}</div>` : ""}</td>` : ""}
    ${show.place ? `<td class="num sm">${esc(place(r))}</td>` : ""}
    <td class="num">${xpOf(r)}</td>
    ${show.gc ? `<td class="num brass">${r.gc ? fmt(r.gc) : "\u2013"}</td>`
      : ""}
    ${show.cost ? `<td class="num ${r.cost ? "" : "sm muted"}">${r.cost
      ? fmt(r.cost) : "no bot buys it"}</td>` : ""}
    ${show.needs ? `<td class="num sm">${esc(r.needs || "")}</td>` : ""}
  </tr>`).join("")}</tbody></table>
  <div class="caveat">The list is from the quest pages at
    holy-eternalland.de${qu.asksFrom ? "" : ""}. ${show.cost
    ? `"Worth at bots" is what the items would fetch today if you sold
       them instead, so the difference between that and the gold is
       what the experience is costing you.`
    : `The experience is multiplied by your own level in the skill.`}
    What you are asked for changes from day to day.</div>`;
}

function renderOneQuest(view, count) {
  const qu = questBy(focusQuest);
  count.textContent = "";
  if (!qu) { view.innerHTML = `<div class="empty">No such quest.</div>`; return; }

  // The guide lays its tables out with spaces. Folding those into prose
  // would destroy them, so anything that looks like a table is left
  // exactly as the guide set it.
  const lines = qu.noteLines || [];
  const tabular = lines.filter(l => /\S {2,}\S/.test(l)).length >= 3;
  const notes = !lines.length ? "" : (tabular
    ? `<pre class="guide">${esc(lines.join("\n"))}</pre>`
    : (qu.notes || []).map(p => `<p>${esc(p)}</p>`).join(""));

  const block = (title, html) => html
    ? `<div class="qblock"><h3>${title}</h3>${html}</div>` : "";

  // A daily has no reward list and nothing to bring, so the side column
  // would be an empty third of the page. Then the steps get the width.
  const twoCol = (qu.reward || []).length || (qu.items || []).length
                 || (qu.requirements || []).length;

  const steps = (qu.steps || []).map(st => `<li>${esc(st.text)}${
    st.sub && st.sub.length ? `<ol class="sub">${st.sub.map(sb =>
      `<li>${esc(sb.text)}</li>`).join("")}</ol>` : ""}</li>`).join("");

  // What each rank of worship wants. The guide does not say, so this
  // comes from the wiki, and the storage-or-inventory column is the
  // part people actually get wrong.
  const ranks = qu.ranks || [];
  const cols = qu.rankColumns || (ranks.length ? Object.keys(ranks[0]) : []);
  const rankTable = !ranks.length ? "" : `<table class="ranktable">
    <thead><tr>${cols.map(c => `<th${/experience|rank$/i.test(c)
      ? ` class="num"` : ""}>${esc(c)}</th>`).join("")}</tr></thead>
    <tbody>${ranks.map(r => `<tr>${cols.map(c => {
      const v = r[c] || "";
      const where = /where/i.test(c) && v && !/nowhere/i.test(v);
      // The gods that are not in the game yet have no items listed, and
      // a blank cell reads like an oversight rather than the truth.
      if (!v && /where|item/i.test(c)) {
        return `<td class="sm muted">not known yet</td>`;
      }
      return `<td${/experience|^rank$/i.test(c) ? ` class="num"` : ""}>${
        where ? `<span class="put ${esc(v.toLowerCase())}">${esc(v)}</span>`
              : esc(v)}</td>`;
    }).join("")}</tr>`).join("")}</tbody></table>
    <div class="caveat">Rank table from the Eternal Lands wiki. Check the
      column that says where the items go: handing them over from the
      wrong place is the usual mistake.</div>`;

  const right = block("What it can ask for", asksTable(qu))
              + block("Ranks of worship", rankTable)
              + block("Steps", steps ? `<ol class="steps">${steps}</ol>` : "")
              + block("Notes", notes);

  view.innerHTML = `
    <div class="bothead">
      <button class="back">All quests</button>
      <h2>${esc(qu.name)}</h2>
      <span class="where">${esc(qu.section)}${qu.status
        ? ` \u00b7 ${esc(qu.status)}` : ""}</span>
    </div>
    ${qu.npc ? `<div class="qhead">${qu.npcImg
      ? `<img src="${m.npcBase}${qu.npcImg}" alt=""
           title="${esc(qu.npcName || qu.npc)}">` : ""}
      <div class="qnpc">Start with <b>${esc(qu.npc)}</b>${
      qu.where ? ` at ${esc(qu.where)}` : ""}${
      qu.at ? ` <span class="coord">[${qu.at[0]},${qu.at[1]}]</span>` : ""}
      </div></div>` : ""}
    ${(qu.intro || []).map(p => `<p class="qintro">${esc(p)}</p>`).join("")}
    ${twoCol ? `<div class="cols">
      <div>
        ${block("Pays", (qu.reward || []).length
          ? `<table>${qu.reward.map(r => `<tr><td>${esc(r.what)}</td>
             <td class="num brass">${r.amount ? esc(r.amount) : ""}</td></tr>`)
             .join("")}</table>` : "")}
        ${block("You will need", (qu.items || []).length
          ? `<ul class="plain">${qu.items.map(i => `<li>${esc(i)}</li>`)
             .join("")}</ul>` : "")}
        ${block("First", (qu.requirements || []).length
          ? `<ul class="plain">${qu.requirements.map(i => `<li>${esc(i)}</li>`)
             .join("")}</ul>` : "")}
      </div>
      <div style="flex: 2 1 480px">${right}</div>
    </div>` : right}
    <div class="caveat">Written up by the Eternal Lands community in the
      quest guide, and shown here as written.</div>`;

  const back = view.querySelector(".back");
  if (back) back.onclick = () => go("quests");
}

function renderDays(view, count, q) {
  const ref = DATA.dayRef || {};
  const log = DATA.days || [];
  const match = (name, what) => !q
    || name.toLowerCase().includes(q)
    || (what || "").toLowerCase().includes(q);

  const groups = [["good", "Days worth being online for"],
                  ["bad", "Days to sit out"],
                  ["mixed", "Depends what you are doing"],
                  ["ordinary", "Nothing doing"]];
  const seenCount = {};
  for (const d of log) seenCount[d.special] = (seenCount[d.special] || 0) + 1;

  const reference = groups.map(([kind, title]) => {
    const rows = Object.entries(ref)
      .filter(([name, v]) => v.kind === kind && match(name, v.what));
    if (!rows.length) return "";
    // Every bad day is cleared by the same stone, so that price is said
    // once above the table rather than nine times down a column.
    const removal = rows.map(([, v]) => v.removalPrice).find(Boolean);
    const note = kind === "bad" && removal
      ? `<div class="grouphint">Any of these can be cut short with a
         <b>Bad Day Removal</b> \u2014 ${fmt(removal.price)} at ${
         botLink(removal.bot)}.</div>` : "";
    const summonable = kind !== "bad";
    return `<h2 class="group">${title}</h2>${note}
      <div class="scroller"><table class="daylog"><thead><tr><th>Day</th><th>What it does</th>
        ${summonable ? `<th class="stonecell">Stone to start it</th>` : ""}
      </tr></thead>
      <tbody>${rows.map(([name, v]) => `<tr>
        <td><div class="nm">${dayMark(name, v)}<span>${esc(name)}
          ${seenLine(v)}</span></div></td>
        <td class="sm">${esc(v.what || "")}</td>
        ${summonable ? `<td class="stonecell">${stoneLine(v)}</td>` : ""}
      </tr>`).join("")}</tbody></table></div>`;
  }).join("");

  // Fifteen years of records, read three ways: which days come round
  // most, which ones players reach into their pockets for, and whether
  // the game has been getting busier or quieter.
  const R = DATA.dayRanks;
  const bar = (v, max) => `<span class="meter"><i style="width:${
    Math.max(2, Math.round(100 * v / (max || 1)))}%"></i></span>`;
  const rankPanel = (title, hint, rows, key) => {
    const max = Math.max(...rows.map(r => r[key]));
    return `<div><h3>${title}</h3>
      <div class="panelhint">${hint}</div>
      <table class="ranks">${rows.map(r => {
        const v = dayRefOf(r.name);
        return `<tr>
        <td><div class="nm">${dayMark(r.name, v)}<span>${
          esc(r.name)}</span></div></td>
        <td class="barcell">${bar(r[key], max)}</td>
        <td class="num">${fmt(r[key])}</td>
      </tr>`;}).join("")}</table></div>`;
  };
  // The number of days a year barely moves - the game sends roughly the
  // same number every year. What moves is how many players paid for, so
  // that is what the chart shows.
  const years = (R && R.years || []).slice(-10);
  const yearMax = Math.max(...years.map(y => y.paid), 1);
  const statsPanel = (!R || q) ? "" : `
    <h2 class="group">Fifteen years of days</h2>
    <div class="cols">
      ${rankPanel("Comes round most", "Times recorded since 2011",
                  R.common, "n")}
      ${rankPanel("Players pay for most", "Times someone put the stone down",
                  R.paid, "paid")}
    </div>
    ${years.length > 2 ? `<div class="years">
      <h3>Days players paid for, by year</h3>
      <div class="panelhint">The game sends roughly ${
        fmt(Math.round(years.reduce((a, y) => a + y.n, 0) / years.length))
        } days a year whatever happens, so this is the part that moves.</div>
      <div class="yearbars">${years.map(y => {
        const partial = Number(y.y) === new Date().getFullYear();
        return `<div class="yb${partial ? " partial" : ""}" title="${
          esc(y.y)}: ${fmt(y.paid)} of ${fmt(y.n)} paid for${
          partial ? ", year not finished" : ""}">
          <b>${fmt(y.paid)}</b>
          <div class="ybstack" style="height:${
            Math.round(100 * y.paid / yearMax)}%"></div>
          <span>${esc(y.y)}${partial ? "*" : ""}</span>
        </div>`; }).join("")}</div>
      ${years.some(y => Number(y.y) === new Date().getFullYear())
        ? `<div class="panelhint" style="margin-top:8px">* this year is
           not over yet.</div>` : ""}</div>` : ""}`;

  const mlog = (DATA.dayLog || []).filter(d => match(d.name, ""));
  const logTable = mlog.length ? `
    <h2 class="group">What has actually been running</h2>
    <div class="scroller"><table class="daylog"><thead><tr><th>When</th><th>Day</th>
      <th>Game date</th><th>Started by</th></tr></thead>
    <tbody>${mlog.map(d => `<tr>
        <td class="sm">${esc(d.at)}</td>
        <td><span class="daydot k-${esc(kindOf(d.name))}"></span>${
          esc(d.name)}</td>
        <td class="sm">${esc(d.when || "")}${
          d.clock ? ` <span class="muted">${esc(d.clock)}</span>` : ""}</td>
        <td class="sm">${d.by
          ? `<span class="brass">${esc(d.by)}</span>`
          : `came round on its own`}</td>
      </tr>`).join("")}</tbody></table></div>` : "";

  // Everyone who has ever paid for a day, ranked. Positions are worked
  // out from the whole list so a search does not renumber it.
  const all = DATA.summoners || [];
  const place = new Map(all.map((p, i) => [p.name, i + 1]));
  const hits = q ? all.filter(p =>
    p.name.toLowerCase().includes(q)
    || (p.fav || "").toLowerCase().includes(q)) : all;
  const shown = hits.slice(0, summonersShown);
  const t = DATA.dayTotals;

  const summonerTable = !all.length ? "" : `
    <h2 class="group">Who starts the days</h2>
    ${t ? `<div class="grouphint">Of ${fmt(t.all)} days since ${esc(t.since)},
      <b>${fmt(t.paid)}</b> were started by a player putting a stone down
      rather than the game coming round to them. ${fmt(t.players)} people
      have done it${t.centurions === 1
        ? `, and one has passed a hundred` : ""}.</div>` : ""}
    <div class="scroller"><table class="daylog sortable"><thead><tr>
      <th>Player</th>
      <th class="stonecell" data-sort="n">Days started</th>
      <th>Reaches for</th>
      <th>First</th><th>Last</th></tr></thead>
    <tbody>${shown.map(p => {
      const pos = place.get(p.name);
      return `<tr>
      <td><span class="pos${pos <= 3 ? " medal" : ""}">${pos}</span>${
        playerLink(p.name)}</td>
      <td class="num brass">${fmt(p.n)}</td>
      <td class="sm">${p.fav ? `${esc(p.fav)} <span class="muted">\u00d7${
        fmt(p.favN)}</span>` : ""}</td>
      <td class="sm">${esc(p.first || "")}</td>
      <td class="sm">${esc(p.last || "")}</td>
    </tr>`; }).join("")}</tbody></table></div>
    ${hits.length > shown.length ? `<button class="more" id="moresummoners">
      Show the other ${fmt(hits.length - shown.length)}</button>` : ""}
    ${hits.length ? "" : `<div class="caveat">Nobody by that name has
      started a day.</div>`}`;

  const buyable = Object.values(ref).filter(v => v.stonePrice).length;
  count.textContent = `${Object.keys(ref).length} special days, `
    + `${buyable} you can summon yourself`;
  view.innerHTML = todayBanner() + statsPanel + logTable + reference
    + summonerTable
    + (reference || logTable || summonerTable ? ""
       : `<div class="empty">Nothing matches that.</div>`);
  wireBotLinks(); wirePlayerLinks(); startClock();
  const more = document.getElementById("moresummoners");
  if (more) more.onclick = () => { summonersShown += 200; render(); };
}

function renderPlayers(view, count, q) {
  if (!PLAYERS.length) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">No player data yet.<br>
      <span class="sm">Run <code>python el_players.py seed</code> then
      <code>scrape</code>, and rebuild.</span></div>`;
    return;
  }
  if (focusPlayer) return renderOnePlayer(view, count);
  if (pview === "pk") return renderPk(view, count, q);
  if (pview === "movers") return renderMovers(view, count, q);
  if (pview === "ach") return renderAchievements(view, count, q);
  if (!pskill) return renderAllSkills(view, count, q);

  const rows = PUBLIC
    .filter(p => !q || p.name.toLowerCase().includes(q))
    .map(p => ({ p, lvl: statOf(p, pskill) }))
    .filter(x => x.lvl != null)
    .sort((a, b) => b.lvl - a.lvl || a.p.name.localeCompare(b.p.name));
  if (!rows.length) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">Nothing matches that.</div>`;
    return;
  }
  count.textContent = `${rows.length} players ranked by ${pskill}`;
  const note = COMPOSITES[pskill]
    ? `<div class="caveat" style="margin-bottom:4px">${pskill}:
       ${COMPOSITES[pskill].note}.</div>` : "";
  let rank = 0, last = null;
  view.innerHTML = note + caveat + `<div class="scroller"><table>
    <thead><tr><th class="num">#</th><th>Player</th>
    <th class="num">${esc(pskill)}</th><th class="num hide-sm">Overall</th>
    <th class="hide-sm">Best at</th></tr></thead><tbody>
    ${rows.map(({ p, lvl }, i) => {
      if (lvl !== last) { rank = i + 1; last = lvl; }
      const best = Object.entries(p.stats)
        .filter(([s, v]) => v.k === "skill" && s !== "Overall")
        .sort((a, b) => b[1].v - a[1].v)[0];
      return `<tr>
        <td class="num rank">${rank}</td>
        <td>${playerLink(p.name)}</td>
        <td class="num brass">${lvl}</td>
        <td class="num sm hide-sm">${p.overall ?? "\u2013"}</td>
        <td class="sm hide-sm">${best ? esc(best[0]) + " " + best[1].v : ""}</td>
      </tr>`;
    }).join("")}</tbody></table></div>`;
  wirePlayerLinks();
}

function renderAllSkills(view, count, q) {
  // Every skill at once, the way the official rankings page does it, but
  // with the levels it leaves out. Pick a skill above for the full table.
  const per = 10;
  const build = skill => {
    const rows = PUBLIC
      .filter(p => !q || p.name.toLowerCase().includes(q))
      .map(p => ({ p, v: statOf(p, skill) }))
      .filter(x => x.v != null)
      .sort((a, b) => b.v - a.v || a.p.name.localeCompare(b.p.name))
      .slice(0, per);
    if (!rows.length) return "";
    let rank = 0, last = null;
    return `<div class="skillcol"><h3>${esc(skill)}</h3><table>
      ${rows.map(({ p, v: lvl }, i) => {
        if (lvl !== last) { rank = i + 1; last = lvl; }
        return `<tr><td class="num rank">${rank}</td>
          <td>${playerLink(p.name)}</td>
          <td class="num brass">${lvl}</td></tr>`;
      }).join("")}</table>
      <button class="more" data-skill="${esc(skill)}">Full table</button>
      </div>`;
  };

  const section = (title, names) => {
    const inner = names.map(build).filter(Boolean).join("");
    return inner ? `<h2 class="group">${title}</h2>
      <div class="skillgrid">${inner}</div>` : "";
  };
  const cols = section("Combined", COMPOSITE_NAMES)
             + section("Skill by skill", SKILLS);

  if (!cols) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">Nothing matches that.</div>`;
    return;
  }
  count.textContent = `top ${per} in each of ${SKILLS.length} skills `
    + `and ${COMPOSITE_NAMES.length} combined rankings`;
  view.innerHTML = caveat + cols;
  view.querySelectorAll("button.more").forEach(b => b.onclick = () => {
    pskill = b.dataset.skill;
    document.getElementById("skillpick").value = pskill;
    window.scrollTo({ top: 0 });
    render();
  });
  wirePlayerLinks();
}

function renderPk(view, count, q) {
  const rows = PUBLIC.filter(p => p.pk && p.pk.f > 0)
    .filter(p => !q || p.name.toLowerCase().includes(q))
    .sort((a, b) => b.pk.score - a.pk.score);
  if (!rows.length) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">No PK data yet.</div>`;
    return;
  }
  const anyMovement = rows.some(p => p.pk.wasF != null);
  count.textContent = `${rows.length} players with PK history`;
  view.innerHTML = caveat + `<div class="scroller"><table>
    <thead><tr><th class="num">#</th><th>Player</th><th class="num">Score</th>
    <th class="num">Fights</th><th class="num hide-sm">Won</th>
    <th class="num hide-sm">Lost</th><th class="num">Win rate</th>
    <th class="num">This week</th></tr></thead><tbody>
    ${rows.map((p, i) => {
      const k = p.pk, rate = k.f ? k.w / k.f * 100 : 0;
      const df = k.wasF != null ? k.f - k.wasF : null;
      const dw = k.wasW != null ? k.w - k.wasW : null;
      return `<tr>
        <td class="num rank">${i + 1}</td>
        <td>${playerLink(p.name)}</td>
        <td class="num brass">${dec(k.score, 2)}</td>
        <td class="num">${k.f.toLocaleString("en-GB")}</td>
        <td class="num sm hide-sm">${k.w.toLocaleString("en-GB")}</td>
        <td class="num sm hide-sm">${k.l.toLocaleString("en-GB")}</td>
        <td class="num ${rate >= 80 ? "patina" : rate < 50 ? "t-sea" : ""}">${
          isFinite(rate) ? rate.toFixed(0) + "%" : "\u2013"}</td>
        <td class="num ${df ? "patina" : "sm"}">${
          df == null ? "\u2013" : df === 0 ? "\u2013"
          : `+${df} fight${df === 1 ? "" : "s"}${dw ? `, ${dw} won` : ""}`}</td>
      </tr>`;
    }).join("")}</tbody></table></div>`
    + (anyMovement ? "" : `<div class="caveat" style="margin-top:14px">
       Weekly movement appears once there are readings from two different
       days.</div>`);
  wirePlayerLinks();
}

function renderMovers(view, count, q) {
  const rows = (DATA.movers || [])
    .filter(m => !q || m.name.toLowerCase().includes(q)
                    || m.stat.toLowerCase().includes(q));
  if (!rows.length) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">No level-ups recorded yet.<br>
      <span class="sm">The first appear once players have been read on two
      different days.</span></div>`;
    return;
  }
  count.textContent = `${rows.length} level-ups`;
  view.innerHTML = caveat + `<div class="scroller"><table>
    <thead><tr><th>When</th><th>Player</th><th>Skill</th>
    <th class="num">Level</th><th class="num hide-sm">Gained</th>
    </tr></thead><tbody>
    ${rows.map(m => `<tr>
      <td class="sm">${esc(m.at)}</td>
      <td>${playerLink(m.name)}</td>
      <td>${esc(m.stat)}</td>
      <td class="num brass">${m.now}</td>
      <td class="num sm hide-sm">${m.was != null
        ? "+" + (m.now - m.was) : "\u2013"}</td></tr>`).join("")}
    </tbody></table></div>`;
  wirePlayerLinks();
}

// Most of the people on the day leaderboard are not among the players we
// follow for stats, so a name there still has to lead somewhere useful.
const summonerFor = name => (DATA.summoners || []).find(x =>
  x.name.toLowerCase() === String(name || "").toLowerCase());

function daysPanel(name) {
  const sm = summonerFor(name);
  const place = (DATA.summoners || []).findIndex(x => x === sm) + 1;
  if (!sm) return "";
  return `<div><h3>Special days</h3><table>
    <tr><td>Days started</td><td class="num brass">${fmt(sm.n)}</td>
      <td class="num sm">#${place}</td></tr>
    ${sm.fav ? `<tr><td>Reaches for</td><td class="sm" colspan="2">${
      esc(sm.fav)} <span class="muted">\u00d7${fmt(sm.favN)}</span></td></tr>`
      : ""}
    <tr><td>First</td><td class="sm" colspan="2">${esc(sm.first)}</td></tr>
    <tr><td>Last</td><td class="sm" colspan="2">${esc(sm.last)}</td></tr>
    </table></div>`;
}

/* who is in the game ---------------------------------------------------
   Read once an hour from the official list. That makes the figure a
   recent reading rather than a live one, which the page says plainly
   rather than implying otherwise.                                     */

function renderOnline(view, count, q) {
  const o = DATA.online;
  if (!o) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">Nobody has been read yet.</div>`;
    return;
  }
  const when = new Date(o.at);
  const mins = Math.max(0, Math.round((Date.now() - when) / 60000));
  const ago = mins < 90 ? `${mins} minutes ago`
                        : when.toLocaleString("en-GB");
  const players = (o.players || []).filter(n =>
    !q || n.toLowerCase().includes(q));
  const bots = (o.botList || []).filter(b =>
    !q || b.name.toLowerCase().includes(q)
       || (b.where || "").toLowerCase().includes(q));

  count.textContent = `${fmt(o.n)} players and ${fmt(o.bots)} bots, `
    + `read ${ago}`;

  // A bot that is up is a bot you can trade with, so its name goes
  // straight to what it is buying and selling.
  // A hundred and twenty-six bots each repeating its own map is a lot
  // of saying the same dozen words. Grouped under the map instead, the
  // list is shorter and answers the question people actually have,
  // which is who is standing where.
  // Grouped by map, then those maps gathered under their continent, so
  // the two lands read as two lands instead of thirteen scattered
  // places sorted by size. The map label sits beside its names rather
  // than above them, which saves a line for every one of them - and
  // most maps have only a handful of bots on.
  const LANDS = [["Seridia", "C1"], ["Irilion", "C2"],
                 [null, ""], ["idle", ""]];
  const byMap = new Map();
  bots.forEach(b => {
    const land = !b.trades ? "idle" : (b.land || null);
    const key = !b.trades ? "idle"
      : (b.map || "Somewhere else");
    if (!byMap.has(key)) byMap.set(key, { land, rows: [] });
    byMap.get(key).rows.push(b);
  });
  const section = (land, label) => {
    // In the order you would walk them, not by how many bots happen to
    // be standing on each - that put White Stone above Naralik one hour
    // and below it the next. A map not on the list goes to the end.
    const maps = [...byMap.entries()]
      .filter(([, v]) => v.land === land)
      .sort((a, b) => {
        const ia = (m.mapOrder || []).indexOf(a[0].toLowerCase());
        const ib = (m.mapOrder || []).indexOf(b[0].toLowerCase());
        return (ia < 0 ? 9e9 : ia) - (ib < 0 ? 9e9 : ib)
               || a[0].localeCompare(b[0]);
      });
    if (!maps.length) return "";
    const total = maps.reduce((n, [, v]) => n + v.rows.length, 0);
    return `<div class="land">
      <h3>${land === "idle" ? "Not trading" : esc(land || "Somewhere else")}
        ${label ? `<em>${label}</em>` : ""}
        <span class="count">${fmt(total)}</span></h3>
      ${maps.map(([name, v]) => `<div class="maprow">
        <h4>${land === "idle" ? "" : esc(name)}${land === "idle" ? ""
          : ` <span>${v.rows.length}</span>`}</h4>
        <div class="names">${v.rows.map(b => b.trades
          ? `<a href="#bots/${encodeURIComponent(b.name)}"
               title="${esc(b.where || "")}">${esc(b.name)}</a>`
          : `<span title="not a trading bot">${esc(b.name)}</span>`
          ).join("")}</div></div>`).join("")}</div>`;
  };

  const botGrid = !bots.length ? "" : `
    <h2 class="group">Bots up now <span class="count">${
      fmt(bots.length)}</span></h2>
    <div class="grouphint">${fmt(o.trading)} of the ${fmt(o.bots)} bots in
      the game are trading ones we have prices for, by the land and the
      map they are standing on. The rest are running for some other
      reason.</div>
    ${LANDS.map(([land, label]) => section(land, label)).join("")}`;

  const playerGrid = !players.length ? "" : `
    <h2 class="group">Players in the game <span class="count">${
      fmt(players.length)}</span></h2>
    <div class="grouphint">Everyone the game lists as online right now,
      bots aside. A name links to what we know of them.</div>
    <div class="names big">${players.map(n =>
      `<a href="#players/${encodeURIComponent(n)}">${esc(n)}</a>`
      ).join("")}</div>`;

  const hours = (o.byHour || []).filter(h => h.n);
  const peak = Math.max(...hours.map(h => h.peak), 1);
  const chart = hours.length < 6 ? `
    <h2 class="group">When the game is busy</h2>
    <div class="caveat">This needs a day of readings before it means
      anything. ${fmt(o.readings)} reading${o.readings === 1 ? "" : "s"}
      so far, and it fills in on its own.</div>`
    : `<h2 class="group">When the game is busy</h2>
      <div class="grouphint">Players online by hour, UTC, averaged over
        ${fmt(o.readings)} readings.</div>
      <div class="yearbars">${hours.map(h => `
        <div class="yb" title="${h.h}:00 UTC \u2014 ${fmt(h.avg)} on average, ${
          fmt(h.peak)} at best, from ${fmt(h.n)} readings">
          <b>${fmt(h.avg)}</b>
          <div class="ybstack" style="height:${
            Math.round(100 * h.avg / peak)}%"></div>
          <span>${String(h.h).padStart(2, "0")}</span>
        </div>`).join("")}</div>`;

  const regs = (o.regulars || []).filter(r =>
    !q || r.name.toLowerCase().includes(q));
  const board = o.readings < 12 ? `
    <h2 class="group">On most often</h2>
    <div class="caveat">With ${fmt(o.readings)} reading${
      o.readings === 1 ? "" : "s"} everyone seen is tied, so there is
      nothing to rank yet.</div>`
    : `<h2 class="group">On most often</h2>
      <div class="grouphint">How many of our ${fmt(o.readings)} readings
        each player was in the game for. It measures turning up rather
        than grinding, but it is the closest thing anyone publishes.</div>
      ${regs.length ? `<div class="scroller"><table>
        <thead><tr><th class="num">#</th><th>Player</th>
          <th class="num">Readings</th><th class="hide-sm">Last seen</th>
        </tr></thead><tbody>${regs.slice(0, 200).map((r, i) => `<tr>
          <td class="num sm">${i + 1}</td>
          <td>${playerLink(r.name)}</td>
          <td class="num brass">${fmt(r.n)}</td>
          <td class="sm hide-sm">${esc(r.last)}</td>
        </tr>`).join("")}</tbody></table></div>`
        : `<div class="empty">Nobody by that name has been seen.</div>`}`;

  view.innerHTML = `
    <div class="grouphint">At the last reading there were
      <b>${fmt(o.n)}</b> players and <b>${fmt(o.bots)}</b> bots in the
      game. The list is read once an hour, so this is a recent reading
      rather than a live one${o.readings > 1
        ? `; we have seen between ${fmt(o.lo)} and ${fmt(o.hi)} players on`
        : ""}. ${fmt(o.seen)} different players have turned up so far.</div>
    ${playerGrid}${botGrid}${chart}${board}
    ${!bots.length && !players.length
      ? `<div class="empty">Nobody by that name is in the game.</div>` : ""}`;
  wirePlayerLinks();
  wirePlayerLinks();
}

/* achievements --------------------------------------------------------
   The game awards these in tiers, and the tier is where the work shows:
   everybody picks up Herbalist, but the third tier of it is a different
   proposition from the first. So a player is ranked on the sum of their
   tiers rather than on how many badges they hold.                    */

const ROMAN = ["", "I", "II", "III", "IV", "V"];

function achPanel(name) {
  const all = DATA.achPlayers || [];
  const me = all.find(x => x.name.toLowerCase() === name.toLowerCase());
  if (!me) return "";
  return `<div><h3>Achievements <span class="sm">#${
    all.indexOf(me) + 1} on ${fmt(me.score)}</span></h3>
    <div class="namegrid">${me.got.map(g =>
      `<span class="chip">${g.img
        ? `<img class="badge" src="${m.badgeBase}${g.img}" loading="lazy"
             alt="">` : ""}<span>${esc(g.name)}${g.tier
        ? `<span class="tier">${ROMAN[g.tier]}</span>` : ""}</span></span>`)
      .join("")}</div></div>`;
}

function renderAchievements(view, count, q) {
  const all = DATA.achPlayers || [];
  const kinds = DATA.achKinds || [];
  if (!all.length) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">No achievements read yet.
      <br><span class="sm">They arrive with the next daily player
      read.</span></div>`;
    return;
  }
  const hits = all.filter(p => !q
    || p.name.toLowerCase().includes(q)
    || p.got.some(g => g.name.toLowerCase().includes(q)));
  count.textContent = `${fmt(hits.length)} of ${fmt(all.length)} players`;

  const rarest = kinds;
  const rare = (q || !rarest.length) ? "" : `
    <h2 class="group">Hardest to come by</h2>
    <div class="grouphint">How few of the ${fmt(all.length)} players we
      follow hold each one. Privacy mode hides a player's achievements
      along with their skills, so these are shares of what is public.
      </div>
    <table class="ranks">${rarest.map(k => `<tr>
      <td><div class="nm">${k.img
        ? `<img class="badge" src="${m.badgeBase}${k.img}" loading="lazy"
             alt="">` : `<span class="noimg"></span>`}<span>${
        esc(k.name)}</span></div></td>
      <td class="barcell"><span class="meter"><i style="width:${
        Math.max(2, Math.round(k.share))}%"></i></span></td>
      <td class="num">${fmt(k.n)}</td>
      <td class="num sm muted">${k.share}%</td></tr>`).join("")}</table>`;

  view.innerHTML = `
    <h2 class="group">Most achieved</h2>
    <div class="grouphint">Ranked on tiers added up, so Herbalist (III)
      counts for three and a plain badge for one. ${fmt(kinds.length)}
      different achievements are held between them, and only ${
      fmt(all.filter(p => p.score === all[0].score).length)} players have
      reached the top of the board.</div>
    ${hits.length ? `<div class="scroller"><table>
      <thead><tr><th class="num">#</th><th>Player</th>
        <th class="num">Score</th><th class="num hide-sm">Badges</th>
        <th>How far along</th></tr></thead>
      <tbody>${hits.slice(0, 200).map(p => `<tr>
        <td class="num sm">${all.indexOf(p) + 1}</td>
        <td>${playerLink(p.name)}</td>
        <td class="num brass">${fmt(p.score)}</td>
        <td class="num sm hide-sm">${fmt(p.n)}</td>
        <td class="sm">${p.got.filter(g => g.tier).map(g =>
          `${esc(g.name)} <span class="tier">${ROMAN[g.tier]}</span>`)
          .join(" ")}</td>
      </tr>`).join("")}</tbody></table></div>`
      : `<div class="empty">Nothing matches that.</div>`}
    ${rare}`;
  wirePlayerLinks();
}

function renderOnePlayer(view, count) {
  // The game's own capitalisation of a name is not consistent between
  // the stats list and the day log, so "stann" and "StAnN" are one person.
  const want = String(focusPlayer || "").toLowerCase();
  const p = PLAYERS.find(x => x.name === focusPlayer)
         || PLAYERS.find(x => x.name.toLowerCase() === want);
  count.textContent = "";
  if (!p) {
    const sm = summonerFor(focusPlayer);
    view.innerHTML = sm ? `
      <div class="bothead">
        <button class="back">All players</button>
        <h2>${esc(sm.name)}</h2>
        <span class="where">not on the stats list</span>
      </div>
      <div class="caveat">We do not follow this player's skills \u2014 they
        are here because of the special days they have started.</div>
      <div class="cols">${daysPanel(sm.name)}<div></div></div>`
      : `<div class="empty">Not followed.</div>`;
    const back = view.querySelector(".back");
    if (back) back.onclick = () => go("players");
    return;
  }

  const group = kind => Object.entries(p.stats)
    .filter(([, v]) => v.k === kind)
    .sort((a, b) => b[1].v - a[1].v);

  const rankIn = skill => {
    const better = PUBLIC.filter(x => x.stats[skill]
      && x.stats[skill].v > p.stats[skill].v).length;
    return better + 1;
  };

  const table = (rows, title, ranked) => !rows.length ? "" : `
    <div><h3>${title}</h3><table>${rows.map(([stat, v]) => `<tr>
      <td>${esc(stat)}</td><td class="num brass">${v.v}</td>
      ${ranked ? `<td class="num sm">#${rankIn(stat)}</td>` : ""}
    </tr>`).join("")}</table></div>`;

  const mine = (DATA.movers || []).filter(m => m.name === p.name).slice(0, 12);

  view.innerHTML = `
    <div class="bothead">
      <button class="back">All players</button>
      <h2>${esc(p.name)}</h2>
      <span class="where">${p.overall ? "overall " + p.overall : ""}${
        p.private ? " \u00b7 privacy mode on" : ""}</span>
    </div>
    ${p.private ? `<div class="caveat">This player has hidden their stats.
      Only their achievements are public.</div>` : ""}
    ${!p.private && !p.overall && !p.pk
      && !Object.keys(p.stats || {}).length ? `<div class="caveat">We have
      seen this player in game but have not read their stats yet. They
      are read daily, so this should fill in within a day or two.</div>`
      : ""}
    <div class="cols">
      ${table(group("skill"), "Skills", true)}
      <div>
        ${table(group("attribute"), "Attributes", false)
          .replace("<div>", "").replace(/<\/div>$/, "")}
        ${daysPanel(p.name).replace("<div>", "").replace(/<\/div>$/, "")}
        ${achPanel(p.name)}
        ${p.pk ? `<h3 style="margin-top:18px">PK</h3><table>
          <tr><td>Score</td><td class="num brass">${
            dec(p.pk.score, 2)}</td></tr>
          <tr><td>Fights</td><td class="num">${p.pk.f}</td></tr>
          <tr><td>Won</td><td class="num patina">${p.pk.w}</td></tr>
          <tr><td>Lost</td><td class="num">${p.pk.l}</td></tr>
          <tr><td>Win rate</td><td class="num">${
            p.pk.f ? (p.pk.w / p.pk.f * 100).toFixed(0) + "%"
                   : "\u2013"}</td></tr></table>` : ""}
      </div>
      ${table(group("cross"), "Cross attributes", false)}
    </div>
    ${mine.length ? `<h3 style="margin-top:24px">Recent levels</h3>
      <table style="max-width:420px">${mine.map(m => `<tr>
        <td class="sm">${esc(m.at)}</td><td>${esc(m.stat)}</td>
        <td class="num brass">${m.now}</td></tr>`).join("")}</table>` : ""}
    ${p.ach ? `<h3 style="margin-top:24px">Achievements</h3>
      <div class="chips">${p.ach.split(/\s{2,}/).filter(Boolean)
        .map(a => `<span class="tag">${esc(a.trim())}</span>`).join("")}</div>`
      : ""}`;
  view.querySelector(".back").onclick = () => go("players");
}

function renderCraft(view, count, q) {
  if (!DATA.recipes || !DATA.recipes.length) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">No recipes imported yet.<br>
      <span class="sm">Run <code>python el_recipes.py import</code>
      and rebuild.</span></div>`;
    return;
  }
  let rows = DATA.recipes
    .filter(r => !q || r.item.toLowerCase().includes(q)
              || (r.skill || "").toLowerCase().includes(q)
              || r.ings.some(g => g.n.toLowerCase().includes(q)))
    .map(r => ({ r, c: cost(r, craftMode) }));

  if (!rows.length) {
    count.textContent = "";
    view.innerHTML = `<div class="empty">${q ? "Nothing matches that."
      : "Nothing can be priced yet."}</div>`;
    return;
  }

  // Mixing to sell, the question is what makes money, so the table
  // opens on profit. At a school nothing makes money - you are buying
  // experience - so it opens on what that experience costs, cheapest
  // first. Recipes with no experience sort last rather than first,
  // which a null would do.
  const k = sortKey, dir = sortKey ? sortDir : (atSchool ? -1 : 1);
  const get = {
    item: x => x.r.item, skill: x => x.r.skill, level: x => x.r.level,
    // The money columns sort on nothing when the money means nothing,
    // which lands those rows at the end rather than among the real
    // figures. Experience sorts for every row, because every row has it.
    cost: x => x.c.priced ? x.c.cost : null,
    sells: x => x.c.priced ? x.c.sells : null,
    profit: x => x.c.priced ? x.c.profit : null,
    margin: x => x.c.margin, exp: x => x.c.xp.exp, perXp: x => x.c.perXp,
  }[k] || (atSchool ? (x => x.c.perXp ?? Infinity) : (x => x.c.profit));
  rows.sort((a, b) => {
    const x = get(a), y = get(b);
    if (typeof x === "string" || typeof y === "string")
      return dir * String(x ?? "").localeCompare(String(y ?? ""));
    return dir * ((x ?? -Infinity) < (y ?? -Infinity) ? 1 : -1);
  });

  // "0 in profit" is true at a school and tells nobody anything, since
  // the trade there is gold for experience. So the line says what that
  // trade costs instead.
  // Every recipe is in the table now, so the line counts what is
  // there and then how much of it carries a price, rather than
  // reporting the priceable ones as though they were all of them.
  const priced = rows.filter(x => x.c.priced).length;
  const money = priced === rows.length ? "" : priced
    ? `, ${priced} with a price` : `, none with a price`;
  if (atSchool) {
    const best = rows.filter(x => x.c.xp.school && x.c.perXp != null)
                     .sort((a, b) => a.c.perXp - b.c.perXp)[0];
    count.textContent = `${rows.length} recipes${money}`
      + (best ? ` \u00b7 cheapest experience is ${best.r.item} at `
                + `${best.c.perXp.toFixed(2)}gc a point` : "");
  } else {
    const inProfit = rows.filter(x => x.c.priced && x.c.profit > 0).length;
    count.textContent = `${rows.length} recipes${money}`
      + (priced ? `, ${inProfit} in profit` : "");
  }

  view.innerHTML = `${expNote(new Set(rows.map(x => x.r.skill)))
    }<div class="scroller"><table>${head([
    { t: "Item", k: "item" }, { t: "Skill", k: "skill" },
    { t: "Lvl", k: "level", num: 1, hide: 1 },
    { t: "Cost", k: "cost", num: 1 },
    { t: "Sells for", k: "sells", num: 1 },
    { t: "Profit", k: "profit", num: 1 },
    { t: "Margin", k: "margin", num: 1, hide: 1 },
    { t: "Exp", k: "exp", num: 1, hide: 1 },
    { t: "Gold per xp", k: "perXp", num: 1 },
  ])}<tbody>${rows.map(({ r, c }, i) => `
    <tr class="item ${openIds.has("c" + i) ? "open" : ""}" data-craft="${i}">
      <td><div class="nm">${nameIcon(r.item)}<span>${esc(r.item)}${
        c.gathered
        ? ` <span class="gathered" title="uses gathered materials">\u2726</span>`
        : ""}${c.gate ? ` <span class="gate" title="needs nexus ${
        c.gate} to gather the materials">nexus ${c.gate}</span>` : ""
        }</span></div></td>
      <td class="sm">${esc(r.skill)}</td>
      <td class="num sm hide-sm">${r.level ?? "\u2013"}</td>
      <td class="num">${c.priced ? fmt(c.cost)
        : `<span class="sm muted" title="Nobody sells ${
            esc(c.missing.join(", "))}, and it cannot be harvested, so the
            cost of this mix is not known">no price</span>`}</td>
      <td class="num patina">${!c.priced ? "\u2013" : c.xp.school
        ? `<span class="sm muted">no item</span>`
        : fmt(c.sells) + (c.makes > 1
          ? `<span class="sm"> (${c.makes})</span>` : "") + (c.where === "vendor"
          ? ` <span class="sm">shop</span>` : "")}</td>
      <td class="num ${c.priced && c.profit > 0 ? "brass" : "sm"}">${
        c.priced ? fmt(c.profit) : "\u2013"}</td>
      <td class="num sm hide-sm">${c.xp.school || c.margin == null
        ? "\u2013" : c.margin.toFixed(0) + "%"}</td>
      <td class="num sm hide-sm">${!c.xp.exp ? "\u2013"
        : `<span${c.xp.x !== 1 || rat ? ' class="brass"' : ""}>${
          fmt(Math.round(c.xp.exp))}</span>${c.xp.x > 1
          ? `<span class="sm muted"> \u00d7${+c.xp.x.toFixed(2)}</span>` : ""}`}</td>
      <td class="num ${c.perXp != null && c.perXp < 0 ? "patina" : ""}">${
        c.perXp == null ? "\u2013" : c.perXp.toFixed(2)}</td>
    </tr>${openIds.has("c" + i) ? craftDetail(r, c) : ""}`).join("")}
    </tbody></table></div>`;

  document.querySelectorAll("tr[data-craft]").forEach(tr => tr.onclick = () => {
    const id = "c" + tr.dataset.craft;
    openIds.has(id) ? openIds.delete(id) : openIds.add(id);
    render();
  });
  wireSort(); wireBotLinks();
}

/* One line saying what the experience column is counting, and the one
   thing about it that is a guess. Only shown once something has been
   set, because a reader who has not touched the controls is looking at
   the plain figures from the wiki and needs no explanation of them. */
function expNote(shown) {
  const bits = [];
  if (rat) bits.push(`Rationality <b>${rat}</b> adds <b>${
    Math.floor(rat / 2)}</b> to every mix${rat % 2
    ? `, and an odd Rationality throws half a point away - <b>${
      rat + 1}</b> would add <b>${(rat + 1) / 2}</b>` : ""}`);
  if (godRank) {
    const short = Object.entries(GOD)
      // Only about the skills on screen. Telling someone searching for
      // glyphs that Crafting caps at 16% is noise.
      .filter(([s, g]) => godRank > g.max && (shown || MIX_SKILLS).has(s))
      .map(([s, g]) => `${esc(s)} stops at rank ${g.max}, ${
        g.pct[g.max] > 0 ? "+" : ""}${g.pct[g.max]}%`);
    bits.push(`rank <b>${godRank > 0 ? "+" + godRank : godRank}</b> with the
      skill's god is <b>${godRank > 0 ? "+" : ""}${
      godRank * (XP.godStep || 4)}%</b>${
      short.length ? ` \u2014 but ${short.join(", ")}` : ""}`);
  }
  // The day's own wording ends in a full stop; the sentence below
  // adds one, and two of them read as a typo.
  if (expDay) bits.push(`${esc(expDay)} \u2014 <b>${
    esc(XP_DAYS[expDay].says.replace(/\.\s*$/, ""))}</b>`);
  if (atSchool) bits.push(`at a school you get double experience and
    <b>no item</b>, so gold per xp is the whole cost of the mix`);
  if (!bits.length) return "";
  // Nothing here about where Rationality lands among the multipliers.
  // That is this file's uncertainty, not the reader's: they want the
  // number, and if the assumption turns out wrong the number changes.
  // It is written down in the comment above expFor and in probe.py.
  return `<p class="expnote">${bits.join(" \u00b7 ")}.</p>`;
}

function craftDetail(r, c) {
  const rows = c.lines.map(l => {
    let desc, each;
    if (l.how === "buy") {
      desc = `${itemLink(l.n)} <span class="sm">from ${botLink(l.from)}</span>`;
      each = fmt(l.each);
    } else if (l.how === "gather") {
      const needs = [
        l.lvl ? "level " + Math.round(l.lvl) : null,
        l.tool || null,
        l.nexus ? "nexus " + Math.round(l.nexus) : null,
      ].filter(Boolean).join(", ");
      desc = `${itemLink(l.n)} <span class="gathered">gather${
        needs ? " \u2014 " + esc(needs) : ""}</span>`;
      each = l.each ? fmt(l.each) : "\u2013";
    } else {
      desc = `${itemLink(l.n)} <span class="sm">nobody sells it, you cannot gather it</span>`;
      each = "\u2013";
    }
    return `<div class="amt">${l.a}\u00d7</div>
      <div class="nm">${nameIcon(l.n)}<span>${desc}</span></div>
      <div class="each sm">${each}</div>
      <div class="sub">${l.each != null ? fmt(l.each * l.a) : "\u2013"}</div>`;
  }).join("");
  const sold = c.where === "bot" && c.who ? ` to ${botLink(c.who)}`
    : c.where === "vendor" ? " to a shop" : "";
  return `<tr class="detail"><td colspan="9"><div class="dwrap">
    <div class="ing">
      ${rows}
      <div class="rule"></div>
      <div></div><div class="sm">cost to make one</div>
      <div></div><div class="sub">${fmt(c.cost)}</div>
      <div></div><div class="sm">sells for${sold}</div>
      <div></div><div class="sub patina">${fmt(c.sells)}</div>
      <div></div><div>profit</div>
      <div></div><div class="sub ${c.profit > 0 ? "brass" : ""}">${fmt(c.profit)}</div>
      ${r.exp ? `<div></div><div class="sm">${r.exp.toLocaleString("en-GB")}
        experience, so ${c.perXp < 0 ? "you earn" : "it costs"}
        ${fmt(Math.abs(c.perXp))} a point</div><div></div><div></div>` : ""}
    </div>
    ${(r.tool || r.food || r.nexus || r.knows) ? `<div class="sm"
      style="margin-top:12px">Also needs ${[
        r.tool ? esc(r.tool) : null,
        r.nexus ? `${esc(r.nexus)} nexus ${r.nexusLvl}` : null,
        r.food ? `${Math.round(r.food)} food a mix` : null,
        r.knows ? `${esc(r.knows)} read` : null,
      ].filter(Boolean).join(", ")}</div>` : ""}
  </div></td></tr>`;
}

function renderBotList(view, count, q) {
  let rows = DATA.bots.filter(b => !q ||
    b.name.toLowerCase().includes(q) ||
    (b.location || "").toLowerCase().includes(q) ||
    (b.owner || "").toLowerCase().includes(q));
  rows = sortRows(rows, "name");
  count.textContent = `${rows.length} bot${rows.length === 1 ? "" : "s"}`;
  view.innerHTML = `<div class="scroller"><table>${head([
    { t: "Bot", k: "name" }, { t: "Where", k: "location" },
    { t: "Land", k: "continent", hide: 1 }, { t: "Owner", k: "owner", hide: 1 },
    { t: "On sale", k: "sells", num: 1 }, { t: "Wanted", k: "buys", num: 1 },
    { t: "Slots", k: "slots", num: 1, hide: 1 },
    { t: "EMU free", k: "emu", num: 1, hide: 1 },
  ])}<tbody>${rows.map(b => `<tr>
    <td>${botLink(b.name)}</td>
    <td class="sm">${esc(b.location || "–")}${b.map_x != null
      ? ` [${b.map_x},${b.map_y}]` : ""}</td>
    <td class="sm hide-sm">${esc(b.continent || "–")}</td>
    <td class="sm hide-sm">${esc(b.owner || "–")}</td>
    <td class="num">${b.sells}</td>
    <td class="num">${b.buys}</td>
    <td class="num sm hide-sm">${b.slots ?? "\u2013"}</td>
    <td class="num hide-sm ${b.emu === 0 ? "t-sea" : "sm"}">${
      b.emu == null ? "\u2013" : b.emu.toLocaleString("en-GB")}</td></tr>`
    ).join("")}</tbody></table></div>`;
  wireSort(); wireBotLinks();
}

function renderBot(view, count) {
  // A link can arrive with the game's capitalisation rather than ours,
  // from the online list or from a day stone's seller.
  if (!BOTS[focusBot]) {
    const hit = Object.keys(BOTS).find(k =>
      k.toLowerCase() === String(focusBot || "").toLowerCase());
    if (hit) focusBot = hit;
  }
  const B = BOTS[focusBot];
  if (!B) {
    count.textContent = "";
    view.innerHTML = `<div class="bothead">
        <button class="back">All bots</button>
        <h2>${esc(focusBot)}</h2></div>
      <div class="caveat">This bot is in the game but is not trading, so
        we have no prices for it.</div>`;
    const back = view.querySelector(".back");
    if (back) back.onclick = () => go("bots");
    return;
  }
  const i = B.info;
  const where = (i.location || "unknown spot") +
    (i.map_x != null ? ` [${i.map_x},${i.map_y}]` : "");
  const room = i.emu == null ? ""
    : `, ${i.slots} slot${i.slots === 1 ? "" : "s"} and
       ${i.emu.toLocaleString("en-GB")} EMU free`;
  const col = (rows, title, cls, other) => `
    <div><h3>${title} <span>${rows.length}</span></h3>
    ${rows.length ? `<div class="scroller"><table><thead><tr>
      <th>Item</th><th class="num">Price</th><th class="num">Qty</th>
      <th class="num">Elsewhere</th></tr></thead><tbody>
      ${rows.slice().sort((a, b2) =>
          b2.price * Math.min(cap(b2.qty), 1e6)
        - a.price * Math.min(cap(a.qty), 1e6)).map(r => {
        const alt = r.item.best[other];
        const beats = alt && alt.bot !== focusBot &&
          (cls === "brass" ? alt.price > r.price : alt.price < r.price);
        return `<tr>
          <td><div class="nm">${icon(r.item)}<span>${esc(r.item.name)}</span></div></td>
          <td class="num ${cls}">${fmt(r.price)}</td>
          <td class="num sm">${qty(r.qty)}</td>
          <td class="num ${beats ? "patina" : "sm"}">${
            alt && alt.bot !== focusBot
              ? fmt(alt.price) + " " + botLink(alt.bot) : "–"}</td></tr>`;
      }).join("")}</tbody></table></div>`
      : `<div class="sm">Nothing.</div>`}</div>`;
  view.innerHTML = `
    <div class="bothead">
      <button class="back">All bots</button>
      <h2>${esc(focusBot)}</h2>
      <span class="where">${esc(where)}${
        i.owner ? `, run by ${esc(i.owner)}` : ""}${room}</span>
    </div>
    <div class="cols">
      ${col(B.sell, "On sale", "brass", "buy")}
      ${col(B.buy, "Wanted", "patina", "sell")}
    </div>`;
  count.textContent = "";
  view.querySelector(".back").onclick = () => go("bots");
  wireBotLinks();
}

applyRoute();
</script>
</body>
</html>
"""


def clashing_styles(html):
    """
    Two rules for one class name, disagreeing about a property.

    This has bitten the page three times. A progress bar was given the
    class "bar", which the navigation strip already used, so the whole
    navigation shipped clipped to seven pixels for several hours. The
    name chips and the little achievement tags both answered to "chip".
    A rank badge and a rank cell both answered to "rank", which set a
    table cell to inline-block and dropped it out of its table.

    None of those were visible in the source: both rules read fine where
    they sat, hundreds of lines apart. So the check is on the property,
    not the name - two rules for one class setting the same property to
    different values is always a mistake, while two rules setting
    different properties is a deliberate split and stays quiet.
    """
    css = re.search(r"<style>(.*?)</style>", html, re.S)
    if not css:
        return
    body = re.sub(r"/\*.*?\*/", "", css.group(1), flags=re.S)

    # Each rule is tagged with the media query it sits in, tracked by
    # counting braces: a phone rule is meant to override the desktop one
    # above it, so the two are never compared with each other. Only a
    # second rule in the same context is the mistake.
    rules, stack, at = {}, [], 0
    while at < len(body):
        brace = body.find("{", at)
        if brace < 0:
            break
        head = " ".join(body[at:brace].split()).lstrip("}").strip()
        if head.lower().startswith("@"):
            stack.append(head)
            at = brace + 1
            continue
        close = body.find("}", brace)
        if close < 0:
            break
        # One bare class and nothing else, so .chip is checked against
        # .chip but never against .namegrid .chip - that extra scope is
        # the fix rather than the bug.
        if re.fullmatch(r"\.[a-z][a-z0-9-]*", head, re.I):
            where = " ".join(stack)
            seen = rules.setdefault((where, head), {})
            for prop in body[brace + 1:close].split(";"):
                if ":" not in prop:
                    continue
                name, _, value = prop.partition(":")
                name, value = name.strip().lower(), " ".join(value.split())
                if name in seen and seen[name] != value:
                    yield (where, head, name, seen[name], value)
                seen[name] = value
        at = close + 1
        # A closing brace that ends the media block, not a rule.
        while stack and re.match(r"\s*\}", body[at:]):
            stack.pop()
            at = body.index("}", at) + 1


def main():
    p = argparse.ArgumentParser(description="Build the EL Market page")
    p.add_argument("--db", default=DB_PATH)
    p.add_argument("--out", default=OUT_PATH)
    p.add_argument("--open", action="store_true", help="open it when done")
    a = p.parse_args()

    data = load(a.db)

    out_dir = os.path.dirname(os.path.abspath(a.out))
    os.makedirs(out_dir, exist_ok=True)

    # Data goes in its own file beside the page. The page itself then
    # barely changes between builds, so browsers and the CDN can keep it
    # cached and only the data is fetched again.
    data_path = os.path.join(out_dir, "data.js")
    with open(data_path, "w", encoding="utf-8") as f:
        f.write("const DATA = ")
        json.dump(data, f, separators=(",", ":"))
        f.write(";\n")

    clashes = list(clashing_styles(HTML))
    if clashes:
        print("STOPPING: one class name, two rules, disagreeing:")
        for where, cls, prop, first, second in clashes:
            print(f"  {cls} in {where or 'the stylesheet'}: "
                  f"{prop} is both {first!r} and {second!r}")
        raise SystemExit(1)

    with open(a.out, "w", encoding="utf-8") as f:
        f.write(HTML)

    m = data["meta"]
    print(f"wrote {a.out} ({os.path.getsize(a.out)/1024:.0f} KB) "
          f"and {data_path} ({os.path.getsize(data_path)/1024:.0f} KB)")
    print(f"  {m['botCount']} bots, {m['itemCount']} items, "
          f"{m['listingCount']} offers, {m['runs']} scrapes so far")
    if m["unknownMaps"]:
        print("  maps not placed on a continent: "
              + ", ".join(m["unknownMaps"]))

    if a.open:
        webbrowser.open("file://" + os.path.abspath(a.out))


if __name__ == "__main__":
    main()
