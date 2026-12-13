import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import jarinfo, packfile  # noqa: E402
from arborpack.diff import diff_sets, is_same  # noqa: E402
from arborpack.fingerprint import fingerprint  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


class Vectors(unittest.TestCase):
    """The test vectors of docs/mod-set-sync.md (Arborworks/arbor), format arbor-fp1."""

    def test_hash_inputs(self):
        self.assertEqual(sha("alpha 1.0.0"), "0a9273e2489a1b7e0f4ec336d8d1238459a2f6f21f5463ddfba4e181c8e85245")
        self.assertEqual(sha("beta 2.0"), "6a09c4555b6122ccae7d392f2a903ef12b565aa52cb8728c864d041a23152b1e")

    def test_fingerprints(self):
        a1, a2, b, l = (sha("alpha 1.0.0"), sha("alpha 1.1.0"), sha("beta 2.0"), sha("loose"))
        self.assertEqual(fingerprint([]), "90a65eb4909e")
        self.assertEqual(fingerprint([("alpha", "1.0.0", a1)]), "a18462c129c7")
        self.assertEqual(fingerprint([("beta", "2.0", b), ("alpha", "1.0.0", a1)]), "0c79a628acde")
        self.assertEqual(fingerprint([("alpha", "1.1.0", a2)]), "4875c995b0fa")
        self.assertEqual(fingerprint([("beta", "2.0", b), ("~loose-jar", "unknown", l),
                                      ("alpha", "1.0.0", a1)]), "dca927328f92")


class RealJars(unittest.TestCase):
    def test_descriptors(self):
        info = jarinfo.read_jar(os.path.join(FIX, "homes-0.1.0.jar"))
        self.assertEqual((info["id"], info["version"]), ("homes", "0.1.0"))
        self.assertEqual(info["requires_arbor"], "0.1.0")
        self.assertEqual(len(info["sha256"]), 64)

    def test_not_a_jar(self):
        p = os.path.join(tempfile.mkdtemp(), "x.jar")
        open(p, "w").write("nope")
        with self.assertRaises(jarinfo.JarError):
            jarinfo.read_jar(p)

    def test_no_descriptor(self):
        import zipfile
        p = os.path.join(tempfile.mkdtemp(), "loose-jar.jar")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("a.txt", "x")
        i = jarinfo.read_jar(p)
        self.assertEqual((i["id"], i["version"]), ("~loose-jar", "unknown"))


class Validate(unittest.TestCase):
    def test_good_and_bad(self):
        p = packfile.new_pack("smp")
        self.assertEqual(packfile.validate_pack(p), [])
        p["client"].append({"id": "Bad Id", "version": "1"})
        p["server"].append({"id": "a", "version": "1", "file": "../x.jar"})
        errs = packfile.validate_pack(p)
        self.assertTrue(any("id must match" in e for e in errs))
        self.assertTrue(any("or a url" in e for e in errs))
        self.assertTrue(any("without .." in e for e in errs))

    def test_duplicate(self):
        p = packfile.new_pack("smp")
        m = {"id": "a", "version": "1", "file": "mods/a.jar"}
        p["client"] = [m, dict(m)]
        self.assertTrue(any("duplicate" in e for e in packfile.validate_pack(p)))


class Diff(unittest.TestCase):
    def test_sections(self):
        want = [("a", "1", "x"), ("b", "1", "y"), ("c", "1", "z"), ("d", "1", "q")]
        have = [("a", "1", "x"), ("b", "2", "y2"), ("c", "1", "other"), ("e", "1", "w")]
        d = diff_sets(want, have)
        self.assertEqual([e[0] for e in d["same"]], ["a"])
        self.assertEqual(d["other_version"][0][0][0], "b")
        self.assertEqual(d["other_file"][0][0][0], "c")
        self.assertEqual(d["missing"][0][0], "d")
        self.assertEqual(d["extra"][0][0], "e")
        self.assertFalse(is_same(d))
        self.assertTrue(is_same(diff_sets(want, want)))


def run(*args, cwd):
    return subprocess.run([sys.executable, os.path.join(ROOT, "pack")] + list(args), cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_flow(self):
        r = run("init", "smp", cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stdout)
        jars = [os.path.join(FIX, n) for n in ("homes-0.1.0.jar", "kdr-0.1.0.jar")]
        self.assertEqual(run("add", "--side", "client", *jars, cwd=self.d).returncode, 0)
        r = run("add", os.path.join(FIX, "economy-0.2.0.jar"), cwd=self.d)
        self.assertIn("added economy 0.2.0", r.stdout)
        r = run("lock", cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stdout)
        lock = json.load(open(os.path.join(self.d, "arbor-pack.lock.json")))
        self.assertEqual([e["id"] for e in lock["client"]], ["homes", "kdr"])
        self.assertEqual(len(lock["client_fingerprint"]), 12)
        self.assertEqual(run("verify", cwd=self.d).returncode, 0)
        # drift: same name, other bytes
        with open(os.path.join(self.d, "mods", "kdr-0.1.0.jar"), "ab") as f:
            f.write(b"x")
        r = run("verify", cwd=self.d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("DRIFT", r.stdout)

    def test_diff_folder(self):
        run("init", "smp", cwd=self.d)
        run("add", "--side", "client", os.path.join(FIX, "homes-0.1.0.jar"),
            os.path.join(FIX, "kdr-0.1.0.jar"), cwd=self.d)
        run("lock", cwd=self.d)
        other = tempfile.mkdtemp()
        shutil.copy(os.path.join(FIX, "homes-0.1.0.jar"), other)
        shutil.copy(os.path.join(FIX, "pets-0.1.0.jar"), other)
        r = run("diff", other, cwd=self.d)
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing    kdr", r.stdout)
        self.assertIn("extra      pets", r.stdout)
        self.assertIn("same       homes", r.stdout)

    def test_version_mismatch_refused(self):
        run("init", "smp", cwd=self.d)
        run("add", os.path.join(FIX, "homes-0.1.0.jar"), cwd=self.d)
        pf = os.path.join(self.d, "arbor-pack.json")
        p = json.load(open(pf))
        p["server"][0]["version"] = "9.9.9"
        open(pf, "w").write(json.dumps(p))
        r = run("lock", cwd=self.d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("the jar says 0.1.0", r.stdout)

    def test_dry_run_writes_nothing(self):
        run("init", "smp", cwd=self.d)
        run("add", "--dry-run", os.path.join(FIX, "homes-0.1.0.jar"), cwd=self.d)
        self.assertEqual(json.load(open(os.path.join(self.d, "arbor-pack.json")))["server"], [])


if __name__ == "__main__":
    unittest.main()
