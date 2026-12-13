"""Physicians, activities, absences and rules of each period of the unit.

Usage:
  uv run scripts/counts.py            # a summary per month
  uv run scripts/counts.py --latex    # the table of input data for the paper
  uv run scripts/counts.py --macros   # LaTeX macros with the same numbers, for the text
  uv run scripts/counts.py --batches [2026-10]   # the table of the rules entered, by batch

Everything is read from the state of the unit in `workspace/`, as Eunomia
saved it at the end of the second session:
- `unit.json`, `planner.rrl`, `objective.rrl`: the rules of the unit (every
  month), their status and the level of the soft ones;
- `periods/<month>/`: the data of the month (`data/`), the files loaded for
  it (`input/`), its rules (`base/month_rules.rrl` carried over from the
  previous month, `planner.rrl` written in the month), their status
  (`state.json`), the levels of its soft rules (`objective.rrl`) and the
  approved roster.

The times and costs of the optimizations, and the costs of the approved
rosters, are those of the sessions: the log and the rosters as EunomIA saved them.

The two built-in strict rules (no overlap, eligibility) belong to the
language's prelude and are not in these files: they are counted apart.
The unit's rules are those at the end of session 2; they did not change
after session 1.
"""

import calendar
import csv
import json
import re
import sys
from collections import Counter
from math import prod
from statistics import median
from pathlib import Path

import yaml

from common import ROOT, load_conversation, planner_messages, sessions, tool_calls

WORKSPACE = ROOT / "workspace"
BUILT_IN = 2  # std.no_overlap, std.eligibility
DEFINITION = re.compile(r"^\s*(strict|hard|soft)\s+([\w.]+)\s*:", re.M)
LEVEL = re.compile(r"^\s*(\S+)\s+(\w+)\s+weight", re.M)
# A duty pre-assigned by a rule, because it was added by an exception:
#   hard nov.dd07.ajax : require({ ajax }, { a: Activity | a.area in day_duty and a.day.number = 7 })
#   hard month.pre.ajax_day_duty_7 :
#     forall a: Activity | a.area in day_duty and a.day.number = 7 : assigned(ajax, a)
DUTY_RULE = re.compile(
    r"^\s*hard\s+([\w.]+)\s*:\s*(?:require\(\{\s*\w+\s*\},\s*\{\s*a:\s*Activity\s*\|\s*"
    r"a\.area in (?:day_duty|night_duty) and a\.day\.number = \d+\s*\}\)"
    r"|forall a: Activity \| a\.area in (?:day_duty|night_duty) and a\.day\.number = \d+"
    r"\s*:\s*assigned\(\w+, a\))", re.M)
# Absence codes of the unit, and their names in the paper.
REASON_NAMES = {"F": "holiday", "CS": "conference", "AG": "personal reason", "UNI": "university"}
REASON_LETTERS = {"F": "H", "CS": "C", "AG": "P", "UNI": "U"}
# Names of the dimensions in the table, in this order; others are added after.
DIMENSIONS = {"contract": "contracts", "center": "sites", "area": "areas",
              "pathology": "pathologies", "resource": "resources"}
LABEL = "tab:context"
LABEL_BATCHES = "tab:batches"
TIME = re.compile(r"\((\d+(?:\.\d+)?)s\)")
PERIOD_IN_LOG = re.compile(r"Period (\d{4}-\d{2})")
ORDINALS = "First Second Third Fourth Fifth Sixth Seventh Eighth Ninth Tenth".split()
# Batches of rules, named by the prefix of their ids (first match wins).
BATCH_NAMES = [("pre.", "Weekend duties"), ("month.pre.", "Weekend duties"), ("nov.", "Weekend duties"),
               ("unit.coverage.", "Coverage"), ("unit.preassigned", "Duties, rest, absences"),
               ("unit.pre.", "Duties, rest, absences"), ("unit.blocks.", "Working blocks"),
               ("unit.meeting.", "Meetings"), ("unit.pref.", "Workload"),
               ("unit.stability.", "Stability"),
               ("unit.night.", "Duties, rest, absences"), ("unit.absence.", "Duties, rest, absences"),
               ("unit.contract.", "Contract"), ("unit.supervision.", "Supervision"),
               ("unit.fair.", "Fair distribution"), ("unit.extra.", "Optional activities"),
               ("month.req.ward_doctors", "Ward rule"), ("month.req.", "Requirements, bans"), ("month.ban.", "Requirements, bans"),
               ("month.min.", "Minimum counts"), ("month.pref.", "Preferences")]
