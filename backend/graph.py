"""LangGraph support ticket workflow for Riverside Gadgets."""

import operator
import os
import re
import uuid
from typing import Annotated, Literal, TypedDict

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field

import gmail_tool
import harness
import tools

load_dotenv()

REFUND_LIMIT_RM = 100

NODE_TITLES = {
    "route_channel": "Decide chatbox or email",
    "chatbox_reply": "Reply in chatbox",
    "triage": "Triage the ticket",
    "lookup": "Look up the order",
    "policy": "Find the policy",
    "plan_reply": "Plan the response",
    "draft": "Draft a reply",
    "acknowledgement_followup": "Staff follow-up",
    "risk_check": "Check the risks",
    "human_review": "Human review",
    "send": "Send the reply",
    "escalate": "Escalate to team lead",
}

FORMAL_EMAIL_WORDS = (
    "refund",
    "return",
    "damaged",
    "broken",
    "defective",
    "missing",
    "not received",
    "never arrived",
    "haven't received",
    "did not receive",
    "wrong item",
    "cancel",
    "complaint",
    "lawyer",
    "legal",
    "sue",
    "chargeback",
    "warranty",
    "replacement",
    "policy",
)


def get_llm():
    return init_chat_model(
        model=os.environ["LLM_MODEL"],
        model_provider=os.environ["LLM_PROVIDER"],
    )


class SupportState(TypedDict, total=False):
    ticket: str
    customer_email: str
    channel: Literal["chatbox", "email"]
    category: str
    urgency: str
    sentiment: str
    summary: str
    refund_requested: bool
    triage_failed: bool
    ack_only: bool
    order_id: str
    chat_order_facts: str
    order: dict
    policy: str
    draft: str
    risk_reasons: list[str]
    needs_human: bool
    decision: str
    final_reply: str
    delivery: str
    log: Annotated[list[str], operator.add]


class Triage(BaseModel):
    category: Literal["shipping", "refund", "product_issue", "account", "legal", "other"]
    urgency: Literal["low", "medium", "high"]
    sentiment: Literal["positive", "neutral", "negative", "angry"]
    order_id: str | None = Field(
        default=None,
        description="The order number such as RG-1003 if the customer wrote one, otherwise null",
    )
    refund_requested: bool = Field(description="True only if the customer asks for money back")
    summary: str = Field(description="One short sentence: What the customer wants")


NON_DELIVERY = re.compile(
    r"\b(?:never|not|haven't|hasn't|didn't|did not) receiv(?:e|ed)\b"
    r"|\b(?:never arrived|parcel is missing|belum terima|tidak terima|tak terima)\b",
    re.IGNORECASE,
)
PRODUCT_ISSUE = re.compile(
    r"\b(?:cracked|faulty|stopped working|replacement|rosak|pecah|penggantian)\b",
    re.IGNORECASE,
)
COMPLAINT = re.compile(r"\b(?:complaints?|furious|worst|sangat marah|aduan)\b", re.IGNORECASE)
SHIPPING = re.compile(
    r"\b(?:parcel|tracking|delivery|shipment|order|pesanan|penjejakan|penghantaran|sampai)\b",
    re.IGNORECASE,
)
ACCOUNT = re.compile(r"\b(?:password|account|log\s?in|kata laluan|akaun)\b", re.IGNORECASE)


def _heuristic_channel(ticket_text: str) -> Literal["chatbox", "email"]:
    text = ticket_text or ""
    if any(pattern.search(text) for pattern in (NON_DELIVERY, PRODUCT_ISSUE, COMPLAINT, harness.REFUND_ASKED)):
        return "email"
    words = "|".join(map(re.escape, (*FORMAL_EMAIL_WORDS, *(word.strip() for word in tools.LEGAL_WORDS))))
    if re.search(rf"\b(?:{words})\b", text, re.IGNORECASE):
        return "email"
    return "chatbox"


def route_channel(state: SupportState):
    channel = _heuristic_channel(state["ticket"])
    return {"channel": channel, "log": [f"Channel={channel} (support rules)."]}


def chatbox_reply(state: SupportState):
    text = state["ticket"]
    category = "account" if ACCOUNT.search(text) else "shipping" if SHIPPING.search(text) else "other"
    facts = state.get("chat_order_facts") if category == "shipping" else None
    policy_text = tools.search_policy(category)
    reply = get_llm().invoke([
        ("system",
         "Answer a routine Riverside Gadgets support question in plain text under 80 words. "
         "Use the customer's language, including Bahasa Malaysia. Use only the supplied facts and policy. "
         "Do not request personal information or invent facts. If the information is unavailable, say so.\n\n"
         f"ORDER FACTS:\n{facts or '(none)'}\n\nPOLICY:\n{policy_text}"),
        ("human", text),
    ]).content.strip()
    return {
        "final_reply": reply,
        "decision": "chatbox_direct",
        "category": category,
        "refund_requested": False,
        "urgency": "low",
        "sentiment": "neutral",
        "summary": "Routine support inquiry",
        "needs_human": False,
        "log": ["Replied directly in chatbox without sending email."],
    }


