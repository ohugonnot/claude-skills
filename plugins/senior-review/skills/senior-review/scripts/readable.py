#!/usr/bin/env python3
"""Flag what a change adds that a human cannot read without effort.

Why a script: a written rule and a review both let through a one-line function
inside a function. The fix that followed only split the line in two. A model
asked "is this readable?" says yes; a count does not. So the script decides
what is flagged: same change, same result.

It compares each changed file before and after, and reports only what the
change adds or makes worse. Old code never blocks, a moved function is not
new, and a function that was already too long may grow a little.

Two levels:
  BLOCK   few false positives; fix it or waive it with a reason.
  SIGNAL  worth a look; never blocks, needs no waiver.
Findings in test files are counted apart, never block and need no waiver.
Generated, vendored and minified files are skipped.

What it cannot see (no metric captures understanding): whether a name tells
the truth, whether a call reads alone, whether an intermediate variable is
well named. That stays with the reader.

The last line says how many files were read. Code in another language, or a
target without any change, is never called `ok`.

Waivers live outside the repository, keyed by a fingerprint of the flagged
code: when that code changes, the waiver no longer covers it. Checking another
target never loses one. Project limits (a linter with its own thresholds wins) are stored the same way.

Usage:
    python3 readable.py check [--base REF [--head REF] | --staged] [--tests] [--json]
    python3 readable.py waive ID [ID...] [same target as check] --reason "why a human reads this fine"
    python3 readable.py limits [RULE=N | RULE=off ...] [--source "phpcs.xml"] [--reset]

check: no target = uncommitted work, new files included. --base REF = since
the merge base with REF, uncommitted work included. --base with --head = that
range of commits only. Exit 1 when a BLOCK finding has no waiver, else 0.
Exit 2 on a usage error.
"""

import argparse
import collections
import hashlib
import json
import os
import re
import subprocess
import sys

STATE = os.path.expanduser("~/.claude/skill-memory/senior-review-readable.json")
LANGUAGES = {".go": "go", ".php": "php", ".py": "py", ".vue": "js", ".js": "js", ".jsx": "js",
             ".ts": "js", ".tsx": "js", ".mjs": "js", ".cjs": "js", ".mts": "js", ".cts": "js"}
SKIP_PATH = re.compile(
    r"(^|/)(vendor|node_modules|dist|build|third_party|\.next|coverage|migrations?)/"
    r"|\.min\.js$|\.pb\.go$|_gen\.go$|\.gen\.go$|_templ\.go$|\.d\.ts$|\.bundle\.js$")
# Code this script cannot read: said in the status, so nobody takes silence for an `ok`.
OTHER_CODE = set(".java .kt .scala .rs .cs .rb .swift .c .h .cpp .hpp .cc .dart .ex .exs .lua .pl .svelte .blade.php".split())
HEADER_LINES = 10
GENERATED = re.compile(
    r"^\s*(?://|#|/?\*|<!--).*(?:Code generated .*DO NOT EDIT|@generated\b"
    r"|\bthis (?:file|code) (?:is|was|has been) (?:auto-?|automatically )?generated\b"
    r"|\b(?:auto-?|automatically )generated (?:file|code|by|from|with)\b"
    r"|\bgenerated\b.*\bdo not (?:edit|modify)\b)", re.I)
MINIFIED_SIZE, MINIFIED_AVERAGE = 5000, 200
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec|e2e|cypress|playwright|testdata|fixtures|mocks?)/"
    r"|_test\.go$|(^|/)(test_[^/]*|conftest)\.py$|_test\.py$|\.(test|spec|cy|e2e)\.[jt]sx?$|Test\.php$")

BLOCK, SIGNAL = "BLOCK", "SIGNAL"
# rule: (level, default limit, what to do). Sources: reference/references.md.
RULES = {
    "nested-lambda": (BLOCK, 0, "une fonction anonyme qui appelle, dans une fonction anonyme d'une seule expression. Dire en une "
                      "phrase ce que fait l'appel, puis changer la conception jusqu'à ce qu'il dise cette phrase "
                      "(méthode nommée, référence de fonction). La recouper en deux lignes ne change rien."),
    "deep-nesting": (BLOCK, 3, "{value} niveaux imbriqués (max {limit}). Sortir tôt par une garde, ou donner un nom "
                     "au bloc du dedans."),
    "complexity": (BLOCK, 20, "complexité cognitive {value} (max {limit}). Chercher d'abord ce qui peut disparaître : "
                   "étape devenue inutile, cas impossible, doublon. Découper en étapes nommées seulement après."),
    "long-line": (BLOCK, 120, "{value} caractères hors textes (max {limit}). Nommer une partie de l'expression ; "
                  "revenir à la ligne ne suffit que pour une liste."),
    "nested-ternary": (BLOCK, 1, "un « ? : » dans un autre. Un if, ou une variable nommée pour la première "
                       "condition."),
    "hidden-increment": (SIGNAL, 0, "++ ou -- au milieu d'une expression. Incrémenter sur sa propre ligne."),
    "logic-as-flow": (SIGNAL, 0, "&& ou || employé comme un if. Écrire le if."),
    "many-names": (SIGNAL, 12, "{value} noms sur une ligne (max {limit}). Nommer un résultat intermédiaire qui dit "
                   "ce qu'il contient."),
    "long-function": (SIGNAL, 60, "{value} lignes (max {limit}). Chercher d'abord ce qui peut disparaître ; ensuite, un "
                      "paragraphe qui a un nom devient une fonction."),
    "many-params": (SIGNAL, 4, "{value} paramètres (max {limit}). Regrouper ceux qui voyagent ensemble, ou "
                    "découper la fonction."),
    "short-name": (SIGNAL, 5, "nom(s) d'une ou deux lettres lus sur plus de {limit} lignes : {value}. Un mot entier "
                   "se lit plus vite."),
}
LINE_RULES = ("long-line", "many-names", "nested-ternary", "hidden-increment", "logic-as-flow")
# What was already over the limit may grow this much before it is flagged again.
GROWTH = {"long-function": 1.25, "complexity": 1.25, "long-line": 1.1, "many-names": 1.1}
SAME_CODE = 0.5     # share of common parts from which an edited line or a moved function is still the same one
MANY_WAIVERS = 3
MIN_REASON = 15

COMMENT_C = r"//[^\n]*|/\*.*?\*/"
DOUBLE, SINGLE = r'"(?:\\.|[^"\\\n])*"', r"'(?:\\.|[^'\\\n])*'"
JS_REGEX = r"(?:(?<=[=(,:;!&|?{\[])\s*|(?<=[}\n])\s*(?=/[^>])|(?<=\breturn)\s+|(?<=\btypeof)\s+|(?<=\bcase)\s+|(?<==>)\s*)/(?![/*\s])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/[dgimsuy]*"
MASKS = {
    "go": (COMMENT_C, rf"{DOUBLE}|`[^`]*`|{SINGLE}"),
    "js": (COMMENT_C, rf"{DOUBLE}|{SINGLE}|`(?:\\.|[^`\\])*`|{JS_REGEX}"),
    "php": (r"(?://|#(?!\[))(?:(?!\?>)[^\n])*|/\*.*?\*/",
            r"<<<['\"]?(?P<tag>\w+)['\"]?\n.*?\n\s*(?P=tag)\b|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'"),
    "py": (r"#[^\n]*", rf'[rbfuRBFU]{{0,2}}(?:""".*?"""|\'\'\'.*?\'\'\'|{DOUBLE}|{SINGLE})'),
}
MASKS = {lang: re.compile(f"(?P<comment>{comment})|(?P<text>{text})", re.S)
         for lang, (comment, text) in MASKS.items()}
