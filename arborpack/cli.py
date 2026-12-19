"""The `pack` command line: init / add / lock / verify / diff / fingerprint (more in later modules)."""
import argparse
import glob
import os
import shutil
import sys
import tempfile

from . import __version__, jarinfo
from .diff import diff_sets, is_same, render
from .fingerprint import of_infos
from .cli_support import verify_problems
from .packfile import (LOCK_NAME, PACK_NAME, SIDES, PackError, atomic_write, build_lock,
                       dump, entries_of, load_lock, load_pack, new_pack)

COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR") or bool(os.environ.get("PACK_COLOR"))


def c(code, s):
    return "\033[%sm%s\033[0m" % (code, s) if COLOR else s


def paths(args):
    base = os.path.abspath(args.dir)
    return base, os.path.join(base, PACK_NAME), os.path.join(base, LOCK_NAME)


def fetch_to_temp(url, limit):
    """Download a url-only resource pack once, to hash it (the temp file is removed by the caller)."""
    from . import feed as feedmod
    try:
        data = feedmod.fetch_bytes(url, limit=limit, timeout=60)
    except OSError as e:
        raise PackError("could not download %s to hash it: %s" % (url, e))
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return tmp


def cmd_init(a):
    base, pf, _ = paths(a)
    if os.path.exists(pf):
        raise PackError("%s already exists; edit it, or run `pack init` in an empty folder" % pf)
    if a.dry_run:
        print("dry run: would create %s (pack %s, Minecraft %s, Arbor %s)" % (PACK_NAME, a.name, a.minecraft, a.arbor))
        return 0
    os.makedirs(os.path.join(base, "mods"), exist_ok=True)
    p = new_pack(a.name, a.minecraft, a.arbor)
    atomic_write(pf, dump(p))
    print("created %s (pack %s, Minecraft %s, Arbor %s)" % (PACK_NAME, a.name, a.minecraft, a.arbor))
    print("next: `pack add <mod.jar> [--side client|server]` for each mod, then `pack lock`")
    return 0


def cmd_add(a):
    base, pf, _ = paths(a)
    p = load_pack(pf)
    copies = {}      # dest -> (jar, sha256); copied only after every jar was read and checked
    for jar in a.jars:
        info = jarinfo.read_jar(jar)
        dest_rel = "mods/" + info["file"]
        dest = os.path.join(base, dest_rel)
        if os.path.abspath(jar) != dest:
            if os.path.exists(dest) and jarinfo.sha256_file(dest) != info["sha256"]:
                raise PackError("%s exists with other bytes; remove it first" % dest_rel)
            for other, (_, sha) in copies.items():      # Windows and macOS see A.jar and a.jar as one file
                if other.lower() == dest.lower() and sha != info["sha256"]:
                    raise PackError("two of the jars are named %s but have other bytes; rename one" % info["file"])
            copies[dest] = (jar, info["sha256"])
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
        for dest, (jar, _) in copies.items():
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(jar, dest)
        atomic_write(pf, dump(p))
    return 0


def cmd_lock(a):
    base, pf, lf = paths(a)
    p = load_pack(pf)
    lock = build_lock(p, base, fetch_rp=fetch_to_temp)
    if a.dry_run:
        print("dry run: would write %s" % LOCK_NAME)
    else:
        atomic_write(lf, dump(lock))
    for side in SIDES:
        print("%s: %d mod(s), fingerprint %s" % (side, len(lock[side]), c("1", lock[side + "_fingerprint"])))
    if lock.get("resource_pack"):
        rp = lock["resource_pack"]
        print("resource pack: sha1 %s, %d bytes, id %s%s" % (c("1", rp["sha1"]), rp["size"], rp["id"],
                                                          ", required" if rp["required"] else ""))
    return 0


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
    if lock.get("resource_pack"):
        rp_ok = not any("resource pack" in x for x in probs)
        print("  %s %-8s %s" % (c("32", "OK   ") if rp_ok else c("31", "DRIFT"), "resource", "pack " + lock["resource_pack"]["sha1"][:12]
                                + ("" if lock["resource_pack"].get("file") else " (url only: hash taken from the lock)")))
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
    if not os.path.exists(a.other):
        raise PackError("%s is neither a mods folder nor a lock file" % a.other)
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


