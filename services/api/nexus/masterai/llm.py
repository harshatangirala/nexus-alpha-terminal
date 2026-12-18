"""Optional LLM CIO: Claude reviews the fund after the close with read-only tools and writes a memo.

Off unless ANTHROPIC_API_KEY is set (the same client as the analyst, nexus/analyst.py) AND the owner switches it on in the
Master AI controls. Bounded: at most MAX_STEPS model calls per review and MAX_RUNS_PER_DAY reviews. Its only lever is
to REDUCE risk for the next session: a risk multiplier in [0.25, 1.0] and a list of agents to pause. It cannot add
risk, change limits, place orders or call anything outside the five read-only tools below. What leaves the machine:
the fund's own paper numbers, agent statistics and knowledge-card text (no credentials, no personal data).
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable

log = logging.getLogger(__name__)
MAX_STEPS = 6
MAX_RUNS_PER_DAY = 2
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM = """You are the chief investment officer reviewing a PAPER-TRADING multi-agent fund on Indian markets (NSE/BSE),
INR 50 lakh corpus. Agents propose trades; a quarter-Kelly sizer and hard risk limits already apply. Use the tools to look
at the fund before you write. Be specific and quantitative, cite the numbers you used, and be sceptical: a few trades
prove nothing, backtests are survivorship-biased and long-only results are mostly market beta.

Write a short memo (under 300 words): what drove today's P&L after charges, which agents look broken or overfitted,
risk concentrations (Greeks, VaR, margin), and what to watch tomorrow. Then end with exactly one fenced JSON block:
```json
{"risk_multiplier": <number 0.25-1.0>, "pause_agents": [<agent ids>], "reason": "<one sentence>"}
```
risk_multiplier 1.0 means no change. You can only reduce risk; anything else is ignored."""


def _tool(name: str, desc: str, props: dict, required: list[str]) -> dict:
    return {"name": name, "description": desc,
            "input_schema": {"type": "object", "properties": props, "required": required, "additionalProperties": False}}


TOOLS = [
    _tool("fund_state", "NAV, gross/net P&L, charges, margin, exposure, Greeks and VaR of the paper fund.", {}, []),
    _tool("agent_board", "Every agent's live and backtest statistics, posterior win rate, multiplier and status.", {}, []),
    _tool("open_positions", "Open trades with legs, marks and unrealised P&L.", {}, []),
    _tool("recent_trades", "Closed trades, newest first, optionally for one agent.",
          {"agent": {"type": "string", "description": "agent id, e.g. VRP_CONDOR"},
           "limit": {"type": "integer", "minimum": 1, "maximum": 50}}, []),
    _tool("search_knowledge", "BM25 search over knowledge cards (Hull-chapter methods, fund rules) and the trade journal.",
          {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 10}}, ["query"]),
]
JSON_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)


def parse_directive(text: str, agent_ids: set[str]) -> dict:
    """Extract and clamp the memo's directive; only risk reductions survive."""
    out = {"risk_multiplier": 1.0, "pause_agents": [], "reason": None, "parsed": False}
    m = JSON_BLOCK.findall(text or "")
    if not m:
        return out
    try:
        d = json.loads(m[-1])
    except json.JSONDecodeError:
        return out
    try:
        rm = float(d.get("risk_multiplier", 1.0))
    except (TypeError, ValueError):
        rm = 1.0
    out["risk_multiplier"] = min(1.0, max(0.25, rm))
    out["pause_agents"] = [a for a in (d.get("pause_agents") or []) if isinstance(a, str) and a in agent_ids][:10]
    out["reason"] = str(d.get("reason") or "")[:300]
    out["parsed"] = True
    return out


class LlmCio:
    def __init__(self, analyst, tools: Callable[[str, dict], Any]) -> None:
        self.analyst, self.tools = analyst, tools
        self.runs: dict[str, int] = {}
        self.last: dict | None = None

    @property
    def configured(self) -> bool:
        return bool(getattr(self.analyst, "configured", False))

    def status(self, enabled: bool) -> dict:
        return {"configured": self.configured, "enabled": enabled and self.configured,
                "model": getattr(self.analyst.settings, "ai_model", None) if self.analyst else None,
                "note": None if self.configured else "Set ANTHROPIC_API_KEY in .env and restart to make the LLM CIO available.",
                "last": self.last}

    async def review(self, day: str, agent_ids: set[str]) -> dict:
        if not self.configured:
            return {"ok": False, "error": "not configured"}
        if self.runs.get(day, 0) >= MAX_RUNS_PER_DAY:
            return {"ok": False, "error": f"daily limit of {MAX_RUNS_PER_DAY} reviews reached"}
        self.runs[day] = self.runs.get(day, 0) + 1
        client = self.analyst.client()
        model = self.analyst.settings.ai_model
        messages: list[dict] = [{"role": "user", "content": f"Review the fund for {day}. Use the tools first."}]
        usage = {"input_tokens": 0, "output_tokens": 0}
        calls = []
        response = None
        stop = None
        for _step in range(MAX_STEPS):
            response = await client.beta.messages.create(
                model=model, max_tokens=8000, system=SYSTEM, tools=TOOLS, messages=messages,
                thinking={"type": "adaptive"}, output_config={"effort": "medium"}, betas=[FALLBACK_BETA], fallbacks="default")
            usage["input_tokens"] += getattr(response.usage, "input_tokens", 0) or 0
            usage["output_tokens"] += getattr(response.usage, "output_tokens", 0) or 0
            stop = response.stop_reason
            if stop != "tool_use":
                break
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                try:
                    out, ok = self.tools(block.name, dict(block.input)), True
                except Exception as exc:          # a tool error goes back to the model; it never stops the loop
                    out, ok = {"error": str(exc)[:300]}, False
                calls.append({"tool": block.name, "ok": ok})
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out, default=str)[:50000],
                                **({} if ok else {"is_error": True})})
            messages.append({"role": "user", "content": results})
        else:
            stop = "max_steps"
        text = "\n".join(b.text for b in response.content if b.type == "text").strip() if response is not None else ""
        directive = parse_directive(text, agent_ids)
        self.last = {"day": day, "memo": text, "directive": directive, "usage": usage, "tool_calls": calls, "stop_reason": stop,
                     "model": getattr(response, "model", None)}
        return {"ok": True, **self.last}
