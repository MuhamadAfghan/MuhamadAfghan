#!/usr/bin/env python3
"""Builds the GitHub profile README for github.com/MuhamadAfghan, styled after site.agann.my.id.

    python _build/build.py

Writes README.md and assets/*.svg, a dark and a light version of each. Two parts are live:
  * the newest projects, from the portfolio CMS at https://api.agann.my.id/portfolios
  * the contribution stats, from the GitHub GraphQL API (token from GITHUB_TOKEN, GH_TOKEN
    or `gh auth token`)
.github/workflows/readme.yml runs this every 6 hours and commits whatever changed. If either
source fails the script stops before writing anything, so the last good README stays up.

Every word is drawn as glyph outlines in Onest and Fira Code, the portfolio's own fonts:
GitHub serves SVG files with a Content-Security-Policy that blocks web fonts. The fonts, the
emoji and the icons are in _build/vendor (sources and licenses in vendor/NOTICE.md).
"""
import base64
import datetime as dt
import hashlib
import html
import io
import json
import os
import random
import re
import subprocess
import urllib.request
import xml.dom.minidom

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ASSETS = os.path.join(ROOT, "assets")
VENDOR = os.path.join(HERE, "vendor")
CACHE = os.path.join(HERE, ".cache")

SITE = "https://site.agann.my.id"
API = "https://api.agann.my.id/portfolios?status=published"
LOGIN = "MuhamadAfghan"
EMAIL = "muhamadafghanalzena@gmail.com"
LINKEDIN = "https://www.linkedin.com/in/muhamadafghan/"
INSTAGRAM = "https://instagram.com/_afgnn29"
CAL = "https://cal.com/muhamadafghan/schedule"
NEWEST = 4            # how many of the newest projects the README shows
W = 850               # the portfolio's content column is 851px wide in a 1280px window
WIB = dt.timezone(dt.timedelta(hours=7))
GREEN = "#16A34A"     # text-green-600, the dashboard's numbers in both themes


def fmt(v, nd=2):
    s = f"{v:.{nd}f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def esc(s):
    return html.escape(s, quote=True)


# --------------------------------------------------------------------------- fonts
class Font:
    def __init__(self, key, path, wght):
        tt = instancer.instantiateVariableFont(TTFont(os.path.join(VENDOR, path)), {"wght": wght})
        self.key = key
        self.tt = tt
        self.upm = tt["head"].unitsPerEm
        self.cmap = tt.getBestCmap()
        self.hmtx = tt["hmtx"].metrics
        self.order = {n: i for i, n in enumerate(tt.getGlyphOrder())}
        self.gs = tt.getGlyphSet()
        self._paths = {}
        self._kern = {}
        self._cov = {}
        self._pairs = self._lookups("GPOS", "kern", 2, 9)
        self._ligas = self._lookups("GSUB", "liga", 4, 7)

    def _lookups(self, tag, feature, wanted, ext):
        if tag not in self.tt or not self.tt[tag].table.FeatureList:
            return []
        table = self.tt[tag].table
        idx = []
        for fr in table.FeatureList.FeatureRecord:
            if fr.FeatureTag == feature:
                for li in fr.Feature.LookupListIndex:
                    if li not in idx:
                        idx.append(li)
        out = []
        for li in sorted(idx):
            lookup = table.LookupList.Lookup[li]
            subs = []
            for st in lookup.SubTable:
                lt = lookup.LookupType
                if lt == ext and hasattr(st, "ExtSubTable"):
                    lt, st = st.ExtensionLookupType, st.ExtSubTable
                if lt == wanted:
                    subs.append(st)
            if subs:
                out.append(subs)
        return out

    def _coverage(self, st):
        c = self._cov.get(id(st))
        if c is None:
            c = {g: i for i, g in enumerate(st.Coverage.glyphs)}
            self._cov[id(st)] = c
        return c

    def kern(self, a, b):
        key = (a, b)
        if key in self._kern:
            return self._kern[key]
        total = 0
        for subs in self._pairs:
            for st in subs:
                cov = self._coverage(st)
                if a not in cov:
                    continue
                val = None
                if st.Format == 1:
                    for rec in st.PairSet[cov[a]].PairValueRecord:
                        if rec.SecondGlyph == b:
                            val = (getattr(rec.Value1, "XAdvance", 0) or 0) if rec.Value1 else 0
                            break
                elif st.Format == 2:
                    c1 = st.ClassDef1.classDefs.get(a, 0)
                    c2 = st.ClassDef2.classDefs.get(b, 0)
                    rec = st.Class1Record[c1].Class2Record[c2]
                    val = (getattr(rec.Value1, "XAdvance", 0) or 0) if rec.Value1 else 0
                if val is not None:
                    total += val
                    break
        self._kern[key] = total
        return total

    def ligate(self, names):
        for subs in self._ligas:
            out, i = [], 0
            while i < len(names):
                hit = None
                for st in subs:
                    for lig in st.ligatures.get(names[i], []):
                        comp = list(lig.Component)
                        if names[i + 1:i + 1 + len(comp)] == comp:
                            hit = (lig.LigGlyph, len(comp))
                            break
                    if hit:
                        break
                if hit:
                    out.append(hit[0])
                    i += 1 + hit[1]
                else:
                    out.append(names[i])
                    i += 1
            names = out
        return names

    def shape(self, text, track=0.0):
        missing = [c for c in text if ord(c) not in self.cmap]
        if missing:
            raise ValueError(f"{self.key}: no glyph for {missing!r} in {text!r}")
        names = self.ligate([self.cmap[ord(ch)] for ch in text])
        xs, x, tr = [], 0.0, track * self.upm
        for i, n in enumerate(names):
            xs.append(x)
            adv = self.hmtx[n][0]
            if i + 1 < len(names):
                adv += self.kern(n, names[i + 1])
            x += adv + tr
        return names, xs, (x - tr) if names else 0.0

    def path(self, name):
        if name not in self._paths:
            pen = SVGPathPen(self.gs, ntos=lambda v: fmt(v, 1))
            self.gs[name].draw(pen)
            self._paths[name] = pen.getCommands()
        return self._paths[name]


