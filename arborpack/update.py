"""Update client: check a feed, stage hash-verified jars, apply with a backup.

Rules: never downgrade, never switch to another pack, never delete (replaced and extra jars are moved to
mods-disabled/<time>/), a full copy of mods/ goes to mods-backup/<time>/ first, and any failure restores it.
Nothing is applied while a stage is incomplete. Call apply only when the game is closed.
"""
import datetime
import glob
import hashlib
import json
import os
import shutil
import tempfile

from . import feed as feedmod
from . import jarinfo
from .diff import diff_sets
from .fingerprint import dedupe_by_id, fingerprint, of_infos
from .packfile import PackError, atomic_write, dump

RECORD = "pack-installed.json"
PLAN_FORMAT = "arbor-plan/1"

UP_TO_DATE, UPDATE, OFFLINE, OTHER_PACK, NEWER, PROBLEM = (
    "up-to-date", "update", "offline", "other-pack", "newer-than-feed", "problem")


def now_stamp():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def local_infos(game):
    folder = os.path.join(game, "mods")
    if not os.path.isdir(folder):
        return []
    return dedupe_by_id([jarinfo.read_jar(j) for j in sorted(glob.glob(os.path.join(folder, "*.jar")))])


def read_record(game):
    try:
        with open(os.path.join(game, RECORD), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def check(game, feed_loc):
    """Return (state, message, feed, diff). Plain wording, one state per situation."""
    try:
        feed = feedmod.read_feed(feed_loc)
    except PackError as e:
        return PROBLEM, "The update feed has a problem: %s" % e, None, None
    except (OSError, ValueError) as e:
        return OFFLINE, "Could not reach %s (%s). Nothing is wrong; try again later." % (feed_loc, e), None, None
    rec = read_record(game)
    if feed.get("source"):
        feed["pack"] = rec.get("pack", "")      # a server has no pack name: stay on this install's
    if rec.get("pack") and rec["pack"] != feed["pack"]:
        return OTHER_PACK, "This install follows pack %s; the feed is for pack %s. Nothing was changed." % (
            rec["pack"], feed["pack"]), feed, None
    infos = local_infos(game)
    have = [(i["id"], i["version"], i["sha256"]) for i in infos]
    want = [(m["id"], m["version"], m["sha256"]) for m in feed["mods"]]
    d = diff_sets(want, have)
    if of_infos(infos) == feed["fingerprint"]:
        what = "the server's set" if feed.get("source") else "%s %s" % (feed["pack"], feed["version"])
        return UP_TO_DATE, "Up to date: %s (%s)." % (what, feed["fingerprint"]), feed, d
    if feed["version"] and rec.get("version") and feedmod.vkey(rec["version"]) > feedmod.vkey(feed["version"]):
        return NEWER, "This install (%s) is newer than the feed (%s); never downgrading." % (
            rec["version"], feed["version"]), feed, d
    if feed.get("source"):
        return UPDATE, "The server's client mods (%s) differ from yours." % feed["fingerprint"], feed, d
    return UPDATE, "Update available: %s %s -> %s." % (feed["pack"], rec.get("version", "unknown"), feed["version"]), feed, d


def _download_verified(url, dest, sha256, size):
    """Download to a temp file in dest's folder; keep it only if hash and size match."""
    if os.path.exists(dest) and jarinfo.sha256_file(dest) == sha256:
        return False  # resumable: already staged
    data = feedmod.fetch_bytes(url, limit=max(size, 1) + 1 if size else 32 << 20)
    if size and len(data) != size:
        raise PackError("%s: expected %d bytes, got %d" % (url, size, len(data)))
    if hashlib.sha256(data).hexdigest() != sha256:
        raise PackError("%s: the hash does not match the feed; the file was thrown away" % url)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest), prefix=".dl-")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    return True


def _download_any(urls, dest, sha256, size):
    """Try each URL in order (a mirror first, then the server's own endpoint); the hash decides."""
    last = None
    for url in urls:
        try:
            return _download_verified(url, dest, sha256, size)
        except (OSError, PackError) as e:
            last = e
    raise last if isinstance(last, PackError) else PackError("could not download %s: %s" % (urls[-1], last))


