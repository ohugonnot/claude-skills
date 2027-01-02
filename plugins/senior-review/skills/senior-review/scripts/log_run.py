#!/usr/bin/env python3
"""Append one line per review to the run journal, and read it back.

Why a script and not a prose rule: on the first 123 lines written by hand,
only 46 matched the schema. `tier` had 12 spellings, `verdict` 11, `project`
12, and 42 lines broke the counter invariant. A prose rule does not hold an
enum; argparse does.

Everything that git or the journal already knows is derived here, never typed
by the model: date, project, branch, head, diff identity, round, new_loc.
`round` used to be declared and was wrong (one branch went 1,2,1,1,3,3,2,9,2).

Subcommands:
    log    validate and append one line; exit 2 and write nothing if invalid
    last   print what the previous review of this branch looked like, and
           whether the diff under review changed since (confirmation tier);
           it marks the start of a review, from which loop rounds are counted
    outcome patch in place what became of the confirmed findings of a review
           (fixed / rejected by the user / routed out of scope); one line
           stays one review
    check  list journal lines that do not match the schema

The outcome counts come from the user, from the loop or from the author's written
reply on the PR, never from the model's own judgement. Left out, they are stored as null (unknown), never as 0.

Rules for `log`:
    raised = confirmed + dropped_gate + refuted_panel, checked here. The refute
    panel is gone since 1.35.0: --refuted-panel now counts what a one-off refuter
    dropped and defaults to 0; older lines hold the panel's refutations.
    --settled and --out-of-scope count ledger entries and stay out of that sum.
    --fixed + --rejected + --deferred may not exceed confirmed (exit 2).
    --fixed and --rejected go together: if only one is known, give neither,
    and `learn` skips the line.
    --model names the reviewers' model, free text stored lowercase; required.
    The session transcript (--transcript, default `auto`) is read from where the
    last `last` or `log` of the session left it (or from --since; a given path is
    read whole): it fills orch_turns, orch_output and orch_context (fixes between
    two lines included), tokens (the reviewer agents' totals, as their
    notifications report them, plus late ones of the previous line) and
    agent_models (reviewers per resolved model) and reviewer_runs (one entry per
    reviewer of the round: agent id, resolved model, tokens, task as launched, and
    read/out summed over its own turns from its own transcript, what it really cost;
    null when the transcript is not read; a reviewer's tokens stay null when its
    total comes after the line, and count in the next line's tokens). --model stays the declared
    reviewers' model. A reviewer of the round with no total yet refuses the line
    (exit 2) unless --allow-pending. With no reviewer total in the transcript,
    tokens falls back to --tokens, which is left out rather than estimated.
    `auto` with no round start measures nothing rather than the whole session.
    With --loop, `approve` or `approve-after-fixes` and --fixed > 0 is refused
    (exit 2): the fixes were not re-read. --nits-batch lets it through when the
    round fixed only nits, in one batch checked by the gate and a direct reading.
    Each line keeps the session id; `last` and `log` count the rounds of the
    branch in this session, loop or not, and announce the round cap from the 5th.
    The printed `cost:` goes as is into the report's cost line.
    `log` runs readable.py on the same target and prints its lines after
    `[readable]`: the last one, `lisible: ...`, goes as is into the report, with
    every DEROGE line. `approve` is refused (exit 2) while a BLOQUE line has no
    waiver. The counts are kept in the line (`readable`, null when not measured).
    It also prints each memory file size against its cap; OVER CAP goes in the
    report. Exit != 0 means the line is refused: follow the message (recount,
    or wait for a reviewer's total), never append the line by hand.

Usage:
    python3 log_run.py last [--base origin/main]
    python3 log_run.py log --tier standard --loc 227 --raised 18 --confirmed 14 \\
        --dropped-gate 4 --agents 4 \\
        --verdict request-changes --model opus [--base origin/main] [--loop] \\
        [--fixed 9 --rejected 3 --deferred 1]
    python3 log_run.py outcome --fixed 9 --rejected 3 [--deferred 1] [--round 2]
    python3 log_run.py check
"""

import argparse
import collections
import contextlib
import datetime
import fcntl
import glob
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile

import fanout_cap

JOURNAL = os.path.expanduser("~/.claude/skill-memory/senior-review-runs.jsonl")
TIERS = ("quick", "standard", "deep", "confirmation")
VERDICTS = ("approve", "approve-after-fixes", "request-changes", "needs-discussion")
COUNTERS = ("loc", "raised", "confirmed", "dropped_gate", "refuted_panel",
            "settled", "out_of_scope", "agents")
