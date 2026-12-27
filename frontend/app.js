const api = async (path, opts = {}) => {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
};

function el(tag, attrs = {}, text = "") {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  if (text !== "") node.textContent = text;
  return node;
}

// Accessible Tabs
const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
const panels = Array.from(document.querySelectorAll('[role="tabpanel"]'));

function selectTab(tab) {
  tabs.forEach((t, idx) => {
    const selected = t === tab;
    t.setAttribute("aria-selected", String(selected));
    t.setAttribute("tabindex", selected ? "0" : "-1");
    panels[idx].hidden = !selected;
    if (selected) panels[idx].setAttribute("tabindex", "0");
    else panels[idx].removeAttribute("tabindex");
  });
  tab.scrollIntoView({ block: "nearest", inline: "nearest" });
}

tabs.forEach((tab, idx) => {
  tab.addEventListener("click", () => selectTab(tab));
  tab.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight") {
      const next = tabs[(idx + 1) % tabs.length];
      selectTab(next);
      next.focus();
    } else if (e.key === "ArrowLeft") {
      const prev = tabs[(idx - 1 + tabs.length) % tabs.length];
      selectTab(prev);
      prev.focus();
    }
  });
});

// Control Overview
async function refreshControl() {
  const data = await api("/api/control/overview");
  const st = data.control_state;

  const statusBadge = document.getElementById("global-status-badge");
  statusBadge.textContent = `Status: ${st.global_status.toUpperCase()}`;
  statusBadge.className = `badge ${
    st.global_status === "running" ? "badge-ok" : st.global_status === "killed" ? "badge-danger" : "badge-warn"
  }`;

  document.getElementById("mode-badge").textContent = `Mode: ${st.permission_mode}`;
  document.getElementById("permission-mode-select").value = st.permission_mode;
  document.getElementById("btn-reset-kill").hidden = !st.emergency_kill_switch;

  document.getElementById("stat-active-wf").textContent = String(data.counts.active_workflows);
  document.getElementById("stat-pending-app").textContent = String(data.counts.pending_approvals);
  document.getElementById("stat-failed").textContent = String(data.counts.failed_tasks);
  document.getElementById("stat-scheduled").textContent = String(data.counts.scheduled_tasks);

  const tbody = document.getElementById("agents-tbody");
  tbody.replaceChildren();
  for (const ag of data.agents) {
    const tr = el("tr");
    tr.append(
      el("td", {}, ag.name),
      el("td", {}, ag.role),
      el("td", {}, `${ag.status} (${ag.enabled ? "enabled" : "disabled"})`),
      el("td", {}, `$${ag.spend_usd.toFixed(2)} / $${ag.budget_limit_usd.toFixed(2)}`),
      el("td", {}, (ag.allowed_tools || []).join(", ")),
    );
    const tdBtn = el("td");
    const toggleBtn = el("button", { type: "button", class: "btn" }, ag.enabled ? "Disable" : "Enable");
    toggleBtn.addEventListener("click", async () => {
      await api(`/api/control/agents/${ag.id}/toggle`, {
        method: "POST",
        body: JSON.stringify({ enabled: !ag.enabled }),
      });
      await refreshAll();
    });
    tdBtn.appendChild(toggleBtn);
    tr.appendChild(tdBtn);
    tbody.appendChild(tr);
  }

  const appList = document.getElementById("approvals-list");
  appList.replaceChildren();
  if (!data.pending_approvals.length) {
    appList.appendChild(el("p", { class: "muted" }, "No pending approvals."));
  } else {
    for (const p of data.pending_approvals) {
      const item = el("div", { class: "list-item" });
      item.appendChild(el("div", {}, `${p.action_type} — ${p.target_entity} (${p.reason})`));
      const actions = el("div", { class: "btn-group" });
      const btnApprove = el("button", { type: "button", class: "btn btn-primary" }, "Approve");
      const btnReject = el("button", { type: "button", class: "btn btn-danger" }, "Reject");
      btnApprove.addEventListener("click", async () => {
        await api(`/api/approvals/${p.id}/decide`, { method: "POST", body: JSON.stringify({ approve: true }) });
        await refreshAll();
      });
      btnReject.addEventListener("click", async () => {
        await api(`/api/approvals/${p.id}/decide`, { method: "POST", body: JSON.stringify({ approve: false }) });
        await refreshAll();
      });
      actions.append(btnApprove, btnReject);
      item.appendChild(actions);
      appList.appendChild(item);
    }
  }

  const wfList = document.getElementById("workflows-list");
  wfList.replaceChildren();
  const wfs = await api("/api/workflows");
  if (!wfs.length) {
    wfList.appendChild(el("p", { class: "muted" }, "No workflow runs recorded yet."));
  } else {
    for (const w of wfs.slice(0, 8)) {
      const item = el("div", { class: "list-item" });
      item.appendChild(el("span", {}, `${w.workflow_type} [${w.status}] — step: ${w.current_step}`));
      if (w.status === "needs_reconciliation" || w.status === "failed") {
        const recBtn = el("button", { type: "button", class: "btn" }, "Recover");
        recBtn.addEventListener("click", async () => {
          await api(`/api/workflows/${w.id}/recover`, { method: "POST" });
          await refreshAll();
        });
        item.appendChild(recBtn);
      }
      wfList.appendChild(item);
    }
  }
}