SANS = Font("o", "onest/Onest[wght].ttf", 400)
SANSM = Font("p", "onest/Onest[wght].ttf", 500)
MONO = Font("f", "firacode/FiraCode[wght].ttf", 400)
LS = 0.3  # the site sets letter-spacing: 0.3px on body


def measure(font, size, s, ls=LS):
    return font.shape(s, ls / size)[2] * size / font.upm


def wrap(font, size, text, maxw, maxlines=None, ls=LS):
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if not cur or measure(font, size, trial, ls) <= maxw:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    if maxlines and len(lines) > maxlines:
        lines = lines[:maxlines]
        last = lines[-1]
        while measure(font, size, last + "…", ls) > maxw and " " in last:
            last = last.rsplit(" ", 1)[0]
        lines[-1] = last.rstrip(",;:—–- ") + "…"
    return lines


# --------------------------------------------------------------------------- icons
ICONS = json.load(open(os.path.join(VENDOR, "icons.json"), encoding="utf-8"))


def _kebab(k):
    return re.sub(r"[A-Z]", lambda m: "-" + m.group(0).lower(), k)


def _node(n):
    attrs = "".join(f' {_kebab(k)}="{esc(str(v))}"' for k, v in n["attr"].items())
    kids = "".join(_node(c) for c in n.get("child", []))
    return f"<{n['tag']}{attrs}>{kids}</{n['tag']}>" if kids else f"<{n['tag']}{attrs}/>"


EMOJI = re.search(r"<svg[^>]*>(.*)</svg>",
                  open(os.path.join(VENDOR, "fluent", "waving_hand_flat_default.svg"), encoding="utf-8").read(),
                  re.S).group(1).strip()


# --------------------------------------------------------------------------- themes
class Theme(dict):
    __getattr__ = dict.__getitem__


# Tailwind neutral scale, as the site uses it (html.dark / html.light).
THEMES = {
    "dark": Theme(
        name="dark", title="#E4E6EB", text="#D4D4D4", muted="#A3A3A3", faint="#737373",
        line="#262626", card="#1A1A1A", cardEdge="#2A2A2A", pill="#262626", pillEdge="#404040",
        ink="#FAFAFA", cardTitle="#D4D4D4", cardDesc="#A3A3A3", chipEdge="#404040",
        chipText="#D4D4D4", heat0="#262626", flagEdge="none", btnEdge="#404040",
    ),
    "light": Theme(
        name="light", title="#121212", text="#262626", muted="#525252", faint="#737373",
        line="#E5E5E5", card="#FFFFFF", cardEdge="#E5E5E5", pill="#FAFAFA", pillEdge="#D4D4D4",
        ink="#121212", cardTitle="#262626", cardDesc="#525252", chipEdge="#E5E5E5",
        chipText="#525252", heat0="#EBEDF0", flagEdge="#0000002E", btnEdge="#D4D4D4",
    ),
}
HEAT = {"FIRST_QUARTILE": "#9BE9A8", "SECOND_QUARTILE": "#40C463",
        "THIRD_QUARTILE": "#30A14E", "FOURTH_QUARTILE": "#216E39"}

REDUCED = "@media (prefers-reduced-motion: reduce){*{animation:none!important}}"


