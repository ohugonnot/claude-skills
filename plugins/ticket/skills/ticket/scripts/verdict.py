#!/usr/bin/env python3
"""Deduce the verdict of a ticket and what it allows, from measured facts.

    python3 verdict.py < facts.json

Input, JSON (status words are the four of the skill's § 4):
    {
      "gate": "vérifié",                      # vérifié | échoué | non fait
      "proofs": {                             # every proof the § 3 asks for
        "test rouge": ["vérifié", "go test ./pkg -run TestX"],   # [status, command or reason]
        "parcours réel": ["non fait", "pas de VPN"]
      },
      "review": {
        "done": true,          # a reviewer, relaunch included, gave a report, even partial
        "closed": true,        # the stop contract was met (§ 3.9)
        "open": 0,             # blockers + importants neither fixed, settled nor routed
        "settled": 0,          # blockers + importants settled by the user and left as is, or routed
        "uncovered": 0         # dimensions or partial-report rests left uncovered, all rounds
      },
      "launch": {"commit": "conditionnel", "push": true},   # commit: aucun | conditionnel | sans condition
      "stacked": false         # the MR sits on another unmerged MR (its draft stays)
    }

Output, JSON: verdict, reasons, and the actions it allows:
    commit: faire | demander | s'arrêter      push: faire | demander | non
    draft:  sortir | proposer | garder
Exit 2 on a malformed input: a missing key, a word outside the lists, a wrong
type ("false" is not false), a negative count, an empty or duplicated proof, or a
proof without its command or reason. A doubt never grants.
"""
import json
import sys

STATUSES = {"vérifié", "échoué", "non fait", "non applicable"}
GATE_STATUSES = {"vérifié", "échoué", "non fait"}
COMMIT_GRANTS = {"aucun", "conditionnel", "sans condition"}


class BadInput(Exception):
    pass


def main():
    try:
        facts = json.load(sys.stdin, object_pairs_hook=refuse_duplicates)
        output = json.dumps(decide(facts), ensure_ascii=False, indent=2)
        output.encode("utf-8")  # a lone surrogate in a name fails here, not mid-print
    except KeyError as error:
        print(f"ERROR missing key {error}", file=sys.stderr)
        return 2
    except (BadInput, ValueError, TypeError, RecursionError) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2
    print(output)
    return 0


def refuse_duplicates(pairs):
    keys = [key for key, _ in pairs]
    for key in keys:
        if keys.count(key) > 1:
            raise BadInput(f"key {key!r} given twice: name each proof apart")
    return dict(pairs)


def decide(facts):
    verdict, reasons = deduce_verdict(facts)
    launch = facts["launch"]
    if launch["commit"] not in COMMIT_GRANTS:
        raise BadInput(f"launch.commit {launch['commit']!r} not in {sorted(COMMIT_GRANTS)}")
    commit = commit_action(verdict, launch["commit"])
    push = push_action(commit, flag(launch, "push"))
    draft = draft_action(verdict, push, flag(facts, "stacked"))
    return {"verdict": verdict, "reasons": reasons,
            "commit": commit, "push": push, "draft": draft}


def deduce_verdict(facts):
    gate = facts["gate"]
    if gate not in GATE_STATUSES:
        raise BadInput(f"gate {gate!r} not in {sorted(GATE_STATUSES)}")
    if not isinstance(facts["proofs"], dict) or not facts["proofs"]:
        raise BadInput("proofs must list every due proof, `non applicable` with a reason if need be")
    proofs = {}
    for name, entry in facts["proofs"].items():
        if not (isinstance(entry, list) and len(entry) == 2 and isinstance(entry[1], str)):
            raise BadInput(f"proof {name!r} must be [status, reason text]")
        status, reason = entry
        if status not in STATUSES:
            raise BadInput(f"proof {name!r}: status {status!r} not in {sorted(STATUSES)}")
        if not reason.strip():
            raise BadInput(f"proof {name!r} has no command or reason")
        proofs[name] = status
    review = facts["review"]
    done, closed = flag(review, "done"), flag(review, "closed")
    open_count, settled, uncovered = (count(review, key) for key in ("open", "settled", "uncovered"))

    blocking = []
    if gate != "vérifié":
        blocking.append(f"gate {gate}")
    blocking += [f"{name} échoué" for name, status in proofs.items() if status == "échoué"]
    if not done:
        blocking.append("revue non faite")
    if open_count:
        blocking.append(f"{open_count} bloquant(s) ou important(s) ouvert(s)")
    if not closed:
        blocking.append("boucle non close")
    if blocking:
        return "pas prêt", blocking

    reserves = [f"{name} non fait" for name, status in proofs.items() if status == "non fait"]
    if uncovered:
        reserves.append(f"{uncovered} dimension(s) ou reste(s) non couvert(s)")
    if settled:
        reserves.append(f"{settled} finding(s) tranché(s) ou routé(s)")
    if reserves:
        return "prêt sous réserve", reserves
    return "prêt", []


def flag(facts, key):
    value = facts[key]
    if type(value) is not bool:
        raise BadInput(f"{key} must be true or false, got {value!r}")
    return value


def count(facts, key):
    value = facts[key]
    if type(value) is not int or value < 0:
        raise BadInput(f"{key} must be a whole number >= 0, got {value!r}")
    return value


def commit_action(verdict, grant):
    if verdict == "pas prêt":
        return "s'arrêter"
    if grant == "aucun":
        return "demander"
    if grant == "conditionnel":
        return "faire" if verdict == "prêt" else "demander"
    return "faire"


def push_action(commit, push_granted):
    if commit != "faire":
        return "non"
    return "faire" if push_granted else "demander"


def draft_action(verdict, push, stacked):
    if verdict != "prêt" or stacked:
        return "garder"
    return "sortir" if push == "faire" else "proposer"


if __name__ == "__main__":
    sys.exit(main())
