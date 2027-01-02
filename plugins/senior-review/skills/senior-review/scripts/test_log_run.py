import argparse
import contextlib
import fcntl
import io
import json
import os
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

import log_run
import readable

COUNTS = ["--tier", "standard", "--verdict", "approve", "--loc", "10", "--raised", "3",
          "--confirmed", "2", "--dropped-gate", "1", "--refuted-panel", "0", "--agents", "2",
          "--tokens", "1000", "--model", "sonnet"]


def without(argv, flag):
    if flag not in argv:
        return list(argv)
    at = argv.index(flag)
    return argv[:at] + argv[at + 2:]


def sh(repo, *cmd):
    subprocess.run(cmd, cwd=repo, check=True, capture_output=True)


class LogRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, "repo")
        os.mkdir(self.repo)
        # Run inside a Claude Code session, `auto` would read that session's transcript
        # and the round stamp would land in the shared temp folder.
        env = {key: value for key, value in os.environ.items()
               if key not in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR",
                              "SENIOR_REVIEW_PARENT_SESSION", "SENIOR_REVIEW_DELEGATED")
               and not key.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        for patcher in (mock.patch.dict(os.environ, env, clear=True),
                        mock.patch.object(readable, "STATE", os.path.join(self.tmp.name, "readable.json")),
                        mock.patch.object(tempfile, "tempdir", self.tmp.name)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.journal = os.path.join(self.tmp.name, "mem", "runs.jsonl")
        sh(self.repo, "git", "init", "-q", "-b", "main")
        sh(self.repo, "git", "config", "user.email", "t@t")
        sh(self.repo, "git", "config", "user.name", "t")
        sh(self.repo, "git", "remote", "add", "origin", "git@gitlab.com:team/shop.git")
        self.commit("a.txt", "one\n")
        sh(self.repo, "git", "checkout", "-q", "-b", "feat")

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, name, content):
        with open(os.path.join(self.repo, name), "w") as fh:
            fh.write(content)
        sh(self.repo, "git", "add", name)
        sh(self.repo, "git", "commit", "-q", "-m", name)

    def run_cmd(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = log_run.main(["--journal", self.journal, *argv, "--repo", self.repo]
                                if argv[0] != "check" else ["--journal", self.journal, *argv])
        return code, out.getvalue(), err.getvalue()

    def lines(self):
        with open(self.journal) as fh:
            return fh.read().splitlines()

    def rows(self):
        return [json.loads(line) for line in self.lines()]

    def write_nested_function(self, name="src/Folders.php"):
        path = os.path.join(self.repo, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write("<?php\n$kept = array_map(\n    fn ($folder) => keep($folder, fn () => label(revoke($folder))),\n"
                     "    $folders\n);\n")

    def test_approve_is_refused_while_a_readability_blocker_has_no_waiver(self):
        self.write_nested_function()
        code, out, err = self.run_cmd("log", *COUNTS)
        self.assertEqual(code, 2)
        self.assertIn("1 readability blocker(s) without a waiver", err)
        self.assertIn("BLOQUE ", out)
        self.assertFalse(os.path.exists(self.journal))

    def test_approve_after_fixes_is_refused_the_same_way(self):
        self.write_nested_function()
        argv = without(COUNTS, "--verdict") + ["--verdict", "approve-after-fixes"]
        self.assertEqual(self.run_cmd("log", *argv)[0], 2)

    def test_the_target_of_the_review_is_the_one_measured(self):
        self.write_nested_function()
        sh(self.repo, "git", "add", "-A")
        self.assertEqual(self.run_cmd("log", *COUNTS, "--staged")[0], 2)
        sh(self.repo, "git", "commit", "-q", "-m", "nested")
        code, out, _ = self.run_cmd("log", *COUNTS, "--base", "main")
        self.assertEqual(code, 2)
        self.assertIn("lisible: BLOQUÉ · 1 bloquant(s)", out)

    def test_another_verdict_is_logged_with_the_readability_counts(self):
        self.write_nested_function()
        argv = without(COUNTS, "--verdict") + ["--verdict", "request-changes"]
        code, out, _ = self.run_cmd("log", *argv)
        self.assertEqual(code, 0)
        self.assertIn("lisible: BLOQUÉ · 1 bloquant(s)", out)
        self.assertEqual(self.rows()[0]["readable"], {"blocking": 1, "waived": 0, "signals": 0, "tests": 0,
                                                      "read": 1, "unread": 0})

    def test_approve_passes_once_the_blocker_is_waived(self):
        self.write_nested_function()
        report = readable.review(argparse.Namespace(repo=self.repo, base=None, head=None, staged=False,
                                                    state=readable.STATE))
        with contextlib.redirect_stdout(io.StringIO()):
            readable.main(["--state", readable.STATE, "waive", report.blocking[0].ident, "--repo", self.repo,
                           "--reason", "the inner call is the whole point of this helper"])
        code, out, _ = self.run_cmd("log", *COUNTS)
        self.assertEqual(code, 0)
        self.assertIn("DEROGE ", out)
        self.assertEqual(self.rows()[0]["readable"]["waived"], 1)

    def test_a_blocker_in_a_test_file_never_refuses_approve(self):
        self.write_nested_function("tests/FoldersTest.php")
        code, _, _ = self.run_cmd("log", *COUNTS)
        self.assertEqual(code, 0)
        self.assertEqual(self.rows()[0]["readable"], {"blocking": 0, "waived": 0, "signals": 0, "tests": 1,
                                                      "read": 1, "unread": 0})

    def test_a_broken_readability_check_does_not_cost_the_line(self):
        with mock.patch.object(readable, "review", side_effect=RuntimeError("boom")):
            code, out, _ = self.run_cmd("log", *COUNTS)
        self.assertEqual(code, 0)
        self.assertIn("lisible: non mesuré (boom)", out)
        self.assertIsNone(self.rows()[0]["readable"])

    def test_valid_line_is_appended_with_derived_fields(self):
        code, _, _ = self.run_cmd("log", *COUNTS)
        self.assertEqual(code, 0)
        row = self.rows()[0]
        self.assertEqual(row["project"], "shop")
        self.assertEqual(row["branch"], "feat")
        self.assertEqual(row["round"], 1)
        self.assertFalse(row["loop"])
        self.assertIsNone(row["same_diff"])

    def test_logged_round_resets_the_fanout_cap(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess"}), \
                mock.patch.object(log_run.fanout_cap, "reset") as reset:
            self.run_cmd("log", *COUNTS)
        reset.assert_called_once_with("sess")

    def test_opening_a_round_resets_the_fanout_cap(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess"}), \
                mock.patch.object(log_run.fanout_cap, "reset") as reset:
            self.run_cmd("last")
        reset.assert_called_once_with("sess")

    def test_opening_a_round_without_a_session_resets_nothing(self):
        env = {key: value for key, value in os.environ.items()
               if key not in ("CLAUDE_CODE_SESSION_ID", "SENIOR_REVIEW_PARENT_SESSION")}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(log_run.fanout_cap, "reset") as reset:
            code, _, _ = self.run_cmd("last")
        self.assertEqual(code, 0)
        reset.assert_not_called()

    def test_refused_log_keeps_the_fanout_count(self):
        counts = list(COUNTS)
        counts[counts.index("--raised") + 1] = "9"
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess"}), \
                mock.patch.object(log_run.fanout_cap, "reset") as reset:
            code, _, _ = self.run_cmd("log", *counts)
        self.assertNotEqual(code, 0)
        reset.assert_not_called()

    def test_broken_invariant_writes_nothing(self):
        counts = list(COUNTS)
        counts[counts.index("--confirmed") + 1] = "3"
        code, _, err = self.run_cmd("log", *counts)
        self.assertEqual(code, 2)
        self.assertIn("recount", err)
        self.assertFalse(os.path.exists(self.journal))

    def test_tier_outside_enum_is_refused(self):
        counts = list(COUNTS)
        counts[counts.index("--tier") + 1] = "standard+loop"
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_cmd("log", *counts)

    def test_missing_tokens_is_logged_as_null(self):
        counts = without(COUNTS, "--tokens")
        self.assertEqual(self.run_cmd("log", *counts)[0], 0)
        self.assertIsNone(self.rows()[0]["tokens"])

    def test_round_is_derived_and_new_loc_measured_between_heads(self):
        self.run_cmd("log", *COUNTS, "--base", "main")
        self.commit("b.txt", "x\ny\nz\n")
        self.run_cmd("log", *COUNTS, "--base", "main")
        second = self.rows()[1]
        self.assertEqual(second["round"], 2)
        self.assertEqual(second["new_loc"], 3)
        self.assertFalse(second["same_diff"])

    def test_unchanged_working_tree_is_same_diff(self):
        with open(os.path.join(self.repo, "new.txt"), "w") as fh:
            fh.write("untracked\n")
        self.run_cmd("log", *COUNTS)
        _, out, _ = self.run_cmd("last")
        self.assertTrue(json.loads(out)["same_diff"])
        with open(os.path.join(self.repo, "new.txt"), "w") as fh:
            fh.write("edited\n")
        _, out, _ = self.run_cmd("last")
        self.assertFalse(json.loads(out)["same_diff"])

    def test_a_review_that_covered_nothing_is_never_confirmed(self):
        empty = ["--tier", "standard", "--loc", "10", "--raised", "0", "--confirmed", "0",
                 "--dropped-gate", "0", "--agents", "2", "--model", "sonnet"]
        with open(os.path.join(self.repo, "new.txt"), "w") as fh:
            fh.write("untracked\n")
        self.run_cmd("log", *empty, "--verdict", "needs-discussion")
        _, out, _ = self.run_cmd("last")
        self.assertIs(json.loads(out)["same_diff"], False)
        self.run_cmd("log", *empty, "--verdict", "approve")
        _, out, _ = self.run_cmd("last")
        self.assertTrue(json.loads(out)["same_diff"])
        # A confirmation launches no reviewer by design: a failed gate replay stays confirmable.
        self.run_cmd("log", *without(empty, "--tier"), "--tier", "confirmation", "--verdict", "request-changes")
        _, out, _ = self.run_cmd("last")
        self.assertTrue(json.loads(out)["same_diff"])

    def test_uncommitted_fix_between_base_rounds_is_not_same_diff(self):
        self.commit("b.txt", "x\n")
        self.run_cmd("log", *COUNTS, "--base", "main")
        _, out, _ = self.run_cmd("last", "--base", "main")
        self.assertTrue(json.loads(out)["same_diff"])
        with open(os.path.join(self.repo, "b.txt"), "w") as fh:
            fh.write("x\nfixed\n")
        _, out, _ = self.run_cmd("last", "--base", "main")
        self.assertFalse(json.loads(out)["same_diff"])

    def test_committed_work_without_base_is_not_same_diff(self):
        # Reviewing committed work without --base hashes an empty diff: two
        # different commits must not look like an unchanged diff.
        self.run_cmd("log", *COUNTS)
        self.commit("b.txt", "x\n")
        _, out, _ = self.run_cmd("last")
        self.assertIsNone(json.loads(out)["same_diff"])

    def test_rewritten_previous_head_gives_null_new_loc(self):
        self.run_cmd("log", *COUNTS, "--base", "main")
        rows = self.rows()
        rows[0]["head"] = "deadbee"
        with open(self.journal, "w") as fh:
            fh.write(json.dumps(rows[0]) + "\n")
        _, out, _ = self.run_cmd("last", "--base", "main")
        self.assertIsNone(json.loads(out)["new_loc"])

    def test_log_without_outcome_stores_null(self):
        self.assertEqual(self.run_cmd("log", *COUNTS)[0], 0)
        row = self.rows()[0]
        for key in ("fixed", "rejected", "deferred"):
            self.assertIsNone(row[key])
        self.assertEqual(row["pending"], 2)

    def test_outcome_patches_only_the_matching_round(self):
        self.run_cmd("log", *COUNTS)
        self.run_cmd("log", *COUNTS)
        with open(self.journal, "a") as fh:
            fh.write("not json\n")
        before = self.lines()
        code, _, _ = self.run_cmd("outcome", "--fixed", "1", "--rejected", "1", "--round", "1")
        self.assertEqual(code, 0)
        after = self.lines()
        self.assertEqual(after[1:], before[1:])
        first = json.loads(after[0])
        self.assertEqual((first["fixed"], first["rejected"], first["deferred"], first["pending"]),
                         (1, 1, 0, 0))
        self.assertEqual(json.loads(after[0])["raised"], json.loads(before[0])["raised"])
        # Without --round, the last round of the branch is patched.
        self.run_cmd("outcome", "--fixed", "2", "--rejected", "0")
        self.assertEqual(json.loads(self.lines()[1])["fixed"], 2)

    def test_outcome_over_confirmed_is_refused(self):
        self.run_cmd("log", *COUNTS)
        before = self.lines()
        code, _, err = self.run_cmd("outcome", "--fixed", "2", "--rejected", "1")
        self.assertEqual(code, 2)
        self.assertIn("exceeds confirmed", err)
        self.assertEqual(self.lines(), before)
        os.remove(self.journal)
        code, _, _ = self.run_cmd("log", *COUNTS, "--fixed", "3")
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.journal))

    def test_fixed_without_rejected_is_refused(self):
        # A loop that fixed everything left rejected at null: learn skipped 31 such runs.
        code, _, err = self.run_cmd("log", *COUNTS, "--fixed", "1")
        self.assertEqual(code, 2)
        self.assertIn("go together", err)
        self.assertFalse(os.path.exists(self.journal))

    def test_last_reports_pending_outcome(self):
        self.run_cmd("log", *COUNTS)
        self.assertEqual(json.loads(self.run_cmd("last")[1])["pending_outcome"], 2)
        self.run_cmd("outcome", "--fixed", "2", "--rejected", "0")
        self.assertNotIn("pending_outcome", json.loads(self.run_cmd("last")[1]))

    def write_rows(self, rows):
        with open(self.journal, "w") as fh:
            fh.write("".join(json.dumps(row) + "\n" for row in rows))

    def test_outcome_refuses_a_legacy_line(self):
        self.run_cmd("log", *COUNTS)
        self.write_rows([dict(self.rows()[0], legacy=True)])
        before = self.lines()
        for extra in ([], ["--round", "1"]):
            code, _, err = self.run_cmd("outcome", "--fixed", "1", "--rejected", "1", *extra)
            self.assertEqual(code, 2)
            self.assertIn("legacy", err)
            self.assertEqual(self.lines(), before)

    def test_outcome_without_round_skips_a_legacy_last_line(self):
        self.run_cmd("log", *COUNTS)
        self.run_cmd("log", *COUNTS)
        self.write_rows([self.rows()[0], dict(self.rows()[1], legacy=True)])
        self.assertEqual(self.run_cmd("outcome", "--fixed", "2", "--rejected", "0")[0], 0)
        self.assertEqual(self.rows()[0]["fixed"], 2)
        self.assertIsNone(self.rows()[1]["fixed"])

    def test_outcome_refuses_an_ambiguous_round(self):
        self.run_cmd("log", *COUNTS)
        self.run_cmd("log", *COUNTS)
        self.write_rows([self.rows()[0], dict(self.rows()[1], round=1)])
        before = self.lines()
        code, _, err = self.run_cmd("outcome", "--fixed", "1", "--rejected", "1", "--round", "1")
        self.assertEqual(code, 2)
        self.assertIn("ambiguous", err)
        self.assertEqual(self.lines(), before)

    def test_outcome_does_not_patch_another_branch(self):
        self.run_cmd("log", *COUNTS)
        self.run_cmd("log", *COUNTS, "--branch", "other")
        self.run_cmd("outcome", "--fixed", "2", "--rejected", "0")
        self.assertEqual([row["fixed"] for row in self.rows()], [2, None])
        code, _, _ = self.run_cmd("outcome", "--fixed", "1", "--rejected", "0", "--branch", "ghost")
        self.assertEqual(code, 2)

    def test_negative_counts_are_refused(self):
        self.run_cmd("log", *COUNTS)
        before = self.lines()
        code, _, err = self.run_cmd("outcome", "--fixed", "-1", "--rejected", "2")
        self.assertEqual(code, 2)
        self.assertIn("must be an integer >= 0", err)
        self.assertEqual(self.lines(), before)
        code, _, _ = self.run_cmd("log", *COUNTS, "--fixed", "-1", "--rejected", "2")
        self.assertEqual(code, 2)
        self.assertEqual(self.lines(), before)

    def test_model_must_be_a_string(self):
        self.run_cmd("log", *COUNTS)
        for bad in (5, ["opus"]):
            problems = log_run.validate(dict(self.rows()[0], model=bad))
            self.assertIn("model must be a string or null", problems)

    def test_outcome_keeps_mode_and_symlink(self):
        self.run_cmd("log", *COUNTS)
        os.chmod(self.journal, 0o640)
        link = os.path.join(self.tmp.name, "link.jsonl")
        os.symlink(self.journal, link)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = log_run.main(["--journal", link, "outcome", "--fixed", "1", "--rejected", "1",
                                 "--repo", self.repo])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.stat(self.journal).st_mode & 0o777, 0o640)
        self.assertEqual(self.rows()[0]["fixed"], 1)

    def test_log_appended_during_outcome_is_not_lost(self):
        self.run_cmd("log", *COUNTS)
        real_replace = os.replace
        workers = []

        def racing_replace(source, target):
            worker = threading.Thread(target=log_run.main, args=(
                ["--journal", self.journal, "log", *COUNTS, "--repo", self.repo],))
            worker.start()
            workers.append(worker)
            worker.join(0.5)
            real_replace(source, target)

        with mock.patch.object(log_run.os, "replace", racing_replace):
            code, _, _ = self.run_cmd("outcome", "--fixed", "1", "--rejected", "1")
        workers[0].join(10)
        self.assertEqual(code, 0)
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.rows()[0]["fixed"], 1)

    def test_log_reads_the_journal_under_the_lock(self):
        held = []
        real_compare = log_run.compare_with_previous

        def spy(args, ident):
            with open(self.journal + ".lock", "w") as fh:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    held.append(False)
                except BlockingIOError:
                    held.append(True)
            return real_compare(args, ident)

        with mock.patch.object(log_run, "compare_with_previous", spy):
            self.run_cmd("log", *COUNTS)
        self.assertEqual(held, [True])

    def test_model_is_free_text_and_null_stays_valid_on_old_lines(self):
        self.run_cmd("log", *without(COUNTS, "--model"), "--model", " Opus ")
        row = self.rows()[0]
        self.assertEqual(row["model"], "opus")
        self.assertEqual(log_run.validate(dict(row, model=None)), [])

    def test_log_without_model_is_refused(self):
        # Optional, it was filled on 16 % of the lines: the per-model table stayed blind.
        with self.assertRaises(SystemExit) as refused, \
                contextlib.redirect_stderr(io.StringIO()):
            self.run_cmd("log", *without(COUNTS, "--model"))
        self.assertEqual(refused.exception.code, 2)
        self.assertFalse(os.path.exists(self.journal))

    def write_transcript(self, *entries):
        path = os.path.join(self.tmp.name, "session.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for entry in entries:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return path

    def assistant(self, stamp, output, fresh, created, read, message_id=None):
        message = {"usage": {"input_tokens": fresh, "cache_creation_input_tokens": created,
                             "cache_read_input_tokens": read, "output_tokens": output}}
        if message_id:
            message["id"] = message_id
        return {"type": "assistant", "timestamp": stamp, "message": message}

    def test_transcript_sums_assistant_turns_only(self):
        path = self.write_transcript(
            self.assistant("2026-10-29T10:00:00.000Z", 10, 1, 100, 1000),
            {"type": "user", "timestamp": "2026-10-29T10:00:30.000Z", "message": {}},
            self.assistant("2026-10-29T10:01:00.000Z", 20, 2, 200, 2000))
        self.assertEqual(self.run_cmd("log", *COUNTS, "--transcript", path)[0], 0)
        row = self.rows()[0]
        self.assertEqual((row["orch_turns"], row["orch_output"], row["orch_context"]),
                         (2, 30, 3303))

    def test_since_excludes_earlier_turns(self):
        path = self.write_transcript(
            self.assistant("2026-10-29T10:00:00.000Z", 10, 1, 100, 1000),
            {"type": "user", "timestamp": "2026-10-29T10:00:30.000Z", "message": {}},
            self.assistant("2026-10-29T10:01:00.000Z", 20, 2, 200, 2000))
        self.run_cmd("log", *COUNTS, "--transcript", path, "--since", "2026-10-29T10:00:45Z")
        row = self.rows()[0]
        self.assertEqual((row["orch_turns"], row["orch_output"], row["orch_context"]),
                         (1, 20, 2202))

    def test_message_written_on_several_lines_counts_once(self):
        path = self.write_transcript(
            self.assistant("2026-10-29T10:00:00.000Z", 10, 1, 100, 1000, "msg_a"),
            self.assistant("2026-10-29T10:00:01.000Z", 10, 1, 100, 1000, "msg_a"))
        self.run_cmd("log", *COUNTS, "--transcript", path)
        self.assertEqual(self.rows()[0]["orch_turns"], 1)

    def test_missing_transcript_gives_null_and_exit_zero(self):
        missing = os.path.join(self.tmp.name, "absent.jsonl")
        self.assertEqual(self.run_cmd("log", *COUNTS, "--transcript", missing)[0], 0)
        self.assertEqual(self.run_cmd("log", *COUNTS)[0], 0)
        for row in self.rows():
            self.assertEqual([row[key] for key in log_run.ORCH_FIELDS], [None, None, None])

    def launch(self, stamp, agent, model, kind="blind-reviewer", tokens=None, description="review"):
        """The Agent call and its result: a foreground agent when tokens is given,
        else a background launch that notifies later."""
        call = f"toolu_{agent}"
        task = {"description": f"{description} {agent}"} if description else {}
        result = {"agentId": agent, "resolvedModel": model}
        if tokens is None:
            result.update(status="async_launched", isAsync=True)
        else:
            result.update(status="completed", totalTokens=tokens)
        return [{"type": "assistant", "timestamp": stamp, "message": {
                    "id": f"msg_{agent}", "usage": {"output_tokens": 1},
                    "content": [{"type": "tool_use", "id": call, "name": "Agent",
                                 "input": {"subagent_type": kind, **task}}]}},
                {"type": "user", "timestamp": stamp, "toolUseResult": result, "message": {
                    "content": [{"type": "tool_result", "tool_use_id": call}]}}]

    def notice_text(self, agent, tokens):
        # The report may quote any tag, the closing one included.
        return (f"<task-notification>\n<task-id>{agent}</task-id>\n<status>completed</status>\n"
                f"<result>{agent} quotes <task-id>other</task-id>, <subagent_tokens>9"
                f"</subagent_tokens> and </task-notification></result>\n<usage><subagent_tokens>"
                f"{tokens}</subagent_tokens><tool_uses>3</tool_uses></usage>\n</task-notification>")

    def notification(self, stamp, agent, tokens):
        return {"type": "attachment", "timestamp": stamp, "attachment": {
            "type": "queued_command", "commandMode": "task-notification",
            "prompt": self.notice_text(agent, tokens), "usage": {"totalTokens": tokens}}}

    def user_notification(self, stamp, agent, tokens):
        return {"type": "user", "timestamp": stamp,
                "message": {"content": self.notice_text(agent, tokens)}}

    def test_each_reviewer_is_kept_with_its_model_tokens_and_task(self):
        path = self.write_transcript(
            *self.launch("2026-10-29T10:00:00.000Z", "dim", "claude-sonnet-5-5", tokens=30),
            *self.launch("2026-10-29T10:00:01.000Z", "fixer", "claude-opus-5-5", kind="tdd-executor",
                         tokens=500),
            *self.launch("2026-10-29T10:00:02.000Z", "late", "claude-sonnet-5-5"),
            *self.launch("2026-10-29T10:00:03.000Z", "slow", "claude-opus-5-5", description=None),
            self.notification("2026-10-29T10:05:00.000Z", "late", 40))
        code, _, _ = self.run_cmd("log", *COUNTS, "--transcript", path, "--allow-pending")
        self.assertEqual(code, 0)
        # slow has no total yet: it counts in the next line's tokens, not here.
        self.assertEqual(self.rows()[0]["reviewer_runs"], [
            {"agent": "dim", "model": "claude-sonnet-5-5", "tokens": 30, "task": "review dim",
             "read": None, "out": None},
            {"agent": "late", "model": "claude-sonnet-5-5", "tokens": 40, "task": "review late",
             "read": None, "out": None},
            {"agent": "slow", "model": "claude-opus-5-5", "tokens": None, "task": None,
             "read": None, "out": None}])

    def own_transcript(self, agent, *messages):
        own = os.path.join(self.tmp.name, "session", "subagents", f"agent-{agent}.jsonl")
        os.makedirs(os.path.dirname(own), exist_ok=True)
        with open(own, "w", encoding="utf-8") as fh:
            for message_id, fresh, created, read, output in messages:
                fh.write(json.dumps({"type": "assistant", "message": {"id": message_id, "usage": {
                    "input_tokens": fresh, "cache_creation_input_tokens": created,
                    "cache_read_input_tokens": read, "output_tokens": output}}}) + "\n")

    def test_a_reviewer_cost_is_what_its_own_transcript_read(self):
        path = self.write_transcript(
            *self.launch("2026-10-29T10:00:00.000Z", "dim", "claude-sonnet-5-5", tokens=30),
            *self.launch("2026-10-29T10:00:01.000Z", "sec", "claude-opus-5-5", tokens=40))
        # One API message is written once per content block: count it once.
        self.own_transcript("dim", ("m1", 100, 0, 0, 5), ("m1", 100, 0, 0, 5), ("m2", 10, 50, 100, 7))
        self.own_transcript("sec", ("m3", 20, 30, 0, 1))
        code, out, _ = self.run_cmd("log", *COUNTS, "--transcript", path)
        dim, sec = self.rows()[0]["reviewer_runs"]
        self.assertEqual((code, dim["read"], dim["out"], sec["read"], sec["out"]), (0, 260, 12, 50, 1))
        self.assertIn("reviewers read 310 context / 13 out", out)

    def test_a_missing_reviewer_file_leaves_the_total_unmeasured(self):
        path = self.write_transcript(
            *self.launch("2026-10-29T10:00:00.000Z", "dim", "claude-sonnet-5-5", tokens=30),
            *self.launch("2026-10-29T10:00:01.000Z", "gone", "claude-sonnet-5-5", tokens=40))
        self.own_transcript("dim", ("m1", 100, 0, 0, 5))
        code, out, _ = self.run_cmd("log", *COUNTS, "--transcript", path)
        gone = self.rows()[0]["reviewer_runs"][1]
        self.assertEqual((code, gone["read"], gone["out"]), (0, None, None))
        self.assertNotIn("reviewers read", out)

    def test_no_transcript_leaves_reviewer_runs_unknown(self):
        code, _, _ = self.run_cmd("log", *COUNTS, "--transcript", os.path.join(self.tmp.name, "none"))
        self.assertEqual(code, 0)
        self.assertIsNone(self.rows()[0]["reviewer_runs"])

    def test_refuted_panel_is_optional_and_counts_as_zero(self):
        code, _, err = self.run_cmd("log", *without(COUNTS, "--refuted-panel"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.rows()[0]["refuted_panel"], 0)

    def test_old_lines_with_panel_refutations_still_balance(self):
        counts = without(without(COUNTS, "--raised"), "--refuted-panel")
        code, _, err = self.run_cmd("log", *counts, "--raised", "5", "--refuted-panel", "2")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.rows()[0]["refuted_panel"], 2)
        self.assertEqual(self.run_cmd("check")[0], 0)

    def test_reviewer_tokens_and_models_come_from_the_transcript(self):
        path = self.write_transcript(
            *self.launch("2026-10-29T09:00:00.000Z", "early", "claude-opus-5-5"),
            *self.launch("2026-10-29T09:00:10.000Z", "fgearly", "claude-opus-5-5", tokens=7000),
            *self.launch("2026-10-29T09:00:20.000Z", "fixer0", "claude-opus-5-5", kind="tdd-executor"),
            *self.launch("2026-10-29T10:00:00.000Z", "bg", "claude-opus-5-5"),
            *self.launch("2026-10-29T10:00:01.000Z", "twin", "claude-sonnet-5-5"),
            *self.launch("2026-10-29T10:00:02.000Z", "fixer", "claude-opus-5-5", kind="tdd-executor"),
            # Launched before the window, and no previous line was logged without it: not carried.
            self.notification("2026-10-29T10:05:00.000Z", "early", 9000),
            self.notification("2026-10-29T10:05:30.000Z", "fixer0", 4000),
            self.notification("2026-10-29T10:06:00.000Z", "bg", 100),
            self.notification("2026-10-29T10:06:30.000Z", "fixer", 5000),
            # A resumed agent notifies again; this time as a user message.
            self.user_notification("2026-10-29T10:09:00.000Z", "bg", 50),
            self.user_notification("2026-10-29T10:09:10.000Z", "twin", 20),
            {"type": "attachment", "timestamp": "2026-10-29T10:09:30.000Z", "attachment": {
                "type": "queued_command", "commandMode": "prompt",
                "prompt": self.notice_text("bg", 400), "usage": {"totalTokens": 400}}},
            *self.launch("2026-10-29T10:10:00.000Z", "fg", "claude-sonnet-5-5", tokens=30))
        code, out, _ = self.run_cmd("log", *COUNTS, "--transcript", path,
                                    "--since", "2026-10-29T09:30:00Z")
        row = self.rows()[0]
        self.assertEqual(code, 0)
        self.assertEqual(row["tokens"], 200)
        self.assertEqual(row["agent_models"], {"claude-opus-5-5": 1, "claude-sonnet-5-5": 2})
        self.assertIn("cost: reviewers 200 tokens (claude-opus-5-5 1, claude-sonnet-5-5 2), "
                      "orchestrator 4 out / 0 context", out)
        self.assertIn("3 blind-reviewer launch(es) in this round, --agents says 2", out)

    def test_matching_counts_print_no_warning(self):
        path = self.write_transcript(
            *self.launch("2026-10-29T10:00:00.000Z", "one", "claude-sonnet-5-5", tokens=10),
            *self.launch("2026-10-29T10:00:01.000Z", "two", "claude-sonnet-5-5", tokens=20))
        code, out, _ = self.run_cmd("log", *COUNTS, "--transcript", path)
        self.assertEqual((code, len(self.rows())), (0, 1))
        self.assertNotIn("in this round", out)
        self.assertNotIn("without a total", out)

    def test_a_reviewer_without_a_total_refuses_the_line(self):
        path = self.write_transcript(
            *self.launch("2026-10-29T10:00:00.000Z", "done", "claude-sonnet-5-5", tokens=10),
            *self.launch("2026-10-29T10:00:01.000Z", "busy", "claude-sonnet-5-5"))
        code, _, err = self.run_cmd("log", *COUNTS, "--transcript", path)
        self.assertEqual(code, 2)
        self.assertIn("busy", err)
        self.assertFalse(os.path.exists(self.journal))
        code, out, _ = self.run_cmd("log", *COUNTS, "--transcript", path, "--allow-pending")
        row = self.rows()[0]
        self.assertEqual((code, row["tokens"], row["reviewers_without_total"]), (0, 10, 1))
        self.assertIn("cost: reviewers 10 tokens (claude-sonnet-5-5 2; 1 without a total)", out)

    def test_a_quoted_notification_is_not_counted(self):
        path = self.write_transcript(
            *self.launch("2026-10-29T10:00:00.000Z", "one", "claude-sonnet-5-5", tokens=10),
            {"type": "user", "timestamp": "2026-10-29T10:01:00.000Z", "message": {
                "content": "Another session sent a message: " + self.notice_text("one", 5000)}})
        self.run_cmd("log", *COUNTS, "--transcript", path)
        self.assertEqual(self.rows()[0]["tokens"], 10)

    def test_unreadable_transcript_keeps_the_given_tokens(self):
        missing = os.path.join(self.tmp.name, "absent.jsonl")
        _, out, _ = self.run_cmd("log", *COUNTS, "--transcript", missing)
        row = self.rows()[0]
        self.assertEqual((row["tokens"], row["agent_models"]), (1000, None))
        self.assertIn("cost: reviewers 1000 tokens (declared), orchestrator not measured", out)
        self.assertNotIn("in this round", out)
        _, out, _ = self.run_cmd("log", *without(COUNTS, "--tokens"), "--transcript", missing)
        self.assertIn("cost: reviewers not measured, orchestrator not measured", out)

    def test_transcript_without_agents_keeps_the_given_tokens(self):
        path = self.write_transcript(self.assistant("2026-10-29T10:00:00.000Z", 10, 1, 100, 1000))
        self.run_cmd("log", *COUNTS, "--transcript", path)
        row = self.rows()[0]
        self.assertEqual((row["tokens"], row["agent_models"]), (1000, {}))

    def session_transcript(self, *entries, mode="w"):
        """This session's file, in a project folder that is not the cwd's."""
        folder = os.path.join(self.tmp.name, "config", "projects", "-elsewhere")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "sess.jsonl"), mode, encoding="utf-8") as fh:
            for entry in entries:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def session(self):
        return mock.patch.dict(os.environ, {
            "CLAUDE_CODE_SESSION_ID": "sess",
            "CLAUDE_CONFIG_DIR": os.path.join(self.tmp.name, "config")})

    def test_last_reports_the_size_of_the_session_context(self):
        self.session_transcript(
            self.assistant("2026-10-29T09:00:00.000Z", 10, 1, 100, 1000),
            self.assistant("2026-10-29T09:05:00.000Z", 10, 5, 20, 180000))
        with self.session():
            _, out, _ = self.run_cmd("last")
        self.assertEqual(json.loads(out)["session_context"], 180025)
        # After a /compact the context shrinks; a line still being written does not parse;
        # an API error leaves a synthetic line whose usage is all zeros.
        self.session_transcript(
            self.assistant("2026-10-29T09:10:00.000Z", 10, 5, 20, 50000),
            self.assistant("2026-10-29T09:11:00.000Z", 0, 0, 0, 0), mode="a")
        with open(os.path.join(self.tmp.name, "config", "projects", "-elsewhere", "sess.jsonl"),
                  "a") as fh:
            fh.write('{"type": "assistant", "message": {"usage"')
        with self.session():
            _, out, _ = self.run_cmd("last")
        self.assertEqual(json.loads(out)["session_context"], 50025)
        _, out, _ = self.run_cmd("last")
        self.assertIsNone(json.loads(out)["session_context"])

    def test_each_round_is_read_from_where_the_previous_last_or_log_left_the_file(self):
        self.session_transcript(
            self.assistant("2026-10-29T09:00:00.000Z", 10, 1, 100, 1000),
            # Sizes are bytes: a line in French must not shift the round's start.
            {"type": "user", "timestamp": "2026-10-29T09:10:00.000Z",
             "message": {"content": "relis le diff : réécrit, déjà vérifié \u2014 merci"}},
            *self.launch("2026-10-29T09:30:00.000Z", "audit", "claude-sonnet-5-5"))
        with self.session():
            self.run_cmd("last")
            self.session_transcript(
                *self.launch("2026-10-29T09:40:00.000Z", "first", "claude-sonnet-5-5"),
                *self.launch("2026-10-29T10:05:00.000Z", "second", "claude-sonnet-5-5"),
                self.notification("2026-10-29T10:06:00.000Z", "second", 300), mode="a")
            self.run_cmd("log", *COUNTS, "--allow-pending")
            # Queued before the log, written after it: the line's stamp is the earlier one.
            # The audit, launched before `last`, belongs to no line.
            self.session_transcript(
                self.notification("2026-10-29T10:06:20.000Z", "audit", 9000),
                self.notification("2026-10-29T10:06:30.000Z", "first", 7),
                *self.launch("2026-10-29T10:15:00.000Z", "third", "claude-opus-5-5", tokens=40),
                mode="a")
            _, out, _ = self.run_cmd("log", *COUNTS)
        first, second = self.rows()
        self.assertEqual((first["tokens"], first["agent_models"], first["orch_turns"]),
                         (300, {"claude-sonnet-5-5": 2}, 2))
        self.assertEqual((second["tokens"], second["agent_models"]), (47, {"claude-opus-5-5": 1}))
        self.assertIn("(claude-opus-5-5 1; 7 carried from the previous line)", out)

    def test_the_newest_session_file_wins(self):
        for folder, mtime in (("-b-old", 1000), ("-a-new", 2000)):
            path = os.path.join(self.tmp.name, "config", "projects", folder, "sess.jsonl")
            os.makedirs(os.path.dirname(path))
            open(path, "w").close()
            os.utime(path, (mtime, mtime))
        with self.session():
            self.assertTrue(log_run.transcript_path("auto").endswith("-a-new/sess.jsonl"))

    def test_given_since_wins_over_the_round_start(self):
        self.session_transcript(
            *self.launch("2026-10-29T10:05:00.000Z", "early", "claude-sonnet-5-5", tokens=300),
            *self.launch("2026-10-29T10:15:00.000Z", "late", "claude-sonnet-5-5", tokens=40))
        with self.session():
            self.run_cmd("last")
            self.run_cmd("log", *COUNTS, "--since", "2026-10-29T10:10:00Z")
        self.assertEqual(self.rows()[0]["tokens"], 40)

    def test_a_given_transcript_is_read_whole_in_a_session(self):
        # Longer than the given file: its saved size would skip that file whole.
        self.session_transcript(*[self.assistant("2026-10-29T09:00:00.000Z", 10, 1, 100, 1000)] * 20)
        path = self.write_transcript(
            *self.launch("2026-10-29T10:05:00.000Z", "one", "claude-sonnet-5-5", tokens=300))
        with self.session():
            self.run_cmd("last")
            self.run_cmd("log", *COUNTS, "--transcript", path)
        self.assertEqual(self.rows()[0]["tokens"], 300)

    def test_without_a_round_start_the_session_is_not_summed(self):
        self.session_transcript(
            *self.launch("2026-10-29T10:05:00.000Z", "audit", "claude-opus-5-5", tokens=50000))
        with self.session():
            with open(log_run.round_start_path("sess"), "w") as fh:
                fh.write("not an instant")
            code, out, _ = self.run_cmd("log", *COUNTS)
        row = self.rows()[0]
        self.assertEqual(code, 0)
        self.assertEqual((row["tokens"], row["agent_models"], row["orch_turns"]), (1000, None, None))
        self.assertIn("no round start", out)
        self.assertNotIn("in this round", out)

    def test_auto_looks_under_home_without_a_config_dir(self):
        home = os.path.join(self.tmp.name, "home")
        folder = os.path.join(home, ".claude", "projects", "-elsewhere")
        os.makedirs(folder)
        open(os.path.join(folder, "sess.jsonl"), "w").close()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess", "HOME": home}):
            self.assertEqual(log_run.transcript_path("auto"), os.path.join(folder, "sess.jsonl"))

    def test_an_unsaved_round_start_does_not_fail_the_log(self):
        self.session_transcript(self.assistant("2026-10-29T09:00:00.000Z", 10, 1, 100, 1000))
        with self.session():
            self.run_cmd("last")
            self.assertIsNotNone(log_run.round_start())
            # The transcript is gone: its size cannot be read, the old start must not stay.
            os.remove(log_run.transcript_path("auto"))
            code, _, err = self.run_cmd("log", *COUNTS)
            self.assertIsNone(log_run.round_start())
        self.assertEqual(code, 0)
        self.assertIn("round start not saved", err)

    def test_auto_finds_the_session_file_whatever_the_cwd(self):
        self.session_transcript()
        with self.session():
            path = log_run.transcript_path("auto")
        self.assertEqual(path, os.path.join(self.tmp.name, "config", "projects", "-elsewhere",
                                            "sess.jsonl"))

    def test_check_reports_bad_lines_and_skips_legacy(self):
        os.makedirs(os.path.dirname(self.journal))
        self.run_cmd("log", *COUNTS)
        with open(self.journal, "a") as fh:
            fh.write('{"tier": "GO"}\n')
            fh.write('{"tier": "GO", "legacy": true}\n')
            fh.write("not json\n")
        code, out, _ = self.run_cmd("check")
        self.assertEqual(code, 1)
        self.assertIn("2 invalid line(s)", out)

    def loop_counts(self, verdict, fixed):
        counts = list(COUNTS)
        counts[counts.index("--verdict") + 1] = verdict
        return [*counts, "--loop", "--fixed", str(fixed), "--rejected", "0"]

    def test_loop_cannot_approve_a_fix_nobody_reread(self):
        # 39 loops out of 42 ended on a round with fixed > 0: the last fix went unread.
        for verdict in ("approve", "approve-after-fixes"):
            with self.subTest(verdict=verdict):
                code, _, err = self.run_cmd("log", *self.loop_counts(verdict, 1))
                self.assertEqual(code, 2)
                self.assertIn("re-read", err)
                self.assertFalse(os.path.exists(self.journal))

    def test_loop_round_with_fixes_logs_as_request_changes(self):
        code, _, _ = self.run_cmd("log", *self.loop_counts("request-changes", 2))
        self.assertEqual(code, 0)
        self.assertFalse(self.rows()[0]["nits_batch"])

    def test_loop_closes_on_fixed_nits_when_declared(self):
        code, _, _ = self.run_cmd("log", *self.loop_counts("approve", 2), "--nits-batch")
        self.assertEqual(code, 0)
        self.assertTrue(self.rows()[0]["nits_batch"])

    def test_loop_approve_with_nothing_fixed_is_logged(self):
        self.assertEqual(self.run_cmd("log", *self.loop_counts("approve", 0))[0], 0)

    def test_one_shot_approve_with_fixes_is_logged(self):
        # Outside a loop the user fixes after the review: no next round is due.
        counts = [*COUNTS, "--fixed", "2", "--rejected", "0"]
        self.assertEqual(self.run_cmd("log", *counts)[0], 0)

    def in_session(self, session):
        return mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": session,
                                            "CLAUDE_CONFIG_DIR": self.tmp.name})

    def test_round_cap_counts_every_round_of_the_session(self):
        # A 16-round run logged loop=false escaped the 5-round cap of the loop.
        with self.in_session("other"):
            self.run_cmd("log", *COUNTS)
        os.makedirs(os.path.dirname(self.journal), exist_ok=True)
        with open(self.journal, "a") as fh:
            fh.write("garbage{\n")
        with self.in_session("sess"):
            # Same session, but another branch, another project, or zero reviewers.
            sh(self.repo, "git", "checkout", "-q", "-b", "other")
            self.run_cmd("log", *COUNTS)
            sh(self.repo, "git", "checkout", "-q", "feat")
            self.run_cmd("log", *COUNTS, "--project", "elsewhere")
            confirmation = list(COUNTS)
            confirmation[confirmation.index("--tier") + 1] = "confirmation"
            self.run_cmd("log", *confirmation)
            for _ in range(3):
                _, out, err = self.run_cmd("log", *COUNTS)
                self.assertNotIn("round cap", out + err)
            code, report, err = self.run_cmd("last")
            self.assertEqual(json.loads(report)["session_rounds"], 3)
            self.assertNotIn("round cap", err)
            for rounds in (4, 5, 6):
                code, out, err = self.run_cmd("log", *self.loop_counts("request-changes", 1))
                self.assertEqual(code, 0)
                if rounds < 5:
                    self.assertNotIn("round cap", out + err)
            self.assertIn("round cap", out)
            _, report, err = self.run_cmd("last")
        self.assertEqual(json.loads(report)["session_rounds"], 6)
        self.assertIn("round cap", err)

    def test_a_delegated_round_counts_in_the_session_that_delegated_it(self):
        # Each delegated review runs in a fresh session: counted there, it escaped the cap.
        with self.in_session("sess"):
            self.run_cmd("log", *COUNTS)
        for delegated in ("fresh1", "fresh2"):
            with self.in_session(delegated), mock.patch.dict(os.environ, {
                    "SENIOR_REVIEW_PARENT_SESSION": "sess", "SENIOR_REVIEW_DELEGATED": "1"}):
                _, report, _ = self.run_cmd("last")
                self.run_cmd("log", *COUNTS)
        self.assertEqual(json.loads(report)["session_rounds"], 2)
        with self.in_session("sess"):
            _, report, _ = self.run_cmd("last")
        self.assertEqual(json.loads(report)["session_rounds"], 3)
        # Delegated from outside a session: no parent to count in, still a delegated run.
        with mock.patch.dict(os.environ, {"SENIOR_REVIEW_DELEGATED": "1"}):
            self.run_cmd("log", *COUNTS)
        # The run's own transcript stays findable, and delegated costs stay comparable.
        rows = [json.loads(line) for line in open(self.journal) if line.strip()]
        self.assertEqual([(row["delegated"], row["run_session"]) for row in rows],
                         [(False, "sess"), (True, "fresh1"), (True, "fresh2"), (True, None)])

    def test_round_cap_is_unknown_on_a_detached_head(self):
        # Detached reviews of unrelated MRs all land on branch HEAD.
        with self.in_session("sess"):
            for _ in range(5):
                _, out, _ = self.run_cmd("log", *COUNTS, "--branch", "HEAD")
            _, report, err = self.run_cmd("last", "--branch", "HEAD")
        self.assertNotIn("round cap", out + err)
        self.assertIsNone(json.loads(report)["session_rounds"])

    def test_loop_line_needs_its_outcome(self):
        # memory.md: in a loop the counts are known; left out, `outcome` could add them later.
        for verdict in ("approve", "request-changes"):
            with self.subTest(verdict=verdict):
                counts = list(COUNTS)
                counts[counts.index("--verdict") + 1] = verdict
                code, _, err = self.run_cmd("log", *counts, "--loop")
                self.assertEqual(code, 2)
                self.assertIn("--fixed", err)
                self.assertFalse(os.path.exists(self.journal))

    def test_outcome_cannot_add_unread_fixes_to_a_loop_close(self):
        self.run_cmd("log", *self.loop_counts("approve", 0))
        code, _, err = self.run_cmd("outcome", "--fixed", "1", "--rejected", "0")
        self.assertEqual(code, 2)
        self.assertIn("re-read", err)
        self.assertEqual(self.rows()[0]["fixed"], 0)

    def test_outcome_may_add_fixed_nits_to_a_nits_batch_close(self):
        self.run_cmd("log", *self.loop_counts("approve", 1), "--nits-batch")
        self.assertEqual(self.run_cmd("outcome", "--fixed", "2", "--rejected", "0")[0], 0)

    def test_nits_batch_only_closes_a_loop_on_fixed_nits(self):
        cases = {"no loop": [*COUNTS, "--fixed", "1", "--rejected", "0"],
                 "request-changes": self.loop_counts("request-changes", 1),
                 "nothing fixed": self.loop_counts("approve", 0)}
        for name, counts in cases.items():
            with self.subTest(name):
                code, _, err = self.run_cmd("log", *counts, "--nits-batch")
                self.assertEqual(code, 2)
                self.assertIn("--nits-batch", err)
                self.assertFalse(os.path.exists(self.journal))

    def armed(self):
        return os.path.exists(log_run.fanout_cap.single_opus_path("sess"))

    def test_third_loop_round_is_armed_for_one_opus_reviewer(self):
        with self.in_session("sess"):
            self.run_cmd("last")
            self.run_cmd("log", *self.loop_counts("request-changes", 1))
            self.assertFalse(self.armed())
            _, out, _ = self.run_cmd("log", *self.loop_counts("request-changes", 1))
            self.assertTrue(self.armed())
            self.assertIn("one opus reviewer", out)
            self.run_cmd("last")
            self.assertFalse(self.armed())

    def test_arming_counts_the_loop_lines_since_the_last_review_start(self):
        # A loop can end on request-changes (cap, tests-only close, user stop): the next
        # review's loop must not inherit its rounds.
        with self.in_session("sess"):
            self.run_cmd("last")
            for _ in range(2):
                self.run_cmd("log", *self.loop_counts("request-changes", 1))
            self.run_cmd("last")
            self.run_cmd("log", *self.loop_counts("request-changes", 1))
            self.assertFalse(self.armed())
            self.run_cmd("log", *self.loop_counts("request-changes", 1))
            self.assertTrue(self.armed())

    def test_a_review_outside_a_loop_never_arms(self):
        outside_the_loop = list(COUNTS)
        outside_the_loop[outside_the_loop.index("--verdict") + 1] = "request-changes"
        confirmation = list(outside_the_loop)
        confirmation[confirmation.index("--tier") + 1] = "confirmation"
        for session, counts in (("sess", outside_the_loop), ("conf", confirmation)):
            with self.subTest(session), self.in_session(session):
                self.run_cmd("last")
                for _ in range(2):
                    self.run_cmd("log", *self.loop_counts("request-changes", 1))
                _, out, _ = self.run_cmd("log", *counts)
                self.assertFalse(os.path.exists(log_run.fanout_cap.single_opus_path(session)))
                self.assertNotIn("next loop round", out)

    def test_a_closing_loop_round_does_not_arm(self):
        for verdict in ("approve", "approve-after-fixes"):
            with self.subTest(verdict), self.in_session("sess"):
                self.run_cmd("last")
                self.run_cmd("log", *self.loop_counts("request-changes", 1))
                _, out, _ = self.run_cmd("log", *self.loop_counts(verdict, 1), "--nits-batch")
                self.assertFalse(self.armed())
                self.assertNotIn("next loop round", out)

    def test_round_cap_keeps_the_hook_armed_for_a_granted_round(self):
        # The user may grant a 6th round: it still gets one Opus reviewer.
        with self.in_session("sess"):
            self.run_cmd("last")
            for _ in range(log_run.ROUND_CAP):
                _, out, _ = self.run_cmd("log", *self.loop_counts("request-changes", 1))
            self.assertIn("round cap", out)
            self.assertNotIn("next loop round", out)
            self.assertIn("if the user grants another round", out)
            self.assertTrue(self.armed())
            _, out, _ = self.run_cmd("log", *self.loop_counts("request-changes", 1))
            self.assertTrue(self.armed())
        self.assertIn("if the user grants another round", out)
        self.assertNotIn("next loop round", out)

    def test_a_line_outside_the_loop_is_not_a_loop_round(self):
        outside_the_loop = list(COUNTS)
        outside_the_loop[outside_the_loop.index("--verdict") + 1] = "request-changes"
        with self.in_session("sess"):
            self.run_cmd("last")
            self.run_cmd("log", *outside_the_loop)
            self.run_cmd("log", *self.loop_counts("request-changes", 1))
        self.assertFalse(self.armed())

    def test_outcome_patches_a_loop_line_written_before_the_rule(self):
        # Loop lines logged before 1.34.0 have no nits_batch key.
        os.makedirs(os.path.dirname(self.journal), exist_ok=True)
        self.write_rows([{"project": "shop", "branch": "feat", "round": 1, "loop": True,
                          "verdict": "approve", "confirmed": 2, "fixed": None,
                          "rejected": None, "deferred": None}])
        self.assertEqual(self.run_cmd("outcome", "--fixed", "2", "--rejected", "0")[0], 0)
        self.assertEqual(self.rows()[0]["fixed"], 2)

    def test_outcome_refusals_name_no_flag_outcome_lacks(self):
        self.run_cmd("log", *self.loop_counts("approve", 0))
        _, _, err = self.run_cmd("outcome", "--fixed", "1", "--rejected", "0")
        self.assertIn("already logged", err)
        self.assertNotIn("--nits-batch", err)
        os.remove(self.journal)
        self.run_cmd("log", *self.loop_counts("approve", 1), "--nits-batch")
        _, _, err = self.run_cmd("outcome", "--fixed", "0", "--rejected", "0")
        self.assertIn("already logged", err)
        self.assertNotIn("--loop", err)

    def test_round_cap_is_unknown_without_a_session(self):
        for _ in range(6):
            self.run_cmd("log", *COUNTS)
        _, report, err = self.run_cmd("last")
        self.assertIsNone(json.loads(report)["session_rounds"])
        self.assertNotIn("round cap", err)


if __name__ == "__main__":
    unittest.main()