# --------------------------------------------------------------------------- svg doc
class Doc:
    def __init__(self, w, h, label):
        self.w, self.h, self.label = w, h, label
        self.defs = {}
        self.icons = {}
        self.extra = []
        self.out = []
        self.css = []

    def add(self, s):
        self.out.append(s)

    def glyph(self, font, name):
        key = f"{font.key}{font.order[name]}"
        if key not in self.defs:
            self.defs[key] = font.path(name)
        return key

    def text(self, x, y, s, font, size, fill=None, ls=LS, anchor="start", attrs=""):
        """Returns (svg, width_px)."""
        names, xs, w = font.shape(s, ls / size)
        k = size / font.upm
        wpx = w * k
        if anchor == "end":
            x -= wpx
        elif anchor == "middle":
            x -= wpx / 2
        uses = "".join(
            (f'<use href="#{self.glyph(font, n)}" x="{fmt(gx, 1)}"/>' if gx else f'<use href="#{self.glyph(font, n)}"/>')
            for n, gx in zip(names, xs) if font.path(n))
        fill_attr = f' fill="{fill}"' if fill else ""
        svg = (f'<g{fill_attr} transform="translate({fmt(x)} {fmt(y)}) scale({fmt(k, 5)} {fmt(-k, 5)})"'
               f'{(" " + attrs) if attrs else ""}>{uses}</g>')
        return svg, wpx

    def put(self, *a, **kw):
        svg, w = self.text(*a, **kw)
        self.add(svg)
        return w

    def icon(self, name, x, y, size, color):
        """An icon from vendor/icons.json, its box's top-left corner at (x, y)."""
        tree = ICONS[name]
        a = tree["attr"]
        vb = [float(v) for v in a["viewBox"].split()]
        key = "i" + name
        if key not in self.icons:
            self.icons[key] = f'<g id="{key}">{"".join(_node(c) for c in tree["child"])}</g>'
        s = size / vb[3]
        tx, ty = x - vb[0] * s, y - vb[1] * s
        if a.get("stroke") not in (None, "none"):
            paint = (f' fill="none" stroke="{color}" stroke-width="{a.get("strokeWidth", "2")}"'
                     ' stroke-linecap="round" stroke-linejoin="round"')
        else:
            paint = f' fill="{color}"'
        return f'<use href="#{key}" transform="translate({fmt(tx)} {fmt(ty)}) scale({fmt(s, 4)})"{paint}/>'

    def render(self):
        defs = "".join(f'<path id="{k}" d="{d}"/>' for k, d in self.defs.items())
        css = "".join(self.css)
        style = f"<style>{css}{REDUCED}</style>" if css else ""
        w, h = fmt(self.w), fmt(self.h)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="{esc(self.label)}"><title>{esc(self.label)}</title>{style}'
            f"<defs>{''.join(self.extra)}{''.join(self.icons.values())}{defs}</defs>" + "".join(self.out) + "</svg>"
        )


def hline(d, x1, x2, y, color, sw=1):
    d.add(f'<path d="M{fmt(x1)} {fmt(y)}H{fmt(x2)}" stroke="{color}" stroke-width="{sw}"/>')


def header(d, t, icon, title, sub, right=None):
    """A dashboard section heading: rule, icon + title, subtitle."""
    hline(d, 0, W, 12.5, t.line)
    d.add(d.icon(icon, 0, 43, 20, t.title))
    d.put(30, 60, title, SANSM, 20, t.title)
    d.put(0, 88, sub, SANS, 16, t.muted)
    if right:
        d.put(W, 60, right, SANS, 14, t.muted, anchor="end")


# --------------------------------------------------------------------------- content
ABOUT = ("Seasoned Full-Stack Engineer with a strong passion for backend development. I specialize in "
         "architecting and building robust, scalable systems and APIs. I enjoy collaborating with teams to "
         "deliver high-performance, secure, and reliable web applications from the ground up.")

