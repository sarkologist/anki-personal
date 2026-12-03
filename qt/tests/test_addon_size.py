# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

"""No source file of this fork's own add-ons grows without limit.

Past LIMIT lines a file holds more than one part, and parallel agent branches
all edit it. Files already past the limit are listed in addon_size_baseline.json
at their size; they may shrink but not grow, and the list only ever goes down:
when a file shrinks, its entry goes down with it, and a change that raises an
entry, adds one or raises the limit fails against main's list. Split a file
that would grow past its entry.

Stdlib only, so CI's minilints job runs it on every pull request
(`python3 qt/tests/test_addon_size.py`) without building Anki.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "qt/tests/addon_size_baseline.json"
# Everything else under addons/ that git sees counts, whatever its extension.
NOT_SOURCE = {".md", ".json"}
FORK = "sarkologist/anki-personal"


def lines(path: Path) -> int | None:
    """None for a file that is not UTF-8 text (an image, audio): nothing to split."""
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None
    return text.count("\n") + (0 if text == "" or text.endswith("\n") else 1)


def counted(paths: list[str]) -> list[str]:
    return sorted(p for p in paths if Path(p).suffix not in NOT_SOURCE)


def source_files() -> list[str]:
    """Tracked files and new ones not ignored, so a new file counts before
    it is committed, and gitignored caches and user data never do."""
    # -z: without it git quotes non-ASCII paths, which then match no file.
    listed = git("ls-files", "-z", "-co", "--exclude-standard", "--", "addons")
    return counted(
        [
            p
            for p in listed.split("\0")
            if p and (ROOT / p).is_file() and lines(ROOT / p) is not None
        ]
    )


def well_formed(listing: Any, where: str) -> list[str]:
    # A limit or entry that isn't a whole number would let anything by.
    def whole(n: Any) -> bool:
        return isinstance(n, int) and not isinstance(n, bool) and n > 0

    if not isinstance(listing, dict) or not whole(listing.get("limit")):
        return [f'{where}: "limit" must be a whole number of lines']
    files = listing.get("files")
    if not isinstance(files, dict):
        return [f'{where}: "files" must be an object']
    return [
        f"{where}: {f}'s entry must be a whole number of lines"
        for f, n in files.items()
        if not whole(n)
    ]


def load_baseline() -> Any:
    return json.loads((ROOT / BASELINE).read_text(encoding="utf-8"))


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def base_ref() -> str:
    """main on the fork's remote: `origin` on CI, `upstream` in local clones
    whose origin is upstream Anki. ADDON_SIZE_BASE_REF overrides it."""
    if ref := os.environ.get("ADDON_SIZE_BASE_REF"):
        return ref
    try:
        remotes = git("remote", "-v").splitlines()
    except (OSError, subprocess.CalledProcessError):
        return "origin/main"
    for line in remotes:
        name, url, *_ = line.split()
        if FORK in url.removesuffix(".git"):
            return f"{name}/main"
    return "origin/main"


def base_listing(ref: str, run: Callable[..., str] = git) -> Any:
    """main's list; None if main has none yet; Ellipsis if there is no main.
    A list main has but that cannot be read (CI's blob-less checkout fetches
    it on demand) raises rather than skipping."""
    try:
        run("rev-parse", "--verify", f"{ref}^{{commit}}")
    except (OSError, subprocess.CalledProcessError):
        return ...
    if not run("ls-tree", "--name-only", ref, "--", BASELINE).strip():
        return None
    return json.loads(run("show", f"{ref}:{BASELINE}"))


def missing_base_problem(ref: str, required: bool) -> str | None:
    """Only CI's minilints job fetches main (ADDON_SIZE_REQUIRE_BASE); the
    macOS job's pull-request checkout has no main, and skips."""
    return f"{ref} is missing: the checkout must fetch it" if required else None


