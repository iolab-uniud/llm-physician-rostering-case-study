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

The costs of the optimizations and of the approved rosters are those of the
sessions: the rosters as EunomIA saved them. The times of the checks, diagnoses and
optimizations are those the web app measured around each call (the conversation's
"durations"), not those printed in the results.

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
from pathlib import Path
from statistics import median

import yaml
from common import (ROOT, define, is_error, load_conversation, planner_messages, sessions,
                    text_of, tool_calls)

WORKSPACE = ROOT / "workspace"
BUILT_IN = 2  # std.no_overlap, std.eligibility
DEFINITION = re.compile(r"^\s*(strict|hard|soft)\s+([\w.]+)\s*:", re.M)
LEVEL = re.compile(r"^\s*(\S+)\s+(\w+)\s+weight", re.M)
# A duty pre-assigned by a rule, because it was added by an exception:
#   hard nov.dd07.ajax : require({ ajax }, { a: Activity | a.area in day_duty and a.day.number = 7 })
#   hard month.pre.ajax_day_duty_7 :
#     forall a: Activity | a.area in day_duty and a.day.number = 7 : assigned(ajax, a)
# The areas are named as in the unit's files: day_duty in the sessions of 10-12 December 2026
# (renamed after the run), DayDuty in those of 14 December (as in the input files, RENAME.md).
DUTY_AREAS = r"(?:day_duty|night_duty|DayDuty|NightDuty)"
DUTY_RULE = re.compile(
    r"^\s*hard\s+([\w.]+)\s*:\s*(?:require\(\{\s*\w+\s*\},\s*\{\s*a:\s*Activity\s*\|\s*"
    rf"a\.area in {DUTY_AREAS} and a\.day\.number = \d+\s*\}}\)"
    rf"|forall a: Activity \| a\.area in {DUTY_AREAS} and a\.day\.number = \d+"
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
# a rule in the result of check_rule_on_data: id, instances, and what follows on its line
RULE_CHECK = re.compile(r"^(\S+) on the period's data: (\d+) instances[^.\n]*\.([^\n]*)", re.M)
OBJECTIVE_LEVELS = re.compile(r"objective levels ([^{]+)\{")
PERIOD_IN_LOG = re.compile(r"Period (\d{4}-\d{2})")
ORDINALS = "First Second Third Fourth Fifth Sixth Seventh Eighth Ninth Tenth".split()
# Batches of rules, named by the prefix of their ids (first match wins).
BATCH_NAMES = [("pre.", "Weekend duties"), ("month.pre.", "Weekend duties"), ("nov.", "Weekend duties"),
               ("month.preassign.", "Weekend duties"), ("unit.fixed.", "Duties, rest, absences"),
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
# What the LLM noted before an approval (batch-notes.yaml), by kind: the macros
# <month>.noted-<kind> in values.tex, totals over the batches of the month.
NOTED = {"no effect": "NoEffect", "implied": "Implied", "forced": "Forced",
         "cannot be violated": "CannotBeViolated", "always violated": "AlwaysViolated",
         "approximation": "Approximation", "trade-off": "TradeOff",
         "question": "Questions", "questions": "Questions", "remark": "Remarks",
         "remarks": "Remarks"}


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

def full_result(entry: dict, conversations) -> str:
    """The whole result of a call. Up to fdaeca1 the log kept 4000 characters of it, ending
    with "…": the conversation that made the call has it whole."""
    result = entry["result"]
    if not result.endswith("…"):
        return result
    head = result[:-1]
    for conversation in conversations:
        for _, name, _, text in tool_calls(conversation):
            if name == entry["tool"] and text.startswith(head) and len(text) > len(head):
                return text
    return result


def measured_times(log: list[dict], conversation: dict | None) -> dict[str, float]:
    """Time of each call of the log -> seconds measured by the web app around the call (the
    conversation's "durations"): the whole call, while the time printed in a result may leave
    part of it out (diagnose prints the time of the conflicts, not of the corrections). Each
    call of the log is matched, in order, to the first call of the conversation with the same
    tool and the same result."""
    if not conversation:
        return {}
    durations = conversation.get("durations", {})
    calls = []
    for message in conversation["messages"]:
        if isinstance(message["content"], list):
            calls += [b for b in message["content"] if b.get("type") in ("tool_use", "tool_result")]
    names = {b["id"]: b["name"] for b in calls if b["type"] == "tool_use"}
    results = [(b["tool_use_id"], names.get(b["tool_use_id"]), text_of(b.get("content")))
               for b in calls if b["type"] == "tool_result"]
    found, used = {}, set()
    for e in log:
        head = e["result"][:-1] if e["result"].endswith("…") else e["result"]
        for uid, name, text in results:
            if uid not in used and name == e["tool"] and text.startswith(head) and uid in durations:
                used.add(uid)
                found[e["time"]] = durations[uid]
                break
    return found


def diagnosis(entry: dict, conversations=(), seconds: float | None = None) -> dict:
    """Conflicts and corrections reported by one call to diagnose."""
    result = full_result(entry, conversations)
    head = re.search(r"(\d+) disjoint conflicts? \((\d+(?:\.\d+)?)s\)", result)
    sizes = [len(re.findall(r"^\s+- ", block, re.M))
             for block in re.split(r"^Conflict \d+:", result, flags=re.M)[1:]]
    corrections = result.split("Minimal corrections", 1)[-1] if "Minimal corrections" in result else ""
    printed = float(head.group(2)) if head else None
    return {"seconds": seconds if seconds is not None else printed, "printed": printed,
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


def snake(name: str) -> str:
    """An area in snake_case, as the paper names it: DayDuty and day_duty are day_duty."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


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
    # the times are those measured around each call, not those printed in the results
    measured = measured_times(log, unit["conversations"].get(period))

    def took(e, m):
        return measured.get(e["time"], float(m.group(1)))
    # data rows approved after the first optimization of the month were added during the
    # session (the late requests), not entered with the input data
    proposals = json.loads(text(folder / "proposals.json")) if (folder / "proposals.json").exists() else []
    first_optimization = min((e["time"] for e in log if e["tool"] == "optimize"), default=None)
    # the absences asked for late, approved or not (a request withdrawn is still a request)
    late_requests = sum(
        1 for p in proposals if p["table"] == "unavailability" and p["op"] == "add"
        and p["status"] in ("approved", "withdrawn")
        and first_optimization and p.get("decided", "") > first_optimization)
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
    feasibility = [took(e, m) for e in log if e["tool"] == "check_feasibility"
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
                "seconds": took(e, m), "limit": e.get("args", {}).get("seconds"),
                "version": version, "costs": {k: int(v) for k, v in costs.items()}})
    infeasible = [took(e, m) for e in log if e["tool"] == "check_feasibility"
                  if not e["result"].startswith("Nothing changed")
                  if (m := re.search(r"INFEASIBLE \((\d+(?:\.\d+)?)s\)", e["result"]))]
    diagnoses = [diagnosis(e, unit["conversations"].values(), measured.get(e["time"]))
                 for e in log if e["tool"] == "diagnose"]
    comparison = compare_approved(folder, log, saved, activities)
    # the last check on the data of each rule of the month (not the pre-assignments):
    # instances, and how many the roster shown violated
    rule_checks = {}
    for e in log:
        if e["tool"] == "check_rule_on_data" and not is_error(e["result"]):
            for rid, n, rest in RULE_CHECK.findall(e["result"]):
                if rid.startswith("month.") and ".preassign." not in rid and rid in active:
                    v = re.match(r" The roster shown \(\S+\) violates it in (\d+) cases", rest)
                    rule_checks[rid] = (int(n), int(v.group(1)) if v else None)
    # activities of the approved roster below their desired staffing, per area
    by_activity = {a["id"]: a for a in activities}
    staffed = Counter(a for _, a in roster["roster"])
    below = Counter(snake(by_activity[a]["area"]) for a in by_activity
                    if staffed[a] < int(by_activity[a]["desired"] or 0)) \
        if (state.get("approved_roster") or {}).get("id") == roster["version"] else Counter()
    approved_id = (state.get("approved_roster") or {}).get("id")
    approved_costs = {k: int(v) for k, v in saved.get(approved_id, {}).get("costs", {}).items()}
    conversation = unit["conversations"].get(period)

    # batches: one per approval of the planner, in order
    batches = []
    described = yaml.safe_load(text(BATCH_NOTES)) if BATCH_NOTES.exists() else {}
    # the notes describe the batches of one month (October): not those of the others
    notes = described.get("notes", []) if str(described.get("period")) == period else []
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
        # areas in snake_case, whatever the files call them (DayDuty is day_duty)
        "activities": Counter(snake(a["area"]) for a in activities),
        # values of the dimensions that the activities of the month actually use
        "areas_used": len({a["area"] for a in activities if a.get("area")}),
        "pathologies_used": len({a["pathology"] for a in activities if a.get("pathology")}),
        "slots_min": sum(int(a["min"]) for a in activities),
        "slots_desired": sum(int(a["desired"]) for a in activities),
        "fixed_rows": len(rows(data / "fixed.csv")),
        "duty_rules": len(duty_rules),
        "absences": Counter(a["reason"] for a in absences),
        "absences_late": late_absences,
        "late_requests": late_requests,
        "rule_checks": rule_checks,
        "below_desired": below,
        "planner_levels": [lv for lv in OBJECTIVE_LEVELS.search(text(folder / "objective.rrl"))
                           .group(1).replace(" ", "").split(",") if lv != "stability"],
        "stability_rules": sum(1 for r in unit_active if ".stability." in r),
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
    """Table 2 in two blocks side by side: the unit (one value: the same in every period, or
    an error) and the planning periods (one column each)."""
    def month(period):
        return f"{calendar.month_abbr[int(period.split('-')[1])]}."

    def row(label, values):
        print(f"{label:<30} & " + " & ".join(values) + "\\\\")

    def per(fn):
        return [fn(s) for s in stats]

    def slash(*numbers):
        return "/".join(str(n) for n in numbers)

    def with_parts(total, *parts):
        """A total with its parts in parentheses: 28 (20/8)."""
        return f"{total} ({slash(*parts)})"

    def unit(label, fn):
        values = [fn(s) for s in stats]
        if len(set(values)) != 1:
            found = ", ".join(f"{s['period']}: {v}" for s, v in zip(stats, values))
            sys.exit(f"counts.py: «{label}» differs between the periods ({found}): "
                     "it cannot be a value of the unit in Table 2")
        row(label, values[:1])

    unmapped = {c for s in stats for c in s["absences"] if c not in REASON_NAMES}
    periods = len(stats)
    count = {1: "one", 2: "two", 3: "three", 4: "four"}.get(periods, str(periods))

    print("% Generated by scripts/counts.py --latex: do not edit by hand.")
    if unmapped:
        print(f"% WARNING: absence codes not in the table: {', '.join(sorted(unmapped))}")
    print("\\begin{table}[t]")
    print("\\centering")
    # changes to the template made in the conversation (in the case study: the ward's
    # desired staffing, set to 2 in Session 1); the counts already include them
    # a change made in some months only says which: "for October, the desired staffing ..."
    months_of: dict[str, list[str]] = {}
    for s in stats:
        for code, field, value in s["template_changes"]:
            months_of.setdefault(f"the {field} staffing of the {code} ({value})", []).append(
                calendar.month_name[int(s["period"].split("-")[1])])
    given = "absences"
    for change, months in sorted(months_of.items()):
        given += (f" and {change}" if len(months) == len(stats)
                  else f" and, for {' and '.join(months)}, {change}")
    changes = list(months_of)
    print(f"\\caption{{Input data of the unit and of the {count} planning periods; {given} "
          f"{'were' if changes else 'was'} given in the conversation.}}")
    print(f"\\label{{{LABEL}}}")
    print("\\setlength{\\tabcolsep}{3pt}\\tablesize")
    # the unit: the same in every period (the physicians by contract are in the text,
    # unit.staff, unit.fixed-term, unit.residents in values.tex)
    print("\\begin{tabular}[t]{@{}lr@{}}")
    print("\\toprule")
    row("Unit", [""])
    print("\\midrule")
    unit("Dimension values", lambda s: str(sum(s["dimensions"].values())))
    unit("Compatible area pairs", lambda s: str(s["overlapping_pairs"]))
    unit("Physicians", lambda s: str(sum(s["doctors"].values())))
    unit("Template activities", lambda s: str(s["model"]))
    print("\\bottomrule")
    print("\\end{tabular}\\hspace{2.5em}")
    # the planning periods
    print("\\begin{tabular}[t]{@{}l" + "r" * periods + "@{}}")
    print("\\toprule")
    row("Planning period", [month(s["period"]) for s in stats])
    print("\\midrule")
    row("Exceptions", per(lambda s: str(s["exceptions"])))
    row("Activities", per(lambda s: str(sum(s["activities"].values()))))
    # the day and night duties are not in the table: october.day-duties, october.night-duties
    row("Assignments (min.\\,/\\,des.)", per(lambda s: slash(s["slots_min"], s["slots_desired"])))
    row("Pre-assigned (rows\\,/\\,rules)",
        per(lambda s: with_parts(s["fixed_rows"] + s["duty_rules"], s["fixed_rows"], s["duty_rules"])))
    row("Absence days (input\\,/\\,late)",
        per(lambda s: with_parts(sum(s["absences"].values()),
                                 sum(s["absences"].values()) - sum(s["absences_late"].values()),
                                 sum(s["absences_late"].values()))))
    # the reasons of the absences are not in the table: october.absences-holiday and the others
    print("\\bottomrule")
    print("\\end{tabular}")
    print("\\end{table}")


# ------------------------------------------------------------------ macros

def macro_values(s: dict) -> dict[str, int]:
    """Name -> value of one period, in CamelCase (common.key_of makes the key)."""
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
        # the unit's rules written with the planner, and those of stability (added by the
        # system when a roster is approved)
        "PlannerUnitRules": sum(s["unit_rules"].values()) - s["stability_rules"],
        "StabilityRules": s["stability_rules"],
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
        "AbsencesRequestedLate": s["late_requests"],
        "PlannerLevels": len(s["planner_levels"]),
        **{"BelowDesired" + camel(area): n for area, n in s["below_desired"].items()},
        **{"Absences" + camel(name): s["absences"].get(code, 0)
           for code, name in REASON_NAMES.items()},
        "MonthRules": sum(s["month_rules"].values()),
        "CarriedRules": s["carried"],
        "DisabledRules": s["month_other"].get("disabled", 0),
        # the rules of the previous month still in force: carried over and not disabled
        "KeptRules": s["carried"] - s["month_other"].get("disabled", 0),
        "Rules": sum(s["unit_rules"].values()) + sum(s["month_rules"].values()),
        **{"Rules" + k.title(): s["unit_rules"].get(k, 0) + s["month_rules"].get(k, 0)
           for k in ("strict", "hard", "soft")},
        "BuiltInRules": BUILT_IN,
        "RosterAssignments": s["roster_size"],
        "Batches": len(s["batches"]),
        **noted(s["batches"]),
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
                   # the time the tool printed to the planner: the conflict search only
                   **({f"DiagTimeShown{ordinal}": f"{d['printed']:.1f}"} if d["printed"] else {}),
                   f"DiagConflicts{ordinal}": d["conflicts"],
                   f"DiagInstances{ordinal}": sum(d["sizes"]),
                   f"DiagConflictSize{ordinal}": max(d["sizes"], default=0),
                   f"DiagCorrectionsListed{ordinal}": d["corrections_listed"],
                   # derived, not found by the tool (which lists at most max_corrections):
                   # with disjoint conflicts, a minimal correction relaxes one instance of each
                   f"DiagCorrections{ordinal}": prod(d["sizes"]) if d["sizes"] else 0}
    if c := s["comparison"]:
        values |= {"DiffNewAssignments": c["new"], "DiffRemovedAssignments": c["removed"],
                   "DiffPhysicians": c["physicians"], "DiffDays": c["days"],
                   "DiffNewOnPackageDays": c["new_on_package_days"],
                   "DiffOtherDays": c["other_days"],
                   "OldRosterViolations": c["old_on_new_absences"]}
    for rid, (n, violated) in s["rule_checks"].items():
        name = camel(rid.removeprefix("month."))
        values[f"{name}Instances"] = n
        if violated is not None:
            values[f"{name}Violated"] = violated
    limits = {o["limit"] for o in s["optimizations"] if o["limit"]}
    if len(limits) == 1:
        limit = limits.pop()
        values["OptTimeLimit"] = int(limit) if float(limit).is_integer() else limit
    for ordinal, o in zip(ORDINALS, s["optimizations"]):
        values[f"OptTime{ordinal}"] = round(o["seconds"])
        if o["limit"]:  # the time limit of each run (the month's OptTimeLimit when they agree)
            values[f"OptLimit{ordinal}"] = int(o["limit"]) if float(o["limit"]).is_integer() \
                else o["limit"]
        values |= {f"OptCost{camel(level)}{ordinal}": cost for level, cost in o["costs"].items()}
    return values


def noted(batches: list[dict]) -> dict[str, int]:
    """Totals of what the LLM noted in the batches of a month, by kind; nothing for a month
    whose batches were not read (batch-notes.yaml describes October only)."""
    if not any(b["note"] for b in batches):
        return {}
    found = Counter({f"Noted{kind}": 0 for kind in NOTED.values()})
    for b in batches:
        for item in b["note"].split("\\newline ") if b["note"] else []:
            n, _, what = item.partition(" ")
            if n.isdigit():
                if what not in NOTED:
                    raise SystemExit(f"batch-notes.yaml: unknown kind {what!r}")
                found[f"Noted{NOTED[what]}"] += int(n)
    return dict(found)


def camel(name: str) -> str:
    """personal_strong -> PersonalStrong, as macro names allow letters only."""
    return "".join(part.title() for part in re.split(r"[^A-Za-z]+", name) if part)


UNIT_LEVEL = {"DimensionValues", "Contracts", "Sites", "Areas", "Pathologies", "Resources",
              "OverlapPairs", "Physicians", "Staff", "FixedTerm", "Residents", "PhysiciansNoPathology",
              "TemplateActivities", "UnitRules", "PlannerUnitRules", "StabilityRules",
              "BuiltInRules", "OptTimeLimit"}


def print_macros(stats: list[dict]) -> None:
    """The values as keys (values.sty): unit.physicians for the unit, october.activities for
    a month; no thousands separator."""
    def month(s):
        return calendar.month_name[int(s["period"].split("-")[1])]

    def value(name, v):
        define(name, v, thousands=None)

    per_period = [(month(s), macro_values(s)) for s in stats]
    print("% Generated by scripts/counts.py --macros: do not edit by hand.")
    print("% Use as \\val{unit.physicians} physicians, or \\valword{unit.sites} sites.")
    print("% Unit")
    for name in macro_values(stats[-1]):
        if name not in UNIT_LEVEL:
            continue
        found = {v.get(name) for _, v in per_period}
        if len(found) == 1:
            value(name, found.pop())
        else:
            print(f"% {name} changes between months: defined per month below")
    for label, values in per_period:
        print(f"% {label}")
        for name, v in values.items():
            changes = len({w.get(name) for _, w in per_period}) > 1
            if name not in UNIT_LEVEL or changes:
                value(name + label, v)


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

    # the rows of one batch name (the preferences, one approval per level) become one row
    merged = []
    for b in s["batches"]:
        same = next((m for m in merged if m["name"] == b["name"] and m["scope"] == b["scope"]), None)
        if same is None:
            merged.append(b | {"kinds": Counter(b["kinds"]), "rows": [b]})
        else:
            same["kinds"] += b["kinds"]
            same["sentences"] = (same["sentences"] or 0) + (b["sentences"] or 0)
            same["rows"].append(b)

    def block(title, batches):
        """One tabular: the batches of a scope in the order of approval, and their total."""
        print("\\begin{tabular}[t]{@{}lrcl@{}}")
        print("\\toprule")
        row(title, "Sent.", "Rules", "Level")
        print("\\midrule")
        total, sentences = Counter(), 0
        for m in batches:
            total += m["kinds"]
            sentences += m["sentences"] or 0
            levels = {lv for b in m["rows"] for lv in (b["levels"] or {b["level"]: 1})}
            # a row whose soft rules are at several levels: "mixed"
            level = "mixed" if len(levels) > 1 else ent(m["level"])
            row(m["name"], m["sentences"] if m["sentences"] is not None else "--",
                kinds(m["kinds"]), level)
        print("\\midrule")
        row("Total", sentences, kinds(total), "")
        print("\\bottomrule")
        print("\\end{tabular}", end="")

    print("% Generated by scripts/counts.py --batches: do not edit by hand.")
    print("% Levels use the paper's \\ent macro.")
    print("\\begin{table}[t]")
    print("\\centering")
    print(f"\\caption{{Rules entered for {month}, by batch, in the order of approval "
          "(Sent.: the planner's sentences; Rules: \\mbox{strict/hard/soft}; "
          "Level: of the soft rules).}")
    print(f"\\label{{{LABEL_BATCHES}}}")
    print("\\setlength{\\tabcolsep}{2.5pt}\\tablesize")
    # two blocks side by side: the rules of the unit, then those of the period
    block("Unit rules", [m for m in merged if m["scope"] == "unit"])
    print("\\hfill")
    block("Planning period rules", [m for m in merged if m["scope"] != "unit"])
    print()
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