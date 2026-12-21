#!/usr/bin/env python3
"""List the lines of a diff whose safety may rest on how the code is used.

Why a script: on a large diff a reviewer reads `// never changed in place`,
believes it and moves on. The same reviewer flags the trap on a small diff.
What it misses is the line, not the rule, so the lines are found here, from
the outside, and every reviewer gets them as sites to settle.

Three kinds of site, on added lines of code files only:
  copy        a copy that may only go one level deep (Go maps.Clone,
              slices.Clone, maps.Copy, copy(), append([]T(nil), x...),
              *dst = *src, a struct copied from the receiver inside a
              Clone/Copy function; JS/TS object spread outside JSX and
              Object.assign; Python copy.copy and .copy()).
  field       a map, slice or pointer field added to a Go struct that has a
              Clone/Copy method, in the diff or in the repository: the Clone
              must now copy it too.
  convention  a comment that states a rule the code does not enforce
              ("never", "in place", "read-only", "callers must").

Copies and fields are printed before conventions, so a cap never hides them
under comment noise. Generated and vendored files are skipped.
A site is a lead, not a finding: the reviewer proves or drops it.

Usage:
    git diff <base> | python3 guard_sites.py [--max N] [--repo DIR]
    python3 guard_sites.py --diff-file FILE [--max N] [--repo DIR]

--repo (default: the current directory if it is a git repository) is where
Clone methods of types touched by the diff are looked up.
Prints one `file:line [kind] text` per site, then a count. Exit 0.
"""

import argparse
import os
import re
import subprocess
import sys

CODE_EXT = (".go", ".js", ".jsx", ".ts", ".tsx", ".vue", ".mjs", ".py")
SKIP_PATH = re.compile(
    r"(^|/)(vendor|node_modules)/|\.pb\.go$|_gen\.go$|\.gen\.go$|_templ\.go$|\.min\.js$"
)
GENERATED = re.compile(r"Code generated .*DO NOT EDIT")

COPY_FUNC = re.compile(
    r"\bfunc\s*\(\s*(\w+)\s+\*?\w+(?:\[[^\]]*\])?\s*\)\s*(Clone|Copy|Snapshot)\w*\s*\("
)
GO_COPY_CALL = re.compile(
    r"\b(maps\.Clone|slices\.Clone|maps\.Copy)\(|(^|[^.\w])copy\(|append\(\[\]\w+(\{\}|\(nil\)),"
)
GO_DEREF_COPY = re.compile(r"^\s*\*\w+\s*=\s*\*\w+\s*$")
GO_ASSIGN = re.compile(r"^\s*\w+\s*:?=\s*\*?(\w+)\s*$")
GO_STRUCT_START = re.compile(r"\btype\s+(\w+)\s+struct\s*\{")
GO_REF_FIELD = re.compile(r"^\s*\w+(\s*,\s*\w+)*\s+(\[\]|map\[|\*)")
JS_COPY = re.compile(r"(^|[=(:,]\s*)\{\s*\.\.\.\w|Object\.assign\(")
PY_COPY = re.compile(r"\bcopy\.copy\(|\.copy\(\)")
COMMENT = re.compile(r"^\s*(//|#|/\*|\*(\s|$))|\s//\s|\s#\s")
CONVENTION = re.compile(
    r"\b(never|in place|read-only|readonly|callers? (must|should)|"
    r"must not be (modified|mutated|changed)|not thread-safe)\b",
    re.IGNORECASE,
)
HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
KIND_ORDER = {"copy": 0, "field": 1, "convention": 2}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--diff-file")
    parser.add_argument("--max", type=int, default=40)
    parser.add_argument("--repo", default=".")
    args = parser.parse_args()
    if args.diff_file:
        with open(args.diff_file, encoding="utf-8", errors="replace") as fh:
            diff = fh.read()
    else:
        diff = sys.stdin.read()
    sites = find_sites(diff, clone_types_in_repo(args.repo))
    cap = max(args.max, 0)
    for path, line, kind, text in sites[:cap]:
        print(f"{path}:{line} [{kind}] {text}")
    hidden = len(sites) - cap
    suffix = f" ({hidden} not printed)" if hidden > 0 else ""
    print(f"[guard-sites] {len(sites)} sites{suffix}")


