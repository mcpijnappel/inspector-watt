#!/usr/bin/env python3
"""Makes host-setup/compose.standalone.yaml, the compose file that works alone (an install without the repository), from
compose.yaml and the modules' compose files: no include, no build, the same services.

  python3 host-setup/standalone.py            write it (after a change to compose.yaml or a module's compose file)
  python3 host-setup/standalone.py --check    is it up to date? (CI) And does setup.sh give access to the same devices
                                              as capture knows (KNOWN in capture/src/capture/ports.py)?

Works on the text, so it needs nothing but Python and keeps the comments.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "host-setup" / "compose.standalone.yaml"
HEAD = """\
# Inspector Watt: everything in one file, with the published images. Put it in a folder of its own as compose.yaml, next
# to a folder "data", and run:  docker compose up -d   Then open http://localhost:8080
# Settings go in a file .env next to it, e.g. (see the README, "Settings in .env"):
#   UID=1001                    your user and group id (id -u, id -g), if not 1000
#   GID=1001
#   COMPOSE_PROFILES=analyzer   the logic analyzer module
# The web UI has no login and only listens on this PC; WEB_BIND=0.0.0.0 opens it to your whole network.
# USB access: setup.sh (Settings > Instruments). Restart and shut down from the app: sudo sh setup.sh power
#
# Made from compose.yaml by host-setup/standalone.py: change that one.
"""
DATA = "      - ${DATA_DIR:-./data}:/data:z\n"
# Docker would make a missing ./data itself, as root, and the services (not root) couldn't write in it: refuse instead.
DATA_LONG = """\
      - type: bind
        source: ${DATA_DIR:-./data}  # make this folder yourself (mkdir data)
        target: /data
        bind:
          selinux: z
          create_host_path: false
"""


def indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def without(lines: list[str], key: str, depth: int) -> list[str]:
    """Without every block `key:` at this indent (and what's in it)."""
    out, skipping = [], False
    for ln in lines:
        if skipping and (not ln.strip() or indent(ln) > depth):
            continue
        skipping = indent(ln) == depth and ln.strip() == f"{key}:"
        if not skipping:
            out.append(ln)
    return out


def part(text: str, key: str) -> list[str]:
    """The lines of a top-level block, without its own line."""
    m = re.search(rf"^{key}:\n((?:[ \t].*\n|\n)*)", text, re.M)
    if not m:
        raise SystemExit(f"no '{key}:' block")
    return m.group(1).rstrip("\n").splitlines(keepends=True) or []


def standalone() -> str:
    main = (ROOT / "compose.yaml").read_text()
    paths = re.findall(r"^  - path: (\S+)$", main, re.M)
    services = part(main, "services") + ["\n"]
    for p in paths:
        services += ["\n", *part((ROOT / p).read_text(), "services"), "\n"]
    anchors = [ln + "\n" for ln in main.splitlines() if ln.startswith("x-")]
    volumes = part(main, "volumes")
    body = "".join(without(services, "build", 4)).replace(DATA, DATA_LONG).rstrip("\n")
    text = f"{HEAD}name: inspector-watt\n\n{''.join(anchors)}\nservices:\n{body}\n\nvolumes:\n{''.join(volumes)}\n"
    for word in ("include:", "build:", "./tools", "./modules", "additional_contexts"):
        if word in text:
            raise SystemExit(f"the stand-alone file still has {word!r}")
    return text


def check_known() -> None:
    tree = ast.parse((ROOT / "capture/src/capture/ports.py").read_text())
    node = next(n for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "KNOWN")
    theirs = [(f"{v}:{p or '*'}", kind, name) for (v, p), (kind, name) in ast.literal_eval(node.value).items()]
    text = (ROOT / "host-setup/setup.sh").read_text()
    ours = [tuple(ln.split(" ", 2)) for ln in re.search(r"known\(\) \{\n.*?\n(.*?)\nEOF", text, re.S).group(1).splitlines()]
    if ours != theirs:
        raise SystemExit(f"setup.sh and capture's ports.py don't know the same devices: {sorted(set(ours) ^ set(theirs))}")


def main() -> None:
    new = standalone()
    if "--check" in sys.argv[1:]:
        if not OUT.exists() or OUT.read_text() != new:
            raise SystemExit(f"{OUT.relative_to(ROOT)} isn't up to date: run python3 host-setup/standalone.py")
        check_known()
        print("up to date")
        return
    OUT.write_text(new)
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
