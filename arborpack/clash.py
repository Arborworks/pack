"""Mod clash checker: two mods claiming the same command, key, channel, item/block id, mod id or class.

Reads jar bytecode only (never runs a mod). A claim is a call of an Arbor API method with a literal
argument, so ids built at run time are not seen; the report says what it can and cannot see.
"""
import glob
import os
import zipfile

from . import jarinfo
from .classfile import ClassFile, ClassFormatError, invoke_sites

API = "dev/danielstephenson/arbor/api/"
# (API interface, method) -> list of (claim kind, which constant, severity)
WATCH = {
    ("Commands", "command"): [("command", 0, "error")],
    ("Commands", "register"): [("command", 0, "error")],
    ("ClientEvents", "registerKey"): [("key id", 0, "error"), ("default key", 2, "warn")],
    ("Network", "onMessageFromPlayer"): [("network channel", 0, "error")],
    ("Network", "onMessageFromServer"): [("network channel", 0, "error")],
    ("Content", "registerItem"): [("item id", 0, "error")],
    ("Content", "registerBlock"): [("block id", 0, "error")],
}


def claims_of_jar(path):
    """-> (info, [(kind, value, severity, class name)], classes set)."""
    info = jarinfo.read_jar(path)
    claims, classes = [], set()
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.endswith(".class") or name.startswith("META-INF/") or name == "module-info.class":
                continue
            if name.startswith(API):
                continue
            classes.add(name[:-6])
            try:
                cf = ClassFile(z.read(name))
            except (ClassFormatError, IndexError, ValueError):
                continue
            for _, consts, (owner, mname, _d) in invoke_sites(cf):
                if not owner.startswith(API):
                    continue
                for kind, idx, sev in WATCH.get((owner[len(API):], mname), []):
                    # strings only: a key given as an int key code is read as its number
                    vals = consts
                    if idx < len(vals) and vals[idx] not in ("", None):
                        v = str(vals[idx])
                        if kind == "command":
                            v = "/" + v.lstrip("/").lower()
                        elif kind == "default key":
                            v = v.lower()
                        claims.append((kind, v, sev, name[:-6].replace("/", ".")))
    return info, claims, classes


def check_jars(paths):
    """Return {"problems": [...], "seen": n claims, "mods": [...]}; problem = dict(severity, kind, value, mods)."""
    infos, by_claim, by_class, by_id = [], {}, {}, {}
    for p in sorted(paths):
        info, claims, classes = claims_of_jar(p)
        infos.append(info)
        by_id.setdefault(info["id"], []).append(info["file"])
        for kind, value, sev, _cls in set(claims):
            by_claim.setdefault((kind, value, sev), {})[info["id"]] = info["file"]
        for c in classes:
            by_class.setdefault(c, set()).add(info["file"])
    problems = []
    for mid, files in sorted(by_id.items()):
        if len(files) > 1:
            problems.append({"severity": "error", "kind": "mod id", "value": mid, "mods": files,
                             "note": "the loader keeps the first jar by file name"})
    for (kind, value, sev), who in sorted(by_claim.items()):
        if len(who) > 1:
            problems.append({"severity": sev, "kind": kind, "value": value, "mods": sorted(who),
                             "note": "players can rebind it" if kind == "default key" else ""})
    shared = {}
    for c, files in by_class.items():
        if len(files) > 1:
            shared.setdefault(tuple(sorted(files)), []).append(c)
    for files, classes in sorted(shared.items()):
        problems.append({"severity": "error", "kind": "class", "value": "%d shared class name(s), e.g. %s"
                         % (len(classes), sorted(classes)[0].replace("/", ".")), "mods": list(files),
                         "note": "all jars share one class loader; the first jar wins"})
    return {"problems": problems, "mods": [i["id"] for i in infos],
            "claims": sum(len(v) for v in by_claim.values())}


def check_folder(folder):
    return check_jars(glob.glob(os.path.join(folder, "*.jar")))


def render(result, color=False):
    def c(code, s):
        return "\033[%sm%s\033[0m" % (code, s) if color else s
    out = ["checked %d mod(s), %d literal claim(s)" % (len(result["mods"]), result["claims"])]
    if not result["problems"]:
        out.append(c("32", "no clashes found"))
    for p in result["problems"]:
        col = "31" if p["severity"] == "error" else "33"
        out.append(c(col, "%-5s %s %s" % (p["severity"].upper(), p["kind"], p["value"])) +
                   "  <- " + ", ".join(p["mods"]) + (("  (%s)" % p["note"]) if p["note"] else ""))
    return "\n".join(out)
