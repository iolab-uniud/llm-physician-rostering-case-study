"""The life of the rules in each period, from the workspace's log: proposed, revised (proposed
again under the same id), approved, disabled; how often the type checker sent a text back
before it was saved; how long from the first proposal to the approval.

Usage: uv run scripts/rules.py            # per period, tab-separated
       uv run scripts/rules.py --rules    # one row per rule
       uv run scripts/rules.py --macros   # LaTeX macros
       uv run scripts/rules.py --latex    # the table of the translation's accuracy

Why each rule was revised is read by hand from the conversation and written in
revision-causes.yaml; the script checks that every revised rule has its cause. A text the
server sent back before saving it is a type error (the type checker) or a data error (the
data checks, such as an exception on a pre-assigned duty). The decisions quoted come from
quotes.py, one session per period.

Rules only: the data changes (data-<n>) and the definitions saved with the rules (macros and
sets, whose names have no dot: can_do, ward_doctors) are counted apart. A rule approved in a
package counts as approved when the package is.
"""

import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import quotes
import yaml
from common import ROOT, define, is_error, read_log

CAUSES_FILE = Path(__file__).with_name("revision-causes.yaml")
CAUSES = ("question", "ambiguous", "addition", "conflict", "llm_error")
LABEL_TABLE = "tab:translation"

LISTED = {"propose_rules": r"Saved as proposed: (.+?)\.(?=\s|$)",
          "approve_rules": r"Active: (.+?)\.(?=\s|$)",
          "approve_package": r"Approved: (.+?)\.(?=\s|$)",
          "disable_rules": r"Disabled: (.+?)\.(?=\s|$)"}


def ids_in(tool: str, result: str) -> list[str]:
    found = re.search(LISTED[tool], result) if tool in LISTED else None
    return [x.strip() for x in found.group(1).split(",")] if found else []


def periods() -> dict[str, dict]:
    out = defaultdict(lambda: {"rules": defaultdict(lambda: {"proposed": [], "approved": None,
                                                              "disabled": None}),
                               "data_proposed": 0, "data_approved": 0, "type_errors": 0,
                               "data_errors": 0,
                               "texts_checked": 0, "priorities": 0})
    for e in read_log():
        p, tool, result = out[e["period"]], e["tool"], e["result"]
        when = datetime.fromisoformat(e["time"])
        if tool in ("check_rules", "propose_rules"):
            p["texts_checked"] += 1
            if "type checker" in result.lower():
                p["type_errors"] += 1
            elif is_error(result):
                p["data_errors"] += 1
        if tool == "set_rule_priority" and not is_error(result):
            p["priorities"] += 1
        for rid in ids_in(tool, result):
            if rid.startswith("data-"):
                p["data_approved" if tool != "propose_rules" else "data_proposed"] += 1
                continue
            r = p["rules"][rid]
            if tool == "propose_rules":
                r["proposed"].append(when)
            elif tool == "disable_rules":
                r["disabled"] = when
            elif r["approved"] is None:
                r["approved"] = when
        if tool in ("add_table_row", "add_table_rows", "remove_table_rows",
                    "modify_table_row") and not is_error(result):
            p["data_proposed"] += len(e["args"].get("rows") or [None])
    return dict(sorted(out.items()))


def is_rule(rid: str) -> bool:
    return "." in rid  # unit.…, month.…, pre.…; a definition's name has no dot


def summary(p: dict) -> dict:
    definitions = sum(not is_rule(k) for k in p["rules"])
    rules = {k: r for k, r in p["rules"].items() if is_rule(k)}
    proposed = {k: r for k, r in rules.items() if r["proposed"]}
    waits = [(r["approved"] - r["proposed"][0]).total_seconds() / 60
             for r in proposed.values() if r["approved"] and r["approved"] >= r["proposed"][0]]
    return {"proposed": len(proposed),
            "revised": sum(len(r["proposed"]) > 1 for r in proposed.values()),
            "proposals": sum(len(r["proposed"]) for r in proposed.values()),
            "approved": sum(r["approved"] is not None for r in proposed.values()),
            "approved_inherited": sum(r["approved"] is not None and not r["proposed"]
                                      for r in rules.values()),
            "disabled": sum(r["disabled"] is not None for r in rules.values()),
            "never_approved": sum(r["approved"] is None for r in proposed.values()),
            "definitions": definitions,
            "minutes_to_approval": round(statistics.median(waits), 1) if waits else None,
            "texts_checked": p["texts_checked"], "type_errors": p["type_errors"],
            "data_errors": p["data_errors"],
            "priorities": p["priorities"], "data_proposed": p["data_proposed"],
            "data_approved": p["data_approved"]}


