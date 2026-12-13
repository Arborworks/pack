"""The `pack` command line: init / add / lock / verify / diff / fingerprint (more in later modules)."""
import argparse
import glob
import os
import shutil
import sys

from . import __version__, jarinfo
from .diff import diff_sets, is_same, render
from .fingerprint import of_infos
from .packfile import (LOCK_NAME, PACK_NAME, SIDES, PackError, atomic_write, build_lock,
                       dump, entries_of, load_lock, load_pack, new_pack)

COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR") or bool(os.environ.get("PACK_COLOR"))


def c(code, s):
    return "\033[%sm%s\033[0m" % (code, s) if COLOR else s


def paths(args):
    base = os.path.abspath(args.dir)
    return base, os.path.join(base, PACK_NAME), os.path.join(base, LOCK_NAME)


def cmd_init(a):
    base, pf, _ = paths(a)
    if os.path.exists(pf):
        raise PackError("%s already exists" % pf)
    os.makedirs(os.path.join(base, "mods"), exist_ok=True)
    p = new_pack(a.name, a.minecraft, a.arbor)
    atomic_write(pf, dump(p))
    print("created %s (pack %s, Minecraft %s, Arbor %s)" % (PACK_NAME, a.name, a.minecraft, a.arbor))
    return 0


def cmd_add(a):
    base, pf, _ = paths(a)
    p = load_pack(pf)
    for jar in a.jars:
        info = jarinfo.read_jar(jar)
        dest_rel = "mods/" + info["file"]
        dest = os.path.join(base, dest_rel)
        if os.path.abspath(jar) != dest:
            if os.path.exists(dest) and jarinfo.sha256_file(dest) != info["sha256"]:
                raise PackError("%s exists with other bytes; remove it first" % dest_rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(jar, dest)
        entry = {"id": info["id"], "version": info["version"], "file": dest_rel}
        if a.url:
            entry["url"] = a.url
        lst = p[a.side]
        old = [m for m in lst if m["id"] == info["id"]]
        if old:
            lst.remove(old[0])
            verb = "updated %s %s -> %s" % (info["id"], old[0]["version"], info["version"])
        else:
            verb = "added %s %s" % (info["id"], info["version"])
        lst.append(entry)
        lst.sort(key=lambda m: m["id"])
        print("%s (%s side)" % (verb, a.side))
    if a.dry_run:
        print("dry run: nothing written")
    else:
        atomic_write(pf, dump(p))
    return 0


def cmd_lock(a):
    base, pf, lf = paths(a)
    p = load_pack(pf)
    lock = build_lock(p, base)
    if a.dry_run:
        print("dry run: would write %s" % LOCK_NAME)
    else:
        atomic_write(lf, dump(lock))
    for side in SIDES:
        print("%s: %d mod(s), fingerprint %s" % (side, len(lock[side]), c("1", lock[side + "_fingerprint"])))
    return 0


def verify_problems(base, lock):
    probs = []
    for side in SIDES:
        for e in lock.get(side, []):
            path = os.path.join(base, e["file"])
            if not os.path.isfile(path):
                probs.append("%s: %s is missing" % (side, e["file"]))
            elif jarinfo.sha256_file(path) != e["sha256"]:
                probs.append("%s: %s has other bytes than the lock (DRIFT)" % (side, e["file"]))
    return probs


def cmd_verify(a):
    base, pf, lf = paths(a)
    p = load_pack(pf)
    lock = load_lock(lf)
    probs = verify_problems(base, lock)
    if lock["version"] != p["version"]:
        probs.append("the lock is for version %s, the pack says %s (run `pack lock`)"
                     % (lock["version"], p["version"]))
    for side in SIDES:
        have = {m["id"]: m["version"] for m in p[side]}
        locked = {e["id"]: e["version"] for e in lock[side]}
        if have != locked:
            probs.append("%s list differs from the lock (run `pack lock`)" % side)
    for side in SIDES:
        for e in lock[side]:
            ok = not any(e["file"] in x for x in probs)
            print("  %s %-8s %s %s" % (c("32", "OK   ") if ok else c("31", "DRIFT"), side, e["id"], e["version"]))
    for pr in probs:
        print(c("31", "problem: ") + pr)
    print("%s: %s" % (lock["pack"], c("32", "verified") if not probs else c("31", "%d problem(s)" % len(probs))))
    return 1 if probs else 0


def folder_infos(folder):
    jars = sorted(glob.glob(os.path.join(folder, "*.jar")))
    return [jarinfo.read_jar(j) for j in jars]


def cmd_diff(a):
    """Compare the pack's client set with a mods folder (or another lock file)."""
    base, pf, lf = paths(a)
    lock = load_lock(lf)
    want = entries_of(lock, a.side)
    if os.path.isdir(a.other):
        from .fingerprint import dedupe_by_id
        infos = dedupe_by_id(folder_infos(a.other))
        have = [(i["id"], i["version"], i["sha256"]) for i in infos]
        label = a.other
    else:
        have = entries_of(load_lock(a.other), a.side)
        label = a.other
    d = diff_sets(want, have)
    print("pack %s (%s) vs %s" % (lock["pack"], lock[a.side + "_fingerprint"], label))
    print(render(d, COLOR))
    return 0 if is_same(d) else 2


def cmd_fingerprint(a):
    from .fingerprint import dedupe_by_id
    infos = dedupe_by_id(folder_infos(a.folder))
    print("%s  (%d mod(s))" % (c("1", of_infos(infos)), len(infos)))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="pack", description="Pack files and tools for Arbor mod sets.")
    ap.add_argument("--version", action="version", version="pack " + __version__)
    ap.add_argument("-C", "--dir", default=".", help="the pack folder (default: here)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init", help="create arbor-pack.json")
    s.add_argument("name")
    s.add_argument("--minecraft", default="26.3")
    s.add_argument("--arbor", default="0.7.0")
    s.set_defaults(fn=cmd_init)
    s = sub.add_parser("add", help="add or update a mod jar")
    s.add_argument("jars", nargs="+")
    s.add_argument("--side", choices=SIDES, default="server")
    s.add_argument("--url", help="published download URL (mirror) for this mod")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_add)
    s = sub.add_parser("lock", help="pin sha256 and fingerprints into arbor-pack.lock.json")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_lock)
    s = sub.add_parser("verify", help="check the files against the lock")
    s.set_defaults(fn=cmd_verify)
    s = sub.add_parser("diff", help="compare the locked set with a mods folder or another lock")
    s.add_argument("other")
    s.add_argument("--side", choices=SIDES, default="client")
    s.set_defaults(fn=cmd_diff)
    s = sub.add_parser("fingerprint", help="arbor-fp1 of a folder of jars")
    s.add_argument("folder")
    s.set_defaults(fn=cmd_fingerprint)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (PackError, jarinfo.JarError) as e:
        print(c("31", "error: ") + str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