# What the LLM reported for each batch of session 1. Not in the workspace: read by hand
# from the conversation (session-1/conversation.json) and written in this file.
BATCH_NOTES = ROOT / "scripts" / "batch-notes.yaml"


# ----------------------------------------------------------------- reading

def rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def text(*paths: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in paths if p.exists())


def enforcement(*paths: Path) -> dict[str, str]:
    """Rule id -> strict/hard/soft. A later file redefines an earlier one."""
    found = {}
    for path in paths:
        found.update({rid: kind for kind, rid in DEFINITION.findall(text(path))})
    return found


def levels(*paths: Path) -> dict[str, str]:
    return dict(LEVEL.findall(text(*paths)))


def find_unit() -> Path:
    """The folder of the unit: `workspace/`, or the one below it holding unit.json."""
    found = sorted(WORKSPACE.rglob("unit.json"), key=lambda p: len(p.parts))
    if not found:
        raise SystemExit(f"unit.json not found in {WORKSPACE} or in its subfolders")
    return found[0].parent


# ---------------------------------------------------------------- counting

def diagnosis(entry: dict) -> dict:
    """Conflicts and corrections reported by one call to diagnose."""
    result = entry["result"]
    head = re.search(r"(\d+) disjoint conflicts? \((\d+(?:\.\d+)?)s\)", result)
    sizes = [len(re.findall(r"^\s+- ", block, re.M))
             for block in re.split(r"^Conflict \d+:", result, flags=re.M)[1:]]
    corrections = result.split("Minimal corrections", 1)[-1] if "Minimal corrections" in result else ""
    return {"seconds": float(head.group(2)) if head else None,
            "conflicts": int(head.group(1)) if head else 0,
            "sizes": sizes,
            "corrections_listed": len(re.findall(r"^\s+\d+\. ", corrections, re.M)),
            "max_listed": entry.get("args", {}).get("max_conflicts")}


def compare_approved(folder, log, saved, activities) -> dict | None:
    """The last two rosters approved in the period: what changed, and where.

    The days of the change are those of the absences approved between the two
    approvals (in Session 2, the study leave)."""
    approvals = [e for e in log if e["tool"] == "approve_roster"]
    if len(approvals) < 2:
        return None
    before, after = approvals[-2:]
    first, second = (saved.get(e["args"]["version"], {}) for e in (before, after))
    a = {tuple(x) for x in first.get("roster", [])}
    b = {tuple(x) for x in second.get("roster", [])}
    day = {act["id"]: int(act["start"].split("T")[0]) for act in activities}
    new, gone = b - a, a - b
    packages = json.loads(text(folder / "packages.json"))
    proposals = {p["id"]: p for p in json.loads(text(folder / "proposals.json"))}
    absences = set()
    for e in log:
        if e["tool"] == "approve_package" and before["time"] < e["time"] < after["time"]:
            for pid in packages.get(e["args"]["name"], {}).get("proposals", []):
                p = proposals.get(pid, {})
                if p.get("table") == "unavailability" and p.get("status") == "approved":
                    absences.add((p["values"]["doctor"], int(p["values"]["from"].split("T")[0])))
    package_days = {d for _, d in absences}
    return {
        "new": len(new), "removed": len(gone),
        "physicians": len({d for d, _ in new | gone}),
        "days": len({day[x] for _, x in new | gone}),
        "new_on_package_days": sum(1 for _, x in new if day[x] in package_days),
        "other_days": len({day[x] for _, x in new | gone} - package_days),
        "old_on_new_absences": sum(1 for d, x in a if (d, day[x]) in absences),
    }


