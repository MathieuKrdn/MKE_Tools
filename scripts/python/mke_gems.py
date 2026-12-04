"""MKE Gem: procedural cut gemstones + Karma gem materials.

Two HDAs are built from this file (its whole source becomes their PythonModule,
so the assets are self-contained and render on machines without MKE_Tools):

  * SOP  MKE::gem::1.0  (otls/sop_MKE.gem.1.0.hdalc)
      cut gemstone geometry, Y up, girdle centred on the origin, table up.
      Prim attribute "facet" (table, star, bezel, upper_girdle, girdle,
      lower_girdle, pavilion_main, culet, crown_step, pavilion_step, rose,
      dome, base) + groups crown / girdle / pavilion.
      Detail attributes: carat, width_mm, length_mm, depth_mm, cut, stone,
      ior, abbe.
  * LOP  MKE::gem::1.0  (otls/lop_MKE.gem.1.0.hdalc)
      the same gem as a USD prim + its OpenPBR material for Karma
      (IOR, dispersion as Abbe number, absorption colour).

Facets are exact planes: every cut is the intersection of half-spaces
(girdle, crown and pavilion planes) clipped out of a box, except the heart
(union of two lobes) and the cabochon (smooth dome).

Rebuild both assets from Houdini Indie (never Apprentice):
    hython -c "import mke_gems; mke_gems.build()"
Self-check of the geometry (no Houdini needed): python mke_gems.py
"""
import math
import os

try:
    import hou
except ImportError:          # pure-python self-check
    hou = None

# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------
# name: (ior, dispersion B-G, density g/cm3, linear colour)
STONES = [
    ("Diamond",          2.417, 0.044, 3.52, (1.0, 1.0, 1.0)),
    ("Ruby",             1.768, 0.018, 4.00, (0.85, 0.04, 0.10)),
    ("Sapphire",         1.768, 0.018, 4.00, (0.08, 0.18, 0.85)),
    ("Pink Sapphire",    1.768, 0.018, 4.00, (0.95, 0.40, 0.60)),
    ("Yellow Sapphire",  1.768, 0.018, 4.00, (0.95, 0.80, 0.20)),
    ("Emerald",          1.580, 0.014, 2.72, (0.10, 0.70, 0.30)),
    ("Aquamarine",       1.575, 0.014, 2.69, (0.55, 0.85, 0.95)),
    ("Morganite",        1.585, 0.014, 2.80, (0.97, 0.75, 0.70)),
    ("Amethyst",         1.548, 0.013, 2.65, (0.55, 0.25, 0.80)),
    ("Citrine",          1.548, 0.013, 2.65, (0.95, 0.65, 0.20)),
    ("Rock Crystal",     1.548, 0.013, 2.65, (1.0, 1.0, 1.0)),
    ("Blue Topaz",       1.620, 0.014, 3.53, (0.40, 0.75, 0.95)),
    ("Peridot",          1.670, 0.020, 3.34, (0.60, 0.85, 0.15)),
    ("Garnet",           1.790, 0.024, 3.95, (0.60, 0.05, 0.08)),
    ("Tsavorite",        1.740, 0.028, 3.61, (0.20, 0.80, 0.25)),
    ("Demantoid",        1.890, 0.057, 3.84, (0.40, 0.80, 0.20)),
    ("Tanzanite",        1.695, 0.021, 3.35, (0.35, 0.30, 0.85)),
    ("Tourmaline",       1.630, 0.017, 3.06, (0.25, 0.65, 0.35)),
    ("Spinel",           1.718, 0.020, 3.60, (0.90, 0.15, 0.30)),
    ("Zircon",           1.950, 0.039, 4.69, (0.60, 0.85, 0.95)),
    ("Moissanite",       2.650, 0.104, 3.22, (1.0, 1.0, 0.97)),
    ("Cubic Zirconia",   2.160, 0.060, 5.80, (1.0, 1.0, 1.0)),
]


def abbe(ior, disp_bg):
    """Abbe number from the gemmological B-G dispersion."""
    # ponytail: (nG-nB)/(nF-nC) ~ 1.76 for most gems (diamond 55, corundum 75);
    # use measured Abbe numbers if a stone needs to be exact.
    return round((ior - 1.0) * 1.76 / disp_bg, 1)


# family: brilliant | step | rose | cabochon
# outline: circle ellipse pear marquise heart cushion octagon taper hexagon triangle
CUT_KEYS = ("table", "crown", "pavilion", "girdle", "ratio", "star",
            "lower_half", "culet", "corner", "squareness", "taper",
            "crown_steps", "pav_steps")
