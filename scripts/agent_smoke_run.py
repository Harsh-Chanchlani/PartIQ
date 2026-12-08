"""
Design-agent smoke run: send the five reference prompts through the project API and record the replies.

    python scripts/agent_smoke_run.py                       # live Qwen (LLM_MODE from Backend/.env)
    python scripts/agent_smoke_run.py --out /tmp/smoke.md   # write somewhere else
    python scripts/agent_smoke_run.py --prompts catalogue --data-dir ../PartIQ-catalogue/Backend/data
                                                            # the catalogue-expansion check (3 new projects)

Runs in-process against the FastAPI app with a throwaway projects database and runtime folder, so the developer
database is untouched. Turns 2-4 are follow-ups in the bird-scarer project; the others start new projects.
Each turn records the lookup trace (get_part / search_parts / ask_datasheet, with cited pages).
The output never contains the LLM URL or key.
"""

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CATALOGUE_TURNS = [  # catalogue-expansion smoke check: which parts are chosen from the 52-part catalogue
    ("new", "make an agricultural bird scarer that works on motion and runs on battery"),
    ("new", "build a dustbin that opens its lid when a hand comes near"),
    ("new", "a fan that turns on when it gets hot"),
]

TURNS = [
    ("new", "make an agricultural bird scarer that works on motion and runs on battery"),
    ("follow", "make it better"),
    ("follow", "there's no wiring output"),
    # lookup checks: expect ask_datasheet on pir_hc_sr501 and get_part on arduino_uno_r3, with cited pages
    ("follow", "Can the PIR sensor trigger an Arduino Uno directly?"),
    ("new", "build a dustbin that opens its lid when a hand comes near"),
    ("new", "remind me to water my plants"),
    # lookup check: expect supply-range lookups before the controller / power choice
    ("new", "make a bird scarer that works on motion and runs on 4 AA batteries"),
]


