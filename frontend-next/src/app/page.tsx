"use client";

import React, { useEffect, useState } from "react";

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

interface OverviewData {
  control_state: { global_status: string; permission_mode: string; emergency_kill_switch: boolean };
  counts: { active_workflows: number; pending_approvals: number; failed_tasks: number; scheduled_tasks: number };
}

export default function CareerPilotDashboard() {
  const [activeView, setActiveView] = useState<ViewName>("Overview");
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [agentsCount, setAgentsCount] = useState<number>(17);
  const [apiBase] = useState<string>(process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000");

  useEffect(() => {
    fetch(`${apiBase}/api/control/overview`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (d) setOverview(d); })
      .catch(() => {});

    fetch(`${apiBase}/api/v1/agents/specialized`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (Array.isArray(d)) setAgentsCount(d.length); })
      .catch(() => {});
  }, [apiBase]);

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
            Connected API: <code>{apiBase}</code> | Specialized Agents: <strong>{agentsCount}</strong>
          </p>
          {overview ? (
            <p>
              Global Status: <strong>{overview.control_state.global_status}</strong> | Mode:{" "}
              <strong>{overview.control_state.permission_mode}</strong> | Pending Approvals:{" "}
              <strong>{overview.counts.pending_approvals}</strong>
            </p>
          ) : (
            <p>Backend ready at {apiBase} (live telemetry loads when API is reachable).</p>
          )}
        </div>
      </main>
    </div>
  );
}
