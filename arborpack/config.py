"""Pinned config values: the pack file's `config` field, aligned with Arbor's ConfigScope model.

Arbor (docs/config-scopes.md): a mod declares keys SHARED (the server's value applies in memory while a player
is joined, never written to the player's file) or leaves them PERSONAL. So a pinned value is written only into
the SERVER's `config/<mod id>.properties`; it reaches clients only for keys the mod declared shared. The pack
tool reads the declarations from jar bytecode (`config.declare("volume", ConfigScope.SHARED[, true])`) and says,
per pinned key, which of the two it is. It never writes a player's files.
"""
import datetime
import os
import re
import zipfile

from . import jarinfo
from .classfile import ClassFile, ClassFormatError, invoke_sites
from .packfile import PackError, atomic_write

API = "dev/danielstephenson/arbor/api/"
KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def normalize(config):
    """{mod: {key: scalar}} -> {mod: {key: str}}; raises PackError on anything else."""
    out = {}
    if config is None:
        return out
    if not isinstance(config, dict):
        raise PackError("config must be an object {modId: {key: value}}")
    for mod, kv in config.items():
        if not isinstance(kv, dict):
            raise PackError("config.%s must be an object of key: value" % mod)
        out[mod] = {}
        for k, v in kv.items():
            if not KEY_RE.match(k):
                raise PackError("config.%s: key %r is not allowed (letters, digits, _ . -)" % (mod, k))
            if isinstance(v, bool):
                v = "true" if v else "false"
            elif isinstance(v, (int, float)):
                v = str(v)
            elif not isinstance(v, str) or "\n" in v or "\r" in v:
                raise PackError("config.%s.%s: a one-line string, number or boolean is required" % (mod, k))
            out[mod][k] = v
    return out


def declared(jar_path):
    """-> {key: ("shared"|"personal", needs_restart)} from `ModConfig.declare` calls in the jar."""
    found = {}
    with zipfile.ZipFile(jar_path) as z:
        for name in z.namelist():
            if not name.endswith(".class") or name.startswith(API) or name.startswith("META-INF/"):
                continue
            try:
                cf = ClassFile(z.read(name))
            except (ClassFormatError, IndexError, ValueError):
                continue
            for _, consts, (owner, mname, _d) in invoke_sites(cf, statics=True):
                if owner != API + "ModConfig" or mname != "declare":
                    continue
                strs = [c for c in consts if isinstance(c, str)]
                scopes = [c for c in consts if isinstance(c, tuple) and c[1] == API + "ConfigScope"]
                if not strs or not scopes:
                    continue
                ints = [c for c in consts if isinstance(c, int)]
                found[strs[-1]] = (scopes[-1][2].lower(), bool(ints and ints[-1] == 1))
    return found


def scope_report(config, jar_paths):
    """For each pinned key: shared / shared+restart / personal / undeclared, by the mod's own declarations."""
    decl = {}
    for p in jar_paths:
        info = jarinfo.read_jar(p)
        decl[info["id"]] = declared(p)
    rows = []
    for mod in sorted(config):
        for key in sorted(config[mod]):
            d = decl.get(mod, {}).get(key)
            if mod not in decl:
                kind = "unknown mod"
            elif d is None:
                kind = "undeclared"       # a key never declared is PERSONAL in Arbor
            else:
                kind = d[0] + (" (needs restart)" if d[1] else "")
            rows.append((mod, key, config[mod][key], kind))
    return rows


def read_properties(path):
    """-> ordered list of lines (kept as they are) and {key: index}."""
    if not os.path.isfile(path):
        return [], {}
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    idx = {}
    for i, line in enumerate(lines):
        m = re.match(r"^\s*([^=:\s#!][^=:\s]*)\s*[=:]\s*(.*)$", line)
        if m:
            idx[m.group(1)] = i
    return lines, idx


def current_value(lines, idx, key):
    if key not in idx:
        return None
    return re.match(r"^\s*[^=:\s]+\s*[=:]\s*(.*)$", lines[idx[key]]).group(1).strip()


def check(server_dir, config):
    """-> [(mod, key, wanted, have or None)] for every pinned value that differs in the server's files."""
    diffs = []
    for mod in sorted(config):
        lines, idx = read_properties(os.path.join(server_dir, "config", mod + ".properties"))
        for key, want in sorted(config[mod].items()):
            have = current_value(lines, idx, key)
            if have != want:
                diffs.append((mod, key, want, have))
    return diffs


def apply(server_dir, config, now=None):
    """Write the pinned values into config/<mod>.properties; other lines stay. Returns changed files."""
    stamp = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
    changed = []
    for mod in sorted(config):
        path = os.path.join(server_dir, "config", mod + ".properties")
        lines, idx = read_properties(path)
        touched = False
        for key, want in sorted(config[mod].items()):
            if current_value(lines, idx, key) == want:
                continue
            new = "%s=%s" % (key, want)
            if key in idx:
                lines[idx[key]] = new
            else:
                idx[key] = len(lines)
                lines.append(new)
            touched = True
        if touched:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.isfile(path):
                import shutil
                shutil.copyfile(path, "%s.bak-%s" % (path, stamp))
            atomic_write(path, "\n".join(lines) + "\n")
            changed.append(path)
    return changed
