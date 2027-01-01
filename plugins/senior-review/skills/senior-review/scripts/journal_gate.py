#!/usr/bin/env python3
"""PreToolUse hook: a review opinion cannot be written before its journal line.

The skill says "one line per review, always", and most opinions still had none: 71
posted in two days for 6 lines. It looks at the opinion being written, not posted:
most are put in a file first, then sent by a script that no pattern recognises.

An opinion is known by its first line, `<!-- senior-review:<PR>:<head> -->`. The same
PR and head again is a correction, covered by the same line. It counts lines, it does not
tie each one to its PR: a review logged and never posted leaves room for one more opinion.

Usage (hook): sh journal_gate.sh, which calls this script
"""

import contextlib
import fcntl
import json
import os
import re
import sys
import tempfile

JOURNAL = os.path.expanduser("~/.claude/skill-memory/senior-review-runs.jsonl")
OPINION = re.compile(r"""<!-- ?senior-review:([^:\s"'>]+):([^:\s"'>]+)""")
SHA = re.compile(r"[0-9a-f]+")
# What comes just before the marker in a command that looks for opinions.
SEARCH = re.compile(
    r"""(\b(test|startswith|contains|capture|match|search|sub|findall)\(r?\\*["']  # jq and Python
        |\^                                                                       # s/^<!--
        |\b(grep|rg)\b[^\n|;&]*
        |\bsed\ -n\ ["']?/)$""", re.X)
LOOK_BACK = 200


def main(stdin=sys.stdin, stdout=None):
    try:
        event = json.load(stdin)
        session = event["session_id"]
        tool_input = event["tool_input"]
        command, content = tool_input.get("command") or "", tool_input.get("content") or ""
    except (ValueError, KeyError, TypeError, AttributeError):
        return 0  # fail open: a broken hook must not block every command
    # An opinion starts with the marker: a file that quotes it further down is a doc or a test.
    text = content if OPINION.match(content.lstrip()) else command
    written = opinions_written(text)
    # A delegated review never posts: the session that asked for it does.
    if not written or os.environ.get("SENIOR_REVIEW_DELEGATED"):
        return 0
    with locked_covered(session) as covered:
        for opinion in written:
            remember(opinion, covered)
        logged = count_logged(session)
        if logged < len(covered):
            json.dump(deny(len(covered), logged), stdout or sys.stdout)
            covered[:] = []  # refused: nothing to remember
    return 0


def opinions_written(text):
    """(PR, head) pairs, as typed: either can be a shell or Python variable."""
    return sorted({found.groups() for found in OPINION.finditer(text)
                   if not SEARCH.search(text[max(0, found.start() - LOOK_BACK):found.start()])})


def remember(opinion, covered):
    """Add an opinion, unless it is one already covered, written another way."""
    for position, known in enumerate(covered):
        if same_review(opinion, known):
            pr = opinion[0] if opinion[0].isdigit() else known[0]
            head = opinion[1] if SHA.fullmatch(opinion[1]) else known[1]
            covered[position] = (pr, head)  # once known, a variable no longer covers every PR or head
            return
    covered.append(opinion)


def same_review(one, other):
    """True when nothing contradicts it: a variable may hold any PR or head, a head may be short."""
    (pr, head), (other_pr, other_head) = one, other
    if pr.isdigit() and other_pr.isdigit() and pr != other_pr:
        return False
    if not (SHA.fullmatch(head) and SHA.fullmatch(other_head)):
        return True
    return head.startswith(other_head) or other_head.startswith(head)


def count_logged(session):
    """A delegated review is logged under the session that asked for it."""
    count = 0
    try:
        with open(JOURNAL, encoding="utf-8") as fh:
            for line in fh:
                if session not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                count += isinstance(row, dict) and row.get("session") == session
    except OSError:
        pass
    return count


@contextlib.contextmanager
def locked_covered(session):
    """Opinions already covered by a line. Locked: two calls at once would share one line."""
    path = covered_path(session)
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(path) as fh:
                covered = [tuple(opinion) for opinion in json.load(fh)]
        except (OSError, ValueError):
            covered = []
        yield covered
        if covered:
            with open(path, "w") as fh:
                json.dump(covered, fh)


def covered_path(session):
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", session)
    return os.path.join(tempfile.gettempdir(), f"senior-review-opinions-{safe}.json")


def deny(opinions, logged):
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "log_run.py")
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": (
            f"senior-review : {opinions} avis pour {logged} ligne(s) de journal dans cette session. "
            f"Écris d'abord la ligne de cette revue avec `python3 {script} log` (options : "
            "`log --help`), puis relance cette commande, sans son `log` s'il y était. "
            "Si cette commande n'écrit pas un nouvel avis (recherche, essai, doc), ou si sa revue a déjà "
            "sa ligne (avant un /clear par exemple), n'écris aucune ligne : reformule-la sans le marqueur "
            "complet, ou dis-le à l'utilisateur."),
    }}


if __name__ == "__main__":
    sys.exit(main())