CUTS = [
    # label, family, outline, mains, defaults (table% crown% pav% girdle% ratio ...)
    ("Round Brilliant", "brilliant", "circle", 8, dict(table=57, crown=15, pavilion=43, girdle=3, ratio=1.0)),
    ("Oval",            "brilliant", "ellipse", 8, dict(table=58, crown=14, pavilion=43, girdle=3, ratio=1.4)),
    ("Pear",            "brilliant", "pear", 8, dict(table=58, crown=14, pavilion=43, girdle=3, ratio=1.6)),
    ("Marquise",        "brilliant", "marquise", 8, dict(table=58, crown=14, pavilion=43, girdle=3, ratio=2.0)),
    ("Heart",           "brilliant", "heart", 8, dict(table=58, crown=14, pavilion=43, girdle=3, ratio=1.0)),
    ("Cushion",         "brilliant", "cushion", 8, dict(table=60, crown=14, pavilion=45, girdle=3, ratio=1.1, squareness=3.0)),
    ("Princess",        "brilliant", "octagon", 8, dict(table=70, crown=10, pavilion=50, girdle=3, ratio=1.0, corner=0.0)),
    ("Radiant",         "brilliant", "octagon", 8, dict(table=65, crown=12, pavilion=50, girdle=3, ratio=1.25, corner=0.15)),
    ("Trillion",        "brilliant", "triangle", 6, dict(table=62, crown=12, pavilion=40, girdle=3, ratio=0.866)),
    ("Old European",    "brilliant", "circle", 8, dict(table=45, crown=20, pavilion=45, girdle=2, ratio=1.0, culet=6)),
    ("Old Mine",        "brilliant", "cushion", 8, dict(table=45, crown=20, pavilion=45, girdle=2, ratio=1.05, culet=8, squareness=2.6)),
    ("Emerald",         "step", "octagon", 0, dict(table=62, crown=12, pavilion=45, girdle=3, ratio=1.45, corner=0.17, crown_steps=3, pav_steps=4)),
    ("Asscher",         "step", "octagon", 0, dict(table=62, crown=14, pavilion=45, girdle=3, ratio=1.0, corner=0.25, crown_steps=3, pav_steps=4)),
    ("Baguette",        "step", "octagon", 0, dict(table=70, crown=10, pavilion=40, girdle=3, ratio=2.5, corner=0.0, crown_steps=2, pav_steps=3)),
    ("Tapered Baguette", "step", "taper", 0, dict(table=70, crown=10, pavilion=40, girdle=3, ratio=2.5, taper=0.6, crown_steps=2, pav_steps=3)),
    ("Hexagon",         "step", "hexagon", 0, dict(table=60, crown=12, pavilion=42, girdle=3, ratio=1.155, crown_steps=2, pav_steps=3)),
    ("Rose Cut",        "rose", "ellipse", 6, dict(crown=30, girdle=3, ratio=1.0)),
    ("Cabochon",        "cabochon", "ellipse", 0, dict(crown=40, girdle=0, ratio=1.3)),
]
COMMON = dict(table=57, crown=15, pavilion=43, girdle=3, ratio=1.0, star=50,
              lower_half=77, culet=0, corner=0.15, squareness=3.0, taper=0.6,
              crown_steps=3, pav_steps=4)


def cut_settings(index):
    label, family, outline, mains, d = CUTS[index]
    s = dict(COMMON)
    s.update(d)
    return s


# --------------------------------------------------------------------------
# Small vector helpers (z up while generating, width 1)
# --------------------------------------------------------------------------
EPS = 1e-9


def sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def add(a, b): return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def mul(a, s): return (a[0] * s, a[1] * s, a[2] * s)
def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def norm(a):
    l = math.sqrt(dot(a, a))
    return mul(a, 1.0 / l) if l > EPS else a


class Plane(object):
    def __init__(self, n, p, name):
        self.n = norm(n)
        self.d = dot(self.n, p)
        self.name = name


def outward(n, p, name, inside=(0.0, 0.0, 0.0)):
    """Plane through p with normal n flipped to point away from 'inside'."""
    if dot(n, sub(p, inside)) < 0:
        n = mul(n, -1)
    return Plane(n, p, name)


def plane3(a, b, c, name, inside=(0.0, 0.0, 0.0)):
    return outward(cross(sub(b, a), sub(c, a)), a, name, inside)


def plane_dir(a, b, direction, name, inside=(0.0, 0.0, 0.0)):
    """Plane through a and b that contains the direction vector."""
    return outward(cross(direction, sub(b, a)), a, name, inside)


def z_on(pl, x, y):
    n = pl.n
    return (pl.d - n[0] * x - n[1] * y) / n[2]


# --------------------------------------------------------------------------
# Outlines: convex CCW 2D polygons, width 1 (x), length = ratio (y)
# --------------------------------------------------------------------------
def hull2(pts):
    pts = sorted(set((round(x, 12), round(y, 12)) for x, y in pts))
    if len(pts) < 3:
        return pts

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo, up = [], []
    for p in pts:
        while len(lo) >= 2 and turn(lo[-2], lo[-1], p) <= 1e-12:
            lo.pop()
        lo.append(p)
    for p in reversed(pts):
        while len(up) >= 2 and turn(up[-2], up[-1], p) <= 1e-12:
            up.pop()
        up.append(p)
    return lo[:-1] + up[:-1]


def _fit(pts, ratio):
    """Centre on the bbox and scale to width 1 / length ratio."""
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    sx, sy = 1.0 / (max(xs) - min(xs)), ratio / (max(ys) - min(ys))
    return [((x - cx) * sx, (y - cy) * sy) for x, y in pts]


