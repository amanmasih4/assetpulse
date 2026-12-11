<#
.SYNOPSIS
    AssetPulse collector - gathers lifecycle and health telemetry from Windows endpoints.

.DESCRIPTION
    Agentless. Uses CIM/WMI only (no installs). Runs against the local machine or remote
    machines over WinRM (CIM sessions). Every section is collected independently, so a
    missing permission or an unsupported class never stops the run - it is recorded in
    the "collection_errors" list instead.

    Run elevated for the full picture: disk reliability counters, BitLocker, TPM and
    Secure Boot need administrator rights. Non-elevated runs still produce useful data.

.PARAMETER ComputerName
    One or more computers. Defaults to the local machine.

.PARAMETER OutputPath
    Folder to write one JSON file per device (<HOSTNAME>.json). Created if missing.

.PARAMETER Credential
    Optional credential for remote CIM sessions.

.PARAMETER IncludeSoftware
    Also collect the installed-software inventory (adds a few seconds per device).

.EXAMPLE
    .\Invoke-AssetPulse.ps1 -OutputPath .\data

.EXAMPLE
    Get-Content .\computers.txt | .\Invoke-AssetPulse.ps1 -OutputPath \\fileserver\assetpulse -IncludeSoftware
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromPipeline)]
    [string[]]$ComputerName = @($env:COMPUTERNAME),

    [string]$OutputPath = (Join-Path (Get-Location) 'data'),

    [pscredential]$Credential,

    [switch]$IncludeSoftware
)

