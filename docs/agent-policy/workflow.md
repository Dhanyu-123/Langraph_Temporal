## Implementation approval and side effects

1. Define the problem, current and intended behavior, observable acceptance
   criteria and exclusions. Review the applicable repository and domain rules.
   Preserve all existing data, security, architecture and release boundaries.
2. Present a written plan and task list before implementation. Identify affected
   repositories, files, interfaces, dependencies, configuration, data and cost.
   Cover normal behavior, failures, retries, fallback, cancellation, concurrency,
   compatibility, downstream effects, risks, recovery and unresolved choices.
   Classify persistent changes under the local data contract. Include docs,
   tests and exact deployment or restart steps, or explicitly defer them.
3. Get explicit owner approval for the plan and tasks in the current conversation.
   Until then, investigate read-only. Do not edit, create scratch files, run
   tests or simulations, install, migrate, restart, stage or commit. Only the
   expressly granted issue operations and private pending record are exceptions.
   An explicit read-only request prohibits every write. A question, preference,
   issue, generated plan or checklist never approves implementation. A precise
   instruction for an exact edit covers that edit alone where local policy allows.
4. Preserve the approved scope across handoffs, compaction and delegation.
   Obtain authority for delegation first. Carry all constraints to delegates
   and review their combined results. Obtain approval for material changes,
   including governance, architecture, security, data, release gates, interfaces,
   dependencies, defaults, another repository or a new acceptance criterion.
   Continue unchanged approved work without repeated permission requests.
   Preserve unrelated work and capture material findings under the issue policy.
   Stop implementation on a request for review.
5. Verify the actual user journey, side effects, regressions, negative paths,
   concurrency and cancellation where applicable. Isolate fixtures first.
   Preserve valid tests. A testing request cannot authorize use of owner data,
   paid services, deployment or live mutations. Keep isolated and live evidence
   separate. Recheck affected inputs when concurrent edits arrive.
6. Report exact checks, failures, skips, risks and remaining criteria. Append
   the approved scope, tasks, decisions, results, files and Git disposition to
   the existing implementation audit. Distinguish source readiness, isolated
   verification, deployment and owner acceptance. Follow stricter local gates.

## Shared safety

- **Authorization:** Planning/review requests authorize read-only investigation.
  Apply only the recorded issue exceptions in the approved local policy.
  Implement only approved scope. Do not ask again for actions already covered.
  Include relevant documentation and verification records in implementation.
  Cross-repository writes require explicit scope and that repository's instructions.
  Deployment, live migrations, restarts, credentials, and destructive operations
  require authorization covering the exact operation.
- **Owner data:** Preserve existing databases, volumes, dumps, snapshots, recovery
  files, their names and Git tracking. They are never disposable test fixtures.
  Never run volume removal, database/schema drops, broad truncation, destructive
  resets/seeds or Alembic downgrades against owner assets without exact approval.
  Database tests require a newly created, uniquely named disposable database;
  inspect fixtures and verify its exact target before migration, cleanup or drop.
  Repository-specific protected assets and approval requirements still apply.
- **Secrets:** Do not read or print live secret files, credentials or authorization
  headers. Inspect example configuration and placeholders; never expose secrets
  or personal data in logs, tests, plans or command output.
- **Working tree:** Preserve pre-existing edits, staged content and other agents'
  work. Review the staged diff and stage only task-owned paths/hunks. If unrelated
  staged changes would enter a commit, leave it uncommitted and report why.
  Never use broad staging (`git add .`, `git add -A`, `git add -u`) or stage owner
  backups, secrets, unrelated generated files or recovery artifacts.
- **Git boundaries:** Local commits, pushes, PRs, merges, rebases, amends/history
  rewrites, tag changes, branch deletion, and discarding existing work are
  **owner-only** in this repository (see [local Git decision](git-authority.md)).
  Agents must leave changes unstaged/uncommitted unless explicitly authorized.
- **Verification:** Run applicable repository checks for affected components.
  Reuse results while their inputs remain unchanged; repeat invalidated checks.
  Finish with `git diff --check` and `git status --short`. Report skipped/blocked
  checks and selected-test coverage accurately; record the implementation audit.

## Issue tracking and audit

Follow [GitHub issue management](issues.md) at development task start, when
work is deferred, when material findings or progress arise, when referencing
work in authorized commits or pull requests, and at handoff. Apply the
owner's recorded permissions. Explicit read-only instructions prohibit
all writes. Keep the audit (`docs/approved_plans_log.md`) and include issue
links and outstanding decisions.
Existing implementation, data, Git, credential and release controls still apply.
Verify the [issue grant](authority.md) and [local Git decision](git-authority.md)
independently. A missing or pending grant gives no permission. Preserve any
active stricter rule and resolve conflicts with the owner before affected writes.

