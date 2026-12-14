"""The size and time of the ASP programs of each period, as EunomIA logged them during the
session (workspace/log.jsonl, solver statistics from EunomIA 0.3.0a2): the feasibility and
checking programs of the last feasible check, the program of the last optimization and of
the diagnosis, and the diagnosis of each month as an example (the conflict search,
QuickXplain from the core, and the corrections, CAMUS). Times are of one run in the session.

Usage: uv run scripts/asp.py             # per period, tab-separated
       uv run scripts/asp.py --macros    # the values, as keys (values.sty)
       uv run scripts/asp.py --latex     # sizes of feasibility and optimization
       uv run scripts/asp.py --programs  # the four programs: atoms, time

The four programs share one metric: symbolic atoms after grounding, and the time from the
rules to the ground program (compile and ground, no search).
"""

import json
import sys
from datetime import datetime

from common import ROOT
from common import define as define_value


def define(name: str, value) -> None:
    define_value(name, value, topic=("Asp", "asp"))

LOG = ROOT / "workspace" / "log.jsonl"


def measure() -> dict:
    periods = from_log()
    if not periods:
        raise SystemExit("asp.py: the session log has no solver statistics")
    log = read_log()
    return {"periods": periods, "examples": examples_from_log(),
            "code": sorted({e["code"]["eunomia"] for e in log if "code" in e}),
            "clingo": sorted({e["code"]["clingo"] for e in log if "code" in e})}


def read_log() -> list[dict]:
    return [json.loads(line) for line in LOG.read_text().splitlines() if line.strip()] \
        if LOG.exists() else []


def from_log() -> dict:
    """The sizes of the programs of each period whose session logged them, in the shape of the
    grounding measure (only the fields the outputs use)."""
    out = {}
    for period in sorted({e.get("period") for e in read_log() if e.get("stats")} - {None}):
        log = [e for e in read_log() if e.get("period") == period and e.get("stats")]
        checks = [e for e in log if e["tool"] == "check_feasibility"
                  if e["result"].startswith("Feasible") and "check" in e["stats"]]
        optimizations = [e for e in log if e["tool"] == "optimize"]
        diagnoses = [e for e in log if e["tool"] == "diagnose"]
        if not (checks and optimizations):
            continue
        f, c = checks[-1]["stats"]["feasibility"], checks[-1]["stats"]["check"]
        o = optimizations[-1]["stats"]["optimization"]
        folder = ROOT / "workspace" / "periods" / period / "data"
        count = lambda name: len((folder / name).read_text().splitlines()) - 1  # noqa: E731
        p = {"pairs": count("doctors.csv") * count("activities.csv"),
             "feasibility": {"rrl_rules": f["rrl_rules"], "asp_rules": f["asp_rules"],
                             "atoms": f["atoms"], "rules": f["rules"],
                             "vars": f["variables"], "constraints": f["constraints"],
                             "ground": f["ground_s"], "solve": f["solve_s"]},
             "optimization": {"rrl_rules": o["rrl_rules"], "soft_rules": o["soft_rules"],
                              "symbolic_atoms": o["symbolic_atoms"], "build": o["ground_s"]},
             "programs": {"feasibility": {"atoms": f["symbolic_atoms"], "seconds": f["ground_s"]},
                          "optimization": {"atoms": o["symbolic_atoms"], "seconds": o["ground_s"]},
                          "checking": {"atoms": c["symbolic_atoms"], "seconds": c["ground_s"]}}}
        if diagnoses:
            d = diagnoses[-1]["stats"]["diagnosis"]
            p["programs"]["diagnosis"] = {"atoms": d["symbolic_atoms"], "seconds": d["ground_s"],
                                          "assumptions": d["assumptions"]}
        out[period] = p
    return out


def examples_from_log() -> list[dict]:
    """The diagnosis of each logged period as an example, in the one-stage shape of the
    grounding measure: assumptions and core of the conflict search (QuickXplain from the core),
    its solver calls, seconds and MUS sizes, and the corrections found (CAMUS)."""
    out = []
    for period in sorted({e.get("period") for e in read_log() if e.get("stats")} - {None}):
        diagnoses = [e for e in read_log() if e.get("period") == period
                     and e["tool"] == "diagnose" and e.get("stats")]
        if not diagnoses:
            continue
        d, f = diagnoses[-1]["stats"]["diagnosis"], diagnoses[-1]["stats"]["corrections"]
        out.append({"period": period, "assumptions": d["assumptions"],
                    "core": d["mus"][0]["core"],
                    "conflicts": {"calls": sum(x["calls"] for x in d["mus"]),
                                  "seconds": sum(x["seconds"] for x in d["mus"]),
                                  "sizes": [x["size"] for x in d["mus"]]},
                    "corrections": {"count": len(f["sizes"]), "calls": f["solve_calls"],
                                    "seconds": f["solve_s"]}})
    return out


def source(m: dict) -> str:
    """Where the numbers come from, for the header of an output."""
    return (f"From the session log: EunomIA {'/'.join(m['code'])}, "
            f"clingo {'/'.join(m['clingo'])}.")


def month(period: str) -> str:
    return datetime.strptime(period, "%Y-%m").strftime("%B")