def cmd_publish(a):
    from . import feed
    base, pf, lf = paths(a)
    lock = load_lock(lf)
    if a.dry_run:
        with tempfile.TemporaryDirectory() as tmp:      # the real checks and feed, thrown away afterwards
            f = feed.publish(base, lock, tmp, a.base_url)
        print("dry run: would publish %s %s to %s (fingerprint %s, %d mod(s))"
              % (f["pack"], f["version"], a.out, f["fingerprint"], len(f["mods"])))
        return 0
    f = feed.publish(base, lock, os.path.abspath(a.out), a.base_url)
    print("published %s %s to %s" % (f["pack"], f["version"], a.out))
    print("  latest.json  fingerprint %s, %d mod(s)" % (c("1", f["fingerprint"]), len(f["mods"])))
    print("  upload the folder to any static host (object storage, GitHub Pages, a release); "
          "players point `pack update` at latest.json")
    return 0


def cmd_bundle(a):
    from . import bundle, feed as feedmod
    out = os.path.abspath(a.out)
    with tempfile.TemporaryDirectory() as tmp:
        base, pf, lf = paths(a)
        feedmod.publish(base, load_lock(lf), tmp, "")
        if a.dry_run:
            trial = os.path.join(tmp, "bundle.zip")
            f, n = bundle.make_bundle(tmp, trial)
            print("dry run: would write bundle %s: %s %s, %d file(s), %d bytes"
                  % (a.out, f["pack"], f["version"], n, os.path.getsize(trial)))
            return 0
        f, n = bundle.make_bundle(tmp, out)
    print("bundle %s: %s %s, %d file(s), %d bytes" % (a.out, f["pack"], f["version"], n, os.path.getsize(out)))
    print("  share the one file (USB stick, chat, LAN share); players run `pack update --from-bundle %s --game <dir>`"
          % os.path.basename(a.out))
    return 0


def cmd_serve(a):
    from . import bundle
    folder = os.path.abspath(a.folder)
    if not os.path.isfile(os.path.join(folder, "latest.json")):
        raise PackError("%s has no latest.json; point `pack serve` at the folder `pack publish` wrote" % a.folder)
    try:
        srv = bundle.serve(folder, a.bind, a.port)
    except (OSError, OverflowError) as e:
        raise PackError("cannot listen on %s:%s (%s); the port may be in use, try --port <other>" % (a.bind, a.port, e))
    where = "this machine only" if a.bind in ("127.0.0.1", "localhost") else "everyone who can reach %s" % a.bind
    print("serving %s on http://%s:%d/latest.json (read only; %s)" % (a.folder, a.bind, a.port, where))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    return 0


def cmd_update(a):
    from . import update
    game = os.path.abspath(a.game)
    cleanup = None
    if a.from_bundle:
        from . import bundle
        cleanup = bundle.extract_bundle(a.from_bundle)
        a.feed = os.path.join(cleanup, "latest.json")
        print("bundle checked: every file matches SHA256SUMS")
    elif a.from_server:
        from . import modset
        a.feed = modset.SCHEME + a.from_server
    elif not a.feed:
        raise PackError("give a feed (URL or path of latest.json), --from-server host:port or --from-bundle")
    try:
        return _update(a, game)
    finally:
        if cleanup:
            shutil.rmtree(cleanup, ignore_errors=True)


def _update(a, game):
    from . import update
    state, msg, feed, d = update.check(game, a.feed)
    colors = {update.UP_TO_DATE: "32", update.UPDATE: "33", update.OFFLINE: "36"}
    print(c(colors.get(state, "31"), msg))
    if state == update.UPDATE:
        print(render(d, COLOR))
    if state != update.UPDATE:
        return 0 if state in (update.UP_TO_DATE, update.NEWER, update.OFFLINE) else 1
    if feed.get("whatsnew"):
        print("what is new: " + feed["whatsnew"])
    if a.dry_run or not (a.stage or a.apply or a.for_launch):
        print("check only: add --stage to download, --apply to also install (game closed)")
        return 0
    folder, plan = update.stage(game, a.feed, feed, d, a.match_exactly)
    print("staged %d jar(s) in %s" % (len(plan["add"]), folder))
    if a.for_launch:
        update.write_pending(game, feed["fingerprint"])
        print(c("32", "Arbor will apply this at the next launch (mods-staged/pending.json); nothing in mods/ changed yet."))
    if a.apply:
        update.apply_plan(game, folder)
        print(c("32", "applied. The old set is in mods-backup/; replaced jars are in mods-disabled/."))
    return 0


