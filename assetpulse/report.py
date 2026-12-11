"""Self-contained HTML fleet report (no external assets, opens offline, safe to email)."""
from __future__ import annotations

import html
import json
from dataclasses import asdict

from .analyzer import DeviceReport, FleetSummary, display_name
from .rules import Policy

TIER_COLOR = {"Healthy": "#1f9d6b", "Watch": "#c9a227", "At Risk": "#e07b2a", "Critical": "#d64545"}
DECISION_COLOR = {"Keep": "#1f9d6b", "Remediate": "#5b7cfa", "Repair": "#e07b2a", "Refresh": "#d64545"}
SEV_COLOR = {"critical": "#d64545", "warning": "#e07b2a", "info": "#6b7280"}

e = html.escape


def _money(v: float) -> str:
    return f"${v:,.0f}"


def _tier_bar(summary: FleetSummary) -> str:
    total = max(1, summary.device_count)
    segs = []
    for name, n in summary.tiers.items():
        if n:
            segs.append(f'<div class="seg" style="flex:{n};background:{TIER_COLOR[name]}" title="{name}: {n}">'
                        f'<span>{name} · {n}</span></div>')
    return f'<div class="stack">{"".join(segs)}</div>'


def _budget_chart(summary: FleetSummary) -> str:
    data = summary.refresh_budget_by_quarter
    if not data:
        return '<p class="muted">No refreshes due in the next 2 years.</p>'
    w, h, pad = 640, 220, 36
    maxv = max(data.values())
    bw = (w - pad * 2) / len(data)
    bars = []
    for i, (q, v) in enumerate(data.items()):
        bh = (h - pad * 2) * v / maxv
        x = pad + i * bw + bw * 0.15
        y = h - pad - bh
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw * 0.7:.1f}" height="{bh:.1f}" rx="4" fill="#5b7cfa">'
            f'<title>{q}: {_money(v)}</title></rect>'
            f'<text x="{x + bw * 0.35:.1f}" y="{y - 6:.1f}" text-anchor="middle" class="lbl">{_money(v / 1000)}k</text>'
            f'<text x="{x + bw * 0.35:.1f}" y="{h - pad + 16:.1f}" text-anchor="middle" class="axis">{q}</text>')
    return (f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="Refresh budget by quarter">'
            f'<line x1="{pad}" y1="{h - pad}" x2="{w - pad}" y2="{h - pad}" class="base"/>{"".join(bars)}</svg>')


def _issues(summary: FleetSummary) -> str:
    if not summary.top_issues:
        return '<p class="muted">No issues found.</p>'
    mx = max(i["devices"] for i in summary.top_issues)
    rows = "".join(
        f'<div class="issue"><span>{e(i["label"])}</span><div class="track"><div class="fill" '
        f'style="width:{100 * i["devices"] / mx:.0f}%"></div></div><b>{i["devices"]}</b></div>'
        for i in summary.top_issues)
    return rows


def _device_rows(reports: list[DeviceReport]) -> str:
    out = []
    for r in reports:
        batt = f"{r.battery_pct:g}%" if r.battery_pct is not None else "—"
        age = f"{r.age_years:g} y" if r.age_years is not None else "—"
        w11 = "✓" if r.win11_capable else ("✗" if r.win11_capable is False else "?")
        fnd = "".join(
            f'<li><span class="sev" style="background:{SEV_COLOR[f["severity"]]}">{f["severity"]}</span>'
            f'<b>{e(f["title"])}</b> — {e(f["detail"])} <i>→ {e(f["action"])}'
            f'{" (" + _money(f["cost"]) + ")" if f["cost"] else ""}</i> <span class="pts">−{f["points"]}</span></li>'
            for f in r.findings) or "<li>No findings.</li>"
        search = " ".join([r.hostname, r.model, r.manufacturer, r.serial, r.tier, r.decision]).lower()
        out.append(f"""
<tr class="dev" data-tier="{e(r.tier)}" data-search="{e(search)}" onclick="this.nextElementSibling.classList.toggle('open')">
  <td><b>{e(r.hostname)}</b><div class="muted">{e(display_name(r.manufacturer, r.model))}</div></td>
  <td class="num"><span class="score" style="--c:{TIER_COLOR[r.tier]}">{r.score}</span></td>
  <td><span class="pill" style="background:{TIER_COLOR[r.tier]}">{e(r.tier)}</span></td>
  <td><span class="pill" style="background:{DECISION_COLOR.get(r.decision, '#6b7280')}">{e(r.decision)}</span></td>
  <td class="num">{age}</td><td class="num">{batt}</td><td>{e(r.os_label)}</td>
  <td class="num" title="{e(', '.join(r.win11_blockers))}">{w11}</td>
  <td class="num">{_money(r.repair_cost) if r.repair_cost else '—'}</td>
</tr>
<tr class="detail"><td colspan="9">
  <div class="why"><b>Why:</b> {e(r.decision_reason)} · Serial {e(r.serial or '—')} · {e(r.chassis)}
  {(' · Refresh target ' + e(r.refresh_quarter)) if r.refresh_quarter else ''}</div>
  <ul>{fnd}</ul></td></tr>""")
    return "".join(out)


