import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import lint  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")


def run(*args, cwd):
    return subprocess.run([sys.executable, os.path.join(ROOT, "pack")] + list(args), cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


def codes(findings):
    return sorted({(s, c) for s, c, _w, _m in findings})


class Lint(unittest.TestCase):
    def pack(self, **kw):
        p = {"format": "arbor-pack/1", "pack": "smp", "version": "1.0.0", "minecraft": "26.3", "arbor": "0.7.0",
             "client": [{"id": "homes", "version": "0.1.0", "file": "mods/homes-0.1.0.jar"}], "server": []}
        p.update(kw)
        return p

    def lock(self, **kw):
        l = {"format": "arbor-pack-lock/1", "pack": "smp", "version": "1.0.0",
             "client": [{"id": "homes", "version": "0.1.0", "sha256": "a" * 64, "size": 1, "file": "mods/homes-0.1.0.jar"}],
             "server": []}
        l.update(kw)
        return l

    def test_clean(self):
        self.assertEqual(lint.lint(self.pack(), self.lock()), [])

    def test_private_addresses_everywhere(self):
        for text in ("http://192.168.1.20:8080/x.jar", "https://10.0.0.5/x", "https://localhost/x", "https://box.local/x",
                     "https://[::1]/x", "join at 172.16.4.4 tonight", "https://169.254.1.1/x"):
            p = self.pack(whatsnew=text)
            self.assertIn(("error", "L001"), codes(lint.lint(p, self.lock())), text)
        p = self.pack(client=[{"id": "homes", "version": "0.1.0", "url": "https://192.168.0.9/h.jar"}])
        self.assertIn(("error", "L001"), codes(lint.lint(p, self.lock())))

    def test_public_ip_and_http_are_warnings(self):
        p = self.pack(whatsnew="mirror http://93.184.216.34/pack")
        c = codes(lint.lint(p, self.lock()))
        self.assertIn(("warn", "L002"), c)
        self.assertIn(("warn", "L003"), c)
        self.assertNotIn(("error", "L001"), c)

    def test_version_numbers_are_not_addresses(self):
        self.assertEqual(lint.lint(self.pack(whatsnew="Now on Minecraft 26.3.1.2 and Arbor 0.7.0"), self.lock()), [])

    def test_missing_and_stale_lock(self):
        self.assertIn(("error", "L005"), codes(lint.lint(self.pack(), None)))
        self.assertIn(("error", "L006"), codes(lint.lint(self.pack(version="2.0.0"), self.lock())))
        bad = self.lock()
        del bad["client"][0]["sha256"]
        self.assertIn(("error", "L005"), codes(lint.lint(self.pack(), bad)))
        other = self.pack(client=[{"id": "homes", "version": "0.2.0", "file": "mods/homes-0.2.0.jar"}])
        self.assertIn(("error", "L006"), codes(lint.lint(other, self.lock())))

    def test_unpinned_names_scopes_and_split_versions(self):
        p = self.pack(client=[{"id": "homes", "version": "latest", "file": "mods/other.jar"}],
                      server=[{"id": "homes", "version": "0.1.0", "file": "mods/homes.jar"}])
        c = codes(lint.lint(p, None))
        self.assertIn(("warn", "L007"), c)
        self.assertIn(("warn", "L008"), c)
        self.assertIn(("error", "L010"), c)
        l = self.lock(config_scopes={"homes": {"a": "personal", "b": "shared", "c": "undeclared"}})
        got = [w for s, cd, w, m in lint.lint(self.pack(), l) if cd == "L009"]
        self.assertEqual(sorted(got), ["config.homes.a", "config.homes.c"])

    def test_schema_error(self):
        self.assertIn(("error", "L004"), codes(lint.lint({"format": "nope"}, None)))


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        run("init", "smp", cwd=self.d)
        run("add", "--side", "client", os.path.join(FIX, "homes-0.1.0.jar"), cwd=self.d)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_exit_codes_and_strict(self):
        r = run("lint", cwd=self.d)
        self.assertEqual(r.returncode, 1, r.stdout)           # no lock yet
        self.assertIn("L005", r.stdout)
        run("lock", cwd=self.d)
        self.assertEqual(run("lint", cwd=self.d).returncode, 0)
        pf = os.path.join(self.d, "arbor-pack.json")
        p = json.load(open(pf))
        p["whatsnew"] = "see http://93.184.216.34/x"
        json.dump(p, open(pf, "w"))
        run("lock", cwd=self.d)
        self.assertEqual(run("lint", cwd=self.d).returncode, 0)
        r = run("lint", "--strict", cwd=self.d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("strict", r.stdout)
        p["whatsnew"] = "http://192.168.1.2/x"
        json.dump(p, open(pf, "w"))
        r = run("lint", "--json", os.path.join(self.d, "f.json"), cwd=self.d)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.load(open(os.path.join(self.d, "f.json")))[0]["code"], "L001")


if __name__ == "__main__":
    unittest.main()
