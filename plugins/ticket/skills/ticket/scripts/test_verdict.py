import json
import os
import subprocess
import sys
import tempfile
import unittest

import verdict

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "verdict.py")


def readable_report(blocking=0, waived=0, is_empty=False, read=("a.php",), unread=()):
    return {"read": list(read), "unread": list(unread), "blocking": [{}] * blocking, "waived": [{}] * waived, "is_empty": is_empty, "status": "lisible: ok"}


def facts(**changes):
    base = {
        "gate": "vérifié",
        "proofs": {"test rouge": ["vérifié", "go test -run TestX"],
                   "mutation": ["vérifié", "mutate.py spec.json"],
                   "parcours réel": ["vérifié", "login then export"]},
        "review": {"done": True, "closed": True, "open": 0, "settled": 0, "uncovered": 0},
        "readability": readable_report(),
        "launch": {"commit": "conditionnel", "push": True},
        "stacked": False,
    }
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = {**base[key], **value}
        else:
            base[key] = value
    return base


class VerdictTest(unittest.TestCase):
    def test_cases_of_the_skill(self):
        cases = [
            ("all green", facts(), "prêt", "faire", "faire", "sortir"),
            ("trivial label: proofs not applicable",
             facts(proofs={"test rouge": ["non applicable", "libellé"],
                           "parcours réel": ["non applicable", "trivial"]}),
             "prêt", "faire", "faire", "sortir"),
            ("partial real path is non fait",
             facts(proofs={"parcours réel": ["non fait", "sans VPN"]}),
             "prêt sous réserve", "demander", "non", "garder"),
            ("red e2e beats a green gate",
             facts(proofs={"e2e": ["échoué", "npx playwright test"]}), "pas prêt", "s'arrêter", "non", "garder"),
            ("loop stopped on unreviewed delta",
             facts(review={"closed": False}), "pas prêt", "s'arrêter", "non", "garder"),
            ("important settled during the loop",
             facts(review={"settled": 1}), "prêt sous réserve", "demander", "non", "garder"),
            ("uncovered dimension", facts(review={"uncovered": 1}),
             "prêt sous réserve", "demander", "non", "garder"),
            ("no review at all", facts(review={"done": False}),
             "pas prêt", "s'arrêter", "non", "garder"),
            ("open blocker", facts(review={"open": 2}),
             "pas prêt", "s'arrêter", "non", "garder"),
            ("failed and not done: failed wins",
             facts(proofs={"e2e": ["échoué", "npx playwright test"], "webkit": ["non fait", "pas de Mac"]}),
             "pas prêt", "s'arrêter", "non", "garder"),
        ]
        for name, given, want_verdict, want_commit, want_push, want_draft in cases:
            with self.subTest(name):
                got = verdict.decide(given)
                self.assertEqual(
                    (got["verdict"], got["commit"], got["push"], got["draft"]),
                    (want_verdict, want_commit, want_push, want_draft))

    def test_grants(self):
        cases = [
            # (verdict facts, grant, push granted, stacked) -> commit, push, draft
            (facts(), "aucun", True, False, ("demander", "non", "proposer")),
            (facts(), "conditionnel", False, False, ("faire", "demander", "proposer")),
            (facts(), "sans condition", True, True, ("faire", "faire", "garder")),
            (facts(proofs={"e2e": ["non fait", "x"]}), "sans condition", True, False,
             ("faire", "faire", "garder")),
            (facts(gate="échoué"), "sans condition", True, False, ("s'arrêter", "non", "garder")),
            (facts(gate="échoué"), "aucun", True, False, ("s'arrêter", "non", "garder")),
        ]
        for given, grant, push, stacked, want in cases:
            with self.subTest(grant=grant, push=push, stacked=stacked):
                given = {**given, "launch": {"commit": grant, "push": push}, "stacked": stacked}
                got = verdict.decide(given)
                self.assertEqual((got["commit"], got["push"], got["draft"]), want)

    def test_refuses_malformed_input(self):
        for name, given in [
            ("unknown status", facts(proofs={"e2e": ["partiel", "x"]})),
            ("non fait without reason", facts(proofs={"e2e": ["non fait", " "]})),
            ("unknown grant", facts(launch={"commit": "oui"})),
            ("gate non applicable", facts(gate="non applicable")),
            ("non applicable without reason", facts(proofs={"e2e": ["non applicable", ""]})),
            ("reason not text", facts(proofs={"e2e": ["non fait", None]})),
            ("no proof listed", {**facts(), "proofs": {}}),
            ("proofs not an object", facts(proofs=[])),
            ("false as text", facts(review={"done": "false"})),
            ("push as text", facts(launch={"push": "false"})),
            ("negative count", facts(review={"open": -1})),
            ("bool as count", facts(review={"open": True})),
            ("verified without its command", facts(proofs={"e2e": ["vérifié", ""]})),
            ("closed as text", facts(review={"closed": "false"})),
            ("stacked null", facts(stacked=None)),
            ("settled empty text", facts(review={"settled": ""})),
            ("uncovered null", facts(review={"uncovered": None})),
            ("stacked missing", {k: v for k, v in facts().items() if k != "stacked"}),
            ("readability missing", {k: v for k, v in facts().items() if k != "readability"}),
        ]:
            with self.subTest(name), self.assertRaises((verdict.BadInput, KeyError)):
                verdict.decide(given)

    def test_readability_comes_from_the_script_counts(self):
        for name, given, verdict_word, reasons in [
            ("a blocker without waiver", readable_report(blocking=2), "pas prêt",
             ["2 point(s) de lisibilité bloquant(s) sans dérogation"]),
            ("two waivers are only reported", readable_report(waived=2), "prêt", []),
            ("three waivers need a human", readable_report(waived=3), "prêt sous réserve",
             ["3 dérogations de lisibilité à faire valider"]),
            ("only a language it does not read", readable_report(read=(), unread=("a.java",)), "prêt sous réserve",
             ["lisibilité non mesurée : langage que le script ne lit pas, juger à la lecture"]),
            ("nothing on the target", readable_report(is_empty=True), "prêt sous réserve",
             ["lisibilité non mesurée : aucun changement sur la cible, donner `base`"]),
            ("script not installed", "non fait", "prêt sous réserve", ["lisibilité non mesurée"]),
        ]:
            with self.subTest(name):
                got = verdict.decide({**facts(), "readability": given})
                self.assertEqual((got["verdict"], got["reasons"]), (verdict_word, reasons))

    def test_the_script_is_run_from_here(self):
        """The counts come from a run on the target, never from what the caller says it saw."""
        with tempfile.TemporaryDirectory() as folder:
            script = os.path.join(folder, "readable.py")
            with open(script, "w", encoding="utf-8") as target:
                target.write("import json, sys\nassert sys.argv[1:] == ['check', '--json', '--repo', '/repo', '--base', 'main']\n"
                             "print(json.dumps({'blocking': [{}], 'waived': [], 'read': ['a'], 'unread': [], 'is_empty': False, 'status': 'lisible: BLOQUÉ'}))\n"
                             "sys.exit(1)\n")
            given = {"script": script, "repo": "/repo", "base": "main"}
            decided = self.run_command({**facts(), "readability": given})
            self.assertEqual((decided["verdict"], decided["lisible"]), ("pas prêt", "lisible: BLOQUÉ"))
            for name, wrong in [("counts copied by hand", {"blocking": 0, "waived": 0}), ("a sentence", "ok"),
                                ("no such script", {"script": "/none", "repo": "/repo"}),
                                ("a target it refuses", {"script": script, "repo": "/other"})]:
                with self.subTest(name), self.assertRaises(verdict.BadInput):
                    verdict.measure_readability(wrong)

    def run_command(self, given):
        done = subprocess.run([sys.executable, "-B", SCRIPT], input=json.dumps(given), capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_reasons_name_what_holds_the_verdict(self):
        got = verdict.decide(facts(gate="non fait", review={"open": 2}))
        self.assertEqual(got["reasons"], ["gate non fait", "2 bloquant(s) ou important(s) ouvert(s)"])
        got = verdict.decide(facts(proofs={"parcours réel : reste": ["non fait", "sans VPN"]}))
        self.assertEqual(got["reasons"], ["parcours réel : reste non fait"])
        got = verdict.decide(facts(proofs={"e2e": ["échoué", "npx playwright test"]}))
        self.assertEqual(got["reasons"], ["e2e échoué"])

    def test_command_line(self):
        ok = subprocess.run([sys.executable, "-B", SCRIPT], input=json.dumps({**facts(), "readability": "non fait"}),
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(json.loads(ok.stdout)["verdict"], "prêt sous réserve")
        twice = json.dumps(facts()).replace(
            '"proofs": {', '"proofs": {"parcours réel": ["non fait", "x"], ', 1)
        for name, given in [("empty", "{}"), ("same proof twice", twice), ("list", "[]"),
                            ("null", "null"), ("not json", "oops"), ("nothing", ""),
                            ("deep", "[" * 200000), ("lone surrogate",
                             json.dumps(facts(proofs={"a\ud800": ["échoué", "x"]}))),
                            ("reason null", json.dumps(facts(proofs={"e2e": ["non fait", None]})))]:
            with self.subTest(name):
                bad = subprocess.run([sys.executable, "-B", SCRIPT], input=given,
                                     capture_output=True, text=True)
                self.assertEqual(bad.returncode, 2, bad.stderr)


if __name__ == "__main__":
    unittest.main()
