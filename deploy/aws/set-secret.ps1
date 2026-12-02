<#
.SYNOPSIS
  Stores one PitchFund setting or secret in AWS Systems Manager Parameter Store.

.DESCRIPTION
  The value is typed (or pasted) at a hidden prompt, so it never appears on screen, in the
  command history or in any file of the project. Secrets are stored encrypted (SecureString).

      .\deploy\aws\set-secret.ps1 -Name GEMINI_API_KEY
      .\deploy\aws\set-secret.ps1 -Name GROQ_API_KEY
      .\deploy\aws\set-secret.ps1 -Name BOOTSTRAP_ADMIN_PASSWORD
      .\deploy\aws\set-secret.ps1 -Name BOOTSTRAP_ADMIN_EMAIL -Plain      (not a secret)
      .\deploy\aws\set-secret.ps1 -Name GEMINI_API_KEY -FromEnvFile       (copy it from pitchfund\.env)
      .\deploy\aws\set-secret.ps1 -Name OLD_SETTING -Delete

  Then run .\deploy\aws\deploy.ps1 -SkipBuild so the server picks up the change.
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][ValidatePattern("^[A-Z][A-Z0-9_]*$")][string]$Name,
  [string]$Region = "ap-southeast-1",
  [string]$Prefix = "/pitchfund/prod",
  [switch]$Plain,
  [switch]$FromEnvFile,
  [switch]$Delete
)
# 'Continue' because Windows PowerShell 5.1 treats a program's stderr output as an error;
# every call below checks the exit code itself.
$ErrorActionPreference = "Continue"
$full = "$Prefix/$Name"

if ($Delete) {
  & aws ssm delete-parameter --name $full --region $Region
  if ($LASTEXITCODE -eq 0) { Write-Host "Deleted $full." }
  exit $LASTEXITCODE
}

if ($FromEnvFile) {
  $envFile = Join-Path (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path ".env"
  $line = Get-Content $envFile | Where-Object { $_ -match "^\s*$Name\s*=" } | Select-Object -First 1
  if (-not $line) { Write-Host "$Name was not found in $envFile." -ForegroundColor Red; exit 1 }
  $value = ($line -replace "^\s*$Name\s*=\s*", "").Trim().Trim('"').Trim("'")
} else {
  function Read-Hidden([string]$prompt) {
    $secure = Read-Host -AsSecureString $prompt
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
  }
  $value = Read-Hidden "Value for $Name (hidden)"
  # Passwords are typed blind, so ask twice: a typo would lock the administrator out.
  if ($Name -match "PASSWORD") {
    $again = Read-Hidden "Type it again to confirm"
    if ($again -ne $value) { Write-Host "The two entries are different; nothing was stored. Please run it again." -ForegroundColor Red; exit 1 }
    # The administrator's password follows PitchFund's own password rule. Other passwords
    # (for example SMTP_PASSWORD, a Gmail App Password of 16 letters) are someone else's format.
    if ($Name -eq "BOOTSTRAP_ADMIN_PASSWORD" -and ($value.Length -lt 8 -or $value -notmatch "[A-Za-z]" -or $value -notmatch "[0-9]")) {
      Write-Host "Use at least 8 characters with letters and numbers; nothing was stored." -ForegroundColor Red; exit 1
    }
  }
}

if (-not $value) { Write-Host "The value is empty; nothing was stored." -ForegroundColor Red; exit 1 }
if ($value -match "['`r`n]") { Write-Host "The value may not contain a single quote or a line break." -ForegroundColor Red; exit 1 }

$type = "SecureString"
if ($Plain) { $type = "String" }
$file = [IO.Path]::GetTempFileName()
try {
  $body = @{ Name = $full; Value = $value; Type = $type; Overwrite = $true } | ConvertTo-Json -Compress
  [IO.File]::WriteAllText($file, $body, (New-Object Text.UTF8Encoding $false))
  & aws ssm put-parameter --cli-input-json "file://$file" --region $Region | Out-Null
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
  Remove-Item $file -Force -ErrorAction SilentlyContinue
  $value = $null
}
Write-Host "Stored $full ($type). Run .\deploy\aws\deploy.ps1 -SkipBuild to apply it." -ForegroundColor Green
