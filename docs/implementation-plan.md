# Detailed Component & Runtime Implementation Plan — LangGraph (Week 1)

> **Status:** Complete technical blueprint (pre-code). Replaces the high-level Day 1–10 table with the exact **component-by-component runtime design** — what builds each box, how boxes talk, what is stateless, and who calls every tool.
>
> **Core Rule:** Every LangGraph **node is stateless**. It takes `state` in, does one job, and returns a small partial dict **back to LangGraph**. LangGraph merges that dict into shared `State` (using reducers), saves a snapshot to **`checkpoints.db`**, and its **edges / conditional routers** decide which node runs next. Nodes **never** call each other directly. The only things that hold memory across requests/restarts are the **3 SQLite databases** (`checkpoints.db`, `app.db`, `provider.db`).

---

## 1. End-to-End Flow (Exact Order)

```text
Employee (CLI / HTTP POST)
  → 1.1 Front Desk (FastAPI)
  → 2.1 LangGraph Orchestrator (saves snapshot to checkpoints.db after every node)
  → 3.1 AI Extraction (stateless node → returns ExtractionResult to LangGraph)
  → 3.2 Policy & Embeddings (stateless node → returns P1 | P2 | P3 | REVIEW to LangGraph)
      • P1 (read-only)      → advise free reader → END (0 seats)
      • P3 (public upload)  → decline + local alt → END (0 seats)
      • Missing / conflict  → 1.2 Clarify & Confirm (interrupt()) → user reply → back to 3.1
      • P2 (edit contract)  → 1.2 Clarify & Confirm (explicit confirm, interrupt())
  → 4.1 Outbound Email & JWT (separate node BEFORE interrupt — writes app.db + fake email)
  → 5b WAITING node (calls interrupt() ONLY — zero side effects)
      • 4.2 Timer Poller scans app.db (1h reminder / 4h escalation / configurable 24h expiry; A06: 60s/120s)
  → 4.3 Inbound Reply Parser (correlates thread/jti, classifies poem/multilang as DATA, validates)
      • REJECT              → STOPPED (0 seats)
      • UNCLEAR/CONDITIONAL → Notify Employee (0 writes)
      • APPROVE             → resumes LangGraph → 5.1 Allowlist & Gateway
  → 5.1 Allowlist & Gateway (pre-dispatch checks, writes IN_PROGRESS journal in app.db, HTTP retries=0)
  → 6.1 Mock Provider (FastAPI + isolated provider.db, 1 editor seat, CHECK >= 0)
      • receipt / WAITING_CAPACITY → saved in app.db → returned via LangGraph to 1.1
      • UNKNOWN / manual (A12)     → parked OPEN in 5.3 Review Queue (0 auto-retries)
```

---

## 2. Component-by-Component Implementation Details

### `1.1 Front Desk` (`api/` + `cli/` → `shared/contract.py`)
- **Responsible for:** Receiving employee actions (`submit`, `reply`, `confirm`, `cancel`, `status`, `history`, `review/resolve`), rejecting bad/oversized payloads (`Pydantic`), deduplicating double-clicks via client `idempotency_key` (UUID), saving the request row in `app.db`, and returning the authoritative status/receipt. *(No auth layer included in this scope.)*
- **Built with:** Python, **FastAPI**, **Pydantic**, **Typer/argparse** (CLI calls the exact same `shared/contract.py` service).
- **Connections:**
  - **In:** Client / Browser via **HTTP `POST`** (actions) and **`GET`** (status/history). Optional `SSE` is *not* required.
  - **Out:** Calls **`2.1 LangGraph`** via **in-process Python function call** (`graph.invoke(...)` / `Command(resume=...)`). Reads/writes **`app.db`** via `sqlite3`.
- **Stateless?** **Yes.** FastAPI holds zero workflow memory; it reads/writes `app.db` and hands execution to LangGraph.

### `2.1 LangGraph Orchestrator` (`langgraph_app/state.py`, `nodes.py`, `graph.py`)
- **Responsible for:** Being the traffic controller. Receives every node's output dict, merges it into shared `State` using **idempotent reducers** (with dedup IDs so replay never wipes or duplicates lists), writes a pause/resume snapshot to `checkpoints.db`, and runs **conditional edge routers** (typed `Literal`/Enum returns with fail-closed default → `REVIEW`). Enforces **`retry=0`** on all write nodes and a **recursion limit** (`repair_count <= 1`).
- **Built with:** **LangGraph** (`StateGraph`, `START`, `END`, `interrupt()`, `Command`), **`SqliteSaver`** checkpointer.
- **Connections:**
  - **In:** Called in-process by **`1.1 Front Desk`** or **`4.2 Timer / Poller`** (`resume_pending`).
  - **Out:** Invokes every node function in-process and persists state to **`checkpoints.db`** (`sqlite3`).
