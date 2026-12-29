param(
  [string]$Output = "cookies/ieee.json",
  [ValidateSet("auto", "chrome", "edge")]
  [string]$Browser = "auto",
  [int]$Port,
  [string]$ProfileDir,
  [string]$Python = "python",
  [switch]$NoNavigate,
  [switch]$Help
)

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Push-Location $root

$arguments = @("--output", $Output, "--browser", $Browser)
if ($PSBoundParameters.ContainsKey("Port")) {
  $arguments += @("--port", $Port)
}
if ($PSBoundParameters.ContainsKey("ProfileDir")) {
  $arguments += @("--profile-dir", $ProfileDir)
}
if ($NoNavigate) {
  $arguments += "--no-navigate"
}
if ($Help) {
  $arguments += "--help"
}
$arguments += $args

$source = Join-Path $root "browser_cookie_bridge.py"
$binary = Join-Path $root "browser_cookie_bridge.exe"
if (Test-Path $source) {
  & $Python $source @arguments
} elseif (Test-Path $binary) {
  & $binary @arguments
} else {
  Write-Error "找不到 browser_cookie_bridge.py 或 browser_cookie_bridge.exe。"
  Pop-Location
  exit 1
}
$exitCode = $LASTEXITCODE
Pop-Location
exit $exitCode
\n