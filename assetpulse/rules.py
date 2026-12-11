"""Lifecycle rules: turn raw endpoint telemetry into explainable findings.

Every rule is a small pure function that reads a device record (the JSON the
collector writes) and returns zero or more ``Finding`` objects. Each finding
carries a point deduction, a plain-English reason, a recommended action and an
estimated repair cost, so every score in the report can be traced back to
evidence.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable, Iterable, Optional

CRITICAL = "critical"
WARNING = "warning"
INFO = "info"


@dataclass
class Policy:
    """Tunable thresholds and prices. Override from the CLI or a JSON file."""

    replacement_cost: float = 1100.0      # average cost of a new standard laptop
    refresh_age_years: float = 5.0        # hardware age that triggers refresh
    plan_age_years: float = 4.0           # start planning the refresh
    battery_replace_pct: float = 60.0     # full-charge / design capacity
    battery_watch_pct: float = 80.0
    disk_wear_replace_pct: float = 80.0
    disk_wear_watch_pct: float = 50.0
    min_free_pct: float = 10.0
    patch_warn_days: int = 45
    patch_critical_days: int = 90
    uptime_warn_days: int = 30
    min_memory_gb: int = 8
    battery_cost: float = 120.0
    ssd_cost: float = 110.0
    ram_cost: float = 60.0
    repair_ratio: float = 0.5             # repair > 50% of replacement -> refresh


@dataclass
class Finding:
    rule: str
    severity: str
    category: str
    title: str
    detail: str
    action: str
    points: int
    cost: float = 0.0
    blocks_refresh_decision: bool = False   # forces Refresh regardless of cost


@dataclass
class Context:
    today: date
    policy: Policy


Rule = Callable[[dict, Context], Iterable[Finding]]
RULES: list[Rule] = []


def rule(fn: Rule) -> Rule:
    RULES.append(fn)
    return fn


# ----------------------------------------------------------------- helpers
def parse_date(value) -> Optional[date]:
    if not value:
        return None
    s = str(value).strip()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in ("%m/%d/%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def device_age_years(device: dict, today: date) -> Optional[float]:
    """Best available proxy for manufacture date: the BIOS release date.

    Vendors ship each model with a BIOS built a few weeks before manufacture.
    If the BIOS was updated, the date moves forward, so this proxy errs on the
    side of a *younger* device - it never over-reports age.
    """
    d = parse_date(device.get("purchase_date")) or parse_date(device.get("bios_release_date"))
    if not d:
        return None
    return round((today - d).days / 365.25, 1)


def battery_health_pct(device: dict) -> Optional[float]:
    b = device.get("battery") or {}
    if not b.get("present"):
        return None
    design, full = b.get("design_mwh"), b.get("full_charge_mwh")
    if not design or full is None:
        return None
    return round(min(100.0, 100.0 * full / design), 1)


_INTEL = re.compile(r"i[3579]-(\d{4,5})", re.I)
_INTEL_ULTRA = re.compile(r"ultra\s+[3579]\s+\d{3}", re.I)
_INTEL_GEN_TEXT = re.compile(r"(\d{1,2})(?:st|nd|rd|th) gen intel", re.I)
_RYZEN = re.compile(r"ryzen\s+\d\s+(?:pro\s+)?(\d{4})", re.I)


def cpu_supports_win11(cpu_name: Optional[str]) -> Optional[bool]:
    """Approximation of Microsoft's supported-CPU list.

    Intel 8th gen (8xxx) and newer, Core Ultra, and AMD Ryzen 2000 series and
    newer (excluding first-gen Zen 'xx00' parts below 2000). Returns None when
    the CPU family is not recognised so the report says "unknown" rather than
    guessing.
    """
    if not cpu_name:
        return None
    if _INTEL_ULTRA.search(cpu_name):
        return True
    m = _INTEL_GEN_TEXT.search(cpu_name)
    if m:
        return int(m.group(1)) >= 8
    m = _INTEL.search(cpu_name)
    if m:
        model = m.group(1)
        # 5 digits (i5-14500) or 4 digits starting with 1 (i5-1035G1, i5-1235U) = 10th gen+;
        # otherwise the first digit is the generation (i5-8350U = 8th gen).
        gen = int(model[:2]) if len(model) == 5 or model.startswith("1") else int(model[0])
        return gen >= 8
    m = _RYZEN.search(cpu_name)
    if m:
        return int(m.group(1)) >= 2000
    return None


def win11_blockers(device: dict) -> list[str]:
    sec = device.get("security") or {}
    blockers = []
    if sec.get("tpm_present") is False:
        blockers.append("no TPM")
    elif sec.get("tpm_version") and not str(sec["tpm_version"]).startswith("2"):
        blockers.append(f"TPM {sec['tpm_version']} (needs 2.0)")
    if sec.get("secure_boot") is False:
        blockers.append("Secure Boot off")
    if cpu_supports_win11((device.get("cpu") or {}).get("name")) is False:
        blockers.append("CPU not on supported list")
    if (device.get("memory_gb") or 0) and device["memory_gb"] < 4:
        blockers.append("less than 4 GB RAM")
    return blockers


def system_volume(device: dict) -> Optional[dict]:
    vols = device.get("volumes") or []
    for v in vols:
        if v.get("is_system"):
            return v
    return next((v for v in vols if str(v.get("drive", "")).upper().startswith("C")), None)


# ------------------------------------------------------------------- rules
@rule
def hardware_age(d: dict, ctx: Context):
    age = device_age_years(d, ctx.today)
    if age is None:
        return
    p = ctx.policy
    if age >= p.refresh_age_years:
        yield Finding("hardware_age", CRITICAL, "Lifecycle", f"Hardware is {age:g} years old",
                      f"Past the {p.refresh_age_years:g}-year refresh policy; failure rates and support costs climb after this point.",
                      "Schedule device refresh", 25, blocks_refresh_decision=True)
    elif age >= p.plan_age_years:
        yield Finding("hardware_age", WARNING, "Lifecycle", f"Hardware is {age:g} years old",
                      f"Reaches the {p.refresh_age_years:g}-year refresh point within the next year.",
                      "Add to next fiscal year's refresh budget", 10)


@rule
def battery_wear(d: dict, ctx: Context):
    pct = battery_health_pct(d)
    if pct is None:
        return
    p = ctx.policy
    cycles = (d.get("battery") or {}).get("cycle_count")
    extra = f" after {cycles} charge cycles" if cycles else ""
    if pct < p.battery_replace_pct:
        yield Finding("battery_wear", CRITICAL, "Hardware", f"Battery at {pct:g}% of design capacity",
                      f"Holds well under {p.battery_replace_pct:g}% of its original charge{extra}; users will see short runtimes and unexpected shutdowns.",
                      "Replace battery", 15, p.battery_cost)
    elif pct < p.battery_watch_pct:
        yield Finding("battery_wear", WARNING, "Hardware", f"Battery at {pct:g}% of design capacity",
                      f"Below {p.battery_watch_pct:g}%{extra}; plan a replacement within 6-12 months.",
                      "Monitor battery; replace at next service", 5)


@rule
def disk_health(d: dict, ctx: Context):
    p = ctx.policy
    for disk in d.get("disks") or []:
        if str(disk.get("bus_type", "")).upper() == "USB":
            continue   # external/removable drives are not part of the device's lifecycle
        name = disk.get("model") or "Disk"
        status = (disk.get("health_status") or "").lower()
        wear = disk.get("wear_pct")
        errors = (disk.get("read_errors") or 0) + (disk.get("write_errors") or 0)
        if status and status not in ("healthy", "0"):
            yield Finding("disk_health", CRITICAL, "Hardware", f"{name} reports '{disk['health_status']}'",
                          "The drive's own health status is no longer Healthy. Data loss risk is high.",
                          "Back up now and replace drive", 30, p.ssd_cost)
        elif wear is not None and wear >= p.disk_wear_replace_pct:
            yield Finding("disk_health", CRITICAL, "Hardware", f"{name} is {wear}% worn",
                          "SSD has used most of its rated write endurance.",
                          "Replace drive", 20, p.ssd_cost)
        elif errors > 0:
            yield Finding("disk_health", CRITICAL, "Hardware", f"{name} has {errors} uncorrected read/write errors",
                          "Uncorrectable errors are an early sign of drive failure.",
                          "Back up and replace drive", 20, p.ssd_cost)
        elif wear is not None and wear >= p.disk_wear_watch_pct:
            yield Finding("disk_health", WARNING, "Hardware", f"{name} is {wear}% worn",
                          "Past half of its rated write endurance.", "Monitor drive wear", 5)
        if disk.get("media_type") == "HDD":
            yield Finding("hdd_os", WARNING, "Performance", f"{name} is a spinning hard drive",
                          "Mechanical drives are the most common laptop failure part and make Windows 11 feel slow.",
                          "Upgrade to SSD", 8, p.ssd_cost)


@rule
def disk_space(d: dict, ctx: Context):
    v = system_volume(d)
    if not v or not v.get("size_gb"):
        return
    pct = 100.0 * (v.get("free_gb") or 0) / v["size_gb"]
    if pct < ctx.policy.min_free_pct:
        yield Finding("disk_space", WARNING, "Performance", f"System drive {pct:.0f}% free",
                      f"Only {v.get('free_gb')} GB free; feature updates need ~20 GB.",
                      "Clean up disk or enlarge drive", 5)


@rule
def memory(d: dict, ctx: Context):
    gb = d.get("memory_gb")
    if gb and gb < ctx.policy.min_memory_gb:
        yield Finding("memory", WARNING, "Performance", f"Only {gb} GB RAM",
                      f"Below the {ctx.policy.min_memory_gb} GB baseline for Windows 11 with Teams/Office.",
                      f"Upgrade RAM to {ctx.policy.min_memory_gb * 2} GB if slots allow", 8, ctx.policy.ram_cost)


@rule
def os_support(d: dict, ctx: Context):
    os_ = d.get("os") or {}
    build = os_.get("build")
    if build is None:
        return
    if build < 22000:
        blockers = win11_blockers(d)
        if blockers:
            yield Finding("os_support", CRITICAL, "Compliance", "Windows 10 on hardware that can't run Windows 11",
                          "Windows 10 is out of support (Oct 2025) and this device is blocked by: " + ", ".join(blockers) + ".",
                          "Refresh device", 30, blocks_refresh_decision=True)
        else:
            yield Finding("os_support", CRITICAL, "Compliance", "Still on Windows 10",
                          "Windows 10 no longer receives security updates. Hardware passes Windows 11 checks.",
                          "Upgrade in place to Windows 11", 20)
    elif build < 26100:
        yield Finding("os_support", INFO, "Compliance", "Windows 11 on an older release",
                      f"Build {build}; current releases are 24H2 (26100) and later.",
                      "Apply the latest feature update", 3)


@rule
def patch_age(d: dict, ctx: Context):
    last = parse_date((d.get("patching") or {}).get("last_hotfix_date"))
    if not last:
        return
    days = (ctx.today - last).days
    p = ctx.policy
    if days > p.patch_critical_days:
        yield Finding("patch_age", CRITICAL, "Security", f"No updates for {days} days",
                      "Missing several months of cumulative security fixes.", "Force Windows Update / check WSUS/Intune ring", 15)
    elif days > p.patch_warn_days:
        yield Finding("patch_age", WARNING, "Security", f"No updates for {days} days",
                      "At least one Patch Tuesday has been missed.", "Run Windows Update", 6)


@rule
def bitlocker(d: dict, ctx: Context):
    v = system_volume(d)
    if v and v.get("bitlocker") == "Off":
        yield Finding("bitlocker", CRITICAL, "Security", "System drive is not encrypted",
                      "A lost or stolen device would expose its data. Fails most compliance baselines.",
                      "Enable BitLocker and escrow the recovery key", 15)


@rule
def defender(d: dict, ctx: Context):
    s = d.get("security") or {}
    if s.get("defender_enabled") is False:
        yield Finding("defender", CRITICAL, "Security", "Antivirus real-time protection is off",
                      "Microsoft Defender is disabled and no protection status was reported.",
                      "Re-enable Defender or confirm third-party AV", 15)
    elif (s.get("defender_signature_age_days") or 0) > 7:
        yield Finding("defender", WARNING, "Security", f"AV signatures {s['defender_signature_age_days']} days old",
                      "Definitions should update daily.", "Update Defender signatures", 5)
    if s.get("firewall_all_profiles") is False:
        yield Finding("firewall", WARNING, "Security", "Firewall off on at least one profile",
                      "Domain, Private and Public profiles should all be enabled.", "Enable Windows Firewall", 6)


@rule
def secure_boot(d: dict, ctx: Context):
    s = d.get("security") or {}
    if s.get("secure_boot") is False and (d.get("os") or {}).get("build", 0) >= 22000:
        yield Finding("secure_boot", WARNING, "Security", "Secure Boot is disabled",
                      "Leaves the boot chain open to bootkits.", "Enable Secure Boot in firmware", 6)


@rule
def uptime(d: dict, ctx: Context):
    boot = parse_date((d.get("os") or {}).get("last_boot"))
    pending = (d.get("patching") or {}).get("pending_reboot")
    if boot and (ctx.today - boot).days > ctx.policy.uptime_warn_days:
        yield Finding("uptime", WARNING, "Stability", f"Not restarted in {(ctx.today - boot).days} days",
                      "Updates only finish installing after a restart.", "Restart the device", 3)
    elif pending:
        yield Finding("uptime", INFO, "Stability", "Restart pending",
                      "Windows is waiting for a restart to finish updates.", "Restart the device", 2)


def evaluate(device: dict, ctx: Context) -> list[Finding]:
    findings: list[Finding] = []
    for r in RULES:
        findings.extend(r(device, ctx) or [])
    order = {CRITICAL: 0, WARNING: 1, INFO: 2}
    return sorted(findings, key=lambda f: (order[f.severity], -f.points))