# What surrounds `<?php ... ?>` is a page, not code.
PHP_PAGE = r"(?P<page>(?:\A|\?>).*?(?:<\?(?:php\b|=)|\Z))"
MASKS["php"] = re.compile(f"{PHP_PAGE}|{MASKS['php'].pattern}", re.S)
VUE_SCRIPT = re.compile(r"(<script\b[^>]*>)(.*?)(</script>)", re.S)

TOKEN = re.compile(
    r"\$?[^\W\d][\w$]*|\d[\w.]*|===|!==|==|!=|<=|>=|=>|->|::|:=|\?\?=?|\?->|\?\.|\?:|&&|\|\||\+\+|--"
    r"|[-+*/%.|&^]=|\n|[^\s\w]")
WORD = re.compile(r"\$?[^\W\d]")
FUNCTION_WORD = {"go": "func", "php": "function", "js": "function", "py": "def"}
CONTROL = {"go": {"if", "for", "switch", "select"},
           "php": {"if", "foreach", "for", "while", "switch", "catch", "match", "do"},
           "js": {"if", "for", "while", "switch", "catch", "do"},
           "py": {"if", "for", "while", "except"}}
NOT_A_METHOD = CONTROL["js"] | {"function", "return", "await", "typeof", "with", "new"}
ELSE_WORDS = {"else", "elif", "elseif"}
BOOLEAN = {"&&", "||", "and", "or"}
MODIFIERS = {"public", "private", "protected", "readonly", "static", "var"}
MEMBER_ACCESS = {".", "->", "::", "?.", "?->"}
CONSTRUCTOR = re.compile(r"^(__construct|__init__|constructor|New\w*)$")
KEYWORDS = set("""
    if else elif for foreach while do switch case default break continue return function func fn def class
    new const let var public private protected static final abstract async await yield import export from
    use namespace package type struct interface extends implements try catch except finally throw raise
    with as in is not and or of go defer range chan map select lambda pass self this null nil true false
    none void string int bool float array mixed readonly instanceof typeof echo print match enum
""".split())
# Short names every reader knows: loop counters, coordinates, and a few idioms.
SHORT_OK = set("i j k n x y z id ok e _ db tx fs os io ui fh em qb tz cb".split())
SHORT_OK_GO = set("a b c f g h m p r s t v w wg mu ch fn tt tc rw rs to at".split())
IMPORT_LINE = re.compile(r"^\s*(import|use|from|require|include|package|export \* from|export \{)\b")
# A long signature is a matter of parameters, counted by many-params.
SIGNATURE_LINE = re.compile(
    r"^\s*(?:(?:export|default|public|private|protected|static|abstract|final|async|override|get|set)\s+)*(?:"
    r"(?:func|function|def)\b"                                  # declared with a keyword
    r"|(?!(?:if|for|while|switch|catch)\b)[\w$]+\(.*\)\s*(?::[^=]+)?\{$"   # JS or TS method
    r"|[A-Za-z_]\w*\(.*\)\s+\(?[\w.*\[\],\s]+\)?$"         # Go interface method
    r"|(?:(?:const|let|var)\s+)?[\w$>.-]+\s*=\s*(?:static\s+|async\s+)*(?:function|fn)\b.*\{$"
    r"|(?:(?:const|let|var)\s+)?[\w$.]+\s*=\s*(?:async\s*)?\(.*\)\s*(?::[^=]+)?=>\s*\{$)")
STEP = re.compile(r"\+\+|--")
LONE_STEP = re.compile(r"^(?:\+\+|--)?[\w$>\-.\[\]]+?(?:\+\+|--)?\)?$")
FLOW = re.compile(r"^[!\w$.>\-()\[\]' ]+\s(?:&&|\|\||and|or)\s[^=?:]*\);$")
STATEMENT_WORD = re.compile(r"^(return|if|while|for|throw|echo|yield|await|case|const|let|var|export)\b")
STATEMENT_END = re.compile(r"[;{}]\s*$")
GO_GUARD = ["if", "err", "!=", "nil"]
ENDS_EXPRESSION = re.compile(r"[\w$)\]}'`\"]$")
CONTINUES = {"in", "of", "instanceof", "as"}
PURE_LIST = re.compile(r"^[\w$\s,{}\[\]():=;]*$")
DATA_ROW = re.compile(r"^(?=(?:[^,]*,){3})[\w$\s,{}\[\]:;'.=>-]*$")
# One call whose arguments are plain names: wide, yet read at once. Only past this does it count.
PLAIN_CALL = re.compile(r"^(?:return |new |await |[\w$.>\[\]-]+ *= *)*[\w$.>:-]+\([\w$\s.,:>-]*\)[;,]?$")
PLAIN_CALL_MAX = 160
CALLBACK_SIGNATURE = re.compile(r"\b(?:static )?(?:function|fn) ?\([^()]*\)(?: use \([^()]*\))?(?:: ?[\w?|\\]+)? \{$")
CATCH = re.compile(r"^\}? ?catch \([^()]*\) \{$")
GO_LITERAL = re.compile(r"\[\] (?:\* )?(?:func \(\)(?: [\w.()]+)*|struct \{\}|\w+(?: \. \w+)?)$")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--state", default=STATE, help="where waivers and project limits are kept")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("--tests", action="store_true", help="also print the findings of test files")
    check.add_argument("--json", action="store_true")
    check.add_argument("--bilan", action="store_true", help="for a simplification: what it gave and what it cost")
    check.set_defaults(run=cmd_check)
    waive = commands.add_parser("waive")
    waive.add_argument("ids", nargs="+")
    waive.add_argument("--reason", required=True)
    waive.set_defaults(run=cmd_waive)
    for targeted in (check, waive):
        targeted.add_argument("--repo", default=".")
        targeted.add_argument("--base")
        targeted.add_argument("--head")
        targeted.add_argument("--staged", action="store_true")
    limits = commands.add_parser("limits")
    limits.add_argument("settings", nargs="*", metavar="RULE=N|RULE=off")
    limits.add_argument("--source", help="the project file these limits come from")
    limits.add_argument("--reset", action="store_true")
    limits.add_argument("--repo", default=".")
    limits.set_defaults(run=cmd_limits)
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except Refused as refusal:
        print(f"ERROR {refusal}", file=sys.stderr)
        return 2


class Refused(Exception):
    pass


def cmd_check(args):
    report = review(args)
    if args.bilan:
        report.balance = balance_lines(report.before.units, report.after.units)
    if args.json:
        print(json.dumps(report.as_json(), ensure_ascii=False, indent=2))
    else:
        print(report.render(with_tests=args.tests))
    return 1 if report.blocking else 0


