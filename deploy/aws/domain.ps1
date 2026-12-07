<#
.SYNOPSIS
  Requests the free HTTPS certificate for your own domain and shows the DNS records to add.

.DESCRIPTION
  CloudFront only accepts certificates from AWS Certificate Manager in us-east-1 (N. Virginia),
  whatever region the rest of PitchFund runs in. This script:
    1. requests (or finds) a certificate for <domain> and www.<domain>, validated by DNS;
    2. prints the CNAME records that prove you own the domain: add them at your DNS provider
       (Namecheap: Domain List -> Manage -> Advanced DNS);
    3. waits until AWS has seen them and issued the certificate (usually 5-30 minutes);
    4. prints the deploy command that puts the domain on CloudFront.

      .\deploy\aws\domain.ps1 -DomainName pitchfund.online

  Run it again at any time: it reuses the certificate it requested before. Needs `aws login`.
  The certificate is free and AWS renews it automatically while the DNS records stay in place.
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][string]$DomainName,
  [string]$StackName = "pitchfund",
  [string]$Region = "ap-southeast-1",
  [int]$WaitMinutes = 45
)

$ErrorActionPreference = "Stop"
$CertRegion = "us-east-1"
$DomainName = $DomainName.Trim().ToLowerInvariant().TrimEnd(".")
$Www = "www.$DomainName"

function Fail([string]$text) { Write-Host ""; Write-Host "ERROR: $text" -ForegroundColor Red; exit 1 }
$AwsCli = (Get-Command aws -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $AwsCli) { Fail "The AWS CLI is not installed. Install AWS CLI v2, then run: aws login" }
$env:AWS_PAGER = ""

# Runs the AWS CLI in us-east-1 and returns its output; stops with the CLI's message on failure.
function Invoke-Acm {
  $ErrorActionPreference = "Continue"
  $errFile = [IO.Path]::GetTempFileName()
  try {
    $stdout = & $AwsCli @args --region $CertRegion 2> $errFile
    if ($LASTEXITCODE -ne 0) { throw ((Get-Content $errFile -Raw -ErrorAction SilentlyContinue) + "").Trim() }
    return ($stdout -join "`n").Trim()
  } finally {
    Remove-Item $errFile -Force -ErrorAction SilentlyContinue
  }
}

try { Invoke-Acm sts get-caller-identity --query Account --output text | Out-Null }
catch { Fail "The AWS CLI is not signed in. Run: aws login" }

Write-Host "==> Certificate for $DomainName and $Www (AWS Certificate Manager, $CertRegion)" -ForegroundColor Cyan
$arn = Invoke-Acm acm list-certificates --certificate-statuses PENDING_VALIDATION ISSUED `
  --query "CertificateSummaryList[?DomainName=='$DomainName'].CertificateArn | [0]" --output text
if (-not $arn -or $arn -eq "None") {
  $arn = Invoke-Acm acm request-certificate --domain-name $DomainName --subject-alternative-names $Www `
    --validation-method DNS --idempotency-token pitchfund --query CertificateArn --output text
  Write-Host "Requested a new certificate."
  Start-Sleep -Seconds 8  # ACM needs a moment before it shows the validation records
} else {
  Write-Host "Using the certificate requested earlier."
}
Write-Host "Certificate: $arn"

# The DNS records that prove ownership. Namecheap wants the Host without the domain itself.
$records = $null
for ($i = 0; $i -lt 10 -and -not $records; $i++) {
  $json = Invoke-Acm acm describe-certificate --certificate-arn $arn --query "Certificate.DomainValidationOptions" --output json
  $records = ($json | ConvertFrom-Json) | Where-Object { $_.ResourceRecord } | ForEach-Object { $_.ResourceRecord } |
    Sort-Object Name -Unique
  if (-not $records) { Start-Sleep -Seconds 5 }
}
if (-not $records) { Fail "AWS has not published the validation records yet. Run this script again in a minute." }

Write-Host ""
Write-Host "Add these records at your DNS provider (Namecheap: Advanced DNS -> Add new record):" -ForegroundColor Yellow
foreach ($r in $records) {
  $host_ = $r.Name.TrimEnd(".")
  if ($host_.EndsWith(".$DomainName")) { $host_ = $host_.Substring(0, $host_.Length - $DomainName.Length - 1) }
  Write-Host ("  Type: CNAME   Host: {0}" -f $host_)
  Write-Host ("               Value: {0}" -f $r.Value.TrimEnd("."))
}

Write-Host ""
Write-Host "Waiting for AWS to issue the certificate (checks every 30 seconds, up to $WaitMinutes minutes)..."
$deadline = (Get-Date).AddMinutes($WaitMinutes)
do {
  $status = Invoke-Acm acm describe-certificate --certificate-arn $arn --query Certificate.Status --output text
  if ($status -eq "ISSUED") { break }
  if ($status -notin @("PENDING_VALIDATION")) { Fail "The certificate is $status. Request a new one in the ACM console (us-east-1)." }
  Start-Sleep -Seconds 30
} while ((Get-Date) -lt $deadline)
if ($status -ne "ISSUED") {
  Fail "Still waiting for validation. Check the records above, then run this script again; it continues where it stopped."
}

Write-Host ""
Write-Host "Certificate issued." -ForegroundColor Green
Write-Host "Next: put the domain on CloudFront (keeps the server and its data):"
Write-Host "  .\deploy\aws\deploy.ps1 -CreateStack -SkipBuild -DomainName $DomainName -CertificateArn $arn"
Write-Host "Then point the domain at CloudFront (the deploy prints the CloudFront address):"
Write-Host "  ALIAS  Host: @    Value: <the CloudFront address, e.g. d123abc.cloudfront.net>"
Write-Host "  CNAME  Host: www  Value: <the same CloudFront address>"
