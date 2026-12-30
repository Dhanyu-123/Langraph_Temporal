"""Single-page two-color Chat UI (#14243a / #f6f3ea) served at GET / (zero extra deps)."""

CHAT_UI_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Software Request Agent — Chat UI</title>
  <style>
    :root { --dark: #14243a; --light: #f6f3ea; --m1: rgba(20,36,58,0.06); --m2: rgba(20,36,58,0.18); --m3: rgba(20,36,58,0.62); }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: var(--light); color: var(--dark); height: 100vh; display: flex; flex-direction: column; }
    header { height: 54px; border-bottom: 1px solid var(--m2); padding: 0 20px; display: flex; align-items: center; justify-content: space-between; flex-shrink: 0; }
    header h1 { font-size: 15px; margin: 0; letter-spacing: -0.02em; }
    header a { color: var(--dark); font-size: 12px; font-family: ui-monospace, monospace; }
    main { flex: 1; min-height: 0; display: grid; grid-template-columns: 1.4fr 1fr; }
    @media (max-width: 900px) { main { grid-template-columns: 1fr; overflow-y: auto; } }
    .pane { display: flex; flex-direction: column; min-height: 0; padding: 16px 20px; }
    .pane + .pane { border-left: 1px solid var(--m2); background: var(--m1); }
    .lbl { font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; color: var(--m3); margin-bottom: 8px; }
    .chat-log { flex: 1; overflow-y: auto; border: 1px solid var(--m2); border-radius: 8px; background: var(--light); padding: 12px; display: flex; flex-direction: column; gap: 10px; margin-bottom: 12px; }
    .msg { max-width: 86%; padding: 9px 12px; border-radius: 8px; font-size: 13px; line-height: 1.45; white-space: pre-wrap; }
    .msg.user { align-self: flex-end; background: var(--dark); color: var(--light); }
    .msg.bot { align-self: flex-start; border: 1px solid var(--m2); background: var(--light); }
    .row { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
    input, select, textarea { font-family: inherit; font-size: 13px; color: var(--dark); background: var(--light); border: 1px solid var(--m2); border-radius: 6px; padding: 8px 10px; }
    input[type=text], textarea { width: 100%; }
    button { cursor: pointer; font-family: inherit; font-size: 12px; font-weight: 600; padding: 8px 12px; border-radius: 6px; border: 1px solid var(--dark); background: var(--dark); color: var(--light); white-space: nowrap; }
    button.sec { background: transparent; color: var(--dark); }
    button:disabled { opacity: 0.4; cursor: not-allowed; }
    .card { border: 1px solid var(--m2); border-radius: 8px; background: var(--light); padding: 12px; margin-bottom: 12px; font-size: 12px; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; word-break: break-all; }
  </style>
</head>
<body>
  <header>
    <h1>Software Request Agent — Front Desk Chat</h1>
    <div style="display:flex; gap:10px; align-items:center;">
      <button id="copyAllBtn" class="sec" style="padding:5px 10px;">Copy Full Session</button>
      <a href="/docs" target="_blank">/docs (Swagger API)</a>
    </div>
  </header>
  <main>
    <section class="pane">
      <div class="lbl">Employee Conversation (1.1 Front Desk)</div>
      <div class="chat-log" id="log">
        <div class="msg bot">Hi! Tell me what software you need (any language — e.g. "just read contracts", "URGENT edit contracts", or "upload to public converter").</div>
      </div>
      <div class="row">
        <select id="emp">
          <option value="emp_1">emp_1 (Alex)</option>
          <option value="emp_2">emp_2 (Sam)</option>
        </select>
        <input id="msg" type="text" placeholder="Type your software request..." />
        <button id="sendBtn">Send</button>
      </div>
      <div class="row">
        <button id="confirmBtn" class="sec" disabled>Confirm P2 &amp; Email Manager</button>
        <button id="statusBtn" class="sec" disabled>Refresh Status</button>
        <button id="cancelBtn" class="sec" disabled>Cancel</button>
        <button id="newBtn" class="sec">New Request</button>
      </div>
      <div class="mono" style="color:var(--m3);">Draft idempotency_key (persisted across refresh): <span id="idemView"></span></div>
    </section>

    <section class="pane">
      <div class="lbl">Active Request &amp; Fake Email Inbox (4.1 / 4.3)</div>
      <div class="card">
        <div><strong>Request ID:</strong> <span id="rid" class="mono">—</span></div>
        <div><strong>Status:</strong> <span id="st" class="mono">—</span></div>
        <div><strong>Product:</strong> <span id="pid" class="mono">—</span></div>
        <div><strong>Provider Ref:</strong> <span id="pref" class="mono">—</span></div>
        <div><strong>Email Thread:</strong> <span id="tid" class="mono">—</span></div>
      </div>

      <div class="lbl">Simulate Manager Reply (Poem / Multilingual / Conditional)</div>
      <div class="card">
        <div class="row">
          <input id="mgrEmail" type="text" value="maya.mgr@example.test" />
        </div>
        <textarea id="mgrBody" rows="4" placeholder="e.g. Roses are red, I say APPROVED!"></textarea>
        <div class="row" style="margin-top:8px; margin-bottom:0;">
          <button id="replyBtn" disabled>Send Manager Reply</button>
          <button id="pollImapBtn" class="sec">Check Real Inbox (IMAP)</button>
        </div>
      </div>
    </section>
  </main>

  <script>
    const keyStore = "sra_draft_idem_key";
    let idemKey = localStorage.getItem(keyStore);
    if (!idemKey) { idemKey = crypto.randomUUID(); localStorage.setItem(keyStore, idemKey); }
    let activeReqId = null;
    let activeEmail = null;

    const $ = id => document.getElementById(id);
    $("idemView").textContent = idemKey;

    function addMsg(role, text) {
      const div = document.createElement("div");
      div.className = "msg " + role;
      div.textContent = text;
      $("log").appendChild(div);
      $("log").scrollTop = $("log").scrollHeight;
    }

    function updateCard(data) {
      if (data.request_id) { activeReqId = data.request_id; $("rid").textContent = data.request_id; }
      if (data.status) $("st").textContent = data.status;
      if (data.product_id) $("pid").textContent = data.product_id;
      if (data.provider_ref) $("pref").textContent = data.provider_ref;
      $("statusBtn").disabled = !activeReqId;
      $("cancelBtn").disabled = !activeReqId;
      $("confirmBtn").disabled = data.status !== "WAITING_CONFIRMATION";
    }

    $("sendBtn").onclick = async () => {
      const message = $("msg").value.trim();
      if (!message) return;
      addMsg("user", message);
      $("msg").value = "";
      const res = await fetch("/requests", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ employee_id: $("emp").value, message, idempotency_key: idemKey }),
      });
      const data = await res.json();
      updateCard(data);
      addMsg("bot", `[${data.policy_code || data.status}] ${data.message || data.status}\nrequest_id=${data.request_id} (dedup=${data.deduplicated})`);
      if (res.ok && data.request_id) {
        // Server confirmed receipt: rotate idempotency_key so the next message starts a NEW request
        idemKey = crypto.randomUUID();
        localStorage.setItem(keyStore, idemKey);
        $("idemView").textContent = idemKey;
      }
    };

    $("msg").addEventListener("keydown", e => { if (e.key === "Enter") $("sendBtn").click(); });

    $("confirmBtn").onclick = async () => {
      if (!activeReqId) return;
      const res = await fetch(`/requests/${activeReqId}/confirm`, { method: "POST" });
      const data = await res.json();
      activeEmail = data;
      $("tid").textContent = data.thread_id || "—";
      $("replyBtn").disabled = !data.thread_id;
      updateCard({ request_id: activeReqId, status: "AWAITING_APPROVAL" });
      addMsg("bot", `Approval email sent (fake transport): ${data.approval_id}\nthread=${data.thread_id}`);
    };

    $("replyBtn").onclick = async () => {
      if (!activeEmail) return;
      const body = $("mgrBody").value.trim();
      if (!body) return;
      const res = await fetch("/email/inbound", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message_id: `<reply-${crypto.randomUUID()}@local.test>`,
          sender_email: $("mgrEmail").value.trim(),
          thread_id: activeEmail.thread_id,
          in_reply_to: activeEmail.message_id,
          body,
          token: activeEmail.token,
        }),
      });
      const data = await res.json();
      addMsg("bot", `Manager reply processed → ${JSON.stringify(data)}`);
      $("statusBtn").click();
    };

    $("pollImapBtn").onclick = async () => {
      addMsg("bot", "Checking real IMAP inbox for manager reply...");
      const res = await fetch("/email/poll-imap", { method: "POST" });
      const data = await res.json();
      addMsg("bot", `IMAP check → ${JSON.stringify(data)}`);
      if (activeReqId) $("statusBtn").click();
    };

    $("statusBtn").onclick = async () => {
      if (!activeReqId) return;
      const res = await fetch(`/requests/${activeReqId}`);
      const data = await res.json();
      updateCard(data);
    };

    $("cancelBtn").onclick = async () => {
      if (!activeReqId) return;
      const res = await fetch(`/requests/${activeReqId}/cancel`, { method: "POST" });
      const data = await res.json();
      updateCard(data);
      addMsg("bot", `Cancelled: ${data.status}`);
    };

    $("copyAllBtn").onclick = async () => {
      const msgs = [...$("log").querySelectorAll(".msg")]
        .map(el => (el.classList.contains("user") ? "USER: " : "AGENT: ") + el.textContent.trim())
        .join("\\n\\n");
      const snapshot = [
        "=== EMPLOYEE CONVERSATION ===",
        msgs,
        "",
        "=== ACTIVE REQUEST & FAKE EMAIL INBOX ===",
        `Request ID: ${$("rid").textContent}`,
        `Status: ${$("st").textContent}`,
        `Product: ${$("pid").textContent}`,
        `Provider Ref: ${$("pref").textContent}`,
        `Email Thread: ${$("tid").textContent}`,
        `Draft idempotency_key: ${$("idemView").textContent}`,
        "",
        "=== MANAGER EMAIL & REPLY ===",
        `Manager Email: ${$("mgrEmail").value}`,
        `Manager Reply:\\n${$("mgrBody").value}`,
      ].join("\\n");
      try {
        await navigator.clipboard.writeText(snapshot);
      } catch {
        const ta = document.createElement("textarea");
        ta.value = snapshot;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      const orig = $("copyAllBtn").textContent;
      $("copyAllBtn").textContent = "Copied!";
      setTimeout(() => { $("copyAllBtn").textContent = orig; }, 1500);
    };

    $("newBtn").onclick = () => {
      idemKey = crypto.randomUUID();
      localStorage.setItem(keyStore, idemKey);
      $("idemView").textContent = idemKey;
      activeReqId = null;
      activeEmail = null;
      $("rid").textContent = "—"; $("st").textContent = "—"; $("pid").textContent = "—"; $("pref").textContent = "—"; $("tid").textContent = "—";
      $("confirmBtn").disabled = true; $("statusBtn").disabled = true; $("cancelBtn").disabled = true; $("replyBtn").disabled = true;
      addMsg("bot", "Started a new draft with a fresh idempotency_key.");
    };
  </script>
</body>
</html>
"""

