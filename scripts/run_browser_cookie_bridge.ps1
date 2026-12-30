[CmdletBinding(PositionalBinding = $false)]
param(
  [string]$Output = "cookies/ieee.json",
  [ValidateSet("auto", "chrome", "edge")]
  [string]$Browser = "auto",
  [int]$Port,
  [string]$ProfileDir,
  [string]$Python = "python",
  [switch]$NoNavigate,
  [switch]$Help,
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Extra
)

$root = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $root ".venv/Scripts/python.exe"
if (-not $PSBoundParameters.ContainsKey("Python") -and (Test-Path -LiteralPath $venv -PathType Leaf)) {
  $Python = $venv
}
Push-Location -LiteralPath $root
try {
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
  if ($Extra) { $arguments += $Extra }
  if (Test-Path -LiteralPath "./browser_cookie_bridge.py" -PathType Leaf) {
    & $Python "./browser_cookie_bridge.py" @arguments
  } elseif (Test-Path -LiteralPath "./browser_cookie_bridge.exe" -PathType Leaf) {
    & "./browser_cookie_bridge.exe" @arguments
  } else {
    Write-Error "Cannot find browser_cookie_bridge.py or browser_cookie_bridge.exe."
    exit 1
  }
  exit $LASTEXITCODE
} finally {
  Pop-Location
}