def _circle(cx, cy, r, n=96):
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def outline(kind, s, n=128):
    L = s["ratio"]
    if kind in ("circle", "ellipse"):
        return [(0.5 * math.cos(2 * math.pi * i / n), L / 2 * math.sin(2 * math.pi * i / n)) for i in range(n)]
    if kind == "cushion":
        e = 2.0 / max(s["squareness"], 2.0)
        pts = []
        for i in range(n):
            t = 2 * math.pi * i / n
            c, si = math.cos(t), math.sin(t)
            pts.append((0.5 * math.copysign(abs(c) ** e, c), L / 2 * math.copysign(abs(si) ** e, si)))
        return hull2(pts)
    if kind == "pear":
        L = max(L, 1.05)
        return hull2(_circle(0, L / 2 - 0.5, 0.5) + [(0, -L / 2)])
    if kind == "marquise":
        L = max(L, 1.05)
        c = L * L / 4 - 0.25
        R = c + 0.5
        a = math.atan2(L / 2, c)
        pts = []
        for i in range(n // 2 + 1):
            t = -a + 2 * a * i / (n // 2)
            pts += [(-c + R * math.cos(t), R * math.sin(t)), (c - R * math.cos(t), R * math.sin(t))]
        return hull2(pts)
    if kind == "octagon":
        hw, hl = 0.5, L / 2
        k = min(max(s["corner"], 0.0), 0.95) * 0.5
        pts = [(hw - k, -hl), (hw, -hl + k), (hw, hl - k), (hw - k, hl),
               (-hw + k, hl), (-hw, hl - k), (-hw, -hl + k), (-hw + k, -hl)]
        return hull2(pts)
    if kind == "taper":
        t = min(max(s["taper"], 0.05), 1.0)
        return hull2([(0.5, L / 2), (-0.5, L / 2), (-0.5 * t, -L / 2), (0.5 * t, -L / 2)])
    if kind == "hexagon":
        return hull2([(0, L / 2), (0.5, L / 4), (0.5, -L / 4), (0, -L / 2), (-0.5, -L / 4), (-0.5, L / 4)])
    if kind == "triangle":
        corners = [(math.cos(math.radians(a)), math.sin(math.radians(a))) for a in (90, 210, 330)]
        pts = []
        for i in range(3):
            a, b = corners[i], corners[(i + 1) % 3]
            chord = math.hypot(b[0] - a[0], b[1] - a[1])
            sag = 0.08 * chord                      # convex sides
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            ml = math.hypot(mx, my)
            for j in range(17):
                u = j / 16.0
                bulge = sag * 4 * u * (1 - u)
                x = a[0] + (b[0] - a[0]) * u + mx / ml * bulge
                y = a[1] + (b[1] - a[1]) * u + my / ml * bulge
                pts.append((x, y))
        return _fit(hull2(pts), L)
    raise ValueError(kind)


def heart_lobes(s):
    """Two pear-like lobes whose union is a heart (cleft at +y)."""
    L = s["ratio"]
    r, d = 0.29, 0.21                    # r > d keeps the origin inside each lobe
    yc = L / 2 - r
    left = hull2(_circle(-d, yc, r) + [(0, -L / 2)])
    right = [(-x, y) for x, y in reversed(left)]
    return [hull2(left), hull2(right)]


def ray_hit(poly, phi):
    """Point where the ray from the origin at angle phi leaves the outline,
    with the outward 2D normal there (averaged on a vertex)."""
    dx, dy = math.cos(phi), math.sin(phi)
    n = len(poly)
    best = None
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        ex, ey = b[0] - a[0], b[1] - a[1]
        den = dx * ey - dy * ex
        if abs(den) < 1e-14:
            continue
        t = (a[0] * ey - a[1] * ex) / den
        u = (a[0] * dy - a[1] * dx) / den
        if t > 0 and -1e-9 <= u <= 1 + 1e-9 and (best is None or t < best[0]):
            best = (t, i, u)
    t, i, u = best

    def enorm(j):
        a, b = poly[j % n], poly[(j + 1) % n]
        ex, ey = b[0] - a[0], b[1] - a[1]
        l = math.hypot(ex, ey)
        return (ey / l, -ex / l)
    nx, ny = enorm(i)
    if u < 1e-6 or u > 1 - 1e-6:
        ox, oy = enorm(i - 1 if u < 0.5 else i + 1)
        nx, ny = nx + ox, ny + oy
        l = math.hypot(nx, ny)
        nx, ny = nx / l, ny / l
    return (dx * t, dy * t), (nx, ny)


# --------------------------------------------------------------------------
# Plane sets
# --------------------------------------------------------------------------
def girdle_planes(poly):
    n = len(poly)
    out = []
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        out.append(outward((b[1] - a[1], a[0] - b[0], 0.0), (a[0], a[1], 0.0), "girdle"))
    return out


def brilliant_planes(hit, s, phis, closed=True, table_hit=None, inside=(0.0, 0.0, 0.0)):
    """hit(phi) -> (girdle point, outward normal). Mains at the azimuths phis,
    stars/upper and lower girdle facets between consecutive mains."""
    g = s["girdle"] / 200.0
    zt = g + s["crown"] / 100.0
    zc = -g - s["pavilion"] / 100.0
    tbl, star, lh = s["table"] / 100.0, s["star"] / 100.0, s["lower_half"] / 100.0
    culet = (0.0, 0.0, zc)
    m = len(phis)
    pairs = [(i, (i + 1) % m) for i in range(m if closed else m - 1)]
    G = [hit(p) for p in phis]
    H = {}
    for i, j in pairs:
        b = phis[j] if j > i else phis[j] + 2 * math.pi
        H[i] = hit((phis[i] + b) / 2)
    T = [(p[0] * tbl, p[1] * tbl, zt) for p, nn in (G if table_hit is None else [table_hit(p) for p in phis])]
    planes = [Plane((0, 0, 1), (0, 0, zt), "table")]
    if s["culet"] > 0:
        planes.append(Plane((0, 0, -1), (0, 0, zc + s["pavilion"] / 100.0 * s["culet"] / 100.0), "culet"))
    kites, mainp = [], []
    for (p, nn), t in zip(G, T):
        tan = (-nn[1], nn[0], 0.0)
        kites.append(plane_dir((p[0], p[1], g), t, tan, "bezel", inside))
        mainp.append(plane_dir((p[0], p[1], -g), culet, tan, "pavilion_main", inside))
    planes += kites + mainp
    for i, j in pairs:
        hp = H[i][0]
        # star point: from the table edge toward the girdle, on both kites
        tm = ((T[i][0] + T[j][0]) / 2, (T[i][1] + T[j][1]) / 2)
        sx, sy = tm[0] + star * (hp[0] - tm[0]), tm[1] + star * (hp[1] - tm[1])
        S = (sx, sy, (z_on(kites[i], sx, sy) + z_on(kites[j], sx, sy)) / 2)
        planes.append(plane3(T[i], T[j], S, "star", inside))
        gh = (hp[0], hp[1], g)
        for k in (i, j):
            gp = G[k][0]
            planes.append(plane3(S, gh, (gp[0], gp[1], g), "upper_girdle", inside))
        # lower half point: lh of the way from the girdle to the culet, on both mains
        lx, ly = hp[0] * (1 - lh), hp[1] * (1 - lh)
        Lp = (lx, ly, (z_on(mainp[i], lx, ly) + z_on(mainp[j], lx, ly)) / 2)
        gb = (hp[0], hp[1], -g)
        for k in (i, j):
            gp = G[k][0]
            planes.append(plane3(gb, Lp, (gp[0], gp[1], -g), "lower_girdle", inside))
    return planes


def heart_faces(s):
    """Left half (x <= 0) cut from the heart's radial outline, then mirrored."""
    lobes = heart_lobes(s)

    def hit(phi):                      # union of two star-shaped lobes: farthest hit
        a, b = ray_hit(lobes[0], phi), ray_hit(lobes[1], phi)
        return a if a[0][0] ** 2 + a[0][1] ** 2 >= b[0][0] ** 2 + b[0][1] ** 2 else b
    m = int(s.get("mains") or 8)
    half = m // 2
    phis = [math.pi / 2 + 2 * math.pi * k / m for k in range(half + 1)]   # 90..270
    inside = (-0.25, 0.0, 0.0)
    planes = [outward(pl.n, mul(pl.n, pl.d), "girdle", inside) for pl in girdle_planes(lobes[0])]
    planes.append(Plane((1, 0, 0), (0, 0, 0), "seam"))
    planes += brilliant_planes(hit, s, phis, closed=False, inside=inside)
    left = [f for f in polyhedron(planes) if f[1] != "seam"]
    right = [([(-p[0], p[1], p[2]) for p in reversed(v)], n) for v, n in left]
    return left + right


def step_planes(poly, s, kind):
    g = s["girdle"] / 200.0
    hc, hp = s["crown"] / 100.0, s["pavilion"] / 100.0
    dc = (1.0 - s["table"] / 100.0) / 2.0      # table inset
    dp = 0.5                                    # pavilion closes to a keel
    c = 0.6                                     # steeper near the girdle

    def f(u):
        return (u + c * u * u) / (1 + c)
    if kind == "octagon":
        # cut corners shrink with the inset so they reach the table and vanish at the keel
        k0 = min(max(s["corner"], 0.0), 0.95) * 0.5
        L = s["ratio"]

        def ring(d):
            hw, hl, k = 0.5 - d, L / 2 - d, k0 * (1 - 2 * d)
            return [(hw - k, -hl), (hw, -hl + k), (hw, hl - k), (hw - k, hl),
                    (-hw + k, hl), (-hw, hl - k), (-hw, -hl + k), (-hw + k, -hl)]
        base = ring(0.0)
    else:
        base = poly                             # straight inset of every side, see mid()
    planes = girdle_planes(poly)
    planes.append(Plane((0, 0, 1), (0, 0, g + hc), "table"))
    n = len(base)

    def mid(d, i):
        if kind == "octagon":
            r = ring(d)
            a, b = r[i], r[(i + 1) % n]
            return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        a, b = base[i], base[(i + 1) % n]
        ex, ey = b[0] - a[0], b[1] - a[1]
        l = math.hypot(ex, ey)
        return ((a[0] + b[0]) / 2 - ey / l * d, (a[1] + b[1]) / 2 + ex / l * d)
    for i in range(n):
        a, b = base[i], base[(i + 1) % n]
        e = (b[0] - a[0], b[1] - a[1], 0.0)
        if dot(e, e) < 1e-16:
            continue                            # corner of size 0
        for side, steps, D, H, z0, name in ((1, int(s["crown_steps"]), dc, hc, g, "crown_step"),
                                            (-1, int(s["pav_steps"]), dp, hp, -g, "pavilion_step")):
            steps = max(steps, 1)
            for k in range(steps):
                u0, u1 = k / float(steps), (k + 1) / float(steps)
                m0, m1 = mid(D * f(u0), i), mid(D * f(u1), i)
                A = (m0[0], m0[1], z0 + side * H * u0)
                B = (m1[0], m1[1], z0 + side * H * u1)
                planes.append(plane_dir(A, B, e, name))
    return planes


def rose_planes(poly, s, sym):
    g = s["girdle"] / 200.0
    H = s["crown"] / 100.0
    apex = (0.0, 0.0, g + H)
    m = sym
    phis = [math.pi / 2 + 2 * math.pi * i / m for i in range(m)]
    psis = [p + math.pi / m for p in phis]
    r1 = 0.55

    def dome(p, r):
        return (p[0] * r, p[1] * r, g + H * (1 - r * r))
    R1 = [dome(ray_hit(poly, p)[0], r1) for p in phis]
    GP = [dome(ray_hit(poly, p)[0], 1.0) for p in phis]
    GS = [dome(ray_hit(poly, p)[0], 1.0) for p in psis]
    inside = (0.0, 0.0, g)
    planes = girdle_planes(poly)
    planes.append(Plane((0, 0, -1), (0, 0, -g), "base"))
    for i in range(m):
        j = (i + 1) % m
        planes.append(plane3(apex, R1[i], R1[j], "rose", inside))
        planes.append(plane3(R1[i], R1[j], GS[i], "rose", inside))
        planes.append(plane3(R1[i], GS[i - 1], GP[i], "rose", inside))
        planes.append(plane3(R1[i], GP[i], GS[i], "rose", inside))
    return planes


# --------------------------------------------------------------------------
# Convex clipping
# --------------------------------------------------------------------------
def box(size=5.0):
    s = size
    v = [(-s, -s, -s), (s, -s, -s), (s, s, -s), (-s, s, -s),
         (-s, -s, s), (s, -s, s), (s, s, s), (-s, s, s)]
    quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (3, 0, 4, 7)]
    return [([v[i] for i in q], "box") for q in quads]


def clip(faces, pl, eps=1e-10):
    out, cap, cut = [], [], False
    for verts, name in faces:
        res = []
        nv = len(verts)
        for k in range(nv):
            a, b = verts[k], verts[(k + 1) % nv]
            da, db = dot(pl.n, a) - pl.d, dot(pl.n, b) - pl.d
            if da <= eps:
                res.append(a)
                if abs(da) <= eps:
                    cap.append(a)
            else:
                cut = True
            if (da < -eps and db > eps) or (da > eps and db < -eps):
                p = add(a, mul(sub(b, a), da / (da - db)))
                res.append(p)
                cap.append(p)
        res = _dedupe(res)
        if len(res) >= 3:
            out.append((res, name))
    if not cut:
        return faces
    cap = _dedupe_set(cap)
    if len(cap) >= 3:
        c = mul(cap[0], 0)
        for p in cap:
            c = add(c, p)
        c = mul(c, 1.0 / len(cap))
        u = norm(sub(cap[0], c))
        v = cross(pl.n, u)
        cap.sort(key=lambda p: math.atan2(dot(sub(p, c), v), dot(sub(p, c), u)))
        out.append((cap, pl.name))          # CCW around +n
    return out


def _dedupe(vs, tol=1e-9):
    res = []
    for p in vs:
        if not res or dot(sub(p, res[-1]), sub(p, res[-1])) > tol * tol:
            res.append(p)
    while len(res) > 1 and dot(sub(res[0], res[-1]), sub(res[0], res[-1])) <= tol * tol:
        res.pop()
    return res


def _dedupe_set(vs, tol=1e-9):
    res = []
    for p in vs:
        if all(dot(sub(p, q), sub(p, q)) > tol * tol for q in res):
            res.append(p)
    return res


def polyhedron(planes):
    faces = box()
    for pl in planes:
        faces = clip(faces, pl)
    return faces


def weld(faces, tol=1e-7):
    """faces -> (points, [(indices, name)])"""
    pts, idx, polys = [], {}, []
    near = [(a, b, c) for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1)]

    def find(p):
        key = tuple(int(math.floor(c / tol)) for c in p)
        for o in near:
            k = (key[0] + o[0], key[1] + o[1], key[2] + o[2])
            if k in idx and dot(sub(p, pts[idx[k]]), sub(p, pts[idx[k]])) <= tol * tol:
                return idx[k]
        idx[key] = len(pts)
        pts.append(p)
        return idx[key]
    for verts, name in faces:
        ids = []
        for p in verts:
            i = find(p)
            if not ids or ids[-1] != i:
                ids.append(i)
        if len(ids) > 1 and ids[0] == ids[-1]:
            ids.pop()
        if len(ids) >= 3:
            polys.append((ids, name))
    return pts, polys


