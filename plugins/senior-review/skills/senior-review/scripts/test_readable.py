"""Tests of readable.py. Every example is invented."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import readable

NESTED_ONE_LINE = """<?php
class Folders {
    public function revokeAll(array $folders): array
    {
        return array_map(
            fn (Folder $folder): array => $this->keep($folder, fn (): array => $this->label($this->flow->revoke($folder))),
            $folders
        );
    }
}
"""
NESTED_TWO_LINES = """<?php
class Folders {
    public function revokeAll(array $folders): array
    {
        return array_map(
            fn (Folder $folder): array => $this->keep(
                $folder,
                fn (): array => $this->label($this->flow->revoke($folder))
            ),
            $folders
        );
    }
}
"""
REDESIGNED = """<?php
class Folders {
    public function revokeAll(array $folders): array
    {
        return $this->onEachPermittedFolder($folders, 'revoke', $this->flow->revoke(...));
    }
}
"""
DEEP_GO = """package shop

func Total(orders []Order) int {
	total := 0
	for _, order := range orders {
		if order.Paid {
			for _, line := range order.Lines {
				if line.Taxed {
					total += line.Price
				}
			}
		}
	}
	return total
}
"""
GO_IDIOMS = """package shop

func (s *Store) Load(ctx context.Context, ids []string) ([]Order, error) {
	orders := make([]Order, 0, len(ids))
	if s.open {
		for i, id := range ids {
			if id != "" {
				order, err := s.find(ctx, id)
				if err != nil {
					return nil, fmt.Errorf("order %d: %w", i, err)
				}
				orders = append(orders, order)
			}
		}
	}
	if s.cache != nil {
		s.cache.Put(orders)
	}
	s.seen += len(orders)
	return orders, nil
}
"""


def long_python(lines):
    body = "".join(f"    step_{number} = {number}\n" for number in range(lines))
    return f"def build():\n{body}    return step_0\n"


def branchy_python(branches):
    body = "".join(f"    if value == {number} and ready or forced:\n        return {number}\n"
                   for number in range(branches))
    return f"def pick(value, ready, forced):\n{body}    return None\n"


class RepoCase(unittest.TestCase):
    def setUp(self):
        # Neither the git settings of the machine nor a GIT_DIR left by a hook may reach these repositories.
        clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        clean.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        environment = mock.patch.dict(os.environ, clean, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        self.state = os.path.join(self.tmp.name, "state", "readable.json")
        os.mkdir(self.repo)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "dev@example.org")
        self.git("config", "user.name", "dev")
        self.commit({"README.md": "start\n"})

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def write(self, files):
        for name, content in files.items():
            path = os.path.join(self.repo, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as target:
                target.write(content)

    def commit(self, files):
        self.write(files)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")

    def run_script(self, *args):
        printed, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(errors):
            code = readable.main(["--state", self.state, *args, "--repo", self.repo])
        return code, printed.getvalue() + errors.getvalue()

    def check(self, *args):
        code, printed = self.run_script("check", "--json", *args)
        return code, json.loads(printed)

    def rules(self, group="blocking", *args):
        return sorted(finding["rule"] for finding in self.check(*args)[1][group])


class NestedFunctionTest(RepoCase):
    def test_one_line_function_in_a_function_blocks(self):
        self.write({"src/Folders.php": NESTED_ONE_LINE})
        code, report = self.check()
        self.assertEqual(code, 1)
        self.assertIn("nested-lambda", [finding["rule"] for finding in report["blocking"]])

    def test_splitting_the_line_changes_nothing(self):
        self.write({"src/Folders.php": NESTED_TWO_LINES})
        self.assertEqual(self.rules(), ["nested-lambda"])

    def test_the_redesigned_call_passes(self):
        self.write({"src/Folders.php": REDESIGNED})
        code, report = self.check()
        self.assertEqual((code, report["blocking"], report["signals"]), (0, [], []))

    def test_inner_function_that_only_compares_is_left_alone(self):
        self.write({"list.js": "const open = groups.filter((group) => group.items.some((item) => item.done === false))\n"})
        self.assertEqual(self.rules(), [])

    def test_inner_function_that_calls_blocks_in_js_and_python(self):
        self.write({"list.js": "run(tasks.map((task) => retry(task, (attempt) => send(task, attempt))))\n",
                    "list.py": "ordered = sorted(rows, key=lambda row: rank(row, lambda cell: weigh(cell)))\n"})
        self.assertEqual(self.rules(), ["nested-lambda", "nested-lambda"])

    def test_currying_and_named_functions_are_not_nested(self):
        self.write({"flow.js": "const logger = (store) => (next) => (action) => next(action)\n"
                               "const total = (lines) => lines.reduce((sum, line) => add(sum, line), 0)\n"})
        self.assertEqual(self.rules(), [])

    def test_js_without_semicolons_ends_a_function_with_its_line(self):
        source = "const shorten = (name) => name.trim()\nstart(ids.map((id) => load(id)))\n"
        scan = readable.Scanner("js").run(readable.tokens(readable.mask(source, "js"), "js"))
        self.assertEqual([(unit.name, unit.end) for unit in scan.units], [("shorten", 1)])
        self.assertEqual(scan.nested_lambdas, [])


class FunctionRulesTest(RepoCase):
    def test_four_levels_block_and_say_the_function(self):
        self.write({"shop/total.go": DEEP_GO})
        _, report = self.check()
        self.assertEqual([(finding["rule"], finding["unit"]) for finding in report["blocking"]],
                         [("deep-nesting", "Total")])

    def test_go_idioms_stay_silent(self):
        # Receiver and loop names, `if err != nil` as a guard and not a level, ctx not a parameter.
        self.write({"shop/store.go": GO_IDIOMS})
        _, report = self.check()
        self.assertEqual((report["blocking"], report["signals"]), ([], []))

    def test_complexity_blocks_over_the_limit_only(self):
        self.write({"pick.py": branchy_python(6)})
        self.assertEqual(self.rules(), [])
        self.write({"pick.py": branchy_python(8)})
        self.assertEqual(self.rules(), ["complexity"])

    def test_long_function_and_parameters_are_signals(self):
        self.write({"build.py": long_python(70),
                    "send.py": "def send(host, port, user, secret, retries):\n    return host\n"})
        code, report = self.check()
        self.assertEqual(code, 0)
        self.assertEqual(sorted(finding["rule"] for finding in report["signals"]), ["long-function", "many-params"])

    def test_constructor_and_self_are_not_counted(self):
        self.write({"mail.py": "class Mail:\n    def __init__(self, host, port, user, secret, retries):\n"
                               "        self.host = host\n    def send(self, to, subject, body, copy):\n"
                               "        return to\n"})
        self.assertEqual(self.rules("signals"), [])

    def test_short_name_read_far_is_a_signal_but_not_a_loop_counter(self):
        lines = "".join(f"    total += {number}\n" for number in range(8))
        self.write({"sum.py": f"def add(values):\n    q = len(values)\n    i = 0\n    total = 0\n{lines}"
                              "    return total + q + i\n"})
        _, report = self.check()
        self.assertEqual([finding["rule"] for finding in report["signals"]], ["short-name"])
        self.assertIn(": q.", report["signals"][0]["advice"])

    def test_vue_reads_the_script_only(self):
        template = "<template>\n  <p>" + "word " * 60 + "</p>\n</template>\n"
        script = "<script>\nexport default {\n  methods: {\n    pick(a, b, c, d, e) {\n      return a\n    }\n  }\n}\n</script>\n"
        self.write({"Card.vue": template + script})
        _, report = self.check()
        self.assertEqual([(finding["rule"], finding["line"]) for finding in report["signals"]],
                         [("many-params", 7)])


class LineRulesTest(RepoCase):
    def test_long_line_blocks_but_not_for_its_text_nor_a_signature(self):
        message = "x" * 150
        call = "result = compute_the_total(first_operand_of_the_sum, second_operand_of_the_sum) + " * 2 + "1\n"
        self.write({"text.py": f'label = "{message}"\n',
                    "sign.py": "def send(" + ", ".join(f"parameter_{n}=None" for n in range(12)) + "):\n    pass\n",
                    "long.py": call})
        _, report = self.check()
        self.assertEqual([(finding["rule"], finding["path"]) for finding in report["blocking"]],
                         [("long-line", "long.py")])

    def test_chained_ternary_blocks_single_one_does_not(self):
        self.write({"one.js": "const label = count > 1 ? plural : singular;\n"})
        self.assertEqual(self.rules(), [])
        self.write({"two.js": "const label = count > 1 ? plural : count < 0 ? negative : singular;\n"})
        self.assertEqual(self.rules(), ["nested-ternary"])

    def test_two_separate_ternaries_on_a_line_are_not_chained(self):
        self.write({"range.js": "const from = a ? b : 0; const to = c ? d : 9;\nsend(ok ? 200 : 404, { kind: big ? 'L' : 'S' });\n"})
        self.assertEqual(self.rules(), [])

    def test_confusing_patterns_are_signals(self):
        self.write({"scan.js": "function scan(text) {\n  let at = 0;\n  const first = text[at++];\n"
                               "  for (let n = 0; n < 3; n++) { at++; }\n  ready && start();\n  return first;\n}\n"})
        code, report = self.check()
        self.assertEqual(code, 0)
        self.assertEqual([(finding["rule"], finding["line"]) for finding in report["signals"]],
                         [("hidden-increment", 3), ("logic-as-flow", 5)])

    def test_dense_line_is_a_signal_a_plain_list_is_not(self):
        names = ", ".join(f"name_{n}" for n in range(16))
        self.write({"list.js": f"const {{ {names} }} = props;\n",
                    "dense.js": "const sum = a.b + c.d + e.f + g.h + i.j + k.l + m.n;\n"})
        _, report = self.check()
        self.assertEqual([(finding["rule"], finding["path"]) for finding in report["signals"]],
                         [("many-names", "dense.js")])


class OnlyWhatTheChangeAddsTest(RepoCase):
    def test_old_code_never_blocks(self):
        self.commit({"shop/total.go": DEEP_GO, "src/Folders.php": NESTED_ONE_LINE})
        self.write({"shop/total.go": DEEP_GO.replace("total := 0", "total := 0 // start"),
                    "src/Folders.php": NESTED_ONE_LINE + "// touched\n"})
        code, report = self.check()
        self.assertEqual((code, report["blocking"], report["signals"]), (0, [], []))

    def test_one_more_line_in_a_long_function_is_not_flagged_a_big_growth_is(self):
        self.commit({"build.py": long_python(70)})
        self.write({"build.py": long_python(71)})
        self.assertEqual(self.rules("signals"), [])
        self.write({"build.py": long_python(95)})
        self.assertEqual(self.rules("signals"), ["long-function"])

    def test_function_moved_to_another_file_is_not_new(self):
        self.commit({"shop/total.go": DEEP_GO + "\nfunc Other() {}\n"})
        self.write({"shop/total.go": "package shop\n\nfunc Other() {}\n", "shop/sum.go": DEEP_GO})
        self.assertEqual(self.rules(), [])

    def test_deeper_than_before_blocks(self):
        self.commit({"shop/total.go": DEEP_GO})
        deeper = DEEP_GO.replace("total += line.Price", "if line.Price > 0 {\n\t\t\t\t\t\ttotal += line.Price\n\t\t\t\t\t}")
        self.write({"shop/total.go": deeper})
        self.assertEqual(self.rules(), ["deep-nesting"])

    def test_committed_range_and_staged_targets(self):
        self.git("checkout", "-q", "-b", "feature")
        self.commit({"src/Folders.php": NESTED_ONE_LINE})
        self.assertEqual(self.rules(), [])
        self.assertIn("nested-lambda", self.rules("blocking", "--base", "main"))
        self.assertIn("nested-lambda", self.rules("blocking", "--base", "main", "--head", "feature"))
        self.write({"shop/total.go": DEEP_GO})
        self.assertEqual(self.rules("blocking", "--base", "main", "--head", "feature").count("deep-nesting"), 0)
        self.assertEqual(self.rules("blocking", "--base", "main").count("deep-nesting"), 1)
        self.git("add", "shop/total.go")
        self.assertEqual(self.rules("blocking", "--staged"), ["deep-nesting"])

    def test_generated_vendored_and_minified_files_are_skipped(self):
        self.write({"vendor/lib/total.go": DEEP_GO, "api/total.pb.go": DEEP_GO,
                    "gen/total.go": "// Code generated by tool. DO NOT EDIT.\n" + DEEP_GO,
                    "web/app.js": "var a=1;" * 800 + "\n", "notes.txt": DEEP_GO})
        self.assertIn("lisible: rien à mesurer", self.check()[1]["status"])
        self.assertIn("IGNORE  4 fichier(s)", self.run_script("check")[1])


class TestFilesTest(RepoCase):
    def test_test_files_are_counted_apart_and_never_block(self):
        self.write({"shop/total_test.go": DEEP_GO, "tests/FoldersTest.php": NESTED_ONE_LINE,
                    "web/list.spec.ts": "run(tasks.map((task) => retry(task, (attempt) => send(task, attempt))))\n"})
        code, report = self.check()
        self.assertEqual((code, report["blocking"], report["signals"]), (0, [], []))
        self.assertEqual(sorted({finding["rule"] for finding in report["tests"]}),
                         ["deep-nesting", "long-line", "nested-lambda"])
        self.assertIn("dans les tests (jamais bloquants)", report["status"])

    def test_test_findings_are_hidden_unless_asked_and_need_no_waiver(self):
        self.write({"shop/total_test.go": DEEP_GO})
        _, hidden = self.run_script("check")
        _, shown = self.run_script("check", "--tests")
        self.assertNotIn("total_test.go", hidden)
        self.assertIn("TEST ", shown)
        ident = self.check()[1]["tests"][0]["id"]
        code, refusal = self.run_script("waive", ident, "--reason", "a table test reads fine as it is")
        self.assertEqual(code, 2)
        self.assertIn("only what blocks is waived", refusal)


class WaiverTest(RepoCase):
    def setUp(self):
        super().setUp()
        self.write({"shop/total.go": DEEP_GO})
        self.ident = self.check()[1]["blocking"][0]["id"]

    def waive(self, reason="the four levels mirror the four levels of the data"):
        return self.run_script("waive", self.ident, "--reason", reason)

    def test_waived_finding_no_longer_blocks_and_stays_in_the_report(self):
        code, printed = self.waive()
        self.assertEqual(code, 0)
        self.assertIn(f"DEROGE  {self.ident} shop/total.go:3 [deep-nesting] raison : the four levels", printed)
        code, report = self.check()
        self.assertEqual((code, report["blocking"]), (0, []))
        self.assertEqual(report["waived"][0]["reason"], "the four levels mirror the four levels of the data")
        self.assertIn("1 dérogation(s)", report["status"])

    def test_same_change_gives_the_same_result(self):
        self.write({"a.js": CALLBACK_JS, "b.js": CALLBACK_JS * 3})
        command = [sys.executable, "-B", readable.__file__, "--state", self.state, "check", "--repo", self.repo]
        printed = {subprocess.run(command, env={**os.environ, "PYTHONHASHSEED": seed}, capture_output=True).stdout
                   for seed in ("1", "2", "3")}
        self.assertEqual(len(printed), 1)

    def test_waivers_are_shared_between_worktrees_and_keep_other_repositories(self):
        os.makedirs(os.path.dirname(self.state))
        with open(self.state, "w", encoding="utf-8") as target:
            json.dump({"/another/repo": {"waivers": {"0": {"reason": "kept"}}}}, target)
        self.waive()
        with open(self.state, encoding="utf-8") as stored:
            self.assertIn("/another/repo", json.load(stored))
        second = os.path.join(self.tmp.name, "second")
        self.git("worktree", "add", "-q", "-b", "second", second)
        os.mkdir(os.path.join(second, "shop"))
        with open(os.path.join(second, "shop", "total.go"), "w", encoding="utf-8") as target:
            target.write(DEEP_GO)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(readable.main(["--state", self.state, "check", "--repo", second]), 0)

    def test_waiver_falls_when_the_flagged_code_changes(self):
        self.waive()
        self.write({"shop/total.go": DEEP_GO.replace("total += line.Price", "total += line.Price * 2")})
        code, printed = self.run_script("check")
        self.assertEqual(code, 1)
        self.assertIn(f"PERIMEE {self.ident}", printed)
        self.assertIn("BLOQUE ", printed)
        # Said again until the new code is fixed or waived, and never on a read of another target.
        self.assertEqual([waiver["id"] for waiver in self.check()[1]["expired"]], [self.ident])

    def test_waiver_survives_a_change_elsewhere_in_the_file(self):
        self.waive()
        self.write({"shop/total.go": DEEP_GO + "\nfunc Other() {}\n"})
        self.assertEqual(self.check()[0], 0)

    def test_reason_is_required_and_real(self):
        for reason in ("", "   ", "ok", "trust me"):
            code, refusal = self.waive(reason)
            self.assertEqual(code, 2, reason)
            self.assertIn("real reason", refusal)
        self.assertEqual(self.check()[0], 1)

    def test_unknown_id_is_refused(self):
        code, refusal = self.run_script("waive", "00000000", "--reason", "this id matches nothing here")
        self.assertEqual(code, 2)
        self.assertIn("no BLOCK finding with id 00000000", refusal)

    def test_many_waivers_are_called_out(self):
        self.write({"shop/a.go": DEEP_GO.replace("Total", "TotalA"), "shop/b.go": DEEP_GO.replace("Total", "TotalB")})
        for finding in self.check()[1]["blocking"]:
            self.run_script("waive", finding["id"], "--reason", "the shape of the data imposes it")
        _, printed = self.run_script("check")
        self.assertIn("ATTENTION 3 dérogations", printed)

    def test_waivers_of_another_repository_do_not_apply(self):
        self.waive()
        other = os.path.join(self.tmp.name, "other")
        os.mkdir(other)
        for command in (["init", "-q", "-b", "main"],
                        ["-c", "user.email=dev@example.org", "-c", "user.name=dev", "commit", "-q",
                         "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *command], cwd=other, check=True)
        os.mkdir(os.path.join(other, "shop"))
        with open(os.path.join(other, "shop", "total.go"), "w", encoding="utf-8") as target:
            target.write(DEEP_GO)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(readable.main(["--state", self.state, "check", "--repo", other]), 1)


CALLBACK_JS = "keepAll(folders, (folder) => keep(folder, () => label(revoke(folder))));\n"
CALLBACK_PHP = "<?php\n$kept = array_map(fn ($folder) => keep($folder, fn () => label(revoke($folder))), $folders);\n"


def nested_go(levels, signature="func Walk(rows []Row)", first="for _, row := range rows {"):
    opened = [first] + [f"if row.Level > {level} {{" for level in range(1, levels)]
    return "package shop\n\n" + signature + " {\n" + "\n".join(opened) + "\nuse(row)\n" + "}\n" * levels + "}\n"


def nested_js(levels, signature="function walk(rows)"):
    opened = ["for (const row of rows) {"] + [f"if (row.level > {level}) {{" for level in range(1, levels)]
    return signature + " {\n" + "\n".join(opened) + "\nuse(row);\n" + "}\n" * levels + "}\n"


class CallbackShapesTest(RepoCase):
    """What a human reads as a function in a function, and what only looks like it."""

    def assert_rules(self, expected, **files):
        for name, content in files.items():
            with self.subTest(name):
                self.write({name.replace("__", "."): content})
                self.assertEqual(self.rules(), expected)
                os.remove(os.path.join(self.repo, name.replace("__", ".")))

    def test_a_body_made_of_one_return_is_one_expression(self):
        self.assert_rules(
            ["nested-lambda"],
            a__php="<?php\n$kept = array_map(function ($folder) {\n    return keep($folder, fn () => revoke($folder));\n}, $folders);\n",
            b__js="keepAll(folders, function (folder) {\n  return keep(folder, () => revoke(folder));\n});\n",
            c__js="keepAll(folders, (folder) => {\n  return keep(folder, () => revoke(folder));\n});\n",
            d__go="package a\n\nfunc revokeAll(ids []int) error {\n\treturn onEach(ids, func(id int) error {\n"
                  "\t\treturn guard(id, func() error { return flow.Revoke(id) })\n\t})\n}\n")

    def test_everyday_callbacks_pass(self):
        self.assert_rules(
            [],
            list__jsx="export const List = ({ items, onRemove }) => (\n  <ul>\n    {items.map((item) => (\n"
                      "      <li key={item.id} onClick={() => onRemove(item.id)}>{item.name}</li>\n    ))}\n  </ul>\n);\n",
            computed__js="const shown = computed(() => items.filter((item) => matches(item)));\n",
            wait__js="await new Promise((done) => setTimeout(() => done(), 200));\n",
            step__js="const steps = names.map((name) => ({ name, run: () => start(name) }));\n")

    def test_a_returned_wrapper_is_not_a_level(self):
        self.write({"web/limit.go": "package web\n\nfunc Limit(max int) func(http.Handler) http.Handler {\n"
                                    "\treturn func(next http.Handler) http.Handler {\n"
                                    "\t\treturn http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {\n"
                                    "\t\t\tfor _, rule := range rules {\n\t\t\t\tif rule.Blocks(r) {\n"
                                    "\t\t\t\t\tdeny(w)\n\t\t\t\t\treturn\n\t\t\t\t}\n\t\t\t}\n"
                                    "\t\t\tnext.ServeHTTP(w, r)\n\t\t})\n\t}\n}\n"})
        self.assertEqual(self.rules(), [])


class ReadingEachLanguageTest(RepoCase):
    def test_php_heredoc_is_text(self):
        columns = ", ".join(f"orders.column_{n}" for n in range(12))
        self.write({"query.php": f"<?php\n$sql = <<<SQL\n    SELECT {columns}\n    SQL;\n",
                    "after.php": "<?php\n$text = <<<'TXT'\nit's here\nTXT;\n" + CALLBACK_PHP[6:]})
        self.assertEqual([(finding["rule"], finding["path"]) for finding in self.check()[1]["blocking"]],
                         [("nested-lambda", "after.php")])

    def test_html_around_php_is_not_code(self):
        self.write({"page.php": "<p>L'article " + "word " * 40 + "</p>\n" + CALLBACK_PHP.rstrip() + " ?>\n<p>L'autre</p>\n"})
        self.assertEqual([(finding["rule"], finding["line"]) for finding in self.check()[1]["blocking"]],
                         [("nested-lambda", 3)])

    def test_a_brace_in_a_type_does_not_hide_the_body(self):
        self.write({"a.go": nested_go(4, "func (s *Store) Value(rows []Row) interface{}"),
                    "b.go": nested_go(4, first='for _, row := range []string{"a", "b"} {'),
                    "c.ts": nested_js(4, "function split(rows: Row[]): { done: Row[]; todo: Row[] }"),
                    "d.ts": nested_js(4, "function split(rows: Row[]): Promise<{ done: Row[] }>")})
        self.assertEqual([(finding["rule"], finding["path"]) for finding in self.check()[1]["blocking"]],
                         [("deep-nesting", name) for name in ("a.go", "b.go", "c.ts", "d.ts")])

    def test_regex_after_return_and_non_ascii_names(self):
        self.write({"quote.js": "function hasQuote(text) { return /[`]/.test(text); }\n" + CALLBACK_JS
                                + "const end = '`';\n",
                    "angle.py": "π = 3\nré = (\n    π\n)\n"})
        self.assertEqual(self.rules(), ["nested-lambda"])

    def test_signature_of_an_assigned_function_is_not_a_long_line(self):
        params = ", ".join(f"first_parameter_{n}" for n in range(7))
        self.write({"walk.php": "<?php\n$walk = function (" + params.replace("first", "$first") + ") use ($seen): bool {\n};\n",
                    "walk.ts": f"export const walk = async ({params}): Promise<void> => {{\n}};\n"})
        self.assertEqual(self.rules(), [])

    def test_a_row_of_data_is_not_a_long_line(self):
        row = ", ".join(f"field{n}: 'value'" for n in range(14))
        self.write({"table.js": f"const rows = [\n  {{ {row}, ratio: -1.5 }},\n];\n"})
        self.assertEqual(self.rules(), [])

    def test_a_wide_line_of_names_or_types_is_not_a_long_line(self):
        names = ", ".join(f"$argument_number_{n}" for n in range(5))
        types = " | ".join(f"RefusedFor{n}ReasonException" for n in range(5))
        self.write({"a.php": f"<?php\n$result = $this->service->importEverything({names}, redo: $again);\n"
                             f"$this->em->run(function () use ({names}): void {{\n}});\n"
                             f"try {{\n    start();\n}} catch ({types} $refused) {{\n}}\n"})
        self.assertEqual(self.rules(), [])
        nested = ", ".join(f"trim($argument_number_{n})" for n in range(5))
        self.write({"a.php": f"<?php\n$result = $this->service->importEverything({nested});\n"
                             f"$result = $this->service->importEverything({names}, {names});\n"})
        self.assertEqual(self.rules(), ["long-line"] * 2)

    def test_ternaries_are_counted_by_expression_not_by_line(self):
        self.write({"tree.js": "const label = order.cancelled\n  ? order.refunded\n    ? 'refunded'\n    : 'cancelled'\n  : 'open';\n"})
        self.assertEqual(self.rules(), ["nested-ternary"])
        self.write({"tree.js": "const label = order.cancelled\n  ? 'cancelled'\n  : order.paid\n    ? 'paid'\n    : 'open';\n"})
        self.assertEqual(self.rules(), [])

    def test_a_big_literal_stays_fast(self):
        self.write({"map.php": "<?php\nreturn [\n" + "    'key' => 'value',\n" * 20000 + "];\n",
                    "map.js": "export default {\n" + "  key: (one) => one,\n" * 20000 + "};\n"})
        started = time.monotonic()
        self.check()
        self.assertLess(time.monotonic() - started, 5)


class WhatWasReadTest(RepoCase):
    """An `ok` on a file nobody read is the worst answer."""

    def test_from_a_folder_the_whole_change_is_read(self):
        self.commit({"sub/old.js": "start();\n"})
        self.write({"sub/old.js": CALLBACK_JS, "other/new.js": CALLBACK_JS})
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            readable.main(["--state", self.state, "check", "--repo", os.path.join(self.repo, "sub")])
        self.assertIn("2 bloquant(s)", printed.getvalue())

    def test_paths_with_accents_and_spaces(self):
        self.commit({"été.js": "start();\n"})
        self.write({"été.js": CALLBACK_JS, "à b.js": CALLBACK_JS})
        self.assertEqual(self.rules(), ["nested-lambda"] * 2)
        self.git("add", "-A")
        self.assertEqual(self.rules("blocking", "--staged"), ["nested-lambda"] * 2)

    def test_the_status_says_when_nothing_was_read(self):
        self.assertIn("lisible: rien à mesurer (aucun changement", self.check()[1]["status"])
        self.write({"notes.md": "hello\n"})
        self.assertIn("lisible: rien à mesurer (aucun fichier de code", self.check()[1]["status"])
        self.write({"Total.java": "class Total {}\n"})
        status = self.check()[1]["status"]
        self.assertIn("lisible: non mesuré", status)
        self.assertIn("Total.java", self.run_script("check")[1])

    def test_a_word_in_a_comment_or_a_long_text_does_not_skip_the_file(self):
        self.write({"id.js": "// returns the auto-generated id\nconst autoGenerated = 1;\n" + CALLBACK_JS,
                    "sql.js": f"const sql = '{'x' * 1200}';\n" + "start();\n" * 20 + CALLBACK_JS})
        self.assertEqual(self.rules(), ["nested-lambda"] * 2)

    def test_first_commit_to_come_is_read(self):
        fresh = os.path.join(self.tmp.name, "fresh")
        os.mkdir(fresh)
        subprocess.run(["git", "init", "-q", fresh], check=True)
        with open(os.path.join(fresh, "a.js"), "w", encoding="utf-8") as target:
            target.write(CALLBACK_JS)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(readable.main(["--state", self.state, "check", "--repo", fresh]), 1)


class BeforeAndAfterTest(RepoCase):
    def test_moved_without_git_and_out_of_a_deleted_file(self):
        self.commit({"shop/total.go": DEEP_GO, "web/a.js": CALLBACK_JS})
        os.remove(os.path.join(self.repo, "shop/total.go"))
        os.remove(os.path.join(self.repo, "web/a.js"))
        self.write({"shop/sum.go": DEEP_GO, "web/b.js": CALLBACK_JS})
        self.assertEqual(self.rules(), [])

    def test_renamed_function_is_not_new(self):
        self.commit({"shop/total.go": DEEP_GO})
        self.write({"shop/total.go": DEEP_GO.replace("func Total", "func Sum")})
        self.assertEqual(self.rules(), [])

    def test_a_copy_is_new(self):
        self.commit({"a.js": CALLBACK_JS, "shop/total.go": DEEP_GO})
        self.write({"a.js": CALLBACK_JS * 2, "shop/copy.go": DEEP_GO, "shop/total.go": DEEP_GO + "\nfunc Other() {}\n"})
        self.assertEqual(self.rules(), ["deep-nesting", "nested-lambda"])

    def test_same_method_name_in_another_class_is_new(self):
        body = nested_js(4, "  handle(rows)")
        self.commit({"jobs.js": f"class First {{\n{body}}}\n"})
        self.write({"jobs.js": f"class First {{\n{body}}}\nclass Second {{\n{body}}}\n"})
        _, report = self.check()
        self.assertEqual([finding["unit"] for finding in report["blocking"]], ["Second.handle"])

    def test_an_old_nested_function_laid_out_another_way_blocks(self):
        self.commit({"src/Folders.php": NESTED_ONE_LINE})
        self.write({"src/Folders.php": NESTED_TWO_LINES})
        self.assertEqual(self.rules(), ["nested-lambda"])

    def test_an_old_long_line_made_shorter_does_not_block(self):
        line = "result = compute_the_total(first_operand, second_operand) + " * 3 + "{}\n"
        self.commit({"sum.py": line.format("the_last_operand_of_all")})
        self.write({"sum.py": line.format("last")})
        self.assertEqual(self.rules(), [])
        self.write({"sum.py": line.format("other(" + "a_new_operand + " * 6 + "1)")})
        self.assertEqual(self.rules(), ["long-line"])


class WaiverLifeTest(RepoCase):
    reason = "the four levels mirror the four levels of the data"

    def test_survives_a_commit_then_a_check_on_another_target(self):
        self.git("checkout", "-q", "-b", "feature")
        self.write({"shop/total.go": DEEP_GO})
        self.run_script("waive", self.check()[1]["blocking"][0]["id"], "--reason", self.reason)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "total")
        self.write({"shop/total.go": DEEP_GO + "\nfunc Other() {}\n"})
        self.assertNotIn("PERIMEE", self.run_script("check")[1])
        self.assertEqual(self.check("--base", "main")[0], 0)

    def test_covers_one_place_only(self):
        self.write({"a.js": CALLBACK_JS})
        self.run_script("waive", self.check()[1]["blocking"][0]["id"], "--reason", self.reason)
        self.write({"a.js": CALLBACK_JS * 2})
        _, report = self.check()
        self.assertEqual((len(report["waived"]), len(report["blocking"])), (1, 1))

    def test_the_printed_command_works_as_is(self):
        self.git("checkout", "-q", "-b", "feature")
        self.commit({"shop/total.go": DEEP_GO})
        code, printed = self.run_script("check", "--base", "main")
        self.assertIn("waive <id> --base main", printed)
        ident = self.check("--base", "main")[1]["blocking"][0]["id"]
        self.assertEqual(self.run_script("waive", ident, "--base", "main", "--reason", self.reason)[0], 0)
        self.assertIn("same target", self.run_script("waive", ident, "--reason", self.reason)[1])

    def test_a_broken_state_file_is_said(self):
        self.write({"a.js": CALLBACK_JS})
        os.makedirs(os.path.dirname(self.state))
        with open(self.state, "w", encoding="utf-8") as target:
            target.write("{broken")
        code, printed = self.run_script("check")
        self.assertEqual(code, 2)
        self.assertIn("ERROR", printed)


class TargetTest(RepoCase):
    """Each target reads its own text: the index, a commit, or the files on disk."""

    def test_staged_reads_the_index_and_the_default_reads_the_files(self):
        self.write({"a.js": CALLBACK_JS})
        self.git("add", "-A")
        self.write({"a.js": "start();\n", "b.js": CALLBACK_JS * 2})
        self.assertEqual(self.rules("blocking", "--staged"), ["nested-lambda"])
        self.assertEqual({finding["path"] for finding in self.check()[1]["blocking"]}, {"b.js"})

    def test_head_reads_the_commit_and_base_starts_at_the_fork(self):
        self.git("checkout", "-q", "-b", "feature")
        self.commit({"a.js": CALLBACK_JS})
        self.git("checkout", "-q", "main")
        self.commit({"old.js": CALLBACK_JS})
        self.git("rm", "-q", "old.js")
        self.git("commit", "-q", "-m", "gone")
        self.git("checkout", "-q", "feature")
        self.write({"a.js": "start();\n", "new.js": CALLBACK_JS})
        _, report = self.check("--base", "main", "--head", "feature")
        self.assertEqual([finding["path"] for finding in report["blocking"]], ["a.js"])
        self.assertEqual(report["read"], ["a.js"])

    def test_ignored_files_are_not_read(self):
        self.write({".gitignore": "local/\n", "local/a.js": CALLBACK_JS})
        self.assertEqual(self.rules(), [])

    def test_git_rename_is_not_new_code(self):
        self.commit({"shop/total.go": DEEP_GO, "web/a.js": CALLBACK_JS})
        self.git("mv", "shop/total.go", "shop/sum.go")
        self.git("mv", "web/a.js", "web/b.js")
        self.assertEqual(self.rules(), [])
        self.assertEqual(self.rules("blocking", "--staged"), [])


NESTED_PHP = "<?php\nfunction walk($rows) {\n" + "foreach ($rows as $row) {\n" + "if ($row) {\n" * 3 \
    + "// } not a brace\n$text = '}';\nkeep($row);\n" + "}\n" * 5
NESTED_PY = "def walk(rows):\n    for row in rows:\n        if row:\n            if row.a:\n" \
    "                # a comment: it opens nothing\n                if row.b:\n                    keep(row)\n"


class EveryLanguageTest(RepoCase):
    def test_four_levels_block_in_each_language(self):
        js = nested_js(4).replace("use(row);", "// } not a brace\nconst text = '}' + `}${row}`;")
        files = {f"walk{extension}": js for extension in (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")}
        go = nested_go(4).replace("use(row)", "// } not a brace\ntext := `}`")
        vue = "<template><p>{{ a }}</p></template>\n<script setup>\n" + js + "</script>\n"
        files.update({"walk.go": go, "walk.php": NESTED_PHP, "walk.py": NESTED_PY, "walk.vue": vue})
        self.write(files)
        _, report = self.check()
        self.assertEqual({finding["path"]: finding["rule"] for finding in report["blocking"]},
                         {name: "deep-nesting" for name in files})

    def test_three_levels_pass_in_each_language(self):
        self.write({"walk.js": nested_js(3), "walk.ts": nested_js(3), "walk.go": nested_go(3),
                    "walk.php": NESTED_PHP.replace("if ($row) {\n" * 3, "if ($row) {\n" * 2).replace("}\n" * 5, "}\n" * 4),
                    "walk.py": NESTED_PY.replace("                if row.b:\n                    keep(row)", "                keep(row)")})
        self.assertEqual(self.rules(), [])

    def test_complexity_blocks_in_each_language(self):
        braces = "".join(f"if (a && b || c) {{ use({n}); }} else {{ use(0); }}\n" for n in range(7))
        self.write({"pick.js": "function pick(a, b, c) {\n" + braces + "}\n",
                    "pick.ts": "function pick(a, b, c) {\n" + braces + "}\n",
                    "pick.php": "<?php\nfunction pick($a, $b, $c) {\n" + braces + "}\n",
                    "pick.go": "package a\n\nfunc pick(a, b, c bool) {\n" + braces.replace("if (a && b || c)", "if a && b || c") + "}\n"})
        self.assertEqual(self.rules(), ["complexity"] * 4)
        flat = "function pick(a) {\n" + "if (a) { use(1); }\n" * 7 + "}\n"
        self.write({"pick.js": flat, "pick.ts": flat, "pick.php": "<?php\n" + flat, "pick.go": "package a\n"})
        self.assertEqual(self.rules(), [])

    def test_go_parameters_without_context_and_receiver(self):
        self.write({"a.go": "package a\n\nfunc (s *Store) Save(ctx context.Context, a, b, c, d int) {}\n"
                            "\nfunc (s *Store) Send(ctx context.Context, a, b, c, d, e int) {}\n",
                    "a.php": "<?php\nclass Mail {\n    public function __construct($a, $b, $c, $d, $e, $f) {}\n}\n"})
        self.assertEqual([finding["unit"] for finding in self.check()[1]["signals"]], ["Store.Send"])


class OldFunctionTest(RepoCase):
    def test_an_old_complex_function_may_grow_a_little_only(self):
        self.commit({"pick.py": branchy_python(12)})
        self.write({"pick.py": branchy_python(13)})
        self.assertEqual(self.rules(), [])
        self.write({"pick.py": branchy_python(20)})
        self.assertEqual(self.rules(), ["complexity"])

    def test_an_old_short_name_is_not_reported_again(self):
        body = "def add(values):\n    q = len(values)\n" + "    step()\n" * 9 + "    return q\n"
        self.commit({"sum.py": body})
        self.write({"sum.py": body.replace("    return q\n", "    stop()\n    return q\n")})
        self.assertEqual(self.rules("signals"), [])


class ProjectLimitsTest(RepoCase):
    def test_project_limits_win_and_are_shown(self):
        self.write({"shop/total.go": DEEP_GO, ".golangci.yml": "nestif: 4\n"})
        code, printed = self.run_script("limits", "deep-nesting=4", "--source", ".golangci.yml nestif")
        self.assertEqual(code, 0)
        code, printed = self.run_script("check")
        self.assertEqual(code, 0)
        self.assertIn("seuils du projet (.golangci.yml nestif) : deep-nesting=4", printed.splitlines()[-1])

    def test_a_rule_can_be_turned_off_and_reset(self):
        self.write({"src/Folders.php": NESTED_TWO_LINES, "CONTRIBUTING.md": "callbacks are fine\n"})
        self.assertEqual(self.run_script("limits", "nested-lambda=off", "--source", "I prefer it")[0], 2)
        self.run_script("limits", "nested-lambda=off", "--source", "CONTRIBUTING.md, section callbacks")
        self.assertEqual(self.check()[0], 0)
        self.run_script("limits", "--reset")
        self.assertEqual(self.check()[0], 1)

    def test_limits_need_a_source_and_a_known_rule(self):
        self.assertEqual(self.run_script("limits", "long-line=140")[0], 2)
        self.assertEqual(self.run_script("limits", "no-such-rule=3", "--source", "x")[0], 2)
        self.assertEqual(self.run_script("check", "--head", "main")[0], 2)


class OwnCodeTest(unittest.TestCase):
    def test_the_script_passes_its_own_check(self):
        path = os.path.abspath(readable.__file__)
        with open(path, encoding="utf-8") as source:
            analysis = readable.Analysis({rule: default for rule, (_, default, _) in readable.RULES.items()})
            analysis.read("readable.py", source.read())
        self.assertEqual([(finding.rule, finding.line) for finding in analysis.findings], [])


DEEP_BODY = "    if (a) {\n        for (const b of a) {\n            if (b) {\n                if (b.c) {\n" \
            "                    go(b);\n                }\n            }\n        }\n    }\n"
# Cognitive complexity over 20, no deep nesting.
TANGLED_JS = "".join(f"        if (a.part{n} && b.part{n}) {{ go({n}); }}\n" for n in range(11))
TANGLED_PHP = TANGLED_JS.replace("a.", "$a->").replace("b.", "$b->")


class SecondReviewTest(RepoCase):
    """Each case was wrong once: a silent `ok`, or a block on code nobody touched."""

    def test_a_generic_type_does_not_hide_the_function(self):
        for signature in ("export function f(a: A): Map<string, number> {",
                          "function f<K, V>(a: A): void {",
                          "const f = (a: A): Promise<Record<string, number>> => {"):
            with self.subTest(signature):
                self.write({"a.ts": f"{signature}\n{DEEP_BODY}}}\n"})
                self.assertEqual(self.rules(), ["deep-nesting"])

    def test_old_code_stays_quiet_when_a_namesake_is_added_above(self):
        old = f"function Old() {{\n    const handle = (a, b) => {{\n{TANGLED_JS}    }};\n}}\n"
        self.commit({"a.js": old})
        self.write({"a.js": "function Fresh() {\n    const handle = (a) => { go(a); };\n}\n" + old})
        self.assertEqual(self.rules(), [])

    def test_an_edited_function_keeps_its_old_version_when_a_namesake_is_added(self):
        old = f"function Old() {{\n    const handle = (a, b) => {{\n{TANGLED_JS}    }};\n}}\n"
        other = old.replace("Old", "Fresh").replace("part", "piece")
        self.commit({"a.js": old})
        self.write({"a.js": other + old.replace("go(3)", "stop(3)")})
        found = self.check()[1]["blocking"]
        self.assertEqual([(finding["rule"], finding["line"]) for finding in found], [("complexity", 2)])

    def test_a_namesake_deleted_elsewhere_excuses_nothing(self):
        method = "<?php\nclass {name}\n{{\n    public function __invoke($a, $b)\n    {{\n{body}    }}\n}}\n"
        self.commit({"Old.php": method.format(name="Old", body=TANGLED_PHP)})
        os.remove(os.path.join(self.repo, "Old.php"))
        other_body = TANGLED_PHP.replace("part", "piece").replace("go(", "$this->send(")
        self.write({"Fresh.php": method.format(name="Fresh", body=other_body)})
        self.assertEqual(self.rules(), ["complexity"])

    def test_two_renamed_classes_are_not_mixed_up(self):
        classes = "<?php\nclass A\n{{\n    public function run($a, $b)\n    {{\n{first}    }}\n}}\n" \
                  "class B\n{{\n    public function run($a, $b)\n    {{\n{second}    }}\n}}\n"
        text = classes.format(first="        go($a);\n", second=TANGLED_PHP)
        self.commit({"a.php": text})
        self.write({"a.php": text.replace("class A", "class A2").replace("class B", "class B2")})
        self.assertEqual(self.rules(), [])

    def test_two_separate_ternaries_on_a_line_are_not_nested(self):
        self.write({"a.jsx": "const a = <p className={a ? 'x' : 'y'}>{b ? 'yes' : 'no'}</p>;\n",
                    "b.php": "<?php\nreturn ($a ? 1 : 2) + ($b ? 3 : 4);\n"})
        self.assertEqual(self.rules(), [])
        self.write({"a.jsx": "const a = b ? 1 : c ? 2 : 3;\n"})
        self.assertEqual(self.rules(), ["nested-ternary"])

    def test_each_nested_function_is_counted(self):
        first = "    a.list.map((b) => send(b)),\n"
        others = "    a.list.map((b) => stop(b)),\n    a.rest.map((b) => send(b)),\n"
        self.commit({"a.js": f"const r = items.map((a) => [\n{first}]);\n"})
        self.write({"a.js": f"const r = items.map((a) => [\n{first}{others}]);\n"})
        self.assertEqual(self.rules(), ["nested-lambda"] * 2)

    def test_a_waiver_falls_when_the_inner_body_changes(self):
        nested = "const r = items.map((a) => a.list.map((b) => {\n    go(b);\n    return b;\n}));\n"
        self.write({"a.js": nested})
        ident = self.check()[1]["blocking"][0]["id"]
        self.run_script("waive", ident, "--reason", "the two lists are read together here")
        self.assertEqual(self.rules(), [])
        self.write({"a.js": nested.replace("go(b)", "stop(b)")})
        self.assertEqual(self.rules(), ["nested-lambda"])
        self.assertEqual(len(self.check()[1]["expired"]), 1)

    def test_an_edit_inside_an_old_nested_function_does_not_block(self):
        nested = "const r = items.map((a) => a.list.map((b) => {\n    go(b);\n    return b;\n}));\n"
        self.commit({"a.js": nested})
        self.write({"a.js": nested.replace("go(b)", "stop(b)")})
        self.assertEqual(self.rules(), [])

    def test_the_line_before_a_return_changes_nothing(self):
        wrapper = "\treturn http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {\n" \
                  "\t\tfor a {\n\t\t\tif b {\n\t\t\t\tif c {\n\t\t\t\t\tgo d()\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t})\n}\n"
        for before in ("", "\tlogger := slog.Default()\n"):
            with self.subTest(before):
                self.write({"a.go": f"package a\nfunc wrap(next http.Handler) http.Handler {{\n{before}{wrapper}"})
                self.assertEqual(self.rules(), [])

    def test_a_go_literal_in_a_loop_header_keeps_the_level(self):
        for values in ("[]func() error{one, two}", "[]struct{ n string }{{one}, {two}}", "[]string{one, two}"):
            with self.subTest(values):
                self.write({"a.go": "package a\nfunc run() {\n\tvar callback func() error\n"
                                    f"\tfor _, s := range {values} {{\n\t\tif a {{\n\t\t\tif b {{\n\t\t\t\tif c {{\n"
                                    "\t\t\t\t\tcallback()\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n"})
                self.assertEqual(self.rules(), ["deep-nesting"])

    def test_only_a_generated_file_is_skipped(self):
        deep = f"function f(a) {{\n{DEEP_BODY}}}\n"
        self.write({"a.js": "/** This class stores the auto-generated invoice numbers. */\n" + deep,
                    "b.js": "const r = " + "+".join(f"trim(total{n}(a))" for n in range(40)) + ";\n"})
        self.assertEqual(self.rules(), ["deep-nesting", "long-line"])
        self.write({"a.js": "// This file was generated by a tool.\n" + deep})
        report = self.check()[1]
        self.assertEqual([finding["path"] for finding in report["blocking"]], ["b.js"])
        self.assertIn("1 ignoré(s)", report["status"])

    def test_files_read_as_something_else(self):
        deep = f"function f(a) {{\n{DEEP_BODY}}}\n"
        self.write({"a.mts": deep, "page.blade.php": "<p>@if($a) b @endif</p>\n"})
        report = self.check()[1]
        self.assertEqual([finding["rule"] for finding in report["blocking"]], ["deep-nesting"])
        self.assertEqual(report["unread"], ["page.blade.php"])

    def test_python_condition_continued_with_a_backslash_is_a_level(self):
        self.write({"a.py": "def f(a):\n    for b in a:\n        if b and \\\n                b.c:\n"
                            "            for d in b:\n                if d:\n                    go(d)\n"})
        self.assertEqual(self.rules(), ["deep-nesting"])

    def test_windows_line_ends_change_nothing(self):
        names = ", ".join(f"parameter{n}: string" for n in range(7))
        self.write({"a.ts": f"class A {{\r\n    method({names}): void {{\r\n        go();\r\n    }}\r\n}}\r\n"})
        self.git("add", "-A")
        self.assertEqual(self.rules("blocking", "--staged"), [])

    def test_slow_inputs_stay_fast(self):
        brackets = "const x = total\n  /m" + "[0]" * 32 + ";\n"
        old = "<?php\n" + "".join(f"$a{n} = first(second($b{n}, third($c{n})), fourth($d{n}, fifth($e{n}))) . "
                                  f"sixth(seventh($f{n}), eighth($g{n}, ninth($h{n}, tenth($i{n}))));\n" for n in range(300))
        table = "<?php\nreturn [\n" + "".join(f"    Foo{n}::class => [1, 2],\n" for n in range(9000)) + "];\n"
        self.commit({"a.php": old})
        self.write({"a.php": old.replace("first", "premier"), "b.js": brackets, "c.php": table})
        started = time.monotonic()
        self.assertEqual(self.rules(), [])
        self.assertLess(time.monotonic() - started, 6)


def nested_ifs(levels):
    """The body of a Python function with that many levels."""
    lines = [f"{'    ' * (level + 1)}if a.part{level}:\n" for level in range(levels)]
    return "".join(lines) + "    " * (levels + 1) + "go(a)\n"


class ThirdReviewTest(RepoCase):
    """Same as above, found one round later."""

    def test_a_method_named_like_a_keyword_is_measured(self):
        for name, text in {
            "a.php": f"<?php\nclass A\n{{\n    public function import($a, $b)\n    {{\n{TANGLED_PHP}    }}\n}}\n",
            "a.js": f"class A {{\n  async import(a, b) {{\n{TANGLED_JS}  }}\n}}\n",
            "a.py": "def select(a):\n" + nested_ifs(4),
        }.items():
            with self.subTest(name):
                self.write({name: text})
                self.assertEqual(len(self.rules()), 1)
                os.remove(os.path.join(self.repo, name))

    def test_a_call_named_like_a_keyword_is_a_call(self):
        self.write({"a.js": "const x = rows.map((r) => r.tags.map((t) => t.match(pattern)));\n"})
        self.assertEqual(self.rules(), ["nested-lambda"])

    def test_a_ternary_in_the_else_part_is_nested(self):
        for name, text in (("a.php", "<?php\n$x = $a ? 1 : ($b ? 2 : 3);\n"),
                           ("a.js", "const x = a ? 1 : f(b ? 2 : 3);\n"),
                           ("a.js", "const f = () => {\n  return a ? { x: 1 } : b ? { x: 2 } : { x: 3 };\n};\n")):
            with self.subTest(text):
                self.write({"a.php": "<?php\n", "a.js": "", name: text})
                self.assertEqual(self.rules(), ["nested-ternary"])

    def test_a_guard_without_semicolon_does_not_hide_a_level(self):
        for guard in ("return", "return null"):
            with self.subTest(guard):
                self.write({"a.js": f"function f(list) {{\n  if (!list) {guard}\n  list.forEach(item => {{\n"
                                    "    for (const a of item) {\n      for (const b of a) {\n        if (b) {\n"
                                    "          go(b)\n        }\n      }\n    }\n  })\n}\n"})
                self.assertEqual(self.rules(), ["deep-nesting"])

    def test_a_self_closing_tag_is_not_a_regex(self):
        self.write({"a.jsx": "const a = <p>{a ? <A x={x} /> : b ? <B y={y} /> : null}</p>;\n"})
        self.assertEqual(self.rules(), ["nested-ternary"])
        self.write({"a.jsx": "const a = <p><I name={name} /> {rows.map((r) => r.tags.map((t) => show(t)))}</p>;\n"})
        self.assertEqual(self.rules(), ["nested-lambda"])

    def test_a_call_on_a_long_text_does_not_end_the_function(self):
        for end in ('""".strip()', '""" % a', '    """'):
            with self.subTest(end):
                self.write({"a.py": f'def f(a):\n    q = """\n  select\n{end}\n' + nested_ifs(4)})
                self.assertEqual(self.rules(), ["deep-nesting"])

    def test_a_python_function_ends_before_the_next_one(self):
        text = "def run(a):\n" + nested_ifs(4) + "\n\ndef after(a):\n    go(a)\n"
        self.write({"a.py": text})
        ident = self.check()[1]["blocking"][0]["id"]
        self.run_script("waive", ident, "--reason", "the four levels follow the file format")
        self.write({"a.py": text.replace("after", "after_all")})
        self.assertEqual(self.rules(), [])

    def test_two_renamed_python_neighbours_are_not_new(self):
        text = "def run(a):\n" + nested_ifs(4) + "\n\ndef load(a):\n" + nested_ifs(5)
        self.commit({"a.py": text})
        self.write({"a.py": text.replace("run", "run_all").replace("load", "load_all")})
        self.assertEqual(self.rules(), [])

    def test_a_big_go_table_stays_fast(self):
        rows = "".join(f'\t{{"a{number}", {number}, true}},\n' for number in range(8000))
        self.write({"a.go": f"package a\n\nvar table = []row{{\n{rows}}}\n"})
        start = time.monotonic()
        self.assertEqual(self.rules(), [])
        self.assertLess(time.monotonic() - start, 3)


