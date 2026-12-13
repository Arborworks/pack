"""pack lint: problems in a pack file (and its lock) worth fixing before publishing.

Findings are (severity, code, where, message). Errors always fail; warnings fail under --strict (for CI).

  L001 error  a private, loopback or link-local address in the pack (a LAN host must never be published)
  L002 warn   a public IP address instead of a name
  L003 warn   an http:// URL (use https; the hash still protects the jar)
  L004 error  schema problems (validate_pack)
  L005 error  a mod has no pinned hash: no lock, or the lock does not list it / has no sha256
  L006 error  the lock is stale: other version or other mod list than the pack file
  L007 warn   a version that is not pinned ("unknown", "latest", a range)
  L008 warn   a jar file name that does not start with the mod id
  L009 warn   a pinned config key that is personal or undeclared (clients keep their own value)
  L010 error  one mod id in both lists with different versions
  L011 error  a resource pack that the lock does not pin (no sha1: the game verifies the pack by it)
"""
import ipaddress
import json
import os
import re

from .packfile import SIDES, validate_pack

IPV4 = re.compile(r"(?<![\d.])(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?![\d.])")
UNPINNED = re.compile(r"^(latest|\*|x|unknown|.*[<>~^*].*)$", re.I)


def _strings(obj, path=""):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _strings(v, "%s.%s" % (path, k) if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _strings(v, "%s[%d]" % (path, i))


def _host_findings(where, text):
    out = []
    bare = [m.group(1) for m in IPV4.finditer(text)]     # in prose a public quad may be a version: only private ones count
    hosts = []
    for m in re.finditer(r"[a-z][a-z0-9+.-]*://(?:[^/@\s]*@)?(\[[0-9a-fA-F:]+\]|[^/:\s?#]+)", text):
        hosts.append(m.group(1).strip("[]"))
    for h in bare:
        try:
            ip = ipaddress.ip_address(h)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local:
            out.append(("error", "L001", where, "private or local address %s" % h))
    for h in hosts:
        lower = h.lower()
        if lower in ("localhost",) or lower.endswith((".local", ".lan", ".internal", ".home.arpa", ".localdomain")):
            out.append(("error", "L001", where, "private host name %s" % h))
            continue
        try:
            ip = ipaddress.ip_address(h)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            out.append(("error", "L001", where, "private or local address %s" % h))
        elif IPV4.fullmatch(h) or ip.version == 6:
            out.append(("warn", "L002", where, "a public IP address (%s); prefer a host name" % h))
    return out


def lint(pack_raw, lock=None):
    f = []
    seen = set()

    def add(x):
        if x not in seen:
            seen.add(x)
            f.append(x)

    for e in validate_pack(pack_raw):
        add(("error", "L004", "pack", e))
    if not isinstance(pack_raw, dict):
        return f
    for where, text in _strings(pack_raw):
        for x in _host_findings(where, text):
            add(x)
        if re.search(r"(?<![A-Za-z0-9+.-])http://", text, re.I):
            add(("warn", "L003", where, "http:// URL: use https"))
    if lock:
        for where, text in _strings(lock):
            if where.split("[")[0].split(".")[0] in ("client", "server", "config", "whatsnew", "resource_pack"):
                for x in _host_findings("lock:" + where, text):
                    add(x)
    ids = {}
    for side in SIDES:
        for i, m in enumerate(pack_raw.get(side, []) if isinstance(pack_raw.get(side), list) else []):
            if not isinstance(m, dict):
                continue
            where = "%s[%d] %s" % (side, i, m.get("id"))
            ids.setdefault(m.get("id"), {})[side] = m.get("version")
            v = m.get("version")
            if isinstance(v, str) and UNPINNED.match(v):
                add(("warn", "L007", where, "version %r is not pinned" % v))
            fn = os.path.basename(m.get("file") or "")
            mid = m.get("id") or ""
            if fn and mid and not fn.lower().startswith(mid.lower().lstrip("~")):
                add(("warn", "L008", where, "file name %s does not start with the mod id %s" % (fn, mid)))
            if lock is None:
                add(("error", "L005", where, "no lock file: nothing pins this jar's hash (run `pack lock`)"))
            else:
                e = next((x for x in lock.get(side, []) if x.get("id") == m.get("id")), None)
                if e is None or not re.match(r"^[0-9a-f]{64}$", str(e.get("sha256", ""))):
                    add(("error", "L005", where, "the lock has no sha256 for it (run `pack lock`)"))
    for mid, sides in ids.items():
        if len(sides) == 2 and len(set(sides.values())) > 1:
            add(("error", "L010", mid, "client has %s, server has %s" % (sides.get("client"), sides.get("server"))))
    if isinstance(pack_raw.get("resource_pack"), dict) and lock is not None:
        if not re.match(r"^[0-9a-f]{40}$", str((lock.get("resource_pack") or {}).get("sha1", ""))):
            add(("error", "L011", "resource_pack", "the lock has no sha1 for the resource pack (run `pack lock`)"))
    if lock is not None:
        if lock.get("version") != pack_raw.get("version"):
            add(("error", "L006", "lock", "the lock is for version %s, the pack says %s" % (lock.get("version"), pack_raw.get("version"))))
        for side in SIDES:
            a = {m.get("id"): m.get("version") for m in pack_raw.get(side, []) if isinstance(m, dict)}
            b = {e["id"]: e["version"] for e in lock.get(side, [])}
            if a != b:
                add(("error", "L006", "lock", "%s list differs from the pack file (run `pack lock`)" % side))
        for mod, keys in (lock.get("config_scopes") or {}).items():
            for key, kind in keys.items():
                if kind in ("personal", "undeclared"):
                    add(("warn", "L009", "config.%s.%s" % (mod, key),
                         "%s key: clients keep their own value, only the server's file is set" % kind))
    return f


def load_for_lint(pack_path, lock_path):
    try:
        with open(pack_path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        return None, None, [("error", "L004", pack_path, "not found")]
    except ValueError as e:
        return None, None, [("error", "L004", pack_path, "not valid JSON: %s" % e)]
    lock = None
    if os.path.isfile(lock_path):
        try:
            with open(lock_path, encoding="utf-8") as fh:
                lock = json.load(fh)
        except ValueError as e:
            return raw, None, [("error", "L006", lock_path, "not valid JSON: %s" % e)]
    return raw, lock, []


def render(findings, strict, color=False):
    def c(code, s):
        return "\033[%sm%s\033[0m" % (code, s) if color else s
    out = []
    for sev, code, where, msg in sorted(findings, key=lambda x: (x[0] != "error", x[1], x[2])):
        out.append("  %s %s %-24s %s" % (c("31", "ERROR") if sev == "error" else c("33", "warn "), code, where, msg))
    errs = sum(1 for x in findings if x[0] == "error")
    warns = len(findings) - errs
    if not findings:
        out.append(c("32", "  clean: nothing to fix"))
    fail = errs or (strict and warns)
    out.append("%d error(s), %d warning(s)%s" % (errs, warns, " (strict: warnings fail)" if strict and warns else ""))
    return "\n".join(out), bool(fail)