def period_stats(folder: Path, unit: dict) -> dict:
    """Everything the two outputs need, for one period."""
    data, inputs = folder / "data", folder / "input"
    instance = yaml.safe_load(text(data / "instance.yaml"))
    state = json.loads(text(folder / "state.json"))
    doctors = rows(data / "doctors.csv")
    activities = rows(data / "activities.csv")
    absences = rows(data / "unavailability.csv")

    rule_files = (folder / "base/month_rules.rrl", folder / "planner.rrl")
    kinds = enforcement(*rule_files)
    active = {rid for rid, s in state["status"].items() if s == "active"}
    duty_rules = set(DUTY_RULE.findall(text(*rule_files))) & active

    unit_active = {rid for rid, s in unit["status"].items() if s == "active"}
    all_levels = unit["levels"] | levels(folder / "objective.rrl")
    soft = [r for r in unit_active if unit["kinds"][r] == "soft"]
    soft += [r for r in active if kinds[r] == "soft"]

    roster = json.loads(text(folder / "roster.json"))
    saved = {p.stem: json.loads(text(p)) for p in (folder / "rosters").glob("*.json")}
    versions = [r.get("how") for r in saved.values()]
    period = str(instance["period"])

    # what happened in the period: the server log and the conversation
    log = [entry for entry in unit["log"] if entry.get("period") == period]
    # data rows approved after the first optimization of the month were added during the
    # session (the late requests), not entered with the input data
    proposals = json.loads(text(folder / "proposals.json")) if (folder / "proposals.json").exists() else []
    first_optimization = min((e["time"] for e in log if e["tool"] == "optimize"), default=None)
    late_absences = Counter(
        p["values"]["reason"] for p in proposals
        if p["table"] == "unavailability" and p["status"] == "approved"
        and first_optimization and p.get("decided", "") > first_optimization)
    # changes to the weekly template made in the conversation, after the upload
    template_changes = [(p["values"].get("code"), field, value) for p in proposals
                        if p["table"] == "activity_model" and p["op"] == "modify"
                        and p["status"] == "approved"
                        for field, value in p.get("changes", {}).items()]
    # a check with nothing changed since the last one gives back the same result, with
    # its time, without solving: it is not a check
    feasibility = [float(m.group(1)) for e in log if e["tool"] == "check_feasibility"
                   if not e["result"].startswith("Nothing changed")
                   if (m := TIME.search(e["result"]))]
    # the optimizations of the session: the time from the log, the costs of the roster
    # each one saved
    optimizations = []
    for e in log:
        if e["tool"] == "optimize" and (m := TIME.search(e["result"])):
            version = re.search(r"Version (\S+?)\.", e["result"]).group(1)
            costs = saved.get(version, {}).get("costs", {})
            optimizations.append({
                "seconds": float(m.group(1)), "limit": e.get("args", {}).get("seconds"),
                "version": version, "costs": {k: int(v) for k, v in costs.items()}})
    infeasible = [float(m.group(1)) for e in log if e["tool"] == "check_feasibility"
                  if not e["result"].startswith("Nothing changed")
                  if (m := re.search(r"INFEASIBLE \((\d+(?:\.\d+)?)s\)", e["result"]))]
    diagnoses = [diagnosis(e) for e in log if e["tool"] == "diagnose"]
    comparison = compare_approved(folder, log, saved, activities)
    approved_id = (state.get("approved_roster") or {}).get("id")
    approved_costs = {k: int(v) for k, v in saved.get(approved_id, {}).get("costs", {}).items()}
    conversation = unit["conversations"].get(period)

    # batches: one per approval of the planner, in order
    batches = []
    notes = yaml.safe_load(text(BATCH_NOTES))["notes"] if BATCH_NOTES.exists() else []
    for approval in state.get("approvals", []):
        ids = approval["rules"]
        name = next((n for prefix, n in BATCH_NAMES if ids[0].startswith(prefix)), ids[0])
        batch_kinds = Counter(unit["kinds"].get(r) or kinds.get(r) for r in ids)
        batch_levels = Counter(all_levels[r] for r in ids if r in all_levels)
        level = batch_levels.most_common(1)[0][0] if batch_levels else "--"
        note = next(("\\newline ".join(n["noted"]) for n in notes if n["batch"] == name
                     and n.get("level", level) == level), "")
        batches.append({
            "name": name,
            # the weekend duties were offered by the LLM from the data, and the rules of
            # stability are added by the system when a roster is approved: no sentence
            "sentences": None if name == "Weekend duties" or not approval.get("planner")
            else len(ids),
            "kinds": batch_kinds,
            "scope": "unit" if all(r in unit["status"] for r in ids) else "month",
            "level": level,
            # the other levels of the batch, by number of rules, when there is more than one
            "levels": batch_levels if len(batch_levels) > 1 else None,
            "note": note,
        })

    return {
        "period": str(instance["period"]),
        "from": state.get("from", "?"),
        "non_working": instance.get("non_working_days", []),
        "dimensions": {k: len(v) for k, v in instance["dimensions"].items()},
        "overlapping_pairs": sum(len(v) for v in (instance.get("compatible") or {}).values()),
        "doctors": Counter(d["contract"] for d in doctors),
        "no_pathology": sum(1 for d in doctors if not (d.get("pathology") or "").strip()),
        "model": len({r["code"] for r in rows(inputs / "activity_model.csv")}),
        "exceptions": len(rows(inputs / "exceptions.csv")),
        "activities": Counter(a["area"] for a in activities),
        # values of the dimensions that the activities of the month actually use
        "areas_used": len({a["area"] for a in activities if a.get("area")}),
        "pathologies_used": len({a["pathology"] for a in activities if a.get("pathology")}),
        "slots_min": sum(int(a["min"]) for a in activities),
        "slots_desired": sum(int(a["desired"]) for a in activities),
        "fixed_rows": len(rows(data / "fixed.csv")),
        "duty_rules": len(duty_rules),
        "absences": Counter(a["reason"] for a in absences),
        "absences_late": late_absences,
        "template_changes": template_changes,
        "unit_rules": Counter(unit["kinds"][r] for r in unit_active),
        "month_rules": Counter(kinds[r] for r in active),
        "month_other": Counter(s for s in state["status"].values() if s != "active"),
        "carried": len(enforcement(folder / "base/month_rules.rrl")),
        "soft_levels": Counter(all_levels.get(r, "NO LEVEL") for r in soft),
        "approved": (state.get("approved_roster") or {}).get("id"),
        "roster_version": roster["version"],
        "roster_size": len(roster["roster"]),
        "proven": roster.get("proven"),
        "versions": Counter(versions),
        "approved_costs": approved_costs,
        "optimizations": optimizations,
        "feasibility": feasibility,
        "batches": batches,
        "infeasible": infeasible,
        "diagnoses": diagnoses,
        "comparison": comparison,
        "planner_messages": planner_messages(conversation)[0] if conversation else None,
        "llm_calls": len(conversation["usage"]) if conversation else None,
        "output_tokens": sum(u.get("output", 0) for u in conversation["usage"]) if conversation else None,
    }