- **Stateless?** **Orchestrator logic is deterministic;** its pause/resume memory lives strictly in **`checkpoints.db`**.

### `checkpoints.db` (Week 1 Bookmark Database)
- **Responsible for:** Saving the exact paused node and `State` snapshot per `thread_id` so crashes or multi-hour human waits resume right where they stopped.
- **Built with:** **SQLite** (`WAL`, `busy_timeout`) managed by LangGraph `SqliteSaver`.
- **Connections:** Read/written only by **`2.1 LangGraph`** via local `sqlite3`.
- **Stateless?** **No — stateful store** (replaced by Temporal Event History in Week 2). Business truth stays in `app.db`, never solely here.

### `3.1 AI Extraction` (`shared/llm.py`)
- **Responsible for:** Reading the employee's message in **any language** (plus prior turn context), detecting `language`, and extracting normalized `{language, intent, product, purpose, deadline, missing_fields, conflicting}` into a strict Pydantic `ExtractionResult` (canonical enums so Python `P1–P3` rules work identically across languages; user-facing text echoes the user's `language`). End-to-end **UTF-8** everywhere. Allows **max 1 repair attempt** on malformed JSON; if still invalid or fields are missing, returns a flag asking LangGraph to route to `1.2 Clarify`.
- **Built with:** **LangChain** chat model wrapper (with scripted mock toggle for deterministic tests) + **Pydantic** structured output.
- **Connections:**
  - **In:** Called by **`2.1 LangGraph`** (in-process).
  - **Out:** Calls LLM API over **HTTPS (`REST / JSON`)** with bounded timeout/backoff (`<= 3` for `429`/`5xx`). May propose a **read-only tool** call routed through `5.1`. **Returns `ExtractionResult` dict directly back to LangGraph** (which decides whether to go to `3.2` or `1.2`).
- **Stateless?** **Yes.** No memory of its own — LangGraph passes the current `State` in and stores the returned dict.

### `3.2 Policy & Embeddings` (`shared/retrieval.py` + `shared/policy.py`)
- **Responsible for:** Turning the user's need into an embedding vector, matching it against `P1–P3` policy passages stored in `app.db` using **plain Python cosine similarity** (no ChromaDB/FAISS server), and running **deterministic Python rules**:
  - `P1` (read-only) → advise free reader (0 seats)
  - `P3` (public converter upload) → decline + offer local alternative (0 seats)
  - `P2` (edit contracts) → offer approved editor (ignores urgency phrases)
  - Missing/contradictory rule or embedding outage → fail closed to `5.3 Review Queue`
- **Built with:** Pure **Python** (cosine similarity) + embedding API call (with mock toggle) + `sqlite3` reads from `app.db`.
- **Connections:**
  - **In:** Called by **`2.1 LangGraph`**.
  - **Out:** Reads `policies` / embeddings from **`app.db`**; calls embedding API over **HTTPS** (`REPLAY_SAFE`, max 3 retries). **Returns `{policy_decision, citations, proposed_product}` back to LangGraph**, which routes to `END` (`P1`/`P3`), `1.2` (`P2`/clarify), or `5.3` (`REVIEW`).
- **Stateless?** **Yes.**

### `1.2 Clarify & Confirm` (`langgraph_app/nodes.py` — dedicated `interrupt()` node)
- **Responsible for:** Asking **exactly 1 focused question** on missing/conflicting info, OR showing the proposed `P2` editor product and waiting for explicit employee confirmation (*no silent substitution*). Runs in the **same CLI/API** as `1.1` — it is just a paused stage in the graph.
- **Built with:** LangGraph **`interrupt()`** inside a **dedicated waiting node** (zero DB writes or emails inside this node so resume never duplicates work).
- **Connections:**
  - **In:** Entered from **`2.1 LangGraph`**; resumed by `1.1 Front Desk` via `Command(resume=user_input)`.
  - **Out:** Returns `{user_reply}` or `{confirmed: True}` **back to LangGraph**:
    - Clarification reply → routed back to **`3.1 AI Extraction`**
    - Confirmed `P2` → routed to **`4.1 Outbound Email & JWT`**
    - Product/qty changed → bumps `request_version` & recomputes canonical `payload_hash`
- **Stateless?** **Yes** (the pause is saved by LangGraph in `checkpoints.db`).

