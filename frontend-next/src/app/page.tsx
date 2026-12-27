"use client";

import React, { useCallback, useEffect, useState } from "react";

const VIEWS = [
  "Overview",
  "Career Profile",
  "Resume Manager",
  "Job Discovery",
  "Recommended Jobs",
  "Application Pipeline",
  "Auto Applications",
  "Recruiter Outreach",
  "Email Responses",
  "Interview Tracker",
  "AI Memory",
  "Analytics",
  "Country Risk Settings",
  "Automation Settings",
  "Integrations",
  "Approvals",
  "Resource Usage",
  "Security and Audit Logs",
] as const;

type ViewName = (typeof VIEWS)[number];

export default function CareerPilotDashboard() {
  const [activeView, setActiveView] = useState<ViewName>("Overview");
  const [apiBase] = useState<string>(
    process.env.NEXT_PUBLIC_API_URL || "https://jobs-ledger-ai-api-shubham666s-projects.vercel.app"
  );

  const [overview, setOverview] = useState<any>(null);
  const [jobs, setJobs] = useState<any[]>([]);
  const [linkedinLinks, setLinkedinLinks] = useState<any[]>([]);
  const [docs, setDocs] = useState<any[]>([]);
  const [apps, setApps] = useState<any[]>([]);
  const [workflows, setWorkflows] = useState<any[]>([]);
  const [matrix, setMatrix] = useState<any[]>([]);
  const [costs, setCosts] = useState<any>(null);
  const [emailStatus, setEmailStatus] = useState<any>(null);
  const [notifs, setNotifs] = useState<any[]>([]);
  const [audits, setAudits] = useState<any[]>([]);
  const [specializedAgents, setSpecializedAgents] = useState<any[]>([]);
  const [countryRisks, setCountryRisks] = useState<any[]>([]);
  const [sources, setSources] = useState<any[]>([]);
  const [metrics, setMetrics] = useState<any>(null);

  // Interactive form states
  const [query, setQuery] = useState("Python Backend");
  const [location, setLocation] = useState("India");
  const [loadingJobs, setLoadingJobs] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");
  const [resumeResult, setResumeResult] = useState<any>(null);
  const [resumeError, setResumeError] = useState<string | null>(null);
  const [scanText, setScanText] = useState("");
  const [scanOutput, setScanOutput] = useState<any>(null);
  const [matchResult, setMatchResult] = useState<any>(null);
  const [opsOutput, setOpsOutput] = useState<any>(null);

  const safeFetch = useCallback(async (path: string, opts?: RequestInit) => {
    const r = await fetch(`${apiBase}${path}`, opts);
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
    return data;
  }, [apiBase]);

  const refreshAll = useCallback(async () => {
    const tasks = [
      safeFetch("/api/control/overview").then(setOverview).catch(() => {}),
      safeFetch("/api/jobs").then(setJobs).catch(() => {}),
      safeFetch("/api/documents").then(setDocs).catch(() => {}),
      safeFetch("/api/applications").then(setApps).catch(() => {}),
      safeFetch("/api/workflows").then(setWorkflows).catch(() => {}),
      safeFetch("/api/permissions/matrix").then(setMatrix).catch(() => {}),
      safeFetch("/api/costs/dashboard").then(setCosts).catch(() => {}),
      safeFetch("/api/email/status").then(setEmailStatus).catch(() => {}),
      safeFetch("/api/notifications").then(setNotifs).catch(() => {}),
      safeFetch("/api/privacy/activity").then(setAudits).catch(() => {}),
      safeFetch("/api/v1/agents/specialized").then(setSpecializedAgents).catch(() => {}),
      safeFetch("/api/v1/country-risk").then(setCountryRisks).catch(() => {}),
      safeFetch("/api/v1/compliance/sources").then(setSources).catch(() => {}),
      safeFetch("/api/ops/metrics").then(setMetrics).catch(() => {}),
    ];
    await Promise.all(tasks);
  }, [safeFetch]);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  async function runControl(action: string, body?: any) {
    try {
      await safeFetch(`/api/control/${action}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : undefined,
      });
      await refreshAll();
    } catch (e: any) {
      setStatusMsg(e.message);
    }
  }

  async function discoverLiveJobs(e: React.FormEvent) {
    e.preventDefault();
    setLoadingJobs(true);
    setStatusMsg("");
    try {
      const data = await safeFetch("/api/jobs/discover-live", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query, location, limit: 8 }),
      });
      setJobs(data.jobs || []);
      setLinkedinLinks(data.linkedin_search_links || []);
      setStatusMsg(`Discovered & screened ${data.discovered_count} live jobs.`);
      await refreshAll();
    } catch (e: any) {
      setStatusMsg(e.message);
    } finally {
      setLoadingJobs(false);
    }
  }

  async function handleResumeUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setResumeError(null);
    setResumeResult(null);
    const fd = new FormData();
    fd.append("file", file);
    try {
      const r = await fetch(`${apiBase}/api/documents/screen`, { method: "POST", body: fd });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Resume screening failed");
      setResumeResult(data);
    } catch (err: any) {
      setResumeError(err.message || "Resume screening error");
    }
  }

  async function generateResumeDoc() {
    try {
      const res = await safeFetch("/api/documents/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          doc_type: "resume",
          format: "pdf",
          sections: { Summary: "6+ years Python, FastAPI, PostgreSQL, and Agentic AI engineering." },
        }),
      });
      setStatusMsg(`Generated PDF Resume v${res.version_num} (QA passed: ${res.qa_passed})`);
      await refreshAll();
    } catch (e: any) {
      setStatusMsg(e.message);
    }
  }

  async function runMatchCheck(jobId: string) {
    try {
      const res = await safeFetch("/api/v1/jobs/match", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          job_id: jobId,
          candidate_skills: ["python", "fastapi", "postgresql", "docker", "ai"],
          required_skills: ["python", "fastapi"],
          candidate_years_exp: 6,
          required_years_exp: 3,
          target_country_code: "IN",
        }),
      });
      setMatchResult(res);
    } catch (e: any) {
      setStatusMsg(e.message);
    }
  }

  return (
    <div className="layout">
      <aside className="sidebar" aria-label="Dashboard Views">
        <h1>CareerPilot AI v2.0</h1>
        {VIEWS.map((view) => (
          <button
            key={view}
            type="button"
            className="nav-btn"
            aria-current={activeView === view ? "page" : undefined}
            onClick={() => setActiveView(view)}
          >
            {view}
          </button>
        ))}
      </aside>

      <main className="main">
        <div className="card">
          <h2>{activeView}</h2>
          <p>
            API: <code>{apiBase}</code> | Status:{" "}
            <strong>{overview?.control_state?.global_status?.toUpperCase() || "CONNECTING"}</strong> | Mode:{" "}
            <strong>{overview?.control_state?.permission_mode || "supervised"}</strong>
          </p>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginTop: "0.5rem" }}>
            <button type="button" onClick={() => runControl("start-all")}>Start All</button>
            <button type="button" onClick={() => runControl("pause-all")}>Pause All</button>
            <button type="button" onClick={() => runControl("resume-all")}>Resume All</button>
            <button type="button" onClick={() => runControl("stop-all")}>Stop All</button>
            <button type="button" onClick={() => runControl("kill-switch")} style={{ color: "#b91c1c" }}>
              Emergency Kill Switch
            </button>
            {overview?.control_state?.emergency_kill_switch && (
              <button type="button" onClick={() => runControl("reset-kill-switch")}>Reset Kill Switch</button>
            )}
          </div>
          {statusMsg && <p style={{ marginTop: "0.5rem" }}><strong>{statusMsg}</strong></p>}
        </div>

        {activeView === "Overview" && (
          <div className="card">
            <h3>Platform Telemetry</h3>
            <p>
              Active Workflows: <strong>{overview?.counts?.active_workflows ?? 0}</strong> | Pending Approvals:{" "}
              <strong>{overview?.counts?.pending_approvals ?? 0}</strong> | Failed/Reconcile:{" "}
              <strong>{overview?.counts?.failed_tasks ?? 0}</strong> | Screened Jobs: <strong>{jobs.length}</strong>
            </p>
            <h4>Recent Notifications ({notifs.length})</h4>
            <ul>
              {notifs.slice(0, 5).map((n) => (
                <li key={n.id}>[{n.severity}] {n.title}: {n.message}</li>
              ))}
            </ul>
          </div>
        )}

        {activeView === "Career Profile" && (
          <div className="card">
            <h3>Candidate Profile &amp; Verified Fact Provenance</h3>
            <p>Distinguishes verified facts, user-provided unverified info, AI suggestions, and unknown fields. AI suggestions are never auto-verified.</p>
            <p>Supabase Project: <code>{process.env.NEXT_PUBLIC_SUPABASE_URL || "configured"}</code></p>
          </div>
        )}

        {activeView === "Resume Manager" && (
          <div className="card">
            <h3>Resume Upload, Screening &amp; PDF/DOCX QA</h3>
            <input type="file" accept=".pdf,.docx,.txt" onChange={handleResumeUpload} />
            <button type="button" onClick={generateResumeDoc} style={{ marginLeft: "0.75rem" }}>
              Generate &amp; QA PDF Resume
            </button>
            {resumeError && <p style={{ color: "#b91c1c" }}>{resumeError}</p>}
            {resumeResult && <pre>{JSON.stringify(resumeResult, null, 2)}</pre>}
            <h4>Document Versions ({docs.length})</h4>
            <ul>
              {docs.map((d) => (
                <li key={d.id}>{d.doc_type} v{d.version_num} ({d.format.toUpperCase()}) — QA: {d.qa_passed ? "PASSED" : "FAILED"}</li>
              ))}
            </ul>
          </div>
        )}

        {(activeView === "Job Discovery" || activeView === "Recommended Jobs") && (
          <div className="card">
            <h3>Live Internet &amp; LinkedIn Job Discovery (80% Match &amp; Fraud Screening)</h3>
            <form onSubmit={discoverLiveJobs} style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginBottom: "1rem" }}>
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Role / Skills" />
              <input value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Location (India, Remote)" />
              <button type="submit" disabled={loadingJobs}>
                {loadingJobs ? "Discovering..." : "Discover Live Jobs"}
              </button>
              <button
                type="button"
                onClick={() =>
                  safeFetch("/api/applications/auto-prepare", { method: "POST" })
                    .then((res) => {
                      setStatusMsg(`Prepared ${res.prepared_count} eligible jobs (${res.permission_mode} mode).`);
                      return refreshAll();
                    })
                    .catch((err: any) => setStatusMsg(err.message))
                }
              >
                Auto-Prepare Eligible (&ge; 80%)
              </button>
            </form>
            {linkedinLinks.length > 0 && (
              <div style={{ marginBottom: "1rem" }}>
                <strong>LinkedIn Direct Search Links:</strong>
                <ul>
                  {linkedinLinks.map((l, i) => (
                    <li key={i}><a href={l.url} target="_blank" rel="noreferrer">{l.role} ({l.location})</a></li>
                  ))}
                </ul>
              </div>
            )}
            {matchResult && <pre>{JSON.stringify(matchResult, null, 2)}</pre>}
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.88rem" }}>
              <thead>
                <tr><th>Role</th><th>Company</th><th>Quality</th><th>Status</th><th>Match</th><th>Apply</th></tr>
              </thead>
              <tbody>
                {jobs.map((j) => (
                  <tr key={j.id}>
                    <td>{j.title}</td>
                    <td>{j.company}</td>
                    <td>{j.quality_score}</td>
                    <td>{j.status}</td>
                    <td><button type="button" onClick={() => runMatchCheck(j.id)}>Evaluate 80%</button></td>
                    <td><a href={j.application_url} target="_blank" rel="noreferrer">Open</a></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {activeView === "Application Pipeline" && (
          <div className="card">
            <h3>Application Pipeline (12-Point Pre-Submission &amp; NEEDS_RECONCILIATION)</h3>
            <p>Total Applications: <strong>{apps.length}</strong></p>
            <ul>
              {apps.map((a) => (
                <li key={a.id}>App {a.id.slice(0, 8)} — Job {a.job_id.slice(0, 8)} — Status: <strong>{a.status}</strong></li>
              ))}
            </ul>
          </div>
        )}

        {activeView === "Auto Applications" && (
          <div className="card">
            <h3>Durable Workflows &amp; Auto-Execution</h3>
            <label>
              Permission Mode:{" "}
              <select
                value={overview?.control_state?.permission_mode || "supervised"}
                onChange={(e) => runControl("permission-mode", { mode: e.target.value })}
              >
                <option value="manual">Manual</option>
                <option value="supervised">Supervised</option>
                <option value="autonomous">Autonomous</option>
              </select>
            </label>
            <ul>
              {workflows.map((w) => (
                <li key={w.id}>{w.workflow_type} [{w.status}] — step: {w.current_step}</li>
              ))}
            </ul>
          </div>
        )}

        {(activeView === "Recruiter Outreach" || activeView === "Email Responses") && (
          <div className="card">
            <h3>Email Intelligence &amp; Outreach</h3>
            <p>Gmail OAuth: <strong>{emailStatus?.oauth_connected ? `Connected (${emailStatus.account_email})` : "Disconnected"}</strong></p>
            <ul>
              {(emailStatus?.threads || []).map((t: any) => (
                <li key={t.id}>{t.recipient_email} — {t.classification} ({t.delivery_status})</li>
              ))}
            </ul>
          </div>
        )}

        {activeView === "Interview Tracker" && (
          <div className="card">
            <h3>Interview &amp; Offer Pipeline</h3>
            <p>Tracks interview rounds, meeting links, feedback, offers, negotiations, and prevents duplicate calendar events.</p>
          </div>
        )}

        {activeView === "AI Memory" && (
          <div className="card">
            <h3>17 Specialized AI Agents</h3>
            <ul>
              {specializedAgents.map((a) => (
                <li key={a.id}><strong>{a.name}</strong>: {a.responsibility} (tools: {(a.allowed_tools || []).join(", ")})</li>
              ))}
            </ul>
          </div>
        )}

        {activeView === "Analytics" && (
          <div className="card">
            <h3>System &amp; Performance Analytics</h3>
            <pre>{JSON.stringify(metrics, null, 2)}</pre>
          </div>
        )}

        {activeView === "Country Risk Settings" && (
          <div className="card">
            <h3>International Eligibility &amp; Country Risk</h3>
            <p>Default: India requires no sponsorship; other countries require sponsorship unless explicitly verified.</p>
            <ul>
              {countryRisks.map((c, idx) => (
                <li key={idx}>{c.country_code} ({c.country_name}) — Risk: {c.risk_level} | Excluded: {String(c.excluded)}</li>
              ))}
            </ul>
          </div>
        )}

        {activeView === "Automation Settings" && (
          <div className="card">
            <h3>8-Action Permission Matrix &amp; Agent Controls</h3>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem" }}>
              <thead><tr><th>Action</th><th>Manual</th><th>Supervised</th><th>Autonomous</th><th>Human Gate</th></tr></thead>
              <tbody>
                {matrix.map((m) => (
                  <tr key={m.action_type}>
                    <td>{m.action_type}</td><td>{m.manual_policy}</td><td>{m.supervised_policy}</td><td>{m.autonomous_policy}</td>
                    <td>{m.always_require_human_approval ? "Mandatory" : "Conditional"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {activeView === "Integrations" && (
          <div className="card">
            <h3>Integrations &amp; Source Compliance Registry</h3>
            <button type="button" onClick={() => safeFetch("/api/email/oauth/connect", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ account_email: "candidate@gmail.com" }) }).then(refreshAll)}>
              Connect Gmail OAuth
            </button>
            <button type="button" onClick={() => safeFetch("/api/email/oauth/revoke", { method: "POST" }).then(refreshAll)} style={{ marginLeft: "0.5rem" }}>
              Revoke Gmail OAuth
            </button>
            <ul>
              {sources.map((s) => (
                <li key={s.source_name}>{s.source_name} ({s.integration_type}) — Permitted: {String(s.automation_permitted)}</li>
              ))}
            </ul>
          </div>
        )}

        {activeView === "Approvals" && (
          <div className="card">
            <h3>Pending Human Approvals</h3>
            {(overview?.pending_approvals || []).length === 0 ? (
              <p>No pending approvals.</p>
            ) : (
              <ul>
                {overview.pending_approvals.map((p: any) => (
                  <li key={p.id}>
                    {p.action_type} — {p.target_entity}
                    <button type="button" onClick={() => safeFetch(`/api/approvals/${p.id}/decide`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ approve: true }) }).then(refreshAll)}>
                      Approve
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {activeView === "Resource Usage" && (
          <div className="card">
            <h3>Cost &amp; Budget Management</h3>
            <p>
              Daily Spend: <strong>${costs?.current_status?.daily_spend_usd ?? 0}</strong> / ${costs?.budget_config?.daily_budget_usd ?? 10} |
              Monthly Spend: <strong>${costs?.current_status?.monthly_spend_usd ?? 0}</strong> / ${costs?.budget_config?.monthly_budget_usd ?? 150}
            </p>
          </div>
        )}

        {activeView === "Security and Audit Logs" && (
          <div className="card">
            <h3>Security, Prompt-Injection Scanner &amp; Privacy Controls</h3>
            <div style={{ display: "flex", gap: "0.5rem", marginBottom: "0.75rem" }}>
              <input value={scanText} onChange={(e) => setScanText(e.target.value)} placeholder="Test untrusted text..." style={{ flex: 1 }} />
              <button type="button" onClick={() => safeFetch("/api/security/scan-untrusted", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ raw_text: scanText, source_type: "job_description" }) }).then(setScanOutput)}>
                Scan Untrusted Text
              </button>
              <button type="button" onClick={() => safeFetch("/api/ops/backup-test", { method: "POST" }).then(setOpsOutput)}>
                DB Backup &amp; Restore Test
              </button>
            </div>
            {scanOutput && <pre>{JSON.stringify(scanOutput, null, 2)}</pre>}
            {opsOutput && <pre>{JSON.stringify(opsOutput, null, 2)}</pre>}
            <h4>Recent Audit Events ({audits.length})</h4>
            <ul>
              {audits.slice(0, 10).map((a) => (
                <li key={a.id}>{a.actor} → {a.action} [{a.outcome}]</li>
              ))}
            </ul>
          </div>
        )}
      </main>
    </div>
  );
}
