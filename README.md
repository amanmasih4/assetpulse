[![AssetPulse](docs/banner.png)](https://amanmasih4.github.io/assetpulse/)

[![CI](https://github.com/amanmasih4/assetpulse/actions/workflows/ci.yml/badge.svg)](https://github.com/amanmasih4/assetpulse/actions/workflows/ci.yml)

**Finds out which Windows laptops and desktops to keep, repair or replace, without installing anything on them. Exports to IBM Maximo.**

**[Open the live demo](https://amanmasih4.github.io/assetpulse/)**: a sample report for 40 made-up devices. Click any row to see why it got its score.

## In plain words

Think of a yearly checkup, but for a company's computers. A small script reads what Windows already knows about each PC: how worn the battery is, whether the disk is failing, whether updates and antivirus are on. Each PC starts at 100 points and loses points for every problem.

Then it gives a simple answer for each one:

- **Keep**: healthy, leave it alone.
- **Remediate**: the hardware is fine, but a setting needs fixing, such as missing updates.
- **Repair**: a cheap part solves it, such as a new battery.
- **Refresh**: too old or too costly to fix, so replace it.

**Why it matters:** without this, companies often replace computers by age alone. That throws out good laptops and misses newer ones that are about to fail. It also adds up the cost, so a manager can plan the budget.

The [project notes](docs/NOTES.md) explain the terms and walk through two sample devices.

## The details

Most IT asset inventories answer *"what do we own?"*. AssetPulse answers the questions a hardware lifecycle team actually gets asked:

- Which devices are wearing out, and how badly? (battery capacity fade, SSD write endurance, uncorrected disk errors)
- Which machines can't move to Windows 11, and why? (TPM, Secure Boot, CPU support)
- For each device: **keep, fix the config, repair, or replace?** With the repair cost next to the replacement cost.
- How much refresh budget do we need, and in which quarter?

It reads hardware telemetry that Windows already exposes, so nothing is installed on endpoints. It scores every device with rules you can trace, and it produces a dashboard that runs offline, plus flat files that load straight into **IBM Maximo** as asset records and condition-monitoring meter readings.

[![Device list with the reasons behind a score](docs/report-devices.png)](https://amanmasih4.github.io/assetpulse/)

<sub>Every score comes with its reasons, the next step and the parts cost.</sub>

---

## How it works

```mermaid
flowchart LR
    A["Windows endpoints"] -- "CIM / WinRM<br/>(no agent)" --> B["Invoke-AssetPulse.ps1<br/>one JSON per device"]
    B --> C["assetpulse analyze<br/>rules → score → decision"]
    C --> D["report.html<br/>offline dashboard"]
    C --> E["devices.csv / results.json"]
    C --> F["maximo_assets.csv (MXASSET)<br/>maximo_meters.csv (MXMETERDATA)"]
    F --> G["IBM Maximo<br/>condition-based work orders"]
```

| Layer | Tech | Notes |
|---|---|---|
| Collector | PowerShell 5.1+ (CIM/WMI) | Local or remote over WinRM. Each section fails independently and is logged, never aborts the run. |
| Analyzer | Python 3.10+, **standard library only** | No dependencies to approve or patch. Easy to run on a locked-down admin box. |
| Report | Single self-contained HTML file | No CDN or external assets. Light/dark mode, search and tier filter. Safe to email. |
| Integration | Maximo Integration Framework flat files | Asset master plus meter readings (health score, battery %, SSD wear %). |

## What it checks

| Area | Signal | Source | Default threshold |
|---|---|---|---|
| Lifecycle | Hardware age (BIOS release date as a manufacture proxy, or `purchase_date` if supplied) | `Win32_BIOS` | plan at 4 y, refresh at 5 y |
| Battery | Full-charge vs. design capacity, cycle count | `root\wmi` battery classes, falls back to `powercfg /batteryreport` (no admin needed) | replace < 60 %, watch < 80 % |
| Storage | Health status, SSD wear %, uncorrected read/write errors, spinning disks | `Get-PhysicalDisk` + `Get-StorageReliabilityCounter` | replace ≥ 80 % wear or any errors |
| OS support | Windows 10 (out of support since Oct 2025) vs. 11, feature-update level | `Win32_OperatingSystem` | — |
| Windows 11 readiness | TPM 2.0, Secure Boot, CPU on supported list, RAM | `Win32_Tpm`, `Confirm-SecureBootUEFI`, CPU model parsing | — |
| Security | BitLocker on system drive, Defender real-time protection and signature age, firewall profiles | `Win32_EncryptableVolume`, `Get-MpComputerStatus`, `Get-NetFirewallProfile` | — |
| Patching | Days since last update, pending reboot, uptime | `Get-HotFix`, registry | warn 45 d, critical 90 d |
| Capacity | Free space on system drive, installed RAM | `Win32_LogicalDisk` | < 10 % free, < 8 GB RAM |

Each finding deducts points from 100 and carries a reason, a recommended action and an estimated parts cost. Click a device in the report to see exactly why it scored what it did.

### Decision logic

| Decision | When |
|---|---|
| **Refresh** | Past refresh age, **or** Windows 10 on hardware that can't run Windows 11, **or** repair parts cost more than 50 % of a new device |
| **Repair** | Parts would fix it (battery, SSD, RAM) and the repair is economical |
| **Remediate** | Configuration problems only: encryption, patches, Defender, in-place Windows 11 upgrade |
| **Keep** | Nothing to do |

Every threshold and price is a policy value. Your organization's numbers go in a JSON file (see [`examples/policy.json`](examples/policy.json)).

## Quick start

```powershell
git clone https://github.com/amanmasih4/assetpulse
cd assetpulse
pip install -e .

# 1. Try it with the synthetic fleet
assetpulse demo -o samples/demo-fleet
assetpulse analyze samples/demo-fleet -o report --maximo
start report\report.html

# 2. Collect from this PC (elevated gives TPM, BitLocker and disk wear too)
powershell -ExecutionPolicy Bypass -File .\collector\Invoke-AssetPulse.ps1 -OutputPath data
assetpulse analyze data -o report
```

### Collecting from a fleet

```powershell
# Remote machines over WinRM, writing to a share
Get-Content computers.txt |
  .\collector\Invoke-AssetPulse.ps1 -OutputPath \\fileserver\assetpulse\data -Credential (Get-Credential)

# Or push the collector with Intune / SCCM / GPO as a scheduled task that writes to the share,
# then analyze centrally every week. --fail-under makes a scheduled job exit non-zero
# when fleet health drops, so monitoring can alert on it.
assetpulse analyze \\fileserver\assetpulse\data -o \\fileserver\assetpulse\report `
  --policy policy.json --maximo --site OTTAWA --fail-under 70
```

## IBM Maximo integration

`--maximo` writes two files in Maximo Integration Framework flat-file format (header line, attribute line, data). They can be loaded through **Integration → External Systems → Data Import** against an enterprise service for each object structure:

| File | Object structure | Content |
|---|---|---|
| `maximo_assets.csv` | `MXASSET` | One asset per device: `ASSETNUM` (prefix + serial, ≤ 12 chars), site/org, description, serial, manufacturer, priority from health tier, and a long description with the score and decision |
| `maximo_meters.csv` | `MXMETERDATA` | Readings for `HEALTHSCORE`, `BATTHEALTH` and `DISKWEAR` |

The meter readings are what make this more than an inventory export. With gauge meters defined on an IT asset template, Maximo's condition monitoring can **create a work order automatically** when a laptop's battery drops below its limit or an SSD passes its wear threshold. That's the same condition-based maintenance model Maximo uses for pumps and HVAC, applied to IT hardware.

Site, organization, external system and meter names are options (`--site`, `--org`, `--extsys`) or fields in `MaximoConfig`. Match them to your Maximo setup.

## Configuration

```json
{
  "replacement_cost": 1350,
  "refresh_age_years": 4,
  "battery_replace_pct": 65,
  "patch_critical_days": 60,
  "min_memory_gb": 16
}
```

```
assetpulse analyze data --policy policy.json
```

All keys: see `Policy` in [`assetpulse/rules.py`](assetpulse/rules.py).

## Privacy and safety

- Read-only. The collector changes nothing on endpoints and installs nothing.
- No cloud. Data goes from the endpoint to a folder you choose. The report has no external requests.
- `data/` and `report/` are git-ignored, because collected files contain serial numbers.

## Project layout

```
collector/Invoke-AssetPulse.ps1   endpoint collector (PowerShell)
assetpulse/rules.py               rules, thresholds, Windows 11 readiness
assetpulse/analyzer.py            scoring, repair-vs-refresh, budget forecast
assetpulse/report.py              HTML dashboard
assetpulse/maximo.py              MXASSET / MXMETERDATA export
assetpulse/demo.py                synthetic fleet generator
tests/                            pytest suite (rules, economics, Maximo format, end-to-end)
```

## Development

```bash
pip install -e .[dev]
pytest -q
```

CI runs the Python tests on 3.10 and 3.13, lints the collector with PSScriptAnalyzer, and runs the collector for real on a Windows runner.

## Roadmap

- Vendor warranty lookup (Dell / HP / Lenovo APIs) to put warranty end dates next to age
- Trend tracking: compare runs to show battery and SSD wear rates per device
- Direct Maximo REST (OSLC) push as an alternative to flat files
- Intune / Microsoft Graph as a collection source for cloud-managed fleets

## License

MIT © Aman Masih
