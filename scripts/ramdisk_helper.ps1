# ==============================================================================
# Privileged RAM-disk helper for Tela Studio's native RAM weight cache.
#
# Installed once by install-ram-weights-helper.ps1 and started at logon with the
# installing user's highest privileges.  It runs in Windows PowerShell (a
# High-integrity Windows image) because executing a Low/Medium-integrity Python
# image from an elevated task would cap the helper below the integrity level
# needed to mount a RAM disk.
#
# The helper exposes a narrow authenticated loopback protocol:
#   {"token":"...","op":"status"}
#   {"token":"...","op":"mount","size_bytes":N}
#   {"token":"...","op":"unmount"}
#
# It never accepts arbitrary commands or filesystem paths.  Mount/unmount only
# controls an OSFMount RAM volume with a fixed label.  Keep this file ASCII-only:
# Windows PowerShell 5.1 reads BOM-less UTF-8 as ANSI.
# ==============================================================================
param(
  [string]$Config = "C:\ProgramData\TelaRamDisk\helper.json"
)

$ErrorActionPreference = 'Continue'
$Label = 'TelaRamWeights'
$OwnerMarker = '.tela_ramdisk_owner'
$cfg = $null
try {
  $cfg = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
} catch {
  exit 2
}
if (-not $cfg) { exit 2 }

$Token = [string]$cfg.token
$HostAddr = if ($cfg.host) { [string]$cfg.host } else { '127.0.0.1' }
$Port = [int]$cfg.port
$MaxBytes = [int64]$cfg.max_bytes
$UserSid = [string]$cfg.user_sid
$LogPath = [string]$cfg.log
if (-not $Token -or $Port -lt 1024 -or $Port -gt 65535) { exit 3 }

function Write-HelperLog([string]$message) {
  try {
    if (-not $LogPath) { return }
    $dir = Split-Path -Parent $LogPath
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $message
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
  } catch { }
}

function Find-OurVolume {
  try {
    foreach ($d in [System.IO.DriveInfo]::GetDrives()) {
      if (-not $d.IsReady) { continue }
      $root = $d.RootDirectory.FullName
      if (Test-Path -LiteralPath (Join-Path $root $OwnerMarker)) {
        return $root
      }
    }
  } catch { }
  return ''
}

function Get-Osfmount {
  $p = [string]$cfg.osfmount
  if ($p -and (Test-Path -LiteralPath $p)) { return $p }
  try {
    $c = Get-Command osfmount.com -ErrorAction Stop
    if ($c -and $c.Source) { return [string]$c.Source }
  } catch { }
  return ''
}

function Get-AvoidedLetters([string[]]$Extra) {
  $used = @{}
  try {
    foreach ($d in [System.IO.DriveInfo]::GetDrives()) {
      $n = [string]$d.Name
      if ($n.Length -ge 1) { $used[$n.Substring(0,1).ToUpper()] = $true }
    }
  } catch { }
  # UAC elevation creates a separate network logon; GetLogicalDrives and
  # DriveInfo in the elevated helper may not contain the user's mapped network
  # drives.  HKCU\Network (and the installed user's registry hive) still do.
  $networkRoots = @('HKCU:\Network')
  if ($UserSid) { $networkRoots += ('Registry::HKEY_USERS\{0}\Network' -f $UserSid) }
  foreach ($root in $networkRoots) {
    try {
      Get-ChildItem -LiteralPath $root -ErrorAction Stop | ForEach-Object {
        $n = [string]$_.PSChildName
        if ($n.Length -ge 1) { $used[$n.Substring(0,1).ToUpper()] = $true }
      }
    } catch { }
  }
  try {
    Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue | ForEach-Object {
      $n = [string]$_.Name
      if ($n.Length -eq 1) { $used[$n.ToUpper()] = $true }
    }
  } catch { }
  foreach ($a in @($Extra)) {
    $t = ([string]$a).Trim().TrimEnd(':').ToUpper()
    if ($t -match '^[A-Z]') { $used[$Matches[0]] = $true }
  }
  return $used
}