begin {
    $SchemaVersion = 'assetpulse/1'
    $targets = [System.Collections.Generic.List[string]]::new()
    if (-not (Test-Path $OutputPath)) { New-Item -ItemType Directory -Path $OutputPath -Force | Out-Null }

    function ConvertTo-IsoDate($value) {
        if ($null -eq $value) { return $null }
        try { return ([datetime]$value).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') } catch { return $null }
    }

    function Invoke-Section {
        param([string]$Name, [scriptblock]$Script, [System.Collections.Generic.List[string]]$Errors)
        try { & $Script }
        catch {
            $Errors.Add("${Name}: $($_.Exception.Message)")
            $null
        }
    }

    # Runs a scriptblock locally, or on the remote host through WinRM.
    function Invoke-OnTarget {
        param([string]$Computer, [scriptblock]$Script, [bool]$IsLocal, [pscredential]$Cred)
        if ($IsLocal) { return & $Script }
        $params = @{ ComputerName = $Computer; ScriptBlock = $Script; ErrorAction = 'Stop' }
        if ($Cred) { $params.Credential = $Cred }
        Invoke-Command @params
    }
}

process {
    # Only gather targets here. When the script runs via `powershell -File` with redirected
    # stdin (scheduled tasks, RMM tools, Intune), the process block may receive no input at
    # all, so the real work happens in `end`, which always runs.
    foreach ($c in $ComputerName) { if ($c) { $targets.Add($c) } }
}

end {
    if ($targets.Count -eq 0) { $targets.Add($env:COMPUTERNAME) }
    foreach ($computer in ($targets | Select-Object -Unique)) {
        $errors  = [System.Collections.Generic.List[string]]::new()
        $isLocal = $computer -in @($env:COMPUTERNAME, 'localhost', '.', '127.0.0.1')
        Write-Verbose "Collecting from $computer"

        $cimParams = @{ ErrorAction = 'Stop' }
        $session = $null
        if (-not $isLocal) {
            try {
                $sp = @{ ComputerName = $computer; ErrorAction = 'Stop' }
                if ($Credential) { $sp.Credential = $Credential }
                $session = New-CimSession @sp
                $cimParams.CimSession = $session
            } catch {
                Write-Warning "${computer}: cannot open CIM session - $($_.Exception.Message)"
                continue
            }
        }

        $cs   = Invoke-Section 'computer_system' { Get-CimInstance Win32_ComputerSystem @cimParams } $errors
        $bios = Invoke-Section 'bios'            { Get-CimInstance Win32_BIOS @cimParams } $errors
        $os   = Invoke-Section 'os'              { Get-CimInstance Win32_OperatingSystem @cimParams } $errors
        $cpu  = Invoke-Section 'cpu'             { Get-CimInstance Win32_Processor @cimParams | Select-Object -First 1 } $errors
        $encl = Invoke-Section 'enclosure'       { Get-CimInstance Win32_SystemEnclosure @cimParams | Select-Object -First 1 } $errors

        # ---- Disks + reliability counters (SMART-style wear, temperature, errors) ----
        $disks = Invoke-Section 'disks' {
            $pd = Get-PhysicalDisk @cimParams
            foreach ($d in $pd) {
                $rel = $null
                try { $rel = $d | Get-StorageReliabilityCounter -ErrorAction Stop } catch { }
                # MediaType/BusType arrive as numbers (CIM) or as names (Storage module), depending on OS build.
                $media = switch ("$($d.MediaType)") { { $_ -in '3','HDD' } { 'HDD' } { $_ -in '4','SSD' } { 'SSD' } { $_ -in '5','SCM' } { 'SCM' } default { 'Unknown' } }
                $bus   = switch ("$($d.BusType)") { '17' { 'NVMe' } '11' { 'SATA' } '7' { 'USB' } '8' { 'RAID' } default { "$($d.BusType)" } }
                if ($media -eq 'Unknown' -and $bus -eq 'NVMe') { $media = 'SSD' }
                [ordered]@{
                    model          = "$($d.FriendlyName)".Trim()
                    serial         = "$($d.SerialNumber)".Trim()
                    media_type     = $media
                    bus_type       = $bus
                    size_gb        = [math]::Round($d.Size / 1GB, 1)
                    health_status  = "$($d.HealthStatus)"
                    wear_pct       = if ($rel) { $rel.Wear } else { $null }
                    temperature_c  = if ($rel) { $rel.Temperature } else { $null }
                    power_on_hours = if ($rel) { $rel.PowerOnHours } else { $null }
                    read_errors    = if ($rel) { $rel.ReadErrorsUncorrected } else { $null }
                    write_errors   = if ($rel) { $rel.WriteErrorsUncorrected } else { $null }
                }
            }
        } $errors

        # ---- Volumes + BitLocker ----
        $volumes = Invoke-Section 'volumes' {
            $bl = @{}
            try {
                Get-CimInstance -Namespace 'root\cimv2\Security\MicrosoftVolumeEncryption' -ClassName Win32_EncryptableVolume @cimParams |
                    ForEach-Object { $bl[$_.DriveLetter] = switch ([int]$_.ProtectionStatus) { 1 { 'On' } 0 { 'Off' } default { 'Unknown' } } }
            } catch { $errors.Add('bitlocker: requires elevation or unavailable') }
            Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' @cimParams | ForEach-Object {
                [ordered]@{
                    drive     = $_.DeviceID
                    size_gb   = [math]::Round($_.Size / 1GB, 1)
                    free_gb   = [math]::Round($_.FreeSpace / 1GB, 1)
                    bitlocker = if ($bl.ContainsKey($_.DeviceID)) { $bl[$_.DeviceID] } else { 'Unknown' }
                    is_system = ($_.DeviceID -eq $os.SystemDrive)
                }
            }
        } $errors

        # ---- Battery wear (design capacity vs. current full-charge capacity) ----
        $battery = Invoke-Section 'battery' {
            $present = @(Get-CimInstance Win32_Battery @cimParams).Count -gt 0
            if (-not $present) { return [ordered]@{ present = $false } }
            $design = $null; $full = $null; $cycle = $null
            try {
                $design = (Get-CimInstance -Namespace root\wmi -ClassName BatteryStaticData @cimParams | Select-Object -First 1).DesignedCapacity
                $full   = (Get-CimInstance -Namespace root\wmi -ClassName BatteryFullChargedCapacity @cimParams | Select-Object -First 1).FullChargedCapacity
                $cycle  = (Get-CimInstance -Namespace root\wmi -ClassName BatteryCycleCount @cimParams -ErrorAction SilentlyContinue | Select-Object -First 1).CycleCount
            } catch { }
            if (-not $design -or -not $full) {
                # root\wmi battery classes need elevation on many builds; powercfg's report does not.
                $report = Invoke-OnTarget -Computer $computer -IsLocal $isLocal -Cred $Credential -Script {
                    $f = Join-Path $env:TEMP ("ap-battery-{0}.xml" -f [guid]::NewGuid())
                    try {
                        powercfg /batteryreport /xml /output $f | Out-Null
                        [xml]$x = Get-Content $f -Raw
                        $b = @($x.BatteryReport.Batteries.Battery)[0]
                        @{ design = [int]$b.DesignCapacity; full = [int]$b.FullChargeCapacity; cycle = [int]$b.CycleCount }
                    } finally { Remove-Item $f -ErrorAction SilentlyContinue }
                }
                if ($report) { $design = $report.design; $full = $report.full; if ($report.cycle) { $cycle = $report.cycle } }
            }
            [ordered]@{
                present         = $true
                design_mwh      = $design
                full_charge_mwh = $full
                cycle_count     = $cycle
            }
        } $errors

        # ---- Security posture ----
        $tpm = Invoke-Section 'tpm (run elevated for TPM details)' {
            $t = Get-CimInstance -Namespace 'root\cimv2\Security\MicrosoftTpm' -ClassName Win32_Tpm @cimParams
            if (-not $t) { return [ordered]@{ present = $false; spec_version = $null } }
            [ordered]@{ present = $true; spec_version = ("$($t.SpecVersion)" -split ',')[0].Trim(); enabled = $t.IsEnabled_InitialValue }
        } $errors

        $remote = Invoke-Section 'security' {
            Invoke-OnTarget -Computer $computer -IsLocal $isLocal -Cred $Credential -Script {
                $r = [ordered]@{ secure_boot = $null; defender_enabled = $null; defender_signature_age_days = $null
                                 firewall_all_profiles = $null; last_hotfix_date = $null; pending_reboot = $false }
                try { $r.secure_boot = [bool](Confirm-SecureBootUEFI -ErrorAction Stop) } catch { }
                if ($null -eq $r.secure_boot) {
                    try { $r.secure_boot = ((Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\SecureBoot\State' -ErrorAction Stop).UEFISecureBootEnabled -eq 1) } catch { }
                }
                try {
                    $mp = Get-MpComputerStatus -ErrorAction Stop
                    $r.defender_enabled = [bool]($mp.AntivirusEnabled -and $mp.RealTimeProtectionEnabled)
                    $r.defender_signature_age_days = $mp.AntivirusSignatureAge
                } catch { }
                try { $r.firewall_all_profiles = -not [bool](Get-NetFirewallProfile -ErrorAction Stop | Where-Object { -not $_.Enabled }) } catch { }
                try {
                    $hf = Get-HotFix -ErrorAction Stop | Where-Object InstalledOn | Sort-Object InstalledOn -Descending | Select-Object -First 1
                    if ($hf) { $r.last_hotfix_date = ([datetime]$hf.InstalledOn).ToString('yyyy-MM-dd') }
                } catch { }
                $r.pending_reboot = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or
                                    (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending')
                $r
            }
        } $errors

        $software = @()
        if ($IncludeSoftware) {
            $software = Invoke-Section 'software' {
                Invoke-OnTarget -Computer $computer -IsLocal $isLocal -Cred $Credential -Script {
                    $keys = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
                            'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
                    Get-ItemProperty $keys -ErrorAction SilentlyContinue |
                        Where-Object { $_.DisplayName -and -not $_.SystemComponent } |
                        Sort-Object DisplayName -Unique |
                        ForEach-Object { [ordered]@{ name = $_.DisplayName; version = $_.DisplayVersion; publisher = $_.Publisher } }
                }
            } $errors
        }

        $chassis = 'Unknown'
        if ($encl -and $encl.ChassisTypes) {
            $c = [int]$encl.ChassisTypes[0]
            $chassis = if ($c -in 8,9,10,11,12,14,18,21,30,31,32) { 'Laptop' } elseif ($c -in 3,4,5,6,7,15,16,35,36) { 'Desktop' } else { 'Other' }
        }

        $record = [ordered]@{
            schema            = $SchemaVersion
            collected_at      = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
            hostname          = if ($cs) { $cs.Name } else { $computer }
            manufacturer      = if ($cs) { "$($cs.Manufacturer)".Trim() } else { $null }
            model             = if ($cs) { "$($cs.Model)".Trim() } else { $null }
            chassis           = $chassis
            serial            = if ($bios) { "$($bios.SerialNumber)".Trim() } else { $null }
            bios_version      = if ($bios) { "$($bios.SMBIOSBIOSVersion)" } else { $null }
            bios_release_date = if ($bios) { ConvertTo-IsoDate $bios.ReleaseDate } else { $null }
            os = [ordered]@{
                caption      = if ($os) { $os.Caption } else { $null }
                version      = if ($os) { $os.Version } else { $null }
                build        = if ($os) { [int]$os.BuildNumber } else { $null }
                install_date = if ($os) { ConvertTo-IsoDate $os.InstallDate } else { $null }
                last_boot    = if ($os) { ConvertTo-IsoDate $os.LastBootUpTime } else { $null }
            }
            cpu = [ordered]@{
                name    = if ($cpu) { "$($cpu.Name)".Trim() } else { $null }
                cores   = if ($cpu) { $cpu.NumberOfCores } else { $null }
                threads = if ($cpu) { $cpu.NumberOfLogicalProcessors } else { $null }
            }
            memory_gb         = if ($cs) { [math]::Round($cs.TotalPhysicalMemory / 1GB) } else { $null }
            disks             = @($disks | Where-Object { $_ })
            volumes           = @($volumes | Where-Object { $_ })
            battery           = $battery
            security          = [ordered]@{
                tpm_present                 = if ($tpm) { $tpm.present } else { $null }
                tpm_version                 = if ($tpm) { $tpm.spec_version } else { $null }
                secure_boot                 = if ($remote) { $remote.secure_boot } else { $null }
                defender_enabled            = if ($remote) { $remote.defender_enabled } else { $null }
                defender_signature_age_days = if ($remote) { $remote.defender_signature_age_days } else { $null }
                firewall_all_profiles       = if ($remote) { $remote.firewall_all_profiles } else { $null }
            }
            patching          = [ordered]@{
                last_hotfix_date = if ($remote) { $remote.last_hotfix_date } else { $null }
                pending_reboot   = if ($remote) { $remote.pending_reboot } else { $null }
            }
            software          = @($software)
            collection_errors = @($errors)
        }

        $file = Join-Path $OutputPath ("{0}.json" -f $record.hostname)
        $record | ConvertTo-Json -Depth 6 | Set-Content -Path $file -Encoding UTF8
        if ($session) { Remove-CimSession $session }
        [pscustomobject]@{ Hostname = $record.hostname; File = $file; Warnings = $errors.Count }
    }
}