def triage(state: SupportState):
    try:
        result = get_llm().with_structured_output(Triage).invoke(
            "You will triage customer-support ticket for an online electronics shop. Classify this ticket.\n\n"
            f"Ticket:\n{state['ticket']}"
        )
        info = result.model_dump()
    except Exception as err:
        info = {
            "category": "other",
            "urgency": "medium",
            "sentiment": "neutral",
            "order_id": None,
            "refund_requested": False,
            "summary": "(triage failed, a person must read this ticket)",
        }
        return {**info, "order_id": state.get("order_id"), "triage_failed": True, "log": [f"Triage failed ({type(err).__name__}); sent to a person."]}
    info["order_id"] = state.get("order_id")
    if harness.REFUND_ASKED.search(state["ticket"]):
        info["refund_requested"] = True
    return {
        **info,
        "log": [f"Category {info['category']}, urgency {info['urgency']}, sentiment {info['sentiment']}."],
    }


def lookup(state: SupportState):
    order = tools.find_order(state.get("order_id"), state.get("customer_email"))
    return {"order": order, "log": [tools.describe_order(order)]}


def policy(state: SupportState):
    text = tools.search_policy(state["category"], state["ticket"])
    return {"policy": text, "log": ["Policy found." if text else "No policy text matches this ticket."]}


def draft(state: SupportState):
    if state.get("ack_only"):
        text = state["ticket"]
        malay = re.search(r"\b(?:saya|barang|terima|pesanan|aduan|rosak)\b", text, re.IGNORECASE)
        receipt = (
            "Kami telah menerima laporan anda. Pasukan sokongan akan menyemaknya dan membuat susulan."
            if malay
            else "We received your report. Our support team will review it and follow up."
        )
        return {"draft": f"{receipt}\n\n{harness.SIGN_OFF}", "log": ["Acknowledgement prepared."]}

    reply = get_llm().invoke(
        "You are a polite support agent for Riverside Gadgets, an online gadgets shop in Malaysia (prices always in RM).\n"
        "Write a reply e-mail of 80-120 words. Rules:\n"
        "- Use ONLY the order facts and the policy below. Never invent facts, dates, tracking number or promises.\n"
        "- If the customer reports a complaint without a final outcome yet (e.g., status shows delivered but they did not "
        "receive the parcel), send a clear acknowledgement confirmation that we received their report and are checking "
        "with the courier, WITHOUT stating a final approval or rejection decision.\n"
        "- You may approve a refund ONLY IF the policy allows it for the amount and the order is still inside the return window.\n"
        "- Do not ask for anything that the ticket or the order facts already contain. Ask only for the missing info needed.\n"
        "- If the ticket mentions a lawyer, legal action or a chargeback, DO NOT argue and DO NOT promise anything: "
        "Say a team will contact them for assistance.\n"
        f"- Start the e-mail with exactly: {tools.greeting(state.get('order'))}\n"
        "- Sign off 'Riverside Gadgets Support'.\n\n"
        f"Ticket:\n{state['ticket']}\n\nWhat the customer wants: {state['summary']}\n\n"
        f"Order facts:\n{tools.describe_order(state.get('order'))}\n\nPolicy:\n{state['policy'] or '(none)'}"
    )
    return {"draft": reply.content.strip(), "log": ["Reply drafted."]}


def plan_reply(state: SupportState):
    text = state["ticket"]
    order = state.get("order")
    refund = state.get("refund_requested")
    angry = state.get("sentiment") == "angry" or COMPLAINT.search(text)
    reasons = []
    if state.get("triage_failed"):
        reasons.append("Triage failed")
    if state.get("category") == "legal" or any(word in text.lower() for word in tools.LEGAL_WORDS):
        reasons.append("Legal or chargeback threat")
    if refund:
        if NON_DELIVERY.search(text):
            reasons.append("Refund requested for a delivery dispute")
        elif not harness.refund_allowed(order, REFUND_LIMIT_RM):
            reasons.append("Refund eligibility requires staff review")
        if angry or state.get("urgency") == "high":
            reasons.append("Urgent or angry refund request")

    ack_only = not reasons and not refund and bool(
        NON_DELIVERY.search(text) or PRODUCT_ISSUE.search(text) or angry
        or state.get("category") == "product_issue"
    )
    if state.get("urgency") == "high" and not ack_only and not refund:
        reasons.append("High urgency")
    if not state.get("policy") and not ack_only:
        reasons.append("No policy text found for this question")

    return {"ack_only": ack_only, "risk_reasons": reasons}


