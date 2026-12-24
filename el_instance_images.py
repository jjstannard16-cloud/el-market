#!/usr/bin/env python3
"""
el_instance_images.py - keep a local copy of the instance photographs.

Each section of the wiki's Instances page opens with a picture of the
place, credited to Burned Maps, and el_instances.py records which one.
This fetches them and shrinks them to something a page can load.

    python el_instance_images.py           # fetch anything missing
    python el_instance_images.py --check   # say what is missing

Four files for six instances: the second swamp runs on the swamp map
with harder waves, and the second mountain on the mountain. So the
pictures are fetched once each and two instances share each of two of
them, which is why this keys the manifest by file rather than by
instance and lets el_site.py do the joining.

Nothing here matches names. Unlike the creatures and the maps, the
page names its own file and names it exactly, so there is no list to
read and nothing to guess.
"""

import argparse
import io
import json
import os
import sys
import time

try:
    import requests
    from PIL import Image
except ImportError:
    sys.exit("Run: pip install requests pillow")

from el_creature_images import api, slug, UA
from el_map_images import norm

IN_JSON = "instances.json"
OUT_DIR = os.path.join("public", "img", "i")
MANIFEST = "instance_images.json"
# Bigger than a map drawing: this is a photograph of a place and the
# point of it is to show what the room looks like.
BOX = (900, 900)
BOX_SMALL = (300, 300)
SIZE_VERSION = 1
PAUSE = 0.25
TIMEOUT = 40
MAX_BYTES = 12_000_000
JPEG_QUALITY = 82


def urls_for(session, names):
    """Where each named file actually lives."""
    if not names:
        return {}
    body = api(session, action="query", prop="imageinfo",
               iiprop="url|size|mime",
               titles="|".join(f"File:{norm(n)}" for n in names))
    found = {}
    for pg in body.get("query", {}).get("pages", []):
        if pg.get("missing"):
            continue
        for info in pg.get("imageinfo", []):
            found[norm(pg["title"][len("File:"):])] = info
    return found


def fit(raw, box):
    im = Image.open(io.BytesIO(raw))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        flat = Image.new("RGB", im.size, (23, 32, 25))
        flat.paste(im, mask=im.split()[-1])
        im = flat
    else:
        im = im.convert("RGB")
    im.thumbnail(box, Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return buf.getvalue()


def main():
    ap = argparse.ArgumentParser(description="Mirror the instance photos")
    ap.add_argument("--json", default=IN_JSON)
    ap.add_argument("--out", default=OUT_DIR)
    ap.add_argument("--manifest", default=MANIFEST)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()

    instances = json.load(open(a.json, encoding="utf-8"))["instances"]
    want = sorted({one["pic"] for one in instances if one.get("pic")})
    os.makedirs(a.out, exist_ok=True)

    old = {}
    if os.path.exists(a.manifest):
        old = json.load(open(a.manifest, encoding="utf-8")).get("shots", {})

    session = requests.Session()
    session.headers.update(UA)
    urls = urls_for(session, want)
    print(f"{len(want)} photographs named, {len(urls)} of those exist")

    have, got, failed, skipped = {}, 0, 0, 0
    for filename in want:
        info = urls.get(norm(filename))
        if not info:
            print(f"  {filename}: the wiki has no such file")
            continue
        was = old.get(filename)
        if (was and was.get("v") == SIZE_VERSION
                and os.path.exists(os.path.join(a.out, was["file"]))):
            have[filename] = was
            skipped += 1
            continue
        if a.check:
            continue
        try:
            r = session.get(info["url"], timeout=TIMEOUT)
            r.raise_for_status()
            if not r.content or len(r.content) > MAX_BYTES:
                failed += 1
                continue
            big, small = fit(r.content, BOX), fit(r.content, BOX_SMALL)
            stem = slug(filename.rsplit(".", 1)[0])
            fname, tname = f"{stem}.jpg", f"{stem}-sm.jpg"
            with open(os.path.join(a.out, fname), "wb") as f:
                f.write(big)
            with open(os.path.join(a.out, tname), "wb") as f:
                f.write(small)
            have[filename] = {"file": fname, "thumb": tname,
                              "v": SIZE_VERSION}
            got += 1
        except Exception as e:
            failed += 1
            print(f"  {filename}: {e}")
        time.sleep(PAUSE)

    if a.check:
        print(f"{len(have)} already here, {len(want) - len(have)} to fetch")
        return

    json.dump({"_comment": "Instance photographs mirrored from the EL "
                           "wiki by el_instance_images.py. Keyed by the "
                           "wiki's file name, because two instances share "
                           "the swamp picture and two the mountain.",
               "shots": have},
              open(a.manifest, "w", encoding="utf-8"), indent=1,
              sort_keys=True)
    total = sum(os.path.getsize(os.path.join(a.out, f))
                for f in os.listdir(a.out))
    print(f"downloaded {got}, kept {skipped}, failed {failed}; "
          f"{total / 1024:.0f} KB on disk")


if __name__ == "__main__":
    main()