def conversations_by_period() -> dict[str, dict]:
    """The exported conversation of each period, found by the period its first overview names."""
    found = {}
    for session in sessions():
        conversation = load_conversation(session)
        for _, name, _, result in tool_calls(conversation):
            if name == "data_overview" and (m := PERIOD_IN_LOG.search(result)):
                found.setdefault(m.group(1), conversation)
                break
    return found


def all_stats() -> list[dict]:
    unit_dir = find_unit()
    status = json.loads(text(unit_dir / "unit.json"))["status"]
    log_path = unit_dir / "log.jsonl"
    log = [json.loads(line) for line in text(log_path).splitlines() if line.strip()]
    unit = {"status": status,
            "kinds": enforcement(unit_dir / "planner.rrl"),
            "levels": levels(unit_dir / "objective.rrl"),
            "log": log,
            "conversations": conversations_by_period()}
    folders = [f for f in sorted((unit_dir / "periods").iterdir()) if f.is_dir()]
    return [period_stats(f, unit) for f in folders]


# ----------------------------------------------------------------- summary

def show(counter: Counter) -> str:
    return ", ".join(f"{k} {v}" for k, v in sorted(counter.items())) or "-"


def print_summary(stats: list[dict]) -> None:
    for s in stats:
        n_unit, n_month = sum(s["unit_rules"].values()), sum(s["month_rules"].values())
        other = f"; not active: {show(s['month_other'])}" if s["month_other"] else ""
        shown = "" if s["roster_version"] == s["approved"] else f" (shown: {s['roster_version']})"
        print(f"== {s['period']} (from {s['from']}); "
              f"non-working days: {', '.join(map(str, s['non_working']))}")
        print(f"physicians:  {sum(s['doctors'].values())} ({show(s['doctors'])})")
        print(f"activities:  {sum(s['activities'].values())} ({show(s['activities'])})")
        print(f"             physician slots: min {s['slots_min']}, desired {s['slots_desired']}")
        print(f"inputs:      {sum(s['dimensions'].values())} dimension values "
              f"({show(Counter(s['dimensions']))}), {s['overlapping_pairs']} "
              f"overlapping pairs, model of {s['model']} activities, {s['exceptions']} exceptions")
        print(f"absences:    {sum(s['absences'].values())} physician-days ({show(s['absences'])})")
        print(f"duties:      {s['fixed_rows'] + s['duty_rules']} pre-assigned "
              f"({s['fixed_rows']} rows, {s['duty_rules']} rules)")
        print(f"rules:       {n_unit + n_month} active + {BUILT_IN} built-in")
        print(f"  unit:      {n_unit} ({show(s['unit_rules'])})")
        print(f"  month:     {n_month} ({show(s['month_rules'])}){other}")
        print(f"  soft by level: {show(s['soft_levels'])}")
        if s["planner_messages"] is not None:
            print(f"session:     {s['planner_messages']} planner messages, {s['llm_calls']} LLM calls, "
                  f"{s['output_tokens']} output tokens")
        f = s["feasibility"]
        if f:
            print(f"feasibility: {len(f)} checks, median {median(f):.1f} s, max {max(f):.1f} s, "
                  f"{sum(t <= 0.5 for t in f)} within 0.5 s")
        for i, o in enumerate(s["optimizations"]):
            print(f"optimize {i + 1}: {o['seconds']:.1f} s, version {o['version']}, costs {o['costs']}")
        for i, t in enumerate(s["infeasible"]):
            print(f"infeasible {i + 1}: {t:.1f} s")
        for i, d in enumerate(s["diagnoses"]):
            print(f"diagnose {i + 1}: {d['seconds']} s, {d['conflicts']} conflicts of sizes {d['sizes']}, "
                  f"{d['corrections_listed']} corrections listed (max {d['max_listed']})")
        if c := s["comparison"]:
            print(f"last two approved rosters: {c['new']} new and {c['removed']} removed assignments, "
                  f"{c['physicians']} physicians, {c['days']} days; {c['new_on_package_days']} new "
                  f"on the days of the package, {c['other_days']} other days; the first roster has "
                  f"{c['old_on_new_absences']} assignments on the new absences")
        print(f"batches:     {len(s['batches'])} approvals of rules")
        print(f"roster:      approved {s['approved']}{shown}, {s['roster_size']} assignments, "
              f"proven optimal: {s['proven']}; versions saved: {show(s['versions'])}")
        print()


