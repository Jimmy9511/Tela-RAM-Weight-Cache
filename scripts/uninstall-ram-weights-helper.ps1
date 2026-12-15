param(
  [string]$TaskName = "TelaRamDiskHelper",
  [string]$ConfigDir = "C:\ProgramData\TelaRamDisk"
)

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$configPath = Join-Path $ConfigDir 'helper.json'
$python = Join-Path $Root 'python_embeded\Scripts\python.exe'

try {
  if ((Test-Path -LiteralPath $configPath) -and (Test-Path -LiteralPath $python)) {
    $env:TELA_RAM_HELPER_CONFIG = $configPath
    Push-Location $Root
    try {
      & $python -c "from studio.ram_weights import _helper_call; print(_helper_call('unmount'))" | Out-Host
    } finally {
      Pop-Location
      Remove-Item Env:TELA_RAM_HELPER_CONFIG -ErrorAction SilentlyContinue
    }
  }
} catch {
  Write-Warning "Could not unmount the Tela RAM disk: $_"
}

try { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue } catch { }
try { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop } catch {
  Write-Warning "Could not remove scheduled task: $_"
}
try {
  Get-NetFirewallRule -DisplayName 'TelaRamDiskHelper-Loopback' -ErrorAction SilentlyContinue |
    Remove-NetFirewallRule -ErrorAction SilentlyContinue
} catch { }
Write-Host "Helper task removed. A RAM disk that was busy at uninstall time may remain until reboot."
