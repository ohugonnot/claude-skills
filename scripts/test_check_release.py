import sys
import tempfile
import textwrap
import unittest
from unittest import mock
from pathlib import Path

import check_release


class CheckEvalsTest(unittest.TestCase):
    def failures_for(self, graders, case_dir="evals/trigger/case-a"):
        return self.failures_of_text("name: case-a\ngraders:\n" + textwrap.indent(graders, "  "),
                                     case_dir)

    def failures_of_text(self, text, case_dir="evals/trigger/case-a"):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root / "plugins/demo" / case_dir / "case.yaml"
            case.parent.mkdir(parents=True)
            if isinstance(text, bytes):
                case.write_bytes(text)
            else:
                case.write_text(text)
            return check_release.check_evals(root)

    def test_max_zero_without_min_can_never_pass(self):
        failures = self.failures_for("- type: tool_used\n  name: fired\n  max: 0\n")
        self.assertEqual(len(failures), 1)
        self.assertIn("'fired' expects 1..0", failures[0])

    def test_max_zero_with_min_zero_passes(self):
        self.assertEqual(self.failures_for("- type: tool_used\n  min: 0\n  max: 0\n"), [])

    def test_min_only_and_other_graders_are_left_alone(self):
        graders = "- type: tool_used\n  min: 1\n- type: llm\n  max: 0\n"
        self.assertEqual(self.failures_for(graders), [])

    def test_a_case_one_level_under_evals_is_checked(self):
        failures = self.failures_for("- type: tool_used\n  max: 0\n", case_dir="evals/case-b")
        self.assertEqual(len(failures), 1)

    def test_a_broken_case_is_a_failure_not_a_crash(self):
        cases = (("", "no list of graders"),
                 ("- a list\n", "no list of graders"),
                 ("name: x\n", "no list of graders"),
                 ("graders: x\n", "no list of graders"),
                 ("graders: [\n", "not valid YAML"),
                 (b"graders: \xff\n", "unreadable"),
                 ("graders:\n  - just a string\n", "grader that is not a mapping"),
                 ("graders:\n  - type: tool_used\n    max: '0'\n", "not a whole number"),
                 ("graders:\n  - type: tool_used\n    min: x\n    max: 0\n", "not a whole number"),
                 ("graders:\n  - type: tool_used\n    max: true\n", "not a whole number"),
                 ("graders:\n  - type: tool_used\n    min: true\n    max: 5\n", "not a whole number"),
                 ("when: 2001-13-45\ngraders: []\n", "not valid YAML"),
                 ("when: !!timestamp tomorrow\ngraders: []\n", "not valid YAML"),
                 ("ok: !!bool maybe\ngraders: []\n", "not valid YAML"),
                 ("graders: " + "[" * 3000 + "]" * 3000 + "\n", "not valid YAML"))
        for text, reason in cases:
            with self.subTest(text=text):
                failures = self.failures_of_text(text)
                self.assertEqual(len(failures), 1, failures)
                self.assertIn(reason, failures[0])

    def test_without_pyyaml_the_check_says_so(self):
        with mock.patch.dict(sys.modules, {"yaml": None}):
            with self.assertRaisesRegex(check_release.UsageError, "PyYAML"):
                check_release.check_evals(Path("/nonexistent"))


class CheckBenchTest(unittest.TestCase):
    def failures_for(self, changelog):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "plugins/senior-review/skills/senior-review/CHANGELOG.md"
            path.parent.mkdir(parents=True)
            path.write_text("# CHANGELOG\n\n" + changelog)
            return check_release.check_bench(root)

    def test_minor_release_must_say_what_the_bench_gave(self):
        failures = self.failures_for("- **2.1.0** (2026-12-03) : new rule.\n\n- **2.0.1** : fix, banc 3/3.\n")
        self.assertEqual(len(failures), 1)
        self.assertIn("2.1.0", failures[0])

    def test_minor_release_with_a_bench_figure_or_a_reason_passes(self):
        self.assertEqual(self.failures_for("- **2.1.0** : new rule. Banc quick : 19/21.\n"), [])
        self.assertEqual(self.failures_for("- **2.1.0** : new rule. Banc non rejoué : texte seul.\n"), [])

    def test_patch_release_needs_no_bench(self):
        self.assertEqual(self.failures_for("- **2.1.1** : typo.\n\n- **2.1.0** : rule. Banc quick : 3/3.\n"), [])

    def test_a_patch_does_not_hide_a_minor_without_bench(self):
        failures = self.failures_for("- **2.1.1** : typo.\n\n- **2.1.0** : new rule.\n")
        self.assertEqual(len(failures), 1)
        self.assertIn("2.1.0", failures[0])

    def test_naming_the_bench_without_a_figure_fails(self):
        self.assertEqual(len(self.failures_for("- **2.1.0** : rule, banc lancé.\n")), 1)
        self.assertEqual(self.failures_for("- **2.1.0** : rule. Banc : 18 sur 21.\n"), [])


if __name__ == "__main__":
    unittest.main()