def cmd_waive(args):
    reason = " ".join(args.reason.split())
    if len(reason) < MIN_REASON:
        raise Refused(f"a waiver needs a real reason ({MIN_REASON} characters at least)")
    report = review(args)
    waivable = {finding.ident: finding for finding in report.blocking + report.waived}
    unknown = [ident for ident in args.ids if ident not in waivable]
    if unknown:
        raise Refused(f"no BLOCK finding with id {', '.join(unknown)} on this target: give the same target as "
                      "the check (--base, --head, --staged); only what blocks is waived, and an id changes "
                      "when its code does")
    store = Store(args.state, args.repo)
    for ident in args.ids:
        finding = waivable[ident]
        store.waivers[ident] = {"reason": reason, "rule": finding.rule, "path": finding.path, "unit": finding.unit}
    store.save()
    print(review(args).render())
    return 0


def cmd_limits(args):
    store = Store(args.state, args.repo)
    if args.reset:
        store.limits.clear()
    for setting in args.settings:
        rule, _, value = setting.partition("=")
        if rule not in RULES or not (value == "off" or value.isdigit()):
            raise Refused(f"{setting!r}: expected RULE=N or RULE=off, RULE among {', '.join(RULES)}")
        store.limits[rule] = None if value == "off" else int(value)
    if args.settings:
        source_file = re.split(r"[\s,]", args.source or "")[0]
        if not source_file or not os.path.isfile(os.path.join(repo_root(args.repo), source_file)):
            raise Refused("--source must start with the project file these limits come from")
        store.limits["source"] = args.source
    store.save()
    print(store.limits_line() or "lisible: seuils par défaut")
    return 0


def review(args):
    """Compare the two sides of the target and sort what the change adds."""
    store = Store(args.state, args.repo)
    change = Change(args)
    before, after = Analysis(store.effective_limits()), Analysis(store.effective_limits())
    for path, old_text, new_text in change.sides:
        before.read(path, old_text)
        after.read(path, new_text)
    report = Report(store, change, before, after)
    report.add(new_line_findings(before, after) + new_unit_findings(before, after))
    report.note_expired({finding.ident for finding in after.findings})
    return report


# ---- the two sides of a change

class Change:
    """The code files a target changes: what was read, and what was not."""

    def __init__(self, args):
        if args.head and not args.base:
            raise Refused("--head needs --base")
        self.repo, self.head, self.staged = repo_root(args.repo), args.head, args.staged
        self.target = target_options(args)
        self.sides, self.read, self.unread, self.ignored = [], [], [], []
        self.old_ref = "HEAD" if git(self.repo, "rev-parse", "--verify", "-q", "HEAD") else EMPTY_TREE
        if args.base:
            self.old_ref = git(self.repo, "merge-base", args.base, args.head or "HEAD") or args.base
        pairs = self.changed_paths()
        self.is_empty = not pairs
        for old_path, path in pairs:
            self.add(old_path, path)

    def changed_paths(self):
        """Return [(old path or None, new path or None)], renames and deletions included."""
        selection = ["--cached"] if self.staged else [self.old_ref] + ([self.head] if self.head else [])
        status = git(self.repo, "diff", "--name-status", "-z", "-M", "--diff-filter=AMRDT", *selection)
        if status is None:
            raise Refused(f"git diff failed in {self.repo!r} (unknown ref?)")
        pairs, fields = [], iter(status.split("\0")[:-1])
        for kind in fields:
            old_path = next(fields)
            new_path = next(fields) if kind.startswith("R") else old_path
            pairs.append((None if kind == "A" else old_path, None if kind == "D" else new_path))
        if not self.staged and not self.head:
            untracked = git(self.repo, "ls-files", "-z", "--others", "--exclude-standard") or ""
            pairs += [(None, path) for path in untracked.split("\0")[:-1]]
        return pairs

    def add(self, old_path, path):
        shown = path or old_path
        if language(shown) is None:
            if path and path.lower().endswith(tuple(OTHER_CODE)):
                self.unread.append(path)
            return
        new_text = new_side(self.repo, path, self.head, self.staged) if path else ""
        if SKIP_PATH.search(shown) or unreadable_by_design(new_text):
            self.ignored.append(shown)
            return
        old_text = git(self.repo, "show", f"{self.old_ref}:{old_path}", strip=False) if old_path else ""
        self.sides.append((shown, old_text or "", new_text))
        if path:
            self.read.append(path)


def target_options(args):
    """The options that name this target again, to print a command that works as is."""
    options = []
    for name, value in (("--base", args.base), ("--head", args.head)):
        options += [name, value] if value else []
    options += ["--staged"] if args.staged else []
    options += ["--repo", args.repo] if args.repo != "." else []
    return " ".join(options)


def repo_root(repo):
    root = git(repo, "rev-parse", "--show-toplevel")
    if not root:
        raise Refused(f"{repo!r} is not a git repository")
    return root


def new_side(repo, path, head, staged):
    if head or staged:
        return git(repo, "show", f"{head or ''}:{path}", strip=False) or ""
    full_path = os.path.join(repo, path)
    if not os.path.isfile(full_path):    # a submodule or a dangling link
        return ""
    with open(full_path, encoding="utf-8", errors="replace") as source:
        return source.read()


def git(repo, *args, strip=True):
    """Return stdout, or None when git fails."""
    done = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if done.returncode != 0:
        return None
    output = done.stdout.decode("utf-8", "replace")
    return output.strip() if strip else output


def language(path):
    if path.lower().endswith(".blade.php"):
        return None
    return LANGUAGES.get(os.path.splitext(path)[1].lower())


def unreadable_by_design(text):
    is_generated = any(GENERATED.search(line) for line in text.split("\n", HEADER_LINES)[:HEADER_LINES])
    is_minified = len(text) > MINIFIED_SIZE and len(text) / (text.count("\n") + 1) > MINIFIED_AVERAGE
    return is_generated or is_minified


# ---- one side: its findings, and what it already held

class Finding:
    def __init__(self, rule, path, line, value, code, whole=None):
        self.rule, self.path, self.line, self.value = rule, path, line, value
        self.code = code                # what tells it is the same one on both sides
        self.whole = whole or code      # what a waiver was given for
        self.unit, self.names = None, set()
        self.rank = 0    # among the findings with the same code: a waiver covers one place
        self.is_test = bool(TEST_PATH.search(path))

    @property
    def ident(self):
        parts = [self.rule, self.path, self.whole] + ([str(self.rank)] if self.rank else [])
        return hashlib.sha1("\0".join(parts).encode("utf-8", "replace")).hexdigest()[:8]

    @property
    def level(self):
        return RULES[self.rule][0]

    def advice(self, limits):
        shown = ", ".join(sorted(self.names)) if self.names else self.value
        return RULES[self.rule][2].format(value=shown, limit=limits[self.rule])

    def as_json(self, limits):
        return {"id": self.ident, "rule": self.rule, "level": self.level, "path": self.path,
                "line": self.line, "unit": self.unit, "advice": self.advice(limits)}