def cmd_clash(a):
    from . import clash
    if a.folder:
        res = clash.check_folder(a.folder)
    else:
        base, pf, lf = paths(a)
        lock = load_lock(lf)
        res = clash.check_jars([os.path.join(base, e["file"]) for s_ in SIDES for e in lock[s_]
                                if s_ in a.sides])
    print(clash.render(res, COLOR))
    return 1 if any(p["severity"] == "error" for p in res["problems"]) else 0


def cmd_profile(a):
    from . import profiles, update
    root = os.path.abspath(a.root)
    if a.action == "list":
        rows = profiles.list_profiles(root, a.launcher)
        if not rows:
            print("no profiles under %s" % root)
        for n, game, live, rec in rows:
            print("  %-14s %-10s %2d mod(s)  %s" % (n, rec.get("pack", "-") + " " + rec.get("version", ""),
                                                  profiles.mod_count(game), c("32", "in launcher") if live else c("33", "not in launcher")))
        return 0
    if a.action in ("create", "remove") and not a.name:
        raise PackError("give the profile a name: `pack profile %s <name>`" % a.action)
    if not a.launcher_closed and not a.dry_run and a.action in ("create", "remove"):
        raise PackError("close the Minecraft Launcher first (it rewrites launcher_profiles.json), then add --launcher-closed")
    if a.action == "create":
        base, pf, lf = paths(a)
        lock = load_lock(lf) if (a.from_lock or not a.from_feed) and os.path.exists(lf) else None
        if not a.agent_jar:
            raise PackError("--agent-jar is required (the arbor-agent.jar the profile should launch with)")
        game, key = profiles.create(a.name, root, a.launcher, a.agent_jar, lock=lock, lock_dir=base,
                                    dry_run=a.dry_run)
        if a.dry_run:
            print("dry run: would create profile %s: %s (launcher installation: Arbor: %s, key %s)"
                  % (a.name, game, a.name, key))
            if lock:
                print("  would copy %d mod(s) from the lock" % len(lock["client"]))
            if a.from_feed:
                st, msg, feed, d = update.check(game, a.from_feed)
                if st == update.UPDATE:
                    print("  would install %s %s: %d mod(s)" % (feed["pack"], feed["version"], len(feed["mods"])))
                else:
                    print("  " + msg)
            return 0
        print("created profile %s: %s" % (c("1", a.name), game))
        if a.from_feed:
            st, msg, feed, d = update.check(game, a.from_feed)
            print(msg)
            if st == update.UPDATE:
                folder, plan = update.stage(game, a.from_feed, feed, d)
                update.apply_plan(game, folder, log=lambda m: None)
                print("matched %s %s: %d mod(s) installed" % (feed["pack"], feed["version"], len(plan["add"])))
        print("launcher installation: Arbor: %s (key %s)" % (a.name, key))
    else:
        dest = profiles.remove(a.name, root, a.launcher, dry_run=a.dry_run)
        if a.dry_run:
            print("dry run: would remove %s from the launcher and move its folder to %s" % (a.name, dest))
            return 0
        print("removed %s from the launcher; its folder was moved to %s (nothing deleted)" % (a.name, dest))
    return 0


def cmd_doctor(a):
    import json
    import shutil
    from . import doctor, update
    folder = a.folder
    if not os.path.isdir(folder):
        raise PackError("%s is not a folder" % folder)
    res = doctor.check_folder(folder, a.against)
    print(doctor.render(res, COLOR))
    if a.dry_run:
        if a.json:
            print("dry run: would write %s" % a.json)
        if a.disable_broken:
            for e in res["broken"]:
                print("dry run: would move %s to mods-disabled/" % e["file"])
        return 2 if res["broken"] else 0
    if a.json:
        atomic_write(a.json, json.dumps(res, indent=2) + "\n")
        print("wrote %s" % a.json)
    if res["broken"] and a.disable_broken:
        dest = os.path.join(os.path.dirname(os.path.abspath(folder)), "mods-disabled", update.now_stamp())
        os.makedirs(dest, exist_ok=True)
        for e in res["broken"]:
            shutil.move(os.path.join(folder, e["file"]), os.path.join(dest, e["file"]))
        print("moved %d broken mod(s) to %s (not deleted; move them back to re-enable)" % (len(res["broken"]), dest))
    return 2 if res["broken"] else 0


