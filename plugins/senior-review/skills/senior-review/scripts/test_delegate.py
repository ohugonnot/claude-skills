import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import delegate


def finished(stdout, code=0, stderr=""):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr=stderr)


class DelegateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = os.path.join(self.tmp.name, "answer.json")
        self.report = os.path.join(self.tmp.name, "answer.report.md")
        environ = {key: value for key, value in os.environ.items()
                   if key not in (delegate.MARKER, delegate.PARENT)}
        environ["CLAUDE_CODE_SESSION_ID"] = "mother"
        patcher = mock.patch.dict(os.environ, environ, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, *argv, answer=None, code=0, report="# Revue\nfull report", stdout=None):
        reply = json.dumps(answer or {"result": "## Verdict\napprove", "session_id": "s1",
                                      "total_cost_usd": 1.2, "is_error": False})

        def session(*_, **__):
            if report:
                with open(self.report, "w", encoding="utf-8") as fh:
                    fh.write(report)
            return finished(stdout or reply, code)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(subprocess, "run", side_effect=session) as run, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = delegate.main([*argv, "--repo", self.tmp.name, "--out", self.out])
        return status, run, out.getvalue(), err.getvalue()

    def test_the_fresh_session_is_never_asked_to_post(self):
        for typed, passed in (("--pr 12 --comment", "--pr 12"), ("--comment --pr 12", "--pr 12"),
                              ("--pr 12 --comments-file x", "--pr 12 --comments-file x")):
            _, run, _, _ = self.call("run", "--args", typed)
            prompt = run.call_args.args[0][2].splitlines()[0]
            self.assertEqual(prompt.split(), ["/senior-review", *passed.split()])
            self.assertIn("Ne poste rien", run.call_args.args[0][2])
        _, run, _, _ = self.call("resume", "--session", "s1", "--message", "oui")
        self.assertIn("Ne poste rien", run.call_args.args[0][2])

    def test_run_starts_a_fresh_session_on_the_same_skill_in_auto_mode(self):
        brief = os.path.join(self.tmp.name, "brief.md")
        with open(brief, "w", encoding="utf-8") as fh:
            fh.write("Ticket #12: refuse empty carts.\n")
        status, run, out, _ = self.call("run", "--args", "--base origin/main", "--brief", brief)
        command = run.call_args.args[0]
        self.assertEqual(status, 0)
        self.assertEqual(command[:2], ["claude", "-p"])
        self.assertTrue(command[2].startswith("/senior-review --base origin/main"))
        self.assertIn("Ticket #12: refuse empty carts.", command[2])
        self.assertIn("« Questions »", command[2])
        self.assertIn("sort du tour précédent", command[2])
        self.assertIn(self.report, command[2])
        self.assertEqual(command[3:], ["--model", "opus", "--permission-mode", "auto",
                                       "--output-format", "json"])
        self.assertEqual(run.call_args.kwargs["cwd"], self.tmp.name)
        self.assertEqual(run.call_args.kwargs["env"][delegate.MARKER], "1")
        self.assertEqual(run.call_args.kwargs["env"][delegate.PARENT], "mother")
        self.assertIn("full report", out)
        self.assertIn(f"session s1, cost 1.2 USD, json {self.out}; resume: python3 "
                      f"{os.path.abspath(delegate.__file__)} resume --session s1 "
                      f"--repo {self.tmp.name} --message", out)
        with open(self.out, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["session_id"], "s1")

    def test_options_pass_as_values(self):
        # argparse takes a lone value that starts with "-" for an option of its own.
        status, run, _, _ = self.call("run", "--args", "--staged")
        self.assertEqual(status, 0)
        self.assertTrue(run.call_args.args[0][2].startswith("/senior-review --staged\n"))

    def test_the_report_file_wins_over_the_last_message(self):
        # The last message of a real run was a summary pointing at "my previous message".
        status, _, out, _ = self.call("run", report="# Revue\nfull report",
                                      answer={"result": "see above", "session_id": "s1"})
        self.assertEqual(status, 0)
        self.assertIn("full report", out)
        self.assertNotIn("see above", out)

    def test_no_report_file_is_not_a_report(self):
        # The last message alone may be a summary: never pass it off as the report.
        status, _, out, _ = self.call("run", report="", answer={"result": "see above",
                                                                "session_id": "s1"})
        self.assertEqual(status, 4)
        self.assertIn("[no report file", out)

    def test_a_report_written_before_a_failure_is_kept(self):
        for stdout, answer in (("API Error, no JSON", None),
                               (None, {"session_id": "s1", "is_error": True})):
            with self.subTest(stdout=stdout):
                status, _, out, _ = self.call("run", stdout=stdout, answer=answer)
                self.assertEqual(status, 2)
                self.assertIn("[partial", out)
                self.assertIn("full report", out)

    def test_a_warning_around_the_json_answer_is_skipped(self):
        answer = {"result": "r", "session_id": "s1", "is_error": False}
        for stdout in ("warning: before\n" + json.dumps(answer) + "\n",
                       json.dumps(answer) + "\nwarning: after\n",
                       json.dumps(answer, indent=2)):
            with self.subTest(stdout=stdout):
                self.assertEqual(self.call("run", stdout=stdout)[0], 0)

    def test_resume_answers_the_same_session(self):
        status, run, _, _ = self.call("resume", "--session", "s1", "--message", "-1")
        self.assertEqual(status, 0)
        command = run.call_args.args[0]
        self.assertTrue(command[2].startswith("-1\n"))
        self.assertIn(self.report, command[2])
        self.assertEqual(command[3:], ["--resume", "s1", "--permission-mode", "auto",
                                       "--output-format", "json"])

    def test_a_delegated_review_never_delegates_again(self):
        with mock.patch.dict(os.environ, {delegate.MARKER: "1"}):
            status, run, _, err = self.call("run")
        self.assertEqual(status, 3)
        run.assert_not_called()
        self.assertIn("run the review in this session", err)

    def test_a_session_that_did_not_answer_json_fails_loudly(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(subprocess, "run", return_value=finished("", 1, "API Error")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = delegate.main(["run", "--repo", self.tmp.name, "--out", self.out])
        self.assertEqual(status, 2)
        self.assertIn("API Error", err.getvalue())
        self.assertFalse(os.path.exists(self.out))

    def test_an_error_answer_is_not_a_report(self):
        status, _, _, err = self.call("run", answer={"session_id": "s1", "is_error": True,
                                                     "subtype": "error_max_turns"})
        self.assertEqual(status, 2)
        self.assertIn("error_max_turns", err)

    def test_every_failure_exits_2(self):
        for answer in ([], "text"):
            with self.subTest(answer=answer):
                self.assertEqual(self.call("run", answer=answer or ["x"])[0], 2)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError("claude")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(delegate.main(["run", "--repo", self.tmp.name]), 2)
        self.assertIn("claude", err.getvalue())
        missing = os.path.join(self.tmp.name, "nope.md")
        self.assertEqual(self.call("run", "--brief", missing)[0], 2)


if __name__ == "__main__":
    unittest.main()