# The portfolio's own icon map (STACKS in its source, in its order): the name the CMS uses ->
# label shown, icon, colour (None = the theme's ink; the site paints those black). The homepage's
# "Tools that I have used" is this list; a project card shows the icon for a name in it and a
# plain chip for any other name, as the site does.
STACKS = {
    "GO": ("Go", "SiGo", "#3B82F6"), "Mysql": ("MySQL", "SiMysql", "#2563EB"),
    "Wireshark": ("Wireshark", "SiWireshark", "#3B82F6"), "Postgree": ("PostgreSQL", "SiPostgresql", "#3B82F6"),
    "Laragon": ("Laragon", "SiLaragon", "#3B82F6"), "Vercel": ("Vercel", "SiVercel", None),
    "XAMPP": ("XAMPP", "SiXampp", "#CA8A04"), "Github": ("GitHub", "SiGithub", None),
    "Sqlite": ("SQLite", "SiSqlite", "#EAB308"), "PHP": ("PHP", "SiPhp", "#3B82F6"),
    "JavaScript": ("JavaScript", "SiJavascript", "#FACC15"), "TypeScript": ("TypeScript", "SiTypescript", "#60A5FA"),
    "Next.js": ("Next.js", "SiNextdotjs", None), "React.js": ("React.js", "SiReact", "#0EA5E9"),
    "TailwindCSS": ("Tailwind CSS", "SiTailwindcss", "#67E8F9"), "Bootstrap": ("Bootstrap", "BsBootstrap", "#A855F7"),
    "GraphQL": ("GraphQL", "SiGraphql", "#DB2777"), "WordPress": ("WordPress", "SiWordpress", None),
    "Laravel": ("Laravel", "SiLaravel", "#EF4444"), "Material UI": ("Material UI", "SiMui", "#38BDF8"),
    "Vite": ("Vite", "SiVite", "#A855F7"), "Prisma": ("Prisma", "SiPrisma", "#10B981"),
    "Firebase": ("Firebase", "SiFirebase", "#EAB308"),
    "Artificial Intelligence": ("Artificial Intelligence", "BsRobot", "#F43F5E"),
    "VS Code": ("VS Code", "VscVscode", "#2563EB"), "MongoDB": ("MongoDB", "SiMongodb", "#22C55E"),
    "Vue.js": ("Vue.js", "SiVuedotjs", "#22C55E"), "Node.js": ("Node.js", "SiNodedotjs", "#16A34A"),
    "Redux": ("Redux", "SiRedux", "#A855F7"), "Webpack": ("Webpack", "SiWebpack", "#3B82F6"),
    "Nginx": ("Nginx", "SiNginx", "#22C55E"), "CSS": ("CSS", "SiCss3", "#93C5FD"),
    "Socket": ("Socket.IO", "SiSocketdotio", None), "Express": ("Express", "SiExpress", None),
    "Jquery": ("jQuery", "SiJquery", None),
}
# used across the CMS projects but not on the site's list
TOOLS = list(STACKS.values()) + [
    ("Docker", "SiDocker", "#0EA5E9"), ("Flutter", "SiFlutter", "#38BDF8"), ("Python", "SiPython", "#60A5FA"),
    ("Redis", "SiRedis", "#EF4444"), ("Supabase", "SiSupabase", "#10B981"),
]
CHIP = {"supabase": "Supabase"}  # tidier labels for the names a card shows as chips

SOCIAL = [  # key, label, icon, background, link
    ("email", "Email", "BsEnvelopeAtFill", "#16A34A", f"mailto:{EMAIL}"),
    ("linkedin", "LinkedIn", "BsLinkedin", "#3B82F6", LINKEDIN),
    ("instagram", "Instagram", "BsInstagram", "#C2410C", INSTAGRAM),
    ("website", "Website", "FiGlobe", "#000000", SITE),
]


# --------------------------------------------------------------------------- live data
def http(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": f"{LOGIN}-readme-builder", **(headers or {})})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read()


def cached(url):
    os.makedirs(os.path.join(CACHE, "covers"), exist_ok=True)
    path = os.path.join(CACHE, "covers", hashlib.sha1(url.encode()).hexdigest())
    if not os.path.exists(path):
        data = http(url)
        with open(path, "wb") as f:
            f.write(data)
    with open(path, "rb") as f:
        return f.read()


def github_token():
    for k in ("GITHUB_TOKEN", "GH_TOKEN"):
        if os.environ.get(k):
            return os.environ[k]
    return subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True).stdout.strip()