def volume(pts, polys):
    v = 0.0
    for ids, name in polys:
        a = pts[ids[0]]
        for k in range(1, len(ids) - 1):
            v += dot(a, cross(pts[ids[k]], pts[ids[k + 1]])) / 6.0
    return v


def cabochon(poly, s, rings=16, segs=64):
    g = s["girdle"] / 200.0
    H = s["crown"] / 100.0
    rim = [ray_hit(poly, 2 * math.pi * k / segs)[0] for k in range(segs)]
    faces = []

    def ring(j, sign):
        t = math.pi / 2 * j / rings
        r, z = math.cos(t), (g + H * math.sin(t)) * sign
        return [(p[0] * r, p[1] * r, z) for p in rim]
    for sign, flat in ((1, False), (-1, s.get("double", False) is False)):
        if sign < 0 and flat:
            base = [(p[0], p[1], -g) for p in rim]
            faces.append((list(reversed(base)), "base"))
            if g > 0:
                top = ring(0, 1)
                for k in range(segs):
                    l = (k + 1) % segs
                    faces.append(([base[k], base[l], top[l], top[k]], "girdle"))
            continue
        prev = ring(0, sign)
        for j in range(1, rings + 1):
            cur = ring(j, sign)
            for k in range(segs):
                l = (k + 1) % segs
                quad = [prev[k], prev[l], cur[l], cur[k]]
                if j == rings:
                    quad = quad[:3]
                faces.append((quad if sign > 0 else list(reversed(quad)), "dome"))
            prev = cur
    return faces


