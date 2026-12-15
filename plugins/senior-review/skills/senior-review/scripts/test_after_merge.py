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
        self.merge_bases = {}
        self.review("feat")

    def review(self, branch, reviewed_days_ago=20, head="aaaaaaaa", project="shop"):
        with open(self.journal, "a") as fh:
            fh.write(json.dumps({"date": days_ago(reviewed_days_ago), "project": project,
                                 "branch": branch, "head": head, "skill_version": "1.0.0"}) + "\n")

    def fetch(self, path):
        if path == "user":
            return {"username": "me", "name": "Me"}
        if "merge_base" in path:
            head = re.search(r"refs\[\]=(\w+)", path)[1]
            if head not in self.merge_bases:
                raise after_merge.UnknownCommit(head)
            return {"id": self.merge_bases[head]}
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
        self.assertIn("0 whose reviewed head", out)

    def test_rebased_head_is_unknown_not_a_signal(self):
        self.commits = {1: [commit("cccccccc", "Colleague")]}
        out = self.collect()
        self.assertIn("0 with a signal", out)
        self.assertIn("1 whose reviewed head", out)

    def test_review_before_the_first_commit_sees_every_commit(self):
        self.commits = {1: [commit("cccccccc", "Colleague"), commit("dddddddd")]}
        self.merge_bases = {"aaaaaaaa": "aaaaaaaa" * 4}
        out = self.collect()
        self.assertEqual(re.findall(r"commit:1:(\w+)", out), ["cccccccc"])
        self.assertIn("0 whose reviewed head", out)

    def test_head_on_another_line_of_history_stays_unknown(self):
        self.commits = {1: [commit("cccccccc", "Colleague")]}
        self.merge_bases = {"aaaaaaaa": "99999999" * 4}
        self.assertIn("1 whose reviewed head", self.collect())

    def test_root_commit_has_no_parent_to_compare(self):
        self.commits = {1: [commit("cccccccc", "Colleague", parents=0)]}
        self.assertIn("1 whose reviewed head", self.collect())

    def test_missing_head_is_unknown(self):
        self.journal += ".no-head"
        self.review("feat", head=None)
        self.commits = {1: [commit("cccccccc", "Colleague")]}
        out = self.collect()
        self.assertIn("0 with a signal", out)
        self.assertIn("1 whose reviewed head", out)

    def test_recent_unmatched_and_shared_branches_are_counted_apart(self):
        self.merged.append(merge_request(2, "fresh", 2))
        for branch in ("fresh", "never-merged", "main", "HEAD"):
            self.review(branch)
        self.review("elsewhere", project="other")
        out = self.collect()
        self.assertIn("shop: 1 reviewed MRs", out)
        self.assertIn("1 branches without a merged MR, 1 merged less", out)
        self.assertIn("2 reviews on a shared branch", out)

    def test_branch_and_worktree_name_of_one_mr_count_once(self):
        self.review("pr-1", reviewed_days_ago=18, head="bbbbbbbb")
        self.commits = {1: [commit("cccccccc", "Colleague"), commit("bbbbbbbb", "Colleague"),
                            commit("aaaaaaaa")]}
        out = self.collect()
        self.assertIn(f"reviewed {days_ago(20)} to {days_ago(18)}", out)
        self.assertEqual(re.findall(r"commit:1:(\w+)", out), ["cccccccc"])
        self.assertIn("shop: 1 reviewed MRs", out)
        self.assertIn("0 branches without a merged MR", out)

    def test_worktree_name_reviewed_first_keeps_the_later_head(self):
        os.remove(self.journal)
        self.review("pr-1", reviewed_days_ago=16, head="bbbbbbbb")
        self.review("feat", reviewed_days_ago=20)
        self.commits = {1: [commit("cccccccc", "Colleague"), commit("bbbbbbbb", "Colleague"),
                            commit("aaaaaaaa")]}
        out = self.collect()
        self.assertIn(f"reviewed {days_ago(20)} to {days_ago(16)}", out)
        self.assertEqual(re.findall(r"commit:1:(\w+)", out), ["cccccccc"])

    def test_truncated_diff_is_reported(self):
        self.merged.append(merge_request(2, "fix-cart", 10, "fix: total"))
        for flag in ("too_large", "collapsed"):
            self.diffs = {1: [diff("big.py", "", **{flag: True}), diff("small.py", "")],
                          2: [diff("big.py", "", **{flag: True}), diff("small.py", "")]}
            self.assertIn("1 reviewed and 1 fix MRs with a diff GitLab truncates", self.collect())

    def test_generated_file_is_neither_compared_nor_truncated(self):
        self.merged.append(merge_request(2, "fix-cart", 10, "fix: regenerate"))
        self.diffs = {1: [diff("gen.py", "+total = sum(prices) / count\n", generated_file=True,
                               too_large=True)],
                      2: [diff("gen.py", "-total = sum(prices) / count\n")]}
        out = self.collect()
        self.assertIn("0 with a signal", out)
        self.assertIn("0 reviewed and 0 fix MRs", out)

    def test_reindented_line_is_not_undone(self):
        self.merged.append(merge_request(2, "fix-cart", 10, "fix: zero"))
        self.diffs = {1: [diff("cart.py", "+total = sum(prices) / count\n")],
                      2: [diff("cart.py", "-total = sum(prices) / count\n+if count:\n"
                                          "+    total = sum(prices) / count\n")]}
        self.assertIn("0 with a signal", self.collect())

    def test_line_the_reviewed_mr_only_reindented_is_not_its_own(self):
        self.merged.append(merge_request(2, "fix-cart", 10, "fix: zero"))
        self.diffs = {1: [diff("cart.py", "-total = sum(prices) / count\n"
                                          "+    total = sum(prices) / count\n")],
                      2: [diff("cart.py", "-    total = sum(prices) / count\n")]}
        self.assertIn("0 with a signal", self.collect())

    def test_line_moved_to_another_file_is_not_undone(self):
        self.merged.append(merge_request(2, "fix-cart", 10, "fix: zero"))
        self.diffs = {1: [diff("cart.py", "+total = sum(prices) / count\n")],
                      2: [diff("cart.py", "-total = sum(prices) / count\n"),
                          diff("util.py", "+total = sum(prices) / count\n")]}
        self.assertIn("0 with a signal", self.collect())

    def test_row_without_a_head_keeps_the_known_one(self):
        self.review("feat", reviewed_days_ago=18, head=None)
        self.commits = {1: [commit("cccccccc", "Colleague"), commit("aaaaaaaa")]}
        self.assertIn("commit:1:cccccccc", self.collect())

    def test_reused_branch_takes_the_mr_merged_right_after_the_review(self):
        self.merged = [merge_request(3, "feat", 9), merge_request(1, "feat", 15),
                       merge_request(2, "feat", 19)]
        self.review("feat", reviewed_days_ago=17)
        self.discussions = {n: [note(n, "colleague")] for n in (1, 2, 3)}
        self.assertEqual(re.findall(r"note:(\d+)", self.collect()), ["1"])

    def test_reused_branch_counts_a_merge_on_the_review_day(self):
        self.merged = [merge_request(2, "feat", 12), merge_request(1, "feat", 20)]
        self.discussions = {n: [note(n, "colleague", created_days_ago=19)] for n in (1, 2)}
        self.assertEqual(re.findall(r"note:(\d+)", self.collect()), ["1"])

    def test_mr_reviewed_again_after_its_merge_is_still_found(self):
        self.review("feat", reviewed_days_ago=10)
        self.merged = [merge_request(2, "feat", 12), merge_request(1, "feat", 15)]
        self.discussions = {n: [note(n, "colleague")] for n in (1, 2)}
        self.assertEqual(re.findall(r"note:(\d+)", self.collect()), ["2"])

    def test_boilerplate_line_proves_nothing(self):
        self.merged.append(merge_request(2, "fix-cart", 10, "fix: zero"))
        self.diffs = {1: [diff("cart.go", "+if err != nil {\n+return nil, err\n")],
                      2: [diff("cart.go", "-if err != nil {\n-return nil, err\n")]}
        self.assertIn("0 with a signal", self.collect())

    def test_every_page_is_read(self):
        pages = {1: [note(n, "colleague") for n in range(1000, 1100)], 2: [note(2000, "colleague")]}
        plain = self.fetch

        def paged(path):
            found = re.search(r"discussions.*&page=(\d+)", path)
            return pages[int(found[1])] if found else plain(path)
        self.fetch = paged
        self.assertIn("101 to judge", self.collect())

    def test_mr_merged_before_the_review_is_not_the_reviewed_one(self):
        self.merged = [merge_request(1, "feat", 30)]
        self.assertIn("1 branches without a merged MR", self.collect())

    def test_report_gives_both_review_dates_and_the_note_date(self):
        self.review("feat", reviewed_days_ago=16)
        self.discussions = {1: [note(10, "colleague", created_days_ago=18)]}
        out = self.collect()
        self.assertIn(f"reviewed {days_ago(20)} to {days_ago(16)}", out)
        self.assertIn(f"note:1:10  {days_ago(18)} This breaks", out)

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

    def test_judge_keeps_earlier_answers_and_the_last_one_wins(self):
        self.discussions = {1: [note(10, "colleague"), note(11, "colleague")]}
        for signal, answer in (("note:1:10", "missed"), ("note:1:11", "noise"),
                               ("note:1:10", "scope")):
            self.run_cli("judge", signal, answer)
        self.assertIn("0 to judge; 0 missed, 1 scope, 1 noise", self.collect())

    def test_answers_of_another_project_do_not_count(self):
        self.discussions = {1: [note(10, "colleague")]}
        with mock.patch.object(after_merge.log_run, "project_name", return_value="other"):
            self.run_cli("judge", "note:1:10", "noise")
        self.assertIn("1 to judge", self.collect())

    def test_judge_refuses_an_unknown_id(self):
        self.assertEqual(self.run_cli("judge", "10", "noise")[0], 1)
        self.assertFalse(os.path.exists(self.answers))

    def test_gitlab_failure_is_an_error_not_an_empty_report(self):
        self.fetch = mock.Mock(side_effect=after_merge.GitLabError("401"))
        code, out = self.run_cli("collect")
        self.assertEqual(code, 2)
        self.assertIn("401", out)


