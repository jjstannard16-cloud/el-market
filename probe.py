#!/usr/bin/env python3
"""
probe.py - scratch space for questions the sandbox cannot ask.

Nothing here runs on a schedule. The sandbox has no route to any
Eternal Lands host, so anything that needs one is written here and run
through .github/workflows/probe.yml by hand.

Answers found so far, recorded so nobody goes looking twice:

  Guild membership is not published anywhere. view_user.php and
  online_players.htm carry no guild; Mercator's /api/v1/players/online
  is a 404 and its /onlineplayer needs a login and shows no tags even
  signed in; guild_list.php is an empty navigation shell; top.el-db.com
  only links a menu; el.other-life.com's Top Guilds is gone. guild.txt
  stays hand-kept.

  The #ach counters are not on view_user.php. The badges there are a
  bucketed version of the same numbers, which is what we read instead.

  How many a recipe makes is the ManuInfo template's "resamount". The
  template says so itself. No resamount means one. el_recipes.py reads it.

  Creature pictures are not named to one rule - Creature Yeti.png,
  Badaran.png, Legionnaire_Troll.PNG, Monster_phantomwarrior.png - so
  el_creature_images.py reads the whole file list and matches on the
  name with capitals, spaces, underscores and extension stripped. That
  found 98 of 108. The remaining ten have no artwork anywhere.

  view_user.php has no pictures on it at all - about 2,300 bytes and
  not one img tag.

  Achievement badges are on the wiki's Achievements page, one heading
  each with the files under it giving the tiers in order. el_badges.py
  reads it. The wiki and the game disagree on two spellings.

  Quest NPC portraits are a plain <Name>.png on the wiki at 96 pixels,
  found the same way as the creatures. 55 of the 61 NPCs have one.

  Drops were being read from the section headed exactly "Drops", and
  from cells carrying no layout. 94 creature pages suit that and 14 do
  not: Castellan keeps its best drops under "Instance Drops", a Shy Rat
  styles the item cell as well as the icon cell, a Badaran uses a list
  instead of a table. el_creatures.py now reads the word "drop" in any
  heading, strips a cell's attributes, and reads bullets where there is
  no table.

  There are no per-instance pages. One Instances page carries all six,
  with the five waves of each, the counts, the a/d range to get in, the
  wait between visits and the time limit, in level order - which is not
  the order the nicknames suggest. el_instances.py reads it.

  GIWS_Monsters does count a moderator's invasion, not only the
  scheduled ones. It had never been caught above zero, so this was
  open. On the evening of 27 November it read 0, then 5,427, 2,484,
  4,736, 4,730, 4,270 over five hourly readings. Nothing GIWS ran that
  evening; the only broadcast was "Raz: wave 2 bethel". So the count
  is the whole game, and it stays on the board.

  The warning field beside it does not. It is GIWS's own text, and it
  sat on "the invasion is over, all the monsters are dead" through all
  five of those readings. During a moderator's invasion the warning is
  not stale by minutes, it is about a different invasion entirely, and
  it can never say where the live one is. The place comes from the
  moderator's broadcast or from nowhere, which is why el_site.py reads
  the broadcasts over the span the count has been up and says "nobody
  broadcast where" when they named no map.

  Only one special day runs at a time. The bots sell nine day stones -
  Schools, Summoners, Alfred Nobel, Magic, Robin Tell, Stakhanov, Half
  cooldowns, Faster respawns, Non Stop - so a day can be bought rather
  than waited for, but summoning one does not add it to a day already
  running. Confirmed in game by stann. This matters to the experience
  sums: a Day of Schools stone during a Day of Manufacturing would be
  2x for the day and 3x in the school, and that 6x is not reachable.

Asking now: what a mix is actually worth in experience. The recipes
carry a base figure, but four things move it - Rationality, serving a
god, the special days, and the schools - and only the first of those
is written down anywhere we have read. Other-Life's wiki (a different
server, so not to be trusted for our numbers) says Rationality adds
flat: harvesting +Rationality, mixing +Rationality/2. This asks the
official wiki the same question, and asks it about the other three.
"""

import json
import re

import requests

API = "https://el-wiki.holy-eternalland.de/api.php"
UA = {"User-Agent": "EL-HQ/0.1 (Eternal Lands community site; stann in-game)"}


def api(**params):
    params.setdefault("format", "json")
    params.setdefault("formatversion", 2)
    r = requests.get(API, params=params, headers=UA, timeout=40)
    r.raise_for_status()
    return r.json()


def page_text(title):
    body = api(action="query", prop="revisions", titles=title,
               rvprop="content", rvslots="main", redirects=1)
    for pg in body.get("query", {}).get("pages", []):
        if pg.get("missing"):
            return None
        revs = pg.get("revisions") or [{}]
        return (revs[0].get("slots", {}).get("main", {}).get("content")
                or revs[0].get("content") or "")
    return None


# ---- are there map drawings under some other name? ----------------
# 66 files on the wiki begin with "Map" and we already use 63 of them,
# so there is no stash hiding behind that prefix. But the creature
# pictures were named four different ways - Creature Yeti.png,
# Badaran.png, Legionnaire_Troll.PNG - and the fix there was to read
# the whole file list and match on the name. Same question here: of
# the 103 maps with no drawing, does the wiki hold a picture of any of
# them under a name that does not start with "Map"?
import json
import time


def patient(**params):
    for go in range(4):
        try:
            return api(**params)
        except Exception as e:
            print(f"   (retry {go + 1}: {type(e).__name__})")
            time.sleep(4 * (go + 1))
    raise SystemExit("the wiki would not answer")


every, cont = [], None
while True:
    args = dict(action="query", list="allimages", ailimit=100, aiprop="size")
    if cont:
        args["aicontinue"] = cont
    body = patient(**args)
    every += body.get("query", {}).get("allimages", [])
    cont = (body.get("continue") or {}).get("aicontinue")
    if not cont:
        break
    time.sleep(0.3)
print(f"TOTAL {len(every)} files on the wiki")

squash = lambda s: "".join(c for c in s.lower() if c.isalnum())
by_squash = {}
for f in every:
    stem = f["name"].rsplit(".", 1)[0]
    by_squash.setdefault(squash(stem), []).append(f["name"])

with open("maps.json", encoding="utf-8") as fh:
    maps = json.load(fh)["maps"]
want = [m["name"] for m in maps if not m.get("pic")]
print(f"CHECKING {len(want)} maps that name no drawing")
hits = 0
for name in sorted(want):
    key = squash(name)
    found = [n for k, v in by_squash.items() if key in k or k in key
             for n in v]
    if found:
        hits += 1
        print(f"   HIT {name}  ->  {', '.join(sorted(found)[:5])}")
print(f"FOUND a picture for {hits} of the {len(want)}")
