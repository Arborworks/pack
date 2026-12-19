"""Client profiles: one launcher installation per profile, each with its own game folder and mods.

A profile isolates mods, worlds and settings (the game folder is the profile's own). The launcher file is
changed only after a backup, atomically, and only the profile's own entry is touched. A removed profile
keeps its folder (moved to _removed/), so no world is ever deleted.
"""
import datetime
import json
import os
import re
import shutil

from . import jarinfo
from .packfile import PackError, atomic_write

KEY_PREFIX = "arbor-pack-"
AGENT_RE = re.compile(r'("-javaagent:[^"]*arbor-agent\.jar[^"]*"|-javaagent:\S*arbor-agent\.jar\S*)')
DEFAULT_JAVA_ARGS = ("-Xmx2G -XX:+UnlockExperimentalVMOptions -XX:+UseG1GC -XX:G1NewSizePercent=20 "
                     "-XX:G1ReservePercent=20 -XX:MaxGCPauseMillis=50 -XX:G1HeapRegionSize=32M")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,40}$")


def agent_arg(agent_jar, mods_dir):
    """Same shape as dist/arbor-app.ps1: -javaagent:<jar>=<mods>, quoted when it has a space."""
    if '"' in agent_jar + mods_dir or "=" in agent_jar:
        raise PackError("the agent and mods paths cannot contain a quote or '='")
    v = "-javaagent:%s=%s" % (agent_jar, mods_dir)
    return '"%s"' % v if re.search(r"\s", v) else v


def merge_java_args(existing, agent):
    kept = AGENT_RE.sub("", existing or DEFAULT_JAVA_ARGS)
    return (re.sub(r"\s+", " ", kept).strip() + " " + agent).strip()


def key_of(name):
    return KEY_PREFIX + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def load_launcher(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise PackError("No launcher_profiles.json at %s. Open the Minecraft Launcher once, close it, then try again." % path)
    except ValueError as e:
        raise PackError("%s is not valid JSON (%s); left alone" % (path, e))
    if not isinstance(data, dict):
        raise PackError("%s is not a launcher profile file" % path)
    return data


def save_launcher(path, data):
    text = json.dumps(data, indent=2)
    json.loads(text)                      # refuse to write what does not parse back
    pristine = path + ".before-pack"
    if not os.path.exists(pristine):
        shutil.copyfile(path, pristine)
    shutil.copyfile(path, path + ".pack-backup")
    atomic_write(path, text)


def create(name, root, launcher_path, agent_jar, game_version="26.3", lock=None, lock_dir=None,
           java_args=None, now=None, dry_run=False):
    """Make the profile folder, copy the lock's client jars in, add the launcher installation.

    Everything is checked before the first write; dry_run stops after the checks.
    """
    if not NAME_RE.match(name):
        raise PackError("profile names use letters, digits, space, _ . - (max 41)")
    game = os.path.join(os.path.abspath(root), name)
    key = key_of(name)
    data = load_launcher(launcher_path)
    profiles = data.setdefault("profiles", {})
    if key in profiles or os.path.exists(game):
        raise PackError("profile %r already exists" % name)
    mods = os.path.join(game, "mods")
    agent = agent_arg(agent_jar, mods)
    for e in lock["client"] if lock else []:
        src = os.path.join(lock_dir, e["file"])
        if not os.path.isfile(src) or jarinfo.sha256_file(src) != e["sha256"]:
            raise PackError("%s is missing or does not match the lock; profile not created" % e["file"])
    if dry_run:
        return game, key
    os.makedirs(mods)
    record = {"name": name, "key": key}
    if lock:
        for e in lock["client"]:
            shutil.copyfile(os.path.join(lock_dir, e["file"]), os.path.join(mods, os.path.basename(e["file"])))
        record.update(pack=lock["pack"], version=lock["version"], fingerprint=lock["client_fingerprint"])
        game_version = lock["minecraft"]
    atomic_write(os.path.join(game, "profile.json"), json.dumps(record, indent=2) + "\n")
    stamp = (now or datetime.datetime.utcnow()).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    profiles[key] = {"name": "Arbor: " + name, "type": "custom", "created": stamp, "lastUsed": stamp,
                     "lastVersionId": game_version, "gameDir": game,
                     "javaArgs": merge_java_args(java_args, agent)}
    try:
        save_launcher(launcher_path, data)
    except BaseException:
        shutil.rmtree(game, ignore_errors=True)    # only the folder created a moment ago
        raise
    return game, key


def list_profiles(root, launcher_path):
    """-> [(name, game dir, in_launcher, record)] for every profile folder under root."""
    data = load_launcher(launcher_path)
    out = []
    root = os.path.abspath(root)
    if os.path.isdir(root):
        for n in sorted(os.listdir(root)):
            pj = os.path.join(root, n, "profile.json")
            if os.path.isfile(pj):
                with open(pj, encoding="utf-8") as f:
                    rec = json.load(f)
                out.append((n, os.path.join(root, n), rec["key"] in data.get("profiles", {}), rec))
    return out


def mod_count(game):
    d = os.path.join(game, "mods")
    return len([f for f in os.listdir(d) if f.endswith(".jar")]) if os.path.isdir(d) else 0


def remove(name, root, launcher_path, now=None, dry_run=False):
    """Drop the installation from the launcher and move the folder to _removed/ (never deleted). -> the new place."""
    game = os.path.join(os.path.abspath(root), name)
    pj = os.path.join(game, "profile.json")
    if not os.path.isfile(pj):
        raise PackError("no profile %r under %s" % (name, root))
    with open(pj, encoding="utf-8") as f:
        key = json.load(f)["key"]
    data = load_launcher(launcher_path)
    stamp = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(os.path.abspath(root), "_removed", "%s-%s" % (name, stamp))
    if dry_run:
        return dest
    if key in data.get("profiles", {}):
        del data["profiles"][key]
        save_launcher(launcher_path, data)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.move(game, dest)
    return dest