# What became of the confirmed findings; each is null while unknown.
OUTCOMES = ("fixed", "rejected", "deferred")
# Orchestrator cost read from the session transcript; null when it cannot be read.
ORCH_FIELDS = ("orch_turns", "orch_output", "orch_context")
# reference/loop.md: reached at the 5th round of a branch in a session, stop and ask.
ROUND_CAP = 5
# Byte caps come from reference/memory.md; candidates has none, its size is shown anyway.
MEMORIES = (("senior-review-lessons.md", 10240),
            ("senior-review-misses.md", 8192),
            ("senior-review-lessons-candidates.md", None))


def git(repo, *args):
    """Return stdout, or None when git fails (not a repo, unknown ref...)."""
    proc = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", "replace").strip()


def transcript_path(spec):
    """`auto` is this session's file. It sits under the folder of the cwd the session
    started in, not the cwd of this command: find it by its session id."""
    if spec != "auto":
        return os.path.expanduser(spec)
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session:
        return None
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    found = glob.glob(os.path.join(glob.escape(config), "projects", "*", glob.escape(session) + ".jsonl"))
    return max(found, key=os.path.getmtime) if found else None


def parse_instant(text):
    instant = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=datetime.timezone.utc)
    return instant


def transcript_usage(spec, since=None, offset=None, carried_ids=()):
    """Read the session transcript from byte `offset` on, or from the instant `since`.
    A line is stamped when it is queued, not when it is written: a notification queued
    before a `log` and written after it carries the earlier stamp, so rounds split on
    the file position.

    orch_*: the assistant turns, fixes between two lines included. One API message
    is written on several lines (one per content block) with the same usage: count
    it once.
    tokens, agent_models, reviewer_runs, reviewers, waiting: the reviewer agents, as the fan-out
    hook counts them (fixers, planners and searches stay out), launched since then.
    tokens adds up their notifications since then, plus those of `carried_ids`, the
    reviewers the previous line was logged without (`carried`). A notification
    carries the agent's last context size; a resumed agent notifies again and each
    one adds up, as the harness reports them. waiting: reviewers with no total yet."""
    path = transcript_path(spec) if spec else None
    if not path:
        return None
    messages = {}
    reviewer_calls = {}
    tasks = {}
    models = {}
    tokens = {}
    try:
        with open(path, "rb") as fh:
            position = 0
            for number, raw in enumerate(fh):
                start, position = position, position + len(raw)
                try:
                    entry = json.loads(raw)
                    recent = ((offset is None or start >= offset)
                              and (not since or parse_instant(entry["timestamp"]) >= since))
                    kind = entry.get("type")
                    message = entry.get("message") or {}
                    content = message.get("content")
                    blocks = content if isinstance(content, list) else []
                    if kind == "assistant":
                        reviewer_calls.update(
                            (block["id"], (block.get("input") or {}).get("description"))
                            for block in blocks if block.get("type") == "tool_use"
                            and fanout_cap.is_reviewer_launch(
                                {"tool_name": block.get("name"), "tool_input": block.get("input")}))
                        if recent:
                            usage = message["usage"]
                            key = message.get("id") or f"line-{number}"
                            messages[key] = (usage.get("output_tokens") or 0,
                                             sum(usage.get(name) or 0 for name in (
                                                 "input_tokens", "cache_creation_input_tokens",
                                                 "cache_read_input_tokens")))
                        continue
                    result = entry.get("toolUseResult")
                    if kind == "user" and isinstance(result, dict):
                        agent = result.get("agentId")
                        calls = {block.get("tool_use_id") for block in blocks} & reviewer_calls.keys()
                        if not agent or not calls:
                            continue
                        tasks[agent] = reviewer_calls[calls.pop()]
                        if recent and result.get("resolvedModel"):
                            models[agent] = result["resolvedModel"]
                            if isinstance(result.get("totalTokens"), int):
                                tokens[agent] = result["totalTokens"]
                        continue
                    if not recent:
                        continue
                    notice = notified_tokens(entry, content)
                    if notice and (notice[0] in models or notice[0] in carried_ids):
                        tokens[notice[0]] = tokens.get(notice[0], 0) + notice[1]
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    except OSError:
        return None
    return {"orch_turns": len(messages),
            "orch_output": sum(output for output, _ in messages.values()),
            "orch_context": sum(context for _, context in messages.values()),
            "tokens": sum(tokens.values()) if tokens else None,
            "agent_models": dict(sorted(collections.Counter(models.values()).items())),
            "reviewer_runs": [{"agent": agent, "model": model, "tokens": tokens.get(agent),
                               "task": tasks.get(agent), **agent_reading(path, agent)}
                              for agent, model in models.items()],
            "reviewers": len(models),
            "carried": sum(used for agent, used in tokens.items() if agent not in models),
            "waiting": sorted(set(models) - set(tokens))}