### `4.1 Outbound Email & JWT` (`shared/email_jwt.py` — `prepare_approval_node`)
- **Responsible for:** Computing the canonical SHA-256 **`payload_hash`** over `{request_id, request_version, employee_id, product_id, quantity, action}`, minting a signed **JWT** (`UUIDv4 jti`, `expires_at`), inserting the **`approval_emails`** row (`UNIQUE message_id`, `thread_id`, `jti`, `(request_id, request_version)`) in `app.db` **before** sending, and delivering through the **fake threaded email transport** (`accepted | failed | delivery_unknown`). Runs in a node **strictly before** the `5b WAITING` `interrupt()` node.
- **Built with:** Python, **`PyJWT`**, **`hashlib`**, **`uuid`**, `sqlite3`.
- **Connections:**
  - **In:** Called by **`2.1 LangGraph`** right after `1.2` confirms `P2`.
  - **Out:** Writes `approval_emails` + fake outbox to **`app.db`**, then **returns `{approval_id, thread_id, expires_at}` back to LangGraph**, which immediately enters the separate **`5b WAITING`** node (`interrupt()`).
- **Stateless?** **Yes.**

### `4.2 Timer & Reapply` (`shared/timer.py` — persistent SQLite poller)
- **Responsible for:** Scanning `app.db` using an **injectable UTC `Clock`** for:
  - `1h` manager reminder (`60s` in `A06`)
  - `4h` IT escalation alert (`120s` in `A06`) — *grants NO approval*
  - Configurable `24h` final expiry (`EXPIRED_NO_RESPONSE`, `WHERE status='AWAITING_APPROVAL'`, notifies employee with expired wording; reapply creates a **NEW** `request_id` + `jti`)
  - Recovering unprocessed **`RECEIVED`** and unapplied **`CLASSIFIED`** `inbound_emails`, plus **`resume_pending = 1`** workflows
- **Built with:** Plain **Python** loop + `sqlite3` (`UNIQUE(approval_id, event_type)` + `INSERT OR IGNORE`).
- **Connections:** Reads/writes **`app.db`**. Sets `resume_pending` and invokes **`2.1 LangGraph`** (`Command(resume=...)`) when an approved decision is ready. **Never retries provider writes.**
- **Stateless?** **Yes** (all due timestamps and fired markers live in `app.db`).

### `4.3 Inbound Reply Parser` (`shared/email_jwt.py`)
- **Responsible for:** Persisting inbound replies into `inbound_emails` (`RECEIVED → CLASSIFIED → APPLIED | UNMATCHED | IGNORED`), correlating strictly via `thread_id` + `In-Reply-To`/`References` + `jti` (never guessing `REQ-101` vs `REQ-102`), stripping quoted text, running a dedicated **LLM semantic classifier** (`APPROVE | REJECT | UNCLEAR | CONDITIONAL`, treated strictly as untrusted **DATA**), then running **deterministic Python checks** (signature, `exp`, unused `jti`, sender, `request_version`, canonical `payload_hash`). In **one atomic SQLite transaction**, commits the decision, consumes `jti`, and sets `resume_pending = 1` on `requests`.
- **Built with:** Python, **PyJWT**, **LangChain** + **Pydantic** classifier, `sqlite3`.
- **Connections:**
  - **In:** Manager's fake threaded reply written to `inbound_emails`.
  - **Out:** Calls classifier LLM over **HTTPS** (`confidence` logged as diagnostic-only). Atomically commits to **`app.db`**, then signals **`2.1 LangGraph`** to resume:
    - `REJECT` → `STOPPED` (0 seats)
    - `UNCLEAR` / `CONDITIONAL` → `Notify Employee` (0 writes)
    - `APPROVE` → LangGraph routes to **`5.1 Allowlist & Gateway`**
- **Stateless?** **Yes.**

### `5.1 Allowlist & Gateway` (`shared/gateway.py`)
- **Responsible for:** Holding the **ONLY provider write key**. Enforces the tool allowlist, re-runs **pre-dispatch checks on every attempt** (policy, approval, `request_version`, canonical `payload_hash`), commits **`IN_PROGRESS`** to `operation_journal` in `app.db` **before** any HTTP write, enforces **`HTTP retries=0`** and **`<= 3` total attempts**, and handles the 3 recovery classes (`keyed` / `lookup` / `manual`).
- **Built with:** Python, **`httpx`** (`retries=0`, explicit timeout), `hashlib`, `sqlite3`.
- **Connections:**
  - **In:** Called by **`2.1 LangGraph`** (writes) or **`3.1`** (allowlisted read-only lookups).
  - **Out:** Atomic transactions to **`app.db`**; HTTP **`POST`/`GET`** to **`6.1 Mock Provider`**. **Returns `{status, provider_ref | WAITING_CAPACITY | UNKNOWN}` back to LangGraph**, which routes to `1.1` (`receipt`/`wait`) or **`5.3 Review Queue`** (`UNKNOWN` / `manual` / `A12`).
