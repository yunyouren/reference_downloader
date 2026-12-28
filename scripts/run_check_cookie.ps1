param(
  [Parameter(Mandatory = $true)]
  [string]$Cookies,
  [string[]]$Doi,
  [string]$Python = "python"
)

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root
$arguments = @("check_cookie.py", "--cookies", $Cookies)
foreach ($item in $Doi) {
  $arguments += @("--doi", $item)
}
& $Python @arguments
exit $LASTEXITCODE
