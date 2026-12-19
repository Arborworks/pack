import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import profiles  # noqa: E402
from arborpack.packfile import PackError  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
HOMES = os.path.join(FIX, "homes-0.1.0.jar")
KDR = os.path.join(FIX, "kdr-0.1.0.jar")


def run(*args, cwd):
    return subprocess.run([sys.executable, os.path.join(ROOT, "pack")] + list(args), cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


def snapshot(folder):
    """Every folder and every file with its bytes, so any write, move or new folder shows up."""
    out = {}
    for d, _, files in os.walk(folder):
        out[os.path.relpath(d, folder)] = None
        for n in files:
            p = os.path.join(d, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, folder)] = f.read()
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def ok(self, *args):
        r = run(*args, cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stdout)
        return r.stdout

    def assert_dry(self, *args, code=0):
        """Run with --dry-run; the folder must be the same afterwards."""
        before = snapshot(self.d)
        r = run(*(args + ("--dry-run",)), cwd=self.d)
        self.assertEqual(r.returncode, code, r.stdout)
        self.assertEqual(snapshot(self.d), before)
        return r.stdout

    def locked_pack(self):
        self.ok("init", "smp")
        self.ok("add", "--side", "client", HOMES, KDR)
        self.ok("lock")


class DryRun(Base):
    def test_init(self):
        self.assertIn("would create arbor-pack.json", self.assert_dry("init", "smp"))

    def test_init_still_refuses_an_existing_pack(self):
        self.ok("init", "smp")
        self.assertIn("already exists", self.assert_dry("init", "smp", code=1))

    def test_add_does_not_copy_the_jar(self):
        self.ok("init", "smp")
        out = self.assert_dry("add", HOMES)
        self.assertIn("added homes 0.1.0", out)
        self.assertIn("nothing written", out)

    def test_publish(self):
        self.locked_pack()
        self.assertIn("would publish smp 0.1.0 to site", self.assert_dry("publish", "site"))

    def test_publish_still_refuses_files_that_do_not_match_the_lock(self):
        self.locked_pack()
        with open(os.path.join(self.d, "mods", "kdr-0.1.0.jar"), "ab") as f:
            f.write(b"x")
        self.assertIn("refusing to publish", self.assert_dry("publish", "site", code=1))

    def test_bundle_keeps_an_older_bundle(self):
        self.locked_pack()
        with open(os.path.join(self.d, "smp.zip"), "w") as f:
            f.write("last week's bundle")
        self.assertIn("would write bundle smp.zip", self.assert_dry("bundle", "smp.zip"))

    def test_resourcepack_apply(self):
        self.ok("init", "smp")
        shutil.copy(os.path.join(FIX, "test-pack.zip"), os.path.join(self.d, "world.zip"))
        pf = os.path.join(self.d, "arbor-pack.json")
        with open(pf) as f:
            p = json.load(f)
        p["resource_pack"] = {"file": "world.zip"}
        with open(pf, "w") as f:
            json.dump(p, f)
        self.ok("lock")
        with open(os.path.join(self.d, "server.properties"), "w") as f:
            f.write("motd=hi\nresource-pack=http://old/\n")
        args = ("resourcepack", "apply", "--url", "https://packs.example/world.zip")
        out = self.assert_dry(*args)
        self.assertIn("would set resource-pack, resource-pack-sha1", out)
        self.ok(*args)
        self.assertIn("already matches", self.assert_dry(*args))

    def test_doctor_moves_nothing_and_writes_no_json(self):
        mods = os.path.join(self.d, "mods")
        os.mkdir(mods)
        shutil.copy(HOMES, mods)
        shutil.copy(KDR, mods)
        out = self.assert_dry("doctor", "mods", "--against", os.path.join(FIX, "api", "arbor-api-0.3.0.jar"),
                              "--disable-broken", "--json", "result.json", code=2)
        self.assertIn("would move kdr-0.1.0.jar", out)
        self.assertNotIn("would move homes", out)
        self.assertIn("would write result.json", out)


class Profiles(Base):
    def setUp(self):
        super().setUp()
        self.launcher = os.path.join(self.d, "launcher_profiles.json")
        with open(self.launcher, "w") as f:
            json.dump({"profiles": {}}, f)
        self.where = ("--root", "profiles", "--launcher", self.launcher)
        self.create = ("profile", "create", "Survival", "--agent-jar", "/x/arbor-agent.jar") + self.where

    def test_create_and_remove(self):
        self.locked_pack()
        out = self.assert_dry(*self.create)          # nothing is written, so the launcher may be open
        self.assertIn("would create profile Survival", out)
        self.assertIn("2 mod(s) from the lock", out)
        self.ok(*(self.create + ("--launcher-closed",)))
        self.assertIn("already exists", self.assert_dry(*self.create, code=1))
        out = self.assert_dry("profile", "remove", "Survival", *self.where)
        self.assertIn("would remove Survival", out)
        self.assertIn("no profile", self.assert_dry("profile", "remove", "Other", *self.where, code=1))

    def test_create_from_a_feed(self):
        self.locked_pack()
        self.ok("publish", "site")
        os.remove(os.path.join(self.d, "arbor-pack.lock.json"))
        out = self.assert_dry(*(self.create + ("--from-feed", os.path.join("site", "latest.json"))))
        self.assertIn("would install smp 0.1.0: 2 mod(s)", out)

    def test_a_refused_create_leaves_no_folder_behind(self):
        game = os.path.join(self.d, "profiles", "A")
        with self.assertRaises(PackError):
            profiles.create("A", os.path.join(self.d, "profiles"), self.launcher, "/x=y/arbor-agent.jar")
        self.assertFalse(os.path.exists(game))
        lock = {"pack": "smp", "version": "1", "client_fingerprint": "x", "minecraft": "26.3",
                "client": [{"file": "mods/gone.jar", "sha256": "0" * 64}]}
        with self.assertRaises(PackError):
            profiles.create("A", os.path.join(self.d, "profiles"), self.launcher, "/x/arbor-agent.jar",
                            lock=lock, lock_dir=self.d)
        self.assertFalse(os.path.exists(game))


class AddChecksFirst(Base):
    def test_a_bad_jar_in_the_list_copies_none_of_them(self):
        self.ok("init", "smp")
        with open(os.path.join(self.d, "bad.jar"), "w") as f:
            f.write("nope")
        before = snapshot(self.d)
        r = run("add", HOMES, "bad.jar", cwd=self.d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not a readable jar", r.stdout)
        self.assertEqual(snapshot(self.d), before)

    def test_two_different_jars_with_one_file_name_are_refused(self):
        self.ok("init", "smp")
        other = os.path.join(self.d, "other")
        os.mkdir(other)
        for name in ("homes-0.1.0.jar", "Homes-0.1.0.jar"):      # the second is the same file on Windows
            jar = os.path.join(other, name)
            shutil.copy(KDR, jar)
            before = snapshot(self.d)
            r = run("add", HOMES, jar, cwd=self.d)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("other bytes", r.stdout)
            self.assertEqual(snapshot(self.d), before)


if __name__ == "__main__":
    unittest.main()