def cmd_config(a):
    from . import config as cfg
    base, pf, lf = paths(a)
    lock = load_lock(lf)
    pins = lock.get("config", {})
    if not pins:
        print("the pack pins no config values (add a \"config\" object to arbor-pack.json and run `pack lock`)")
        return 0
    if a.action == "scopes":
        jars = [os.path.join(base, e["file"]) for s_ in SIDES for e in lock[s_]]
        for mod, key, val, kind in cfg.scope_report(pins, jars):
            note = {"personal": "clients keep their own value", "undeclared": "personal in Arbor: clients keep their own value",
                    "unknown mod": "no such mod in the pack"}.get(kind, "")
            col = "32" if kind.startswith("shared") else "33"
            print("  %-12s %-12s = %-10s %s  %s" % (mod, key, val, c(col, kind), note))
        return 0
    sd = os.path.abspath(a.server)
    if a.action == "check":
        diffs = cfg.check(sd, pins)
        for mod, key, want, have in diffs:
            print("  %s %s.%s: pack says %s, server file has %s" % (c("33", "DIFF"), mod, key, want, have if have is not None else "(not set)"))
        print(c("32", "server config matches the pack") if not diffs else "%d value(s) differ; run `pack config apply`" % len(diffs))
        return 1 if diffs else 0
    if a.dry_run:
        for mod, key, want, have in cfg.check(sd, pins):
            print("  would set %s.%s = %s (now %s)" % (mod, key, want, have if have is not None else "(not set)"))
        print("dry run: nothing written")
        return 0
    changed = cfg.apply(sd, pins)
    for p in changed:
        print("wrote %s (the old file is kept as %s.bak-<time>)" % (os.path.relpath(p, sd), os.path.basename(p)))
    print(c("32", "done") if changed else "nothing to change")
    return 0


def cmd_lint(a):
    import json
    from . import lint
    base, pf, lf = paths(a)
    raw, lock, early = lint.load_for_lint(pf, lf)
    findings = early or lint.lint(raw, lock)
    text, fail = lint.render(findings, a.strict, COLOR)
    print(text)
    if a.json:
        atomic_write(a.json, json.dumps([dict(zip(("severity", "code", "where", "message"), x)) for x in findings], indent=2) + "\n")
    return 1 if fail else 0