def summarise(prompt: str, kind: str, code: int, seconds: float, body: dict) -> list[str]:
    lines = [f"## {'New project' if kind == 'new' else 'Follow-up'}: \"{prompt}\"", "",
             f"HTTP {code} · {seconds:.1f} s · status `{body.get('status')}` · intent `{body.get('intent')}`", ""]
    if code >= 300:
        return lines + ["```", json.dumps(body, indent=2)[:2000], "```", ""]
    lines += ["**Reply**", "", *[f"> {line}" if line else ">" for line in (body.get("reply") or body.get("question") or "").splitlines()], ""]
    if body.get("next_actions"):
        lines.append("Buttons: " + " · ".join(f"`{a['label']}`" + (" (new project)" if a["kind"] == "new_project" else "")
                                              for a in body["next_actions"]))
        lines.append("")
    trace = body.get("trace") or []
    if trace:
        lines.append(f"**How I decided** ({len(trace)} lookups)")
        lines.append("")
        for t in trace:
            cites = "; ".join(f"{c['file']} p.{c['page']}" for c in t.get("citations", []))
            lines.append(f"- `{t['step']}` {t['tool']}({json.dumps(t['args'], ensure_ascii=False)}): {t['summary']}"
                         + (f" [{cites}]" if cites else "") + (" (cached)" if t.get("cached") else ""))
        lines.append("")
    else:
        lines += ["No lookups were made.", ""]
    impact = body.get("impact")
    if impact:
        lines += [f"Change: {impact.get('summary') or impact.get('requested')}",
                  f"Rebuilt: {', '.join(impact['rebuilt_artifacts']) or 'nothing'} · Reused: {', '.join(impact['reused_artifacts']) or 'nothing'}", ""]
    result = (body.get("version") or {}).get("result")
    if not result:
        return lines
    design = result.get("design") or {}
    plan = result.get("plan") or {}
    lines += [f"Version {body['version']['version_number']} · mode `{result.get('mode')}` · design status `{design.get('status')}`", ""]
    if plan:
        lines.append(f"Plan: {plan.get('plain_language_restatement') or plan.get('goal_summary')}")
        lines.append("Functions: " + "; ".join(f["name"] for f in plan.get("functions", [])))
        if plan.get("assumptions"):
            lines.append("Assumptions: " + "; ".join(plan["assumptions"]))
        lines.append("")
    lines += ["| Ref | Part | Function | Label |", "|---|---|---|---|"]
    lines += [f"| {p.get('ref')} | {p['component_id']} | {p.get('function') or p['role']} | {p.get('provenance') or '-'} |"
              for p in result["parts"]]
    lines += [f"| {o['ref']} | {o['generic_name']} (not in catalogue) | {o['function']} | {o['provenance']} |"
              for o in result.get("off_catalogue", [])]
    wiring = result["wiring"]
    resolved = [w for w in wiring if not w.get("unresolved")]
    count = lambda label: sum(w.get("provenance") == label for w in resolved)  # noqa: E731
    lines += ["", f"Wiring: {len(wiring)} wires: VERIFIED {count('VERIFIED')} · AI_PROPOSED {count('AI_PROPOSED')} · "
              f"AI_SUGGESTED {count('AI_SUGGESTED')} · unresolved {len(wiring) - len(resolved)}"]
    unresolved = [w for w in wiring if w.get("unresolved")]
    lines += [f"- unresolved {w['from_ref']}.{w['from_pin']} → {w['to_ref']}.{w['to_pin']}: {w.get('reason')}" for w in unresolved[:8]]
    totals = {s: sum(c["status"] == s for c in result["checks"]) for s in ("PASS", "WARN", "FAIL", "UNKNOWN")}
    lines += ["", "Check summary: " + " · ".join(f"{k} {v}" for k, v in totals.items())]
    checks = [c for c in result["checks"] if c["status"] != "PASS"]
    lines += ["", "Checks not passing: " + ("none" if not checks else "")]
    lines += [f"- {c['status']} {c['rule_id']}: {c['message']}" for c in checks[:10]]
    return lines + [""]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=ROOT / "Docs" / "AGENT_SMOKE_RUN.md")
    parser.add_argument("--prompts", choices=("agent", "catalogue"), default="agent",
                        help="agent: the conversation smoke run; catalogue: the catalogue-expansion check")
    parser.add_argument("--data-dir", type=Path, help="use another Backend/data folder (e.g. a catalogue branch)")
    parser.add_argument("--append", action="store_true", help="append to --out instead of replacing it")
    args = parser.parse_args()

    runtime = Path(tempfile.mkdtemp(prefix="agent_smoke_"))
    os.environ.update(DATABASE_URL=f"sqlite:///{runtime / 'smoke.db'}", RUNTIME_DIR=str(runtime), DESIGN_AGENT="true")
    if args.data_dir:
        os.environ["DATA_DIR"] = str(args.data_dir.resolve())
    turns = CATALOGUE_TURNS if args.prompts == "catalogue" else TURNS
    from fastapi.testclient import TestClient

    from Backend.app.config import get_settings
    from Backend.app.llm import get_llm
    from Backend.app.main import app

    get_settings.cache_clear()
    settings = get_settings()
    health = get_llm().health()
    if settings.llm_mode == "live" and not health.get("ok"):
        print(f"LLM not reachable: {health.get('error')}", file=sys.stderr)
        return 1
    client = TestClient(app)
    client.__enter__()  # run the app's startup: LLM capability probe and retrieval preload, as in production
    if settings.llm_mode == "live":
        time.sleep(20)  # let the probe (tool calls?) and the model preload finish before the first prompt
    from Backend.app.catalogue import default_catalogue

    title = "Catalogue expansion check" if args.prompts == "catalogue" else "Design agent smoke run"
    doc = [f"# {title}" if not args.append else f"## {title}", "",
           f"Catalogue: {len(default_catalogue().all())} parts.", "",
           f"{datetime.now():%Y-%m-%d %H:%M} · LLM mode `{settings.llm_mode}` · model `{settings.llm_model}` · "
           f"capabilities `{health.get('capabilities')}` · budget {settings.agent_budget_seconds:g} s", "",
           "Replies are pasted as returned by the API (`reply`). Generated by `scripts/agent_smoke_run.py`.", ""]
    project_id = None
    for kind, prompt in turns:
        start = time.monotonic()
        if kind == "new":
            response = client.post("/api/projects", json={"message": prompt})
        else:
            response = client.post(f"/api/projects/{project_id}/messages", json={"message": prompt})
        seconds = time.monotonic() - start
        body = response.json()
        if kind == "new" and response.status_code < 300:
            project_id = body["project"]["id"]
        print(f"{response.status_code} {seconds:5.1f}s {body.get('status')} {body.get('intent')}: {prompt}")
        doc += summarise(prompt, kind, response.status_code, seconds, body)
    text = "\n".join(doc) + "\n"
    if args.append and args.out.exists():
        text = args.out.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + text
    args.out.write_text(text, encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