def gem_faces(index, s):
    """Faces (z up, width 1) for a cut."""
    label, family, kind, mains = CUTS[index][:4]
    m = int(s.get("mains") or mains)
    if family == "cabochon":
        return cabochon(outline(kind, s), s)
    if kind == "heart":
        return heart_faces(s)
    poly = outline(kind, s)
    if family == "brilliant":
        table_hit = None
        if kind == "octagon":                    # straight sides: octagonal table
            ell = outline("ellipse", s)
            table_hit = lambda phi: ray_hit(ell, phi)
        phis = [math.pi / 2 + 2 * math.pi * i / m for i in range(m)]
        planes = girdle_planes(poly) + brilliant_planes(lambda phi: ray_hit(poly, phi), s, phis,
                                                        table_hit=table_hit)
    elif family == "step":
        planes = step_planes(poly, s, kind)
    else:
        planes = rose_planes(poly, s, m)
    return polyhedron(planes)


CROWN = ("table", "star", "bezel", "upper_girdle", "crown_step", "rose", "dome")
PAVILION = ("lower_girdle", "pavilion_main", "culet", "pavilion_step", "base")


# --------------------------------------------------------------------------
# Houdini side
# --------------------------------------------------------------------------
def _settings(node):
    s = {k: node.evalParm(k) for k in CUT_KEYS}
    s["mains"] = node.evalParm("mains")
    s["double"] = bool(node.evalParm("double_cab"))
    return s


def _to_geo(geo, pts, polys):
    """z-up generation space -> Houdini Y up (rotation, keeps handedness)."""
    geo.addAttrib(hou.attribType.Prim, "facet", "")
    ppts = geo.createPoints([hou.Vector3(p[0], p[2], -p[1]) for p in pts])
    for ids, name in polys:
        pr = geo.createPolygon()
        for i in reversed(ids):                 # Houdini winds clockwise
            pr.addVertex(ppts[i])
        pr.setAttribValue("facet", name)


