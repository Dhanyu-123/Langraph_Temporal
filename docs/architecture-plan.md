# Architecture Plan — Software Request & Fulfilment Agent

> **Status:** Planning deliverable (pre-implementation). No application code exists yet.

## 1. Goal & Scope
Build **one** employee software-request & fulfilment service twice:
- **Week 1:** LangChain + LangGraph (`langgraph_app/`) with `checkpoints.db`
- **Week 2:** Temporal Python SDK (`temporal_app/`) with Temporal event history

Both orchestrators share **100% of the business logic (`shared/`)** and talk to **one isolated mock vendor service (`provider/`)** over HTTP.

## 2. Repository Structure
```text
Langraph_Temporal/
├── AGENTS.md                       # Active agent trigger
├── docs/
│   ├── agent-policy/               # Issue, Git & workflow rules
│   ├── architecture-plan.md        # This file
│   ├── design-diagram.md           # End-to-end Mermaid design diagram
│   └── implementation-plan.md      # 10-day vertical-slice build plan
├── .env.example                    # Placeholders only (gitignored .env)
├── requirements.txt                # Pinned Python packages
├── shared/                         # ZERO LangGraph or Temporal imports
│   ├── config.py                   # Env config, ports, pinned model, Clock
│   ├── models.py                   # Pydantic DTOs (ExtractionResult, ApprovalJWT, etc.)
│   ├── db.py                       # app.db connection factory (WAL, FULL, FK=ON)
│   ├── seed.py                     # 2 employees/2 managers, 3 products, P1–P3, reset()
│   ├── auth.py                     # Session actor_id derivation & object AuthZ
│   ├── llm.py                      # LangChain wrapper + 1-repair loop + mock switch
│   ├── retrieval.py                # Policy embeddings + full passage lookup
│   ├── policy.py                   # Deterministic P1–P3 rules engine
│   ├── email_jwt.py                # Outbox email, UUIDv4 jti, JWT verify, poem parser
│   ├── timer.py                    # Injectable UTC Clock (1h/4h prod; 60s/120s A06)
│   ├── tools.py                    # Read-only allowlisted tools (catalogue/inventory)
│   ├── gateway.py                  # ONLY write key, pre-dispatch gate, journal, retry<=3
│   └── contract.py                 # Unified 7-action service interface
├── provider/                       # Isolated external mock vendor (separate DB/process)
│   ├── db.py                       # provider.db (1 editor seat, CHECK >= 0, idempotency)
│   └── server.py                   # FastAPI: keyed | lookup | manual + fault hooks
├── langgraph_app/                  # Week 1 orchestrator (StateGraph + checkpoints.db)
│   ├── state.py                    # Versioned TypedDict + idempotent reducers
│   ├── nodes.py                    # Thin wrappers; side effects BEFORE interrupt()
│   └── graph.py                    # retry=0 on writes, recursion limit, SqliteSaver
├── temporal_app/                   # Week 2 orchestrator (Temporal Python SDK)
│   ├── activities.py               # All I/O, LLM, email, DB calls live here
│   ├── workflows.py                # Deterministic workflow, signals, workflow.now()
│   └── worker.py                   # Worker runner (retry=0 on write activities)
├── api/ & cli/                     # 1.1 Front Desk (7 contracted actions)
└── tests/                          # A01–A13, Paired Crash Run A/B, 20 frozen prompts
```

## 3. State Ownership (3 Separate SQLite Databases)
| Database | Owner | Stores | Failure Behavior |
|---|---|---|---|
| **`checkpoints.db`** *(Week 1)* | `langgraph_app/` | `SqliteSaver` snapshots, `thread_id`, paused `interrupt()` position | Bookmark only; rebuild/reconcile status from `app.db`, or fail closed to `5.3 Review`. |
| **`app.db`** *(Shared)* | `shared/` | `products` (3), `users` (2 emp, 2 mgr), `policies` (`P1–P3`), `requests`, `approval_emails` (`UNIQUE jti` & `Message-ID`), `notifications` (`UNIQUE`), `operation_journal`, `review_queue`, `audit_events` | **Single source of truth.** If write fails, **abort dispatch (0 provider calls)**. |
| **`provider.db`** *(Isolated)* | `provider/` | `inventory` (`1` editor seat, `CHECK >= 0`), allocation ledger (`provider_ref`), durable idempotency table | Vendor DB. Only `5.1 gateway.py` calls it over HTTP; only `tests/` reads it directly. |

## 4. Non-Negotiable Reliability Rules
- **Orchestrator `retry=0`** and **HTTP client `retries=0`** on all write calls — only `shared/gateway.py` decides retries (`<= 3` total attempts).
- **Dedicated `interrupt()` waiting nodes:** DB writes and email sends happen in a *prior* node so resume never re-runs side effects.
- **Pre-dispatch write-ahead journal:** commit `operation_journal` (`IN_PROGRESS`, canonical `SHA-256 payload_hash`, `attempt_count`) **before** any HTTP write.
- **Canonical `payload_hash` binding (single helper reused across approval creation, validation & gateway dispatch):** hash sorted-keys canonical JSON of `{request_id, request_version, employee_id, product_id, quantity, action}`. Any mismatch invalidates the approval and blocks dispatch.
- **Email approval & classifier:** fake threaded email transport (`Message-ID`, `In-Reply-To`, `References`, `thread_id`, `approval_id`, `jti`, `expires_at`) + `inbound_emails` status columns (`RECEIVED → CLASSIFIED → APPLIED | UNMATCHED | IGNORED`). Dedicated LLM classifier returns `APPROVE | REJECT | UNCLEAR | CONDITIONAL` strictly as untrusted data (`confidence` is diagnostic-only).
- **Timers & expiry:** 3 separate milestones (`1h` reminder, `4h` IT escalation, **`24h` final expiry** configurable via env; `A06` uses `60s / 120s / 180s` via injectable UTC `Clock`). Expiry sets `EXPIRED_NO_RESPONSE` conditionally (`WHERE status='AWAITING_APPROVAL'`), sends accurate expired wording (never *"still awaiting approval"*), and keeps late replies as evidence without reviving the request.
- **Local policy index:** plain SQLite embeddings + cosine similarity over `P1–P3` (no external vector DB server).
- **3 Provider write recovery classes:**
  - `keyed` (`A10`): replay exact `operation_id` + `payload_hash`
  - `lookup` (`A11`): bounded lookup backoff; `UNKNOWN` if absent/ambiguous
  - `manual` (`A12`): zero auto-retry → `5.3 Review Queue`
- **No auto-compensation on `UNKNOWN`:** never lie, blind-retry, or auto-rollback on timer expiry.
- **SQLite durability:** `WAL + synchronous=FULL + busy_timeout + PRAGMA foreign_keys=ON` on every connection, verified with `PRAGMA integrity_check`.
- **Fail-closed defaults:** missing policy, broken checkpoint, invalid JWT, ambiguous reply (`UNCLEAR`), or failed pre-dispatch audit all stop safely with `0` writes.

