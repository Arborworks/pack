import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import bundle, update  # noqa: E402
from arborpack.packfile import PackError  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")


def run(*args, cwd):
    return subprocess.run([sys.executable, os.path.join(ROOT, "pack")] + list(args), cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


class Bundle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.pack = os.path.join(self.tmp, "pack")
        os.mkdir(self.pack)
        run("init", "smp", cwd=self.pack)
        run("add", "--side", "client", os.path.join(FIX, "homes-0.1.0.jar"), os.path.join(FIX, "kdr-0.1.0.jar"), cwd=self.pack)
        run("lock", cwd=self.pack)
        self.zip = os.path.join(self.tmp, "smp.zip")
        r = run("bundle", self.zip, cwd=self.pack)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.game = os.path.join(self.tmp, "game")
        os.makedirs(os.path.join(self.game, "mods"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_update_from_bundle_offline(self):
        r = run("update", "--from-bundle", self.zip, "--game", self.game, "--apply", cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(sorted(os.listdir(os.path.join(self.game, "mods"))), ["homes-0.1.0.jar", "kdr-0.1.0.jar"])
        r = run("update", "--from-bundle", self.zip, "--game", self.game, cwd=self.tmp)
        self.assertIn("Up to date", r.stdout)

    def test_zip_contents_are_exactly_the_allowed_names(self):
        names = zipfile.ZipFile(self.zip).namelist()
        self.assertIn("SHA256SUMS", names)
        self.assertEqual(len([n for n in names if n.startswith("mods/")]), 2)

    def test_tampered_jar_is_refused(self):
        bad = os.path.join(self.tmp, "bad.zip")
        with zipfile.ZipFile(self.zip) as zi, zipfile.ZipFile(bad, "w") as zo:
            for n in zi.namelist():
                data = zi.read(n)
                if n.startswith("mods/"):
                    data += b"x"
                zo.writestr(n, data)
        with self.assertRaises(PackError) as cm:
            bundle.extract_bundle(bad)
        self.assertIn("SHA256SUMS", str(cm.exception))
        r = run("update", "--from-bundle", bad, "--game", self.game, "--apply", cwd=self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(os.listdir(os.path.join(self.game, "mods")), [])

    def test_path_traversal_and_unknown_names_are_refused(self):
        for evil in ("../evil.txt", "mods/../../x.jar", "extra.txt"):
            z = os.path.join(self.tmp, "evil.zip")
            with zipfile.ZipFile(z, "w") as zo:
                zo.writestr(evil, "x")
            with self.assertRaises(PackError):
                bundle.extract_bundle(z)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil.txt")))

    def test_not_a_zip(self):
        p = os.path.join(self.tmp, "x.zip")
        open(p, "w").write("nope")
        with self.assertRaises(PackError):
            bundle.extract_bundle(p)

    def test_serve_is_read_only_and_has_no_listing(self):
        site = bundle.extract_bundle(self.zip)
        srv = bundle.serve(site, "127.0.0.1", 25851)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = "http://127.0.0.1:25851/"
            self.assertIn(b"arbor-feed/1", urllib.request.urlopen(base + "latest.json").read())
            for path in ("mods/", ""):
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(base + path)
                self.assertEqual(cm.exception.code, 404)
            req = urllib.request.Request(base + "latest.json", data=b"x", method="POST")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req)
            self.assertEqual(cm.exception.code, 405)
            self.assertEqual(update.check(self.game, base + "latest.json")[0], update.UPDATE)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