def stepped_python(name, steps):
    return f"def {name}(value):\n" + "".join(f"    {name}_{step}(value)\n" for step in range(steps))


class WhatIsLeftTest(RepoCase):
    """An `ok` must not hide that the function just edited is still over a limit."""

    def test_an_edited_function_still_over_the_limit_is_said_and_never_blocks(self):
        self.commit({"pick.py": branchy_python(14)})
        self.write({"pick.py": branchy_python(12)})
        code, printed = self.run_script("check")
        self.assertEqual(code, 0)
        self.assertIn("RESTE   pick.py:1 pick() [complexity] 36 (max 20), était 42", printed)
        self.assertIn("1 retouchée(s) encore au-dessus d'un plafond", printed.splitlines()[-1])
        self.assertEqual(self.check()[1]["remaining"],
                         [{"rule": "complexity", "path": "pick.py", "line": 1, "unit": "pick", "value": 36, "was": 42}])

    def test_old_code_nobody_edited_is_not_said(self):
        self.commit({"pick.py": branchy_python(14)})
        self.write({"pick.py": "import os\n\n\n" + branchy_python(14) + "\n\n" + stepped_python("added", 2)})
        code, printed = self.run_script("check")
        self.assertNotIn("RESTE", printed)
        self.assertNotIn("retouchée", printed)

    def test_what_only_deserves_a_look_is_not_said(self):
        self.commit({"build.py": long_python(90)})
        self.write({"build.py": long_python(80)})
        self.assertEqual(self.check()[1]["remaining"], [])

    def test_what_blocks_is_not_said_twice(self):
        self.commit({"pick.py": branchy_python(11)})
        self.write({"pick.py": branchy_python(20)})
        self.assertEqual((self.rules(), self.check()[1]["remaining"]), (["complexity"], []))

    def test_tests_and_project_limits_are_respected(self):
        self.commit({"tests/pick.py": branchy_python(14), "pick.py": branchy_python(14), "setup.cfg": "max=40\n"})
        self.write({"tests/pick.py": branchy_python(12), "pick.py": branchy_python(12)})
        self.assertEqual([left["path"] for left in self.check()[1]["remaining"]], ["pick.py"])
        self.run_script("limits", "complexity=40", "--source", "setup.cfg")
        self.assertEqual(self.check()[1]["remaining"], [])