class GlabFetcherTest(unittest.TestCase):
    def call(self, code, stdout="", stderr=""):
        done = mock.Mock(returncode=code, stdout=stdout, stderr=stderr)
        with mock.patch.object(after_merge.subprocess, "run", return_value=done) as run:
            try:
                return after_merge.glab_fetcher(".")("user"), run
            except after_merge.GitLabError as error:
                return error, run

    def test_only_ever_sends_get(self):
        found, run = self.call(0, '{"username": "me"}')
        self.assertEqual(found, {"username": "me"})
        self.assertEqual(run.call_args[0][0], ["glab", "api", "--method", "GET", "user"])

    def test_exit_code_is_an_error_even_with_json_on_stdout(self):
        error, _ = self.call(1, '{"message": "401 Unauthorized"}', "glab: 401")
        self.assertIs(type(error), after_merge.GitLabError)

    def test_success_without_json_is_an_error(self):
        error, _ = self.call(0, "")
        self.assertIsInstance(error, after_merge.GitLabError)

    def test_an_object_where_a_list_is_due_is_an_error(self):
        with self.assertRaises(after_merge.GitLabError):
            after_merge.fetch_pages(lambda path: {"message": "odd"}, "x")

    def test_unknown_commit_is_told_apart(self):
        error, _ = self.call(1, "", "glab: Could not find ref: deadbeef12 (HTTP 400)")
        self.assertIsInstance(error, after_merge.UnknownCommit)


if __name__ == "__main__":
    unittest.main()