def find_sites(diff, repo_clone_types=frozenset()):
    sites = []
    fields = []
    clone_types = set(repo_clone_types)
    path = None
    skip = False
    old_left = new_left = 0
    line_no = 0
    copy_receiver = None
    struct_name = None
    for raw in diff.split("\n"):
        in_hunk = old_left > 0 or new_left > 0
        if not in_hunk and raw.startswith(("diff ", "--- ")):
            continue
        if not in_hunk and raw.startswith("+++ "):
            path = parse_path(raw[4:])
            skip = path is None or not path.endswith(CODE_EXT) or bool(SKIP_PATH.search(path))
            continue
        hunk = None if in_hunk else HUNK.match(raw)
        if hunk:
            old_left = int(hunk.group(1) or 1)
            new_left = int(hunk.group(3) or 1)
            line_no = int(hunk.group(2))
            context = hunk.group(4)
            copy_receiver = receiver_of(context)
            struct_name = struct_of(context)
            note_clone_type(context, clone_types)
            continue
        if not in_hunk or raw.startswith("\\"):
            continue
        if raw.startswith("-"):
            old_left -= 1
            continue
        if raw.startswith("+"):
            new_left -= 1
        else:
            # Context line; an editor may have trimmed its leading space.
            old_left -= 1
            new_left -= 1
        if path is None:
            line_no += 1
            continue
        text = raw[1:]
        if GENERATED.search(text):
            skip = True
        if re.match(r"^func\b", text):
            copy_receiver = receiver_of(text)
        note_clone_type(text, clone_types)
        if GO_STRUCT_START.search(text):
            struct_name = GO_STRUCT_START.search(text).group(1)
        elif re.match(r"^\}", text):
            struct_name = None
        if raw.startswith("+") and not skip:
            kind = classify(path, text, copy_receiver)
            if kind:
                sites.append((path, line_no, kind, text.strip()[:160]))
            elif struct_name and path.endswith(".go") and GO_REF_FIELD.match(text):
                fields.append((struct_name, (path, line_no, "field", text.strip()[:160])))
        line_no += 1
    sites += [site for name, site in fields if name in clone_types]
    return sorted(sites, key=lambda s: KIND_ORDER[s[2]])


def parse_path(target):
    target = target.strip()
    if target == "/dev/null":
        return None
    if target.startswith('"') and target.endswith('"'):
        target = target[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape")
        target = target.encode("latin-1").decode("utf-8", "replace")
    return re.sub(r"^b/", "", target)


def receiver_of(text):
    match = COPY_FUNC.search(text)
    return match.group(1) if match else None


def struct_of(text):
    match = GO_STRUCT_START.search(text)
    return match.group(1) if match else None


def note_clone_type(text, clone_types):
    match = re.search(r"\bfunc\s*\(\s*\w+\s+\*?(\w+)[^)]*\)\s*(Clone|Copy)\w*\s*\(", text)
    if match:
        clone_types.add(match.group(1))


def classify(path, text, copy_receiver):
    if COMMENT.search(text):
        return "convention" if CONVENTION.search(text) else None
    if path.endswith(".go"):
        if GO_COPY_CALL.search(text) or GO_DEREF_COPY.match(text):
            return "copy"
        assign = GO_ASSIGN.match(text)
        if copy_receiver and assign and assign.group(1) == copy_receiver:
            return "copy"
    elif path.endswith(".py"):
        if PY_COPY.search(text):
            return "copy"
    elif JS_COPY.search(text):
        return "copy"
    return None


def clone_types_in_repo(repo):
    if not os.path.isdir(os.path.join(repo, ".git")) and not os.path.isfile(os.path.join(repo, ".git")):
        return frozenset()
    try:
        out = subprocess.run(
            ["git", "-C", repo, "grep", "-hE", r"^func \(\w+ \*?\w+[^)]*\) (Clone|Copy)\w*\(", "--", "*.go"],
            capture_output=True, text=True, timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    types = set()
    for line in out.splitlines():
        note_clone_type(line, types)
    return frozenset(types)


if __name__ == "__main__":
    main()
