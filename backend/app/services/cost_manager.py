from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.entities import AgentConfig, BudgetConfig, UsageMetric
from app.services.control_plane import pause_all_agents
from app.services.notifications import emit_notification
from app.services.security_defence import record_audit_log


def get_or_create_budget_config(db: Session) -> BudgetConfig:
    cfg = db.query(BudgetConfig).filter(BudgetConfig.id == 1).first()
    if not cfg:
        cfg = BudgetConfig(
            id=1,
            daily_budget_usd=10.0,
            monthly_budget_usd=150.0,
            token_limit_daily=500000,
            alert_threshold_pct=0.8,
            auto_pause_on_threshold=True,
        )
        db.add(cfg)
        db.commit()
        db.refresh(cfg)
    return cfg


def update_budget_config(
    db: Session,
    daily_budget_usd: float | None = None,
    monthly_budget_usd: float | None = None,
    token_limit_daily: int | None = None,
    alert_threshold_pct: float | None = None,
    auto_pause_on_threshold: bool | None = None,
) -> BudgetConfig:
    cfg = get_or_create_budget_config(db)
    if daily_budget_usd is not None:
        cfg.daily_budget_usd = daily_budget_usd
    if monthly_budget_usd is not None:
        cfg.monthly_budget_usd = monthly_budget_usd
    if token_limit_daily is not None:
        cfg.token_limit_daily = token_limit_daily
    if alert_threshold_pct is not None:
        cfg.alert_threshold_pct = alert_threshold_pct
    if auto_pause_on_threshold is not None:
        cfg.auto_pause_on_threshold = auto_pause_on_threshold
    db.commit()
    db.refresh(cfg)
    return cfg


def record_usage(
    db: Session,
    agent_name: str,
    category: str,
    cost_usd: float,
    model_name: str | None = None,
    tokens_in: int = 0,
    tokens_out: int = 0,
    units: float = 0.0,
    workflow_id: str | None = None,
) -> dict[str, Any]:
    """Record resource usage and enforce daily/monthly/per-agent budget and token thresholds."""
    metric = UsageMetric(
        agent_name=agent_name,
        category=category,
        model_name=model_name,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=cost_usd,
        units=units,
        workflow_id=workflow_id,
    )
    db.add(metric)

    agent = db.query(AgentConfig).filter(AgentConfig.name == agent_name).first()
    if agent:
        agent.spend_usd = round(agent.spend_usd + cost_usd, 6)
        agent.tokens_used += tokens_in + tokens_out

    db.commit()
    return check_budget_thresholds(db, agent_name=agent_name)


def check_budget_thresholds(db: Session, agent_name: str | None = None) -> dict[str, Any]:
    cfg = get_or_create_budget_config(db)
    now = datetime.now(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    daily_spend = (
        db.query(func.coalesce(func.sum(UsageMetric.cost_usd), 0.0))
        .filter(UsageMetric.created_at >= day_start)
        .scalar()
    )
    monthly_spend = (
        db.query(func.coalesce(func.sum(UsageMetric.cost_usd), 0.0))
        .filter(UsageMetric.created_at >= month_start)
        .scalar()
    )
    daily_tokens = (
        db.query(func.coalesce(func.sum(UsageMetric.tokens_in + UsageMetric.tokens_out), 0))
        .filter(UsageMetric.created_at >= day_start)
        .scalar()
    )

    alerts: list[str] = []
    auto_paused = False

    if daily_spend >= cfg.daily_budget_usd:
        alerts.append(f"Daily budget exceeded: ${daily_spend:.2f} / ${cfg.daily_budget_usd:.2f}")
    elif daily_spend >= cfg.daily_budget_usd * cfg.alert_threshold_pct:
        alerts.append(f"Daily budget threshold ({int(cfg.alert_threshold_pct*100)}%) reached: ${daily_spend:.2f}")

    if monthly_spend >= cfg.monthly_budget_usd:
        alerts.append(f"Monthly budget exceeded: ${monthly_spend:.2f} / ${cfg.monthly_budget_usd:.2f}")
    elif monthly_spend >= cfg.monthly_budget_usd * cfg.alert_threshold_pct:
        alerts.append(f"Monthly budget threshold reached: ${monthly_spend:.2f}")

    if daily_tokens >= cfg.token_limit_daily:
        alerts.append(f"Daily token limit exceeded: {daily_tokens} / {cfg.token_limit_daily}")

    if agent_name:
        agent = db.query(AgentConfig).filter(AgentConfig.name == agent_name).first()
        if agent and (agent.spend_usd >= agent.budget_limit_usd or agent.tokens_used >= agent.token_limit):
            alerts.append(f"Agent '{agent_name}' exceeded its per-agent budget or token limit")
            agent.status = "paused"
            db.commit()

    if alerts:
        emit_notification(
            db,
            event_type="budget_alert",
            title="Budget / Resource Threshold Alert",
            message="; ".join(alerts),
            severity="warning" if (daily_spend < cfg.daily_budget_usd and monthly_spend < cfg.monthly_budget_usd) else "critical",
            metadata={"daily_spend": daily_spend, "monthly_spend": monthly_spend, "daily_tokens": daily_tokens},
        )

    hard_exceeded = (
        daily_spend >= cfg.daily_budget_usd
        or monthly_spend >= cfg.monthly_budget_usd
        or daily_tokens >= cfg.token_limit_daily
    )
    if hard_exceeded and cfg.auto_pause_on_threshold:
        pause_all_agents(db, actor="budget_guard")
        record_audit_log(db, "budget_guard", "budget:auto_pause", "budget_config", "1", {"alerts": alerts})
        auto_paused = True

    return {
        "daily_spend_usd": round(float(daily_spend), 4),
        "monthly_spend_usd": round(float(monthly_spend), 4),
        "daily_tokens": int(daily_tokens),
        "alerts": alerts,
        "auto_paused": auto_paused,
    }


def get_usage_dashboard(db: Session) -> dict[str, Any]:
    cfg = get_or_create_budget_config(db)
    status = check_budget_thresholds(db)

    by_category = (
        db.query(UsageMetric.category, func.sum(UsageMetric.cost_usd), func.sum(UsageMetric.tokens_in + UsageMetric.tokens_out))
        .group_by(UsageMetric.category)
        .all()
    )
    by_model = (
        db.query(UsageMetric.agent_name, UsageMetric.model_name, func.sum(UsageMetric.cost_usd), func.sum(UsageMetric.tokens_in + UsageMetric.tokens_out))
        .filter(UsageMetric.model_name.isnot(None))
        .group_by(UsageMetric.agent_name, UsageMetric.model_name)
        .all()
    )

    return {
        "budget_config": {
            "daily_budget_usd": cfg.daily_budget_usd,
            "monthly_budget_usd": cfg.monthly_budget_usd,
            "token_limit_daily": cfg.token_limit_daily,
            "alert_threshold_pct": cfg.alert_threshold_pct,
            "auto_pause_on_threshold": cfg.auto_pause_on_threshold,
        },
        "current_status": status,
        "breakdown_by_category": [
            {"category": c, "cost_usd": round(float(cost or 0.0), 4), "tokens": int(tok or 0)}
            for c, cost, tok in by_category
        ],
        "model_usage_by_agent": [
            {"agent_name": a, "model_name": m, "cost_usd": round(float(cost or 0.0), 4), "tokens": int(tok or 0)}
            for a, m, cost, tok in by_model
        ],
    }
