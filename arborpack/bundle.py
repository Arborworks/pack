"""Offline / LAN sharing: one zip holds a published feed, and a tiny read-only server can share a feed folder.

bundle.zip
  latest.json, arbor-pack.lock.json, mods/<sha256>.jar, SHA256SUMS
Extraction only accepts those names (no path comes from archive text) and verifies every hash.
"""
import hashlib
import http.server
import os
import re
import shutil
import tempfile
import zipfile

from . import feed as feedmod
from .packfile import LOCK_NAME, PackError

ALLOWED = re.compile(r"^(latest\.json|arbor-pack\.lock\.json|SHA256SUMS|mods/[0-9a-f]{64}\.jar)$")
MAX_TOTAL = 512 << 20


def make_bundle(feed_dir, out_zip):
    """Zip a folder written by `pack publish` (its feed is re-read and every file re-hashed first)."""
    feed = feedmod.read_feed(os.path.join(feed_dir, "latest.json"))
    names = ["latest.json", LOCK_NAME]
    sums = []
    for m in feed["mods"]:
        rel = "mods/%s.jar" % m["sha256"]
        p = os.path.join(feed_dir, rel)
        if not os.path.isfile(p) or sha(p) != m["sha256"]:
            raise PackError("%s is missing or does not match the feed" % rel)
        names.append(rel)
    for n in names:
        sums.append("%s  %s" % (sha(os.path.join(feed_dir, n)), n))
    tmp = out_zip + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            z.write(os.path.join(feed_dir, n), n)
        z.writestr("SHA256SUMS", "\n".join(sums) + "\n")
    os.replace(tmp, out_zip)
    return feed, len(names) + 1


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def extract_bundle(zip_path, dest=None):
    """Extract into a new temp folder (or dest); returns the folder. Raises PackError on anything odd."""
    dest = dest or tempfile.mkdtemp(prefix="pack-bundle-")
    try:
        with zipfile.ZipFile(zip_path) as z:
            infos = z.infolist()
            if sum(i.file_size for i in infos) > MAX_TOTAL:
                raise PackError("the bundle is larger than %d MB" % (MAX_TOTAL >> 20))
            for i in infos:
                if i.is_dir():
                    continue
                if not ALLOWED.match(i.filename):
                    raise PackError("the bundle contains an unexpected entry: %r" % i.filename)
                out = os.path.join(dest, *i.filename.split("/"))
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with z.open(i) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
        if not os.path.isfile(os.path.join(dest, "SHA256SUMS")) or not os.path.isfile(os.path.join(dest, "latest.json")):
            raise PackError("not a pack bundle (no latest.json / SHA256SUMS)")
        listed = {}
        for line in open(os.path.join(dest, "SHA256SUMS"), encoding="utf-8").read().splitlines():
            h, _, n = line.partition("  ")
            listed[n] = h
        for n, h in listed.items():
            if not ALLOWED.match(n) or not os.path.isfile(os.path.join(dest, n)) or sha(os.path.join(dest, n)) != h:
                raise PackError("%s does not match SHA256SUMS; the bundle is damaged or was changed" % n)
        feed = feedmod.read_feed(os.path.join(dest, "latest.json"))
        for m in feed["mods"]:
            if "mods/%s.jar" % m["sha256"] not in listed:
                raise PackError("mod %s is not covered by SHA256SUMS" % m["id"])
    except zipfile.BadZipFile:
        shutil.rmtree(dest, ignore_errors=True)
        raise PackError("%s is not a zip file" % zip_path)
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return dest


def serve(folder, host="127.0.0.1", port=25850):
    """A read-only static server for a published feed folder (GET only, no listing)."""
    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=folder, **k)

        def list_directory(self, path):
            self.send_error(404)

        def do_POST(self):
            self.send_error(405)
        do_PUT = do_DELETE = do_POST

        def log_message(self, fmt, *args):
            print("  %s %s" % (self.address_string(), fmt % args))
    return http.server.ThreadingHTTPServer((host, port), H)
