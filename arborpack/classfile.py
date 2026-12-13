"""A small JVM class-file reader (standard library only): constant pool, methods, invoke sites.

Just enough for the clash checker and the API-drift doctor: it never runs or loads a class.
"""
import struct

# opcode -> operand length (bytes after the opcode); None = variable (switches, wide)
_LEN = {}
for _op in range(0x00, 0x10):
    _LEN[_op] = 0
_LEN.update({0x10: 1, 0x11: 2, 0x12: 1, 0x13: 2, 0x14: 2})
for _op in range(0x15, 0x1a):
    _LEN[_op] = 1                      # iload..aload
for _op in range(0x1a, 0x36):
    _LEN[_op] = 0                      # xload_n, xaload
for _op in range(0x36, 0x3b):
    _LEN[_op] = 1                      # istore..astore
for _op in range(0x3b, 0x84):
    _LEN[_op] = 0                      # xstore_n .. arithmetic
_LEN[0x84] = 2                         # iinc
for _op in range(0x85, 0x99):
    _LEN[_op] = 0
for _op in range(0x99, 0xa9):
    _LEN[_op] = 2                      # if*, goto, jsr
_LEN[0xa9] = 1                         # ret
_LEN[0xaa] = None
_LEN[0xab] = None
for _op in range(0xac, 0xb2):
    _LEN[_op] = 0
for _op in range(0xb2, 0xb8):
    _LEN[_op] = 2                      # get/put field, invokevirtual/special/static
_LEN[0xb8] = 2
_LEN[0xb9] = 4                         # invokeinterface
_LEN[0xba] = 4                         # invokedynamic
_LEN[0xbb] = 2
_LEN[0xbc] = 1
_LEN[0xbd] = 2
_LEN[0xbe] = 0
_LEN[0xbf] = 0
_LEN[0xc0] = 2
_LEN[0xc1] = 2
_LEN[0xc2] = 0
_LEN[0xc3] = 0
_LEN[0xc4] = None                      # wide
_LEN[0xc5] = 3
_LEN[0xc6] = 2
_LEN[0xc7] = 2
_LEN[0xc8] = 4
_LEN[0xc9] = 4
INVOKES = (0xb6, 0xb7, 0xb8, 0xb9)


class ClassFormatError(Exception):
    pass


class ClassFile:
    """name, super_name, interfaces, cp (list), fields [(name, desc)], methods [(name, desc, code or None)]."""

    def __init__(self, data):
        self.data = data
        self.pos = 0
        if self._u4() != 0xCAFEBABE:
            raise ClassFormatError("not a class file")
        self._u2()
        self.major = self._u2()
        self._read_pool()
        self._u2()
        this = self._u2()
        sup = self._u2()
        self.name = self.class_name(this)
        self.super_name = self.class_name(sup) if sup else None
        self.interfaces = [self.class_name(self._u2()) for _ in range(self._u2())]
        self.fields = []
        for _ in range(self._u2()):
            self._u2()
            self.fields.append((self.utf(self._u2()), self.utf(self._u2())))
            self._skip_attrs()
        self.methods = []
        for _ in range(self._u2()):
            self.methods.append(self._read_method())

    def _u1(self):
        v = self.data[self.pos]
        self.pos += 1
        return v

    def _u2(self):
        v = struct.unpack_from(">H", self.data, self.pos)[0]
        self.pos += 2
        return v

    def _u4(self):
        v = struct.unpack_from(">I", self.data, self.pos)[0]
        self.pos += 4
        return v

    def _read_pool(self):
        n = self._u2()
        cp = [None] * n
        i = 1
        while i < n:
            tag = self._u1()
            if tag == 1:
                ln = self._u2()
                cp[i] = (1, self.data[self.pos:self.pos + ln].decode("utf-8", "replace"))
                self.pos += ln
            elif tag in (3, 4):
                cp[i] = (tag, self._u4())
            elif tag in (5, 6):
                cp[i] = (tag, self.data[self.pos:self.pos + 8])
                self.pos += 8
                i += 1
            elif tag in (7, 8, 16, 19, 20):
                cp[i] = (tag, self._u2())
            elif tag in (9, 10, 11, 12, 17, 18):
                cp[i] = (tag, self._u2(), self._u2())
            elif tag == 15:
                cp[i] = (tag, self._u1(), self._u2())
            else:
                raise ClassFormatError("bad constant tag %d" % tag)
            i += 1
        self.cp = cp

    def utf(self, i):
        return self.cp[i][1]

    def class_name(self, i):
        return self.utf(self.cp[i][1])

    def string(self, i):
        e = self.cp[i]
        return self.utf(e[1]) if e and e[0] == 8 else None

    def member_ref(self, i):
        """-> (owner, name, descriptor) of a Field/Method/InterfaceMethod ref."""
        e = self.cp[i]
        nat = self.cp[e[2]]
        return self.class_name(e[1]), self.utf(nat[1]), self.utf(nat[2])

    def _skip_attrs(self):
        for _ in range(self._u2()):
            self._u2()
            ln = self._u4()
            self.pos += ln

    def _read_method(self):
        self._u2()
        name, desc = self.utf(self._u2()), self.utf(self._u2())
        code = None
        for _ in range(self._u2()):
            an = self.utf(self._u2())
            ln = self._u4()
            if an == "Code":
                p = self.pos
                clen = struct.unpack_from(">I", self.data, p + 4)[0]
                code = self.data[p + 8:p + 8 + clen]
            self.pos += ln
        return name, desc, code

    def refs(self):
        """All Fieldref/Methodref/InterfaceMethodref entries as (kind, owner, name, desc)."""
        kinds = {9: "field", 10: "method", 11: "imethod"}
        for e in self.cp:
            if e and e[0] in kinds:
                owner, name, desc = self.member_ref_entry(e)
                yield kinds[e[0]], owner, name, desc

    def member_ref_entry(self, e):
        nat = self.cp[e[2]]
        return self.class_name(e[1]), self.utf(nat[1]), self.utf(nat[2])

    def class_refs(self):
        return [self.utf(e[1]) for e in self.cp if e and e[0] == 7]


