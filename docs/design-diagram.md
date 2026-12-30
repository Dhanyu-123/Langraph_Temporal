# Design Diagram — Software Request & Fulfilment Agent

> **Status:** Planning deliverable (pre-implementation). Matches [architecture-plan.md](architecture-plan.md) and [implementation-plan.md](implementation-plan.md).

## End-to-End Runtime Flow

```mermaid
flowchart LR
    UI["Client (CLI / REST)"] -->|"submit (client UUID)"| F["1.1 Front Desk & Auth"]
    F --> O["2.1 LangGraph / Temporal<br/>(retry=0 on writes)"]
    O <--> CDB[("checkpoints.db<br/>Week 1 bookmark")]
    O --> AI["3.1 AI Extraction<br/>(Pydantic + 1-repair)"]
    AI --> P["3.2 Policy & Embeddings<br/>(P1–P3 Python rules)"]
    AI -.->|"read lookup"| G["5.1 Allowlist & Gateway<br/>(ONLY write key)"]
    P -->|"P1 / P3 exit"| F
    P -->|"rule conflict"| R["5.3 Review Queue"]
    P -->|"P2 / ask"| C["1.2 Clarify & Confirm<br/>(separate interrupt node)"]
    C -->|"confirm"| E1["4.1 Outbound Email & JWT<br/>(jti + Message-ID)"]
    E1 <--> T["4.2 Timer & Reapply<br/>(1h/4h · A06: 60s/120s)"]
    E1 -->|"5b WAITING"| E3["4.3 Inbound Reply Parser<br/>(JWT verify + DATA parse)"]
    E3 -->|"REJECT"| S["STOPPED (0 seats)"]
    E3 -->|"UNCLEAR / expired"| N["Notify Employee<br/>(reapply = NEW req)"]
    E3 -->|"APPROVE"| G
    G <--> ADB[("app.db<br/>truth + journal + audit")]
    G <-->|"UNKNOWN / A12"| R
    G <-->|"keyed / lookup / manual"| MP["6.1 Mock Provider"]
    MP <--> PDB[("provider.db<br/>1 editor seat, CHECK >= 0")]
    G -->|"outcome / receipt (A13)"| F
```

## Database Boundary Rules
- **`checkpoints.db`** *(Week 1 only)* — pause/resume bookmark per `thread_id`. Replaced by Temporal Event History in Week 2.
- **`app.db`** *(Shared Week 1 & Week 2)* — single source of truth (`products`, `users`, `policies`, `requests`, `approval_emails`, `notifications`, `operation_journal`, `review_queue`, `audit_events`).
- **`provider.db`** *(Isolated vendor)* — owns live seat count (`1` editor seat, `CHECK >= 0`). Only `5.1 Allowlist & Gateway` calls `6.1 Mock Provider` over HTTP.

