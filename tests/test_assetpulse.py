import copy
import csv
from datetime import date

import pytest

from assetpulse.analyzer import analyze, analyze_device, display_name
from assetpulse.cli import main
from assetpulse.demo import generate
from assetpulse.maximo import MaximoConfig, asset_num, write_assets, write_meters
from assetpulse.rules import Context, Policy, battery_health_pct, cpu_supports_win11, evaluate

TODAY = date(2026, 12, 11)
CTX = Context(today=TODAY, policy=Policy())

HEALTHY = {
    "hostname": "LT-TEST-1", "manufacturer": "Dell Inc.", "model": "Latitude 7450", "serial": "ABC1234",
    "chassis": "Laptop", "bios_release_date": "2025-03-01T00:00:00Z",
    "os": {"build": 26100, "last_boot": "2026-12-10T08:00:00Z"},
    "cpu": {"name": "Intel(R) Core(TM) Ultra 5 135U"}, "memory_gb": 16,
    "disks": [{"model": "NVMe", "media_type": "SSD", "health_status": "Healthy", "wear_pct": 3,
               "read_errors": 0, "write_errors": 0}],
    "volumes": [{"drive": "C:", "size_gb": 476, "free_gb": 300, "bitlocker": "On", "is_system": True}],
    "battery": {"present": True, "design_mwh": 54000, "full_charge_mwh": 52000, "cycle_count": 120},
    "security": {"tpm_present": True, "tpm_version": "2.0", "secure_boot": True, "defender_enabled": True,
                 "defender_signature_age_days": 0, "firewall_all_profiles": True},
    "patching": {"last_hotfix_date": "2026-12-01", "pending_reboot": False},
}


def dev(**changes):
    d = copy.deepcopy(HEALTHY)
    for path, value in changes.items():
        target = d
        keys = path.split("__")
        for k in keys[:-1]:
            target = target[k]
        target[keys[-1]] = value
    return d


def rules_hit(d):
    return {f.rule for f in evaluate(d, CTX)}


def test_healthy_device_scores_100_and_keeps():
    r = analyze_device(HEALTHY, CTX)
    assert r.score == 100 and r.tier == "Healthy" and r.decision == "Keep"


@pytest.mark.parametrize("cpu,expected", [
    ("Intel(R) Core(TM) i5-8350U CPU @ 1.70GHz", True),
    ("Intel(R) Core(TM) i5-7500 CPU @ 3.40GHz", False),
    ("Intel(R) Core(TM) i5-6300U CPU @ 2.40GHz", False),
    ("12th Gen Intel(R) Core(TM) i5-1235U", True),
    ("Intel(R) Core(TM) i5-1035G1 CPU", True),
    ("14th Gen Intel(R) Core(TM) i5-14500T", True),
    ("Intel(R) Core(TM) Ultra 7 155U", True),
    ("AMD Ryzen 5 PRO 6650U with Radeon Graphics", True),
    ("AMD Ryzen 7 1700 Eight-Core Processor", False),
    ("Some Unknown CPU", None),
])
def test_win11_cpu_support(cpu, expected):
    assert cpu_supports_win11(cpu) is expected


def test_battery_health_and_thresholds():
    assert battery_health_pct(HEALTHY) == pytest.approx(96.3, abs=0.1)
    assert "battery_wear" in rules_hit(dev(battery__full_charge_mwh=27000))  # 50%
    f = [x for x in evaluate(dev(battery__full_charge_mwh=27000), CTX) if x.rule == "battery_wear"][0]
    assert f.severity == "critical" and f.cost == Policy().battery_cost
    assert "battery_wear" not in rules_hit(dev(battery={"present": False}))


def test_failing_disk_is_critical():
    d = dev(disks=[{"model": "SSD", "media_type": "SSD", "health_status": "Unhealthy", "wear_pct": 10}])
    assert [f.severity for f in evaluate(d, CTX) if f.rule == "disk_health"] == ["critical"]