# ------------------------------------------------------------------ LaTeX

def print_latex(stats: list[dict]) -> None:
    def month(s):
        year, number = s["period"].split("-")
        return f"{calendar.month_abbr[int(number)]}.~{year}"

    def row(label, given, values):
        print(f"{label:<44} & {given:<12} & " + " & ".join(values) + "\\\\")

    def per(fn):
        return [fn(s) for s in stats]

    def split(counter_of, keys):
        return per(lambda s: "\\,/\\,".join(str(counter_of(s).get(k, 0)) for k in keys))

    dims = list(DIMENSIONS) + sorted({d for s in stats for d in s["dimensions"]} - set(DIMENSIONS))
    dims = [d for d in dims if any(d in s["dimensions"] for s in stats)]
    unmapped = {c for s in stats for c in s["absences"] if c not in REASON_NAMES}
    count = {1: "one", 2: "two", 3: "three", 4: "four"}.get(len(stats), str(len(stats)))

    print("% Generated by scripts/counts.py --latex: do not edit by hand.")
    if unmapped:
        print(f"% WARNING: absence codes not in the table: {', '.join(sorted(unmapped))}")
    print("\\begin{table}[t]")
    print("\\centering")
    # changes to the template made in the conversation (in the case study: the ward's
    # desired staffing, set to 2 in Session 1); the counts already include them
    changes = sorted({f"{field} staffing of the {code} set to {value}"
                      for s in stats for code, field, value in s["template_changes"]})
    print(f"\\caption{{Input data of the {count} planning periods.}}")
    print(f"\\label{{{LABEL}}}")
    print("\\setlength{\\tabcolsep}{3pt}\\tablesize")
    print("\\ifdefined\\tablenotesbox\\else\\newsavebox{\\tablenotesbox}\\fi")
    print("\\sbox{\\tablenotesbox}{%")
    print("\\begin{tabular}{ll" + "r" * len(stats) + "}")
    print("\\toprule")
    row("Data", "Input", per(month))
    print("\\midrule")
    row("Dimension values", "table", per(lambda s: str(sum(s["dimensions"].values()))))
    for d in dims:
        row(f"\\quad {DIMENSIONS.get(d, d)}", "", per(lambda s: str(s["dimensions"].get(d, 0))))
    row("Overlapping area pairs", "table", per(lambda s: str(s["overlapping_pairs"])))
    row("Physicians", "file", per(lambda s: str(sum(s["doctors"].values()))))
    row("\\quad staff / fixed-term / residents", "",
        split(lambda s: s["doctors"], ("staff", "fixed_term", "resident")))
    row("Weekly activity template", "file", per(lambda s: str(s["model"])))
    row("Monthly exceptions", "file", per(lambda s: str(s["exceptions"])))
    row("Generated activities", "generated", per(lambda s: str(sum(s["activities"].values()))))
    # row removed from the table; the counts remain as \NumDayDuties... and \NumNightDuties...
    # row("\\quad of which day / night duties", "",
    #     split(lambda s: s["activities"], ("day_duty", "night_duty")))
    row("Assignments (min. / des.)", "generated",
        per(lambda s: f"{s['slots_min']}\\,/\\,{s['slots_desired']}"))
    row("Pre-assigned duties", "file", per(lambda s: str(s["fixed_rows"] + s["duty_rules"])))
    row("\\quad as rows / as rules", "", per(lambda s: f"{s['fixed_rows']}\\,/\\,{s['duty_rules']}"))
    row("Absences (physician-days)", "list", per(lambda s: str(sum(s["absences"].values()))))
    row("\\quad input / added later", "",
        per(lambda s: f"{sum(s['absences'].values()) - sum(s['absences_late'].values())}"
                      f"\\,/\\,{sum(s['absences_late'].values())}"))
    # row removed from the table; the counts remain as \NumAbsencesHoliday... and the other reasons
    print("\\bottomrule")
    print("\\end{tabular}}")
    print("\\begin{minipage}{\\wd\\tablenotesbox}")
    print("\\usebox{\\tablenotesbox}\\par\\smallskip")
    legend = ("Input: \\emph{table}, edited in the interface; \\emph{file}, uploaded; "
              "\\emph{list}, given in the conversation; \\emph{generated}, computed by the system.")
    if changes:
        text_changes = "; ".join(changes)
        legend += (f" \\\\ {text_changes[0].upper()}{text_changes[1:]} in the conversation; "
                   f"the counts include this change{'s' if len(changes) > 1 else ''}.")
    print("\\scriptsize " + legend)
    print("\\end{minipage}")
    print("\\end{table}")


