"""API-drift doctor: which mod jars use classes, methods or fields that a reference build lacks.

The reference is one or more jars: an Arbor API jar (a newer or older Arbor) and/or a game jar. A mod's
bytecode is read (never run); every call or field access on a class from a package family the reference
covers (for example dev/danielstephenson or net/minecraft) is looked up in the reference, through super
classes and interfaces. A class whose ancestry leaves the reference (a JDK class) is given the benefit of
the doubt. Reflective use is seen only as string constants that spell a game class name.
"""
import glob
import os
import re
import zipfile

from .classfile import ClassFile, ClassFormatError
from . import jarinfo

JDK = ("java/", "javax/", "jdk/", "sun/", "com/sun/")
DOTTED = re.compile(r"^(?:[a-z][a-z0-9_]*\.)+[A-Z][A-Za-z0-9_$]*$")


class Reference:
    def __init__(self, jars):
        self.jars = list(jars)
        self.index = {}                 # class name -> (jar, entry)
        for j in self.jars:
            with zipfile.ZipFile(j) as z:
                for n in z.namelist():
                    if n.endswith(".class") and not n.startswith("META-INF/"):
                        self.index.setdefault(n[:-6], (j, n))
        self.roots = {"/".join(c.split("/")[:2]) for c in self.index if "/" in c}
        self._cache = {}
        self._zips = {}

    def covers(self, owner):
        return "/".join(owner.split("/")[:2]) in self.roots

    def cls(self, name):
        if name in self._cache:
            return self._cache[name]
        hit = self.index.get(name)
        cf = None
        if hit:
            z = self._zips.get(hit[0]) or self._zips.setdefault(hit[0], zipfile.ZipFile(hit[0]))
            try:
                cf = ClassFile(z.read(hit[1]))
            except (ClassFormatError, IndexError, ValueError):
                cf = None
        self._cache[name] = cf
        return cf

    def has_member(self, owner, name, desc, kind):
        """True (found or unknowable), False (definitely missing). Ignores the return type of methods."""
        seen, todo, unknown = set(), [owner], False
        want = desc.split(")")[0] if kind != "field" else desc
        while todo:
            cn = todo.pop()
            if cn in seen:
                continue
            seen.add(cn)
            cf = self.cls(cn)
            if cf is None:
                if cn != "java/lang/Object":
                    unknown = True            # ancestor outside the reference
                continue
            if kind == "field":
                if any(n == name and d == desc for n, d in cf.fields):
                    return True
            elif any(n == name and d.split(")")[0] == want for n, d, _ in cf.methods):
                return True
            if cf.super_name:
                todo.append(cf.super_name)
            todo.extend(cf.interfaces)
        if kind != "field" and name in ("getClass", "hashCode", "equals", "toString", "notify", "notifyAll", "wait",
                                        "clone", "finalize", "values", "valueOf", "ordinal", "name", "compareTo"):
            return True
        return unknown


def short_args(desc):
    """'(Ljava/lang/String;I)V' -> 'String, int'."""
    prim = {"B": "byte", "C": "char", "D": "double", "F": "float", "I": "int", "J": "long", "S": "short",
            "Z": "boolean"}
    args, i, out = desc.split(")")[0][1:], 0, []
    while i < len(args):
        dims = 0
        while args[i] == "[":
            dims += 1
            i += 1
        if args[i] == "L":
            j = args.index(";", i)
            t = args[i + 1:j].rsplit("/", 1)[-1]
            i = j + 1
        else:
            t = prim[args[i]]
            i += 1
        out.append(t + "[]" * dims)
    return ", ".join(out)


def check_mod(path, ref, own_classes):
    """-> list of problems (strings) for one mod jar."""
    problems, seen = [], set()
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.endswith(".class") or name.startswith("META-INF/") or name == "module-info.class":
                continue
            try:
                cf = ClassFile(z.read(name))
            except (ClassFormatError, IndexError, ValueError):
                continue
            for kind, owner, mname, desc in cf.refs():
                if owner.startswith("[") or owner.startswith(JDK) or owner in own_classes or not ref.covers(owner):
                    continue
                key = (kind, owner, mname, desc.split(")")[0])
                if key in seen:
                    continue
                seen.add(key)
                if owner not in ref.index:
                    problems.append("class %s is missing" % owner.replace("/", "."))
                elif not ref.has_member(owner, mname, desc, kind):
                    problems.append("%s.%s%s is missing" % (owner.replace("/", ".").rsplit(".", 1)[-1], mname,
                                                           "" if kind == "field" else "(" + short_args(desc) + ")"))
            for e in cf.cp:
                if e and e[0] == 8:
                    text = cf.utf(e[1])
                    if DOTTED.match(text):
                        cn = text.replace(".", "/")
                        if ref.covers(cn) and cn not in own_classes and cn not in ref.index and ("r", cn) not in seen:
                            seen.add(("r", cn))
                            problems.append("class %s is missing (named in a string, probably reflection)" % text)
    return sorted(set(problems))


def own_class_set(paths):
    own = set()
    for p in paths:
        with zipfile.ZipFile(p) as z:
            own.update(n[:-6] for n in z.namelist() if n.endswith(".class"))
    return own


def check_folder(folder, reference_jars):
    paths = sorted(glob.glob(os.path.join(folder, "*.jar")))
    return check_jars(paths, reference_jars)


def check_jars(paths, reference_jars):
    ref = Reference(reference_jars)
    own = own_class_set(paths)
    ok, broken = [], []
    for p in paths:
        info = jarinfo.read_jar(p)
        probs = check_mod(p, ref, own)
        entry = {"id": info["id"], "version": info["version"], "file": info["file"],
                 "requires_arbor": info["requires_arbor"]}
        if probs:
            broken.append(dict(entry, problems=probs))
        else:
            ok.append(entry)
    return {"reference": [os.path.basename(j) for j in reference_jars], "ok": ok, "broken": broken}


def render(result, color=False):
    def c(code, s):
        return "\033[%sm%s\033[0m" % (code, s) if color else s
    out = ["checked against %s" % ", ".join(result["reference"])]
    for e in result["ok"]:
        out.append(c("32", "  OK     %s %s" % (e["id"], e["version"])))
    for e in result["broken"]:
        out.append(c("31", "  BROKEN %s %s" % (e["id"], e["version"])) +
                   (" (needs Arbor %s)" % e["requires_arbor"] if e["requires_arbor"] else ""))
        for p in e["problems"][:6]:
            out.append("           - " + p)
        if len(e["problems"]) > 6:
            out.append("           ... and %d more" % (len(e["problems"]) - 6))
    out.append("%d ok, %s" % (len(result["ok"]), c("31", "%d broken" % len(result["broken"]))
                              if result["broken"] else "none broken"))
    return "\n".join(out)
