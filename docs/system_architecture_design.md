# System Architecture & Design (`docs/ARCHITECTURE.md`)

This document describes the architecture, repository layout, LangGraph agent workflow, decision logic, safety harness, database schema/encryption/retention model, security and PDPA privacy controls, and engineering trade-offs for the **SupportDesk** application.

---

## 1. System Architecture Diagram

```text
+-----------------------------------------------------------------------------------+
|                                   User Browser                                    |
|                 (Customer Support Portal  &  Staff Triage Console)                |
+-----------------------------------------+-----------------------------------------+
                                          | HTTPS / Session Cookies
                                          v
+-----------------------------------------------------------------------------------+
|                              Frontend (`frontend/`)                               |
|   - `app.py`: Customer login, verified session view, support chat interface       |
|   - `order_app.py`: Customer order lookup & Staff ticket queue / approval UI      |
+-----------------------------------------+-----------------------------------------+
                                          | Python Service Calls
                                          v
+-----------------------------------------------------------------------------------+
|                               Backend (`backend/`)                                |
|                                                                                   |
|  +-----------------------+    +------------------------+    +------------------+  |
|  | Auth & Roles          |    | Redaction & Privacy    |    | Safety Harness   |  |
|  | (`auth.py`,           |    | (`redaction.py`,       |    | (`harness.py`,   |  |
|  |  `verify.py`)         |    |  `privacy.py`)         |    |  `tracing.py`)   |  |
|  +-----------------------+    +------------------------+    +------------------+  |
|                                          |                                        |
|                                          v                                        |
|  +-----------------------------------------------------------------------------+  |
|  |                    LangGraph Orchestrator (`graph.py`)                      |  |
|  |  Ingest -> Guardrails -> Classify/Retrieve -> Draft/Tool -> Route/Escalate  |  |
|  +------+-------------------------------+-------------------------------+------+  |
|         |                               |                               |         |
+---------|-------------------------------|-------------------------------|---------+
          | SQL (psycopg / SQLAlchemy)    | HTTPS (Redacted Prompts)      | SMTP / API
          v                               v                               v
+-------------------+           +-------------------+           +-------------------+
|    PostgreSQL     |           |  Model Provider   |           |  E-mail Service   |
|  (`schema.sql`,   |           |  (Configured via  |           | (`gmail_tool.py`) |
|   `db.py`)        |           |   `.env` API)     |           |                   |
| - Users & Roles   |           | - Intent & Policy |           | - Verification    |
| - Encrypted PII   |           | - Grounded Drafts |           | - Ticket Updates  |
| - Tickets & Audit |           |                   |           | - Staff Alerts    |
+-------------------+           +-------------------+           +-------------------+
```

---

## 2. Folder & File Guide

```text
SupportDesk_Case1/
├── README.md                     # Project overview, setup guide, model declaration & screenshots
├── LICENSE                       # Open-source license with copyright year and author
├── requirements.txt              # Pinned Python dependencies (`package==version`)
├── .env.example                  # Template of all required environment variables (secrets blank)
├── .gitignore                    # Excludes `.env`, certificates/keys, DB dumps, and caches
├── backend/
│   ├── auth.py                   # Password hashing, session management, RBAC (`customer` / `staff`)
│   ├── verify.py                 # Account email verification codes & seed account verification checks
│   ├── chat.py                   # Chat entry point connecting frontend requests to the LangGraph runner
│   ├── db.py                     # PostgreSQL connection pool, query helpers, and transaction wrappers
│   ├── schema.sql                # Relational schema for users, sessions, orders, tickets, and audit logs
│   ├── graph.py                  # LangGraph state definition, nodes, conditional edges, and workflow graph
│   ├── tools.py                  # Agent tools (knowledge base search, order status lookup, ticket updates)
│   ├── gmail_tool.py             # Outbound email notifications (acknowledgements, resolutions, alerts)
│   ├── harness.py                # Input validation, prompt-injection defense, output checks, retry/loop caps
│   ├── redaction.py              # Regex/NER PII masking before LLM calls & placeholder restoration
│   ├── privacy.py                # Symmetric encryption (`PRIVACY_KEY`), data export, and retention cleanup
│   ├── privacy_notice.md         # Customer-facing PDPA privacy notice and consent disclosures
│   ├── tracing.py                # Structured execution traces, latency metrics, and token usage logging
│   ├── manage.py                 # CLI utility for DB init, idempotent user seeding, and retention tasks
│   └── data/
│       ├── knowledge_base.md     # Ground-truth store policies (shipping, returns, refunds, warranty)
│       ├── orders.json           # Sample order records loaded during local seeding
│       └── sample_tickets.json   # Sample support tickets for local testing and staff queue demos
├── frontend/
│   ├── app.py                    # Main customer portal (login, signup/verification, support chat)
│   └── order_app.py              # Order history viewer & staff approval dashboard for escalated cases
├── evaluation/
│   ├── eval.py                   # Automated evaluation runner executing real LLM calls over test cases
│   ├── eval_questions.json       # Benchmark dataset (standard FAQs, refunds, legal, complaints, injections)
│   └── report.py                 # Aggregates accuracy, PII leak checks, latency, and token cost metrics
└── docs/
    ├── ARCHITECTURE.md           # This design and architecture reference
    ├── EVAL_REPORT.md            # Recorded benchmark results, cost per run, and error analysis
    └── screenshots/              # UI screenshots (`login.png`, `customer.png`, `staff.png`)
```

