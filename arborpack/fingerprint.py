"""The arbor-fp1 fingerprint (docs/mod-set-sync.md in Arborworks/arbor, section 2)."""
import hashlib


def fingerprint(entries):
    """entries: iterable of (id, version, sha256). Returns the 12-hex code."""
    ordered = sorted(entries, key=lambda e: tuple(p.encode("utf-8") for p in e))
    text = "arbor-fp1" + "".join("\n%s %s %s" % tuple(e) for e in ordered)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def dedupe_by_id(infos):
    """First jar by file name wins for a repeated id (the loader's rule)."""
    seen = {}
    for info in sorted(infos, key=lambda i: i["file"]):
        seen.setdefault(info["id"], info)
    return [seen[k] for k in sorted(seen)]


def of_infos(infos):
    return fingerprint((i["id"], i["version"], i["sha256"]) for i in dedupe_by_id(infos))
