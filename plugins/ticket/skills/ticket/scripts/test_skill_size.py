import os
import unittest

SKILL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "SKILL.md")
# Compaction keeps about the first 5,000 tokens of an invoked skill; senior-review
# measured a cut near 20,500 bytes. A ticket run is long, so it does compact. Not
# covered here: re-attached skills share one budget and the oldest can be dropped
# whole, which is why the guards also go into the session's task list.
COMPACTION_KEPT_BYTES = 19_000


class SkillSizeTest(unittest.TestCase):
    def test_guards_survive_compaction(self):
        with open(SKILL, "rb") as skill:
            text = skill.read()
        start = text.index("**Garde-fous".encode())
        end = text.index(b"\n\n", start)
        guards = text[start:end].decode()
        self.assertLessEqual(end, COMPACTION_KEPT_BYTES)
        for must in ("verdict.py", "reference/verdict.md", "`pas prêt` : rien n'est commité",
                     "Jamais de merge", "jamais de push chaîné", "gate du § 3.8",
                     "liste de tâches", "remise en draft"):
            self.assertIn(must, guards)


if __name__ == "__main__":
    unittest.main()