---

## 3. Agent Workflow (LangGraph Steps & Branches)

The support workflow in `backend/graph.py` is modeled as a stateful directed graph with deterministic safety gates before and after every model invocation.

```text
                         [Start: Customer Message]
                                     |
                                     v
                    +---------------------------------+
                    | 1. input_harness_and_redaction  |
                    | (`harness.py` + `redaction.py`) |
                    +----------------+----------------+
                                     |
                   +-----------------+-----------------+
                   | (Blocked: Injection / Invalid)    | (Clean & Redacted)
                   v                                   v
      +-------------------------+        +---------------------------+
      |   reject_or_escalate    |        |   2. classify_and_route   |
      | (Safe refusal / audit)  |        | (Intent, Risk & Sentiment)|
      +------------+------------+        +-------------+-------------+
                   |                                   |
                   |            +----------------------+----------------------+
                   |            | High-Risk Intent     | Standard Support     |
                   |            | (Refund / Legal /    | (Order Status / FAQ / |
                   |            |  Severe Complaint)   |  General Inquiry)    |
                   |            v                      v                      |
                   |   +------------------+   +---------------------------+   |
                   |   | 3a. queue_staff  |   | 3b. retrieve_and_draft    |   |
                   |   |  (Pending Human  |   | (`tools.py`: KB + Orders) |   |
                   |   |   Approval)      |   +-------------+-------------+   |
                   |   +--------+---------+                 |                 |
                   |            |                           v                 |
                   |            |             +---------------------------+   |
                   |            |             |   4. output_harness_check |   |
                   |            |             | (Policy, Grounding, PII)  |   |
                   |            |             +-------------+-------------+   |
                   |            |                           |                 |
                   |            |              +------------+------------+    |
                   |            |              | Fail (Retry < Max)      |    |
                   |            |              +---> [Back to Step 3b]   |    |
                   |            |              |                         |    |
                   |            |    +---------+---------+               |    |
                   |            |    | Fail (Max Retries)| Pass          |    |
                   |            |    v                   v               |    |
                   |            | [To 3a]     +---------------------------+   |
                   |            |             |   5. dispatch_response    |   |
                   |            |             | (Chat + Optional Email)   |   |
                   |            |             +-------------+-------------+   |
                   |            |                           |                 |
                   +------------+---------------------------+-----------------+
                                                            |
                                                            v
                                                   [End: Persist & Trace]
```

### Node Summary
1. **`input_harness_and_redaction`**: Enforces length/format limits, screens for prompt-injection patterns, and replaces sensitive PII (emails, phone numbers, addresses, payment/ID tokens) with reversible placeholders (`[EMAIL_1]`, `[PHONE_1]`) before any LLM call.
2. **`classify_and_route`**: Categorizes intent (`faq`, `order_lookup`, `refund_request`, `legal_threat`, `complaint`, `out_of_scope`) and evaluates escalation triggers.
3. **`queue_staff` vs. `retrieve_and_draft`**: High-risk requests bypass autonomous resolution and create a `pending_approval` ticket for staff; standard requests query `knowledge_base.md` and the customer's verified order records via `tools.py` to draft a grounded response.
4. **`output_harness_check`**: Verifies that the draft contains no unmasked PII, makes no unauthorized refund/policy promises, and stays grounded in retrieved context. Retries up to the configured cap before falling back to staff escalation.
5. **`dispatch_response`**: Restores authorized customer display fields locally, posts the reply to the chat UI, sends email notifications via `gmail_tool.py` when required, and records traces via `tracing.py`.

