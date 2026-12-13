import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import clash  # noqa: E402
from arborpack.classfile import ClassFile  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
REAL = ["homes-0.1.0.jar", "kdr-0.1.0.jar", "mailboxes-0.1.0.jar", "economy-0.2.0.jar", "pets-0.1.0.jar",
        "dsh-link-0.1.1.jar"]


def folder(*names):
    d = tempfile.mkdtemp()
    for n in names:
        shutil.copy(os.path.join(FIX, n), d)
    return d


class Clash(unittest.TestCase):
    def test_real_arborworks_mods_do_not_clash(self):
        r = clash.check_folder(folder(*REAL))
        self.assertEqual(r["problems"], [])
        self.assertGreaterEqual(r["claims"], 12)

    def test_claims_read_from_real_bytecode(self):
        info, claims, classes = clash.claims_of_jar(os.path.join(FIX, "homes-0.1.0.jar"))
        self.assertEqual({v for k, v, s, c in claims if k == "command"}, {"/home", "/sethome"})

    def test_synthetic_clashes(self):
        r = clash.check_folder(folder("clasha.jar", "clashb.jar", *REAL))
        found = {(p["kind"], p["value"]): p for p in r["problems"]}
        self.assertEqual(found[("command", "/home")]["mods"], ["clash-a", "clash-b", "homes"])
        self.assertIn(("network channel", "shared/chan"), found)
        self.assertIn(("item id", "ruby"), found)
        self.assertEqual(found[("default key", "h")]["severity"], "warn")
        self.assertTrue(any(k == "class" for k, _ in found))
        # claims that differ are not reported
        self.assertNotIn(("command", "/only-a"), found)
        self.assertNotIn(("key id", "clash-a-open"), found)

    def test_real_home_vs_synthetic_home(self):
        r = clash.check_folder(folder("homes-0.1.0.jar", "clasha.jar"))
        p = [p for p in r["problems"] if p["value"] == "/home"]
        self.assertEqual(p[0]["mods"], ["clash-a", "homes"])

    def test_duplicate_mod_id(self):
        d = folder("clasha.jar")
        shutil.copy(os.path.join(d, "clasha.jar"), os.path.join(d, "clasha-copy.jar"))
        r = clash.check_folder(d)
        self.assertEqual([p["kind"] for p in r["problems"] if p["kind"] == "mod id"], ["mod id"])

    def test_cli_exit_codes(self):
        ok = subprocess.run([sys.executable, os.path.join(ROOT, "pack"), "clash", folder(*REAL)],
                            stdout=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(ok.returncode, 0)
        bad = subprocess.run([sys.executable, os.path.join(ROOT, "pack"), "clash", folder("clasha.jar", "clashb.jar")],
                             stdout=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("ERROR command /home", bad.stdout)


class ClassReader(unittest.TestCase):
    def test_every_real_class_parses(self):
        import glob
        import zipfile
        n = 0
        for j in glob.glob(os.path.join(FIX, "*.jar")):
            with zipfile.ZipFile(j) as z:
                for name in z.namelist():
                    if name.endswith(".class"):
                        cf = ClassFile(z.read(name))
                        self.assertEqual(cf.name, name[:-6])
                        n += 1
        self.assertGreater(n, 50)


if __name__ == "__main__":
    unittest.main()