class Analysis:
    """One side of the change: its functions, and what goes over a limit in it."""

    def __init__(self, limits):
        self.limits = limits
        self.line_findings, self.units = [], []
        self.seen = collections.Counter()

    @property
    def findings(self):
        return self.line_findings + [finding for unit in self.units for finding in unit.findings]

    def read(self, path, text):
        if not text:
            return
        lang = language(path)
        text = text.replace("\r\n", "\n")
        raw_lines = text.split("\n")
        masked = mask(text, lang, is_vue=path.endswith(".vue"))
        scan = Scanner(lang).run(tokens(masked, lang))
        long_lines = set()
        for number, value, rule in line_findings(masked.split("\n"), lang, scan.nested_ternaries):
            if rule == "long-line" and self.over(rule, value):
                long_lines.add(number)
            is_said_already = rule == "many-names" and number in long_lines
            if self.over(rule, value) and not is_said_already:
                code = raw_lines[number - 1].strip()
                self.line_findings.append(self.ranked(Finding(rule, path, number, value, code)))
        if self.limits["nested-lambda"] is not None:
            for outer_line, inner_line, end in scan.nested_lambdas:
                code = stripped([raw_lines[outer_line - 1], raw_lines[inner_line - 1]])
                whole = stripped(raw_lines[outer_line - 1:end])
                self.line_findings.append(self.ranked(Finding("nested-lambda", path, inner_line, 1, code, whole)))
        for unit in scan.units:
            self.read_unit(path, unit, stripped(raw_lines[unit.line - 1:unit.end]))

    def over(self, rule, value):
        limit = self.limits[rule]
        return limit is not None and value > limit

    def ranked(self, finding):
        place = (finding.rule, finding.path, finding.whole)
        finding.rank = self.seen[place]
        self.seen[place] += 1
        return finding

    def read_unit(self, path, unit, code):
        unit.path, unit.body = path, code.partition("\n")[2]
        unit.read_far = unit.short_names_read_far(self.limits["short-name"])
        measures = {**unit.measures(), "short-name": 0}
        unit.findings = [self.ranked(Finding(rule, path, unit.line, value, code))
                         for rule, value in measures.items() if self.over(rule, value)]
        if unit.read_far:
            short_names = self.ranked(Finding("short-name", path, unit.line, len(unit.read_far), code))
            short_names.names = unit.read_far
            unit.findings.append(short_names)
        for finding in unit.findings:
            finding.unit = unit.name
        self.units.append(unit)


def stripped(lines):
    return "\n".join(line.strip() for line in lines)


# ---- what the change adds

def new_line_findings(before, after):
    """Findings of the new side left once each old one is paired: same place, moved, or reworked."""
    old, new = list(before.line_findings), after.line_findings
    for is_same in (same_line, moved_line, reworked_line):
        new = [finding for finding in new if not take(old, finding, is_same)]
    return new


def take(old, finding, is_same):
    """Remove the first old finding that is the same one: a copy finds nothing left to pair with."""
    for candidate in old:
        if candidate.rule == finding.rule and is_same(candidate, finding):
            old.remove(candidate)
            return True
    return False


def same_line(old, new):
    return old.path == new.path and old.code == new.code


def moved_line(old, new):
    return old.code == new.code


def reworked_line(old, new):
    """An edited line that grew little. Only for what has a size: a nested function laid out
    another way is still a nested function, and whoever rewrites it answers for it."""
    if old.path != new.path or new.rule not in GROWTH or new.value > old.value * GROWTH[new.rule]:
        return False
    return likeness(re.findall(r"\w+", old.code), re.findall(r"\w+", new.code)) > SAME_CODE


def likeness(old_parts, new_parts):
    """Share of the parts both sides have, whatever their order: 1 for the same parts."""
    common = collections.Counter(old_parts) & collections.Counter(new_parts)
    return 2 * sum(common.values()) / max(1, len(old_parts) + len(new_parts))


def new_unit_findings(before, after):
    found = []
    for unit, earlier in pairs_over_a_limit(before, after):
        found += [finding for finding in unit.findings if is_worse(finding, earlier, after.limits)]
    return found


def still_over(before, after):
    """[(finding, old value)] of the functions the change edited and left over a blocking limit."""
    left = []
    for unit, earlier in pairs_over_a_limit(before, after):
        if earlier is None or earlier.body == unit.body or unit.is_test:
            continue
        blocking = [finding for finding in unit.findings if finding.level == BLOCK]
        left += [(finding, earlier.measures()[finding.rule]) for finding in blocking
                 if not is_worse(finding, earlier, after.limits)]
    return left


def pairs_over_a_limit(before, after):
    """Only those over a limit: an old version within the limits excuses nothing."""
    return paired_units([unit for unit in before.units if unit.findings],
                        [unit for unit in after.units if unit.findings])


def paired_units(old_units, new_units):
    """Pair each new function with its old version, the surest match first."""
    earlier = {}
    pairings = (
        (lambda unit: (unit.path, unit.name, unit.body), 0),    # untouched
        (lambda unit: unit.body or unit.name, 0),               # moved or renamed as is
        (lambda unit: (unit.path, unit.name), 0),               # edited in place
        (lambda unit: unit.last_name, SAME_CODE),               # moved and edited
    )
    for key, least in pairings:
        alike = collections.defaultdict(lambda: ([], []))
        for unit in old_units:
            alike[key(unit)][0].append(unit)
        for unit in new_units:
            if unit not in earlier:
                alike[key(unit)][1].append(unit)
        for olds, news in alike.values():
            earlier.update(closest_pairs(olds, news, least))
        taken = set(earlier.values())
        old_units = [unit for unit in old_units if unit not in taken]
    return [(unit, earlier.get(unit)) for unit in new_units]


def closest_pairs(olds, news, least):
    """Pair two lists one to one, the most alike first."""
    by_likeness = [(old.is_like(new), old, new) for old in olds for new in news]
    by_likeness.sort(key=lambda scored: -scored[0])
    pairs = {}
    for score, old, new in by_likeness:
        if score >= least and new not in pairs and old not in pairs.values():
            pairs[new] = old
    return pairs


def is_worse(finding, earlier, limits):
    if earlier is None:
        return True
    if finding.rule == "short-name":
        finding.names = finding.names - earlier.read_far
        return bool(finding.names)
    old_value = earlier.measures()[finding.rule]
    if old_value <= limits[finding.rule]:
        return True
    return finding.value > old_value * GROWTH.get(finding.rule, 1)


def mask(text, lang, is_vue=False):
    """Drop comments and the inside of strings; keep every line where it was."""
    if is_vue:
        text = only_script(text)

    def hollow(match):
        kept_lines = "\n" * match.group().count("\n")
        if match.groupdict().get("page") is not None:
            return kept_lines + ";"
        if match.group("comment") is not None:
            return kept_lines
        return "''" + (kept_lines.replace("\n", "\\\n") if lang == "py" else kept_lines)

    return MASKS[lang].sub(hollow, text)


def only_script(vue_text):
    kept, position = [], 0
    for match in VUE_SCRIPT.finditer(vue_text):
        kept.append("\n" * vue_text.count("\n", position, match.start(2)))
        kept.append(match.group(2))
        position = match.end(2)
    return "".join(kept)


def reading_width(line):
    """Width of what a human has to decode: names in a row and types cost little, nested calls do."""
    written = line.rstrip().expandtabs(4)
    code = written.strip()
    is_plain = PLAIN_CALL.match(code) and len(written) <= PLAIN_CALL_MAX
    if DATA_ROW.match(line) or CATCH.match(code) or is_plain:
        return 0
    return len(CALLBACK_SIGNATURE.sub("", written))


