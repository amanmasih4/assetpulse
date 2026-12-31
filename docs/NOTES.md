# AssetPulse notes

## Two sample devices

These come from the [live demo](https://amanmasih4.github.io/assetpulse/). The devices are made up.

**WS-MTL-1015, a 7-year-old desktop: score 5, Refresh.** It runs Windows 10, which no longer gets regular support, and its processor is too old for Windows 11. Updates are months behind and antivirus is off. A new drive would cost about $110, but the computer still could not move to Windows 11, so replacing it makes more sense.

**LT-OTT-1010, a 1-year-old laptop: score 59, Repair.** It looks fine: the battery is at 94% and it runs Windows 11. But the drive is reporting a warning, so files could be lost. The advice is to back it up now and replace the drive, about $110. Going by age alone, nobody would have checked it.

## Terms

| Term | Meaning |
|---|---|
| Battery health | How much a full charge holds now, compared with when it was new |
| SSD wear | How much of the drive's writing life is used up |
| TPM | A security chip that Windows 11 requires |
| Secure Boot | Stops untrusted software from loading before Windows |
| BitLocker | Encrypts the drive, so a stolen laptop does not give away its files |
| WinRM | A built-in way for IT to read information from a PC over the network |
| Agentless | Nothing has to be installed on the computers being checked |
| IBM Maximo | Software that large organizations use to track equipment and repairs |
| Meter reading | A number Maximo tracks over time, such as battery health. It can open a work order when the number gets too low |

## How the decision is made

1. **Collect.** A PowerShell script reads each PC and saves one file. It changes nothing on the PC.
2. **Check.** Each rule looks for one problem and says why it matters, what to do and what the part costs.
3. **Score.** Start at 100 and take off points for each problem.
4. **Decide.** Too old, stuck on Windows 10, or repairs over half the price of a new PC means Refresh. Otherwise it is Repair, Remediate or Keep.
5. **Report.** One web page, spreadsheet files, and files for Maximo.

## What to keep in mind

- **Age is an estimate.** Windows does not store the purchase date, so the script uses the BIOS date. A BIOS update can make a PC look younger than it is. Add the real purchase date if you have it.
- **Prices are examples.** $1,100 for a new laptop and $120 for a battery are defaults. Change them in the policy file.
- **The Windows 11 processor check is a close match, not Microsoft's full list.** If it does not recognize a processor, it does not guess.
- **Some checks need administrator rights:** TPM, BitLocker and disk wear.
- **The Maximo files follow its import format.** Match the site, organization and meter names to your own system before importing.