def contributions():
    q = ("query($login:String!){user(login:$login){contributionsCollection{contributionCalendar{"
         "totalContributions weeks{contributionDays{date contributionCount contributionLevel weekday}}}}}}")
    body = json.dumps({"query": q, "variables": {"login": LOGIN}}).encode()
    res = json.loads(http("https://api.github.com/graphql", body,
                          {"Authorization": f"bearer {github_token()}", "Content-Type": "application/json"}))
    if res.get("errors"):
        raise RuntimeError(res["errors"])
    cal = res["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    weeks = [w["contributionDays"] for w in cal["weeks"]]
    days = [d for w in weeks for d in w]
    total = cal["totalContributions"]
    return {
        "weeks": weeks,
        "total": total,
        "week": sum(d["contributionCount"] for d in weeks[-1]),
        "best": max(d["contributionCount"] for d in days),
        "avg": round(total / len(days)),
    }


def projects():
    items = json.loads(http(API))["data"]
    items = [p for p in items if p.get("slug") and p.get("images")]
    newest = sorted(items, key=lambda p: p["created_at"], reverse=True)[:NEWEST]
    out = []
    for p in newest:
        img = sorted(p["images"], key=lambda i: (i.get("sort_order") is None, i.get("sort_order") or 0))[0]
        out.append({
            "title": p["title"].strip(),
            "slug": p["slug"],
            "summary": " ".join((p.get("summary") or "").split()),
            "featured": bool(p.get("featured")),
            "tech": [t["name"] for t in (p.get("techStacks") or [])],
            "cover": img["url"],
        })
    return out, len(items)


def cover_jpeg(url, w, h):
    """The cover cropped like the site's object-cover, as base64 JPEG."""
    im = Image.open(io.BytesIO(cached(url))).convert("RGB")
    iw, ih = im.size
    want = h / w
    if ih / iw > want:
        nh = round(iw * want)
        top = (ih - nh) // 2
        im = im.crop((0, top, iw, top + nh))
    else:
        nw = round(ih / want)
        left = (iw - nw) // 2
        im = im.crop((left, 0, left + nw, ih))
    im = im.resize((w, h), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=74, optimize=True, progressive=True)
    return base64.b64encode(buf.getvalue()).decode()


# --------------------------------------------------------------------------- sections
def flag(d, t, x, y, w=21, h=14, r=2.5):
    d.add(f'<rect x="{fmt(x)}" y="{fmt(y)}" width="{w}" height="{h}" rx="{r}" fill="#FFFFFF"/>')
    d.add(f'<path d="M{fmt(x)} {fmt(y + h / 2)}V{fmt(y + r)}a{r} {r} 0 0 1 {r} -{r}H{fmt(x + w - r)}'
          f'a{r} {r} 0 0 1 {r} {r}V{fmt(y + h / 2)}Z" fill="#DC2626"/>')
    if t.flagEdge != "none":
        d.add(f'<rect x="{fmt(x + .4)}" y="{fmt(y + .4)}" width="{w - .8}" height="{h - .8}" rx="{r - .4}" '
              f'fill="none" stroke="{t.flagEdge}" stroke-width=".8"/>')


def hero(t):
    d = Doc(W, 0, "Hi, I'm Afgan 👋 Based in Bogor, Indonesia · Web Freelancer · Open To Work. " + ABOUT)
    tw = d.put(0, 40, "Hi, I'm Afgan", SANSM, 30, t.title)
    es, ex, ey = 30, tw + 16, 40 - 25
    ox, oy = ex + es * .28, ey + es * .86          # the wrist: the hand waves from here
    d.css.append(
        f".wv{{transform-box:view-box;transform-origin:{fmt(ox)}px {fmt(oy)}px;"
        "animation:wv 2.2s ease-in-out .5s 3}"
        "@keyframes wv{0%,60%,100%{transform:rotate(0)}10%,30%{transform:rotate(14deg)}"
        "20%{transform:rotate(-8deg)}40%{transform:rotate(-4deg)}50%{transform:rotate(10deg)}}")
    d.add(f'<g class="wv"><g transform="translate({fmt(ex)} {fmt(ey)}) scale({fmt(es / 32, 4)})">{EMOJI}</g></g>')

    x, y = 0, 74
    for label, has_flag in (("Based in Bogor, Indonesia", True), ("Web Freelancer", False), ("Open To Work", False)):
        d.add(f'<circle cx="{fmt(x + 3)}" cy="{y - 5}" r="2.4" fill="{t.faint}"/>')
        x += 15
        x += d.put(x, y, label, SANS, 15, t.muted)
        if has_flag:
            flag(d, t, x + 9, y - 12)
            x += 9 + 21
        x += 26
    y = 124
    for line in wrap(SANS, 16, ABOUT, W):
        d.put(0, y, line, SANS, 16, t.text)
        y += 32
    d.h = y - 32 + 22
    return d


def tools(t):
    pad, ic, gap_i, h, gap = 20, 20, 9, 40, 14
    d = Doc(W, 258, "Tools that I have used: " + ", ".join(x[0] for x in TOOLS) + ".")
    # the homepage's own section heading: a rule, then a plain title (no icon, no subtitle)
    hline(d, 0, W, 12.5, t.line)
    d.put(0, 61, "Tools That I Have Used", SANSM, 20, t.text)
    order = TOOLS[:]
    random.Random(29).shuffle(order)
    rows = [order[i::3] for i in range(3)]
    pid = 0
    d.extra.append(
        '<linearGradient id="fadeG" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/>'
        '<stop offset=".18" stop-color="#fff"/><stop offset=".82" stop-color="#fff"/>'
        '<stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>'
        f'<mask id="fade" maskUnits="userSpaceOnUse" x="0" y="0" width="{W}" height="{d.h}">'
        f'<rect width="{W}" height="{d.h}" fill="url(#fadeG)"/></mask>')
    body = []
    for k, row in enumerate(rows):
        x, uses = 0.0, []
        for label, icon, color in row:
            svg, tw = d.text(pad + ic + gap_i, 25.3, label, SANS, 15, t.ink)
            pw = pad + ic + gap_i + tw + pad
            d.extra.append(
                f'<g id="pill{pid}"><rect x=".4" y=".4" width="{fmt(pw - .8)}" height="{h - .8}" rx="{(h - .8) / 2}" '
                f'fill="{t.pill}" stroke="{t.pillEdge}" stroke-width=".8"/>'
                f'{d.icon(icon, pad, (h - ic) / 2, ic, color or t.ink)}{svg}</g>')
            uses.append(f'<use href="#pill{pid}" x="{fmt(x)}"/>' if x else f'<use href="#pill{pid}"/>')
            x += pw + gap
            pid += 1
        period = x
        d.extra.append(f'<g id="row{k}">{"".join(uses)}</g>')
        secs = period / 26
        a, b = (0, -period) if k % 2 == 0 else (-period, 0)
        d.css.append(f".m{k}{{animation:m{k} {fmt(secs, 1)}s linear infinite}}"
                     f"@keyframes m{k}{{from{{transform:translateX({fmt(a)}px)}}to{{transform:translateX({fmt(b)}px)}}}}")
        if k % 2:
            d.css.append(f".m{k}{{transform:translateX({fmt(-period)}px)}}")
        body.append(f'<g transform="translate(0 {96 + k * (h + 16)})"><g class="m{k}">'
                    f'<use href="#row{k}"/><use href="#row{k}" x="{fmt(period)}"/></g></g>')
    d.add(f'<g mask="url(#fade)">{"".join(body)}</g>')
    return d


def contrib(t, c, today):
    d = Doc(W, 372, f"Contributions: {c['total']} in the last year, {c['week']} this week, "
                    f"best day {c['best']}, about {c['avg']} a day.")
    header(d, t, "BsGithub", "Contributions", "My contributions from last year on GitHub.")
    d.put(W, 88, f"@{LOGIN}", MONO, 13, t.faint, ls=0, anchor="end")
    cw, top, ch = (W - 36) / 4, 108, 76
    for i, (label, value, suffix) in enumerate((("Total", c["total"], ""), ("This Week", c["week"], ""),
                                                ("Best Day", c["best"], ""), ("Average", c["avg"], "/ day"))):
        x = i * (cw + 12)
        d.add(f'<rect x="{fmt(x + .5)}" y="{top + .5}" width="{fmt(cw - 1)}" height="{ch - 1}" rx="11.5" '
              f'fill="{t.card}" stroke="{t.cardEdge}"/>')
        d.put(x + 16, top + 29, label, SANS, 14, t.muted)
        vw = d.put(x + 16, top + 61, str(value), SANSM, 24, GREEN)
        if suffix:
            d.put(x + 16 + vw + 7, top + 61, suffix, SANS, 14, t.muted)

    weeks = c["weeks"]
    gap = 3
    pitch = (W + gap) / len(weeks)
    cell = pitch - gap
    gy = 226
    last = -9
    for i, w in enumerate(weeks):
        m = dt.date.fromisoformat(w[0]["date"])
        prev = dt.date.fromisoformat(weeks[i - 1][0]["date"]) if i else None
        if (prev is None or m.month != prev.month) and i - last >= 3 and i < len(weeks) - 2:
            d.put(i * pitch, gy - 10, m.strftime("%b"), SANS, 12, t.muted)
            last = i
    cols = []
    for i, w in enumerate(weeks):
        rects = "".join(
            f'<rect x="{fmt(i * pitch)}" y="{fmt(gy + day["weekday"] * pitch)}" width="{fmt(cell)}" '
            f'height="{fmt(cell)}" rx="2.5" fill="{HEAT.get(day["contributionLevel"], t.heat0)}"/>'
            for day in w)
        cols.append(f'<g class="hc" style="animation-delay:{fmt(.25 + i * .014, 3)}s">{rects}</g>')
    d.css.append(".hc{animation:hc .55s cubic-bezier(.2,.7,.3,1) both}"
                 "@keyframes hc{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:none}}")
    d.add("".join(cols))

    ly = gy + 7 * pitch - gap + 26
    x = d.put(0, ly, "Less", SANS, 12, t.muted) + 8
    for fill in (t.heat0, *HEAT.values()):
        d.add(f'<rect x="{fmt(x)}" y="{fmt(ly - 10)}" width="11" height="11" rx="2" fill="{fill}"/>')
        x += 14
    d.put(x + 5, ly, "More", SANS, 12, t.muted)
    d.put(W, ly, f"Last update: {today:%d %b %Y}", SANS, 12, t.faint, anchor="end")
    d.h = ly + 12
    return d


def projects_head(t, count):
    d = Doc(W, 104, "Projects: several projects that I have worked on, both private and open source.")
    header(d, t, "FiCoffee", "Projects", "Several projects that I have worked on, both private and open source.",
           right=f"View all {count} →")
    return d


CARD_GAP = 16
CARD_W = (W - CARD_GAP) / 2
COVER_H = round(CARD_W * .48)


def card_text(p):
    maxw = CARD_W - 40
    return wrap(SANS, 18, p["title"], maxw, 2), wrap(SANS, 15, p["summary"], maxw, 7)


def card_height(p):
    """Cover, title, summary, then the tech row, spaced as on the site's /projects."""
    title, desc = card_text(p)
    y = COVER_H + 39 + (len(title) - 1) * 28
    if desc:
        y += 33 + (len(desc) - 1) * 24.4
    return round(y + 26 + 20 + 22)


def project_card(t, p, side, card_h):
    CARD_H = card_h
    d = Doc(W / 2, CARD_H, f"{p['title']}. {p['summary']}")
    x0 = 0 if side == "l" else W / 2 - CARD_W
    cw, r = CARD_W, 12
    d.add(f'<rect x="{fmt(x0 + .5)}" y=".5" width="{fmt(cw - 1)}" height="{CARD_H - 1}" rx="{r - .5}" fill="{t.card}"/>')
    d.extra.append(f'<clipPath id="cv"><path d="M{fmt(x0)} {r}a{r} {r} 0 0 1 {r} -{r}H{fmt(x0 + cw - r)}'
                   f'a{r} {r} 0 0 1 {r} {r}V{COVER_H}H{fmt(x0)}Z"/></clipPath>')
    jpeg = cover_jpeg(p["cover"], 760, round(760 * COVER_H / cw))
    d.add(f'<image href="data:image/jpeg;base64,{jpeg}" x="{fmt(x0)}" y="0" width="{fmt(cw)}" height="{COVER_H}" '
          f'preserveAspectRatio="xMidYMid slice" clip-path="url(#cv)"/>')
    d.add(f'<rect x="{fmt(x0 + .5)}" y=".5" width="{fmt(cw - 1)}" height="{CARD_H - 1}" rx="{r - .5}" '
          f'fill="none" stroke="{t.cardEdge}"/>')
    if p["featured"]:
        bw, bh = 92, 28
        bx = x0 + cw - bw
        d.add(f'<path d="M{fmt(bx)} 0H{fmt(bx + bw - r)}a{r} {r} 0 0 1 {r} {r}V{bh}H{fmt(bx + r)}'
              f'a{r} {r} 0 0 1 -{r} -{r}Z" fill="#BEF264"/>')
        d.add(d.icon("AiFillPushpin", bx + 9, 7, 14, "#022C22"))
        d.put(bx + 27, 19, "Featured", SANSM, 13, "#022C22")

    tx = x0 + 20
    title, desc = card_text(p)
    y = COVER_H + 20 + 19
    for line in title:
        d.put(tx, y, line, SANS, 18, t.cardTitle)
        y += 28
    y += 33 - 28
    for line in desc:
        d.put(tx, y, line, SANS, 15, t.cardDesc)
        y += 24.4

    x, iy = tx, CARD_H - 42
    for name in p["tech"]:
        if name in STACKS:
            _, icon, color = STACKS[name]
            d.add(d.icon(icon, x, iy, 20, color or t.title))
            x += 32
        else:
            svg, w = d.text(x + 8, iy + 15, CHIP.get(name, name), SANSM, 12, t.chipText)
            d.add(f'<rect x="{fmt(x + .4)}" y="{fmt(iy - .6)}" width="{fmt(w + 15.2)}" height="21.2" rx="5.6" '
                  f'fill="none" stroke="{t.chipEdge}" stroke-width=".8"/>{svg}')
            x += w + 16 + 12
    d.add(d.icon("FiArrowUpRight", x0 + cw - 20 - 18, iy + 1, 18, t.faint))
    return d


def contact_head(t):
    d = Doc(W, 142, "Contact: feel free to get in touch and let's have a discussion about how we can work together.")
    header(d, t, "BiRocket", "Contact",
           "Feel free to get in touch and let's have a discussion about how we can work together.")
    d.put(0, 132, "Find me on social media", SANSM, 16, t.title)
    return d


BTN_GAP = 16
BTN_W = (W - 3 * BTN_GAP) / 4


def social(t, i, label, icon, bg):
    d = Doc(W / 4, 44, label)
    x0 = i * (BTN_W + BTN_GAP) - i * W / 4
    d.add(f'<rect x="{fmt(x0 + .4)}" y="2.4" width="{fmt(BTN_W - .8)}" height="39.2" rx="7.6" '
          f'fill="{bg}" stroke="{t.btnEdge}" stroke-width=".8"/>')
    svg, tw = d.text(0, 0, label, SANS, 15, "#FAFAFA")
    start = x0 + (BTN_W - (16 + 8 + tw)) / 2
    d.add(d.icon(icon, start, 14, 16, "#FAFAFA"))
    d.put(start + 24, 27.3, label, SANS, 15, "#FAFAFA")
    return d


def call(t):
    d = Doc(W, 186, "Book a call: 1 on 1 chit-chat session, 30 minutes on Google Meet.")
    d.put(0, 22, "Book a Call", SANSM, 16, t.title)
    top, h, r = 42, 138, 16
    d.extra.append('<linearGradient id="tg" x1="0" y1="1" x2="1" y2="0">'
                   '<stop offset="0" stop-color="#042F2E"/><stop offset="1" stop-color="#115E59"/></linearGradient>')
    d.add(f'<rect x=".4" y="{top + .4}" width="{W - .8}" height="{h - .8}" rx="{r - .4}" fill="url(#tg)" '
          f'stroke="#14B8A6" stroke-width=".8"/>')
    d.put(24, top + 45, "1 on 1 Chit-chat Session", SANSM, 18, "#FFFFFF")
    d.put(24, top + 73, "Let’s find some time to talk about anything", SANS, 16, "#D4D4D4")
    d.add(d.icon("FiClock", 24, top + 97, 16, "#E5E5E5"))
    x = 24 + 22 + d.put(24 + 22, top + 110, "30 Minutes", SANS, 14, "#E5E5E5") + 22
    d.add(d.icon("FiVideo", x, top + 97, 16, "#E5E5E5"))
    d.put(x + 22, top + 110, "Google Meet", SANS, 14, "#E5E5E5")
    cx, cy = W - 24 - 26, top + h / 2
    d.add(f'<circle cx="{fmt(cx)}" cy="{fmt(cy)}" r="25.5" fill="#14B8A6" fill-opacity=".12" stroke="#2DD4BF"/>')
    d.add(d.icon("FiCalendar", cx - 11, cy - 11, 22, "#E5E5E5"))
    return d


# --------------------------------------------------------------------------- output
def write(written, name, fn, *args):
    label = None
    for th in ("dark", "light"):
        doc = fn(THEMES[th], *args)
        svg = doc.render()
        xml.dom.minidom.parseString(svg)  # fail loudly on malformed output
        ids = re.findall(r' id="([^"]+)"', svg)
        assert len(ids) == len(set(ids)), f"{name}: duplicate ids"
        fname = f"{name}-{th}.svg"
        with open(os.path.join(ASSETS, fname), "w", encoding="utf-8", newline="\n") as f:
            f.write(svg)
        written.add(fname)
        label = doc.label
    return label


def pic(name, alt, width=None, height=None):
    size = (f' width="{width}"' if width else "") + (f' height="{height}"' if height else "")
    return (f'<picture><source media="(prefers-color-scheme: dark)" srcset="assets/{name}-dark.svg">'
            f'<img src="assets/{name}-light.svg"{size} alt="{esc(alt)}"></picture>')


def row(cells):
    return "<p>" + "<!--\n-->".join(cells) + "</p>"


def build():
    # Fetch everything first: if a source is down, nothing on disk changes.
    c = contributions()
    newest, count = projects()
    today = dt.datetime.now(WIB).date()

    os.makedirs(ASSETS, exist_ok=True)
    out = set()
    md = ["<!-- Generated by _build/build.py and refreshed every 6 hours by .github/workflows/readme.yml: "
          "edit the script, not this file. -->", ""]

    md += [f'<p><a href="{SITE}">{pic("hero", write(out, "hero", hero), width="100%")}</a></p>', ""]
    md += [f'<p><a href="{SITE}">{pic("tools", write(out, "tools", tools), width="100%")}</a></p>', ""]
    md += [f'<p><a href="{SITE}/dashboard">{pic("contributions", write(out, "contributions", contrib, c, today), width="100%")}</a></p>', ""]
    md += [f'<p><a href="{SITE}/projects">{pic("projects", write(out, "projects", projects_head, count), width="100%")}</a></p>', ""]
    for r in range(0, len(newest), 2):
        pair = newest[r:r + 2]
        h = max(card_height(p) for p in pair)
        cells = []
        for j, (p, side) in enumerate(zip(pair, "lr")):
            name = f"project-{r + j + 1}"
            cells.append(f'<a href="{SITE}/projects/{p["slug"]}">'
                         f'{pic(name, write(out, name, project_card, p, side, h), width="50%")}</a>')
        md += [row(cells), ""]
    md += [f'<p><a href="{SITE}/contact">{pic("contact", write(out, "contact", contact_head), width="100%")}</a></p>', ""]
    cells = []
    for i, (key, label, icon, bg, href) in enumerate(SOCIAL):
        name = f"social-{key}"
        cells.append(f'<a href="{href}">{pic(name, write(out, name, social, i, label, icon, bg), width="25%")}</a>')
    md += [row(cells), ""]
    md += [f'<p><a href="{CAL}">{pic("call", write(out, "call", call), width="100%")}</a></p>', ""]

    for f in os.listdir(ASSETS):  # drop images this version no longer uses
        if f.endswith(".svg") and f not in out:
            os.remove(os.path.join(ASSETS, f))
    with open(os.path.join(ROOT, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(md))

    total = sum(os.path.getsize(os.path.join(ASSETS, f)) for f in out)
    print(f"README.md + {len(out)} svgs, {total / 1024:.0f} KB; {c['total']} contributions; "
          f"projects: {', '.join(p['slug'] for p in newest)}")


if __name__ == "__main__":
    build()