def line_findings(masked_lines, lang, nested_ternaries):
    """Yield (line number, value, rule) for every line rule, limits not applied yet."""
    previous = ""
    for number, line in enumerate(masked_lines, 1):
        bare = line.strip()
        if not bare:
            continue
        if not IMPORT_LINE.match(line) and not SIGNATURE_LINE.match(line):
            yield number, reading_width(line), "long-line"
            yield number, 0 if PURE_LIST.match(line) else count_names(line), "many-names"
        if lang in ("js", "php"):
            yield number, 2 * (number in nested_ternaries), "nested-ternary"
            yield number, int(hides_a_step(bare)), "hidden-increment"
            is_flow = FLOW.match(bare) and not STATEMENT_WORD.match(bare) and STATEMENT_END.search(previous)
            yield number, int(bool(is_flow)), "logic-as-flow"
        previous = bare


def count_names(line):
    return sum(1 for word in re.findall(r"[^\W\d]\w*", line) if word.lower() not in KEYWORDS)


def hides_a_step(bare):
    if bare.startswith("for"):
        return False
    statements = [part.strip() for part in re.split(r"[;{}]", bare)]
    return any(STEP.search(part) and not LONE_STEP.match(part) for part in statements)


# ---- structure: functions, nesting, anonymous functions

def tokens(masked, lang):
    """Return [(text, line)]. Python blocks come out as braces, so one scanner reads all."""
    if lang == "py":
        return list(python_tokens(masked))
    found, line = [], 1
    for match in TOKEN.finditer(masked):
        if match.group() == "\n":
            line += 1
        else:
            found.append((match.group(), line))
    return found


def python_tokens(masked):
    indents, open_brackets, opens_block, is_continued, last = [0], 0, False, False, 1
    for number, line in enumerate(masked.split("\n"), 1):
        if not line.strip():
            is_continued = False
            continue
        if open_brackets == 0 and not is_continued:
            indent = len(line.expandtabs(8)) - len(line.expandtabs(8).lstrip())
            while indent < indents[-1]:
                indents.pop()
                yield "}", last
            if opens_block and indent > indents[-1]:
                indents.append(indent)
                yield "{", number
            else:
                yield ";", number
        last = number
        is_continued = line.endswith("\\")
        words = [match.group() for match in TOKEN.finditer(line.rstrip("\\"))]
        open_brackets += sum(word in "([{" for word in words) - sum(word in ")]}" for word in words)
        opens_block = open_brackets == 0 and words[-1:] == [":"]
        for word in words[:-1] if opens_block else words:
            # A dict or set literal is a group, not a block.
            yield {"{": "(", "}": ")"}.get(word, word), number
    for _ in indents[1:]:
        yield "}", last


class Unit:
    """A named function and what was measured in it."""

    def __init__(self, name, line, params, parent):
        self.name, self.line, self.end = name, line, line
        self.params, self.parent = params, parent
        self.depth = self.complexity = self.inner_lines = 0
        self.short_uses = {}
        self.receiver = None
        self.path = self.body = ""
        self.findings, self.read_far = [], set()

    @property
    def last_name(self):
        return self.name.split(".")[-1]

    @property
    def is_test(self):
        return bool(TEST_PATH.search(self.path))

    def is_like(self, unit):
        return likeness(self.body.split("\n"), unit.body.split("\n"))

    def measures(self):
        return {"deep-nesting": self.depth, "complexity": self.complexity,
                "long-function": self.end - self.line + 1 - self.inner_lines,
                "many-params": 0 if CONSTRUCTOR.match(self.last_name) else self.params}

    def short_names_read_far(self, span):
        if span is None:
            return set()
        return {name for name, lines in self.short_uses.items()
                if name != self.receiver and max(lines) - min(lines) > span}


class Frame:
    """One open bracket, block or expression-bodied function."""

    def __init__(self, kind, parent, line):
        self.kind, self.line = kind, line
        self.unit = parent.unit if parent else None
        self.depth = parent.depth if parent else 0
        self.owner = parent.owner if parent else None    # the class around
        # Line of the nearest anonymous one-expression function around, inside the same unit.
        self.arrow_line = parent.arrow_line if parent else None
        # A function that takes nothing, or is itself the returned value, only wraps the next one.
        self.is_wrapper = False
        self.is_fresh = False           # no token of its body read yet
        self.is_one_return = False      # a body in braces made of one `return`
        self.is_in_ternary = bool(parent and kind == "group" and (
            parent.is_in_ternary or parent.open_ternaries or parent.ternary_line == line))
        self.items, self.item_size, self.angles = 0, 0, 0
        self.first_word = self.last_word = self.nested_in = None
        self.calls = False
        self.forget_header()

    def forget_header(self):
        self.header, self.header_lines, self.groups, self.last_boolean = [], [], [], None
        self.open_ternaries, self.ternary_line = 0, None

    def note(self, text, line):
        self.header.append(text)
        self.header_lines.append(line)

    def fold(self, start, text):
        """Replace the end of the header by one word, so it is not read twice."""
        self.header[start:] = [text]
        self.header_lines[start + 1:] = []

    def drop_lone_separator(self):
        # Python's bare `*` and `/` separate parameters, they are not one.
        if self.item_size == 1 and self.header[-1:] in (["*"], ["/"]):
            self.items -= 1