def stage(game, feed_loc, feed, d, match_exactly=False):
    """Download what is missing or different into mods-staged/<fp>/ and write plan.json."""
    folder = os.path.join(game, "mods-staged", feed["fingerprint"])
    os.makedirs(folder, exist_ok=True)
    by_id = {m["id"]: m for m in feed["mods"]}
    need = [e[0] for e in d["missing"]] + [a[0] for a, _ in d["other_version"]] + [a[0] for a, _ in d["other_file"]]
    replaced = {a[0]: b for a, b in d["other_version"] + d["other_file"]}
    infos = {i["id"]: i for i in local_infos(game)}
    add, aside = [], []
    for mid in sorted(need):
        m = by_id[mid]
        fname = "%s-%s.jar" % (mid, m["version"])
        _download_any([feedmod.resolve(feed_loc, x) for x in m.get("urls") or [m["url"]]],
                      os.path.join(folder, fname), m["sha256"], m.get("size", 0))
        add.append({"id": mid, "version": m["version"], "sha256": m["sha256"], "file": fname})
        if mid in replaced:
            aside.append(infos[mid]["file"])
    if match_exactly:
        aside += [infos[e[0]]["file"] for e in d["extra"]]
    plan = {"format": PLAN_FORMAT, "pack": feed["pack"], "version": feed["version"],
            "fingerprint": feed["fingerprint"], "match_exactly": match_exactly,
            "add": add, "move_aside": sorted(set(aside))}
    atomic_write(os.path.join(folder, "plan.json"), dump(plan))
    return folder, plan


KEEP_BACKUPS = 5      # the newest five full copies of mods/ (docs/mod-set-sync.md section 4)


def prune_backups(game, keep):
    root = os.path.join(game, "mods-backup")
    sets = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
    for old in sets[:-keep] if keep else sets:
        shutil.rmtree(os.path.join(root, old))


def write_pending(game, fingerprint):
    """The apply-at-launch slot Arbor reads in its premain: one slot, newest wins."""
    atomic_write(os.path.join(game, "mods-staged", "pending.json"),
                 dump({"format": "arbor-pending/1", "fingerprint": fingerprint}))


def apply_plan(game, folder, log=print):
    """Apply a staged plan: backup, move aside, move in, verify, roll back on any failure."""
    with open(os.path.join(folder, "plan.json"), encoding="utf-8") as f:
        plan = json.load(f)
    if plan.get("format") != PLAN_FORMAT:
        raise PackError("unknown plan format %r" % plan.get("format"))
    for a in plan["add"]:
        p = os.path.join(folder, a["file"])
        if not os.path.isfile(p) or jarinfo.sha256_file(p) != a["sha256"]:
            raise PackError("the staged file %s is missing or does not match its hash; nothing was changed" % a["file"])
    mods = os.path.join(game, "mods")
    os.makedirs(mods, exist_ok=True)
    stamp = now_stamp()
    backup = os.path.join(game, "mods-backup", stamp)
    shutil.copytree(mods, backup)
    log("backup: %s" % backup)
    prune_backups(game, KEEP_BACKUPS)
    disabled = os.path.join(game, "mods-disabled", stamp)
    moved_in = []
    try:
        for name in plan["move_aside"]:
            os.makedirs(disabled, exist_ok=True)
            shutil.move(os.path.join(mods, name), os.path.join(disabled, name))
            log("moved aside: %s -> mods-disabled/%s/" % (name, stamp))
        for a in plan["add"]:
            dest = os.path.join(mods, a["file"])
            shutil.copyfile(os.path.join(folder, a["file"]), dest)
            moved_in.append(dest)
            log("installed: %s" % a["file"])
        infos = local_infos(game)
        if plan.get("match_exactly") and of_infos(infos) != plan["fingerprint"]:
            raise PackError("after the change the fingerprint is %s, expected %s" % (of_infos(infos), plan["fingerprint"]))
        have = {i["id"]: i["sha256"] for i in infos}
        for a in plan["add"]:
            if have.get(a["id"]) != a["sha256"]:
                raise PackError("%s is not in place after the change" % a["id"])
    except BaseException as e:
        log("failed (%s); restoring the backup" % e)
        shutil.rmtree(mods)
        shutil.copytree(backup, mods)
        raise
    atomic_write(os.path.join(game, RECORD), dump({"pack": plan["pack"], "version": plan["version"],
                                                    "fingerprint": plan["fingerprint"], "applied": stamp}))
    return backup
