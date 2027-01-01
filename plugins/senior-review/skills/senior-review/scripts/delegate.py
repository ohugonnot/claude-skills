#!/usr/bin/env python3
"""Run a review in a separate, fresh Claude session instead of the current one.

Every orchestrator turn re-reads the whole context of the session it runs in: a
review run inside a 200k working session pays 200k per turn, the same review in a
fresh session about 70k. This script starts that fresh session (`claude -p`), with
the same skill, in auto permission mode, and prints its report.

    python3 delegate.py run --args "--base origin/main" [--brief FILE] [--model opus]
    python3 delegate.py resume --session ID --message "answer to its question"

The fresh session has no user: a question it would ask ends its report, under a
"Questions" heading; `resume` sends the answer back to that same session. It writes
its report to a file next to --out, printed here: its last message may only point
at an earlier one. It runs with SENIOR_REVIEW_DELEGATED=1, and this script refuses
to run under that marker, so a delegated review never delegates again; and with
SENIOR_REVIEW_PARENT_SESSION, so its round counts in this session's round cap. The
full JSON answer is kept in --out (default: a temp file); the last line printed
names the session, its cost and the resume command.

Exit 0 on a report; 2 when the session failed or did not answer JSON (a report it
wrote before failing is printed, marked partial); 3 when already delegated (run the
review here instead); 4 when it wrote no report file (its last message is printed,
marked: it may be a summary).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

MARKER = "SENIOR_REVIEW_DELEGATED"
PARENT = "SENIOR_REVIEW_PARENT_SESSION"
NO_USER = ("Tu tournes sans utilisateur, lancé par une autre session. Le sort du tour précédent "
           "(`pending_outcome`) est traité par elle : ne le demande pas. Mode spécialiste : "
           "assume celui détecté et dis-le. Ne poste rien sur la PR, même si le contexte le demande : "
           "elle le fera. Une autre question que tu poserais à l'utilisateur "
           "(AskUserQuestion compris) va à la fin du rapport, sous un titre « Questions », et tu "
           "t'arrêtes là. Écris le rapport complet, questions comprises, dans {report}.")
VALUED = ("--args", "--message")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # argparse takes a value that starts with "-" for an option: glue it to its flag.
    for index in range(len(argv) - 2, -1, -1):
        if argv[index] in VALUED:
            argv[index:index + 2] = [f"{argv[index]}={argv[index + 1]}"]
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--args", default="", help="senior-review arguments, as typed")
    run.add_argument("--brief", help="file with what the session knows and the review needs")
    run.add_argument("--model", default="opus")
    resume = sub.add_parser("resume")
    resume.add_argument("--session", required=True)
    resume.add_argument("--message", required=True)
    for command in (run, resume):
        command.add_argument("--repo", default=".")
        command.add_argument("--out")
    args = parser.parse_args(argv)
    if os.environ.get(MARKER):
        print(f"already delegated ({MARKER} is set): run the review in this session",
              file=sys.stderr)
        return 3
    out = args.out
    if not out:
        handle, out = tempfile.mkstemp(prefix="senior-review-delegate-", suffix=".json")
        os.close(handle)
    report = os.path.splitext(out)[0] + ".report.md"
    try:
        answer = converse(args, report)
    except (OSError, ValueError) as failure:
        print(f"delegated session failed: {failure}", file=sys.stderr)
        answer = None
    failed = answer is None or bool(answer.get("is_error"))
    try:
        with open(report, encoding="utf-8") as fh:
            text = fh.read().strip()
    except OSError:
        text = ""
    if text:
        print(f"[partial: the delegated session failed after writing it]\n{text}" if failed else text)
    elif answer is not None:
        print("[no report file: the session's last message follows, it may only be a summary]\n"
              + (answer.get("result") or ""))
    if answer is None:
        return 2
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(answer, fh, ensure_ascii=False)
    session = answer.get("session_id")
    print(f"\n[delegate] session {session}, cost {answer.get('total_cost_usd')} USD, json {out}; "
          f"resume: python3 {os.path.abspath(__file__)} resume --session {session} "
          f"--repo {os.path.abspath(args.repo)} --message \"...\"")
    if failed:
        print(f"delegated session ended in error: {answer.get('subtype')} "
              f"{answer.get('errors') or ''}", file=sys.stderr)
        return 2
    return 0 if text else 4


def converse(args, report):
    """The session's JSON answer; OSError or ValueError when there is none."""
    if os.path.exists(report):
        os.remove(report)
    if args.command == "run":
        # Posting needs the user's yes, and the fresh session has no user.
        asked = re.sub(r"(^|\s)--comment(?=\s|$)", "", args.args)
        prompt = f"/senior-review {asked}".strip()
        if args.brief:
            with open(args.brief, encoding="utf-8") as fh:
                prompt += "\n\nContexte transmis par la session qui délègue :\n" + fh.read().strip()
        claude = ["claude", "-p", prompt + "\n\n" + NO_USER.format(report=report),
                  "--model", args.model]
    else:
        claude = ["claude", "-p", f"{args.message}\n\n(Rapport complet à réécrire dans {report}. Ne poste rien sur la PR.)",
                  "--resume", args.session]
    claude += ["--permission-mode", "auto", "--output-format", "json"]
    environ = {**os.environ, MARKER: "1"}
    parent = os.environ.get(PARENT) or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if parent:
        environ[PARENT] = parent
    finished = subprocess.run(claude, cwd=args.repo, capture_output=True, text=True, env=environ)
    answer = parse_answer(finished.stdout)
    if answer is None:
        raise ValueError(f"exit {finished.returncode}: "
                         f"{(finished.stderr or finished.stdout)[-2000:]}") from None
    if not isinstance(answer, dict):
        raise ValueError(f"answer is not an object: {finished.stdout[-2000:]}")
    return answer


def parse_answer(stdout):
    """The JSON answer, even with a warning printed before or after it; None if absent."""
    for candidate in [stdout, *reversed(stdout.splitlines())]:
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    return None


if __name__ == "__main__":
    sys.exit(main())
