#!/usr/bin/env python3
"""Scan tracked files and non-ignored additions for private release identifiers."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SELF = Path(__file__).resolve().relative_to(ROOT)
RULES = {
    "private account, host or project identifier": re.compile(
        r"(?<![\w.-])(?:seedna\d*|n\.sun|vm17|vm200-dna|sv002|pc001|humandb|nipptdatabase|canine|"
        r"seeDNA|p3-(?:ablation|multitier)-20261127|project-knowledge-network(?:-state)?)(?![\w.])",
        re.IGNORECASE,
    ),
    "absolute user home": re.compile(
        r"(?:/(?:home|Users)/|[a-z]:[/\\]+Users[/\\]+)[\w.-]+", re.IGNORECASE,
    ),
    "absolute project checkout": re.compile(r"(?:/mnt/[a-z]/|[a-z]:[/\\])projects[/\\]", re.IGNORECASE),
    "private network hostname": re.compile(
        r"\b(?:[\w-]+\.)+(?:internal|lan|corp|local|localdomain|ts\.net)\b",
        re.IGNORECASE,
    ),
}


def main() -> int:
    entries = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT
    )
    scanned = 0
    failures = 0
    for name in sorted(set(entries.split(b"\0")) - {b""}):
        path = Path(os.fsdecode(name))
        file = ROOT / path
        # Avoid dereferencing symlinks outside the checkout.
        if path == SELF or (not file.is_symlink() and not file.is_file()):
            continue
        scanned += 1
        if file.is_symlink():
            contents = os.readlink(file)
        else:
            raw = file.read_bytes()
            if b"\0" in raw:
                continue
            contents = raw.decode("utf-8-sig", errors="replace")
        for label, pattern in RULES.items():
            if pattern.search(path.as_posix()):
                failures += 1
                print(f"{path} (filename): {label}")
            for number, line in enumerate(contents.splitlines(), 1):
                if pattern.search(line):
                    failures += 1
                    print(f"{path}:{number}: {label}")
    if failures:
        print(f"Public hygiene failed ({failures} findings).")
        return 1
    print(f"Public hygiene passed ({scanned} files checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
