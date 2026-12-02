<#
.SYNOPSIS
  Runs the whole TST101 journey (the end-to-end test) against a PitchFund site.

.DESCRIPTION
  Asks for the site address, the administrator's email and password (typed hidden), then runs
  the Playwright test in the Chrome already installed on this computer. The test creates real
  accounts and a real campaign on that site, so use it on a test server or before a class starts.

      cd e2e
      powershell -ExecutionPolicy Bypass -File .\run.ps1
      powershell -ExecutionPolicy Bypass -File .\run.ps1 -Headed     (watch the browser)
#>
[CmdletBinding()]
param([switch]$Headed)

$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
if (-not (Test-Path "node_modules")) { npm ci }

$url = Read-Host "Site address (Enter for http://localhost:3000)"
if (-not $url) { $url = "http://localhost:3000" }
$email = Read-Host "Administrator email (Enter for admin@apu.edu.my)"
if (-not $email) { $email = "admin@apu.edu.my" }
$secure = Read-Host -AsSecureString "Administrator password (hidden)"
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
  $env:PF_ADMIN_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
} finally {
  [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
}
$env:PF_BASE_URL = $url.TrimEnd("/")
$env:PF_ADMIN_EMAIL = $email
if ($Headed) { $env:PF_HEADED = "1" }

try {
  npx playwright test
  $code = $LASTEXITCODE
} finally {
  Remove-Item Env:\PF_ADMIN_PASSWORD -ErrorAction SilentlyContinue
}
Write-Host ""
if ($code -eq 0) { Write-Host "PASSED. Report: npx playwright show-report" -ForegroundColor Green }
else { Write-Host "FAILED. Open the report with: npx playwright show-report" -ForegroundColor Red }
exit $code
