"""IBM Maximo export.

Produces two flat files in the Maximo Integration Framework (MIF) delimited
format, ready for an External System's data import (Integration > External
Systems > Data Import):

* ``maximo_assets.csv``  - object structure MXASSET  (asset master records)
* ``maximo_meters.csv``  - object structure MXMETERDATA (condition readings)

Flat-file layout: line 1 is the header ``<object structure>,<external system>,
<action>,<language>``; line 2 lists the attribute names; the remaining lines are
data. Meter readings turn endpoint telemetry into condition-monitoring data, so
Maximo can raise work orders when e.g. battery health crosses a threshold.

Attribute and meter names here are defaults. Match them to your Maximo
configuration with the CLI options (site, external system, meter names).
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .analyzer import DeviceReport, display_name


@dataclass
class MaximoConfig:
    site_id: str = "BEDFORD"
    org_id: str = "EAGLENA"
    external_system: str = "EXTSYS1"
    asset_prefix: str = "IT-"
    asset_type: str = "IT"
    meter_battery: str = "BATTHEALTH"
    meter_disk_wear: str = "DISKWEAR"
    meter_score: str = "HEALTHSCORE"


# Devices flagged for refresh are still in service, so status stays OPERATING;
# urgency is carried by PRIORITY (1 = act now) and the long description.
STATUS_BY_DECISION = {"Keep": "OPERATING", "Repair": "OPERATING", "Remediate": "OPERATING", "Refresh": "OPERATING"}


def asset_num(r: DeviceReport, cfg: MaximoConfig) -> str:
    """Stable asset number: prefix + serial (Maximo ASSETNUM max length is 12 by default)."""
    base = re.sub(r"[^A-Z0-9]", "", (r.serial or r.hostname).upper())
    return (cfg.asset_prefix + base)[:12]


def _clip(s: str, n: int) -> str:
    s = (s or "").replace("\n", " ").strip()
    return s[:n]


def write_assets(reports: list[DeviceReport], path: Path, cfg: MaximoConfig) -> Path:
    cols = ["ASSETNUM", "SITEID", "ORGID", "DESCRIPTION", "SERIALNUM", "MANUFACTURER",
            "ASSETTYPE", "STATUS", "PRIORITY", "INSTALLDATE", "VENDOR", "DESCRIPTION_LONGDESCRIPTION"]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["MXASSETInterface", cfg.external_system, "AddChange", "EN"])
        w.writerow(cols)
        for r in reports:
            install = (r.raw.get("purchase_date") or r.raw.get("bios_release_date") or "")[:10]
            long_desc = (f"Host {r.hostname}. Health {r.score}/100 ({r.tier}). Decision: {r.decision} - "
                         f"{r.decision_reason}. OS: {r.os_label}.")
            priority = {"Critical": 1, "At Risk": 2, "Watch": 3}.get(r.tier, 4)
            w.writerow([
                asset_num(r, cfg), cfg.site_id, cfg.org_id,
                _clip(f"{display_name(r.manufacturer, r.model)} ({r.hostname})", 100),
                _clip(r.serial, 64), _clip(r.manufacturer.upper(), 30), cfg.asset_type,
                STATUS_BY_DECISION.get(r.decision, "OPERATING"), priority, install, "",
                long_desc,
            ])
    return path


def write_meters(reports: list[DeviceReport], path: Path, cfg: MaximoConfig, reading_date: date) -> Path:
    cols = ["ASSETNUM", "SITEID", "METERNAME", "NEWREADING", "NEWREADINGDATE", "INSPECTOR"]
    stamp = reading_date.strftime("%Y-%m-%dT00:00:00")
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["MXMETERDATAInterface", cfg.external_system, "AddChange", "EN"])
        w.writerow(cols)
        for r in reports:
            num = asset_num(r, cfg)
            w.writerow([num, cfg.site_id, cfg.meter_score, r.score, stamp, "ASSETPULSE"])
            if r.battery_pct is not None:
                w.writerow([num, cfg.site_id, cfg.meter_battery, r.battery_pct, stamp, "ASSETPULSE"])
            wear = [d.get("wear_pct") for d in r.raw.get("disks") or [] if d.get("wear_pct") is not None]
            if wear:
                w.writerow([num, cfg.site_id, cfg.meter_disk_wear, max(wear), stamp, "ASSETPULSE"])
    return path