class Scanner:
    def __init__(self, lang):
        self.lang = lang
        self.units, self.nested_lambdas, self.nested_ternaries = [], [], set()
        self.stack = [Frame("plain", None, 0)]
        self.previous = self.following = ""
        self.line = 0

    @property
    def top(self):
        return self.stack[-1]

    def run(self, found):
        handlers = {"(": self.open_group, "[": self.open_group, ")": self.close_group, "]": self.close_group,
                    "{": self.open_block, "}": self.close_block, ";": self.end_statement, ",": self.comma,
                    "=>": self.arrow, ":": self.colon}
        for index, (text, line) in enumerate(found):
            self.following = found[index + 1][0] if index + 1 < len(found) else ""
            if line > self.line and self.starts_statement(text):
                self.end_arrows()
            self.line = line
            if self.top.is_fresh:
                self.note_first_word(text)
            handlers.get(text, self.word)(text)
            self.previous = text
        while len(self.stack) > 1:
            self.pop()
        return self

    def starts_statement(self, text):
        """JS without semicolons: a new line that cannot continue the expression ends it."""
        if self.lang != "js" or self.top.kind not in ("arrow", "arrow-unit"):
            return False
        return bool(ENDS_EXPRESSION.search(self.previous)) and bool(WORD.match(text)) and text not in CONTINUES

    # -- tokens

    def note_first_word(self, text):
        """A body that starts with `return` is one expression, written on more lines."""
        top = self.top
        top.is_fresh, top.is_one_return = False, text == "return"
        if top.is_one_return and not top.is_wrapper:
            top.arrow_line = top.line

    def word(self, text):
        top = self.top
        self.count_item(text)
        top.note(text, self.line)
        if text == ":" and top.open_ternaries:
            top.open_ternaries -= 1
        if self.is_ternary(text):
            if top.open_ternaries or top.is_in_ternary or top.ternary_line == self.line:
                self.nested_ternaries.add(self.line)
            top.open_ternaries += 1
            top.ternary_line = self.line
        if top.unit is None:
            return
        if text in BOOLEAN and text != top.last_boolean:
            top.unit.complexity += 1
            top.last_boolean = text
        if self.is_ternary(text):
            top.unit.complexity += 1
        if self.is_short_name(text):
            top.unit.short_uses.setdefault(text, []).append(self.line)

    def is_ternary(self, text):
        if text != "?" or self.lang not in ("js", "php"):
            return False
        # `?Type` and `name?` are types, not choices.
        if self.previous in MODIFIERS or self.previous in ("(", ",", ":", ""):
            return False
        return self.following not in (")", ",", "=", "")

    def is_short_name(self, text):
        name = text.lstrip("$")
        if not name.isalpha() or len(name) > 2 or not name.islower() or name in KEYWORDS or name in SHORT_OK:
            return False
        if self.lang == "go" and name in SHORT_OK_GO:
            return False
        if self.lang == "js" and self.previous in ("<", "/"):    # an HTML tag
            return False
        return self.previous not in MEMBER_ACCESS and self.following not in ("(", ":")

    def count_item(self, text):
        top = self.top
        if top.kind != "group":
            return
        if text == "<" and WORD.match(self.previous):
            top.angles += 1
        elif text == ">" and top.angles:
            top.angles -= 1
        if top.item_size == 0:
            top.items += 1
            top.first_word = top.first_word or text
        top.item_size += 1
        if WORD.match(text):
            top.last_word = text

    def open_group(self, text):
        self.count_item(text)
        if text == "(":
            self.note_call()
        self.stack.append(Frame("group", self.top, self.line))

    def close_group(self, text):
        self.end_arrows()
        if self.top.kind != "group":
            return
        group = self.pop()
        group.drop_lone_separator()
        if text == ")":
            self.top.groups.append((len(self.top.header), group))
        self.top.note("()" if text == ")" else "[]", group.line)

    def comma(self, text):
        self.end_arrows()
        top = self.top
        if top.angles:
            return
        top.drop_lone_separator()
        top.item_size = 0
        # Each item starts afresh, or a big literal would be read again at every arrow.
        is_item_list = top.kind == "group" or self.is_object_literal(top)
        if is_item_list and not self.declares_class(top.header) and "lambda" not in top.header:
            top.forget_header()
        top.last_boolean, top.open_ternaries, top.ternary_line = None, 0, None
        top.note(text, self.line)

    def is_object_literal(self, frame):
        """False inside `Map<string, number>`, whose comma separates types."""
        return self.lang == "js" and frame.kind == "plain" and frame.header.count("<") <= frame.header.count(">")

    def declares_class(self, header):
        """`Foo::class` only names one."""
        return any(word == "class" and header[index - 1:index] != ["::"] for index, word in enumerate(header))

    def end_statement(self, _):
        self.end_arrows()
        is_go_header = self.lang == "go" and CONTROL["go"] & set(self.top.header)
        if is_go_header:
            self.top.note(";", self.line)
        else:
            self.top.forget_header()

    def colon(self, text):
        top = self.top
        if self.lang == "py" and "lambda" in top.header:
            start = len(top.header) - 1 - top.header[::-1].index("lambda")
            self.open_function("arrow", start)
        else:
            self.word(text)

    def arrow(self, text):
        top = self.top
        start = self.arrow_start(top.header)
        if start is None:
            self.word(text)
        elif self.following == "{":
            top.note(text, self.line)
        else:
            self.open_function("arrow", start)

    def arrow_start(self, header):
        """Index where the signature of the arrow function begins, None if `=>` is not one."""
        if self.lang == "php":
            return len(header) - 1 - header[::-1].index("fn") if "fn" in header else None
        if self.lang != "js" or not header:
            return None
        open_types = 0
        for index in range(len(header) - 1, -1, -1):
            open_types += (header[index] == ">") - (header[index] == "<")
            if header[index] == "()" and open_types == 0:
                return index - 1 if header[index - 1:index] == ["async"] else index
            if header[index] in ("=", ",") and open_types == 0:
                break
        return len(header) - 1

    def open_block(self, text):
        self.count_item(text)
        top = self.top
        if self.is_type_or_literal(top.header):
            self.stack.append(Frame("type", top, self.line))
            return
        kind, start = self.classify(top.header)
        if kind == "function":
            self.open_function("block", start)
            return
        frame = Frame(kind, top, self.line)
        if kind in ("control", "else"):
            frame.depth += 1
            self.note_depth(frame)
        if top.unit and kind != "plain":
            top.unit.complexity += 1 + (top.depth if kind == "control" else 0)
        if kind == "plain":
            # An object, a class, JSX: what it holds is a part with its own name.
            frame.arrow_line = None
            frame.owner = self.class_name(top.header) or frame.owner
        self.stack.append(frame)

    def close_block(self, _):
        self.end_arrows()
        while len(self.stack) > 1 and self.top.kind == "group":
            self.pop()
        closed = self.pop() if len(self.stack) > 1 else None
        if closed and closed.kind == "type":
            self.top.note("{}", self.line)
        else:
            open_ternaries, ternary_line = self.top.open_ternaries, self.top.ternary_line
            self.top.forget_header()
            if closed and closed.kind == "plain":       # `a ? {…} : b ? {…} : {…}` goes on
                self.top.open_ternaries, self.top.ternary_line = open_ternaries, ternary_line

    # -- what a `{` opens

    def is_type_or_literal(self, header):
        """True for the braces inside a header: they do not open the body it announces."""
        if self.lang == "go":
            is_type = self.previous in ("interface", "struct")
            if not CONTROL["go"] & set(header):
                return is_type and "func" in header
            return is_type or bool(GO_LITERAL.search(" ".join(header)))
        if self.lang != "js" or "()" not in header or {"case", "?"} & set(header):
            return False
        after_signature = header[len(header) - header[::-1].index("()"):]
        return after_signature[:1] == [":"] and self.previous in (":", "<", "|", "&")

    def class_name(self, header):
        following = header[header.index("class") + 1:] if "class" in header else []
        return following[0] if following and WORD.match(following[0]) and following[0] not in KEYWORDS else None

    def classify(self, header):
        """Return (kind, index in the header where the construct starts)."""
        if header[-1:] == ["=>"]:
            start = self.arrow_start(header[:-1])
            return ("plain", None) if start is None else ("function", start)
        keyword = self.last_keyword(header)
        if keyword is not None:
            tail = header[keyword:]
            if tail[0] == FUNCTION_WORD[self.lang]:
                return "function", keyword
            if self.is_control_header(tail):
                return self.control_kind(header, keyword), keyword
        if self.lang == "js" and "class" not in header and self.js_method_start(header) is not None:
            return "function", self.js_method_start(header)
        return "plain", None

    def last_keyword(self, header):
        wanted = CONTROL[self.lang] | ELSE_WORDS | {FUNCTION_WORD[self.lang]}
        for index in range(len(header) - 1, -1, -1):
            # After a parameter list, `func` is the type of the result: the function started before.
            is_result_type = header[index] == "func" and header[index - 1:index] == ["()"]
            is_member = header[index - 1:index] in (["."], ["->"], ["::"])
            if header[index] in wanted and not is_member and not is_result_type:
                return index
        return None

    def is_control_header(self, tail):
        if self.lang in ("go", "py"):
            return True
        rest = [word for word in tail[1:] if word != "await"]
        return rest in ([], ["()"])

    def control_kind(self, header, keyword):
        if header[keyword] in ELSE_WORDS or header[keyword - 1:keyword] == ["else"]:
            return "else"
        # Go's error check reads as one line: it costs one, and is not a level.
        condition = header[len(header) - header[::-1].index(";"):] if ";" in header else header[keyword + 1:]
        return "guard" if header[keyword:keyword + 1] + condition == GO_GUARD else "control"

    def js_method_start(self, header):
        if "()" not in header:
            return None
        group = len(header) - 1 - header[::-1].index("()")
        return_type = header[group + 1:]
        name = header[group - 1] if group else ""
        is_typed = not return_type or (return_type[0] == ":" and "=" not in return_type)
        if is_typed and WORD.match(name) and name not in NOT_A_METHOD:
            return group - 1
        return None

    def declared_name(self, top, start):
        """Name of the function whose signature starts at `start`: declared, or assigned to."""
        tail = top.header[start:]
        if tail[0] == FUNCTION_WORD[self.lang]:
            declared = self.name_after_keyword(top, start)
            if declared:
                return declared
        elif self.lang == "js" and WORD.match(tail[0]) and tail[0] != "async" and tail[1:2] == ["()"] \
                and "=>" not in tail:
            return tail[0]
        before = [word for word in top.header[:start] if word not in ("async", "static")]
        is_assigned = top.kind != "group" and before[-1:] in (["="], [":="])
        if is_assigned and len(before) > 1 and WORD.match(before[-2]):
            return before[-2]
        return None

    def name_after_keyword(self, top, start):
        tail = [word for word in top.header[start + 1:] if word not in ("*", "&")]
        receiver = self.receiver_at(top, start)
        if receiver:
            return f"{receiver.last_word}.{tail[1]}"
        if tail and WORD.match(tail[0]):
            return tail[0]
        return None

    def receiver_at(self, top, start):
        """The `(r *Type)` group of a Go method, None for anything else."""
        tail = top.header[start:]
        is_method = self.lang == "go" and tail[:2] == ["func", "()"] and tail[3:4] in (["()"], ["[]"])
        return [group for at, group in top.groups if at > start][0] if is_method else None

    def params_at(self, top, start):
        """Number of parameters of the signature that starts at `start` in the header."""
        groups = [group for at, group in top.groups if at >= start]
        if self.receiver_at(top, start):
            groups = groups[1:]
        if not groups:
            return 1
        params = groups[0]
        return params.items - int(params.first_word in ("self", "cls", "ctx"))

    # -- functions

    def open_function(self, body, start):
        """Open a function whose body is a block or, for "arrow", one expression."""
        top = self.top
        name = self.declared_name(top, start)
        frame = Frame("arrow" if body == "arrow" else "lambda", top, self.line)
        if name:
            frame.kind = "arrow-unit" if body == "arrow" else "unit"
            if top.owner and top.unit is None and "." not in name:
                name = f"{top.owner}.{name}"
            frame.unit = Unit(name, top.header_lines[start], self.params_at(top, start), top.unit)
            frame.depth, frame.arrow_line = 0, None
            receiver = self.receiver_at(top, start)
            frame.unit.receiver = receiver.first_word if receiver else None
            self.units.append(frame.unit)
        else:
            self.note_anonymous(frame, top, start)
        if body == "arrow":
            top.fold(start, "<function>")
        self.stack.append(frame)

    def note_anonymous(self, frame, top, start):
        is_currying = top.kind == "arrow" and start == 0
        if top.arrow_line is not None and not is_currying:
            frame.nested_in = top.arrow_line
        before = top.header[:start]
        around = self.stack[-2].header if top.kind == "group" else []
        is_returned = before[-1:] == ["return"]
        frame.is_wrapper = is_returned or "Promise" in around[-4:] or self.params_at(top, start) == 0
        if frame.kind == "arrow":
            starts_here = None if frame.is_wrapper else self.line
            frame.arrow_line = top.arrow_line if top.arrow_line is not None else starts_here
            return
        frame.arrow_line, frame.is_fresh = None, True
        # `return wrap(func() {` and `go func() {` add braces, not a decision to keep in mind.
        caller = self.stack[-2] if top.kind == "group" else None
        if not is_returned and before[-1:] not in (["go"], ["defer"]) and not self.is_returned_call(caller):
            frame.depth += 1
            self.note_depth(frame)

    def is_returned_call(self, frame):
        """True for `return some.call(`, whatever statements the header still holds before it."""
        if frame is None or "return" not in frame.header:
            return False
        header = frame.header
        start = len(header) - header[::-1].index("return")
        called = header[start:]
        if self.lang == "js" and any(self.follows_a_statement(frame, at) for at in range(start, len(header))):
            return False
        return all(WORD.match(word) or word in MEMBER_ACCESS or word in ("()", "[]") for word in called)

    def follows_a_statement(self, frame, at):
        """True when the line break before this word ends a statement written without `;`."""
        is_new_line = frame.header_lines[at] > frame.header_lines[at - 1]
        return is_new_line and bool(WORD.match(frame.header[at]) and ENDS_EXPRESSION.search(frame.header[at - 1]))

    def note_nested(self, frame, calls):
        """Record an anonymous function inside a one-expression one.
        An inner function that only compares or reads a field (`x => x.id`) is left alone."""
        if frame.nested_in is not None and calls:
            self.nested_lambdas.append((frame.nested_in, frame.line, self.line))

    def note_call(self):
        is_member = self.top.header[-2:-1] and self.top.header[-2] in MEMBER_ACCESS
        is_name = WORD.match(self.previous) and (is_member or self.previous not in KEYWORDS)
        is_call = is_name or self.previous in (")", "]")
        for frame in reversed(self.stack):
            if frame.kind in ("arrow", "lambda") and is_call:
                frame.calls = True
                return
            if frame.kind != "group":
                return

    def note_depth(self, frame):
        if frame.unit:
            frame.unit.depth = max(frame.unit.depth, frame.depth)

    def end_arrows(self):
        while self.top.kind in ("arrow", "arrow-unit"):
            self.pop()

    def pop(self):
        frame = self.stack.pop()
        if frame.kind in ("arrow", "lambda"):
            # Several statements always count, one expression only when it calls something.
            is_block = frame.kind == "lambda" and not frame.is_one_return
            self.note_nested(frame, is_block or frame.calls)
        if frame.kind in ("unit", "arrow-unit"):
            unit = frame.unit
            unit.end = self.line
            if unit.parent:
                unit.parent.inner_lines += unit.end - unit.line + 1
        return frame


