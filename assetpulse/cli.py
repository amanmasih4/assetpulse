"""Command-line entry point: ``python -m assetpulse <command>``."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import fields
from datetime import date
from pathlib import Path

from . import __version__
from .analyzer import analyze, load_devices
from .demo import generate
from .maximo import MaximoConfig, write_assets, write_meters
from .report import render, to_json
from .rules import Policy


def _policy(args) -> Policy:
    p = Policy()
    if args.policy:
        data = json.loads(Path(args.policy).read_text(encoding="utf-8"))
        valid = {f.name for f in fields(Policy)}
        for k, v in data.items():
            if k not in valid:
                raise SystemExit(f"Unknown policy key: {k}")
            setattr(p, k, v)
    if args.replacement_cost is not None:
        p.replacement_cost = args.replacement_cost
    if args.refresh_years is not None:
        p.refresh_age_years = args.refresh_years
    return p


def cmd_analyze(args) -> int:
    src = Path(args.input)
    devices = load_devices(src)
    if not devices:
        print(f"No device JSON found in {src}", file=sys.stderr)
        return 1
    policy = _policy(args)
    today = date.fromisoformat(args.as_of) if args.as_of else date.today()
    reports, summary = analyze(devices, policy, today)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.html").write_text(render(reports, summary, policy, args.title), encoding="utf-8")
    (out / "results.json").write_text(to_json(reports, summary), encoding="utf-8")
    with (out / "devices.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["hostname", "manufacturer", "model", "serial", "score", "tier", "decision", "reason",
                    "age_years", "battery_pct", "os", "win11_blockers", "repair_cost", "refresh_quarter"])
        for r in reports:
            w.writerow([r.hostname, r.manufacturer, r.model, r.serial, r.score, r.tier, r.decision, r.decision_reason,
                        r.age_years, r.battery_pct, r.os_label, "; ".join(r.win11_blockers), r.repair_cost,
                        r.refresh_quarter or ""])
    if args.maximo:
        cfg = MaximoConfig(site_id=args.site, org_id=args.org, external_system=args.extsys)
        write_assets(reports, out / "maximo_assets.csv", cfg)
        write_meters(reports, out / "maximo_meters.csv", cfg, today)

    print(f"Analyzed {summary.device_count} devices - average health {summary.average_score}/100")
    for name, n in summary.tiers.items():
        print(f"  {name:<9} {n}")
    print(f"Decisions: {summary.decisions}")
    print(f"Report: {out / 'report.html'}")
    if args.fail_under is not None and summary.average_score < args.fail_under:
        return 2
    return 0


def cmd_demo(args) -> int:
    paths = generate(Path(args.out), args.count, args.seed)
    print(f"Wrote {len(paths)} synthetic devices to {args.out}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="assetpulse", description="Endpoint lifecycle analysis for Windows fleets.")
    ap.add_argument("--version", action="version", version=f"assetpulse {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("analyze", help="Analyze collector JSON and build the report")
    a.add_argument("input", help="Folder of <host>.json files (or one file)")
    a.add_argument("-o", "--out", default="report")
    a.add_argument("--title", default="Fleet Lifecycle Report")
    a.add_argument("--policy", help="JSON file overriding thresholds and prices")
    a.add_argument("--replacement-cost", type=float)
    a.add_argument("--refresh-years", type=float)
    a.add_argument("--as-of", help="Evaluate as of this date (YYYY-MM-DD)")
    a.add_argument("--maximo", action="store_true", help="Also write IBM Maximo MXASSET / MXMETERDATA flat files")
    a.add_argument("--site", default="BEDFORD")
    a.add_argument("--org", default="EAGLENA")
    a.add_argument("--extsys", default="EXTSYS1")
    a.add_argument("--fail-under", type=float, help="Exit code 2 if fleet average is below this (for scheduled checks)")
    a.set_defaults(func=cmd_analyze)

    d = sub.add_parser("demo", help="Generate a synthetic fleet to try the tool")
    d.add_argument("-o", "--out", default="samples/demo-fleet")
    d.add_argument("-n", "--count", type=int, default=40)
    d.add_argument("--seed", type=int, default=7)
    d.set_defaults(func=cmd_demo)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