function Get-FreeLetter([string[]]$AvoidLetters) {
  $used = Get-AvoidedLetters $AvoidLetters
  foreach ($ch in 'ZYXWVUTSRQPONMLKJIHGFEDC'.ToCharArray()) {
    $c = ([string]$ch).ToUpper()
    if (-not $used.ContainsKey($c)) { return $c }
  }
  return ''
}

function Invoke-Osfmount([string[]]$OsArgs, [int]$TimeoutSec) {
  try {
    $exe = Get-Osfmount
    if (-not $exe) { return @{ rc = -1; out = 'OSFMount is not installed or its path is not configured' } }
    $o = & $exe @OsArgs 2>&1
    return @{ rc = [int]$LASTEXITCODE; out = (($o | ForEach-Object { [string]$_ }) -join "`n") }
  } catch {
    return @{ rc = -3; out = ('{0}: {1}' -f $_.Exception.GetType().Name, $_.Exception.Message) }
  }
}

function Get-HelperStatus {
  $root0 = Find-OurVolume
  if (-not $root0) {
    return @{ ok = $true; mounted = $false; label = $Label; provider = 'osfmount' }
  }
  $size = 0
  $free = 0
  try {
    $d = New-Object System.IO.DriveInfo -ArgumentList $root0
    $size = [int64]$d.TotalSize
    $free = [int64]$d.AvailableFreeSpace
  } catch { }
  return @{
    ok = $true
    mounted = $true
    root = $root0
    size_bytes = $size
    free_bytes = $free
    label = $Label
    provider = 'osfmount'
  }
}

