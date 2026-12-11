"""Turns findings into a health score, a repair-vs-refresh decision and a budget forecast."""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from .rules import (CRITICAL, Context, Finding, Policy, battery_health_pct, device_age_years,
                    evaluate, parse_date, win11_blockers)

TIERS = [(85, "Healthy"), (65, "Watch"), (40, "At Risk"), (0, "Critical")]


@dataclass
class DeviceReport:
    hostname: str
    manufacturer: str
    model: str
    serial: str
    chassis: str
    age_years: Optional[float]
    battery_pct: Optional[float]
    os_label: str
    win11_capable: Optional[bool]
    win11_blockers: list
    score: int
    tier: str
    decision: str            # Keep | Repair | Refresh
    decision_reason: str
    repair_cost: float
    refresh_quarter: Optional[str]
    findings: list = field(default_factory=list)
    raw: dict = field(default_factory=dict, repr=False)


def display_name(manufacturer: str, model: str) -> str:
    """'HP' + 'HP EliteBook 840 G5' -> 'HP EliteBook 840 G5'; 'Dell Inc.' + 'Latitude 5490' -> 'Dell Latitude 5490'."""
    brand = (manufacturer or "").replace(" Inc.", "").replace(" Corporation", "").strip()
    brand = {"LENOVO": "Lenovo", "MICROSOFT": "Microsoft"}.get(brand.upper(), brand)
    model = (model or "").strip()
    if not brand or model.lower().startswith(brand.lower()):
        return model
    return f"{brand} {model}"


def tier_for(score: int) -> str:
    return next(name for floor, name in TIERS if score >= floor)


def quarter_label(d: date) -> str:
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def os_label(device: dict) -> str:
    os_ = device.get("os") or {}
    build = os_.get("build")
    if build is None:
        return os_.get("caption") or "Unknown"
    family = "Windows 11" if build >= 22000 else "Windows 10"
    return f"{family} ({build})"


def decide(findings: list[Finding], age: Optional[float], policy: Policy, today: date):
    repair_cost = round(sum(f.cost for f in findings), 2)
    forced = [f for f in findings if f.blocks_refresh_decision]
    if forced:
        return "Refresh", forced[0].title, repair_cost
    if repair_cost > policy.repair_ratio * policy.replacement_cost:
        return ("Refresh", f"Repairs (${repair_cost:,.0f}) exceed {policy.repair_ratio:.0%} of a new device", repair_cost)
    if repair_cost > 0:
        parts = sorted({f.action for f in findings if f.cost})
        return "Repair", "; ".join(parts), repair_cost
    if any(f.severity == CRITICAL for f in findings):
        return "Remediate", "Configuration fixes needed (no parts)", 0.0
    return "Keep", "No action needed", 0.0


def refresh_quarter(decision: str, device: dict, age: Optional[float], policy: Policy, today: date) -> Optional[str]:
    if decision == "Refresh":
        return quarter_label(today)
    if age is None:
        return None
    remaining_days = (policy.refresh_age_years - age) * 365.25
    if remaining_days <= 365 * 2:       # forecast horizon: 2 years
        return quarter_label(today + timedelta(days=max(0, remaining_days)))
    return None


def analyze_device(device: dict, ctx: Context) -> DeviceReport:
    findings = evaluate(device, ctx)
    score = max(0, 100 - sum(f.points for f in findings))
    age = device_age_years(device, ctx.today)
    decision, reason, cost = decide(findings, age, ctx.policy, ctx.today)
    blockers = win11_blockers(device)
    sec = device.get("security") or {}
    capable = None if (sec.get("tpm_present") is None and not blockers) else not blockers
    return DeviceReport(
        hostname=device.get("hostname") or "unknown",
        manufacturer=device.get("manufacturer") or "",
        model=device.get("model") or "",
        serial=device.get("serial") or "",
        chassis=device.get("chassis") or "Unknown",
        age_years=age,
        battery_pct=battery_health_pct(device),
        os_label=os_label(device),
        win11_capable=capable,
        win11_blockers=blockers,
        score=score,
        tier=tier_for(score),
        decision=decision,
        decision_reason=reason,
        repair_cost=cost,
        refresh_quarter=refresh_quarter(decision, device, age, ctx.policy, ctx.today),
        findings=[asdict(f) for f in findings],
        raw=device,
    )


@dataclass
class FleetSummary:
    generated: str
    device_count: int
    average_score: float
    tiers: dict
    decisions: dict
    win10_devices: int
    win11_blocked: int
    unencrypted: int
    repair_budget: float
    refresh_budget_by_quarter: dict
    top_issues: list


def summarize(reports: list[DeviceReport], policy: Policy, today: date) -> FleetSummary:
    tiers = {name: 0 for _, name in TIERS}
    decisions = defaultdict(int)
    by_quarter = defaultdict(float)
    issues = defaultdict(int)
    for r in reports:
        tiers[r.tier] += 1
        decisions[r.decision] += 1
        if r.refresh_quarter:
            by_quarter[r.refresh_quarter] += policy.replacement_cost
        for f in r.findings:
            issues[f["rule"]] += 1
    rule_titles = {
        "hardware_age": "Past or near refresh age", "battery_wear": "Worn batteries",
        "disk_health": "Failing or worn drives", "hdd_os": "Spinning hard drives",
        "disk_space": "Low disk space", "memory": "Under-spec RAM", "os_support": "Unsupported / outdated OS",
        "patch_age": "Behind on patches", "bitlocker": "Unencrypted system drive", "defender": "Antivirus issues",
        "firewall": "Firewall gaps", "secure_boot": "Secure Boot off", "uptime": "Needs restart",
    }
    top = sorted(issues.items(), key=lambda kv: -kv[1])[:8]
    return FleetSummary(
        generated=today.isoformat(),
        device_count=len(reports),
        average_score=round(sum(r.score for r in reports) / len(reports), 1) if reports else 0,
        tiers=tiers,
        decisions=dict(decisions),
        win10_devices=sum(1 for r in reports if r.os_label.startswith("Windows 10")),
        win11_blocked=sum(1 for r in reports if r.win11_blockers),
        unencrypted=sum(1 for r in reports if any(f["rule"] == "bitlocker" for f in r.findings)),
        repair_budget=round(sum(r.repair_cost for r in reports if r.decision == "Repair"), 2),
        refresh_budget_by_quarter=dict(sorted(by_quarter.items())),
        top_issues=[{"rule": k, "label": rule_titles.get(k, k), "devices": v} for k, v in top],
    )


def load_devices(path: Path) -> list[dict]:
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    devices = []
    for f in files:
        text = f.read_text(encoding="utf-8-sig")   # PowerShell 5 writes a BOM
        data = json.loads(text)
        devices.extend(data if isinstance(data, list) else [data])
    return devices


def analyze(devices: list[dict], policy: Optional[Policy] = None, today: Optional[date] = None):
    policy = policy or Policy()
    today = today or date.today()
    ctx = Context(today=today, policy=policy)
    reports = sorted((analyze_device(d, ctx) for d in devices), key=lambda r: (r.score, r.hostname))
    return reports, summarize(reports, policy, today)
