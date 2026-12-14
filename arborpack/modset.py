"""Read an Arbor server's client mod set from its download endpoint (docs/mod-set-sync.md, sections 3 and 5).

GET http://<host>:<port>/modset.txt gives the `arbor-modset 1` message; GET /mods/<sha256>.jar gives a jar by hash.
The message is converted to the feed shape the update client already understands. Nothing the server says is
trusted: every record is validated, the fingerprint is recomputed from the mod lines, and every jar is checked
against its hash before it is kept.
"""
import re
import urllib.parse

from . import feed as feedmod
from .fingerprint import fingerprint
from .packfile import PackError

SCHEME = "modset://"
MAX_MODS = 512
MAX_JAR = 32 << 20
ID_RE = re.compile(r"^(~[A-Za-z0-9._ -]{1,80}|[a-z0-9_-]{1,64})$")
HEX = re.compile(r"^[0-9a-f]{64}$")


def parse_message(text, base):
    """-> feed dict. `base` is http://host:port (the endpoint the message came from)."""
    lines = text.replace("\r", "").split("\n")
    if not lines or lines[0].strip() != "arbor-modset 1":
        raise PackError("not an arbor-modset 1 message")
    fp, policy, http, mods = None, "warn", None, []
    for line in lines[1:]:
        parts = line.split(" ")
        kind = parts[0]
        if kind == "fp" and len(parts) >= 2:
            fp = parts[1]
        elif kind == "policy" and len(parts) >= 2:
            policy = parts[1]
        elif kind == "http" and len(parts) >= 2:
            http = parts[1]
        elif kind == "mod":
            if len(parts) < 5:
                raise PackError("bad mod line: %r" % line[:80])
            mid, ver, sha, size = parts[1:5]
            if not ID_RE.match(mid) or not ver or not HEX.match(sha) or not size.isdigit():
                raise PackError("bad mod line: %r" % line[:80])
            if int(size) > MAX_JAR:
                raise PackError("mod %s is larger than the %d MB limit" % (mid, MAX_JAR >> 20))
            mods.append({"id": mid, "version": ver, "sha256": sha, "size": int(size),
                         "mirror": urllib.parse.unquote(parts[5]) if len(parts) > 5 and parts[5] else None})
        # unknown record kinds are ignored (the spec's extension point)
    if not fp or not re.match(r"^[0-9a-f]{12}$", fp):
        raise PackError("the message has no valid fingerprint")
    if len(mods) > MAX_MODS:
        raise PackError("more than %d mods" % MAX_MODS)
    if len({m["id"] for m in mods}) != len(mods):
        raise PackError("the message lists a mod id twice")
    calc = fingerprint((m["id"], m["version"], m["sha256"]) for m in mods)
    if calc != fp:
        raise PackError("the server's fingerprint %s does not match its own mod list (%s); refusing it" % (fp, calc))
    root = base
    if http:
        if http.startswith(":") and http[1:].isdigit():
            root = re.sub(r":\d+$", "", base) + http
        elif http.startswith(("http://", "https://")):
            root = http.rstrip("/")
        else:
            raise PackError("bad http line: %r" % http[:80])
    out = []
    for m in mods:
        urls = []
        if m["mirror"] and m["mirror"].startswith(("https://", "http://")):
            urls.append(m["mirror"])
        urls.append("%s/mods/%s.jar" % (root, m["sha256"]))
        out.append({"id": m["id"], "version": m["version"], "sha256": m["sha256"], "size": m["size"],
                    "url": urls[0], "urls": urls})
    return {"format": feedmod.FEED_FORMAT, "pack": "", "version": "", "fingerprint": fp, "whatsnew": "",
            "policy": policy, "mods": out, "source": base}


def endpoint(target):
    """'host:port' (or http://host:port) -> base URL."""
    t = target[len(SCHEME):] if target.startswith(SCHEME) else target
    if "://" not in t:
        t = "http://" + t
    p = urllib.parse.urlparse(t)
    if not p.hostname or not p.port:
        raise PackError("give the server's download endpoint as host:port (modsync.http-port)")
    return "%s://%s:%d" % (p.scheme, p.hostname, p.port)


def read(target):
    base = endpoint(target)
    try:
        data = feedmod.fetch_bytes(base + "/modset.txt", limit=1 << 20)
    except OSError as e:
        raise
    return parse_message(data.decode("utf-8", "replace"), base)
