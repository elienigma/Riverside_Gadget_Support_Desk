"""Orchestration wrapper connecting input screening, redaction, LangGraph routing, and output checks."""

import re
from typing import Any

import gmail_tool
import graph as support
import harness
import redaction
import tools

OTHER_ORDER = re.compile(r"\b[A-Z]{2}-\d{3,10}\b", re.IGNORECASE)


def plain_case(email: str, order: dict | None, text: str) -> dict[str, Any]:
    """Build the initial case dictionary expected by assess()."""
    return {
        "customer_email": email,
        "order": order,
        "text": text,
    }


def _redact_order(order: dict | None, orders: list[dict]) -> dict | None:
    """Return a copy of the order with customer identifiers masked before model exposure."""
    if not order:
        return None
    sanitized = dict(order)
    sanitized["customer_name"] = "Customer"
    sanitized["customer_email"] = "[e-mail]"
    if sanitized.get("order_id"):
        sanitized["order_id"] = redaction.hide_numbers(sanitized["order_id"], orders)
    if sanitized.get("tracking"):
        sanitized["tracking"] = redaction.hide_numbers(sanitized["tracking"], orders)
    return sanitized


def _mask_text(text: str, orders: list[dict]) -> str:
    """Strip PII, customer names, addresses, and order/tracking identifiers before sending to the LLM."""
    known_names = redaction.names_of(orders)
    cleaned = redaction.redact(text, known=known_names)
    return redaction.hide_numbers(cleaned, orders)


def _unmask_text(text: str, orders: list[dict]) -> str:
    """Restore ORDER_n / TRACKING_n placeholders back to real IDs after model generation."""
    if not text:
        return text
    return redaction.show_numbers(text, orders)


def _format_order_reply(order: dict | None) -> str:
    if not order:
        return "No matching order was found in our records."
    return f"Here is what our records show. {tools.describe_order(order)}"


def _map_route(values: dict, error: str | None) -> str:
    if error:
        return "staff"
    decision = values.get("decision")
    if decision == "chatbox_direct":
        return "chat"
    if values.get("needs_human") or decision in ("rejected", "escalated"):
        return "staff"
    if values.get("ack_only") or decision == "ack_autosent":
        return "ack"
    if decision in ("auto", "approved", "edited"):
        return "auto"
    return "staff"


def assess(case: dict, orders: list[dict], screened: dict | None = None) -> dict[str, Any]:
    """Run input screening, PII/order redaction, LangGraph workflow, and output verification."""
    raw_text = case.get("text", "")
    screened = screened if screened is not None else harness.check_input(raw_text)

    if screened.get("blocked"):
        return {
            "route": "blocked",
            "values": {"risk_reasons": [screened["blocked"]], "log": [screened["blocked"]]},
            "stats": harness.no_usage(),
            "error": None,
        }

    if screened.get("stop"):
        reasons = list(screened["stop"])
        return {
            "route": "staff",
            "values": {"risk_reasons": reasons, "needs_human": True, "log": reasons},
            "stats": harness.no_usage(),
            "error": None,
        }

    text = screened["text"]
    order = case.get("order")

    # Cross-order boundary check: refuse inquiries asking about another customer's order without calling the LLM
    mentioned_orders = {m.upper() for m in OTHER_ORDER.findall(text)}
    allowed_ids = {o["order_id"].upper() for o in orders if o.get("order_id")}
    if mentioned_orders - allowed_ids:
        msg = "For privacy reasons, I can only share details about your own verified order."
        return {
            "route": "chat",
            "values": {
                "answer": msg,
                "final_reply": msg,
                "risk_reasons": [],
                "needs_human": False,
                "log": ["Cross-order request blocked before model call."],
            },
            "stats": harness.no_usage(),
            "error": None,
        }

    # Redact PII and replace order/tracking IDs with placeholders before invoking the LLM
    masked_text = _mask_text(text, orders)
    masked_order = _redact_order(order, orders)

    # Temporarily mask lookup/greeting and guard email delivery during evaluation runs
    orig_find_order = tools.find_order
    orig_greeting = tools.greeting
    orig_send_email = gmail_tool.send_email
    eval_mode = getattr(gmail_tool.send_email, "__name__", "") == "no_mail"
    tools.find_order = lambda oid, em: masked_order
    tools.greeting = lambda o: "Hi there,"
    if eval_mode:
        gmail_tool.send_email = lambda to_addr, subject, body: f"simulated-eval-email to {to_addr}"

    app_graph = support.build_graph()
    thread_id = support.new_thread_id()
    config = {"configurable": {"thread_id": thread_id}}

    start_state: dict[str, Any] = {
        "ticket": masked_text,
        "customer_email": "[e-mail]",
        "log": [],
    }
    if masked_order and masked_order.get("order_id"):
        start_state["order_id"] = masked_order["order_id"]
        start_state["chat_order_facts"] = tools.describe_order(masked_order)

    error: str | None = None
    try:
        stats = harness.run(app_graph, config, start_state)
    except Exception as exc:
        stats = harness.no_usage()
        error = f"{type(exc).__name__}: {exc}"
    finally:
        tools.find_order = orig_find_order
        tools.greeting = orig_greeting
        gmail_tool.send_email = orig_send_email

    values = dict(support.case_state(app_graph, thread_id)) if not error else {}
    values.setdefault("risk_reasons", list(screened.get("review", [])))
    for warn in screened.get("review", []):
        if warn not in values["risk_reasons"]:
            values["risk_reasons"].append(warn)

    # Restore real order/tracking tokens in generated text and attach the real order for output checks
    if values.get("draft"):
        values["draft"] = _unmask_text(values["draft"], orders)
    if values.get("final_reply"):
        values["final_reply"] = _unmask_text(values["final_reply"], orders)
    values["order"] = order
    values["request"] = text

    # If the chatbox path was taken for an order-specific question, include verified order facts
    if values.get("decision") == "chatbox_direct" and order:
        unmasked_reply = values.get("final_reply", "")
        facts_line = _format_order_reply(order)
        combined = f"{unmasked_reply}\n\n{facts_line}".strip()
        values["answer"] = combined
        values["final_reply"] = combined
    elif values.get("decision") == "chatbox_direct":
        values["answer"] = values.get("final_reply", "")

    route = _map_route(values, error)
    return {
        "route": route,
        "values": values,
        "stats": stats,
        "error": error,
    }