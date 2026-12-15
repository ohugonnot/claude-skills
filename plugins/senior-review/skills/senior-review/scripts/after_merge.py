#!/usr/bin/env python3
"""List what happened to reviewed merge requests once humans got hold of them.

Why: `fixed` and `rejected` in the journal are mostly filled by the session that
wrote the fix, so they cannot say what the review missed. This looks outside, on
GitLab (read-only), for three signals per reviewed and merged MR:
- fix: a later merged fix removes lines the MR had added (survives a rebase);
- note: a comment from someone who is neither the MR author nor the current user,
  since the first review (a later round may already have handled it);
- commit: a commit by someone else, pushed after the last reviewed head.

A signal is a question, not a miss: a change of scope looks the same. Only the
user answers it, with `judge`. Nothing is sent to GitLab, and the answers file
holds no comment text.

Known limits, silent in the report: the journal holds days, not hours, and one line
of history per branch name. On a branch name used for several MRs, only one is listed,
and it can be the wrong one when a merge and a review share a day. A fix that only
moves lines gives no signal.

Usage, from a clone of the reviewed project:
    python3 after_merge.py collect [--since-days 60] [--settle-days 7] [--all]
    python3 after_merge.py judge fix:12:34 missed|scope|noise
"""

import argparse
import collections
import concurrent.futures
import datetime
import json
import os
import re
import subprocess
import sys

import log_run

ANSWERS = os.path.expanduser("~/.claude/skill-memory/senior-review-after-merge.jsonl")
ANSWER_KINDS = ("missed", "scope", "noise")
SIGNAL_ID = re.compile(r"(fix|note):\d+:\d+|commit:\d+:[0-9a-f]{7,40}")
FIX_TITLE = re.compile(r"\b(fix|fixes|hotfix|bugfix|revert|corrige|correctif)\b", re.I)
# A review run in a worktree is journaled under pr-<iid> or mr-<iid>.
MR_BRANCH = re.compile(r"(?:pr|mr)-(\d+)")
BOT = re.compile(r"(^|[_-])bot([_-]|\d|$)", re.I)
UNKNOWN_REF = re.compile(r"could not find ref", re.I)
SHARED_BRANCHES = {None, "", "HEAD", "main", "master", "develop"}
# Shorter lines (`}`, `if err != nil {`) match anywhere and prove nothing.
MIN_LINE = 16
PAGE = 100


class GitLabError(Exception):
    pass


class UnknownCommit(GitLabError):
    pass


