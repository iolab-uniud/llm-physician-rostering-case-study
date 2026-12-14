"""The late change of November in the web interface, as the planner saw it just before the
final approval: the comparison card between the roster approved first and the new one, and
next to it the doctors' grid of 23 November, only the doctors whose day changed.

Starts EunomIA (the checkout given, the code of the sessions: 610bc1c) on a scratch copy of
the workspace, without any language model, puts that copy back to just before the final
approval (the roster approved and the reference are the first one, the previous assignments
are its own), logs in as a scratch planner, shows the new roster, compares it with the first
and saves two PNGs at twice the resolution, to set side by side:

- fig-late-change.png: the comparison card, made compact: the costs, the verdict and the
  counts, one under the other; the legend of the grids, the link to the assistant and the
  switch are hidden.
- fig-late-change-doctors.png: the doctors' grid with the differences highlighted (each changed
  cell split in two: the roster approved first on the left, the new one on the right), only
  the rows with a changed cell on the days shown and only those days, wider and taller so the
  names can be read whole.

Only the layout of the page is changed before the shot; the cells, colours and texts are the
app's own.

    uv run --with playwright python scripts/screenshot_late_change.py <eunomia> [--browser PATH]

Nothing of the case study is changed: the copy, the users and the servers live in a
temporary folder, removed at the end.
"""

import argparse
import asyncio
import csv
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
WORKSPACE = HERE / "workspace"
MONTH = "2026-11"
FIRST = "20261214-171059"  # the roster approved first
NEW = "20261214-171623"  # the roster after the late absences, approved at the end
OUT = HERE / "figures" / "fig-late-change.png"
GRID = HERE / "figures" / "fig-late-change-doctors.png"
DAYS = ["d23"]  # the grid's column shown: 23 November, the day that changed

# The card made compact: its texts under the table, without the legend, the link to the
# assistant and the switch.
COMPACT_CARD = """card => {
  const hide = ['Costs computed again', "In the doctors'", 'Highlight the differences'];
  for (const e of card.querySelectorAll('*')) {
    const t = (e.innerText || '').trim();
    if (e.children.length > 3) continue;
    if (!(hide.some(h => t.startsWith(h)) || t.endsWith('Have the difference explained'))) continue;
    let x = e;
    while (x.parentElement && x.parentElement.innerText.trim() === t) x = x.parentElement;
    x.style.display = 'none';
  }
  const row = card.querySelector('.no-wrap');
  if (row) { row.classList.remove('no-wrap'); row.style.flexDirection = 'column'; }
  card.style.width = 'fit-content';
}"""

# The grid made compact: only the rows with a changed cell on the days given and only those
# days, wider and taller: the region shot has the size given (that of the card, so the two
# figures match at any scale), the days share its width and the rows its height; returns
# the region to shoot.
COMPACT_GRID = """a => {
  const {days, width, height} = a;
  const changed = c => (c.getAttribute('style') || '').includes('rgb(249, 115, 22)')
                       || c.innerHTML.includes('f97316');
  const keep = new Set();
  for (const d of days) for (const c of document.querySelectorAll(`.ag-cell[col-id="${d}"]`))
    if (changed(c)) keep.add(c.closest('.ag-row').getAttribute('row-index'));
  const order = [...keep].map(Number).sort((x, y) => x - y).map(String);
  const headerHeight = document.querySelector('.ag-header').getBoundingClientRect().height;
  const rowHeight = (height - headerHeight - 2) / order.length;
  for (const row of document.querySelectorAll('.ag-row')) {
    const i = order.indexOf(row.getAttribute('row-index'));
    if (i < 0) { row.style.display = 'none'; continue; }
    row.style.transform = `translateY(${i * rowHeight}px)`;
    row.style.height = `${rowHeight}px`;
  }
  const view = document.querySelector('.ag-body-horizontal-scroll-viewport');
  const base = view.scrollLeft;
  const firstCell = document.querySelector('.ag-header-cell');
  const first = firstCell.getAttribute('col-id');
  const fw = firstCell.getBoundingClientRect().width;
  const dayWidth = (width - fw - 2) / days.length;
  const place = (sel, cells) => {
    for (const c of document.querySelectorAll(sel)) {
      if (c.getAttribute('col-id') === first) {
        if (cells) c.style.height = `${rowHeight}px`;
        continue;
      }
      const k = days.indexOf(c.getAttribute('col-id'));
      if (k < 0) { c.style.display = 'none'; continue; }
      c.style.left = `${base + k * dayWidth}px`;
      c.style.width = `${dayWidth}px`;
      if (cells) c.style.height = `${rowHeight}px`;
    }
  };
  place('.ag-cell', true);
  place('.ag-header-cell', false);
  const root = document.querySelector('.ag-root-wrapper').getBoundingClientRect();
  return {x: root.x, y: root.y, width, height,
          rows: order.length};
}"""
SCROLL_END = """() => { for (const e of document.querySelectorAll(
  '.ag-body-horizontal-scroll-viewport, .ag-grid-viewport')) e.scrollLeft = e.scrollWidth; }"""