async function refreshSecurity() {
  const matrix = await api("/api/permissions/matrix");
  const tbody = document.getElementById("matrix-tbody");
  tbody.replaceChildren();
  for (const r of matrix) {
    const tr = el("tr");
    tr.append(
      el("td", {}, r.action_type),
      el("td", {}, r.manual_policy),
      el("td", {}, r.supervised_policy),
      el("td", {}, r.autonomous_policy),
      el("td", {}, r.always_require_human_approval ? "Yes (Mandatory)" : "Conditional"),
    );
    tbody.appendChild(tr);
  }

  const logs = await api("/api/privacy/activity");
  const logList = document.getElementById("audit-log-list");
  logList.replaceChildren();
  for (const l of logs.slice(0, 10)) {
    logList.appendChild(el("div", { class: "list-item" }, `${l.actor} → ${l.action} [${l.outcome}]`));
  }
}

async function refreshCosts() {
  const data = await api("/api/costs/dashboard");
  const st = data.current_status;
  document.getElementById("cost-daily").textContent = `$${st.daily_spend_usd.toFixed(2)}`;
  document.getElementById("cost-monthly").textContent = `$${st.monthly_spend_usd.toFixed(2)}`;
  document.getElementById("cost-tokens").textContent = String(st.daily_tokens);

  const cfg = data.budget_config;
  document.getElementById("inp-daily-budget").value = cfg.daily_budget_usd;
  document.getElementById("inp-monthly-budget").value = cfg.monthly_budget_usd;
  document.getElementById("inp-token-limit").value = cfg.token_limit_daily;
  document.getElementById("inp-auto-pause").checked = cfg.auto_pause_on_threshold;

  const tbody = document.getElementById("cost-category-tbody");
  tbody.replaceChildren();
  for (const c of data.breakdown_by_category) {
    const tr = el("tr");
    tr.append(el("td", {}, c.category), el("td", {}, `$${c.cost_usd.toFixed(4)}`), el("td", {}, String(c.tokens)));
    tbody.appendChild(tr);
  }
}

async function refreshJobsAndDocs() {
  const jobs = await api("/api/jobs");
  const tbody = document.getElementById("jobs-tbody");
  tbody.replaceChildren();
  for (const j of jobs) {
    const tr = el("tr");
    const ev = (j.fraud_evidence || []).map((e) => `${e.signal}: ${e.detail}`).join(" | ") || "Verified clean";
    tr.append(
      el("td", {}, j.title),
      el("td", {}, j.company),
      el("td", {}, j.status),
      el("td", {}, String(j.quality_score)),
      el("td", {}, ev),
    );
    tbody.appendChild(tr);
  }

  const docs = await api("/api/documents");
  const docsList = document.getElementById("docs-list");
  docsList.replaceChildren();
  for (const d of docs.slice(0, 6)) {
    docsList.appendChild(
      el("div", { class: "list-item" }, `${d.doc_type} v${d.version_num} (${d.format.toUpperCase()}) — QA: ${d.qa_passed ? "PASSED" : "FAILED"}`),
    );
  }
}

async function refreshOps() {
  const health = await api("/api/ops/health");
  const hb = document.getElementById("health-badge");
  hb.textContent = `System: ${health.status}`;
  hb.className = `badge ${health.status === "healthy" ? "badge-ok" : "badge-danger"}`;

  const email = await api("/api/email/status");
  document.getElementById("email-oauth-status").textContent = email.oauth_connected
    ? `Connected: ${email.account_email} (Sent today: ${email.sent_today})`
    : "Gmail OAuth not connected";

  const tList = document.getElementById("email-threads-list");
  tList.replaceChildren();
  for (const t of email.threads.slice(0, 6)) {
    tList.appendChild(el("div", { class: "list-item" }, `${t.recipient_email} — ${t.classification} (${t.delivery_status})`));
  }

  const notifs = await api("/api/notifications");
  const nList = document.getElementById("notifications-list");
  nList.replaceChildren();
  for (const n of notifs.slice(0, 8)) {
    nList.appendChild(el("div", { class: "list-item" }, `[${n.severity.toUpperCase()}] ${n.title}: ${n.message}`));
  }
}