CSS = """
:root{--bg:#f6f7fb;--card:#fff;--ink:#141824;--muted:#6b7280;--line:#e6e8ef}
@media (prefers-color-scheme:dark){:root{--bg:#0f1218;--card:#171b24;--ink:#e8eaf0;--muted:#9aa3b2;--line:#262c38}}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{padding:28px 32px 8px}h1{margin:0;font-size:22px;letter-spacing:-.01em}h1 span{color:#5b7cfa}
.sub{color:var(--muted);margin-top:4px}main{padding:8px 32px 40px;max-width:1280px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin:16px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px}
.kpi .v{font-size:26px;font-weight:700;letter-spacing:-.02em}.kpi .k{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.two{display:grid;grid-template-columns:1.3fr 1fr;gap:12px}@media(max-width:900px){.two{grid-template-columns:1fr}}
h2{font-size:15px;margin:0 0 12px}.muted{color:var(--muted);font-size:12px}
.stack{display:flex;height:34px;border-radius:8px;overflow:hidden;margin:6px 0 4px}.seg{display:flex;align-items:center;justify-content:center;color:#fff;font-size:12px;font-weight:600;min-width:0}.seg span{white-space:nowrap;overflow:hidden;padding:0 6px}
.chart{width:100%;height:auto}.chart .lbl{font-size:11px;fill:var(--ink);font-weight:600}.chart .axis{font-size:11px;fill:var(--muted)}.chart .base{stroke:var(--line)}
.issue{display:grid;grid-template-columns:200px 1fr 28px;align-items:center;gap:10px;margin:7px 0}.track{background:var(--line);border-radius:4px;height:8px}.fill{background:#5b7cfa;height:8px;border-radius:4px}
.tools{display:flex;gap:8px;margin:4px 0 10px;flex-wrap:wrap}input,select{font:inherit;padding:7px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}input{flex:1;min-width:200px}
table{width:100%;border-collapse:collapse}th{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);padding:8px;border-bottom:1px solid var(--line)}
td{padding:9px 8px;border-bottom:1px solid var(--line);vertical-align:middle}.num{text-align:right}tr.dev{cursor:pointer}tr.dev:hover{background:rgba(91,124,250,.06)}
.pill{color:#fff;border-radius:999px;padding:2px 9px;font-size:12px;font-weight:600;white-space:nowrap}
.score{display:inline-block;min-width:38px;text-align:center;font-weight:700;border:2px solid var(--c);color:var(--c);border-radius:8px;padding:1px 6px}
tr.detail{display:none}tr.detail.open{display:table-row}tr.detail td{background:rgba(127,127,127,.05)}
.detail ul{margin:8px 0 4px;padding-left:18px}.detail li{margin:5px 0}.sev{color:#fff;font-size:10px;text-transform:uppercase;border-radius:4px;padding:1px 5px;margin-right:6px}
.pts{color:var(--muted);font-size:12px}.why{font-size:13px}footer{color:var(--muted);font-size:12px;padding:0 32px 30px}
"""

JS = """
const q=document.getElementById('q'),t=document.getElementById('tier');
function f(){const s=q.value.toLowerCase(),tv=t.value;document.querySelectorAll('tr.dev').forEach(r=>{
const ok=(!s||r.dataset.search.includes(s))&&(!tv||r.dataset.tier===tv);r.style.display=ok?'':'none';
if(!ok)r.nextElementSibling.classList.remove('open')})}q.oninput=f;t.onchange=f;
"""


def render(reports: list[DeviceReport], summary: FleetSummary, policy: Policy, title: str = "Fleet Lifecycle Report") -> str:
    refresh_total = sum(summary.refresh_budget_by_quarter.values())
    refresh_now = summary.decisions.get("Refresh", 0)
    kpis = [
        ("Devices", str(summary.device_count)),
        ("Avg health", f"{summary.average_score:g}/100"),
        ("Refresh now", str(refresh_now)),
        ("Win 10 / blocked", f"{summary.win10_devices} / {summary.win11_blocked}"),
        ("Unencrypted", str(summary.unencrypted)),
        ("Repair spend", _money(summary.repair_budget)),
        ("2-yr refresh", _money(refresh_total)),
    ]
    kpi_html = "".join(f'<div class="card kpi"><div class="k">{k}</div><div class="v">{v}</div></div>' for k, v in kpis)
    tier_opts = "".join(f'<option>{t}</option>' for t in summary.tiers)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)}</title><style>{CSS}</style></head>
<body><header><h1>Asset<span>Pulse</span> · {e(title)}</h1>
<div class="sub">Generated {summary.generated} · {summary.device_count} devices · refresh policy {policy.refresh_age_years:g} years · replacement cost {_money(policy.replacement_cost)}</div></header>
<main>
<div class="grid">{kpi_html}</div>
<div class="card"><h2>Fleet health</h2>{_tier_bar(summary)}<div class="muted">Score starts at 100; each finding deducts points. Healthy ≥85 · Watch ≥65 · At Risk ≥40.</div></div>
<div class="two" style="margin-top:12px">
 <div class="card"><h2>Refresh budget by quarter</h2>{_budget_chart(summary)}<div class="muted">Devices due for refresh now, plus devices reaching the age limit within 2 years.</div></div>
 <div class="card"><h2>Most common issues</h2>{_issues(summary)}</div>
</div>
<div class="card" style="margin-top:12px"><h2>Devices <span class="muted">(click a row for evidence)</span></h2>
<div class="tools"><input id="q" placeholder="Search host, model, serial…"><select id="tier"><option value="">All tiers</option>{tier_opts}</select></div>
<table><thead><tr><th>Device</th><th class="num">Score</th><th>Tier</th><th>Decision</th><th class="num">Age</th><th class="num">Battery</th><th>OS</th><th class="num">Win 11</th><th class="num">Repair</th></tr></thead>
<tbody>{_device_rows(reports)}</tbody></table></div>
</main><footer>AssetPulse · agentless endpoint lifecycle analysis · data never leaves your network</footer>
<script>{JS}</script></body></html>"""


def to_json(reports: list[DeviceReport], summary: FleetSummary) -> str:
    def strip(r):
        d = asdict(r)
        d.pop("raw", None)
        return d
    return json.dumps({"summary": asdict(summary), "devices": [strip(r) for r in reports]}, indent=2)
