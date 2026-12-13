"""Planner messages, LLM calls and token usage of each session.

Usage: uv run scripts/usage.py            # one row per session, tab-separated
       uv run scripts/usage.py --macros   # the same data as LaTeX macros

Every entry of a conversation's "usage" is one LLM call (one API response); its
token counts are those reported by the API. "input" is the uncached input only:
the input processed in total is input + cache_read + cache_write.

The time of a session is estimated from its events: the LLM calls and the tool calls of the
workspace's log on the session's period (the planner's own actions in the interface
included), from the creation of the conversation to its last LLM call. A gap of more than PAUSE minutes between two events is a pause, not work: the
active minutes are the sum of the shorter gaps, and the sittings are the stretches between
pauses; one shorter than a minute (a glance at a roster, the opening of the conversation) is
not one.
"""

import sys
from datetime import datetime

from common import in_words, load_conversation, planner_messages, read_log, sessions

FIELDS = ("input", "cache_read", "cache_write", "output")
SESSION_NAMES = "One Two Three Four Five Six Seven Eight Nine Ten".split()
PAUSE = 10  # minutes: a longer gap between two events is a pause
# US$ per million tokens of the model used in the sessions (Claude API list prices;
# cache writes with the 5-minute lifetime)
PRICE = {"input": 4.00, "cache_read": 0.20, "cache_write": 5.00, "output": 20.00}


def when(text: str) -> datetime:
    return datetime.strptime(text.replace("+00:00", "+0000"), "%Y-%m-%dT%H:%M:%S%z")


def activity(conversation: dict, log: list[dict]) -> tuple[int, int]:
    """(active minutes, sittings) of a conversation, from its LLM calls and the log."""
    calls = [when(u["time"]) for u in conversation["usage"]]
    created, last = when(conversation["created"]), max(calls)
    period = next((e["period"] for e in log if when(e["time"]) >= created), None)
    times = sorted(calls + [t for e in log if e["period"] == period
                            and created <= (t := when(e["time"])) <= last])
    gaps = [(b - a).total_seconds() / 60 for a, b in zip(times, times[1:])]
    sittings, length = [], 0.0
    for g in gaps + [PAUSE + 1]:  # a pause closes a sitting; the last one too
        if g > PAUSE:
            sittings.append(length)
            length = 0.0
        else:
            length += g
    return round(sum(sittings)), sum(x >= 1 for x in sittings)  # a minute at least


def session_usage(session, log: list[dict]) -> dict:
    """The figures of one session."""
    conversation = load_conversation(session)
    active, sittings = activity(conversation, log)
    usage = conversation["usage"]
    typed, interface_only = planner_messages(conversation)
    totals = {f: sum(entry.get(f, 0) for entry in usage) for f in FIELDS}
    first = datetime.strptime(usage[0]["time"], "%Y-%m-%dT%H:%M:%S%z")
    last = datetime.strptime(usage[-1]["time"], "%Y-%m-%dT%H:%M:%S%z")
    return {"name": session.name, "typed": typed, "interface_only": interface_only,
            "calls": len(usage), **totals,
            "first": usage[0]["time"], "last": usage[-1]["time"],
            "minutes": round((last - first).total_seconds() / 60),
            "active": active, "sittings": sittings}


def print_table(rows: list[dict]) -> None:
    header = ("session", "typed msgs", "interface msgs", "LLM calls",
              *FIELDS, "first call", "last call", "active min", "sittings")
    print("\t".join(header))
    for r in rows:
        print("\t".join(map(str, (r["name"], r["typed"], r["interface_only"], r["calls"],
                                  *(r[f] for f in FIELDS), r["first"], r["last"],
                                  r["active"], r["sittings"]))))


def macro_values(r: dict) -> dict:
    """Name -> value of the macros of one session (without the \\Num prefix and suffix)."""
    processed = r["input"] + r["cache_read"] + r["cache_write"]
    return {
        "PlannerMessages": r["typed"],
        "InterfaceMessages": r["interface_only"],
        "LLMCalls": r["calls"],
        "OutputTokens": r["output"],
        "OutputTokensK": f"{round(r['output'] / 1000)}k",
        "InputTokens": processed,                      # uncached + cache read + cache write
        "InputTokensM": f"{processed / 1e6:.1f}M",
        "CacheReadTokens": r["cache_read"],
        "UncachedInputTokens": r["input"],
        "CacheWriteTokens": r["cache_write"],
        "CachePercent": round(100 * r["cache_read"] / processed) if processed else 0,
        "CostUSD": f"{sum(r[k] * PRICE[k] for k in FIELDS) / 1e6:.2f}",
        "LLMMinutes": r["minutes"],                     # first to last LLM call
        "ActiveMinutes": r["active"],                   # pauses over PAUSE minutes left out
        "Sittings": r["sittings"],
    }


def print_macros(rows: list[dict]) -> None:
    def define(name, value):
        # large counts with a thousands separator, as in the text: 75,565
        shown = f"{value:,}" if isinstance(value, int) and value >= 10000 else value
        print(f"\\newcommand{{\\Num{name}}}{{{shown}}}")
        if isinstance(value, int) and (words := in_words(value)) is not None:
            print(f"\\newcommand{{\\Num{name}Word}}{{{words}}}")

    print("% Generated by scripts/usage.py --macros: do not edit by hand.")
    print("% Per session: \\NumLLMCallsSessionOne, \\NumOutputTokensKSessionTwo, ...;")
    print("% over all sessions: \\NumLLMCallsTotal, ...")
    for number, r in zip(SESSION_NAMES, rows):
        print(f"% {r['name']}")
        for name, value in macro_values(r).items():
            define(f"{name}Session{number}", value)
    print("% All sessions")
    total = {k: sum(r[k] for r in rows) for k in ("typed", "interface_only", "calls", "minutes", "active",
                                     "sittings", *FIELDS)}
    for name, value in macro_values(total).items():
        define(f"{name}Total", value)


def main() -> None:
    log = read_log()
    rows = [session_usage(s, log) for s in sessions()]
    if "--macros" in sys.argv[1:]:
        print_macros(rows)
    else:
        print_table(rows)


if __name__ == "__main__":
    main()