class BalanceTest(RepoCase):
    """`--bilan`: what a simplification gave, and what it cost."""

    def balance(self):
        return [line for line in self.run_script("check", "--bilan")[1].splitlines() if line.startswith("BILAN")]

    def test_a_function_only_split_says_so(self):
        self.commit({"job.py": stepped_python("run", 9) + "\n\n" + stepped_python("other", 3)})
        split = "\n\n".join([stepped_python("run", 3), stepped_python("load", 3), stepped_python("save", 3)])
        self.write({"job.py": split + "\n\n" + stepped_python("other", 3)})
        self.assertEqual(self.balance(), [
            "BILAN   fonctions retouchées 1 → 3 · lignes 10 → 12 · complexité max 0 → 0 · somme 0 → 0 · "
            "plus longue 10 run() → 4 save()",
            "BILAN   découpé, pas simplifié : 2 fonction(s) de plus et une complexité totale qui ne baisse pas. "
            "Que peut-on supprimer ?"])

    def test_a_split_that_also_removes_branches_is_not_blamed(self):
        self.commit({"job.py": branchy_python(8)})
        self.write({"job.py": branchy_python(3) + "\n\n" + branchy_python(4).replace("def pick", "def choose")})
        self.assertEqual(len(self.balance()), 1)

    def test_a_removed_step_is_not_called_a_split(self):
        self.commit({"job.py": branchy_python(8)})
        self.write({"job.py": branchy_python(3)})
        self.assertEqual(self.balance(), [
            "BILAN   fonctions retouchées 1 → 1 · lignes 18 → 8 · complexité max 24 → 9 · somme 24 → 9 · "
            "plus longue 18 pick() → 8 pick()"])

    def test_moved_renamed_and_test_functions_are_left_out(self):
        self.commit({"job.py": stepped_python("run", 9), "tests/test_job.py": stepped_python("test_run", 9)})
        moved = stepped_python("run", 9).replace("def run", "def run_all")
        self.write({"job.py": "", "tasks.py": moved, "tests/test_job.py": stepped_python("test_run", 2)})
        self.assertEqual(self.balance(), ["BILAN   aucune fonction retouchée"])

    def test_new_code_has_nothing_to_compare_with(self):
        self.write({"job.py": stepped_python("run", 9)})
        self.assertEqual(self.balance(), ["BILAN   rien à comparer (code neuf)"])

    def test_a_removed_function_counts(self):
        self.commit({"job.py": stepped_python("run", 9) + "\n\n" + stepped_python("old", 3)})
        self.write({"job.py": stepped_python("run", 9)})
        self.assertEqual(self.balance(), [
            "BILAN   fonctions retouchées 1 → 0 · lignes 4 → 0 · complexité max 0 → 0 · somme 0 → 0 · "
            "plus longue 4 old() → 0"])

    def test_it_is_printed_on_demand_only(self):
        self.commit({"job.py": stepped_python("run", 9)})
        self.write({"job.py": stepped_python("run", 8)})
        self.assertNotIn("BILAN", self.run_script("check")[1])
        self.assertEqual(self.check()[1]["balance"], [])
        self.assertEqual(len(self.check("--bilan")[1]["balance"]), 1)


if __name__ == "__main__":
    unittest.main()
