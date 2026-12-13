"""Read an Arbor mod jar: descriptor, hash, size."""
import hashlib
import os
import re
import zipfile

ID_RE = re.compile(r"^[a-z0-9_-]{1,64}$")
VERSION_RE = re.compile(r"^\d+(\.\d+)*(-[0-9A-Za-z.+_-]+)?$")


class JarError(Exception):
    pass


def parse_properties(text):
    """Minimal java.util.Properties reader (key=value or key:value, # and ! comments)."""
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#!":
            continue
        m = re.match(r"([^=:\s]+)\s*[=:]\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_jar(path):
    """Return a dict: id, version, name, requires_arbor, depends, sha256, size, file.

    A jar without a descriptor uses id '~<file stem>' and version 'unknown'
    (the same rule as docs/mod-set-sync.md in Arbor).
    """
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise JarError("%s: not a readable jar (%s)" % (path, e))
    with zf:
        props = {}
        if "arbor-mod.properties" in zf.namelist():
            props = parse_properties(zf.read("arbor-mod.properties").decode("utf-8", "replace"))
    stem = os.path.basename(path)
    if stem.endswith(".jar"):
        stem = stem[:-4]
    mod_id = props.get("id") or "~" + stem
    version = props.get("version") or "unknown"
    return {
        "id": mod_id,
        "version": version,
        "name": props.get("name", mod_id),
        "requires_arbor": props.get("requires-arbor", ""),
        "depends": [d.strip() for d in props.get("depends", "").split(",") if d.strip()],
        "sha256": sha256_file(path),
        "size": os.path.getsize(path),
        "file": os.path.basename(path),
    }
