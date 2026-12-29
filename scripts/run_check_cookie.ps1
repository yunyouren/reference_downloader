param(
  [Parameter(Mandatory = $true)]
  [string]$Cookies,
  [string[]]$Doi,
  [string]$Python = "python",
  [switch]$Help
)

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Push-Location $root
$arguments = @("--cookies", $Cookies)
foreach ($item in $Doi) {
  $arguments += @("--doi", $item)
}
if ($Help) {
  $arguments += "--help"
}
$source = Join-Path $root "check_cookie.py"
$binary = Join-Path $root "check_cookie.exe"
if (Test-Path $source) {
  & $Python $source @arguments
} elseif (Test-Path $binary) {
  & $binary @arguments
} else {
  Write-Error "找不到 check_cookie.py 或 check_cookie.exe。"
  Pop-Location
  exit 1
}
$exitCode = $LASTEXITCODE
Pop-Location
exit $exitCode
