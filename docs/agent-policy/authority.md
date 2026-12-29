# Issue administration authorization record

- **Decision & date:** Full issue grant recorded on **2026-12-29**.
- **Granting role:** Repository owner (`Dhanyu-123`).
- **Evidence reference:** Owner setup confirmation in onboarding session (`2026-12-29`).
- **Host, owner, repository & visibility:** `github.com`, `Dhanyu-123/Langraph_Temporal`, **`PUBLIC`** (issues enabled).
- **Allowed agents:** Authorized coding agents operating in this checkout using the `github-backlog` skill or `docs/agent-policy/issues.md`.
- **Authorized operations (full grant):**
  - Targeted issue searches and reads across open and closed issues.
  - Creation of qualifying issues (explicit deferrals, postponed design decisions, material defects, consequential debt, unfinished authorized outcomes).
  - Append-only material progress updates and evidence comments.
  - Verified closure (only after remote default-branch & acceptance criteria verification).
  - Maintenance of the private local `pending-issues.md` file under `git rev-parse --path-format=absolute --git-common-dir` when GitHub is unavailable.
- **Explicit exclusions:**
  - Read-only requests forbid both GitHub writes and local `pending-issues.md` writes.
  - Secrets, personal data, private conversations, and confidential evidence are excluded from all public issues, searches, and drafts.
  - No cross-repository writes without explicit scope and that repository's own instructions.
  - No independent label, priority, assignee, milestone, reopen, reject, or delete changes.
  - No implementation, scope expansion, credential operations, delegation, Git commits, pushes, PRs, merges, or releases.
- **Withdrawal procedure:** Owner updates or revokes this file at any time; without a clear grant, agents withhold writes.

**Owner disposition** — **APPROVED (full issue grant)** on `2026-12-29` for `github.com/Dhanyu-123/Langraph_Temporal` (`PUBLIC`).