PLANNER = "asclepius"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def before_final_approval(unit: Path):
    """The copy as it was before the final approval: approved and reference the first roster,
    the previous assignments its own."""
    period = unit / "periods" / MONTH
    log = [json.loads(line) for line in (unit / "log.jsonl").open()]
    first = next(e for e in log if e["tool"] == "approve_roster"
                 and e["args"].get("version") == FIRST)
    state = json.loads((period / "state.json").read_text())
    state["approved_roster"] = {**state["approved_roster"], "id": FIRST,
                                "time": first["time"].replace("Z", "+00:00")}
    state["reference"] = FIRST
    (period / "state.json").write_text(json.dumps(state, indent=2, ensure_ascii=False))
    roster = json.loads((period / "rosters" / f"{FIRST}.json").read_text())["roster"]
    with (period / "data" / "previous.csv").open("w", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(["doctor", "activity"])
        out.writerows(sorted(map(tuple, roster)))
    for name in ("solver_cache.json", "check.json"):
        (period / name).unlink(missing_ok=True)


def users(eunomia: Path, env: dict, password: str):
    """An administrator (the app asks for one) and the planner, both scratch."""
    code = ("import sys, secrets; from rrl.web import users as u\n"
            "u.create_admin('admin', 'Admin', secrets.token_urlsafe(16))\n"
            f"u.add_user({PLANNER!r}, 'planner', 'Asclepius', unit='Epidaurus', language='en')\n"
            f"u.set_password({PLANNER!r}, sys.stdin.read())\n")
    subprocess.run(["uv", "run", "--quiet", "--extra", "web", "python", "-c", code],
                   cwd=eunomia, env=env, input=password, text=True, check=True)


def wait(url: str, seconds: int = 120):
    end = time.time() + seconds
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=2)
            return
        except Exception:
            time.sleep(1)
    sys.exit(f"{url} did not answer")


def hhmm(version: str) -> str:
    return f"{version[9:11]}:{version[11:13]}"


async def shoot(url: str, password: str, browser: str | None):
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=browser)
        page = await b.new_page(viewport={"width": 1600, "height": 1000},
                                device_scale_factor=2)
        await page.goto(f"{url}/login")
        fields = page.locator("input")
        await fields.nth(0).fill(PLANNER)
        await fields.nth(1).fill(password)
        await fields.nth(1).press("Enter")
        await page.get_by_text("Doctors", exact=True).first.wait_for(timeout=60000)
        await page.get_by_text("Doctors", exact=True).first.click()
        shown = page.locator(".q-select", has_text="14 Dec").first
        await shown.wait_for(timeout=60000)
        if hhmm(NEW) not in await shown.inner_text():
            await shown.click()
            await page.locator(".q-item", has_text=hhmm(NEW)).first.click()
        await page.get_by_label("Compare with…").click()
        await page.locator(".q-item", has_text=hhmm(FIRST)).first.click()
        level = page.get_by_text("Level", exact=True).first
        await level.wait_for(timeout=180000)  # the costs of both are computed again
        await page.get_by_text("Highlight the differences").click()  # fade what is the same
        await page.wait_for_timeout(1500)
        await page.set_viewport_size({"width": 1600, "height": 1800})  # the whole grid
        await page.wait_for_timeout(2500)
        card = page.locator(".q-card", has=level).first
        await card.evaluate(COMPACT_CARD)
        await page.wait_for_timeout(1000)
        OUT.parent.mkdir(exist_ok=True)
        await card.screenshot(path=str(OUT))
        card_box = await card.bounding_box()
        await page.evaluate(SCROLL_END)  # the end of the month into view
        await page.wait_for_timeout(1500)
        size = {k: -(-card_box[k] // 1) for k in ("width", "height")}  # whole pixels, as the card
        box = await page.evaluate(COMPACT_GRID, {"days": DAYS, **size})
        await page.wait_for_timeout(500)
        await page.screenshot(path=str(GRID), clip={k: box[k] for k in ("x", "y", "width", "height")})
        await b.close()
        return card_box, box


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("eunomia", type=Path, help="a checkout of EunomIA at 610bc1c")
    ap.add_argument("--browser", help="the Chromium to use, if not Playwright's own")
    args = ap.parse_args()
    eunomia = args.eunomia.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        shutil.copytree(WORKSPACE, tmp / "workspaces" / "Epidaurus")
        before_final_approval(tmp / "workspaces" / "Epidaurus")
        for d in ("web", "access"):
            (tmp / d).mkdir()
        mcp, web = free_port(), free_port()
        token, password = secrets.token_urlsafe(24), secrets.token_urlsafe(16)
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        env |= {"RRL_WORKSPACES": str(tmp / "workspaces"), "RRL_ACCESS": str(tmp / "access"),
                "RRL_WEB_DATA": str(tmp / "web"), "RRL_MCP_TOKEN": token,
                "RRL_WEB_SECRET": secrets.token_urlsafe(32), "RRL_LANGUAGE": "en",
                "RRL_PORT": str(mcp), "RRL_MCP_URL": f"http://127.0.0.1:{mcp}",
                "RRL_WEB_PORT": str(web)}
        users(eunomia, env, password)
        servers = [subprocess.Popen(["uv", "run", "--quiet", "--extra", "web", *cmd],
                                    cwd=eunomia, env=env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
                   for cmd in (["rrl-mcp", "--http"], ["rrl-web", "serve"])]
        try:
            wait(f"http://127.0.0.1:{web}/login")
            card, grid = asyncio.run(shoot(f"http://127.0.0.1:{web}", password, args.browser))
        finally:
            for s in servers:
                s.terminate()
            for s in servers:
                s.wait(timeout=30)
    print(f"{OUT.relative_to(HERE)}: the card, {card['width']:.0f} x {card['height']:.0f} CSS "
          "pixels; scale 2")
    print(f"{GRID.relative_to(HERE)}: the grid, {grid['rows']} doctors, {grid['width']:.0f} x "
          f"{grid['height']:.0f} CSS pixels; scale 2")


if __name__ == "__main__":
    main()
