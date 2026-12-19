"""Resource pack in the pack file, lock and feed, matching how Arbor and the game push it today.

The game (and Arbor, which uses the game's own push) reads four things from server.properties:
  resource-pack=<url>  resource-pack-sha1=<40 hex>  resource-pack-id=<uuid>  require-resource-pack=<bool>
  (+ resource-pack-prompt). The pack file's `resource_pack` object carries the same information:
  {"file": "resourcepacks/x.zip" | "url": "https://...", "required": false, "prompt": "text"}
`pack lock` pins sha1 (what the game verifies), sha256 and size; `pack publish` copies the zip next to the feed as
resourcepack/<sha1>.zip and puts url, sha1, id, required and prompt in latest.json; `pack resourcepack apply` writes
the four properties into a server's server.properties (backup, other lines kept).
"""
import datetime
import hashlib
import os
import re
import shutil
import uuid
import zipfile

from .packfile import PackError, atomic_write

NAMESPACE = uuid.UUID("5d3c8d0e-6b6a-4c52-9d3e-0a8f5a6f1c11")   # fixed: ids derive from (pack, sha1)
MAX_SIZE = 250 << 20                                            # the game's own limit
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")


def validate(rp):
    errs = []
    if not isinstance(rp, dict):
        return ["resource_pack must be an object"]
    if not rp.get("file") and not rp.get("url"):
        errs.append("resource_pack: give a file (path in the pack folder) or a url")
    f = rp.get("file")
    if f and (os.path.isabs(f) or ".." in re.split(r"[\\/]", f)):
        errs.append("resource_pack.file must be a relative path without ..")
    u = rp.get("url")
    if u is not None and not (isinstance(u, str) and u.startswith(("https://", "http://"))):
        errs.append("resource_pack.url must be http(s)")
    if "required" in rp and not isinstance(rp["required"], bool):
        errs.append("resource_pack.required must be true or false")
    pr = rp.get("prompt")
    if pr is not None and (not isinstance(pr, str) or "\n" in pr or len(pr) > 256):
        errs.append("resource_pack.prompt must be one line of at most 256 characters")
    return errs


def hashes(path):
    s1, s256, size = hashlib.sha1(), hashlib.sha256(), 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            s1.update(chunk)
            s256.update(chunk)
            size += len(chunk)
    return s1.hexdigest(), s256.hexdigest(), size


def check_zip(path):
    """Problems the game would hit: not a zip, or no pack.mcmeta at the top."""
    try:
        with zipfile.ZipFile(path) as z:
            if "pack.mcmeta" not in z.namelist():
                return ["%s has no pack.mcmeta at its top level (the game rejects it)" % os.path.basename(path)]
    except zipfile.BadZipFile:
        return ["%s is not a zip file" % os.path.basename(path)]
    return []


def build_lock_entry(rp, pack_name, base_dir, fetch=None):
    """-> lock["resource_pack"]: sha1/sha256/size/id pinned (a url-only pack is downloaded once to hash it)."""
    path = os.path.join(base_dir, rp["file"]) if rp.get("file") else None
    tmp = None
    if path is None or not os.path.isfile(path):
        if rp.get("url") and fetch:
            path = tmp = fetch(rp["url"], MAX_SIZE)
        else:
            raise PackError("resource pack file %s not found" % rp.get("file"))
    try:
        probs = check_zip(path)
        if probs:
            raise PackError(probs[0])
        sha1, sha256, size = hashes(path)
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
    if size > MAX_SIZE:
        raise PackError("the resource pack is larger than 250 MB")
    e = {"sha1": sha1, "sha256": sha256, "size": size,
         "id": str(uuid.uuid5(NAMESPACE, "%s %s" % (pack_name, sha1))),
         "required": bool(rp.get("required", False))}
    if rp.get("file"):
        e["file"] = rp["file"]
    if rp.get("url"):
        e["url"] = rp["url"]
    if rp.get("prompt"):
        e["prompt"] = rp["prompt"]
    return e


def verify_problems(base, entry):
    """Check the local zip (when there is one) against the lock; a url-only pack cannot be checked offline."""
    if not entry.get("file"):
        return []
    path = os.path.join(base, entry["file"])
    if not os.path.isfile(path):
        return ["resource pack %s is missing" % entry["file"]]
    sha1, _, _ = hashes(path)
    if sha1 != entry["sha1"]:
        return ["resource pack %s has other bytes than the lock (DRIFT; the game would refuse it)" % entry["file"]]
    return check_zip(path)


def publish(base, entry, out, base_url=""):
    """Copy the zip to out/resourcepack/<sha1>.zip and return the feed's resource_pack object."""
    prefix = base_url.rstrip("/") + "/" if base_url else ""
    url = entry.get("url")
    if not url:
        dest_dir = os.path.join(out, "resourcepack")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, entry["sha1"] + ".zip")
        if not os.path.exists(dest):
            shutil.copyfile(os.path.join(base, entry["file"]), dest)
        url = prefix + "resourcepack/%s.zip" % entry["sha1"]
    out_rp = {"url": url, "sha1": entry["sha1"], "size": entry["size"], "id": entry["id"],
              "required": entry["required"]}
    if entry.get("prompt"):
        out_rp["prompt"] = entry["prompt"]
    return out_rp


def properties(rp):
    """The server.properties lines for a feed/lock resource pack (url must be absolute)."""
    if not rp.get("url") or "://" not in rp["url"]:
        raise PackError("the pack has no absolute URL yet: give resource_pack.url, publish with --base-url, or pass --url")
    lines = [("resource-pack", rp["url"]), ("resource-pack-sha1", rp["sha1"]), ("resource-pack-id", rp["id"]),
             ("require-resource-pack", "true" if rp.get("required") else "false")]
    if rp.get("prompt"):
        lines.append(("resource-pack-prompt", rp["prompt"]))
    return lines


def apply_properties(server_dir, rp, now=None, dry_run=False):
    """Set the lines in server.properties (other lines kept, one backup, atomic). -> list of changed keys.

    dry_run returns the same list and writes nothing.
    """
    path = os.path.join(server_dir, "server.properties")
    if not os.path.isfile(path):
        raise PackError("%s not found (start the server once first)" % path)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    lines = text.split("\n")
    trailing = lines[-1] == ""
    if trailing:
        lines.pop()
    idx = {}
    for i, line in enumerate(lines):
        m = re.match(r"^([^=#\s][^=]*)=", line)
        if m:
            idx[m.group(1).strip()] = i
    changed = []
    for key, value in properties(rp):
        new = "%s=%s" % (key, value.replace("\\", "\\\\") if key == "resource-pack-prompt" else value)
        if key in idx:
            if lines[idx[key]] != new:
                lines[idx[key]] = new
                changed.append(key)
        else:
            lines.append(new)
            changed.append(key)
    if changed and not dry_run:
        stamp = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
        shutil.copyfile(path, "%s.bak-%s" % (path, stamp))
        atomic_write(path, "\n".join(lines) + "\n")
    return changed