def main(argv=None, fetch=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--journal", default=log_run.JOURNAL)
    parser.add_argument("--answers", default=ANSWERS)
    commands = parser.add_subparsers(dest="command", required=True)
    collecting = commands.add_parser("collect")
    collecting.add_argument("--since-days", type=int, default=60)
    collecting.add_argument("--settle-days", type=int, default=7,
                            help="skip MRs merged more recently: their bugs are not known yet")
    collecting.add_argument("--all", action="store_true", help="show answered signals too")
    judging = commands.add_parser("judge")
    judging.add_argument("signal")
    judging.add_argument("answer", choices=ANSWER_KINDS)
    args = parser.parse_args(argv)
    if args.command == "judge":
        return judge(args)
    try:
        return collect(args, fetch or glab_fetcher(args.repo))
    except GitLabError as error:
        print(f"GitLab unreachable: {error}", file=sys.stderr)
        return 2


def collect(args, fetch):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    since = (today - datetime.timedelta(days=args.since_days)).isoformat()
    settled_before = (today - datetime.timedelta(days=args.settle_days)).isoformat()
    project = log_run.project_name(args.repo)
    branches, on_shared = reviewed_branches(args.journal, project, since)
    if not branches:
        print(f"No reviewed branch for {project} since {since} "
              f"({on_shared} reviews on a shared branch).")
        return 0

    merged = fetch_pages(fetch, "projects/:id/merge_requests?state=merged&scope=all"
                                f"&updated_after={since}T00:00:00Z")
    reviewed, unmatched = match_merge_requests(branches, merged)
    settled = [pair for pair in reviewed if pair[0]["merged_at"][:10] <= settled_before]
    current_user = fetch("user")
    fixes = [mr for mr in merged if FIX_TITLE.search(mr["title"])]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        wanted = {mr["iid"]: mr for mr in [pair[0] for pair in settled] + fixes}
        diffs = dict(zip(wanted, pool.map(lambda iid: changed_lines(fetch, iid), wanted)))
        undone = fix_signals([mr for mr, _ in settled], fixes, diffs)
        found = list(pool.map(
            lambda pair: human_signals(fetch, *pair, current_user), settled))
    found = [(undone[mr["iid"]] + signals, head_found)
             for (mr, _), (signals, head_found) in zip(settled, found)]

    answers = read_answers(args.answers, project)
    print_report(project, settled, found, answers, args.all)
    lost_heads = sum(not head_found for _, head_found in found)
    unreadable = sum(diffs[mr["iid"]]["truncated"] for mr, _ in settled)
    unreadable_fixes = sum(diffs[mr["iid"]]["truncated"] for mr in fixes)
    print(f"\nNot covered: {len(unmatched)} branches without a merged MR, "
          f"{len(reviewed) - len(settled)} merged less than {args.settle_days} days ago, "
          f"{lost_heads} whose reviewed head is gone, rebased or never pushed (commits unknown), "
          f"{unreadable} reviewed and {unreadable_fixes} fix MRs with a diff GitLab truncates, "
          f"{on_shared} reviews on a shared branch or a detached head.")
    return 0


def reviewed_branches(journal, project, since):
    """Return (branch → {"first", "last", "head", "version"}, reviews tied to no branch)."""
    branches, on_shared = {}, 0
    for _, row in log_run.read_journal(journal):
        if not row or row.get("project") != project or row.get("date", "") < since:
            continue
        if row.get("branch") in SHARED_BRANCHES:
            on_shared += 1
            continue
        branch = branches.setdefault(row["branch"], {"first": row["date"]})
        branch.update(last=row["date"], head=row.get("head") or branch.get("head"),
                      version=row.get("skill_version"))
    return branches, on_shared


def match_merge_requests(branches, merged):
    by_branch, by_iid = collections.defaultdict(list), {}
    for mr in merged:
        by_branch[mr["source_branch"]].append(mr)
        by_iid[mr["iid"]] = mr
    reviewed, unmatched = {}, []
    for name, review in branches.items():
        numbered = MR_BRANCH.fullmatch(name)
        candidates = by_branch[name] or (
            [by_iid[int(numbered[1])]] if numbered and int(numbered[1]) in by_iid else [])
        candidates = [mr for mr in candidates if mr["merged_at"][:10] >= review["first"]]
        if not candidates:
            unmatched.append(name)
            continue
        # A reused branch has several: the reviewed one is the first merged after the review.
        candidates.sort(key=lambda candidate: candidate["merged_at"])
        mr = next((candidate for candidate in candidates
                   if candidate["merged_at"][:10] >= review["last"]), candidates[-1])
        known = reviewed.get(mr["iid"])
        # The same MR can be journaled under its branch and under pr-<iid>.
        if known is None or known[1]["last"] <= review["last"]:
            first = min(review["first"], known[1]["first"]) if known else review["first"]
            reviewed[mr["iid"]] = (mr, {**review, "first": first})
        else:
            known[1]["first"] = min(review["first"], known[1]["first"])
    return list(reviewed.values()), unmatched


def fix_signals(reviewed, fixes, diffs):
    """iid → signals. A removed line is charged only to the last reviewed MR that added it."""
    signals = collections.defaultdict(list)
    newest_first = sorted(reviewed, key=lambda mr: mr["merged_at"], reverse=True)
    for fix in fixes:
        removed = {path: set(lines) for path, lines in diffs[fix["iid"]]["removed"].items()}
        for mr in newest_first:
            if mr["merged_at"] >= fix["merged_at"]:
                continue
            undone = {}
            for path, lines in diffs[mr["iid"]]["added"].items():
                if lines & removed.get(path, set()):
                    undone[path] = lines & removed[path]
                    removed[path] -= lines
            if undone:
                signals[mr["iid"]].append({
                    "id": f"fix:{mr['iid']}:{fix['iid']}", "url": fix["web_url"],
                    "text": f"{fix['title']} (undoes {sum(map(len, undone.values()))} line(s) in "
                            f"{', '.join(sorted(undone)[:3])})"})
    return signals


def human_signals(fetch, mr, review, current_user):
    """Return (signals, head_found) from the comments and commits of one merged MR."""
    iid = mr["iid"]
    signals = []
    for discussion in fetch_pages(fetch, f"projects/:id/merge_requests/{iid}/discussions"):
        for note in discussion["notes"]:
            username = note["author"]["username"]
            if (note["system"] or username in (mr["author"]["username"], current_user["username"])
                    or BOT.search(username) or note["body"].startswith("<!--") or note["created_at"][:10] < review["first"]):
                continue
            signals.append({"id": f"note:{iid}:{note['id']}",
                            "url": f"{mr['web_url']}#note_{note['id']}",
                            "text": f"{note['created_at'][:10]} "
                                    + " ".join(note["body"].split())[:160]})

    commits = fetch_pages(fetch, f"projects/:id/merge_requests/{iid}/commits")
    head = review["head"] or ""
    position = next((index for index, commit in enumerate(commits)
                     if head and commit["id"].startswith(head)), None)
    if position is None and head and commits and precedes(fetch, head, commits[-1]):
        position = len(commits)
    for commit in commits[:position or 0]:  # newest first
        own = commit["author_name"] in (mr["author"]["name"], current_user["name"])
        if not own and len(commit["parent_ids"]) < 2:
            signals.append({"id": f"commit:{iid}:{commit['short_id']}",
                            "url": commit["web_url"], "text": commit["title"]})
    return signals, position is not None


def precedes(fetch, head, oldest):
    """True when the review ran before the first commit, on the commit the branch starts from."""
    if not oldest["parent_ids"]:
        return False
    try:
        base = fetch(f"projects/:id/repository/merge_base?refs[]={head}"
                     f"&refs[]={oldest['parent_ids'][0]}")
    except UnknownCommit:
        return False
    return base["id"].startswith(head)


def changed_lines(fetch, iid):
    """{"added": {path: lines}, "removed": {path: lines}, "truncated": bool} of an MR."""
    added, removed = collections.defaultdict(set), collections.defaultdict(set)
    truncated = False
    for changed in fetch_pages(fetch, f"projects/:id/merge_requests/{iid}/diffs"):
        if changed.get("generated_file"):
            continue
        truncated |= bool(changed.get("too_large") or changed.get("collapsed"))
        for line in changed["diff"].splitlines():
            content = line[1:].strip()
            if len(content) < MIN_LINE:
                continue
            if line.startswith("+"):
                added[changed["new_path"]].add(content)
            elif line.startswith("-"):
                removed[changed["old_path"]].add(content)
    # On both sides of the MR, in any file: only moved or reindented.
    moved = set().union(*added.values()) & set().union(*removed.values())
    for lines in [*added.values(), *removed.values()]:
        lines -= moved
    return {"added": added, "removed": removed, "truncated": truncated}


def print_report(project, settled, found, answers, show_answered):
    signals = [signal for mr_signals, _ in found for signal in mr_signals]
    tally = collections.Counter(answers[signal["id"]] for signal in signals
                                if signal["id"] in answers)
    waiting = sum(signal["id"] not in answers for signal in signals)
    print(f"{project}: {len(settled)} reviewed MRs merged and settled, "
          f"{sum(bool(mr_signals) for mr_signals, _ in found)} with a signal. "
          f"{waiting} to judge; " + ", ".join(f"{tally[kind]} {kind}" for kind in ANSWER_KINDS))
    for (mr, review), (mr_signals, _) in zip(settled, found):
        shown = [signal for signal in mr_signals if show_answered or signal["id"] not in answers]
        if not shown:
            continue
        print(f"\n!{mr['iid']} {mr['title']} (merged {mr['merged_at'][:10]}, "
              f"reviewed {review['first']} to {review['last']}, skill {review['version'] or '?'})")
        for signal in shown:
            answer = answers.get(signal["id"])
            print(f"  {signal['id']}{f' [{answer}]' if answer else ''}  {signal['text']}")
            print(f"      {signal['url']}")


def judge(args):
    if not SIGNAL_ID.fullmatch(args.signal):
        print(f"Not a signal id: {args.signal} (expected one printed by collect)", file=sys.stderr)
        return 1
    answer = {"date": datetime.date.today().isoformat(),
              "project": log_run.project_name(args.repo),
              "signal": args.signal, "answer": args.answer}
    with open(args.answers, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(answer) + "\n")
    print(f"{args.signal}: {args.answer}")
    if args.answer == "missed":
        print("Add to senior-review-misses.md, as [manqué], what the orchestrator must do from round 1, "
              "with no project name: reference/memory.md.")
    return 0


def read_answers(path, project):
    """signal id → last answer given."""
    return {row["signal"]: row["answer"] for _, row in log_run.read_journal(path)
            if row and row.get("project") == project}


def fetch_pages(fetch, path):
    items, page = [], 1
    while True:
        batch = fetch(f"{path}{'&' if '?' in path else '?'}per_page={PAGE}&page={page}")
        if not isinstance(batch, list):
            raise GitLabError(f"unexpected answer for {path}")
        items += batch
        if len(batch) < PAGE:
            return items
        page += 1


def glab_fetcher(repo):
    def fetch(path):
        try:
            proc = subprocess.run(["glab", "api", "--method", "GET", path], cwd=repo,
                                  capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise GitLabError(error) from error
        if proc.returncode != 0:
            message = " ".join(proc.stderr.split())[:300]
            raise (UnknownCommit if UNKNOWN_REF.search(message) else GitLabError)(message)
        try:
            return json.loads(proc.stdout)
        except ValueError as error:
            raise GitLabError(f"no JSON for {path}") from error
    return fetch


if __name__ == "__main__":
    sys.exit(main())
