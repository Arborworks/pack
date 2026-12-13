"""Static update feed: `pack publish` writes it, `pack update` reads it.

dist/
  latest.json              format "arbor-feed/1"
  arbor-pack.lock.json     the lock (also pinned by hash inside latest.json)
  mods/<sha256>.jar        every client mod, named by its hash
"""
import datetime
import json
import os
import shutil

from . import jarinfo
from .packfile import LOCK_NAME, PackError, atomic_write, dump

FEED_FORMAT = "arbor-feed/1"


def vkey(v):
    """Numeric per-part version compare key (a -suffix is ignored, like the loader)."""
    core = v.split("-", 1)[0]
    parts = []
    for p in core.split("."):
        parts.append(int(p) if p.isdigit() else 0)
    while parts and parts[-1] == 0:
        parts.pop()
    return parts


def publish(base, lock, out, base_url="", now=None):
    from .cli_support import verify_problems
    probs = verify_problems(base, lock)
    if probs:
        raise PackError("refusing to publish, the files do not match the lock:\n  - " + "\n  - ".join(probs))
    os.makedirs(os.path.join(out, "mods"), exist_ok=True)
    prefix = base_url.rstrip("/") + "/" if base_url else ""
    mods = []
    for e in lock["client"]:
        dest = os.path.join(out, "mods", e["sha256"] + ".jar")
        if not os.path.exists(dest):
            shutil.copyfile(os.path.join(base, e["file"]), dest)
        mods.append({"id": e["id"], "version": e["version"], "sha256": e["sha256"], "size": e["size"],
                     "url": e.get("url") or prefix + "mods/" + e["sha256"] + ".jar"})
    lock_text = dump(lock)
    atomic_write(os.path.join(out, LOCK_NAME), lock_text)
    import hashlib
    feed = {
        "format": FEED_FORMAT,
        "pack": lock["pack"], "version": lock["version"],
        "minecraft": lock["minecraft"], "arbor": lock["arbor"],
        "fingerprint": lock["client_fingerprint"],
        "whatsnew": lock.get("whatsnew", ""),
        "published": (now or datetime.datetime.utcnow()).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "lock": {"url": prefix + LOCK_NAME, "sha256": hashlib.sha256(lock_text.encode()).hexdigest()},
        "mods": mods,
    }
    if lock.get("resource_pack"):
        from . import resourcepack
        feed["resource_pack"] = resourcepack.publish(base, lock["resource_pack"], out, base_url)
    atomic_write(os.path.join(out, "latest.json"), dump(feed))
    return feed


def validate_feed(f):
    errs = []
    if not isinstance(f, dict) or f.get("format") != FEED_FORMAT:
        return ["not an %s feed" % FEED_FORMAT]
    for k in ("pack", "version", "fingerprint"):
        if not isinstance(f.get(k), str) or not f[k]:
            errs.append("%s is missing" % k)
    for i, m in enumerate(f.get("mods", [])):
        if not all(isinstance(m.get(k), str) and m[k] for k in ("id", "version", "sha256", "url")):
            errs.append("mods[%d] needs id, version, sha256, url" % i)
    return errs


def resolve(feed_loc, ref):
    """A mod/lock url may be relative to the feed location."""
    if "://" in ref:
        return ref
    if "://" in feed_loc:
        return feed_loc.rsplit("/", 1)[0] + "/" + ref
    return os.path.join(os.path.dirname(os.path.abspath(feed_loc)), ref)


def fetch_bytes(loc, limit=64 << 20, timeout=15):
    """Read a file path, file:// or http(s) URL. Raises OSError-ish on failure."""
    import urllib.request
    if loc.startswith("file://"):
        loc = loc[7:]
    if "://" not in loc:
        with open(loc, "rb") as f:
            return f.read(limit + 1)[:limit]
    req = urllib.request.Request(loc, headers={"User-Agent": "arbor-pack"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise PackError("%s is larger than the %d bytes the feed promised" % (loc, limit))
    return data


def read_feed(loc):
    from . import modset
    if loc.startswith(modset.SCHEME):
        return modset.read(loc)
    data = fetch_bytes(loc, limit=1 << 20)
    try:
        feed = json.loads(data.decode("utf-8"))
    except ValueError as e:
        raise PackError("the feed is not valid JSON: %s" % e)
    errs = validate_feed(feed)
    if errs:
        raise PackError("bad feed: " + "; ".join(errs))
    return feed
