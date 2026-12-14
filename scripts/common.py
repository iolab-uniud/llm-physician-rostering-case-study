"""Shared helpers: locate sessions and read the exported conversations."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def sessions() -> list[Path]:
    """The session folders, in order (session-1, session-2, ...)."""
    found = [p for p in ROOT.glob("session-*") if p.is_dir()]
    return sorted(found, key=lambda p: int(p.name.split("-")[1]))


def load_conversation(session: Path) -> dict:
    with open(session / "conversation.json", encoding="utf-8") as f:
        return json.load(f)


def text_of(content) -> str:
    """The text of a tool result, whether a string or a list of blocks."""
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content if isinstance(b, dict))
    return str(content)


def tool_calls(conversation: dict):
    """Yield (message index, tool name, input, result text) for every tool call."""
    pending = {}
    for i, message in enumerate(conversation["messages"]):
        if not isinstance(message["content"], list):
            continue
        for block in message["content"]:
            if block.get("type") == "tool_use":
                pending[block["id"]] = (i, block["name"], block.get("input", {}))
            elif block.get("type") == "tool_result":
                call = pending.pop(block["tool_use_id"], None)
                if call:
                    yield (*call, text_of(block.get("content")))


CONTEXT = re.compile(r"\[Contesto\].*?\[/Contesto\]", re.S)
INTERFACE = "[Interfaccia]"


def planner_messages(conversation: dict) -> tuple[int, int]:
    """Count (typed messages, interface-only messages) of the planner.

    The recap at the start of a session and the notes the interface adds
    ("[Interfaccia] ...") are not typed by the planner. A message with both a
    note and typed text counts as typed; clicks on the choices offered by the
    LLM arrive as typed text and count as typed too.
    """
    typed = interface_only = 0
    for message in conversation["messages"]:
        if message["role"] != "user" or not isinstance(message["content"], str):
            continue
        lines = [l for l in CONTEXT.sub("", message["content"]).splitlines() if l.strip()]
        if any(not l.startswith(INTERFACE) for l in lines):
            typed += 1
        elif lines:
            interface_only += 1
    return typed, interface_only

SESSION_NAMES = ["One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"]
ORDINALS = "First Second Third Fourth Fifth Sixth Seventh Eighth Ninth Tenth".split()
MONTHS = ("January February March April May June July August September October November "
          "December").split()
WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+")



def key_of(name: str, topic: tuple[str, str] | None = None) -> str:
    """The key of a value, from its name in CamelCase: OptTimeFirstOctober ->
    october.opt-time.1; with the topic ("Asp", "asp"), AspGroundAtomsOctober ->
    asp.october.ground-atoms.

    A key is <context>.<name>[.<index>]: the context is unit, a month, session-<n> or total
    (a topic, for the measures, comes before it); the name is the rest of the name in lower
    case with hyphens; an ordinal (First, Second, ...) becomes the index.
    """
    words = WORD.findall(name)
    if "".join(words) != name:
        raise SystemExit(f"cannot split the name {name}")
    head = []
    if topic:
        if words[0] != topic[0]:
            raise SystemExit(f"{name}: expected a name starting with {topic[0]}")
        words, head = words[1:], [topic[1]]
    context = "unit"
    if words[-1] in MONTHS:
        context = words.pop().lower()
    elif words[-1] == "Total":
        context = words.pop().lower()
    elif len(words) > 1 and words[-2] == "Session" and words[-1] in SESSION_NAMES:
        context = f"session-{SESSION_NAMES.index(words.pop()) + 1}"
        words.pop()
    index = []
    if words and words[-1] in ORDINALS:
        index = [str(ORDINALS.index(words.pop()) + 1)]
    if not words:
        raise SystemExit(f"{name}: nothing left for the name of the key")
    if topic and context == "unit":
        return ".".join([*head, "-".join(w.lower() for w in words), *index])
    return ".".join([*head, context, "-".join(w.lower() for w in words), *index])


def define(name: str, value, topic: tuple[str, str] | None = None,
           thousands: int | None = 1000) -> None:
    """A value of the paper, \\setvalue{key}{value} (values.sty), read with \\val{key}, or
    \\valword{key} in words. Integers from `thousands` on get a thousands separator (None:
    never)."""
    key = key_of(name, topic)
    if thousands is not None and isinstance(value, int) and value >= thousands:
        shown = f"{value:,}"
    else:
        shown = value
    print(f"\\setvalue{{{key}}}{{{shown}}}")


def is_error(text: str) -> bool:
    """A tool result that reports a failure (the server's errors start with ERROR)."""
    return text.lstrip().startswith(("ERROR", "Error"))


def planner_words(content: str) -> str:
    """What the planner typed in a message: without the recap and the interface's notes."""
    lines = CONTEXT.sub("", content).splitlines()
    return "\n".join(x for x in lines if not x.startswith(INTERFACE)).strip()


def read_log(root: Path = ROOT) -> list[dict]:
    """The workspace's log: every tool call on the server, oldest first."""
    with open(root / "workspace" / "log.jsonl", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]
