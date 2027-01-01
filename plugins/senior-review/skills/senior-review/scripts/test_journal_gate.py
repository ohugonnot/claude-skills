import fcntl
import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import journal_gate

WRAPPER = journal_gate.__file__.replace(".py", ".sh")
PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(journal_gate.__file__), "../../.."))


class RegisteredHooksTest(unittest.TestCase):
    """A PreToolUse hook that exits 2 blocks the call, and `sh` exits 2 on a missing script."""

    def run_hooks(self, root):
        with open(os.path.join(PLUGIN_ROOT, "hooks/hooks.json")) as fh:
            entries = json.load(fh)["hooks"]["PreToolUse"]
        commands = [hook["command"] for entry in entries for hook in entry["hooks"]]
        self.assertEqual(len(commands), 2)
        event = json.dumps({"session_id": "nobody", "tool_name": "Write",
                            "tool_input": {"content": "<!-- senior-review:12:abc -->"}})
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "CLAUDE_PLUGIN_ROOT": root, "HOME": tmp, "TMPDIR": tmp, "SENIOR_REVIEW_DELEGATED": ""}
            return [subprocess.run(command, shell=True, input=event, capture_output=True, text=True, env=env)
                    for command in commands]

    def test_a_missing_script_blocks_nothing(self):
        self.assertEqual([done.returncode for done in self.run_hooks("/nowhere")], [0, 0])

    def test_an_install_path_with_a_space_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "John Doe")
            os.symlink(PLUGIN_ROOT, root)
            done = self.run_hooks(root)
            self.assertEqual([d.returncode for d in done], [0, 0])
            self.assertIn('"deny"', "".join(d.stdout for d in done))


class JournalGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.journal = os.path.join(self.tmp.name, "runs.jsonl")
        for patcher in (mock.patch.dict(os.environ, {"SENIOR_REVIEW_DELEGATED": ""}),
                        mock.patch.object(tempfile, "tempdir", self.tmp.name),
                        mock.patch.object(journal_gate, "JOURNAL", self.journal)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def log_review(self, session="s1", run_session=None):
        with open(self.journal, "a") as fh:
            fh.write(json.dumps({"session": session, "run_session": run_session or session}) + "\n")

    def refused(self, text, session="s1", tool="Bash"):
        field = "content" if tool == "Write" else "command"
        event = {"session_id": session, "tool_name": tool, "tool_input": {field: text}}
        out = io.StringIO()
        self.assertEqual(journal_gate.main(stdin=io.StringIO(json.dumps(event)), stdout=out), 0)
        if not out.getvalue():
            return False
        answer = json.loads(out.getvalue())["hookSpecificOutput"]
        self.assertEqual(answer["permissionDecision"], "deny")
        self.assertIn("log_run.py log", answer["permissionDecisionReason"])
        return True

    def test_an_opinion_waits_for_its_journal_line(self):
        opinion = 'gh pr comment 12 --body "<!-- senior-review:12:abc123 -->\nOK"'
        self.assertTrue(self.refused(opinion))
        self.log_review()
        self.assertFalse(self.refused(opinion))

    def test_every_way_of_writing_an_opinion_counts(self):
        for text in ("cat > a.md <<'E'\n<!-- senior-review:12:abc -->\nOK\nE\nbash post.sh 12 a.md",
                     '{ echo "<!-- senior-review:12:$SHA:$P -->"; cat a; } > b.md',
                     "python3 - <<'E'\nopen('c.md','w').write(f'''<!-- senior-review:{n}:{h} -->\nOK''')\nE",
                     "python3 -c 'open(1).write(\"<!-- senior-review:12:abc -->\")'",
                     "python3 -c 'p.write_text(\"<!-- senior-review:12:abc -->\")'",
                     "python3 -c 'print(\"<!-- senior-review:12:abc -->\")'"):
            self.assertTrue(self.refused(text), text)
        self.assertTrue(self.refused("<!-- senior-review:12:abc -->\nOK", tool="Write"))

    def test_reading_opinions_passes(self):
        for text in ("""gh api x/comments --jq '.[]|select(.body|test("<!-- senior-review:12:abc"))'""",
                     """gh api x/comments -q '.[]|select(.body|startswith("<!-- senior-review:12:abc"))'""",
                     r"""bash -c "gh api x -q '.[]|select(.body|test(\"<!-- senior-review:12:abc\"))'" """,
                     """gh pr view 1 --jq '.body|contains("<!-- senior-review:12:abc")'""",
                     """gh pr view 1 --jq '.body|capture("<!-- senior-review:12:abc")'""",
                     "grep -n '<!-- senior-review:12:abc' a.md", "sed -n '/<!-- senior-review:12:abc/p' a.md",
                     "python3 -c 're.search(r\"<!-- senior-review:12:abc\", s)'",
                     "sed 's/^<!-- senior-review:12:abc -->//' a.md", "grep -c 'senior-review:' a.md",
                     "/senior-review --pr 12"):
            self.assertFalse(self.refused(text), text)

    def test_one_line_covers_one_opinion_and_its_corrections(self):
        self.log_review()
        self.assertFalse(self.refused("<!-- senior-review:12:abc:p1 -->\nOK", tool="Write"))
        self.assertFalse(self.refused("<!-- senior-review:12:abc:p2 -->\nOK, typo fixed", tool="Write"))
        self.assertTrue(self.refused("<!-- senior-review:12:def -->\nnew head", tool="Write"))
        self.assertTrue(self.refused("<!-- senior-review:13:abc -->\nother PR", tool="Write"))

    def test_the_same_head_written_another_way_is_the_same_opinion(self):
        self.log_review()
        for head in ("abc1234", "$SHA", "abc1234def5678", "abc1"):
            self.assertFalse(self.refused(f"<!-- senior-review:12:{head} -->", tool="Write"), head)
        self.assertTrue(self.refused("<!-- senior-review:12:fed4321 -->", tool="Write"))

    def test_two_opinions_at_once_take_turns(self):
        event = json.dumps({"session_id": "s1", "tool_name": "Write",
                            "tool_input": {"content": "<!-- senior-review:12:abc -->"}})
        with open(journal_gate.covered_path("s1") + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            call = subprocess.Popen(["sh", WRAPPER], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True,
                                    env={**os.environ, "TMPDIR": self.tmp.name, "HOME": self.tmp.name})
            call.stdin.write(event)
            call.stdin.close()
            with self.assertRaises(subprocess.TimeoutExpired):
                call.wait(timeout=1.5)
        self.assertEqual(call.wait(timeout=30), 0)

    def test_a_refused_opinion_does_not_use_up_a_line(self):
        two = "<!-- senior-review:12:a -->\nx\n<!-- senior-review:13:b -->\ny"
        self.log_review()
        self.assertTrue(self.refused(two))
        self.assertFalse(self.refused("<!-- senior-review:14:c -->"))

    def test_a_pr_number_held_in_a_variable_is_not_a_second_opinion(self):
        for first, then in (("$PR:$SHA", "12:abc1234"), ("12:abc1234", "$PR:$SHA"), ("$PR:$SHA", "${PR}:$SHA")):
            with self.subTest(first=first, then=then):
                session = first + then
                self.log_review(session)
                self.assertFalse(self.refused(f"<!-- senior-review:{first} -->", session))
                self.assertFalse(self.refused(f"<!-- senior-review:{then} -->", session))
        # Once the number is known, the variable no longer covers every other PR.
        self.assertTrue(self.refused("<!-- senior-review:13:abc1234 -->", "$PR:$SHA12:abc1234"))

    def test_a_head_held_in_a_variable_does_not_cover_later_heads(self):
        self.log_review()
        self.assertFalse(self.refused("<!-- senior-review:12:$SHA -->"))
        self.assertFalse(self.refused("<!-- senior-review:12:abc1234 -->"))
        self.assertTrue(self.refused("<!-- senior-review:12:def5678 -->"))

    def test_a_written_file_is_an_opinion_only_when_it_starts_with_the_marker(self):
        self.assertFalse(self.refused("# Doc\n<!-- senior-review:12:abc -->", tool="Write"))
        self.assertTrue(self.refused("\n<!-- senior-review:12:abc -->\n# Revue", tool="Write"))

    def test_the_refusal_never_pushes_to_invent_a_line(self):
        reason = journal_gate.deny(1, 0)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("n'écris aucune ligne", reason)

    def test_a_delegated_review_counts_for_the_session_that_asked_for_it(self):
        self.log_review(session="s1", run_session="fresh")
        self.assertFalse(self.refused("<!-- senior-review:12:abc -->", tool="Write"))

    def test_a_delegated_session_posts_nothing_and_is_left_alone(self):
        with mock.patch.dict(os.environ, {"SENIOR_REVIEW_DELEGATED": "1"}):
            self.assertFalse(self.refused("<!-- senior-review:12:abc -->", tool="Write"))

    def test_lines_of_other_sessions_do_not_count(self):
        self.log_review(session="s2")
        self.assertTrue(self.refused("<!-- senior-review:12:abc -->", tool="Write"))

    def test_a_broken_event_or_journal_never_blocks_the_tool(self):
        with mock.patch("sys.stdout", new=io.StringIO()) as out:
            self.assertEqual(journal_gate.main(stdin=io.StringIO("senior-review: not json")), 0)
            self.assertEqual(out.getvalue(), "")
        with open(self.journal, "w") as fh:
            fh.write('not json\n[1]\n{"session": "s1"}\n')
        self.assertFalse(self.refused("<!-- senior-review:12:abc -->", tool="Write"))

    def test_as_the_registered_command(self):
        def answer(command):
            event = {"session_id": "nobody", "tool_name": "Bash", "tool_input": {"command": command}}
            done = subprocess.run(["sh", WRAPPER], input=json.dumps(event), capture_output=True, text=True,
                                  env={**os.environ, "HOME": self.tmp.name, "TMPDIR": self.tmp.name})
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout
        self.assertIn('"deny"', answer("printf '%s\\n' '<!-- senior-review:12:abc -->'"))
        self.assertEqual(answer("git status"), "")


if __name__ == "__main__":
    unittest.main()
