#!/usr/bin/env python3
"""Mechanical checks to run before committing a skill change.

    python3 scripts/check_release.py              # text scan against the upstream merge base, else HEAD
    python3 scripts/check_release.py --base main  # text scan against main

Exit 1 when a check fails, 2 on a usage error. What it checks:
- versions: plugin.json, marketplace.json, the `skill_version` of the plugin's main
  skill and the highest version of its CHANGELOG.md are the same, and every
  marketplace entry has a plugin folder;
- links: in a plugin's SKILL.md, reference/*.md and agents/*.md, every
  `reference/*.md` named exists and every `§ N` cited is a numbered heading of
  that plugin's SKILL.md or of the citing file itself;
- evals: a `tool_used` grader can pass; `min` defaults to 1, so `max: 0` without
  `min: 0` fails every run;
- bench: the newest minor or major entry (x.y.0) of a benched skill's CHANGELOG
  (BENCHED) gives the recall bench figure ("banc ... N/M" or "N sur M"), or says
  why it was not replayed ("banc non rejoué");
- new text: compared file by file with the base version, a changed or untracked
  file must not hold more em dashes, nor more words of the private denylist, than
  before; file names are scanned too. The denylist lives outside this public repo
  (CLAUDE_SKILLS_DENYLIST, default ~/.config/claude-skills/denylist.txt, one word
  per line). Missing or empty, it fails unless --no-denylist is given.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = r"\d+\.\d+\.\d+"
SECTION = r"\d+(?:\.\d+)?(?: bis)?"
# A list continues only with dotted numbers: "§ 3 et 12 lignes" cites § 3 alone.
SECTION_REF = re.compile(r"§\s*(" + SECTION + r"(?:\s*(?:,|et)\s*\d+\.\d+(?: bis)?)*)")
SECTION_HEADING = re.compile(r"^#{2,3} (" + SECTION + r")[ .]", re.M)
REFERENCE_PATH = re.compile(r"(?:`|\]\()(reference/[\w./-]+\.md)")
EM_DASH = chr(0x2014)


class UsageError(Exception):
    pass


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base", help="ref the new text is compared with "
                        "(default: merge base with the upstream, else HEAD)")
    parser.add_argument("--no-denylist", action="store_true",
                        help="skip the private word scan on purpose")
    args = parser.parse_args()
    try:
        base = args.base or default_base()
        failures = (check_versions() + check_links() + check_evals() + check_bench()
                    + check_new_text(base, args.no_denylist))
    except (UsageError, OSError, ValueError, KeyError) as error:
        print(f"ERROR {error}")
        return 2
    for failure in failures:
        print(f"FAIL {failure}")
    print(f"{len(failures)} failure(s)")
    return 1 if failures else 0


def check_versions():
    failures = []
    marketplace = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    listed = {plugin["name"]: plugin.get("version") for plugin in marketplace["plugins"]}
    on_disk = set()
    for manifest in sorted(ROOT.glob("plugins/*/.claude-plugin/plugin.json")):
        plugin_dir = manifest.parent.parent
        name = plugin_dir.name
        on_disk.add(name)
        found = {"plugin.json": json.loads(manifest.read_text()).get("version"),
                 "marketplace.json": listed.get(name)}
        skill_dir = plugin_dir / "skills" / name
        skill = skill_dir / "SKILL.md"
        if skill.exists():
            text = skill.read_text()
            declared = re.search(r"^\*{0,2}skill_version\s*:\s*[\"']?(" + VERSION + r")(?![\d.]*\d)", text, re.M)
            if declared:
                found["skill_version"] = declared.group(1)
            elif re.search(r"^\*{0,2}skill_version\s*:", text, re.M):
                failures.append(f"{name}: skill_version present but not x.y.z in {skill.relative_to(ROOT)}")
        changelog = skill_dir / "CHANGELOG.md"
        if changelog.exists():
            entries = re.findall(r"^(?:- \*\*|##\s+)(" + VERSION + r")", changelog.read_text(), re.M)
            if not entries:
                failures.append(f"{name}: no version found in {changelog.relative_to(ROOT)}")
            else:
                found["CHANGELOG.md"] = max(entries, key=lambda v: tuple(map(int, v.split("."))))
        if len(set(found.values())) > 1:
            failures.append(f"{name}: versions differ {found}")
    for name in sorted(set(listed) - on_disk):
        failures.append(f"{name}: listed in marketplace.json, no plugins/{name}/.claude-plugin/plugin.json")
    return failures


def check_links():
    failures = []
    for skill in sorted(ROOT.glob("plugins/*/skills/*/SKILL.md")):
        headings = set(SECTION_HEADING.findall(skill.read_text()))
        plugin_dir = skill.parent.parent.parent
        texts = [skill] + sorted(skill.parent.glob("reference/*.md")) + sorted(plugin_dir.glob("agents/*.md"))
        for path in texts:
            text = path.read_text()
            where = path.relative_to(ROOT)
            for ref in sorted(set(REFERENCE_PATH.findall(text))):
                if not (skill.parent / ref).exists():
                    failures.append(f"{where}: names {ref}, which does not exist")
            # A reference file may number its own sections and cite them.
            known = headings | set(SECTION_HEADING.findall(text))
            if not known:
                continue
            for group in SECTION_REF.findall(text):
                for ref in re.findall(SECTION, group):
                    if ref not in known:
                        failures.append(f"{where}: cites § {ref}, which is not a heading of {skill.relative_to(ROOT)}")
    return sorted(set(failures))


def check_evals(root=ROOT):
    try:
        import yaml
    except ImportError:
        raise UsageError("PyYAML is needed to read the eval cases (pip install pyyaml)")
    failures = []
    for case in sorted(root.glob("plugins/*/evals/**/case.yaml")):
        where = case.relative_to(root)
        try:
            text = case.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            failures.append(f"{where}: unreadable ({error})")
            continue
        try:
            data = yaml.safe_load(text)
        # The loader fails in many ways on bad input (a date such as 2001-13-45 is a
        # ValueError, `!!bool maybe` a KeyError): all of them mean invalid YAML.
        except Exception as error:
            reason = str(error).splitlines()[0] if str(error) else type(error).__name__
            failures.append(f"{where}: not valid YAML ({reason})")
            continue
        if not isinstance(data, dict) or not isinstance(data.get("graders"), list):
            failures.append(f"{where}: no list of graders")
            continue
        for grader in data["graders"]:
            if not isinstance(grader, dict):
                failures.append(f"{where}: a grader that is not a mapping ({grader!r})")
                continue
            if grader.get("type") != "tool_used" or "max" not in grader:
                continue
            low, high = grader.get("min", 1), grader["max"]
            # YAML reads `true` as a bool, which Python takes for 1.
            if not all(isinstance(bound, int) and not isinstance(bound, bool) for bound in (low, high)):
                failures.append(f"{where}: grader {grader.get('name')!r} has a min or max "
                                "that is not a whole number")
            elif low > high:
                failures.append(f"{where}: grader {grader.get('name')!r} expects "
                                f"{low}..{high} calls and can never pass")
    return failures


# Skills with a recall bench. Its cases and results are gitignored, so the CHANGELOG
# entry is the only trace another clone can check.
BENCHED = ("senior-review",)


def check_bench(root=ROOT):
    failures = []
    for name in BENCHED:
        changelog = root / "plugins" / name / "skills" / name / "CHANGELOG.md"
        if not changelog.exists():
            continue
        entries = re.findall(r"^- \*\*(" + VERSION + r")\*\*(.*)$", changelog.read_text(), re.M)
        if not entries:
            continue
        minors = [entry for entry in entries if entry[0].endswith(".0")]
        if not minors:
            continue
        version, text = max(minors, key=lambda entry: tuple(map(int, entry[0].split("."))))
        said = text.lower()
        if not ("banc non rejou" in said
                or ("banc" in said and re.search(r"\d+\s*(?:/|sur)\s*\d+", said))):
            failures.append(f"{name}: CHANGELOG {version} does not say what the recall bench gave "
                            "(\"Banc ... : N/M\") nor why it was not replayed (\"banc non rejoué : ...\")")
    return failures


def default_base():
    upstream = git_text("merge-base", "HEAD", "@{upstream}", allow_missing=True).strip()
    return upstream or "HEAD"


def check_new_text(base, no_denylist):
    pattern = None if no_denylist else denylist_pattern()
    failures = []
    changed = changed_files(base)
    print(f"new text: {len(changed)} file(s) compared with {base}")
    if not changed:
        print("WARN nothing to compare: committed work already pushed is not rescanned (use --base)")
    for path, old_path in changed:
        old = nfc(git_text("show", f"{base}:./{old_path}", allow_missing=True))
        new = read_file(ROOT / path)
        if new is None:
            continue
        new = nfc(new)
        if new.count(EM_DASH) > old.count(EM_DASH):
            failures.append(f"{path}: {new.count(EM_DASH) - old.count(EM_DASH)} new em dash(es)")
        if pattern:
            for word in sorted({hit.lower() for hit in pattern.findall(new)}):
                if count_word(pattern, new, word) > count_word(pattern, old, word):
                    failures.append(f"{path}: new occurrence of private word {word!r}")
            hit = pattern.search(nfc(path))
            if hit:
                failures.append(f"{path}: private word {hit.group(0)!r} in the file name")
    return failures


def denylist_pattern():
    denylist = Path(os.environ.get("CLAUDE_SKILLS_DENYLIST",
                                   Path.home() / ".config/claude-skills/denylist.txt"))
    try:
        lines = denylist.read_text(encoding="utf-8-sig").splitlines()
    except OSError as error:
        raise UsageError(f"denylist unreadable ({error}); pass --no-denylist to skip on purpose")
    words = [nfc(w.strip()) for w in lines if w.strip() and not w.strip().startswith("#")]
    if not words:
        raise UsageError(f"denylist {denylist} is empty; pass --no-denylist to skip on purpose")
    alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    # Case-sensitive bounds let a camelCase hump start or end the word: "getAcmeClient"
    # is caught, "available" is not. A short word may still hit an all-caps constant.
    start = r"(?:(?<![^\W\d_])|(?-i:(?<=[a-z0-9])(?=[A-Z])))"
    return re.compile(start + "(" + alternatives + r")s?(?!(?-i:[^\W\d_A-Z]))", re.I)


def count_word(pattern, text, word):
    return sum(1 for hit in pattern.findall(text) if hit.lower() == word)


def changed_files(base):
    """(path, path at base) pairs; a renamed file is compared with its old self."""
    fields = git_text("diff", "--name-status", "-z", "-M", "--relative", base).split("\0")
    pairs = {}
    i = 0
    while i < len(fields) and fields[i]:
        status = fields[i]
        if status[0] in "RC":
            pairs[fields[i + 2]] = fields[i + 1]
            i += 3
        else:
            pairs[fields[i + 1]] = fields[i + 1]
            i += 2
    for path in git_text("ls-files", "--others", "--exclude-standard", "-z").split("\0"):
        if path:
            pairs.setdefault(path, path)
    return sorted(pairs.items())


def nfc(text):
    """A decomposed "é" (macOS file names) must match the composed one of the denylist."""
    return unicodedata.normalize("NFC", text)


def read_file(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
    except OSError:
        return None


def git_text(*args, allow_missing=False):
    proc = subprocess.run(["git", "-C", str(ROOT), "-c", "core.quotepath=off", *args],
                          capture_output=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        if allow_missing:
            return ""
        first_line = (proc.stderr.strip().splitlines() or ["failed"])[0]
        raise UsageError(f"git {' '.join(args)}: {first_line}")
    return proc.stdout


if __name__ == "__main__":
    sys.exit(main())