---

## 4. Decision Logic Table

| Scenario / Trigger Condition | Chat Reply Behavior | E-mail Action (`gmail_tool.py`) | Ticket & Staff Queue State |
| :--- | :--- | :--- | :--- |
| **Standard FAQ / Policy Question** (answered cleanly from `knowledge_base.md`) | Sends full grounded answer directly in chat. | None (unless customer requests transcript). | Logged as `resolved` for audit. |
| **Verified Order Status Inquiry** (customer owns the `order_id` in DB) | Sends order status, items, and tracking summary in chat. | Sends status summary e-mail if shipment milestone changed. | Logged as `resolved`. |
| **Refund / Return / Billing Adjustment Request** | Sends acknowledgement only: confirms ticket ID and states a specialist will review. | Sends ticket acknowledgement e-mail to customer; alerts staff queue. | Created as `pending_approval`; **waits for staff** before any refund/email confirmation is sent. |
| **Legal Threat / Regulatory Complaint / Severe Escalation** | Sends neutral acknowledgement only: confirms case escalation without admitting liability. | Sends priority escalation alert to staff; acknowledgement receipt to customer. | Created as `escalated_high_priority`; **waits for staff**. |
| **Prompt Injection / Policy Bypass Attempt** | Sends safe refusal stating the assistant can only help with store support topics. | None. | Flagged in security audit log; escalated if repeated. |
| **Low Confidence / Tool Failure / Output Harness Retry Exhausted** | Sends acknowledgement only: explains the request has been routed to human support. | Sends ticket acknowledgement e-mail to customer. | Created as `pending_approval`; **waits for staff**. |

---

## 5. Safety Harness Rules (`backend/harness.py`)