def causes(data: dict) -> dict[str, Counter]:
    """Period -> revised rules by cause (revision-causes.yaml), checked against the log: every
    revised rule has one cause, and every rule listed was revised."""
    described = yaml.safe_load(CAUSES_FILE.read_text(encoding="utf-8"))["periods"]
    out = {}
    for month, p in data.items():
        revised = {k for k, r in p["rules"].items() if is_rule(k) and len(r["proposed"]) > 1}
        entry = described.get(month, {"revisions": []})
        listed = {}
        messages = (quotes.load_conversation(ROOT / Path(entry["conversation"]).parent)["messages"]
                    if entry["revisions"] else [])
        for rev in entry["revisions"]:
            # the messages cited must be the planner's and the LLM's
            if messages[rev["planner"]]["role"] != "user" or messages[rev["llm"]]["role"] != "assistant":
                raise SystemExit(f"{CAUSES_FILE.name}, {month}: messages {rev['planner']}/"
                                 f"{rev['llm']} are not the planner's and the LLM's")
            if rev["cause"] not in CAUSES:
                raise SystemExit(f"{CAUSES_FILE.name}: unknown cause {rev['cause']!r}")
            for rid in rev["rules"]:
                listed[rid] = rev["cause"]
        if set(listed) != revised:
            raise SystemExit(f"{CAUSES_FILE.name}, {month}: revised without a cause "
                             f"{sorted(revised - set(listed))}, listed but not revised "
                             f"{sorted(set(listed) - revised)}")
        out[month] = Counter({c: 0 for c in CAUSES}) + Counter(listed.values())
        out[month].update({c: 0 for c in CAUSES})  # keep the zeros
    return out


def quoted_by_period() -> dict[str, dict]:
    """Period -> the summary of quotes.py for the session of that period."""
    described = yaml.safe_load(CAUSES_FILE.read_text(encoding="utf-8"))["periods"]
    return {month: quotes.summary(quotes.decisions(ROOT / Path(e["conversation"]).parent))
            for month, e in described.items()}


def print_latex(data: dict) -> None:
    by_cause = causes(data)
    quoted = quoted_by_period()
    print("% Generated by scripts/rules.py --latex: do not edit by hand.")
    print("\\begin{table}[t]")
    print("\\centering")
    print("\\caption{Translation into RRL: rules proposed, rules proposed again by cause, "
          "texts sent back before saving, and decisions quoted from the planner.}")
    print(f"\\label{{{LABEL_TABLE}}}")
    print("\\tablesize")
    print("\\begin{tabular}{@{}lrrrrrrrrr@{}}")
    print("\\toprule")
    print(" & & \\multicolumn{5}{c}{Revised, by cause} & \\multicolumn{2}{c}{Sent back} "
          "& \\\\")
    print("\\cmidrule(lr){3-7}\\cmidrule(lr){8-9}")
    print("Period & Proposed & Question & Ambiguous & Addition & Conflict & LLM error "
          "& Type & Data & Quoted \\\\")
    print("\\midrule")
    for month, p in data.items():
        s, c = summary(p), by_cause[month]
        q = quoted.get(month)
        name = datetime.strptime(month, "%Y-%m").strftime("%B")
        cells = [name, s["proposed"], *(c[k] for k in CAUSES), s["type_errors"],
                 s["data_errors"], f"{q['found']}/{q['decisions']}" if q else "--"]
        print(" & ".join(map(str, cells)) + " \\\\")
    print("\\bottomrule")
    print("\\end{tabular}")
    print("\\end{table}")


def main() -> None:
    data = periods()
    args = sys.argv[1:]
    if "--latex" in args:
        print_latex(data)
        return
    if "--rules" in args:
        print("period\trule\tproposals\tapproved\tdisabled")
        for month, p in data.items():
            for rid, r in sorted(p["rules"].items()):
                print("\t".join(map(str, (month, rid, len(r["proposed"]),
                                          r["approved"] is not None, r["disabled"] is not None))))
    elif "--macros" in args:
        print("% Generated by scripts/rules.py --macros: do not edit by hand.")
        for month, p in data.items():
            name = datetime.strptime(month, "%Y-%m").strftime("%B")
            for key, value in summary(p).items():
                if value is not None:
                    camel = "".join(w.capitalize() for w in key.split("_"))
                    define(f"Rules{camel}{name}", value)
        for month, counted in causes(data).items():
            name = datetime.strptime(month, "%Y-%m").strftime("%B")
            for cause in CAUSES:
                camel = "".join(w.capitalize() for w in cause.split("_"))
                define(f"RulesRevised{camel}{name}", counted[cause])
    else:
        rows = {month: summary(p) for month, p in data.items()}
        keys = list(next(iter(rows.values())))
        print("period\t" + "\t".join(keys))
        for month, s in rows.items():
            print(month + "\t" + "\t".join(str(s[k]) for k in keys))


if __name__ == "__main__":
    main()