def cook(hda, geo):
    """Python SOP body: build the gem for the HDA node into geo."""
    index = hda.evalParm("cut")
    s = _settings(hda)
    pts, polys = weld(gem_faces(index, s))
    v1 = volume(pts, polys)                         # in width-units^3
    geo.clear()
    _to_geo(geo, pts, polys)
    density = hda.evalParm("density")
    if hda.evalParm("size_mode") == 1 and v1 > 0:   # by carat
        width_mm = (hda.evalParm("carat") * 0.2 / density * 1000.0 / v1) ** (1.0 / 3.0)
    else:
        width_mm = hda.evalParm("width_mm")
    carat = v1 * width_mm ** 3 / 1000.0 * density / 0.2
    unit = (0.001, 0.01, 1.0)[hda.evalParm("units")]   # mm -> m, cm, mm
    sc = width_mm * unit
    geo.transform(hou.hmath.buildScale(sc, sc, sc))
    bb = geo.boundingBox()
    for name in ("crown", "girdle", "pavilion"):
        geo.createPrimGroup(name)
    groups = {n: geo.findPrimGroup(n) for n in ("crown", "girdle", "pavilion")}
    for pr in geo.prims():
        f = pr.stringAttribValue("facet")
        groups["crown" if f in CROWN else "pavilion" if f in PAVILION else "girdle"].add(pr)
    stone = STONES[hda.evalParm("stone")][0] if hda.evalParm("stone") < len(STONES) else "Custom"
    for name, val in (("carat", round(carat, 3)), ("width_mm", width_mm),
                      ("length_mm", bb.sizevec()[2] / unit), ("depth_mm", bb.sizevec()[1] / unit),
                      ("cut", CUTS[index][0]), ("stone", stone),
                      ("ior", hda.evalParm("ior")), ("abbe", hda.evalParm("abbe"))):
        geo.addAttrib(hou.attribType.Global, name, val)
        geo.setGlobalAttribValue(name, val)


# --- callbacks --------------------------------------------------------------
def apply_cut(node):
    """Cut menu callback: load the cut's proportions."""
    s = cut_settings(node.evalParm("cut"))
    with hou.undos.group("MKE Gem: cut preset"):
        for k in CUT_KEYS:
            node.parm(k).set(s[k])
        node.parm("mains").set(CUTS[node.evalParm("cut")][3] or 8)


def apply_stone(node):
    """Stone menu callback: load IOR, dispersion, density, colour."""
    i = node.evalParm("stone")
    if i >= len(STONES):
        return
    name, ior, disp, dens, col = STONES[i]
    with hou.undos.group("MKE Gem: stone preset"):
        node.parm("ior").set(ior)
        node.parm("abbe").set(abbe(ior, disp))
        node.parm("density").set(dens)
        node.parmTuple("color").set(col)


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------
_HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else ""
OTLS = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "otls")
SOP_TYPE, LOP_TYPE = "MKE::gem::1.0", "MKE::gem::1.0"
SOP_FILE = os.path.join(OTLS, "sop_MKE.gem.1.0.hdalc")
LOP_FILE = os.path.join(OTLS, "lop_MKE.gem.1.0.hdalc")
CB_CUT = "hou.phm().apply_cut(kwargs['node'])"
CB_STONE = "hou.phm().apply_stone(kwargs['node'])"


