param(
  [string]$Config = "config/batch_download.config.json",
  [string]$Python = "python",
  [switch]$Help
)

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Push-Location $root
$source = Join-Path $root "batch_download.py"
$binary = Join-Path $root "batch_download.exe"
if (Test-Path $source) {
  & $Python $source --config $Config $(if ($Help) { "--help" }) @args
} elseif (Test-Path $binary) {
  & $binary --config $Config $(if ($Help) { "--help" }) @args
} else {
  Write-Error "找不到 batch_download.py 或 batch_download.exe。"
  Pop-Location
  exit 1
}
$exitCode = $LASTEXITCODE
Pop-Location
exit $exitCode
