#!/usr/bin/env python3
"""Scan tracked files and non-ignored additions for private release identifiers."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SELF = Path(__file__).resolve().relative_to(ROOT)


class DigestRule:
    """Match private identifiers by salted SHA-256 digest, so this public file does not spell them out.

    ``exact`` identifiers match as whole tokens (letters and digits, optionally joined by dots or
    hyphens; case-insensitive). ``numbered`` identifiers may also be followed by digits.
    ``phrases`` maps a length to digests of CJK phrases of that length.
    Print the digest of a new identifier with ``python tools/check_public_hygiene.py --digest VALUE``.
    """

    _word = re.compile(r"[A-Za-z0-9]+(?:[.\-][A-Za-z0-9]+)*")
    _cjk = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]+")
    _max_parts = 4

    def __init__(self, salt, exact, numbered=(), phrases=None):
        self.salt = salt.encode("utf-8")
        self.exact = frozenset(exact)
        self.numbered = frozenset(numbered)
        self.phrases = {size: frozenset(items) for size, items in (phrases or {}).items()}

    def digest(self, value):
        return hashlib.sha256(self.salt + value.casefold().encode("utf-8")).hexdigest()

    def _word_hit(self, word):
        parts = re.split(r"([.\-])", word)
        count = (len(parts) + 1) // 2
        for start in range(count):
            if not parts[2 * start][:1].isalpha():
                continue
            for stop in range(start, min(count, start + self._max_parts)):
                candidate = "".join(parts[2 * start : 2 * stop + 1])
                if self.digest(candidate) in self.exact:
                    return True
                stem = candidate.rstrip("0123456789")
                if stem and self.digest(stem) in self.numbered:
                    return True
        return False

    def search(self, text):
        if any(self._word_hit(word) for word in set(self._word.findall(text))):
            return True
        for run in set(self._cjk.findall(text)):
            for size, digests in self.phrases.items():
                for offset in range(len(run) - size + 1):
                    if self.digest(run[offset : offset + size]) in digests:
                        return True
        return False


RULES = {
    "private account, host or project identifier": DigestRule(
        "research-orchestrator/public-hygiene/v2/",
        exact={
            "2aaae86d500070dec35624284a48b5b37ec9135dbcc457f40f25e9b6bbab8c2a",
            "3581c0dca051f2d5e645821167c5dffccd6ba3cc59a56713142c8f7fc256395a",
            "49d7787bdf0768136847a200c4ea3f46f0239fb1a0f1b290277d55fa96607075",
            "4f126556456d97e4c884d8ea87fc1bc3a91606eb7c8e96b64132d5d2cf5c96a3",
            "67772b01ef3142cea0c2d56f63a0bb17fa60f0ae0dc50b76d57a7ec869a23d77",
            "8cb54955e841c101d51cfff7e90b440958463748aa594f01318b54b734c2e834",
            "91f3c905dede6b88f296ff8dfd706b5d2b9a74d72ea39d2d6c700de54392ef20",
            "ace157f27491c06930ad31bfb44e5eab74afbbb84fb775a3682c42b83a29b0e3",
            "b59e2681fa274d03c3b466bd478f92835809cc93a6d37d3538a15ca3bcdec4d8",
            "b843259baa9182416bac56becb69955161c7716a00f8f7f51550b65c71c482a4",
            "d8a4ce682073553cea6c62025e5a703ecf13883b5bb9e7ebba5117fcd06e1c35",
            "e1dcc04a84bf66fd8c389f70b1a21dfaf75e5e87dd95f249b4356f598fbca40e",
        },
        numbered={
            "080bf4d9299e1459bf8ab9be1621d1734edd10e33f65ad92064affc21d88aa34",
        },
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
    if len(sys.argv) == 3 and sys.argv[1] == "--digest":
        print(RULES["private account, host or project identifier"].digest(sys.argv[2]))
        return 0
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
            # The digest rule is screened once per file; lines are searched only when the file has a hit.
            if isinstance(pattern, DigestRule) and not pattern.search(contents):
                continue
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