def _interface():
    T = hou
    cut0 = cut_settings(0)

    def flt(name, label, default, lo, hi, help_, strict=False, hide=None):
        p = T.FloatParmTemplate(name, label, 1, (default,), lo, hi, min_is_strict=strict,
                                help=help_)
        if hide:
            p.setConditional(T.parmCondType.HideWhen, hide)
        return p

    def integ(name, label, default, lo, hi, help_, hide=None):
        p = T.IntParmTemplate(name, label, 1, (default,), lo, hi, min_is_strict=True, help=help_)
        if hide:
            p.setConditional(T.parmCondType.HideWhen, hide)
        return p
    # family masks for hide-when
    fam = [c[1] for c in CUTS]
    idx = lambda fams: " ".join("{ cut == %d }" % i for i, f in enumerate(fam) if f in fams)
    kinds = [c[2] for c in CUTS]
    idk = lambda ks: " ".join("{ cut != %d }" % i for i, k in enumerate(kinds) if k in ks)

    cut = T.FolderParmTemplate("cut_tab", "Cut", folder_type=T.folderType.Tabs)
    menu = T.MenuParmTemplate("cut", "Cut", [str(i) for i in range(len(CUTS))], [c[0] for c in CUTS],
                              default_value=0, script_callback=CB_CUT,
                              script_callback_language=T.scriptLanguage.Python,
                              help="Cut shape. Changing it loads that cut's standard proportions.")
    cut.addParmTemplate(menu)
    cut.addParmTemplate(T.MenuParmTemplate("size_mode", "Size", ["width", "carat"],
                                           ["Width (mm)", "Carat Weight"], default_value=0,
                                           help="Size the stone by its girdle width or by its weight."))
    p = flt("width_mm", "Width (mm)", 6.5, 0.5, 30, "Girdle width in millimetres (the short side for fancy shapes).", True)
    p.setConditional(T.parmCondType.HideWhen, "{ size_mode == 1 }")
    cut.addParmTemplate(p)
    p = flt("carat", "Carat", 1.0, 0.01, 20, "Target weight (1 ct = 0.2 g), from the stone's density.", True)
    p.setConditional(T.parmCondType.HideWhen, "{ size_mode == 0 }")
    cut.addParmTemplate(p)
    cut.addParmTemplate(flt("ratio", "Length/Width Ratio", cut0["ratio"], 0.5, 3, "Outline length divided by width.", True))
    prop = T.FolderParmTemplate("proportions", "Proportions (% of width)",
                                folder_type=T.folderType.Simple)
    prop.addParmTemplate(flt("table", "Table", cut0["table"], 20, 90, "Table width.", hide=idx(("rose", "cabochon"))))
    prop.addParmTemplate(flt("crown", "Crown Height", cut0["crown"], 0, 60, "Height from the girdle to the table (dome height for rose/cabochon).", True))
    prop.addParmTemplate(flt("pavilion", "Pavilion Depth", cut0["pavilion"], 5, 80, "Depth from the girdle to the culet / keel.", True, hide=idx(("rose", "cabochon"))))
    prop.addParmTemplate(flt("girdle", "Girdle Thickness", cut0["girdle"], 0, 15, "Thickness of the girdle band.", True))
    prop.addParmTemplate(flt("star", "Star Length", 50, 10, 90, "How far the star facets reach toward the girdle.", hide=idx(("step", "rose", "cabochon"))))
    prop.addParmTemplate(flt("lower_half", "Lower Half Length", 77, 40, 95, "How far the lower girdle facets reach toward the culet.", hide=idx(("step", "rose", "cabochon"))))
    prop.addParmTemplate(flt("culet", "Culet Size", 0, 0, 30, "Open culet (% of pavilion depth). 0 = pointed.", True, hide=idx(("step", "rose", "cabochon"))))
    prop.addParmTemplate(integ("mains", "Main Facets", 8, 3, 16, "Number of main facets (8 for a brilliant, 6 for a rose).", hide=idx(("step", "cabochon"))))
    prop.addParmTemplate(integ("crown_steps", "Crown Steps", 3, 1, 6, "Rows of step facets on the crown.", hide=idx(("brilliant", "rose", "cabochon"))))
    prop.addParmTemplate(integ("pav_steps", "Pavilion Steps", 4, 1, 8, "Rows of step facets on the pavilion.", hide=idx(("brilliant", "rose", "cabochon"))))
    cut.addParmTemplate(prop)
    shape = T.FolderParmTemplate("shape", "Outline", folder_type=T.folderType.Simple)
    shape.addParmTemplate(flt("corner", "Corner Cut", cut0["corner"], 0, 0.9, "Size of the cut corners (emerald, asscher, radiant, princess).", True, hide=idk(("octagon",))))
    shape.addParmTemplate(flt("squareness", "Squareness", cut0["squareness"], 2, 8, "2 = oval, higher = squarer cushion.", True, hide=idk(("cushion",))))
    shape.addParmTemplate(flt("taper", "Taper", cut0["taper"], 0.05, 1, "Width of the narrow end of a tapered baguette.", True, hide=idk(("taper",))))
    p = T.ToggleParmTemplate("double_cab", "Double Cabochon", False, help="Dome on both sides instead of a flat base.")
    p.setConditional(T.parmCondType.HideWhen, " ".join("{ cut != %d }" % i for i, f in enumerate(fam) if f == "cabochon"))
    shape.addParmTemplate(p)
    cut.addParmTemplate(shape)
    cut.addParmTemplate(T.MenuParmTemplate("units", "Output Units", ["m", "cm", "mm"],
                                           ["Meters (1 unit = 1 m)", "Centimeters", "Millimeters"],
                                           default_value=0, help="Scene scale of the output geometry."))

    st = T.FolderParmTemplate("stone_tab", "Stone", folder_type=T.folderType.Tabs)
    d = STONES[0]
    st.addParmTemplate(T.MenuParmTemplate("stone", "Stone", [str(i) for i in range(len(STONES) + 1)],
                                          [x[0] for x in STONES] + ["Custom"], default_value=0,
                                          script_callback=CB_STONE,
                                          script_callback_language=T.scriptLanguage.Python,
                                          help="Loads the stone's IOR, dispersion, density and colour."))
    st.addParmTemplate(flt("ior", "IOR", d[1], 1, 3, "Refractive index.", True))
    st.addParmTemplate(flt("abbe", "Dispersion (Abbe Number)", abbe(d[1], d[2]), 10, 100,
                           "Lower = more fire. Diamond ~55, moissanite ~28, quartz ~74.", True))
    st.addParmTemplate(flt("dispersion_scale", "Dispersion Scale", 1, 0, 2, "0 disables dispersion (faster renders).", True))
    st.addParmTemplate(T.FloatParmTemplate("color", "Color", 3, d[4], naming_scheme=T.parmNamingScheme.RGBA,
                                           look=T.parmLook.ColorSquare, help="Body colour reached after the absorption distance."))
    st.addParmTemplate(flt("absorption_mm", "Absorption Distance (mm)", 4, 0.1, 20,
                           "Light travelling this far inside the stone takes the full colour. Smaller = deeper colour.", True))
    st.addParmTemplate(flt("roughness", "Roughness", 0, 0, 0.3, "Facet polish. 0 = perfect polish.", True))
    st.addParmTemplate(flt("density", "Density (g/cm3)", d[3], 1, 7, "Used for the carat weight.", True))
    return cut, st


def _check_license():
    if hou.licenseCategory() not in (hou.licenseCategoryType.Indie, hou.licenseCategoryType.Commercial):
        raise hou.Error("Build MKE Gem from an Indie session, not %s" % hou.licenseCategory())


def _source():
    with open(os.path.join(_HERE, "mke_gems.py"), "r", encoding="utf-8-sig") as f:
        return f.read()


HELP = '''= MKE Gem =

#type: node
#context: sop

"""Procedural cut gemstone: %d cuts with exact planar facets, carat weight and per-stone optics."""

Round brilliant, oval, pear, marquise, heart, cushion, princess, radiant,
trillion, old european, old mine, emerald, asscher, baguette, tapered
baguette, hexagon, rose cut and cabochon. Changing __Cut__ loads the cut's
standard proportions (%% of the width, as on a grading report); changing
__Stone__ loads IOR, dispersion, density and colour.

The gem is Y up with the girdle centred on the origin. Prim attribute
`facet` names each facet; groups `crown`, `girdle`, `pavilion`.
Detail attributes: `carat`, `width_mm`, `length_mm`, `depth_mm`, `cut`,
`stone`, `ior`, `abbe`.

The LOP version (Solaris) also creates the Karma material (OpenPBR:
specular IOR, dispersion Abbe number, transmission colour and depth).
For clean renders raise the Karma refraction limit (12+) and use enough
pixel samples: dispersion is spectral.
''' % len(CUTS)


def _sop_network(sub):
    py = sub.createNode("python", "generate")
    py.parm("python").set("node = hou.pwd()\nnode.parent().hdaModule().cook(node.parent(), node.geometry())\n")
    nrm = sub.createNode("normal", "facet_normals")
    nrm.setInput(0, py)
    cab = [i for i, c in enumerate(CUTS) if c[1] == "cabochon"][0]
    nrm.parm("type").set(1)                           # vertex normals
    nrm.parm("cuspangle").setExpression('if(ch("../cut") == %d, 60, 0.5)' % cab)
    out = sub.createNode("output", "OUT")
    out.setInput(0, nrm)
    out.setDisplayFlag(True)
    out.setRenderFlag(True)
    return out


def _group(extra=()):
    g = hou.ParmTemplateGroup()
    for t in extra:
        g.append(t)
    for t in _interface():
        g.append(t)
    return g


