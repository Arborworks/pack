"""Helpers shared by the CLI and the feed code."""
import os

from . import jarinfo
from .packfile import SIDES


def verify_problems(base, lock):
    probs = []
    for side in SIDES:
        for e in lock.get(side, []):
            path = os.path.join(base, e["file"])
            if not os.path.isfile(path):
                probs.append("%s: %s is missing" % (side, e["file"]))
            elif jarinfo.sha256_file(path) != e["sha256"]:
                probs.append("%s: %s has other bytes than the lock (DRIFT)" % (side, e["file"]))
    if lock.get("resource_pack"):
        from . import resourcepack
        probs.extend(resourcepack.verify_problems(base, lock["resource_pack"]))
    return probs