# ---- what a simplification gave

def balance_lines(old_units, new_units):
    """Totals over every edited function, never one by one: nobody can say which piece of a split
    function comes from where. Functions and lines are always shown next to complexity, because
    splitting for the sake of the number makes them go up."""
    old_units = [unit for unit in old_units if not unit.is_test]
    new_units = [unit for unit in new_units if not unit.is_test]
    unchanged = {unit: earlier for unit, earlier in paired_units(old_units, new_units)
                 if earlier and earlier.body == unit.body}
    old = Totals(set(old_units) - set(unchanged.values()))
    new = Totals(set(new_units) - set(unchanged))
    if not old.functions:
        return ["rien à comparer (code neuf)" if new.functions else "aucune fonction retouchée"]
    lines = [f"fonctions retouchées {old.functions} → {new.functions} · lignes {old.lines} → {new.lines} · "
             f"complexité max {old.worst} → {new.worst} · somme {old.complexity} → {new.complexity} · "
             f"plus longue {old.longest} → {new.longest}"]
    # Not the lines: a function taken out always adds its signature and braces.
    if new.functions > old.functions and new.complexity >= old.complexity:
        lines.append(f"découpé, pas simplifié : {new.functions - old.functions} fonction(s) de plus et une "
                     "complexité totale qui ne baisse pas. Que peut-on supprimer ?")
    return lines