def test_windows10_on_blocked_hardware_forces_refresh():
    d = dev(os__build=19045, cpu__name="Intel(R) Core(TM) i5-7500 CPU", security__tpm_version="1.2",
            bios_release_date="2024-01-01")
    r = analyze_device(d, CTX)
    assert r.decision == "Refresh"
    assert "CPU not on supported list" in r.win11_blockers


def test_windows10_on_capable_hardware_is_upgrade_not_refresh():
    r = analyze_device(dev(os__build=19045), CTX)
    assert r.decision == "Remediate"
    assert any("Upgrade in place" in f["action"] for f in r.findings)


def test_age_triggers_refresh():
    r = analyze_device(dev(bios_release_date="2020-06-01"), CTX)
    assert r.decision == "Refresh" and r.age_years >= 5


def test_repair_vs_refresh_economics():
    cheap = analyze_device(dev(battery__full_charge_mwh=20000), CTX)
    assert cheap.decision == "Repair" and cheap.repair_cost == 120
    pricey = analyze_device(dev(battery__full_charge_mwh=20000), Context(TODAY, Policy(replacement_cost=200)))
    assert pricey.decision == "Refresh"


def test_security_findings():
    hits = rules_hit(dev(volumes=[{"drive": "C:", "size_gb": 100, "free_gb": 50, "bitlocker": "Off", "is_system": True}],
                         security__defender_enabled=False, patching__last_hotfix_date="2026-06-01"))
    assert {"bitlocker", "defender", "patch_age"} <= hits


def test_missing_data_never_crashes():
    r = analyze_device({"hostname": "BARE"}, CTX)
    assert r.score == 100 and r.age_years is None


def test_display_name():
    assert display_name("HP", "HP EliteBook 840 G5") == "HP EliteBook 840 G5"
    assert display_name("Dell Inc.", "Latitude 5490") == "Dell Latitude 5490"
    assert display_name("LENOVO", "ThinkPad T480") == "Lenovo ThinkPad T480"


def test_maximo_flat_files(tmp_path):
    reports, _ = analyze([HEALTHY, dev(hostname="LT-TEST-2", serial="ZZ-99/8")], Policy(), TODAY)
    cfg = MaximoConfig(site_id="OTTAWA")
    a = list(csv.reader(write_assets(reports, tmp_path / "a.csv", cfg).open()))
    assert a[0] == ["MXASSETInterface", "EXTSYS1", "AddChange", "EN"]
    assert a[1][0] == "ASSETNUM" and len(a) == 4
    assert all(len(row[0]) <= 12 for row in a[2:])
    assert asset_num(reports[0], cfg).startswith("IT-")
    m = list(csv.reader(write_meters(reports, tmp_path / "m.csv", cfg, TODAY).open()))
    assert m[0][0] == "MXMETERDATAInterface"
    assert {row[2] for row in m[2:]} == {"HEALTHSCORE", "BATTHEALTH", "DISKWEAR"}


def test_end_to_end_cli(tmp_path):
    generate(tmp_path / "fleet", count=25, seed=1, today=TODAY)
    rc = main(["analyze", str(tmp_path / "fleet"), "-o", str(tmp_path / "out"), "--maximo", "--as-of", "2026-12-11"])
    assert rc == 0
    html = (tmp_path / "out" / "report.html").read_text()
    assert "AssetPulse" in html and html.count('class="dev"') == 25
    for f in ("results.json", "devices.csv", "maximo_assets.csv", "maximo_meters.csv"):
        assert (tmp_path / "out" / f).exists()


def test_bom_json_from_windows_powershell(tmp_path):
    import json
    (tmp_path / "PC1.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(HEALTHY).encode())
    from assetpulse.analyzer import load_devices
    assert load_devices(tmp_path)[0]["hostname"] == "LT-TEST-1"


def test_external_usb_drive_ignored():
    d = dev(disks=[{"model": "Ext", "media_type": "HDD", "bus_type": "USB", "health_status": "Unhealthy"}])
    assert not {"disk_health", "hdd_os"} & rules_hit(d)
