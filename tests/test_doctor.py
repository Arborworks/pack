import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import doctor  # noqa: E402
from arborpack.feed import vkey  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
API = lambda v: os.path.join(FIX, "api", "arbor-api-%s.jar" % v)  # noqa: E731
REAL = ["homes-0.1.0.jar", "kdr-0.1.0.jar", "mailboxes-0.1.0.jar", "economy-0.2.0.jar", "pets-0.1.0.jar",
        "dsh-link-0.1.1.jar"]


def folder():
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "mods"))
    for n in REAL:
        shutil.copy(os.path.join(FIX, n), os.path.join(d, "mods"))
    return d


class Doctor(unittest.TestCase):
    def test_current_api_runs_every_released_mod(self):
        r = doctor.check_folder(os.path.join(folder(), "mods"), [API("0.7.0")])
        self.assertEqual(r["broken"], [])
        self.assertEqual(len(r["ok"]), 6)

    def test_old_api_breaks_exactly_the_mods_that_need_newer(self):
        r = doctor.check_folder(os.path.join(folder(), "mods"), [API("0.3.0")])
        self.assertEqual(sorted(e["id"] for e in r["broken"]), ["economy", "kdr", "mailboxes", "pets"])
        # the symbol-level result agrees with each mod's own requires-arbor line
        for e in r["broken"]:
            self.assertGreater(vkey(e["requires_arbor"]), vkey("0.3.0"))
        pets = [e for e in r["broken"] if e["id"] == "pets"][0]
        self.assertIn("DamageEvent.attacker() is missing", pets["problems"])
        self.assertIn("class dev.danielstephenson.arbor.api.EntityHandle is missing", pets["problems"])
        kdr = [e for e in r["broken"] if e["id"] == "kdr"][0]
        self.assertEqual(kdr["problems"], ["Server.playerId(String) is missing"])

    def test_foreign_packages_are_ignored(self):
        # mods also use java.*, and other mods' classes; none of that is reported against an API jar
        r = doctor.check_folder(os.path.join(folder(), "mods"), [API("0.7.0")])
        self.assertTrue(all(not e.get("problems") for e in r["ok"]))

    def test_cli_json_and_disable_moves_never_deletes(self):
        d = folder()
        out = os.path.join(d, "game-update.json")
        r = subprocess.run([sys.executable, os.path.join(ROOT, "pack"), "doctor", os.path.join(d, "mods"),
                            "--against", API("0.3.0"), "--json", out, "--disable-broken"],
                           stdout=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(r.returncode, 2, r.stdout)
        data = json.load(open(out))
        self.assertEqual(len(data["broken"]), 4)
        self.assertEqual(sorted(os.listdir(os.path.join(d, "mods"))), ["dsh-link-0.1.1.jar", "homes-0.1.0.jar"])
        moved = [f for _, _, fs in os.walk(os.path.join(d, "mods-disabled")) for f in fs]
        self.assertEqual(sorted(moved), ["economy-0.2.0.jar", "kdr-0.1.0.jar", "mailboxes-0.1.0.jar", "pets-0.1.0.jar"])

    def test_short_args(self):
        self.assertEqual(doctor.short_args("(Ljava/util/List;[IJ)V"), "List, int[], long")
        self.assertEqual(doctor.short_args("()V"), "")


if __name__ == "__main__":
    unittest.main()