# ------------------------------------------------------------------ macros

UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
         "fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def in_words(n: int) -> str | None:
    """English words for 0-99, as in "twenty-one"; None above."""
    if n < 20:
        return UNITS[n]
    if n < 100:
        return TENS[n // 10] + ("" if n % 10 == 0 else "-" + UNITS[n % 10])
    return None


def macro_values(s: dict) -> dict[str, int]:
    """Name -> value of the macros of one period (without the \\Num prefix)."""
    values = {
        # data of the unit: the same in every month
        "DimensionValues": sum(s["dimensions"].values()),
        **{DIMENSIONS.get(d, d).title().replace(" ", ""): n for d, n in s["dimensions"].items()},
        "OverlapPairs": s["overlapping_pairs"],
        "Physicians": sum(s["doctors"].values()),
        "Staff": s["doctors"].get("staff", 0),
        "FixedTerm": s["doctors"].get("fixed_term", 0),
        "Residents": s["doctors"].get("resident", 0),
        "PhysiciansNoPathology": s["no_pathology"],
        "TemplateActivities": s["model"],
        "UnitRules": sum(s["unit_rules"].values()),
        # data of the month
        "Exceptions": s["exceptions"],
        "Activities": sum(s["activities"].values()),
        "AreasUsed": s["areas_used"],
        "PathologiesUsed": s["pathologies_used"],
        "DayDuties": s["activities"].get("day_duty", 0),
        "NightDuties": s["activities"].get("night_duty", 0),
        "AssignmentsMin": s["slots_min"],
        "AssignmentsDesired": s["slots_desired"],
        "Preassigned": s["fixed_rows"] + s["duty_rules"],
        "PreassignedRows": s["fixed_rows"],
        "PreassignedRules": s["duty_rules"],
        "Absences": sum(s["absences"].values()),
        "AbsencesInput": sum(s["absences"].values()) - sum(s["absences_late"].values()),
        "AbsencesLate": sum(s["absences_late"].values()),
        **{"Absences" + camel(name): s["absences"].get(code, 0)
           for code, name in REASON_NAMES.items()},
        "MonthRules": sum(s["month_rules"].values()),
        "CarriedRules": s["carried"],
        "DisabledRules": s["month_other"].get("disabled", 0),
        "Rules": sum(s["unit_rules"].values()) + sum(s["month_rules"].values()),
        **{"Rules" + k.title(): s["unit_rules"].get(k, 0) + s["month_rules"].get(k, 0)
           for k in ("strict", "hard", "soft")},
        "BuiltInRules": BUILT_IN,
        "RosterAssignments": s["roster_size"],
        "Batches": len(s["batches"]),
        **{"Cost" + camel(level): cost for level, cost in s["approved_costs"].items()},
    }
    if s["planner_messages"] is not None:
        values |= {"PlannerMessages": s["planner_messages"], "LLMCalls": s["llm_calls"],
                   "OutputTokens": s["output_tokens"],
                   "OutputTokensK": f"{round(s['output_tokens'] / 1000)}k"}
    if s["feasibility"]:
        f = s["feasibility"]
        values |= {"FeasibilityChecks": len(f), "FeasibilityMedian": f"{median(f):.1f}",
                   "FeasibilityMin": f"{min(f):.1f}",
                   "FeasibilityMax": f"{max(f):.1f}",
                   "FeasibilityWithinHalf": sum(t <= 0.5 for t in f)}
    values["Optimizations"] = len(s["optimizations"])
    values["InfeasibleChecks"] = len(s["infeasible"])
    for ordinal, t in zip(ORDINALS, s["infeasible"]):
        values[f"InfeasibleTime{ordinal}"] = f"{t:.1f}"
    values["Diagnoses"] = len(s["diagnoses"])
    for ordinal, d in zip(ORDINALS, s["diagnoses"]):
        values |= {f"DiagTime{ordinal}": f"{d['seconds']:.1f}",
                   f"DiagConflicts{ordinal}": d["conflicts"],
                   f"DiagInstances{ordinal}": sum(d["sizes"]),
                   f"DiagConflictSize{ordinal}": max(d["sizes"], default=0),
                   f"DiagCorrectionsListed{ordinal}": d["corrections_listed"],
                   # disjoint conflicts: a minimal correction relaxes one instance of each
                   f"DiagCorrections{ordinal}": prod(d["sizes"]) if d["sizes"] else 0}
    if c := s["comparison"]:
        values |= {"DiffNewAssignments": c["new"], "DiffRemovedAssignments": c["removed"],
                   "DiffPhysicians": c["physicians"], "DiffDays": c["days"],
                   "DiffNewOnPackageDays": c["new_on_package_days"],
                   "DiffOtherDays": c["other_days"],
                   "OldRosterViolations": c["old_on_new_absences"]}
    limits = {o["limit"] for o in s["optimizations"] if o["limit"]}
    if len(limits) == 1:
        limit = limits.pop()
        values["OptTimeLimit"] = int(limit) if float(limit).is_integer() else limit
    for ordinal, o in zip(ORDINALS, s["optimizations"]):
        values[f"OptTime{ordinal}"] = round(o["seconds"])
        values |= {f"OptCost{camel(level)}{ordinal}": cost for level, cost in o["costs"].items()}
    return values


def camel(name: str) -> str:
    """personal_strong -> PersonalStrong, as macro names allow letters only."""
    return "".join(part.title() for part in re.split(r"[^A-Za-z]+", name) if part)


UNIT_LEVEL = {"DimensionValues", "Contracts", "Sites", "Areas", "Pathologies", "Resources",
              "OverlapPairs", "Physicians", "Staff", "FixedTerm", "Residents", "PhysiciansNoPathology",
              "TemplateActivities", "UnitRules", "BuiltInRules", "OptTimeLimit"}


def print_macros(stats: list[dict]) -> None:
    """\\newcommand definitions: \\NumPhysicians for the unit, \\NumActivitiesOctober for
    a month, and \\NumPhysiciansWord (thirty) for every value below 100."""
    def month(s):
        return calendar.month_name[int(s["period"].split("-")[1])]

    def define(name, value):
        if not name.isalpha():
            raise SystemExit(f"invalid macro name \\Num{name}: LaTeX allows letters only")
        print(f"\\newcommand{{\\Num{name}}}{{{value}}}")
        if isinstance(value, int) and (words := in_words(value)) is not None:
            print(f"\\newcommand{{\\Num{name}Word}}{{{words}}}")

    per_period = [(month(s), macro_values(s)) for s in stats]
    print("% Generated by scripts/counts.py --macros: do not edit by hand.")
    print("% Use as \\NumPhysicians{} physicians, or \\NumSitesWord{} sites.")
    print("% Unit")
    for name in macro_values(stats[-1]):
        if name not in UNIT_LEVEL:
            continue
        values = {v.get(name) for _, v in per_period}
        if len(values) == 1:
            define(name, values.pop())
        else:
            print(f"% {name} changes between months: defined per month below")
    for label, values in per_period:
        print(f"% {label}")
        for name, value in values.items():
            changes = len({v.get(name) for _, v in per_period}) > 1
            if name not in UNIT_LEVEL or changes:
                define(name + label, value)


# ----------------------------------------------------------------- batches

def print_batches(stats: list[dict], period: str | None) -> None:
    """The table of the rules entered in a month, one row per approval of the planner."""
    s = next((x for x in stats if x["period"] == period), stats[0])
    month = calendar.month_name[int(s["period"].split("-")[1])]

    def row(*cells):
        print(" & ".join(f"{c:<20}" if i == 0 else str(c) for i, c in enumerate(cells)) + "\\\\")

    def kinds(k):
        return "/".join(str(k.get(x, 0)) for x in ("strict", "hard", "soft"))

    def ent(level):
        return level if level == "--" else f"\\ent{{{level.replace('_', '\\_')}}}"

    print("% Generated by scripts/counts.py --batches: do not edit by hand.")
    print("% The last column and the note come from scripts/batch-notes.yaml, written by hand.")
    print("% Levels use the paper's \\ent macro.")
    print("\\begin{table}[t]")
    print("\\centering")
    print(f"\\caption{{Rules entered for {month}, by batch, in the order of approval.}}")
    print(f"\\label{{{LABEL_BATCHES}}}")
    print("\\setlength{\\tabcolsep}{2pt}\\tablesize")
    print("\\ifdefined\\tablenotesbox\\else\\newsavebox{\\tablenotesbox}\\fi")
    print("\\sbox{\\tablenotesbox}{%")
    print("\\begin{tabular}{lrcll>{\\raggedright\\arraybackslash}p{2.9cm}}")
    print("\\toprule")
    row("Batch", "Sent.", "Rules", "Scope", "Level", "Noted by the LLM")
    print("\\midrule")
    total, sentences, mixed = Counter(), 0, []
    for b in s["batches"]:
        total += b["kinds"]
        sentences += b["sentences"] or 0
        level = ent(b["level"])
        if b["levels"]:
            level += "*"
            mixed.append(f"*{b['name']}: " + ", ".join(
                f"{n} at {ent(lv)}" for lv, n in b["levels"].most_common()) + ".")
        row(b["name"], b["sentences"] if b["sentences"] is not None else "--",
            kinds(b["kinds"]), b["scope"], level, b["note"])
    print("\\midrule")
    row("Total", sentences, kinds(total), "", "", "")
    print("\\bottomrule")
    print("\\end{tabular}}")
    print("\\begin{minipage}{\\wd\\tablenotesbox}")
    print("\\usebox{\\tablenotesbox}\\par\\smallskip")
    legend = yaml.safe_load(text(BATCH_NOTES))["legend"] if BATCH_NOTES.exists() else ""
    print("\\scriptsize " + legend.replace("{levels}", " ".join(mixed)).replace("  ", " "))
    print("\\end{minipage}")
    print("\\end{table}")


if __name__ == "__main__":
    stats = all_stats()
    if "--latex" in sys.argv:
        print_latex(stats)
    elif "--macros" in sys.argv:
        print_macros(stats)
    elif "--batches" in sys.argv:
        after = sys.argv[sys.argv.index("--batches") + 1:]
        print_batches(stats, after[0] if after else None)
    else:
        print_summary(stats)