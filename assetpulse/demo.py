"""Generates a realistic synthetic fleet so the tool can be tried without real devices.

All hostnames and serial numbers are fictional.
"""
from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

MODELS = [
    # manufacturer, model, cpu, release year, chassis, battery design mWh
    ("Dell Inc.", "Latitude 5490", "Intel(R) Core(TM) i5-8350U CPU @ 1.70GHz", 2018, "Laptop", 68000),
    ("Dell Inc.", "Latitude 5420", "11th Gen Intel(R) Core(TM) i5-1145G7 @ 2.60GHz", 2021, "Laptop", 63000),
    ("Dell Inc.", "Latitude 7440", "13th Gen Intel(R) Core(TM) i7-1365U", 2023, "Laptop", 57000),
    ("HP", "HP EliteBook 840 G5", "Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz", 2018, "Laptop", 50000),
    ("HP", "HP EliteBook 840 G3", "Intel(R) Core(TM) i5-6300U CPU @ 2.40GHz", 2016, "Laptop", 46000),
    ("HP", "HP EliteBook 840 G9", "12th Gen Intel(R) Core(TM) i5-1245U", 2022, "Laptop", 51000),
    ("HP", "HP ProDesk 600 G3", "Intel(R) Core(TM) i5-7500 CPU @ 3.40GHz", 2017, "Desktop", None),
    ("LENOVO", "ThinkPad T480", "Intel(R) Core(TM) i5-8350U CPU @ 1.70GHz", 2018, "Laptop", 72000),
    ("LENOVO", "ThinkPad T14 Gen 3", "AMD Ryzen 5 PRO 6650U with Radeon Graphics", 2022, "Laptop", 52500),
    ("LENOVO", "ThinkCentre M720q", "Intel(R) Core(TM) i5-8500T CPU @ 2.10GHz", 2019, "Desktop", None),
    ("Microsoft Corporation", "Surface Laptop 5", "12th Gen Intel(R) Core(TM) i5-1235U", 2022, "Laptop", 47400),
    ("Dell Inc.", "Latitude 7450", "Intel(R) Core(TM) Ultra 5 135U", 2024, "Laptop", 54000),
    ("HP", "HP EliteBook 840 G11", "Intel(R) Core(TM) Ultra 5 125U", 2024, "Laptop", 56000),
    ("LENOVO", "ThinkPad T14 Gen 5", "Intel(R) Core(TM) Ultra 7 155U", 2024, "Laptop", 52500),
    ("Dell Inc.", "OptiPlex 7020 Micro", "14th Gen Intel(R) Core(TM) i5-14500T", 2024, "Desktop", None),
    ("LENOVO", "ThinkPad E14 Gen 6", "AMD Ryzen 5 7535HS with Radeon Graphics", 2025, "Laptop", 47000),
]


def _serial(rng: random.Random, mfr: str) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ0123456789"
    n = 7 if mfr.startswith("Dell") else 10 if mfr == "HP" else 8
    return "".join(rng.choice(alphabet) for _ in range(n))


def make_device(i: int, rng: random.Random, today: date) -> dict:
    # Typical fleet age mix: most devices 1-4 years old, a long tail of old ones.
    age_years = rng.triangular(0.3, 8.0, 2.2)
    ship = today - timedelta(days=int(age_years * 365.25))
    fits = [m for m in MODELS if m[3] <= ship.year and ship.year - m[3] <= 2]
    mfr, model, cpu, year, chassis, design = rng.choice(fits or [min(MODELS, key=lambda m: abs(m[3] - ship.year))])
    age = (today - ship).days / 365.25
    win11_hw = not any(g in cpu for g in ("i5-6", "i5-7"))
    on_win10 = (not win11_hw) or rng.random() < 0.08
    build = rng.choice([19045]) if on_win10 else rng.choice([22631, 26100, 26100, 26100, 26200])
    ssd = not (age > 6 and rng.random() < 0.5)
    wear = None if not ssd else min(99, int(age * rng.uniform(3, 16)))
    health = "Healthy"
    if ssd and rng.random() < 0.04:
        health = "Warning"
    battery = {"present": False}
    if design:
        fade = age * rng.uniform(4, 11)
        battery = {"present": True, "design_mwh": design,
                   "full_charge_mwh": int(design * max(0.28, 1 - fade / 100)),
                   "cycle_count": int(age * rng.uniform(90, 260))}
    patch_days = rng.choice([8, 12, 20, 25, 33, 40, 52, 70, 130]) if not on_win10 else rng.randint(100, 400)
    boot_days = rng.choice([0, 1, 2, 3, 5, 9, 14, 41])
    size = rng.choice([256, 256, 512, 512, 1024]) if ssd else 500
    host = f"{'LT' if chassis == 'Laptop' else 'WS'}-{rng.choice(['OTT', 'TOR', 'MTL'])}-{1000 + i}"
    return {
        "schema": "assetpulse/1",
        "collected_at": f"{today.isoformat()}T14:00:00Z",
        "hostname": host,
        "manufacturer": mfr,
        "model": model,
        "chassis": chassis,
        "serial": _serial(rng, mfr),
        "bios_version": f"1.{rng.randint(4, 30)}.0",
        "bios_release_date": f"{ship.isoformat()}T00:00:00Z",
        "os": {"caption": "Microsoft Windows 10 Pro" if build < 22000 else "Microsoft Windows 11 Pro",
               "version": f"10.0.{build}", "build": build,
               "install_date": f"{(ship + timedelta(days=20)).isoformat()}T00:00:00Z",
               "last_boot": f"{(today - timedelta(days=boot_days)).isoformat()}T08:00:00Z"},
        "cpu": {"name": cpu, "cores": 4, "threads": 8},
        "memory_gb": rng.choice([8, 16, 16, 16, 32]) if age < 5 else rng.choice([4, 8, 8, 16]),
        "disks": [{"model": ("Samsung PM981 NVMe" if ssd else "ST500LM034-2GH17A"), "serial": _serial(rng, "x"),
                   "media_type": "SSD" if ssd else "HDD", "bus_type": "NVMe" if ssd else "SATA",
                   "size_gb": float(size), "health_status": health, "wear_pct": wear,
                   "temperature_c": rng.randint(31, 52), "power_on_hours": int(age * rng.uniform(1500, 2800)),
                   "read_errors": 0 if rng.random() > 0.03 else rng.randint(1, 12), "write_errors": 0}],
        "volumes": [{"drive": "C:", "size_gb": float(size - 1),
                     "free_gb": round((size - 1) * rng.choice([0.04, 0.12, 0.25, 0.4, 0.55]), 1),
                     "bitlocker": "Off" if rng.random() < 0.12 else "On", "is_system": True}],
        "battery": battery,
        "security": {"tpm_present": True, "tpm_version": "2.0" if year >= 2017 else "1.2",
                     "secure_boot": rng.random() > 0.07, "defender_enabled": rng.random() > 0.04,
                     "defender_signature_age_days": rng.choice([0, 0, 1, 1, 2, 9]), "firewall_all_profiles": rng.random() > 0.06},
        "patching": {"last_hotfix_date": (today - timedelta(days=patch_days)).isoformat(),
                     "pending_reboot": rng.random() < 0.2},
        "software": [],
        "collection_errors": [],
    }


def generate(out: Path, count: int = 40, seed: int = 7, today: date | None = None) -> list[Path]:
    today = today or date.today()
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for i in range(count):
        d = make_device(i, rng, today)
        p = out / f"{d['hostname']}.json"
        p.write_text(json.dumps(d, indent=2), encoding="utf-8")
        paths.append(p)
    return paths