def _make(sub, type_name, path, label, icon, source, help_, ninputs=0):
    g = _group()
    hda = sub.createDigitalAsset(name=type_name, hda_file_name=path, description=label,
                                 min_num_inputs=0, max_num_inputs=ninputs)
    d = hda.type().definition()
    d.setParmTemplateGroup(g)
    d.addSection("PythonModule", source)
    d.setExtraFileOption("PythonModule/IsPython", True)
    d.addSection("Help", help_)
    d.setIcon(icon)
    d.setExtraFileOption("UnlockOnCreate", False)
    return hda, d


def build_sop(path=SOP_FILE):
    _check_license()
    sub = hou.node("/obj").createNode("geo", "gem_build").createNode("subnet", "mke_gem")
    _sop_network(sub)
    hda, d = _make(sub, SOP_TYPE, path, "MKE Gem", "SOP_platonic", _source(), HELP)
    d.addSection("Tools.shelf", _shelf("SOP", "Generate"))
    d.save(path, hda)
    hda.parent().destroy()
    hou.hda.installFile(path)
    return path


def build_lop(path=LOP_FILE):
    """LOP: gem prim + OpenPBR material. Its parms drive the SOP gem inside."""
    _check_license()
    hou.hda.installFile(SOP_FILE)
    sub = hou.node("/stage").createNode("subnet", "mke_gem")
    prim = hou.StringParmTemplate("primpath", "Prim Path", 1, ("/gems/$OS",),
                                  string_type=hou.stringParmType.Regular,
                                  help="USD prim of the gem. Its material goes to /materials/<node name>.")
    g = _group([prim])
    sub.setParmTemplateGroup(g)

    sc = sub.createNode("sopcreate", "gem")
    sc.setInput(0, sub.indirectInputs()[0])
    sc.parm("primpath").set('`chs("../primpath")`')
    sc.parm("enable_pathprefix").set(1)
    sc.parm("pathprefix").set('`chs("../primpath")`')
    create = sc.node("sopnet/create")
    for c in create.children():
        c.destroy()
    gem = create.createNode(SOP_TYPE, "gem")
    out = create.createNode("output", "OUT")
    out.setInput(0, gem)
    out.setDisplayFlag(True)
    for p in gem.parms():
        if sub.parm(p.name()) is not None:
            p.set(sub.parm(p.name()))             # channel reference to the LOP's parm

    lib = sub.createNode("materiallibrary", "gem_material")
    lib.setInput(0, sc)
    lib.parm("matpathprefix").set('/materials/`opname("..")`/')
    sh = lib.createNode("mtlxopen_pbr_surface", "gem")
    up = "../../"
    sh.parm("specular_ior").setExpression('ch("%sior")' % up)
    sh.parm("specular_roughness").setExpression('ch("%sroughness")' % up)
    sh.parm("transmission_weight").set(1)
    for c in "rgb":
        sh.parm("transmission_color" + c).setExpression('ch("%scolor%s")' % (up, c))
    sh.parm("transmission_depth").setExpression(
        'ch("{0}absorption_mm") * if(ch("{0}units") == 0, 0.001, if(ch("{0}units") == 1, 0.01, 1))'.format(up))
    sh.parm("transmission_dispersion_abbe_number").setExpression('ch("%sabbe")' % up)
    sh.parm("transmission_dispersion_scale").setExpression('ch("%sdispersion_scale")' % up)
    lib.parm("materials").set(1)
    lib.parm("matnode1").set("gem")
    lib.parm("assign1").set(1)
    lib.parm("geopath1").set('`chs("../primpath")`')
    sub.node("output0").setInput(0, lib)
    sub.layoutChildren()

    hda = sub.createDigitalAsset(name=LOP_TYPE, hda_file_name=path, description="MKE Gem",
                                 min_num_inputs=0, max_num_inputs=1)
    d = hda.type().definition()
    d.setParmTemplateGroup(g)
    d.addSection("PythonModule", _source())
    d.setExtraFileOption("PythonModule/IsPython", True)
    d.addSection("Help", HELP.replace("#context: sop", "#context: lop"))
    d.setIcon("SOP_platonic")
    d.addSection("Tools.shelf", _shelf("LOP", "Generate"))
    d.setExtraFileOption("UnlockOnCreate", False)
    d.save(path, hda)
    hda.destroy()
    hou.hda.installFile(path)
    return path


def _shelf(ctx, submenu):
    return """<?xml version="1.0" encoding="UTF-8"?>
<shelfDocument>
  <tool name="$HDA_DEFAULT_TOOL" label="$HDA_LABEL" icon="$HDA_ICON">
    <toolMenuContext name="viewer"><contextNetType>%s</contextNetType></toolMenuContext>
    <toolMenuContext name="network"><contextOpType>$HDA_TABLE_AND_NAME</contextOpType></toolMenuContext>
    <toolSubmenu>MKE</toolSubmenu>
    <script scriptType="python"><![CDATA[import %stoolutils
%stoolutils.genericTool(kwargs, '$HDA_NAME')]]></script>
  </tool>
</shelfDocument>
""" % (ctx, "sop" if ctx == "SOP" else "lop", "sop" if ctx == "SOP" else "lop")


def build():
    return build_sop(), build_lop()


# --------------------------------------------------------------------------
if __name__ == "__main__":
    for i, c in enumerate(CUTS):
        s = cut_settings(i)
        s["mains"] = c[3] or 8
        if True:
            pts, polys = weld(gem_faces(i, s))
            names = set(n for _, n in polys)
            nedges = len(set(tuple(sorted((ids[k], ids[(k + 1) % len(ids)])))
                             for ids, _ in polys for k in range(len(ids))))
            euler = len(pts) - nedges + len(polys)
            vol = volume(pts, polys)
            assert "box" not in names, (c[0], names)
            assert euler == 2, (c[0], euler)
            assert vol > 0, (c[0], vol)
            print("%-17s faces %4d  vol %.4f  %s" % (c[0], len(polys), vol, sorted(names)))
    print("ok")