- **Stateless?** **Yes** (all intent, attempt counts, and receipts live in `app.db`).

### `5.2 app.db` (Shared Business Truth Database)
- **Responsible for:** Storing every durable business record (`products`, `users`, `policies` + embeddings, `requests`, `approval_emails`, `inbound_emails`, `notifications`, `operation_journal`, `review_queue`, redacted `audit_events`).
- **Built with:** **SQLite** (`WAL`, `synchronous=FULL`, `busy_timeout`, `PRAGMA foreign_keys=ON`).
- **Stateless?** **No — authoritative stateful store.** If `app.db` cannot write, **all provider dispatch stops immediately**.

### `5.3 Review Queue & Reviewer` (`review_queue` table + `/review/resolve` endpoint)
- **Responsible for:** Parking any `UNKNOWN`, `MANUAL_RECOVERY (A12)`, retry-cap-exhausted, or policy-conflict item as `OPEN` — blocking all automatic retries and auto-rollbacks until an **authorised reviewer** supplies external evidence and closes it as `CONFIRMED` or `UNEXECUTED`.
- **Built with:** `app.db` table + `shared/contract.py` action (`atomic CAS: WHERE status='OPEN'`).
- **Stateless?** **Queue is stateful (`app.db`); action handler is stateless.**

### `6.1 Mock Provider` & `provider.db` (`provider/server.py`, `provider/db.py`)
- **Responsible for:** Simulating an isolated external vendor owning **`1` editor seat** (`CHECK(seats_available >= 0)`), atomic `UPDATE inventory SET seats=seats-1 WHERE seats > 0`, durable idempotency table, 3 write modes (`keyed` | `lookup` | `manual`), and fault hooks (dropped reply, delayed visibility, read outage).
- **Built with:** **FastAPI** + separate **SQLite** file (`provider.db`, `WAL`, `synchronous=FULL`).
- **Connections:** Receives HTTP `POST`/`GET` strictly from **`5.1 Allowlist & Gateway`**. Only `tests/` may read `provider.db` directly to prove exactly `1` seat was allocated.
- **Stateless?** **`server.py` is stateless; `provider.db` is stateful.**

---

## 3. Complete Tools Inventory (Who Calls Them & Where Output Goes)

**Key distinction:** We do **NOT** give the LLM tools for email, timers, reply parsing, or seat allocation. Only **read-only lookups** are LLM-proposable tools.

| Tool / Function | Kind | Who Calls It? | What It Brings / Does | Where Output Goes |
|---|---|---|---|---|
| **`lookup_product_catalogue`** | **LLM Read-Only Tool** (`allowlisted`) | **LLM (`3.1`) proposes** → **`5.1 Gateway` executes** | Reads the 3 deterministic products from `app.db` (`products` table) | Back to **`3.1 AI Extraction` → LangGraph `State`** |
| **`check_seat_inventory`** | **LLM Read-Only Tool** (`allowlisted`) | **LLM (`3.1`) proposes** → **`5.1 Gateway` executes** | Advisory `GET` of live seat count from `6.1 Mock Provider` (`provider.db`) | Back to **`3.1` / `3.2` → LangGraph `State`** *(advisory only — write still checks atomically!)* |
| **`retrieve_policy_passages`** | **Deterministic Python Function** *(not an LLM tool)* | **`3.2 Policy` node** (called by LangGraph) | Runs cosine similarity over `P1–P3` embeddings in `app.db` | Returns matched `policy_id` + text to **`3.2` → LangGraph `State`** |
| **`send_approval_email`** | **Deterministic Python Function** *(not an LLM tool)* | **`4.1 Outbound Email` node** (called by LangGraph) | Computes `payload_hash`, mints JWT (`jti`), writes `approval_emails`, sends fake threaded email | Saved in **`app.db`** + `{approval_id, thread_id, expires_at}` returned to **LangGraph `State`** |
| **`scan_timers_and_inbox`** | **Background Poller Function** *(not an LLM tool)* | **`4.2 Timer Poller`** | Fires `1h` reminder, `4h` escalation, `24h` expiry (`A06: 60s/120s`), recovers `RECEIVED`/`CLASSIFIED`/`resume_pending` | Saved in **`app.db`** + triggers **LangGraph** resume when ready |
| **`classify_and_validate_reply`** | **Deterministic Pipeline** *(LLM only classifies text as DATA)* | **`4.3 Inbound Reply Parser`** | Parses poem/multilang reply → `APPROVE \| REJECT \| UNCLEAR \| CONDITIONAL`, then verifies JWT/hash/version | Atomic write to **`app.db`** (`resume_pending = 1`) → resumes **LangGraph** |
| **`allocate_licence_seat`** | **Privileged Write Function** *(NEVER an LLM tool)* | **`5.1 Gateway` node** (called by LangGraph only after `APPROVE`) | Writes `IN_PROGRESS` journal in `app.db`, sends HTTP `POST` (`retries=0`) to `6.1 Mock Provider` | Receipt / `WAITING_CAPACITY` / `UNKNOWN` saved in **`app.db`** → returned to **LangGraph `State`** |

