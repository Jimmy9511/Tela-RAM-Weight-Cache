param(
  [string]$StudioRoot = "",
  [switch]$Uninstall,
  [switch]$WithTests,
  [switch]$DryRun
)
# ASCII-only on purpose (Windows PowerShell 5.1 reads BOM-less UTF-8 as ANSI).
$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $StudioRoot) { $StudioRoot = $env:TELA_ROOT }
if (-not $StudioRoot) { $StudioRoot = (Get-Location).Path }
if (-not (Test-Path -LiteralPath (Join-Path $StudioRoot "studio\app.py"))) {
  Write-Host "ERROR: studio\app.py not found under $StudioRoot"
  Write-Host "Pass -StudioRoot <path-to-Tela-H3-Studio> (or set TELA_ROOT)."
  exit 2
}
$Py = Join-Path $StudioRoot "python_embeded\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Py)) { $Py = "python" }
$InstallerArgs = @((Join-Path $Here "installer\install.py"), "--studio-root", $StudioRoot)
if ($Uninstall) { $InstallerArgs += "--uninstall" }
if ($WithTests) { $InstallerArgs += "--with-tests" }
if ($DryRun) { $InstallerArgs += "--dry-run" }
& $Py @InstallerArgs
exit $LASTEXITCODE