class AddonSize(unittest.TestCase):
    maxDiff = None

    def test_no_file_over_the_limit_unless_listed_and_listed_ones_do_not_grow(
        self,
    ) -> None:
        baseline = load_baseline()
        self.assertEqual(well_formed(baseline, BASELINE), [])
        limit, listed = baseline["limit"], baseline["files"]
        files = source_files()
        problems = []
        for f in files:
            n = lines(ROOT / f) or 0  # source_files() holds text only
            entry = listed.get(f)
            if entry is None:
                if n > limit:
                    problems.append(
                        f"{f}: {n} lines, over the limit of {limit}. Split it "
                        "along a seam it has (as chinese_frontier/fixes.py was "
                        "split out of collection.py)."
                    )
            elif n > entry:
                problems.append(
                    f"{f}: {n} lines, up from {entry}. It may only shrink: "
                    "split something out of it first."
                )
            elif n <= limit:
                problems.append(
                    f"{f}: {n} lines, now within the limit: take it out of {BASELINE}."
                )
            elif n < entry:
                problems.append(
                    f"{f}: {n} lines, down from {entry}: lower its entry in "
                    f"{BASELINE} to {n}."
                )
        problems += [
            f"{f} is listed in {BASELINE} but no longer exists: take it out."
            for f in listed
            if f not in files
        ]
        self.assertEqual(problems, [])

    def test_the_list_only_goes_down_from_mains(self) -> None:
        ref = base_ref()
        base = base_listing(ref)
        if base is ...:
            required = bool(os.environ.get("ADDON_SIZE_REQUIRE_BASE"))
            self.assertIsNone(missing_base_problem(ref, required))
            self.skipTest(f"no {ref} to compare with")
        if base is None:
            self.skipTest(f"{ref} has no {BASELINE} yet")
        baseline = load_baseline()
        self.assertEqual(
            well_formed(baseline, BASELINE) + well_formed(base, f"{ref}:{BASELINE}"),
            [],
        )
        problems = []
        if baseline["limit"] > base["limit"]:
            problems.append(
                f"the limit went up from {base['limit']} to {baseline['limit']}"
            )
        for f, n in baseline["files"].items():
            was = base["files"].get(f)
            if was is None:
                problems.append(f"{f} was added to the list (at {n})")
            elif n > was:
                problems.append(f"{f} went up from {was} to {n}")
        self.assertEqual(problems, [], "Split the file instead of raising the list.")


class RatchetMechanics(unittest.TestCase):
    """Ways the ratchet could pass or fail for the wrong reason."""

    def test_every_text_file_git_sees_counts_except_docs_and_data(self) -> None:
        listed = ["a/x.mjs", "a/y.tsx", "a/z.py", "a/README.md", "a/config.json"]
        self.assertEqual(counted(listed), ["a/x.mjs", "a/y.tsx", "a/z.py"])

    def test_a_binary_file_is_not_text_to_count(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "icon.png"
            image.write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe\x00")
            self.assertIsNone(lines(image))

    def test_a_base_list_that_cannot_be_read_fails_instead_of_skipping(
        self,
    ) -> None:
        def fake_git(*args: str) -> str:
            if args[0] == "show":
                raise subprocess.CalledProcessError(128, "git show")
            return BASELINE + "\n" if args[0] == "ls-tree" else "abc\n"

        with self.assertRaises(subprocess.CalledProcessError):
            base_listing("origin/main", fake_git)

    def test_a_base_without_the_list_has_none(self) -> None:
        def fake_git(*args: str) -> str:
            return "" if args[0] == "ls-tree" else "abc\n"

        self.assertIsNone(base_listing("origin/main", fake_git))

    def test_a_missing_main_fails_only_where_it_is_required(self) -> None:
        self.assertIsNone(missing_base_problem("origin/main", required=False))
        self.assertIn(
            "origin/main", missing_base_problem("origin/main", required=True) or ""
        )


if __name__ == "__main__":
    unittest.main()
