import contextlib
import datetime
import io
import json
import os
import re
import tempfile
import unittest
from unittest import mock

import after_merge


def days_ago(days):
    return (datetime.datetime.now(datetime.timezone.utc).date()
            - datetime.timedelta(days=days)).isoformat()


def merge_request(iid, branch, merged_days_ago, title="feat: cart"):
    return {"iid": iid, "source_branch": branch, "title": title,
            "merged_at": days_ago(merged_days_ago) + "T10:00:00Z",
            "author": {"username": "author", "name": "The Author"},
            "web_url": f"https://gitlab.example/mr/{iid}"}


def note(note_id, username, created_days_ago=20, system=False, body="This breaks on zero"):
    return {"notes": [{"id": note_id, "author": {"username": username}, "system": system,
                       "created_at": days_ago(created_days_ago) + "T10:00:00Z", "body": body}]}


def commit(sha, author="The Author", parents=1):
    return {"id": sha * 4, "short_id": sha, "author_name": author, "title": f"commit {sha}",
            "parent_ids": ["p"] * parents, "web_url": f"https://gitlab.example/c/{sha}"}


def diff(path, text, **extra):
    return {"old_path": path, "new_path": path, "diff": text, **extra}


class AfterMergeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.journal = os.path.join(tmp.name, "runs.jsonl")
        self.answers = os.path.join(tmp.name, "answers.jsonl")
        patcher = mock.patch.object(after_merge.log_run, "project_name", return_value="shop")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.merged = [merge_request(1, "feat", 15)]
        self.discussions, self.commits, self.diffs = {}, {}, {}
        self.review("feat")

    def review(self, branch, reviewed_days_ago=20, head="aaaaaaaa", project="shop"):
        with open(self.journal, "a") as fh:
            fh.write(json.dumps({"date": days_ago(reviewed_days_ago), "project": project,
                                 "branch": branch, "head": head, "skill_version": "1.0.0"}) + "\n")

    def fetch(self, path):
        if path == "user":
            return {"username": "me", "name": "Me"}
        if "page=1" not in path.split("&"):
            return []
        per_mr = re.search(r"merge_requests/(\d+)/(\w+)", path)
        if per_mr:
            return getattr(self, per_mr[2]).get(int(per_mr[1]), [])
        return self.merged

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = after_merge.main(["--journal", self.journal, "--answers", self.answers, *argv],
                                    fetch=self.fetch)
        return code, out.getvalue()

    def collect(self, *argv):
        code, out = self.run_cli("collect", *argv)
        self.assertEqual(code, 0, out)
        return out

    def test_fix_that_removes_a_line_the_mr_added(self):
        self.merged.append(merge_request(2, "fix-cart", 10, "fix: total on empty cart"))
        self.diffs = {1: [diff("cart.py", "@@\n+total = sum(prices) / count\n")],
                      2: [diff("cart.py", "@@\n-total = sum(prices) / count\n+total = 0\n")]}
        self.assertIn("fix:1:2", self.collect())

    def test_fix_on_the_same_file_but_other_lines_is_silent(self):
        self.merged.append(merge_request(2, "fix-cart", 10, "fix: label"))
        self.diffs = {1: [diff("cart.py", "+total = sum(prices) / count\n+}\n")],
                      2: [diff("cart.py", "-label = 'an older line'\n-}\n")]}
        self.assertIn("0 with a signal", self.collect())

    def test_fix_is_charged_to_the_last_mr_that_added_the_line(self):
        self.merged += [merge_request(2, "feat-2", 12), merge_request(3, "fix-cart", 10, "fix: x")]
        self.review("feat-2")
        added = [diff("cart.py", "+total = sum(prices) / count\n")]
        self.diffs = {1: added, 2: added, 3: [diff("cart.py", "-total = sum(prices) / count\n")]}
        self.assertEqual(re.findall(r"fix:\d+:\d+", self.collect()), ["fix:2:3"])

    def test_fix_merged_before_or_not_called_a_fix_is_silent(self):
        self.merged += [merge_request(2, "old", 16, "fix: earlier"),
                        merge_request(3, "rename", 10, "refactor: prefix names")]
        undo = [diff("cart.py", "-total = sum(prices) / count\n")]
        self.diffs = {1: [diff("cart.py", "+total = sum(prices) / count\n")], 2: undo, 3: undo}
        self.assertIn("0 with a signal", self.collect())

    def test_only_notes_from_another_human_after_the_first_review(self):
        self.discussions = {1: [note(10, "colleague"), note(11, "author"), note(12, "me"),
                                note(13, "project_1_bot_x"), note(14, "colleague", system=True),
                                note(15, "colleague", created_days_ago=25), note(16, "abbot"),
                                note(17, "colleague", body="<!-- tool:mr-1 --> report")]}
        out = self.collect()
        self.assertEqual(re.findall(r"note:1:(\d+)", out), ["10", "16"])

    def test_commits_by_others_after_the_reviewed_head(self):
        self.commits = {1: [commit("cccccccc", "Colleague"), commit("dddddddd"),
                            commit("eeeeeeee", "Colleague", parents=2), commit("aaaaaaaa"),
                            commit("bbbbbbbb", "Colleague")]}
        self.commits[1].insert(0, commit("ffffffff", "Me"))
        out = self.collect()
        self.assertEqual(re.findall(r"commit:1:(\w+)", out), ["cccccccc"])
        self.assertIn("0 rebased", out)

    def test_rebased_head_is_unknown_not_a_signal(self):
        self.commits = {1: [commit("cccccccc", "Colleague")]}
        out = self.collect()
        self.assertIn("0 with a signal", out)
        self.assertIn("1 rebased", out)

    def test_recent_unmatched_and_shared_branches_are_counted_apart(self):
        self.merged.append(merge_request(2, "fresh", 2))
        for branch in ("fresh", "never-merged", "main"):
            self.review(branch)
        self.review("elsewhere", project="other")
        out = self.collect()
        self.assertIn("shop: 1 reviewed MRs", out)
        self.assertIn("1 branches without a merged MR, 1 merged less", out)

    def test_branch_and_worktree_name_of_one_mr_count_once(self):
        self.review("pr-1", reviewed_days_ago=18)
        out = self.collect()
        self.assertIn("shop: 1 reviewed MRs", out)
        self.assertIn("0 branches without a merged MR", out)

    def test_truncated_diff_is_reported(self):
        self.diffs = {1: [diff("big.py", "", too_large=True)]}
        self.assertIn("1 with a diff GitLab truncates", self.collect())

    def test_judged_signal_leaves_the_list_and_stores_no_text(self):
        self.discussions = {1: [note(10, "colleague")]}
        self.assertIn("1 to judge", self.collect())
        code, _ = self.run_cli("judge", "note:1:10", "missed")
        self.assertEqual(code, 0)
        out = self.collect()
        self.assertIn("0 to judge; 1 missed", out)
        self.assertNotIn("note:1:10", out)
        self.assertIn("note:1:10 [missed]", self.collect("--all"))
        with open(self.answers) as fh:
            self.assertNotIn("breaks on zero", fh.read())

    def test_judge_refuses_an_unknown_id(self):
        self.assertEqual(self.run_cli("judge", "10", "noise")[0], 1)
        self.assertFalse(os.path.exists(self.answers))

    def test_gitlab_failure_is_an_error_not_an_empty_report(self):
        self.fetch = mock.Mock(side_effect=after_merge.GitLabError("401"))
        code, out = self.run_cli("collect")
        self.assertEqual(code, 2)
        self.assertIn("401", out)


if __name__ == "__main__":
    unittest.main()
