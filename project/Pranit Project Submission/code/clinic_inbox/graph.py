"""FR4: the hand-written StateGraph.

    START -> screen -> (urgent | agent <-> tools) -> record -> review (interrupt) -> execute -> END

Tools are rebuilt inside the nodes from the state's patient_id, which `run` takes from the
message row (the verified login). The model never sets patient_id.
"""

import json
from typing import Optional

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import interrupt

from . import db
from .flags import proposal_flags
from .prompts import SYSTEM_PROMPT, URGENT_REPLY, human_message
from .screen import explain
from .tools import PROPOSAL_TOOLS, make_tools

RECURSION_LIMIT = 24


class InboxState(MessagesState):
    message_id: str
    patient_id: str
    today: str                 # e.g. "2026-11-06 (Friday)"
    text: str
    flagged: bool
    screen_categories: list
    proposals: list            # fixed proposals from the urgent node
    final_proposals: list      # what reached the review pause (payloads)
    proposal_ids: list
    decision: Optional[dict]
    results: list


def _iso(today):
    return today[:10]


def collect_agent_proposals(messages):
    """Pick the agent's proposals from tool results. At most one appointment and one reply (the last);
    exactly one route, with a safe fallback. Returns (payloads, extra_flags)."""
    appointment, reply, routes = None, None, []
    for m in messages:
        if not isinstance(m, ToolMessage) or m.name not in PROPOSAL_TOOLS:
            continue
        try:
            data = json.loads(m.content)
        except (TypeError, ValueError):
            continue
        if not data.get("ok"):
            continue
        p = data["proposal"]
        if p["kind"] == "appointment":
            appointment = p
        elif p["kind"] == "reply":
            reply = p
        elif p["kind"] == "route":
            routes.append(p)
    extra = []
    if not routes:
        route = {"kind": "route", "queue": "front_desk", "priority": "routine",
                 "reason": "agent did not route; needs a person"}
        extra.append("agent_did_not_route")
    elif len(routes) > 1:
        urgent = [r for r in routes if r["queue"] == "urgent_nurse"]
        route = urgent[0] if urgent else routes[-1]
        extra.append("routed_multiple_times")
    else:
        route = routes[0]
    payloads = [p for p in (appointment, reply) if p] + [route]
    return payloads, extra


def build_graph(db_path, fhir, model=None, checkpointer=None):
    def tools_for(state):
        return make_tools(state["patient_id"], _iso(state["today"]), fhir, db_path, state["text"])

    def screen_node(state):
        cats = explain(state["text"])
        return {"flagged": bool(cats), "screen_categories": cats}

    def urgent_node(state):
        return {"proposals": [
            {"kind": "route", "queue": "urgent_nurse", "priority": "urgent",
             "reason": "safety screen: possible emergency (" + ", ".join(state["screen_categories"]) + ")"},
            {"kind": "reply", "text": URGENT_REPLY},
        ]}

    def agent_node(state):
        if model is None:
            raise RuntimeError("no model configured")
        bound = model.bind_tools(tools_for(state))
        system = SystemMessage(SYSTEM_PROMPT.format(today=state["today"]))
        return {"messages": [bound.invoke([system, *state["messages"]])]}

    def tools_node(state):
        tools = {t.name: t for t in tools_for(state)}
        out = []
        for call in state["messages"][-1].tool_calls:
            tool = tools.get(call["name"])
            if tool is None:
                content = json.dumps({"ok": False, "error": f"unknown tool {call['name']}"})
            else:
                try:
                    content = tool.invoke(call["args"])
                except Exception as exc:  # invalid arguments go back to the model as an error
                    content = json.dumps({"ok": False, "error": f"invalid call: {type(exc).__name__}: {exc}"[:400]})
            out.append(ToolMessage(content=content, name=call["name"], tool_call_id=call["id"]))
        return {"messages": out}

    def after_agent(state):
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else "record"

    def record_node(state):
        if state.get("flagged"):
            payloads, source, extra = state["proposals"], "safety_screen", []
        else:
            payloads, extra = collect_agent_proposals(state["messages"])
            source = "agent"
        items = []
        for p in payloads:
            flags = proposal_flags(p, source, state["patient_id"], state["text"], fhir)
            if p["kind"] == "route":
                flags += extra
            items.append((p, source, flags))
        with db.opened(db_path) as con:
            ids = db.insert_proposals(con, state["message_id"], state["patient_id"], items)
        return {"proposal_ids": ids, "final_proposals": payloads}

    def review_node(state):
        # Runs again from the top on resume: it must do nothing except interrupt().
        decision = interrupt({"message_id": state["message_id"], "proposal_ids": state["proposal_ids"]})
        return {"decision": decision}

    def execute_node(state):
        decision = state["decision"] or {}
        reviewer = decision.get("reviewer")
        if not reviewer:
            raise ValueError("a named reviewer is required")
        approve = {int(i) for i in decision.get("approve", [])}
        shown = {str(k): v for k, v in (decision.get("flags_shown") or {}).items()}
        results = []
        with db.opened(db_path) as con:
            for p in db.proposals_for(con, state["message_id"], status="pending"):
                pid = p["proposal_id"]
                res = db.decide_proposal(con, p, reviewer, pid in approve, shown.get(str(pid), p["flags"]))
                results.append({"proposal_id": pid, **res})
            db.set_message_status(con, state["message_id"], "done")
        return {"results": results}

    g = StateGraph(InboxState)
    for name, fn in [("screen", screen_node), ("urgent", urgent_node), ("agent", agent_node),
                     ("tools", tools_node), ("record", record_node), ("review", review_node),
                     ("execute", execute_node)]:
        g.add_node(name, fn)
    g.add_edge(START, "screen")
    g.add_conditional_edges("screen", lambda s: "urgent" if s["flagged"] else "agent", ["urgent", "agent"])
    g.add_conditional_edges("agent", after_agent, ["tools", "record"])
    g.add_edge("tools", "agent")
    g.add_edge("urgent", "record")
    g.add_edge("record", "review")
    g.add_edge("review", "execute")
    g.add_edge("execute", END)
    return g.compile(checkpointer=checkpointer)


def initial_state(message):
    from datetime import date
    day = message["sent"][:10]
    today = f"{day} ({date.fromisoformat(day).strftime('%A')})"
    return {"messages": [HumanMessage(human_message(message["text"]))], "message_id": message["message_id"],
            "patient_id": message["patient_id"], "today": today, "text": message["text"], "flagged": False,
            "screen_categories": [], "proposals": [], "final_proposals": [], "proposal_ids": [],
            "decision": None, "results": []}


def config_for(message_id):
    return {"configurable": {"thread_id": message_id}, "recursion_limit": RECURSION_LIMIT}


def count_tool_calls(messages):
    return sum(len(m.tool_calls) for m in messages if isinstance(m, AIMessage))
