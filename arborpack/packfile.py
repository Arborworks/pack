"""Pack file (arbor-pack.json) and lock file (arbor-pack.lock.json): load, validate, write.

Pack file, format "arbor-pack/1" (edited by people):
  pack, version, minecraft, arbor (lowest Arbor), whatsnew (optional),
  client / server: lists of {id, version, file | url, side-optional url mirror}
  config: optional {modId: {key: value}} (reserved, carried through)
Lock file, format "arbor-pack-lock/1" (written by `pack lock`, never by hand):
  the same lists with sha256 and size pinned, plus the fingerprint of each list.
"""
import json
import os
import re
import tempfile

from . import jarinfo
from .fingerprint import of_infos

PACK_FORMAT = "arbor-pack/1"
LOCK_FORMAT = "arbor-pack-lock/1"
PACK_NAME = "arbor-pack.json"
LOCK_NAME = "arbor-pack.lock.json"
SIDES = ("client", "server")


class PackError(Exception):
    pass


def atomic_write(path, text):
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def dump(obj):
    return json.dumps(obj, indent=2, sort_keys=False) + "\n"


def new_pack(name, minecraft="26.3", arbor="0.7.0"):
    return {"format": PACK_FORMAT, "pack": name, "version": "0.1.0",
            "minecraft": minecraft, "arbor": arbor, "client": [], "server": []}


def validate_pack(p):
    """Return a list of problems (empty when fine)."""
    errs = []
    if not isinstance(p, dict):
        return ["the pack file must be a JSON object"]
    if p.get("format") != PACK_FORMAT:
        errs.append('format must be "%s" (got %r)' % (PACK_FORMAT, p.get("format")))
    for key in ("pack", "version", "minecraft", "arbor"):
        if not isinstance(p.get(key), str) or not p.get(key):
            errs.append("%s: a non-empty string is required" % key)
    if isinstance(p.get("pack"), str) and not re.match(r"^[a-z0-9_-]{1,64}$", p["pack"]):
        errs.append("pack: only a-z, 0-9, - and _ (max 64)")
    for key in ("version", "arbor"):
        v = p.get(key)
        if isinstance(v, str) and v and not jarinfo.VERSION_RE.match(v):
            errs.append("%s: %r is not a version (dotted numbers, optional -suffix)" % (key, v))
    for side in SIDES:
        seen = set()
        mods = p.get(side, [])
        if not isinstance(mods, list):
            errs.append("%s: must be a list" % side)
            continue
        for i, m in enumerate(mods):
            where = "%s[%d]" % (side, i)
            if not isinstance(m, dict):
                errs.append("%s: must be an object" % where)
                continue
            mid = m.get("id")
            if not isinstance(mid, str) or not (jarinfo.ID_RE.match(mid) or mid.startswith("~")):
                errs.append("%s: id must match [a-z0-9_-]{1,64}" % where)
            elif mid in seen:
                errs.append("%s: duplicate id %s" % (where, mid))
            else:
                seen.add(mid)
            if not isinstance(m.get("version"), str) or not m.get("version"):
                errs.append("%s: version is required" % where)
            if not m.get("file") and not m.get("url"):
                errs.append("%s: give a file (path in the pack folder) or a url" % where)
            url = m.get("url")
            if url is not None and not (isinstance(url, str) and url.startswith(("https://", "http://"))):
                errs.append("%s: url must be http(s)" % where)
            f = m.get("file")
            if f and (os.path.isabs(f) or ".." in re.split(r"[\\/]", f)):
                errs.append("%s: file must be a relative path without .." % where)
    if "resource_pack" in p:
        from .resourcepack import validate as _vrp
        errs.extend(_vrp(p["resource_pack"]))
    if "config" in p:
        from .config import normalize
        try:
            normalize(p["config"])
        except PackError as e:
            errs.append(str(e))
        else:
            known = {m["id"] for side in SIDES for m in p.get(side, []) if isinstance(m, dict)}
            for mod in p["config"]:
                if mod not in known:
                    errs.append("config.%s: no mod with that id in the pack" % mod)
    return errs


def load_pack(path):
    try:
        with open(path, encoding="utf-8") as f:
            p = json.load(f)
    except FileNotFoundError:
        raise PackError("%s not found (run `pack init` first)" % path)
    except ValueError as e:
        raise PackError("%s is not valid JSON: %s" % (path, e))
    errs = validate_pack(p)
    if errs:
        raise PackError("%s has problems:\n  - %s" % (path, "\n  - ".join(errs)))
    return p


def load_lock(path):
    try:
        with open(path, encoding="utf-8") as f:
            lock = json.load(f)
    except FileNotFoundError:
        raise PackError("%s not found (run `pack lock` first)" % path)
    except ValueError as e:
        raise PackError("%s is not valid JSON: %s" % (path, e))
    if lock.get("format") != LOCK_FORMAT:
        raise PackError("%s: unknown format %r" % (path, lock.get("format")))
    return lock


def build_lock(pack, base_dir, fetch=None, fetch_rp=None):
    """Resolve every mod to a file, read it, check it against the pack, pin hashes.

    fetch(url, dest_dir) -> path is used for url-only entries (optional).
    """
    lock = {"format": LOCK_FORMAT, "pack": pack["pack"], "version": pack["version"],
            "minecraft": pack["minecraft"], "arbor": pack["arbor"]}
    if pack.get("whatsnew"):
        lock["whatsnew"] = pack["whatsnew"]
    for side in SIDES:
        entries, infos = [], []
        for m in pack.get(side, []):
            path = os.path.join(base_dir, m["file"]) if m.get("file") else None
            if path is None or not os.path.isfile(path):
                if m.get("url") and fetch:
                    path = fetch(m["url"], base_dir)
                else:
                    raise PackError("%s mod %s: file %s not found" % (side, m["id"], m.get("file")))
            info = jarinfo.read_jar(path)
            if info["id"] != m["id"]:
                raise PackError("%s mod %s: the jar says id %s" % (side, m["id"], info["id"]))
            if info["version"] != m["version"]:
                raise PackError("%s mod %s: pack says %s, the jar says %s"
                                % (side, m["id"], m["version"], info["version"]))
            e = {"id": info["id"], "version": info["version"], "sha256": info["sha256"],
                 "size": info["size"], "file": os.path.relpath(path, base_dir).replace(os.sep, "/")}
            if m.get("url"):
                e["url"] = m["url"]
            entries.append(e)
            infos.append(dict(info, file=e["file"]))
        entries.sort(key=lambda e: e["id"])
        lock[side] = entries
        lock[side + "_fingerprint"] = of_infos(infos)
    if pack.get("resource_pack"):
        from . import resourcepack as rpk
        lock["resource_pack"] = rpk.build_lock_entry(pack["resource_pack"], pack["pack"], base_dir, fetch_rp)
    if pack.get("config"):
        from . import config as cfg
        lock["config"] = cfg.normalize(pack["config"])
        jars = [os.path.join(base_dir, e["file"]) for side in SIDES for e in lock[side]]
        lock["config_scopes"] = {}
        for mod, key, _v, kind in cfg.scope_report(lock["config"], jars):
            lock["config_scopes"].setdefault(mod, {})[key] = kind
    return lock


def entries_of(lock, side):
    return [(e["id"], e["version"], e["sha256"]) for e in lock.get(side, [])]