def agent_reading(transcript, agent):
    """What a reviewer paid for, summed over its own turns: `read` is the context it
    re-read each turn (cache included), `out` what it wrote. The notified total is only
    its last context size, several times less. None when its file is gone."""
    own = os.path.join(os.path.splitext(transcript)[0], "subagents", f"agent-{agent}.jsonl")
    messages = {}
    try:
        with open(own, "rb") as fh:
            for number, raw in enumerate(fh):
                try:
                    entry = json.loads(raw)
                    if entry.get("type") != "assistant":
                        continue
                    message = entry["message"]
                    usage = message["usage"]
                    messages[message.get("id") or f"line-{number}"] = (
                        sum(usage.get(name) or 0 for name in (
                            "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
                        usage.get("output_tokens") or 0)
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    except OSError:
        return {"read": None, "out": None}
    return {"read": sum(read for read, _ in messages.values()),
            "out": sum(out for _, out in messages.values())}


def notified_tokens(entry, content):
    """(agent id, tokens) of an agent's end notification, else None. The id is the
    first tag; the count is the attachment's own field, or the last tag of a user
    message, since the report quoted in between may hold any tag."""
    if entry.get("type") == "attachment":
        notice = entry["attachment"]
        if notice.get("commandMode") != "task-notification":
            return None
        text, used = notice.get("prompt", ""), notice["usage"]["totalTokens"]
    elif entry.get("type") == "user" and isinstance(content, str):
        counts = re.findall(r"<subagent_tokens>(\d+)</subagent_tokens>", content)
        text, used = content, int(counts[-1]) if counts else None
    else:
        return None
    # Anchored: a message that quotes a notification is not one.
    agent = re.match(r"\s*<task-notification>\s*<task-id>(\w+)</task-id>", text)
    return (agent.group(1), used) if agent and isinstance(used, int) else None


def cost_line(row, declared, carried):
    if row["tokens"] is None:
        reviewers = "not measured"
    elif declared:
        reviewers = f"{row['tokens']} tokens (declared)"
    else:
        notes = [", ".join(f"{model} {count}" for model, count in row["agent_models"].items())]
        if carried:
            notes.append(f"{carried} carried from the previous line")
        if row["reviewers_without_total"]:
            notes.append(f"{row['reviewers_without_total']} without a total")
        reviewers = f"{row['tokens']} tokens ({'; '.join(note for note in notes if note)})"
    orchestrator = ("not measured" if row["orch_output"] is None
                    else f"{row['orch_output']} out / {row['orch_context']} context")
    runs = row.get("reviewer_runs") or []
    if runs and all(run["read"] is not None for run in runs):
        reviewers += (f"; reviewers read {sum(run['read'] for run in runs)} context"
                      f" / {sum(run['out'] for run in runs)} out")
    return f"cost: reviewers {reviewers}, orchestrator {orchestrator}"


def round_start_path(session_id):
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", session_id)
    return os.path.join(tempfile.gettempdir(), f"senior-review-start-{safe}.txt")


def round_start():
    """(transcript size, reviewers the line was logged without) saved by the last
    `last` or `log` of this session, else None."""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    try:
        with open(round_start_path(session)) as fh:
            size, *carried_ids = fh.read().split()
        return int(size), carried_ids
    except (TypeError, OSError, ValueError):
        return None


def open_round(carried_ids=()):
    """`last` opens a round and `log` closes one, which opens the next: agents launched
    from here on belong to the next line. Also resets the fan-out cap."""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session:
        return
    fanout_cap.reset(session)
    try:
        size = os.path.getsize(transcript_path("auto") or "")
        with open(round_start_path(session), "w") as fh:
            fh.write(" ".join([str(size), *carried_ids]))
    except OSError as error:
        with contextlib.suppress(OSError):
            os.remove(round_start_path(session))
        print(f"[learn] round start not saved ({error}): the next line will not measure tokens",
              file=sys.stderr)


def project_name(repo):
    remote = git(repo, "remote", "get-url", "origin")
    if remote:
        return re.sub(r"\.git$", "", remote.rstrip("/")).rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    top = git(repo, "rev-parse", "--show-toplevel") or os.path.abspath(repo)
    return os.path.basename(top)


def uncommitted(repo):
    """Working-tree changes against HEAD, untracked contents included (`git diff HEAD`
    misses new files). None when git fails, empty when the tree is clean."""
    diff = git(repo, "diff", "HEAD")
    untracked = git(repo, "ls-files", "--others", "--exclude-standard")
    if diff is not None and untracked:
        parts = [diff]
        for path in sorted(untracked.splitlines()):
            try:
                with open(os.path.join(repo, path), "rb") as fh:
                    parts.append(path + "\0" + hashlib.sha256(fh.read()).hexdigest())
            except OSError:
                parts.append(path)
        diff = "\n".join(parts)
    return diff


def diff_sha(repo, base, staged):
    """Identity of the code under review. A merge of the base without content
    conflict keeps `base...HEAD` identical, which is what confirmation wants."""
    if base:
        diff = git(repo, "diff", f"{base}...HEAD")
        # Loop fixes stay uncommitted between rounds: without them the identity would
        # not move and `last` would call a changed tree "unchanged" (zero reviewers).
        pending = uncommitted(repo)
        if diff and pending:
            diff = diff + "\n" + pending
    elif staged:
        diff = git(repo, "diff", "--cached")
    else:
        diff = uncommitted(repo)
    # An empty diff (committed work reviewed without --base) identifies nothing.
    if not diff:
        return None
    return hashlib.sha256(diff.encode()).hexdigest()[:16]


def read_journal(path):
    """Yield (line_number, row) for each parsable line; bad JSON gives row=None."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for number, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                yield number, json.loads(line)
            except json.JSONDecodeError:
                yield number, None


def identity(args):
    repo = args.repo
    return {
        "project": args.project or project_name(repo),
        "branch": args.branch or git(repo, "rev-parse", "--abbrev-ref", "HEAD"),
        "head": git(repo, "rev-parse", "--short", "HEAD"),
        "diff_sha": diff_sha(repo, args.base, args.staged),
    }


def compare_with_previous(args, ident):
    previous = [row for _, row in read_journal(args.journal)
                if row and row.get("project") == ident["project"]
                and row.get("branch") == ident["branch"]]
    last = previous[-1] if previous else None
    new_loc = None
    same_diff = None
    if last:
        if last.get("diff_sha") and ident["diff_sha"]:
            same_diff = last["diff_sha"] == ident["diff_sha"]
        # Working-tree reviews change files, not commits: same_diff covers them.
        if (args.base or args.staged) and last.get("head") and ident["head"]:
            stat = git(args.repo, "diff", "--shortstat", last["head"], "HEAD")
            if stat is not None:
                new_loc = sum(int(n) for n in re.findall(r"(\d+) (?:insertion|deletion)", stat))
    return {"round": len(previous) + 1, "new_loc": new_loc,
            "same_diff": same_diff, "previous": last}


def skill_version():
    skill_md = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "SKILL.md")
    try:
        with open(skill_md, encoding="utf-8") as fh:
            match = re.search(r"skill_version : ([\d.]+)", fh.read())
    except OSError:
        return None
    return match.group(1) if match else None


def pending_findings(row):
    """Confirmed findings with no known fate. An unknown outcome counts as pending."""
    return row["confirmed"] - sum(row.get(key) or 0 for key in OUTCOMES)


def outcome_problems(row):
    """Checks only the keys that are present: lines older than 1.26.0 have none."""
    problems = []
    for key in OUTCOMES:
        value = row.get(key)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            problems.append(f"{key} must be an integer >= 0 or null")
    if row.get("model") is not None and not isinstance(row.get("model"), str):
        problems.append("model must be a string or null")
    if (row.get("fixed") is None) != (row.get("rejected") is None):
        problems.append("--fixed and --rejected go together: give both, 0 included, or neither")
    if problems or not isinstance(row.get("confirmed"), int):
        return problems
    if any(row.get(key) is not None for key in OUTCOMES) and pending_findings(row) < 0:
        known = " + ".join(f"{key} {row[key]}" for key in OUTCOMES if row.get(key) is not None)
        problems.append(f"{known} exceeds confirmed ({row['confirmed']}): recount")
    return problems


def validate(row):
    """Return the list of problems; empty means the line is usable."""
    problems = []
    if row.get("tier") not in TIERS:
        problems.append(f"tier {row.get('tier')!r} not in {TIERS}")
    if row.get("verdict") not in VERDICTS:
        problems.append(f"verdict {row.get('verdict')!r} not in {VERDICTS}")
    if not isinstance(row.get("loop"), bool):
        problems.append("loop must be a boolean")
    for key in COUNTERS:
        value = row.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            problems.append(f"{key} must be an integer >= 0")
    if row.get("tokens") is not None and not isinstance(row.get("tokens"), int):
        problems.append("tokens must be an integer or null")
    for key in ORCH_FIELDS:
        value = row.get(key)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            problems.append(f"{key} must be an integer >= 0 or null")
    if not row.get("project") or not row.get("branch"):
        problems.append("project and branch are required")
    if not problems and row["raised"] != row["confirmed"] + row["dropped_gate"] + row["refuted_panel"]:
        problems.append(f"raised ({row['raised']}) != confirmed + dropped_gate + refuted_panel "
                        f"({row['confirmed']} + {row['dropped_gate']} + {row['refuted_panel']}): recount")
    if not problems:
        problems += outcome_problems(row)
    return problems


def memory_sizes(journal):
    folder = os.path.dirname(os.path.abspath(journal))
    parts = []
    for name, cap in MEMORIES:
        path = os.path.join(folder, name)
        if not os.path.exists(path):
            continue
        size = os.path.getsize(path)
        label = name.replace("senior-review-", "").replace(".md", "")
        if cap:
            flag = " OVER CAP" if size > cap else ""
            parts.append(f"{label} {size / 1024:.1f}/{cap // 1024} Ko{flag}")
        else:
            parts.append(f"{label} {size / 1024:.1f} Ko")
    return ", ".join(parts)


@contextlib.contextmanager
def journal_lock(journal):
    """Serialise the read-then-write sections: `outcome` rewrites the whole file,
    so a `log` appended in between would be lost."""
    path = os.path.realpath(journal)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def cmd_log(args):
    with journal_lock(args.journal):
        status, carried_ids = append_run(args)
    if status == 0:
        open_round(carried_ids)
        arm_third_loop_round(args)
    return status


def append_run(args):
    ident = identity(args)
    known = compare_with_previous(args, ident)
    row = {
        "date": datetime.date.today().isoformat(),
        "project": ident["project"], "branch": ident["branch"],
        "head": ident["head"], "diff_sha": ident["diff_sha"],
        "round": known["round"], "new_loc": known["new_loc"], "same_diff": known["same_diff"],
        "tier": args.tier, "loop": args.loop, "loc": args.loc,
        "raised": args.raised, "confirmed": args.confirmed,
        "dropped_gate": args.dropped_gate, "refuted_panel": args.refuted_panel,
        "settled": args.settled, "out_of_scope": args.out_of_scope,
        "agents": args.agents, "tokens": args.tokens, "verdict": args.verdict,
        "fixed": args.fixed, "rejected": args.rejected, "deferred": args.deferred,
        "model": args.model or None, "nits_batch": args.nits_batch,
        "session": review_session(),
        # A delegated run counts in the session that delegated it; its own transcript
        # holds its reviewers.
        "delegated": bool(os.environ.get("SENIOR_REVIEW_DELEGATED")),
        "run_session": os.environ.get("CLAUDE_CODE_SESSION_ID"),
        "skill_version": skill_version(),
    }
    # The saved size is the one of this session's own file.
    start = round_start() if args.transcript == "auto" and not args.since else None
    measured = None
    if args.transcript == "auto" and args.since is None and start is None:
        print("[learn] no round start (no `last` in this session, or its file is gone): "
              "tokens not measured")
    else:
        measured = transcript_usage(args.transcript, args.since, *(start or (None, ())))
    if measured:
        if measured["reviewers"] != args.agents:
            print(f"[learn] {measured['reviewers']} blind-reviewer launch(es) in this round, "
                  f"--agents says {args.agents}")
        waiting = measured.pop("waiting")
        if waiting and not args.allow_pending:
            print(f"[learn] run NOT logged: no token total yet for reviewer(s) "
                  f"{', '.join(waiting)}. Their report comes before their end notification: "
                  "run any tool call, then `log` again. A reviewer that was stopped never "
                  "notifies: give --allow-pending.", file=sys.stderr)
            return 2, ()
        measured["reviewers_without_total"] = len(waiting)
        carried = measured.pop("carried")
        del measured["reviewers"]
    else:
        carried, waiting = 0, []
        measured = {**dict.fromkeys(ORCH_FIELDS), "tokens": None, "agent_models": None,
                    "reviewer_runs": None,
                    "reviewers_without_total": None}
    declared = measured["tokens"] is None and args.tokens is not None
    if measured["tokens"] is None:
        measured["tokens"] = args.tokens
    row.update(measured)
    row["readable"] = readable_counts(args)
    problems = validate(row)
    if not problems:
        row["pending"] = pending_findings(row)
    if not problems:
        problems += loop_close_problems(row)
    if not problems:
        problems += unreadable_approve_problems(row)
    if problems:
        for problem in problems:
            print(f"[learn] run NOT logged: {problem}", file=sys.stderr)
        return 2, ()
    os.makedirs(os.path.dirname(os.path.abspath(args.journal)), exist_ok=True)
    with open(args.journal, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=True) + "\n")
    print(f"[learn] run logged: {row['project']}/{row['branch']} round {row['round']}, "
          f"{row['confirmed']}/{row['raised']} confirmed; {cost_line(row, declared, carried)}")
    warn_round_cap(session_rounds(args.journal, row), sys.stdout)
    sizes = memory_sizes(args.journal)
    if sizes:
        print(f"[learn] memories: {sizes}")
    # Logged without them: their late totals belong to the next line.
    return 0, waiting


def readable_counts(args):
    """What readable.py counts on the diff under review, printed for the report.
    Measured here so the status never rests on a sentence of the model. None when
    it cannot be measured: a broken check must not cost the journal line."""
    try:
        import readable
        target = argparse.Namespace(repo=args.repo, base=args.base, head=None, staged=args.staged,
                                    state=args.readable_state or readable.STATE)
        report = readable.review(target)
    except readable.Refused as error:
        # A target that does not exist is a mistake of the caller: nothing was reviewed on it.
        print(f"lisible: non mesuré ({error})")
        return {"refused": str(error)}
    except Exception as error:  # noqa: BLE001 - a bug of the check is reported, not raised
        print(f"lisible: non mesuré ({error})")
        return None
    print(report.render())
    return {"blocking": len(report.blocking), "waived": len(report.waived),
            "signals": len(report.signals), "tests": len(report.in_tests),
            "read": len(report.change.read), "unread": len(report.change.unread)}


def unreadable_approve_problems(row):
    counts = row.get("readable")
    if not row["verdict"].startswith("approve") or not counts:
        return []
    if "refused" in counts:
        return [f"readability not measured, {counts['refused']}: give --base or --staged as in the review"]
    if not counts["blocking"]:
        return []
    return [f"{counts['blocking']} readability blocker(s) without a waiver (BLOQUE lines above): "
            "fix the design, or waive each with `readable.py waive <id> --reason ...`, "
            "or log another verdict"]


def refuse_outcome(*problems):
    for problem in problems:
        print(f"[learn] outcome NOT recorded: {problem}", file=sys.stderr)
    return 2


def loop_close_problems(row, via_log=True):
    """Checked by `log` and `outcome`, not by `check`: lines before 1.34.0 had no such rule."""
    if "nits_batch" not in row:
        return []
    approving = (row.get("verdict") or "").startswith("approve")
    fixed = row.get("fixed")
    already = f"this loop round is already logged `{row.get('verdict')}`"
    if row["nits_batch"] and not (row.get("loop") and approving and (fixed or 0) > 0):
        return ["--nits-batch only closes a loop (--loop, an approve verdict) whose round "
                "fixed nits (--fixed > 0)" if via_log else
                f"{already} with a nits batch: its fix count stays above 0"]
    if row.get("loop") and fixed is None:
        return ["a loop round knows what became of its findings: give --fixed and --rejected "
                "(reference/memory.md)"]
    if row.get("loop") and approving and fixed > 0 and not row["nits_batch"]:
        if not via_log:
            return [f"{already}: a fix made after it was not re-read, review it in a new round"]
        return [f"a loop round that fixed {fixed} finding(s) cannot be `{row['verdict']}`: "
                "nobody re-read the fixes. Log `request-changes` and review the delta in the "
                "next round; if the round fixed only nits, in one batch checked by the gate "
                "and a direct reading, give --nits-batch"]
    return []


def review_session():
    """The session a round counts in: the one that delegated it (delegate.py), else this
    one. Each delegated review runs in a fresh session, which alone would escape the cap."""
    return os.environ.get("SENIOR_REVIEW_PARENT_SESSION") or os.environ.get("CLAUDE_CODE_SESSION_ID")


def session_rows(journal, ident, after_line=0):
    """Rounds with reviewers of this branch in this session, loop or not. None outside a
    session or on a detached HEAD, where unrelated reviews share the branch name."""
    session = review_session()
    if not session or ident["branch"] == "HEAD":
        return None
    return [row for number, row in read_journal(journal)
            if number > after_line and row and row.get("session") == session and row.get("tier") != "confirmation"
            and row.get("project") == ident["project"] and row.get("branch") == ident["branch"]]


def session_rounds(journal, ident):
    rows = session_rows(journal, ident)
    return None if rows is None else len(rows)


def arm_third_loop_round(args):
    """From loop round 3, one Opus reviewer (reference/loop.md); the hook enforces it."""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session or not args.loop or args.verdict.startswith("approve"):
        return
    ident = identity(args)
    # A review starts with `last` (Step 0): the loop in progress is what it logged since.
    rows = session_rows(args.journal, ident, review_start(session)) or []
    if sum(1 for row in rows if row.get("loop")) < 2:
        return
    fanout_cap.single_opus(session)
    # Armed at the cap too: the user may grant one more round.
    if (session_rounds(args.journal, ident) or 0) >= ROUND_CAP:
        print("[learn] if the user grants another round: one opus reviewer, enforced by the hook")
    else:
        print("[learn] next loop round: one opus reviewer on the delta, enforced by the hook")


def review_start_path(session_id):
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", session_id)
    return os.path.join(tempfile.gettempdir(), f"senior-review-review-{safe}.txt")


def save_review_start(session_id, journal):
    last_line = max((number for number, _ in read_journal(journal)), default=0)
    try:
        with open(review_start_path(session_id), "w") as fh:
            fh.write(str(last_line))
    except OSError as error:
        print(f"[learn] review start not saved ({error}): the loop rounds count the session",
              file=sys.stderr)


def review_start(session_id):
    try:
        with open(review_start_path(session_id)) as fh:
            return int(fh.read())
    except (OSError, ValueError):
        return 0


def warn_round_cap(rounds, stream):
    if rounds is not None and rounds >= ROUND_CAP:
        print(f"[learn] round cap reached: {rounds} rounds of this branch in this session, "
              "loop or not. Do not open another: report what is fixed, proven and still open, "
              "and ask the user (reference/loop.md)", file=stream)


def cmd_outcome(args):
    if not os.path.exists(args.journal):
        return refuse_outcome("no journal yet")
    with journal_lock(args.journal):
        return patch_outcome(args)


def patch_outcome(args):
    """Patch one line in place; every other line is kept byte for byte."""
    project = args.project or project_name(args.repo)
    branch = args.branch or git(args.repo, "rev-parse", "--abbrev-ref", "HEAD")
    # Write through a symlink instead of replacing it with a regular file.
    journal = os.path.realpath(args.journal)
    with open(journal, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    this_branch = []
    for index, line in enumerate(lines):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("project") == project and row.get("branch") == branch:
            this_branch.append((index, row))
    where = f"{project}/{branch}"
    if args.round is None:
        candidates = [(index, row) for index, row in this_branch if not row.get("legacy")]
        if not candidates:
            return refuse_outcome(f"no non-legacy review for {where} (legacy lines are never patched)")
        index, row = candidates[-1]
    else:
        candidates = [(index, row) for index, row in this_branch if row.get("round") == args.round]
        if not candidates:
            return refuse_outcome(f"no logged review for {where} round {args.round}")
        if len(candidates) > 1:
            return refuse_outcome(f"round {args.round} of {where} matches {len(candidates)} lines: "
                                  "ambiguous")
        index, row = candidates[0]
        if row.get("legacy"):
            return refuse_outcome(f"round {args.round} of {where} is a legacy line, never patched")
    row.update(fixed=args.fixed, rejected=args.rejected, deferred=args.deferred)
    problems = outcome_problems(row) or loop_close_problems(row, via_log=False)
    if problems:
        return refuse_outcome(*problems)
    row["pending"] = pending_findings(row)
    lines[index] = json.dumps(row, ensure_ascii=True)
    mode = stat.S_IMODE(os.stat(journal).st_mode)
    # Same folder as the journal so os.replace stays atomic.
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=os.path.dirname(journal),
                                     delete=False) as tmp:
        tmp.write("\n".join(lines) + "\n")
    os.chmod(tmp.name, mode)
    os.replace(tmp.name, journal)
    print(f"[learn] outcome recorded: {where} round {row.get('round')}, "
          f"{row['fixed']} fixed, {row['rejected']} rejected, {row['deferred']} deferred, "
          f"{row['pending']} pending")
    return 0


def cmd_last(args):
    ident = identity(args)
    known = compare_with_previous(args, ident)
    previous = known["previous"]
    same_diff = known["same_diff"]
    # Raised nothing yet did not approve: its reviewers failed or stayed silent (or
    # only the gate failed). Confirming it could replay the gate with no reviewer at all.
    if (same_diff and previous.get("tier") != "confirmation" and not previous.get("raised")
            and not str(previous.get("verdict")).startswith("approve")):
        same_diff = False
    report = {"project": ident["project"], "branch": ident["branch"],
              "next_round": known["round"], "same_diff": same_diff,
              "new_loc": known["new_loc"], "previous": known["previous"],
              "session_rounds": session_rounds(args.journal, ident),
              "session_context": session_context()}
    if previous and (previous.get("pending") or 0) > 0:
        report["pending_outcome"] = previous["pending"]
    print(json.dumps(report, ensure_ascii=False))
    warn_round_cap(report["session_rounds"], sys.stderr)
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if session:
        save_review_start(session, args.journal)
    # `last` opens a round (Step 0). Reviewer-typed agents launched earlier in the
    # session for an audit or a check are not part of this round's fan-out.
    open_round()
    return 0


def session_context():
    """Tokens the session's last assistant turn read (cache included): what every
    orchestrator turn of a review run here would re-read. None outside a session."""
    path = transcript_path("auto")
    if not path:
        return None
    last = None
    try:
        with open(path, "rb") as fh:
            for raw in fh:
                if b'"assistant"' not in raw:
                    continue
                try:
                    usage = json.loads(raw)["message"]["usage"]
                except (ValueError, KeyError, TypeError):
                    continue
                # An API error leaves a synthetic turn whose usage is all zeros.
                last = sum(usage.get(name) or 0 for name in (
                    "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")) or last
    except OSError:
        return None
    return last


def cmd_check(args):
    bad = 0
    for number, row in read_journal(args.journal):
        if row is None:
            problems = ["not valid JSON"]
        elif row.get("legacy"):
            continue
        else:
            problems = validate(row)
        if problems:
            bad += 1
            print(f"line {number}: {'; '.join(problems)}")
    print(f"{bad} invalid line(s)")
    return 1 if bad else 0


def main(argv=None):
    # The whole docstring, because SKILL.md points here for the counter rules.
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--journal", default=JOURNAL)
    sub = parser.add_subparsers(dest="command", required=True)

    def target_args(p):
        p.add_argument("--repo", default=".")
        p.add_argument("--base", help="ref of a branch review (git diff base...HEAD)")
        p.add_argument("--staged", action="store_true")
        p.add_argument("--project", help="override; default is the origin remote name")
        p.add_argument("--branch", help="override, e.g. pr-42; default is the current branch")

    log = sub.add_parser("log")
    target_args(log)
    log.add_argument("--tier", required=True, choices=TIERS)
    log.add_argument("--loop", action="store_true")
    log.add_argument("--verdict", required=True, choices=VERDICTS)
    for counter in ("loc", "raised", "confirmed", "dropped-gate", "agents"):
        log.add_argument(f"--{counter}", required=True, type=int)
    log.add_argument("--refuted-panel", type=int, default=0, help="findings a one-off refuter dropped (default 0); "
                     "lines before 1.35.0 hold the refute panel's")
    log.add_argument("--settled", type=int, default=0)
    log.add_argument("--out-of-scope", type=int, default=0)
    # Optional on purpose: a required field pushes the model to invent a number.
    log.add_argument("--tokens", type=int)
    for outcome_key in OUTCOMES:
        log.add_argument(f"--{outcome_key}", type=int)
    # Free text on purpose: model names change faster than any enum. Required because
    # the per-model table of `learn` needs it, and the orchestrator always knows it.
    log.add_argument("--model", required=True, type=lambda name: name.strip().lower(),
                     help="model of the dimension reviewers, e.g. sonnet")
    log.add_argument("--transcript", default="auto", help="session transcript path, "
                     "default `auto`; fills orch_*, tokens and agent_models")
    log.add_argument("--readable-state", help=argparse.SUPPRESS)
    log.add_argument("--nits-batch", action="store_true", help="with --loop: the round "
                     "fixed only nits, in one batch checked by the gate and a direct reading")
    log.add_argument("--allow-pending", action="store_true", help="log even if a reviewer "
                     "launched in the round has no token total (stopped or killed)")
    log.add_argument("--since", type=parse_instant, help="ISO instant; earlier transcript "
                     "lines are ignored (default with `auto`: where the previous `last` or `log` of the session left the file)")

    outcome = sub.add_parser("outcome")
    target_args(outcome)
    outcome.add_argument("--fixed", required=True, type=int)
    outcome.add_argument("--rejected", required=True, type=int)
    outcome.add_argument("--deferred", type=int, default=0)
    outcome.add_argument("--round", type=int, help="default is the last round of the branch")

    target_args(sub.add_parser("last"))
    sub.add_parser("check")

    args = parser.parse_args(argv)
    return {"log": cmd_log, "outcome": cmd_outcome, "last": cmd_last,
            "check": cmd_check}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
