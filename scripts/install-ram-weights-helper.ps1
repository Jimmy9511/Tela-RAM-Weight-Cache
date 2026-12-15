# ==============================================================================
# Install the narrow privileged helper for Tela Studio's native RAM weight cache.
# Must be run once from an elevated PowerShell.  Requires OSFMount to be
# installed separately; this script does not download or bundle any driver.
# ==============================================================================
param(
  [string]$OsFmountPath = "",
  [string]$ConfigDir = "C:\ProgramData\TelaRamDisk",
  [string]$TaskName = "TelaRamDiskHelper",
  [int]$MaxRamPercent = 80,
  [switch]$Force
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Helper = Join-Path $PSScriptRoot 'ramdisk_helper.ps1'
$PowerShellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Test-Admin {
  $id = [Security.Principal.WindowsIdentity]::GetCurrent()
  $p = New-Object Security.Principal.WindowsPrincipal($id)
  return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Admin)) {
  throw 'Run this script from an elevated PowerShell (Run as administrator).'
}
if (-not (Test-Path -LiteralPath $Helper)) { throw "helper not found: $Helper" }
if (-not (Test-Path -LiteralPath $PowerShellExe)) { throw "Windows PowerShell not found: $PowerShellExe" }

$candidates = @()
if ($OsFmountPath) { $candidates += $OsFmountPath }
if (${env:ProgramFiles(x86)}) {
  $candidates += (Join-Path ${env:ProgramFiles(x86)} 'OSForensics\OSFMount\osfmount.com')
}
if ($env:ProgramFiles) {
  $candidates += (Join-Path $env:ProgramFiles 'OSForensics\OSFMount\osfmount.com')
  $candidates += (Join-Path $env:ProgramFiles 'OSFMount\osfmount.com')
}
$found = $null
foreach ($c in $candidates) {
  if ($c -and (Test-Path -LiteralPath $c)) { $found = (Resolve-Path -LiteralPath $c).Path; break }
}
if (-not $found) {
  try { $found = (Get-Command osfmount.com -ErrorAction Stop).Source } catch { }
}
if (-not $found) {
  throw 'OSFMount (osfmount.com) not found. Install OSFMount first or pass -OsFmountPath.'
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$userSid = $identity.User.Value
$userName = $identity.Name

try { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue } catch { }

New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
$configPath = Join-Path $ConfigDir 'helper.json'
$logPath = Join-Path $ConfigDir 'helper.log'
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$tokenBytes = New-Object byte[] 48
$rng.GetBytes($tokenBytes)
$rng.Dispose()
$token = [Convert]::ToBase64String($tokenBytes)
if ((Test-Path -LiteralPath $configPath) -and -not $Force) {
  try {
    $old = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($old.token) { $token = [string]$old.token }
  } catch { }
}

$os = Get-CimInstance Win32_OperatingSystem
$total = [int64]$os.TotalVisibleMemorySize * 1024
$maxBytes = [int64]($total * [double]$MaxRamPercent / 100.0)
$probe = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
$probe.Start()
$port = [int]$probe.LocalEndpoint.Port
$probe.Stop()
$cfg = [ordered]@{
  host = '127.0.0.1'
  port = $port
  token = $token
  osfmount = $found
  user_sid = $userSid
  user_name = $userName
  max_bytes = $maxBytes
  label = 'TelaRamWeights'
  log = $logPath
}
$json = $cfg | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText($configPath, $json, (New-Object System.Text.UTF8Encoding($false)))

# The client runs as this same user.  Keep the directory private to the
# installing account plus the system/administrators.
& icacls $ConfigDir /inheritance:r | Out-Null
& icacls $ConfigDir /grant:r "*${userSid}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'failed to set ACL on helper config directory' }

$action = New-ScheduledTaskAction -Execute $PowerShellExe -Argument "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Helper`" -Config `"$configPath`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $userName
$principal = New-ScheduledTaskPrincipal -UserId $userName -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
  -Settings $settings -Description 'Tela Studio RAM disk helper (fixed OSFMount operations only)' -Force | Out-Null

# The helper binds only to loopback.  Keep an explicit loopback-only firewall
# rule so the helper does not need an interactive network prompt.
try {
  $ruleName = 'TelaRamDiskHelper-Loopback'
  Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
  New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow -Protocol TCP `
    -LocalAddress 127.0.0.1 -LocalPort $port -RemoteAddress 127.0.0.1 -Profile Any | Out-Null
} catch {
  Write-Warning "Could not add loopback firewall rule: $_"
}

Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Milliseconds 800
Write-Host "Installed $TaskName"
Write-Host "helper script : $Helper"
Write-Host "helper config : $configPath"
Write-Host "OSFMount      : $found"
Write-Host "helper listen : 127.0.0.1:$port (authenticated loopback)"
Write-Host "max RAM disk  : $([math]::Round($maxBytes / 1GB, 1)) GiB"
Write-Host "Run Studio from this same Windows account. The helper listens only for"
Write-Host "status / mount(size) / unmount over an authenticated loopback port."