class Totals:
    def __init__(self, units):
        lengths = {unit: unit.measures()["long-function"] for unit in units}
        self.functions, self.lines = len(units), sum(lengths.values())
        self.complexity = sum(unit.complexity for unit in units)
        self.worst = max((unit.complexity for unit in units), default=0)
        longest = max(units, key=lambda unit: (lengths[unit], unit.name), default=None)
        self.longest = f"{lengths[longest]} {longest.name}()" if longest else "0"


# ---- waivers, project limits and the report

class Store:
    """Waivers and limits of one repository, kept outside it."""

    def __init__(self, path, repo):
        self.path = path
        common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common is None:
            raise Refused(f"{repo!r} is not a git repository")
        self.key = common
        self.everything = {}
        if os.path.exists(path):
            self.everything = self.load()
        mine = self.everything.setdefault(self.key, {})
        self.waivers = mine.setdefault("waivers", {})
        self.limits = mine.setdefault("limits", {})

    def load(self):
        with open(self.path, encoding="utf-8") as stored:
            try:
                return json.load(stored)
            except ValueError as error:
                raise Refused(f"{self.path} is not valid JSON: {error}") from error

    def save(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as stored:
            json.dump(self.everything, stored, ensure_ascii=False, indent=1, sort_keys=True)

    def effective_limits(self):
        limits = {rule: default for rule, (_, default, _) in RULES.items()}
        limits.update({rule: value for rule, value in self.limits.items() if rule in RULES})
        return limits

    def limits_line(self):
        changed = [f"{rule}={'off' if value is None else value}"
                   for rule, value in sorted(self.limits.items()) if rule in RULES]
        if not changed:
            return ""
        return f"seuils du projet ({self.limits.get('source', 'source non dite')}) : {', '.join(changed)}"


class Report:
    def __init__(self, store, change, before, after):
        self.store, self.change, self.before, self.after = store, change, before, after
        self.limits = store.effective_limits()
        self.remaining, self.balance = still_over(before, after), []
        self.blocking, self.waived, self.signals, self.in_tests, self.expired = [], [], [], [], []

    def add(self, findings):
        for finding in findings:
            if finding.is_test:
                self.in_tests.append(finding)
            elif finding.level == SIGNAL:
                self.signals.append(finding)
            elif finding.ident in self.store.waivers:
                self.waived.append(finding)
            else:
                self.blocking.append(finding)

    def note_expired(self, idents):
        """Say which waiver a blocking finding had before its code changed. Nothing is deleted:
        the same waiver may still hold on another target."""
        for ident, waiver in sorted(self.store.waivers.items()):
            place = (waiver["rule"], waiver["path"], waiver.get("unit"))
            if ident not in idents and place in {(found.rule, found.path, found.unit) for found in self.blocking}:
                self.expired.append((ident, waiver))

    def status(self):
        unread = len(self.change.unread)
        if self.change.is_empty:
            return "lisible: rien à mesurer (aucun changement sur cette cible ; branche commitée : --base <ref>)"
        if not self.change.read:
            return f"lisible: non mesuré ({unread} fichier(s) de code dans un langage non lu)" if unread \
                else "lisible: rien à mesurer (aucun fichier de code à lire)"
        parts = [f"lisible: {'BLOQUÉ' if self.blocking else 'ok'}", f"{len(self.blocking)} bloquant(s)",
                 f"{len(self.waived)} dérogation(s)", f"{len(self.signals)} à regarder",
                 f"{len(self.in_tests)} dans les tests (jamais bloquants)", f"{len(self.change.read)} fichier(s) lu(s)"]
        if self.remaining:
            edited = {(finding.path, finding.line) for finding, _ in self.remaining}
            parts.append(f"{len(edited)} retouchée(s) encore au-dessus d'un plafond")
        parts += [f"{unread} non lu(s)"] if unread else []
        parts += [f"{len(self.change.ignored)} ignoré(s)"] if self.change.ignored else []
        parts += [self.store.limits_line()] if self.store.limits_line() else []
        return " · ".join(parts)

    def render(self, with_tests=False):
        lines = [self.show("BLOQUE ", finding) for finding in self.blocking]
        for finding in self.waived:
            reason = self.store.waivers[finding.ident]["reason"]
            lines.append(f"DEROGE  {finding.ident} {finding.path}:{finding.line} [{finding.rule}] raison : {reason}")
        for ident, waiver in self.expired:
            lines.append(f"PERIMEE {ident} {waiver['path']} [{waiver['rule']}] le code a changé, la dérogation "
                         f"tombe (raison donnée : {waiver['reason']})")
        lines += [self.show("SIGNALE", finding) for finding in self.signals]
        if with_tests:
            lines += [self.show("TEST   ", finding) for finding in self.in_tests]
        for finding, old_value in self.remaining:
            lines.append(f"RESTE   {finding.path}:{finding.line} {finding.unit}() [{finding.rule}] {finding.value} "
                         f"(max {self.limits[finding.rule]}), était {old_value} : ancien code, ne bloque pas")
        lines += [f"BILAN   {line}" for line in self.balance]
        if len(self.waived) >= MANY_WAIVERS:
            lines.append(f"ATTENTION {len(self.waived)} dérogations : c'est beaucoup, les faire valider par "
                         "l'humain avant de livrer")
        for label, paths in (("NON LU ", self.change.unread), ("IGNORE ", self.change.ignored)):
            if paths:
                lines.append(f"{label} {len(paths)} fichier(s) : {', '.join(paths[:3])}{' …' if paths[3:] else ''}")
        if self.blocking:
            command = " ".join(["readable.py waive <id>", self.change.target]).strip()
            lines.append("Corriger la conception, ou déroger si un humain lit ce code sans effort : "
                         f"{command} --reason \"…\"")
        lines.append(self.status())
        return "\n".join(lines)

    def show(self, label, finding):
        where = f"{finding.path}:{finding.line}"
        if finding.unit:
            where += f" {finding.unit}()"
        return f"{label} {finding.ident} {where} [{finding.rule}] {finding.advice(self.limits)}"

    def as_json(self):
        listed = {"blocking": self.blocking, "waived": self.waived, "signals": self.signals, "tests": self.in_tests}
        result = {name: [finding.as_json(self.limits) for finding in findings] for name, findings in listed.items()}
        for entry in result["waived"]:
            entry["reason"] = self.store.waivers[entry["id"]]["reason"]
        result["expired"] = [{"id": ident, **waiver} for ident, waiver in self.expired]
        result["remaining"] = [{"rule": finding.rule, "path": finding.path, "line": finding.line, "unit": finding.unit,
                                "value": finding.value, "was": old_value} for finding, old_value in self.remaining]
        result["balance"] = self.balance
        result.update(read=self.change.read, unread=self.change.unread, is_empty=self.change.is_empty)
        result["status"] = self.status()
        return result


if __name__ == "__main__":
    sys.exit(main())