def main() -> None:
    args = sys.argv[1:]
    m = measure()
    if "--macros" in args:
        print(f"% Generated by scripts/asp.py --macros: do not edit by hand. {source(m)}")
        for period, p in m["periods"].items():
            f, o, name = p["feasibility"], p["optimization"], month(period)
            define(f"AspPairs{name}", p["pairs"])
            define(f"AspGroundAtoms{name}", f["atoms"])
            define(f"AspGroundRules{name}", f["rules"])
            define(f"AspSolverVars{name}", f["vars"])
            define(f"AspSolverConstraints{name}", f["constraints"])
            define(f"AspRrlRules{name}", o["rrl_rules"])
            define(f"AspRrlHardRules{name}", f["rrl_rules"])
            define(f"AspRrlSoftRules{name}", o["soft_rules"])
            define(f"AspRules{name}", f["asp_rules"])
            define(f"AspGroundMs{name}", round(f["ground"] * 1000))
            define(f"AspSolveMs{name}", round(f["solve"] * 1000))
            define(f"AspOptAtoms{name}", o["symbolic_atoms"])
            define(f"AspOptBuildMs{name}", round(o["build"] * 1000))
            for key, prog in p["programs"].items():
                tag = "".join(w.capitalize() for w in key.split("_"))
                define(f"AspProg{tag}Atoms{name}", prog["atoms"])
                define(f"AspProg{tag}Ms{name}", round(prog["seconds"] * 1000))
                define(f"AspProg{tag}Seconds{name}", f"{prog['seconds']:.1f}")
                if "assumptions" in prog:
                    define(f"AspProg{tag}Assumptions{name}", prog["assumptions"])
        for ex in m.get("examples", []):
            name = month(ex["period"])
            c, f = ex["conflicts"], ex["corrections"]
            define(f"AspExAssumptions{name}", ex["assumptions"])
            define(f"AspExCore{name}", ex["core"])
            define(f"AspExDirectCalls{name}", c["calls"])
            define(f"AspExDirectSeconds{name}", f"{c['seconds']:.1f}")
            define(f"AspExDirectMus{name}", sum(c["sizes"]))
            define(f"AspExConflictsSeconds{name}", f"{c['seconds']:.1f}")
            define(f"AspExCorrections{name}", f["count"])
            define(f"AspExCorrectionsCalls{name}", f["calls"])
            define(f"AspExCorrectionsSeconds{name}", f"{f['seconds']:.1f}")
    elif "--programs" in args:
        periods = list(m["periods"])
        print(f"% Generated by scripts/asp.py --programs: do not edit by hand. {source(m)}")
        print("\\begin{tabular}{l" + "rr" * len(periods) + "}")
        print("\\toprule")
        print(" & " + " & ".join(f"\\multicolumn{{2}}{{c}}{{{month(p)}}}" for p in periods)
              + " \\\\")
        print("Program" + " & Atoms & Time (ms)" * len(periods) + " \\\\")
        print("\\midrule")
        # diagnosis: an assumption per instance of every hard rule, grounded once
        rows = [("Feasibility", "feasibility"), ("Diagnosis", "diagnosis"),
                ("Optimization", "optimization"), ("Checking", "checking")]
        for label, key in rows:
            cells = []
            for period in periods:
                prog = m["periods"][period]["programs"][key]
                cells += [f"{prog['atoms']:,}", f"{round(prog['seconds'] * 1000):,}"]
            print(label + " & " + " & ".join(cells) + " \\\\")
        print("\\bottomrule")
        print("\\end{tabular}")
    elif "--latex" in args:
        periods = list(m["periods"])
        print(f"% Generated by scripts/asp.py --latex: do not edit by hand. {source(m)}")
        print("\\begin{tabular}{l" + "r" * len(periods) + "}")
        print("\\toprule")
        print(" & " + " & ".join(month(p) for p in periods) + " \\\\")
        print("\\midrule")
        rows = [("Physician--activity pairs", lambda p: p["pairs"]),
                ("RRL rules (optimization)", lambda p: p["optimization"]["rrl_rules"]),
                ("of which hard (feasibility)", lambda p: p["feasibility"]["rrl_rules"]),
                ("ASP rules (non-ground)", lambda p: p["feasibility"]["asp_rules"]),
                ("Ground atoms", lambda p: p["feasibility"]["atoms"]),
                ("Ground rules", lambda p: p["feasibility"]["rules"]),
                ("Grounding (ms)", lambda p: round(p["feasibility"]["ground"] * 1000)),
                ("Feasibility search (ms)", lambda p: round(p["feasibility"]["solve"] * 1000)),
                ("Optimization: atoms", lambda p: p["optimization"]["symbolic_atoms"]),
                ("Optimization: build (ms)", lambda p: round(p["optimization"]["build"] * 1000))]
        for label, value in rows:
            print(label + " & " + " & ".join(f"{value(m['periods'][p]):,}" for p in periods) + " \\\\")
        print("\\bottomrule")
        print("\\end{tabular}")
    else:
        print(source(m))
        for period, p in m["periods"].items():
            f, o = p["feasibility"], p["optimization"]
            print(f"{period}\tpairs {p['pairs']}\tRRL rules {o['rrl_rules']} "
                  f"({f['rrl_rules']} hard)\tASP rules {f['asp_rules']}\tatoms {f['atoms']}\t"
                  f"ground rules {f['rules']}\t"
                  f"ground {f['ground']*1000:.0f} ms\tsolve {f['solve']*1000:.0f} ms\t"
                  f"optimization atoms {o['symbolic_atoms']}, build {o['build']*1000:.0f} ms")


if __name__ == "__main__":
    main()