def risk_check(state: SupportState):
    reasons = list(state["risk_reasons"])
    reasons.extend(harness.check_output({**state, "request": state["ticket"]}, REFUND_LIMIT_RM))
    return {
        "risk_reasons": reasons,
        "needs_human": bool(reasons),
        "log": reasons or ["Draft passed output checks."],
    }


def acknowledgement_followup(state: SupportState):
    answer = interrupt({
        "ticket": state["ticket"],
        "draft": "",
        "reasons": ["Acknowledgement sent. Staff follow-up is required."],
    })
    reply = (answer.get("text") or "").strip()
    if answer["action"] == "reject" or not reply:
        return {"decision": "rejected", "log": ["Staff follow-up closed without an additional reply."]}
    return {"decision": "edited", "final_reply": reply, "log": ["Staff wrote a follow-up."]}


def human_review(state: SupportState):
    answer = interrupt({"ticket": state["ticket"], "draft": state["draft"], "reasons": state["risk_reasons"]})
    if answer["action"] == "reject":
        return {"decision": "rejected", "log": [f"Person incharge rejected the draft. Note: {answer.get('note') or '-'}"]}
    text = (answer.get("text") or state["draft"]).strip()
    edited = text != state["draft"].strip()
    return {
        "decision": "edited" if edited else "approved",
        "final_reply": text,
        "log": ["Person edited the reply." if edited else "Person approved the reply."],
    }


def send(state: SupportState):
    reply = state.get("final_reply") or state["draft"]
    order = state.get("order")
    subject = "Your support request" + (f" - order {order['order_id']}" if order else "")
    delivery = gmail_tool.send_email(state["customer_email"], subject, reply)
    default_decision = "ack_autosent" if state.get("ack_only") else "auto"
    return {
        "final_reply": reply,
        "decision": state.get("decision") or default_decision,
        "delivery": delivery,
        "log": [delivery],
    }


def escalate(state: SupportState):
    return {"final_reply": "", "log": ["Case escalated to a team lead. No reply was sent."]}


def after_channel(state: SupportState):
    return "triage" if state.get("channel") == "email" else "chatbox_reply"


def after_risk_check(state: SupportState):
    return "human_review" if state["needs_human"] else "send"


def after_review(state: SupportState):
    return "escalate" if state["decision"] == "rejected" else "send"


def build_graph():
    builder = StateGraph(SupportState)
    nodes = [
        ("route_channel", route_channel),
        ("chatbox_reply", chatbox_reply),
        ("triage", triage),
        ("lookup", lookup),
        ("policy", policy),
        ("plan_reply", plan_reply),
        ("draft", draft),
        ("acknowledgement_followup", acknowledgement_followup),
        ("risk_check", risk_check),
        ("human_review", human_review),
        ("send", send),
        ("escalate", escalate),
    ]
    for name, fn in nodes:
        builder.add_node(name, fn)

    builder.add_edge(START, "route_channel")
    builder.add_conditional_edges("route_channel", after_channel, ["triage", "chatbox_reply"])
    builder.add_edge("chatbox_reply", END)
    builder.add_edge("triage", "lookup")
    builder.add_edge("lookup", "policy")
    builder.add_edge("policy", "plan_reply")
    builder.add_edge("plan_reply", "draft")
    builder.add_edge("draft", "risk_check")
    builder.add_conditional_edges("risk_check", after_risk_check, ["human_review", "send"])
    builder.add_conditional_edges("human_review", after_review, ["send", "escalate"])
    builder.add_conditional_edges(
        "send", lambda state: "acknowledgement_followup" if state["decision"] == "ack_autosent" else END,
        ["acknowledgement_followup", END],
    )
    builder.add_conditional_edges("acknowledgement_followup", after_review, ["send", "escalate"])
    builder.add_edge("escalate", END)
    return builder.compile(checkpointer=InMemorySaver())


def new_thread_id():
    return uuid.uuid4().hex


def _config(thread_id: str):
    return {"configurable": {"thread_id": thread_id}}


def start_case(graph, thread_id: str, ticket: str, email: str):
    yield from graph.stream({"ticket": ticket, "customer_email": email, "log": []}, _config(thread_id), stream_mode="updates")


def resume_case(graph, thread_id: str, answer: dict):
    yield from graph.stream(Command(resume=answer), _config(thread_id), stream_mode="updates")


def case_state(graph, thread_id: str):
    return graph.get_state(_config(thread_id)).values


def pending_review(graph, thread_id: str):
    for task in graph.get_state(_config(thread_id)).tasks:
        if task.interrupts:
            return task.interrupts[0].value
    return None



