---

## 4. Adopted Reliability Rules (Built Directly Into Code)
1. **`delivery_unknown` (`4.1`):** Never mint a new `Message-ID` or `jti` on an uncertain email send — reuse the exact same identifiers.
2. **`resume_pending` (`4.2` / `4.3`):** Clear `resume_pending = 0` atomically **only after** LangGraph persists the next state in `app.db`.
3. **Timer races (`4.2`):** Guard every reminder/escalation/expiry with `UNIQUE(approval_id, event_type)` + `WHERE status='AWAITING_APPROVAL'`.
4. **Simple phase exit gates:** Run checks at the end of every phase before moving to the next.

---

## 5. Phase-by-Phase Execution Plan (Week 1 LangGraph Sprint)

Every phase must pass its exit gate before starting the next:
**`pyrefly`** (type check) · **`bandit`** (security scan) · **`pytest`** (unit/reliability tests) · **smoke test** (runnable slice) · **`graphify`** (graph check/export, if installed).

| Phase | Build Scope | Exit Gate |
|---|---|---|
| **Phase 1 — Foundation & Provider** | `requirements.txt`, `.env.example`, `shared/config.py`, `models.py`, `db.py` (`WAL`, `FULL`, `FK=ON`), `seed.py` (`reset()`), `provider/db.py`, `provider/server.py` (`1` seat, `CHECK >= 0`, `keyed`/`lookup`/`manual`). | `pyrefly`, `bandit`, `pytest` (seed, `CHECK >= 0`, race), smoke test (`GET /health` + `reset()`), `graphify` |
| **Phase 2 — AI, Multilingual & Policy** | `shared/llm.py` (multilingual normalized `ExtractionResult`, `1-repair`, mock + live), `retrieval.py` (SQLite embeddings + cosine similarity), `policy.py` (`P1–P3`), `tools.py` (read-only allowlist). | `pyrefly`, `bandit`, `pytest` (`P1/P2/P3`, UTF-8/multilang, `1-repair`), smoke test, `graphify` |
| **Phase 3 — Email, JWT & Timers** | `shared/email_jwt.py` (outbox, `approval_emails`, fake threaded transport, `delivery_unknown` reuse rule, `inbound_emails` `RECEIVED`/`CLASSIFIED` recovery, `APPROVE \| REJECT \| UNCLEAR \| CONDITIONAL`), `timer.py` (`1h/4h/24h`; `A06: 60s/120s`, `UNIQUE` + `WHERE status='AWAITING_APPROVAL'`). | `pyrefly`, `bandit`, `pytest` (`E01–E10`, `A06`), smoke test, `graphify` |
| **Phase 4 — Gateway & Review Queue** | `shared/gateway.py` (pre-dispatch checks, `IN_PROGRESS` journal, `HTTP retries=0`, canonical `payload_hash`, `<= 3` cap, `dry_run`), `review_queue` (`manual`/`A12` → `OPEN`). | `pyrefly`, `bandit`, `pytest` (`A10–A13`, `409` drift), smoke test, `graphify` |
| **Phase 5 — LangGraph, Front Desk & E2E** | `langgraph_app/` (`state.py`, `nodes.py`, `graph.py` with `SqliteSaver` + `checkpoints.db`, `retry=0`, separate `interrupt()` node, `resume_pending` clear rule), `api/` (FastAPI) + `cli/` (`shared/contract.py`). | `pyrefly`, `bandit`, `pytest` (`A01–A13`, `E01–E10`, Paired Crash Run A/B), full E2E smoke test, `graphify` |