def walk(code):
    """Yield (offset, opcode, operand bytes) for every instruction of a Code body."""
    i, n = 0, len(code)
    while i < n:
        op = code[i]
        ln = _LEN.get(op, 0)
        if ln is None:
            if op == 0xc4:
                ln = 5 if code[i + 1] == 0x84 else 3
                ln -= 1
            else:
                p = (i + 4) & ~3
                if op == 0xaa:
                    lo, hi = struct.unpack_from(">ii", code, p + 4)
                    end = p + 12 + 4 * (hi - lo + 1)
                else:
                    npairs = struct.unpack_from(">i", code, p + 4)[0]
                    end = p + 8 + 8 * npairs
                yield i, op, b""
                i = end
                continue
        yield i, op, code[i + 1:i + 1 + ln]
        i += 1 + ln


def invoke_sites(cf, statics=False):
    """Yield (method name, [constants seen since the previous call], (owner, name, desc)) per call.

    Constants are the strings and ints pushed by ldc / bipush / sipush / iconst since the last
    receiver call (`ctx.commands()`), in order; enough to read `commands().command("home")`.
    """
    for mname, _, code in cf.methods:
        if code is None:
            continue
        consts = []
        for _, op, arg in walk(code):
            if op == 0x12 or op == 0x13:
                idx = arg[0] if op == 0x12 else (arg[0] << 8) | arg[1]
                e = cf.cp[idx]
                if e and e[0] == 8:
                    consts.append(cf.string(idx))
                elif e and e[0] == 3:
                    consts.append(e[1])
            elif op == 0x10:
                consts.append(struct.unpack(">b", arg)[0])
            elif op == 0x11:
                consts.append(struct.unpack(">h", arg)[0])
            elif 0x02 <= op <= 0x08:
                consts.append(op - 3)
            elif statics and op == 0xb2:
                o, n, _d = cf.member_ref((arg[0] << 8) | arg[1])
                consts.append(("static", o, n))
            elif op in INVOKES:
                idx = (arg[0] << 8) | arg[1]
                ref = cf.member_ref(idx)
                yield mname, consts, ref
                # a statement-ending (void) call, or a no-argument call returning an API object (`ctx.commands()`) starts a new receiver;
                # other calls (a factory like `ItemSpec.stand("x")`) leave the pending constants alone
                if ref[2].endswith(")V") or (ref[2].startswith("()L") and "/arbor/api/" in ref[2]):
                    consts = []