function Mount-HelperRamdisk([int64]$SizeBytes, [string[]]$AvoidLetters) {
  if ($SizeBytes -lt 268435456) {
    return @{ ok = $false; error = 'RAM disk size is below the 256 MiB floor' }
  }
  if ($MaxBytes -gt 0 -and $SizeBytes -gt $MaxBytes) {
    return @{ ok = $false; error = "RAM disk request exceeds configured max ($MaxBytes bytes)" }
  }
  $st0 = Get-HelperStatus
  if ($st0.mounted) {
    return @{ ok = $false; error = 'a Tela RAM disk is already mounted; unmount it first' }
  }
  $exe = Get-Osfmount
  if (-not $exe) {
    return @{ ok = $false; error = 'OSFMount is not installed or its path is not configured' }
  }
  $letter = Get-FreeLetter $AvoidLetters
  if (-not $letter) { return @{ ok = $false; error = 'no free drive letter for the RAM disk' } }
  $sizeMb = [int][math]::Ceiling([double]$SizeBytes / 1048576.0)
  if ($sizeMb -lt 256) { $sizeMb = 256 }
  $osArgs = @('-a', '-t', 'vm', '-s', ("{0}M" -f $sizeMb), '-m', ("{0}:" -f $letter), '-o', ("format:ntfs:{0}" -f $Label))
  $r = Invoke-Osfmount $osArgs 180
  Write-HelperLog ('mount {0} -> rc={1}: {2}' -f ($osArgs -join ' '), $r.rc, ([string]$r.out))
  if ($r.rc -ne 0) {
    return @{ ok = $false; error = ('OSFMount mount failed ({0}): {1}' -f $r.rc, ([string]$r.out).Substring(0, [Math]::Min(300, ([string]$r.out).Length))) }
  }
  $root = ("{0}:\" -f $letter)
  $deadline = (Get-Date).AddSeconds(30)
  while ((Get-Date) -lt $deadline -and -not (Test-Path -LiteralPath $root)) { Start-Sleep -Milliseconds 250 }
  if (-not (Test-Path -LiteralPath $root)) {
    return @{ ok = $false; error = 'OSFMount returned success but the RAM disk root is not visible' }
  }
  if ($UserSid) {
    $grant = & icacls $root /grant ("*{0}:(OI)(CI)M" -f $UserSid) 2>&1
    Write-HelperLog ('icacls grant -> {0}' -f (($grant -join ' ').Trim()))
  }
  $il = & icacls $root /setintegritylevel '(OI)(CI)M' 2>&1
  Write-HelperLog ('icacls integrity -> {0}' -f (($il -join ' ').Trim()))
  try {
    Set-Content -LiteralPath (Join-Path $root $OwnerMarker) -Value 'TelaRamWeights v1' -Encoding ASCII
  } catch { Write-HelperLog ('marker write failed: ' + $_.Exception.Message) }
  $st = Get-HelperStatus
  if (-not $st.mounted) {
    return @{ ok = $false; error = 'RAM disk mounted but status verification failed' }
  }
  $st.ok = $true
  return $st
}

function Unmount-HelperRamdisk {
  $st = Get-HelperStatus
  if (-not $st.mounted) { return @{ ok = $true; mounted = $false } }
  $root = [string]$st.root
  $letter = $root.Substring(0, 1)
  $exe = Get-Osfmount
  if (-not $exe) { return @{ ok = $false; error = 'OSFMount path is not configured' } }
  $osArgs = @('-d', '-m', ("{0}:" -f $letter))
  $r = Invoke-Osfmount $osArgs 120
  Write-HelperLog ('unmount {0}: -> rc={1}: {2}' -f $letter, $r.rc, ([string]$r.out))
  if ($r.rc -ne 0) {
    # Windows indexing/antivirus can briefly open a freshly formatted volume
    # even when no Tela render uses it.  The staging tree contains only copies
    # of model files plus our owner marker, so a forced dismount of this fixed
    # Tela volume is safe and avoids leaving RAM allocated after the working
    # set has already been released.  Try normal dismount first, then force.
    Start-Sleep -Milliseconds 800
    $forceArgs = @('-D', '-m', ("{0}:" -f $letter))
    $fr = Invoke-Osfmount $forceArgs 120
    Write-HelperLog ('force unmount {0}: -> rc={1}: {2}' -f $letter, $fr.rc, ([string]$fr.out))
    if ($fr.rc -ne 0) {
      return @{ ok = $false; error = ('OSFMount unmount failed (busy?): {0}' -f ([string]$r.out).Substring(0, [Math]::Min(300, ([string]$r.out).Length))) }
    }
  }
  return @{ ok = $true; mounted = $false }
}

$listener = $null
try {
  $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $Port)
  $listener.Start()
  Write-HelperLog ("helper starting on {0}:{1}" -f $HostAddr, $Port)
  while ($true) {
    $client = $null
    try {
      $client = $listener.AcceptTcpClient()
      $stream = $client.GetStream()
      $reader = New-Object System.IO.StreamReader($stream, (New-Object System.Text.UTF8Encoding($false)))
      $line = $reader.ReadLine()
      $resp = @{ ok = $false; error = 'bad request' }
      if ($line) {
        try { $req = $line | ConvertFrom-Json } catch { $req = $null }
        if (-not $req) {
          $resp = @{ ok = $false; error = 'invalid json' }
        } elseif ([string]$req.token -ne $Token) {
          $resp = @{ ok = $false; error = 'unauthorized' }
        } else {
          switch ([string]$req.op) {
            'status' { $resp = Get-HelperStatus }
            'mount' {
              $avoid = @()
              if ($req.avoid_letters) { $avoid = @($req.avoid_letters) }
              $resp = Mount-HelperRamdisk ([int64]$req.size_bytes) $avoid
            }
            'unmount' { $resp = Unmount-HelperRamdisk }
            default { $resp = @{ ok = $false; error = 'unknown op' } }
          }
        }
      }
      $json = ($resp | ConvertTo-Json -Compress -Depth 8) + "`n"
      $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($json)
      $stream.Write($bytes, 0, $bytes.Length)
      $stream.Flush()
    } catch {
      Write-HelperLog ('request error: ' + $_.Exception.Message)
    } finally {
      if ($client) {
        try { $client.Close() } catch { }
      }
    }
  }
} catch {
  Write-HelperLog ('listener error: ' + $_.Exception.Message)
  exit 4
} finally {
  if ($listener) {
    try { $listener.Stop() } catch { }
  }
}