def cmd_resourcepack(a):
    from . import resourcepack
    base, pf, lf = paths(a)
    lock = load_lock(lf)
    rp = lock.get("resource_pack")
    if not rp:
        raise PackError("the pack has no resource_pack (add one to arbor-pack.json and run `pack lock`)")
    rp = dict(rp)
    if a.url:
        rp["url"] = a.url
    elif not rp.get("url") and a.base_url:
        rp["url"] = a.base_url.rstrip("/") + "/resourcepack/%s.zip" % rp["sha1"]
    props = resourcepack.properties(rp)
    if a.action == "props":
        for k, v in props:
            print("%s=%s" % (k, v))
        return 0
    changed = resourcepack.apply_properties(os.path.abspath(a.server), rp, dry_run=a.dry_run)
    if changed and a.dry_run:
        print("dry run: would set %s in server.properties" % ", ".join(changed))
    elif changed:
        print("server.properties: set %s (the old file is kept as server.properties.bak-<time>)" % ", ".join(changed))
        print("restart the server for it to take effect; players are asked to download it on joining")
    else:
        print("server.properties already matches the pack")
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
    s.add_argument("--dry-run", action="store_true", help="show what would be created, write nothing")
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
    s = sub.add_parser("publish", help="write a static update feed (latest.json + jars by hash)")
    s.add_argument("out")
    s.add_argument("--base-url", default="", help="where the folder will be served (default: relative URLs)")
    s.add_argument("--dry-run", action="store_true", help="check and show what would be published, write nothing")
    s.set_defaults(fn=cmd_publish)
    s = sub.add_parser("bundle", help="one zip with the feed and jars, for offline or LAN sharing")
    s.add_argument("out")
    s.add_argument("--dry-run", action="store_true", help="check and show what would be bundled, write nothing")
    s.set_defaults(fn=cmd_bundle)
    s = sub.add_parser("serve", help="share a published feed folder read-only over HTTP (LAN)")
    s.add_argument("folder")
    s.add_argument("--bind", default="127.0.0.1", help="address to listen on (use 0.0.0.0 or a LAN address to share)")
    s.add_argument("--port", type=int, default=25850)
    s.set_defaults(fn=cmd_serve)
    s = sub.add_parser("update", help="check a feed; --stage downloads, --apply installs (game closed)")
    s.add_argument("feed", nargs="?", help="URL or path of latest.json")
    s.add_argument("--from-server", metavar="HOST:PORT",
                   help="a server's own download endpoint (modsync.http-port): match its client mod set")
    s.add_argument("--from-bundle", help="a bundle zip made by `pack bundle` (offline sharing)")
    s.add_argument("--game", default=".", help="the game folder that holds mods/")
    s.add_argument("--stage", action="store_true")
    s.add_argument("--apply", action="store_true")
    s.add_argument("--for-launch", action="store_true",
                   help="stage, then leave the apply to Arbor at the next launch (writes mods-staged/pending.json)")
    s.add_argument("--match-exactly", action="store_true", help="also move mods the pack does not list aside")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_update)
    s = sub.add_parser("clash", help="find mods that claim the same command, key, channel, item id or class")
    s.add_argument("folder", nargs="?", help="a folder of jars (default: the locked pack)")
    s.add_argument("--sides", nargs="+", choices=SIDES, default=list(SIDES))
    s.set_defaults(fn=cmd_clash)
    s = sub.add_parser("profile", help="one launcher installation per profile: create, list, remove")
    s.add_argument("action", choices=["create", "list", "remove"])
    s.add_argument("name", nargs="?")
    s.add_argument("--root", default="profiles", help="folder that holds the profile game folders")
    s.add_argument("--launcher", default=os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), ".minecraft", "launcher_profiles.json"))
    s.add_argument("--agent-jar")
    s.add_argument("--from-lock", action="store_true", help="copy the locked client jars (default when a lock exists)")
    s.add_argument("--from-feed", help="match a published feed (latest.json) after creating")
    s.add_argument("--launcher-closed", action="store_true", help="confirm the Minecraft Launcher is closed")
    s.add_argument("--dry-run", action="store_true",
                   help="show what create or remove would do, write nothing (the launcher may stay open)")
    s.set_defaults(fn=cmd_profile)
    s = sub.add_parser("doctor", help="which mods use classes or methods a newer/older Arbor or game build lacks")
    s.add_argument("folder", help="a folder of mod jars")
    s.add_argument("--against", nargs="+", required=True, help="reference jar(s): an Arbor API jar, a game jar")
    s.add_argument("--json", help="also write the result (game-update style) to this file")
    s.add_argument("--disable-broken", action="store_true", help="move broken mods to mods-disabled/ (never deletes)")
    s.add_argument("--dry-run", action="store_true", help="show what would be moved or written, change nothing")
    s.set_defaults(fn=cmd_doctor)
    s = sub.add_parser("config", help="pinned config values: scopes / check / apply (server files only)")
    s.add_argument("action", choices=["scopes", "check", "apply"])
    s.add_argument("--server", default=".", help="the server folder that holds config/")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_config)
    s = sub.add_parser("lint", help="check the pack file and lock before publishing (--strict for CI)")
    s.add_argument("--strict", action="store_true", help="warnings fail too")
    s.add_argument("--json", help="also write the findings to this file")
    s.set_defaults(fn=cmd_lint)
    s = sub.add_parser("resourcepack", help="the pack's resource pack: print or write the server.properties lines")
    s.add_argument("action", choices=["props", "apply"])
    s.add_argument("--server", default=".", help="the server folder that holds server.properties")
    s.add_argument("--url", help="the absolute URL players download the pack from")
    s.add_argument("--base-url", default="", help="where the published folder is served (adds resourcepack/<sha1>.zip)")
    s.add_argument("--dry-run", action="store_true", help="show which properties apply would set, write nothing")
    s.set_defaults(fn=cmd_resourcepack)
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
