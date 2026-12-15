# ==============================================================================
# Tela Studio native RAM weight cache manager
#   -Status       show status (HTTP if Studio is running, otherwise config/state)
#   -Enable       enable native RAM weights (stops resident serve on next task)
#   -Disable      disable; the next task uses native disk CLI
#   -Plan P       auto | both | te | dit
#   -ReserveGB N  safety reserve; 0 = auto
#   -MountRoot P  use an existing mounted RAM-disk directory (blank = helper)
#   -Unload       unload the current RAM working set (requires running Studio)
#   -Port N       Studio port (default: discover)
# ASCII-only on purpose (Windows PowerShell 5.1 reads BOM-less UTF-8 as ANSI).
# ==============================================================================
param(
  [switch]$Status,
  [switch]$Enable,
  [switch]$Disable,
  [ValidateSet('auto','both','te','dit')][string]$Plan = '',
  [double]$ReserveGB = -1,
  [string]$MountRoot = '',
  [switch]$Unload,
  [int]$Port = 0
)

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$ConfigFile = Join-Path $Root 'studio_config.json'
$StateFile = Join-Path $Root 'logs\ram-weights-state.json'

function Get-Cfg {
  try { return (Get-Content -LiteralPath $ConfigFile -Raw -Encoding UTF8 | ConvertFrom-Json) }
  catch { return $null }
}
function Save-Cfg($cfg) {
  $json = $cfg | ConvertTo-Json -Depth 12
  [System.IO.File]::WriteAllText($ConfigFile, $json, (New-Object System.Text.UTF8Encoding($false)))
}
function Get-Prop($obj, $name, $default) {
  if ($obj -and ($obj.PSObject.Properties.Name -contains $name) -and $null -ne $obj.$name) { return $obj.$name }
  return $default
}
function Ensure-Prop($cfg, $name, $value) {
  if (-not ($cfg.PSObject.Properties.Name -contains $name)) {
    $cfg | Add-Member -NotePropertyName $name -NotePropertyValue $value
  } else {
    $cfg.$name = $value
  }
}
function Invoke-Json($uri, $method, $body) {
  $req = @{ Uri = $uri; Method = $method; TimeoutSec = 8; ErrorAction = 'Stop' }
  if ($null -ne $body) {
    $req.ContentType = 'application/json'
    $req.Body = ($body | ConvertTo-Json -Depth 8)
  }
  return (Invoke-RestMethod @req)
}
function Find-Studio {
  $ports = @()
  if ($Port -gt 0) { $ports += $Port }
  if ($env:TELA_PORT) { $p = 0; if ([int]::TryParse([string]$env:TELA_PORT, [ref]$p)) { $ports += $p } }
  $ports += 17860..17890
  foreach ($p in ($ports | Select-Object -Unique)) {
    try {
      $r = Invoke-Json ("http://127.0.0.1:{0}/api/ram-weights/status" -f $p) 'GET' $null
      if ($r -and $r.ok) { return [int]$p }
    } catch { }
  }
  return 0
}
function Show-Status($st) {
  if (-not $st) { Write-Host 'RAM weights: status unavailable'; return }
  $prov = $st.provider
  $ws = $st.working_set
  $hostm = $st.host
  Write-Host ('RAM weights: enabled={0}  plan={1}  reserve={2} GiB ({3})' -f $st.enabled, $st.plan, $st.reserve_gb, $st.reserve_source)
  if ($prov) { Write-Host ('Provider: {0}  available={1}  root={2}  {3}' -f $prov.kind, $prov.available, $prov.root, $prov.error) }
  if ($hostm) {
    Write-Host ('Host: {0:N1} GiB available / {1:N1} GiB total' -f ($hostm.available / 1GB), ($hostm.total / 1GB))
  }
  Write-Host ('Measured baselines: {0}' -f $st.history_entries)
  if ($ws -and $ws.present) {
    Write-Host ('Working set: mode={0}  volume={1:N1} GiB  valid={2}  root={3}' -f $ws.plan_mode, ($ws.volume_bytes / 1GB), $ws.valid, $ws.root)
    foreach ($f in @($ws.files)) {
      Write-Host ('  {0}: {1}  ({2:N2} GiB)' -f $f.role, $f.name, ($f.size / 1GB))
    }
  } else {
    Write-Host 'Working set: none'
  }
  if ($st.last_decision) {
    Write-Host ('Last decision: {0}  {1}' -f $st.last_decision.mode, $st.last_decision.why)
  }
  if ($st.last_error) { Write-Host ('Last error: {0}' -f $st.last_error) }
}

