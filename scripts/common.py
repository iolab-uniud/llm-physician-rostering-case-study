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


def define(name: str, value) -> None:
    """A LaTeX macro \\Num<name>, and \\Num<name>Word for small counts."""
    shown = f"{value:,}" if isinstance(value, int) and value >= 1000 else value
    print(f"\\newcommand{{\\Num{name}}}{{{shown}}}")
    if isinstance(value, int) and (words := in_words(value)) is not None:
        print(f"\\newcommand{{\\Num{name}Word}}{{{words}}}")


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
