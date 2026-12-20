#!/usr/bin/env python3
"""Copies the icons the README uses out of a local react-icons install into vendor/icons.json.

    python _build/tools/extract_icons.py path/to/node_modules/react-icons

The portfolio at site.agann.my.id draws its icons with react-icons, so the README takes the
same ones. Run this only to add an icon; the build itself reads vendor/icons.json, which is
committed, so GitHub Actions never needs node_modules. Sources and licenses: vendor/NOTICE.md.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "vendor", "icons.json")

NAMES = [
    # brands (Simple Icons, CC0)
    "SiGo", "SiCss3", "SiReact", "SiTypescript", "SiNextdotjs", "SiVuedotjs", "SiWebpack", "SiVite",
    "SiNginx", "SiTailwindcss", "SiSqlite", "SiNodedotjs", "SiMysql", "SiSocketdotio", "SiJquery",
    "SiPhp", "SiLaragon", "SiPrisma", "SiMongodb", "SiExpress", "SiJavascript", "SiXampp", "SiVercel",
    "SiFirebase", "SiRedux", "SiWordpress", "SiLaravel", "SiGithub", "SiPostgresql", "SiWireshark",
    "SiGraphql", "SiMui", "SiDocker", "SiFlutter", "SiPython", "SiRedis", "SiSupabase",
    # Bootstrap Icons (MIT)
    "BsBootstrap", "BsRobot", "BsGithub", "BsEnvelopeAtFill", "BsLinkedin", "BsInstagram",
    # Feather (MIT)
    "FiCoffee", "FiCalendar", "FiClock", "FiVideo", "FiGlobe", "FiArrowUpRight",
    # VS Code Icons (CC BY 4.0)
    "VscVscode",
    # BoxIcons (MIT), Ant Design Icons (MIT)
    "BiRocket", "AiFillPushpin",
]


def main(root):
    sets = {}
    out = {}
    for name in NAMES:
        prefix = re.match(r"[A-Z][a-z]+", name).group(0).lower()
        if prefix not in sets:
            with open(os.path.join(root, prefix, "index.js"), encoding="utf-8") as f:
                sets[prefix] = f.read()
        m = re.search(r"function %s \(props\) \{\s*return GenIcon\((\{.*?\})\)\(props\);" % name, sets[prefix], re.S)
        if not m:
            sys.exit(f"{name}: not found in react-icons/{prefix}")
        out[name] = json.loads(m.group(1))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, separators=(",", ":"), sort_keys=True)
    print(f"{len(out)} icons -> {OUT} ({os.path.getsize(OUT) / 1024:.0f} KB)")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