$studioPort = Find-Studio
$cfg = Get-Cfg

if ($Unload) {
  if ($studioPort -le 0) { Write-Host 'Studio is not running; unload requires the live assistant/volume owner.'; exit 2 }
  $r = Invoke-Json ("http://127.0.0.1:{0}/api/ram-weights/unload" -f $studioPort) 'POST' @{}
  if ($r.ok) { Write-Host $r.message } else { Write-Host ('Unload failed: ' + $r.error) }
  exit
}

if ($Enable -or $Disable) {
  if ($studioPort -gt 0) {
    $r = Invoke-Json ("http://127.0.0.1:{0}/api/ram-weights/set" -f $studioPort) 'POST' @{ enabled = [bool]$Enable }
    if (-not $r.ok) { Write-Host ('Switch failed: ' + $r.error); exit 1 }
    if ($r.message) { Write-Host $r.message }
    Show-Status $r
  } else {
    if (-not $cfg) { Write-Host 'Cannot read studio_config.json'; exit 1 }
    Ensure-Prop $cfg 'ram_weights_enabled' ([bool]$Enable)
    if ($Enable) { Ensure-Prop $cfg 'warm_engine_use' $false }
    Save-Cfg $cfg
    Write-Host ('ram_weights_enabled={0} written. Studio is not running; the native wrapper reads it on next start.' -f [bool]$Enable)
  }
  exit
}

if ($Plan -ne '' -or $ReserveGB -ge 0 -or $MountRoot -ne '') {
  if ($studioPort -gt 0) {
    $body = @{}
    if ($Plan -ne '') { $body.plan = $Plan }
    if ($ReserveGB -ge 0) { $body.reserve_gb = $ReserveGB }
    if ($MountRoot -ne '') { $body.mount_root = $MountRoot }
    $r = Invoke-Json ("http://127.0.0.1:{0}/api/ram-weights/plan" -f $studioPort) 'POST' $body
    if (-not $r.ok) { Write-Host ('Save failed: ' + $r.error); exit 1 }
    Show-Status $r
  } else {
    if (-not $cfg) { Write-Host 'Cannot read studio_config.json'; exit 1 }
    if ($Plan -ne '') { Ensure-Prop $cfg 'ram_weights_plan' $Plan }
    if ($ReserveGB -ge 0) { Ensure-Prop $cfg 'ram_weights_reserve_gb' $ReserveGB }
    if ($MountRoot -ne '') { Ensure-Prop $cfg 'ram_weights_mount_root' $MountRoot }
    Save-Cfg $cfg
    Write-Host 'Options written to studio_config.json.'
  }
  exit
}

if ($studioPort -gt 0) {
  $st = Invoke-Json ("http://127.0.0.1:{0}/api/ram-weights/status" -f $studioPort) 'GET' $null
  Show-Status $st
} else {
  Write-Host 'Studio is not running; showing configuration only.'
  if ($cfg) {
    Write-Host ('ram_weights_enabled={0}  plan={1}  reserve_gb={2}  mount_root={3}' -f
      (Get-Prop $cfg 'ram_weights_enabled' $false), (Get-Prop $cfg 'ram_weights_plan' 'auto'),
      (Get-Prop $cfg 'ram_weights_reserve_gb' 0), (Get-Prop $cfg 'ram_weights_mount_root' ''))
  }
  if (Test-Path -LiteralPath $StateFile) {
    try {
      $s = Get-Content -LiteralPath $StateFile -Raw -Encoding UTF8 | ConvertFrom-Json
      Write-Host ('Last working set: mode={0}  volume={1:N1} GiB  root={2}' -f $s.plan_mode, ($s.volume_bytes / 1GB), $s.stage_dir)
    } catch { }
  }
}