async function refreshAll() {
  await Promise.all([refreshControl(), refreshSecurity(), refreshCosts(), refreshJobsAndDocs(), refreshOps()]);
}

// Event Listeners
document.getElementById("btn-start-all").addEventListener("click", async () => { await api("/api/control/start-all", { method: "POST" }); await refreshAll(); });
document.getElementById("btn-pause-all").addEventListener("click", async () => { await api("/api/control/pause-all", { method: "POST" }); await refreshAll(); });
document.getElementById("btn-resume-all").addEventListener("click", async () => { await api("/api/control/resume-all", { method: "POST" }); await refreshAll(); });
document.getElementById("btn-stop-all").addEventListener("click", async () => { await api("/api/control/stop-all", { method: "POST" }); await refreshAll(); });
document.getElementById("btn-reset-kill").addEventListener("click", async () => { await api("/api/control/reset-kill-switch", { method: "POST" }); await refreshAll(); });
document.getElementById("permission-mode-select").addEventListener("change", async (e) => {
  await api("/api/control/permission-mode", { method: "POST", body: JSON.stringify({ mode: e.target.value }) });
  await refreshAll();
});

// Native Modal Dialogs
const killDialog = document.getElementById("kill-switch-dialog");
document.getElementById("btn-kill-switch").addEventListener("click", () => killDialog.showModal());
killDialog.addEventListener("close", async () => {
  const val = killDialog.returnValue;
  killDialog.returnValue = "";
  if (val === "confirm") {
    await api("/api/control/kill-switch", { method: "POST" });
    await refreshAll();
  }
});

const deleteDialog = document.getElementById("delete-account-dialog");
document.getElementById("btn-delete-account").addEventListener("click", () => deleteDialog.showModal());
deleteDialog.addEventListener("close", async () => {
  const val = deleteDialog.returnValue;
  deleteDialog.returnValue = "";
  if (val === "confirm") {
    const res = await api("/api/privacy/account/delete", { method: "POST" });
    document.getElementById("ops-output").textContent = JSON.stringify(res, null, 2);
    await refreshAll();
  }
});

document.getElementById("security-scan-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const res = await api("/api/security/scan-untrusted", {
    method: "POST",
    body: JSON.stringify({
      source_type: document.getElementById("scan-source-type").value,
      raw_text: document.getElementById("scan-raw-text").value,
    }),
  });
  document.getElementById("scan-output").textContent = JSON.stringify(res, null, 2);
  await refreshSecurity();
});

document.getElementById("budget-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await api("/api/costs/budget", {
    method: "PUT",
    body: JSON.stringify({
      daily_budget_usd: Number(document.getElementById("inp-daily-budget").value),
      monthly_budget_usd: Number(document.getElementById("inp-monthly-budget").value),
      token_limit_daily: Number(document.getElementById("inp-token-limit").value),
      auto_pause_on_threshold: document.getElementById("inp-auto-pause").checked,
    }),
  });
  await refreshCosts();
});

document.getElementById("job-analyze-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await api("/api/jobs/analyze", {
    method: "POST",
    body: JSON.stringify({
      title: document.getElementById("job-title").value,
      company: document.getElementById("job-company").value,
      application_url: document.getElementById("job-url").value,
      description: document.getElementById("job-desc").value,
      company_website: "https://acme.example.com",
    }),
  });
  await refreshAll();
});

document.getElementById("doc-gen-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await api("/api/documents/generate", {
    method: "POST",
    body: JSON.stringify({
      doc_type: document.getElementById("doc-type").value,
      format: document.getElementById("doc-format").value,
      sections: { Summary: document.getElementById("doc-summary").value },
    }),
  });
  await refreshJobsAndDocs();
});

document.getElementById("btn-connect-gmail").addEventListener("click", async () => {
  await api("/api/email/oauth/connect", { method: "POST", body: JSON.stringify({ account_email: "candidate@gmail.com" }) });
  await refreshOps();
});
document.getElementById("btn-revoke-gmail").addEventListener("click", async () => {
  await api("/api/email/oauth/revoke", { method: "POST" });
  await refreshOps();
});
document.getElementById("btn-backup-test").addEventListener("click", async () => {
  const res = await api("/api/ops/backup-test", { method: "POST" });
  document.getElementById("ops-output").textContent = JSON.stringify(res, null, 2);
});
document.getElementById("btn-export-data").addEventListener("click", async () => {
  const res = await api("/api/privacy/export");
  document.getElementById("ops-output").textContent = JSON.stringify(res, null, 2);
});

refreshAll().catch((err) => {
  console.error(err);
});