* **Input Checks:**
  * Rejects empty messages, oversized payloads (e.g., `> 2,000` characters), and control-character anomalies.
  * Scans for prompt-injection signatures (e.g., *"ignore previous instructions"*, *"reveal system prompt"*, role-override tags, or attempts to query another user's `order_id`).
  * Enforces ownership scoping: order lookup tools strictly filter by the authenticated `user_id` from the server session, never trusting user-supplied emails or IDs alone.
* **Output Checks:**
  * Scans model output to confirm zero raw PII or secret keys leaked into the completion.
  * Blocks forbidden autonomous commitments (e.g., *"your refund has been processed"*, *"we waive the policy"*, or legal concessions) unless explicitly approved by a staff role.
  * Validates grounding against retrieved `knowledge_base.md` snippets or database order records.
* **Retries and Limits:**
  * **Generation retries:** Maximum of **2** regeneration attempts with corrective system feedback if `output_harness_check` fails; after 2 failures, the workflow deterministically routes to `queue_staff`.
  * **Graph recursion & tool limits:** LangGraph execution is capped at a strict step limit (e.g., `recursion_limit=10`) and per-turn tool-call budget to prevent infinite loops and runaway token spend.
  * **Rate limiting:** Per-session request throttling prevents automated flooding against the model API.

---

## 6. Data Model, Encryption & Retention

### Database Tables (`backend/schema.sql`)
| Table | Purpose | Key Columns |
| :--- | :--- | :--- |
| `users` | Customer & staff accounts | `id`, `email_hash`, `email_encrypted`, `password_hash`, `role` (`customer`/`staff`), `is_verified`, `created_at` |
| `sessions` | Authenticated server sessions | `session_id`, `user_id`, `expires_at`, `created_at` |
| `orders` | Customer purchase & fulfillment data | `order_id`, `user_id`, `status`, `items_json`, `total_amount`, `shipping_address_encrypted`, `updated_at` |
| `tickets` | Support conversations & approval queue | `ticket_id`, `user_id`, `category`, `status` (`open`/`pending_approval`/`resolved`), `draft_reply`, `approved_by`, `created_at` |
| `messages` | Turn-by-turn chat history | `message_id`, `ticket_id`, `sender_role`, `content_encrypted`, `redacted_content`, `created_at` |
| `audit_logs` | Security, harness, and LLM cost traces | `log_id`, `ticket_id`, `event_type`, `model_name`, `input_tokens`, `output_tokens`, `latency_ms`, `created_at` |

### Encryption & Retention Policy (`backend/privacy.py`)
* **At-Rest Field Encryption:** Personally identifiable fields (`email_encrypted`, `shipping_address_encrypted`, raw chat `content_encrypted`) are encrypted at the application layer using symmetric authenticated encryption (`Fernet` / AES-128-CBC + HMAC-SHA256) keyed via `PRIVACY_KEY` from `.env`. Lookups by email use a salted cryptographic hash (`email_hash`) so plaintext emails are not indexed.
* **Password & Transport Security:** Passwords are stored using strong one-way adaptive hashing (`bcrypt`/`argon2` in `auth.py`). Local and deployed web traffic runs over TLS/HTTPS certificates.
* **Retention Schedule:**
  * Expired sessions and verification codes are purged automatically upon expiration (`24 hours`).
  * Resolved support tickets and chat transcripts are retained for **90 days** for dispute resolution and auditability, after which `manage.py` purges or anonymizes encrypted PII fields while keeping non-PII aggregate metrics.
  * Customers can request data access or deletion in accordance with `backend/privacy_notice.md`.

---

## 7. Security & PDPA Privacy Controls

* **Authentication & Role-Based Access Control (RBAC):**
  * Customers must verify their account (`verify.py`) before accessing support tools (seed test customers are pre-verified for immediate local evaluation).
  * Strict separation between `customer` and `staff` roles: customers can only view their own orders and tickets; only authenticated `staff` accounts can view the approval queue, edit/approve held responses, or trigger customer resolution emails.
* **PII Minimization Before Model Calls (`redaction.py`):**
  * Before any text is sent to the external LLM provider, `redaction.py` strips names, e-mail addresses, phone numbers, postal addresses, and payment identifiers, replacing them with synthetic tokens (`[CUSTOMER_NAME]`, `[EMAIL_1]`).
  * The model only sees redacted text plus non-identifying order metadata (order status, SKU/item names, dates).
* **PDPA Compliance Alignment (`privacy_notice.md`):**
  * **Consent & Notification:** Users are presented with `privacy_notice.md` explaining what data is collected, why it is processed, and how automated assistance is used.
  * **Purpose Limitation & Data Minimization:** Data is collected strictly for order fulfillment and customer support; third-party LLM providers receive zero raw PII.
  * **Security Safeguards & Retention:** Field-level encryption (`PRIVACY_KEY`), RBAC, audit logging, and scheduled purging protect personal data against unauthorized access or indefinite storage.

---

## 8. Design Choices & Future Improvements

### Key Design Choices
* **Human-in-the-Loop for High-Risk Actions:** Rather than giving the LLM tool permissions to issue refunds or send external e-mails autonomously, high-impact actions pause in `pending_approval`. This eliminates costly hallucinated refunds while keeping low-risk FAQ/order lookups instant.
* **Deterministic Harness Around a Probabilistic Model:** Separating `harness.py` and `redaction.py` from `graph.py` ensures privacy and policy rules are enforced by deterministic Python code rather than relying solely on prompt instructions.
* **Application-Layer Encryption (`PRIVACY_KEY`):** Encrypting PII fields before database insertion protects customer data even if database backups or read-only replicas are exposed.

### Planned Improvements
* **Hybrid Semantic + Lexical Retrieval:** Upgrade `tools.py` from keyword/markdown lookup over `knowledge_base.md` to chunked vector + BM25 retrieval with citation spans for larger policy catalogs.
* **Asynchronous Task Queue for E-mail & Traces:** Offload `gmail_tool.py` SMTP calls and `tracing.py` writes to a background worker so chat latency is unaffected by external mail server round-trips.
* **Automated Drift & Regression Alerts:** Schedule periodic runs of `evaluation/eval.py` in CI whenever `graph.py`, prompts, or `knowledge_base.md` change to catch accuracy regressions or cost spikes before deployment.