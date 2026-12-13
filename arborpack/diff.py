"""Compare two mod sets by id: same / different / missing / extra (spec section 3)."""


def diff_sets(want, have):
    """want, have: lists of (id, version, sha256). 'missing' = in want, not in have;
    'extra' = in have, not in want. 'different' is split into other version / other file."""
    w = {e[0]: e for e in want}
    h = {e[0]: e for e in have}
    out = {"same": [], "other_version": [], "other_file": [], "missing": [], "extra": []}
    for mid in sorted(w):
        if mid not in h:
            out["missing"].append(w[mid])
        elif w[mid] == h[mid]:
            out["same"].append(w[mid])
        elif w[mid][1] != h[mid][1]:
            out["other_version"].append((w[mid], h[mid]))
        else:
            out["other_file"].append((w[mid], h[mid]))
    for mid in sorted(h):
        if mid not in w:
            out["extra"].append(h[mid])
    return out


def is_same(d):
    return not (d["other_version"] or d["other_file"] or d["missing"] or d["extra"])


def render(d, color=False):
    def c(code, s):
        return "\033[%sm%s\033[0m" % (code, s) if color else s
    lines = []
    for e in d["same"]:
        lines.append(c("32", "  same       %s %s" % (e[0], e[1])))
    for a, b in d["other_version"]:
        lines.append(c("33", "  other ver  %s: wanted %s, have %s" % (a[0], a[1], b[1])))
    for a, b in d["other_file"]:
        lines.append(c("31", "  other file %s %s: same version, different bytes (%s.. vs %s..)"
                       % (a[0], a[1], a[2][:8], b[2][:8])))
    for e in d["missing"]:
        lines.append(c("31", "  missing    %s %s" % (e[0], e[1])))
    for e in d["extra"]:
        lines.append(c("36", "  extra      %s %s" % (e[0], e[1])))
    return "\n".join(lines)
