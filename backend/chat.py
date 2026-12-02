"""STEP 7: chat.py - questions about the one verified order.

   START -> redact -> answer -> END

The model gets the order facts without name or e-mail address, the shop policy, and the question with identifiers
removed. It can only read. Nothing is sent to the model unless this chat session's consent is on record.
"""

import logging
import re
from typing import TypedDict

from langfuse import get_client
from langfuse.langchain import CallbackHandler
from langgraph.graph import END, START, StateGraph

import db
import graph as agent
import privacy
import tools

log = logging.getLogger("chat")
MAX_QUESTION, PER_HOUR, HISTORY = 500, 20, 6
ANY_ORDER = re.compile(r"\b[A-Z]{2}-\d{3,10}\b", re.IGNORECASE)
SORRY = "Sorry, I cannot answer right now. Your order status is shown above."

RULES = (
    "You answer a customer's questions about ONE order at Riverside Gadgets, an online shop in Malaysia.\n"
    "Use ONLY the order facts and policy below. Never invent dates, tracking numbers or promises.\n"
    "You cannot change, cancel or refund anything: say that the support team handles that.\n"
    "Never ask for personal details such as a name, IC number, address, phone or card number.\n"
    "Answer in the language of the question (English or Bahasa Malaysia), in plain text, at most 80 words."
)

TICKET_GRAPH = agent.build_graph()


class ChatError(Exception):
    """A message that is safe to show the person."""


class ChatState(TypedDict, total=False):
    order: dict
    email: str
    session_ref: str
    question: str
    history: list[dict]
    lang: str
    answer: str


def _langfuse_config(session_ref: str, lang: str) -> dict:
    return {
        "callbacks": [CallbackHandler()],
        "metadata": {
            "langfuse_session_id": session_ref,
            "langfuse_tags": ["support-desk", lang],
        },
    }


def redact(state: ChatState) -> dict:
    return {"question": privacy.redact(state["question"])}


def answer(state: ChatState) -> dict:
    lang = state.get("lang", "en")
    order = state["order"]
    q_text = state["question"]

    # If the customer asks for a formal email action (refund, complaint, non-delivery, etc.), run the ticket graph
    if agent._heuristic_channel(q_text) == "email":
        thread_id = agent.new_thread_id()
        ticket_prompt = f"Order {order['order_id']} (status: {order['status']}, amount: RM {order['amount_rm']}): {q_text}"
        for _ in TICKET_GRAPH.stream(
            {"ticket": ticket_prompt, "customer_email": state["email"], "order_id": order["order_id"], "log": []},
            {"configurable": {"thread_id": thread_id}, **_langfuse_config(state["session_ref"], lang)},
            stream_mode="updates",
        ):
            pass
        st_vals = agent.case_state(TICKET_GRAPH, thread_id)
        if agent.pending_review(TICKET_GRAPH, thread_id):
            msg = (
                "Permintaan anda telah dihantar kepada staf untuk semakan lanjut sebelum tindakan diambil."
                if lang == "ms"
                else "Your request has been forwarded to our staff for review before action is taken."
            )
            return {"answer": msg}
        if st_vals.get("delivery"):
            msg = (
                f"E-mel kemas kini telah dihantar ke e-mel anda ({st_vals.get('delivery')})."
                if lang == "ms"
                else f"An email update has been sent ({st_vals.get('delivery')})."
            )
            return {"answer": msg}

    asked = {found.upper() for found in ANY_ORDER.findall(q_text)}
    if asked - {order["order_id"]}:
        if lang == "ms":
            return {
                "answer": (
                    f"Sembang ini hanya untuk pesanan {order['order_id']}. "
                    "Untuk menyemak pesanan lain, tamatkan sesi dan sahkan pesanan tersebut."
                )
            }
        return {
            "answer": (
                f"This chat is only about order {order['order_id']}. "
                "To check another order, end the session and verify that order."
            )
        }
    policy = "\n\n".join(tools.search_policy(topic) for topic in ("shipping", "refund"))
    facts = tools.describe_order(order, lang=lang)
    ui_lang_label = "Bahasa Malaysia" if lang == "ms" else "English"
    messages = [
        (
            "system",
            f"{RULES}\nPreferred UI language: {ui_lang_label}.\n\nORDER FACTS:\n{facts}\n\nPOLICY:\n{policy}",
        )
    ]
    messages += [("human" if m["role"] == "customer" else "ai", m["content"]) for m in state.get("history", [])]
    reply = (
        agent.get_llm()
        .invoke(messages + [("human", q_text)], config=_langfuse_config(state["session_ref"], lang))
        .content.strip()
    )
    if {found.upper() for found in ANY_ORDER.findall(reply)} - {order["order_id"]}:
        reply = "Berikut ialah apa yang ditunjukkan oleh rekod kami." if lang == "ms" else "Here is what our records show."
    suffix = (
        f"Dari rekod kami: pesanan {order['order_id']} berstatus {order['status']}."
        if lang == "ms"
        else f"From our records: order {order['order_id']} is {order['status']}."
    )
    return {"answer": f"{reply}\n\n{suffix}"}


def build_chat_graph():
    builder = StateGraph(ChatState)
    builder.add_node("redact", redact)
    builder.add_node("answer", answer)
    builder.add_edge(START, "redact")
    builder.add_edge("redact", "answer")
    builder.add_edge("answer", END)
    return builder.compile()


CHAT = build_chat_graph()


def ask(
    order: dict,
    email: str,
    session_ref: str,
    question: str,
    history: list[dict],
    lang: str = "en",
) -> tuple[str, str]:
    """Returns (the question as it was sent, the answer). The history holds only earlier redacted messages."""
    question = (question or "").replace("\x00", "").strip()
    if not 2 <= len(question) <= MAX_QUESTION:
        raise ChatError(f"Ask in 2 to {MAX_QUESTION} characters.")
    if not privacy.has_consent(session_ref):
        raise ChatError("The AI chat needs your consent.")
    with db.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (privacy.fingerprint(email),))
        asked = conn.execute(
            """SELECT count(*) AS n FROM access_log WHERE email_hash = %s AND event = 'chat'
               AND created_at > now() - interval '1 hour'""",
            (privacy.fingerprint(email),),
        ).fetchone()["n"]
        if asked >= PER_HOUR:
            raise ChatError(f"You have asked {PER_HOUR} questions in the last hour. Please try again later.")
        privacy.record(conn, email, order["order_id"], "chat")
    try:
        done = CHAT.invoke(
            {
                "order": order,
                "email": email,
                "session_ref": session_ref,
                "question": question,
                "history": history[-HISTORY:],
                "lang": lang,
            },
            config=_langfuse_config(session_ref, lang),
        )
        try:
            get_client().flush()
        except Exception:
            pass
    except Exception as error:
        log.error("chat answer failed: %s", type(error).__name__)
        return privacy.redact(question), SORRY
    return done["question"], done["answer"]