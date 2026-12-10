<#
.SYNOPSIS
  Builds PitchFund, pushes the images to Amazon ECR and starts the new version on the AWS server.

.DESCRIPTION
  Run it from the pitchfund folder:
      .\deploy\aws\deploy.ps1                 build, push and deploy the current code
      .\deploy\aws\deploy.ps1 -CreateStack    first create (or update) the AWS resources too
      .\deploy\aws\deploy.ps1 -SkipBuild      redeploy the last version (after changing settings)

  -CreateStack on an existing stack previews the update first. When it would REPLACE the server
  (another -InstanceType, or a newer Ubuntu image), the server's disk and database would be lost,
  so the script stops; after a backup, run it with -AllowServerReplacement and then restore.
  A routine update keeps the server's current Ubuntu image; -UpgradeServerImage moves to the
  latest one (a replacement, so it also needs -AllowServerReplacement).

  Own domain (after deploy\aws\domain.ps1 has issued the certificate):
      .\deploy\aws\deploy.ps1 -CreateStack -DomainName pitchfund.online -CertificateArn arn:aws:acm:us-east-1:...

  Before the first run:
    1. Docker Desktop is running, and the AWS CLI v2 is signed in:  aws login
    2. The CloudFormation stack exists (AWS console, or -CreateStack).
    3. The first administrator is in Parameter Store (see set-secret.ps1):
         .\deploy\aws\set-secret.ps1 -Name BOOTSTRAP_ADMIN_EMAIL -Plain
         .\deploy\aws\set-secret.ps1 -Name BOOTSTRAP_ADMIN_PASSWORD
       and, for the real AI models, GEMINI_API_KEY and GROQ_API_KEY the same way.

  The script creates SECRET_KEY and POSTGRES_PASSWORD for you the first time and never changes
  them afterwards (the database keeps the password it was first started with).

  Works in Windows PowerShell 5.1 and in PowerShell 7 on Windows, macOS and Linux.
#>
[CmdletBinding()]
param(
  [string]$StackName = "pitchfund",
  [string]$Region = "ap-southeast-1",
  [switch]$CreateStack,
  [ValidateSet("t3.micro", "t3.small", "t3.medium", "t3a.micro", "t3a.small", "t3a.medium", "c7i-flex.large", "m7i-flex.large")]
  [string]$InstanceType = "t3.micro",
  [switch]$AllowServerReplacement,
  [switch]$UpgradeServerImage,
  [string]$DomainName,
  [string]$CertificateArn,
  [switch]$SkipBuild,
  [string]$Tag
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Template = Join-Path $PSScriptRoot "pitchfund-stack.yaml"

function Step([string]$text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Fail([string]$text) { Write-Host ""; Write-Host "ERROR: $text" -ForegroundColor Red; exit 1 }

# The AWS CLI program itself. (A function must never be called "aws": PowerShell prefers functions
# over programs, so it would call itself instead of the CLI.)
$AwsCli = (Get-Command aws -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
$env:AWS_PAGER = ""
# The AWS CLI is written in Python: make it print Unicode (e.g. arrows in Docker's output) on Windows.
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

# Runs the AWS CLI and returns its standard output as text; throws with the CLI's message on
# failure. Windows PowerShell 5.1 turns anything a program writes to stderr into an error
# record (fatal under 'Stop'), so stderr goes to a temporary file and the exit code decides.
function Invoke-Aws {
  $ErrorActionPreference = "Continue"
  $errFile = [IO.Path]::GetTempFileName()
  try {
    $stdout = & $AwsCli @args --region $Region 2> $errFile
    $code = $LASTEXITCODE
    $stderr = Get-Content $errFile -Raw -ErrorAction SilentlyContinue
  } finally {
    Remove-Item $errFile -Force -ErrorAction SilentlyContinue
  }
  if ($code -ne 0) { throw ("aws " + ($args -join " ") + " failed: " + $stderr) }
  return (($stdout | Out-String).Trim())
}

# Writes text as UTF-8 without a byte-order mark (the AWS CLI rejects JSON files that start with one).
function Write-Utf8([string]$path, [string]$text) {
  [IO.File]::WriteAllText($path, $text, (New-Object Text.UTF8Encoding $false))
}

# A long random secret using only URL-safe characters (safe inside a database URL and .env).
function New-Secret([int]$bytes = 48) {
  $buffer = New-Object byte[] $bytes
  $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
  $rng.GetBytes($buffer)
  return [Convert]::ToBase64String($buffer).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

function Put-Parameter([string]$name, [string]$value, [string]$type) {
  $file = [IO.Path]::GetTempFileName()
  try {
    $body = @{ Name = $name; Value = $value; Type = $type; Overwrite = $true } | ConvertTo-Json -Compress
    Write-Utf8 $file $body
    Invoke-Aws ssm put-parameter --cli-input-json "file://$file" | Out-Null
  } finally {
    Remove-Item $file -Force -ErrorAction SilentlyContinue
  }
}

function Test-Parameter([string]$name) {
  try { Invoke-Aws ssm get-parameter --name $name --query Parameter.Name --output text | Out-Null; return $true }
  catch { return $false }
}

# Runs a block that calls a program (docker, tar, ...) with its output shown, and stops with a
# clear message when the program fails. The block keeps every argument exactly as written.
function Run([string]$what, [scriptblock]$block) {
  $ErrorActionPreference = "Continue"
  & $block
  if ($LASTEXITCODE -ne 0) { Fail $what }
}

# ------------------------------------------------------------------------------- checks
Step "Checking the tools"
if (-not $AwsCli) { Fail "The AWS CLI is not installed. See the guide, section 'Install the tools'." }
if (-not $SkipBuild -and -not (Get-Command docker -ErrorAction SilentlyContinue)) { Fail "Docker is not installed." }
try { $who = Invoke-Aws sts get-caller-identity --query Arn --output text } catch { Fail "The AWS CLI is not signed in. Run:  aws login   and try again." }
Write-Host "Signed in to AWS as: $who"
if (-not $SkipBuild) {
  $ErrorActionPreference = "Continue"
  & docker info --format "{{.ServerVersion}}" > $null 2> $null
  $dockerOk = ($LASTEXITCODE -eq 0)
  $ErrorActionPreference = "Stop"
  if (-not $dockerOk) { Fail "Docker Desktop is not running. Start it, wait for the whale icon, and try again." }
}

# ------------------------------------------------------------------------------- stack
if ($CreateStack) {
  Step "Creating or updating the CloudFormation stack '$StackName' in $Region (5-10 minutes)"
  $prefixList = ""
  try {
    $prefixList = Invoke-Aws ec2 describe-managed-prefix-lists --filters "Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing" --query "PrefixLists[0].PrefixListId" --output text
    if ($prefixList -eq "None") { $prefixList = "" }
  } catch { $prefixList = "" }
  if ($prefixList) { Write-Host "Only CloudFront may reach the server (prefix list $prefixList)." }

  $exists = $true
  try { Invoke-Aws cloudformation describe-stacks --stack-name $StackName --query "Stacks[0].StackStatus" --output text | Out-Null }
  catch { $exists = $false }
  # An existing stack keeps its current server size unless -InstanceType is given on purpose
  # (parameters that are not passed keep their current values).
  $overrides = @("CloudFrontPrefixListId=$prefixList")
  if (-not $exists -or $PSBoundParameters.ContainsKey("InstanceType")) { $overrides += "InstanceType=$InstanceType" }
  if ($PSBoundParameters.ContainsKey("DomainName") -or $PSBoundParameters.ContainsKey("CertificateArn")) {
    if (-not ($DomainName -and $CertificateArn) -and ($DomainName -or $CertificateArn)) {
      Fail "Give both -DomainName and -CertificateArn (or both empty to go back to the CloudFront address)."
    }
    $overrides += "DomainName=$DomainName"
    $overrides += "CertificateArn=$CertificateArn"
  }
  # The template looks up the LATEST Ubuntu image; a newer one would replace the server (and
  # erase its disk). A routine update therefore pins the image the server already runs, kept
  # in its own parameter outside the app's settings path.
  if ($exists -and -not $UpgradeServerImage) {
    $serverId = Invoke-Aws cloudformation describe-stack-resource --stack-name $StackName --logical-resource-id Server `
      --query "StackResourceDetail.PhysicalResourceId" --output text
    $imageId = Invoke-Aws ec2 describe-instances --instance-ids $serverId --query "Reservations[0].Instances[0].ImageId" --output text
    if ($imageId -notmatch "^ami-[0-9a-f]+$") { Fail "Could not read the server's image ($imageId)." }
    $imageParam = "/$StackName/server-image-id"
    Invoke-Aws ssm put-parameter --name $imageParam --type String --data-type "aws:ec2:image" --value $imageId --overwrite | Out-Null
    $overrides += "LatestUbuntuAmi=$imageParam"
    Write-Host "Keeping the server's current image $imageId (use -UpgradeServerImage to move to the latest Ubuntu)."
  }

  if (-not $exists) {
    Run "The stack could not be created. Open CloudFormation -> $StackName -> Events to see why." {
      & $AwsCli cloudformation deploy --template-file $Template --stack-name $StackName --region $Region `
        --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --parameter-overrides @overrides
    }
  } else {
    # Preview the update as a change set first. Some changes (another instance size, a newer
    # Ubuntu image published since the last update) REPLACE the server, and the new server
    # starts with an empty disk: the database on it would be lost. Such an update only goes
    # ahead with -AllowServerReplacement, after a backup.
    try {
      $preview = Invoke-Aws cloudformation deploy --template-file $Template --stack-name $StackName `
        --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --no-execute-changeset --parameter-overrides @overrides
    } catch { Fail "The stack update could not be prepared: $($_.Exception.Message)" }
    $changeSet = [regex]::Match($preview, "arn:aws[\w-]*:cloudformation:\S+:changeSet/\S+").Value
    if (-not $changeSet) {
      Write-Host "The stack is already up to date."
    } else {
      $replaced = Invoke-Aws cloudformation describe-change-set --change-set-name $changeSet `
        --query "Changes[?ResourceChange.ResourceType=='AWS::EC2::Instance' && ResourceChange.Replacement!='False'].ResourceChange.LogicalResourceId" --output text
      if ($replaced -and $replaced -ne "None" -and -not $AllowServerReplacement) {
        Invoke-Aws cloudformation delete-change-set --change-set-name $changeSet | Out-Null
        Fail ("This update would REPLACE the server ($replaced), for example because of a new instance size or a " +
          "newer Ubuntu image. The new server starts with an empty disk, so the database would be lost. Nothing was " +
          "changed. To go ahead: make a backup (Session Manager: sudo /opt/pitchfund/server/backup.sh), run this again " +
          "with -AllowServerReplacement, then restore the backup with server/restore.sh. See the guide, section 4.15.")
      }
      if ($replaced -and $replaced -ne "None") { Write-Host "The server will be replaced (-AllowServerReplacement)." -ForegroundColor Yellow }
      Write-Host "Applying the change set..."
      Invoke-Aws cloudformation execute-change-set --change-set-name $changeSet | Out-Null
      Run "The stack update failed. Open CloudFormation -> $StackName -> Events to see why." {
        & $AwsCli cloudformation wait stack-update-complete --stack-name $StackName --region $Region
      }
    }
  }
}

Step "Reading the stack outputs"
try {
  $outputsJson = Invoke-Aws cloudformation describe-stacks --stack-name $StackName --query "Stacks[0].Outputs" --output json
} catch {
  Fail "Stack '$StackName' was not found in $Region. Create it first (console, or run with -CreateStack)."
}
$out = @{}
foreach ($o in ($outputsJson | ConvertFrom-Json)) { $out[$o.OutputKey] = $o.OutputValue }
$prefix = $out["ParameterPrefix"]
$bucket = $out["UploadsBucketName"]
$instance = $out["InstanceId"]
$siteUrl = $out["SiteUrl"]
$cloudFront = $out["CloudFrontDomain"]
$backendRepo = $out["BackendRepositoryUri"]
$webRepo = $out["WebRepositoryUri"]
$registry = $backendRepo.Split("/")[0]
Write-Host "Site:      $siteUrl"
Write-Host "Server:    $instance"
Write-Host "Settings:  $prefix (Parameter Store)"

# ------------------------------------------------------------------------------- secrets
Step "Checking the secrets in Parameter Store"
foreach ($name in @("SECRET_KEY", "POSTGRES_PASSWORD")) {
  if (Test-Parameter "$prefix/$name") {
    Write-Host "$name exists (kept as it is)."
  } else {
    Put-Parameter "$prefix/$name" (New-Secret) "SecureString"
    Write-Host "$name created (random, 64 characters)."
  }
}
$missing = @()
foreach ($name in @("BOOTSTRAP_ADMIN_EMAIL", "BOOTSTRAP_ADMIN_PASSWORD")) {
  if (-not (Test-Parameter "$prefix/$name")) { $missing += $name }
}
if ($missing.Count -gt 0) {
  Write-Host ("Not set: " + ($missing -join ", ") + ". On a NEW server nobody can sign in until the first administrator exists:") -ForegroundColor Yellow
  Write-Host "  .\deploy\aws\set-secret.ps1 -Name BOOTSTRAP_ADMIN_EMAIL -Plain" -ForegroundColor Yellow
  Write-Host "  .\deploy\aws\set-secret.ps1 -Name BOOTSTRAP_ADMIN_PASSWORD" -ForegroundColor Yellow
}
foreach ($name in @("GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")) {
  if (Test-Parameter "$prefix/$name") { Write-Host "$name is set." }
}

# ------------------------------------------------------------------------------- images
if ($SkipBuild) {
  if (-not $Tag) {
    try { $Tag = Invoke-Aws ssm get-parameter --name "$prefix/IMAGE_TAG" --query Parameter.Value --output text }
    catch { Fail "No earlier deployment was found. Run without -SkipBuild." }
  }
  Write-Host "Redeploying version $Tag."
} else {
  if (-not $Tag) {
    Push-Location $Root
    $ErrorActionPreference = "Continue"
    try {
      $sha = (& git rev-parse --short HEAD 2> $null)
      if ($LASTEXITCODE -ne 0 -or -not $sha) { $sha = "nogit" }
      $dirty = (& git status --porcelain 2> $null)
      $Tag = "$sha-" + (Get-Date -Format "yyyyMMdd-HHmm")
      if ($dirty) { Write-Host "Note: there are uncommitted changes; they are included in this build." -ForegroundColor Yellow }
    } finally {
      $ErrorActionPreference = "Stop"
      Pop-Location
    }
  }
  Step "Building the images (version $Tag). The first build takes 5-10 minutes."
  $backendDir = Join-Path $Root "backend"
  $frontendDir = Join-Path $Root "frontend"
  Run "The backend image did not build." { docker build --platform linux/amd64 -t "${backendRepo}:$Tag" $backendDir }
  Run "The web image did not build." { docker build --platform linux/amd64 -t "${webRepo}:$Tag" $frontendDir }

  Step "Uploading the images to Amazon ECR"
  # The registry password goes to docker through a temporary file, not a PowerShell pipe:
  # Windows PowerShell 5.1 appends a line break when it pipes text to a program, which breaks it.
  $password = Invoke-Aws ecr get-login-password
  $pwFile = [IO.Path]::GetTempFileName()
  $outFile = [IO.Path]::GetTempFileName()
  $errFile = [IO.Path]::GetTempFileName()
  try {
    Write-Utf8 $pwFile $password
    $login = Start-Process -FilePath "docker" -ArgumentList @("login", "--username", "AWS", "--password-stdin", $registry) `
      -RedirectStandardInput $pwFile -RedirectStandardOutput $outFile -RedirectStandardError $errFile `
      -NoNewWindow -Wait -PassThru
    $loginOk = ($login.ExitCode -eq 0)
    if (-not $loginOk) { Write-Host (Get-Content $errFile -Raw) -ForegroundColor Red }
  } finally {
    Remove-Item $pwFile, $outFile, $errFile -Force -ErrorAction SilentlyContinue
    $password = $null
  }
  if (-not $loginOk) { Fail "Could not log in to ECR." }
  Run "Could not upload the backend image." { docker push "${backendRepo}:$Tag" }
  Run "Could not upload the web image." { docker push "${webRepo}:$Tag" }
}

# ------------------------------------------------------------------------------- server files
Step "Uploading the server files"
$stage = Join-Path ([IO.Path]::GetTempPath()) ("pitchfund-bundle-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force (Join-Path $stage "server") | Out-Null
Copy-Item (Join-Path $PSScriptRoot "compose.yml") $stage
Copy-Item (Join-Path $PSScriptRoot "server\*") (Join-Path $stage "server")
$bundle = Join-Path ([IO.Path]::GetTempPath()) "pitchfund-bundle-$Tag.tar.gz"
Run "Could not pack the server files (tar)." { tar -czf $bundle -C $stage . }
$bundleKey = "deploy/bundle-$Tag.tar.gz"
Invoke-Aws s3 cp $bundle "s3://$bucket/$bundleKey" --only-show-errors | Out-Null
Remove-Item $stage -Recurse -Force
Remove-Item $bundle -Force

# ------------------------------------------------------------------------------- deploy
Step "Waiting for the server to be reachable through Systems Manager"
$online = $false
for ($i = 0; $i -lt 60; $i++) {
  $ping = ""
  try { $ping = Invoke-Aws ssm describe-instance-information --filters "Key=InstanceIds,Values=$instance" --query "InstanceInformationList[0].PingStatus" --output text } catch { $ping = "" }
  if ($ping -eq "Online") { $online = $true; break }
  Start-Sleep -Seconds 10
}
if (-not $online) { Fail "The server is not online in Systems Manager. Check EC2 -> Instances -> $instance (status checks)." }

$commands = @(
  "set -e",
  "export PATH=`$PATH:/snap/bin",
  # A new server is reachable through Systems Manager before its first-boot set-up has
  # installed the AWS CLI and Docker: say NOT_READY (the loop below waits and tries again).
  "if [ ! -f /opt/pitchfund/.bootstrapped ]; then echo 'NOT_READY: the server is still being prepared after its first boot.'; exit 3; fi",
  "aws s3 cp s3://$bucket/$bundleKey /tmp/pitchfund-bundle.tar.gz --region $Region --only-show-errors",
  "mkdir -p /opt/pitchfund",
  "tar -xzf /tmp/pitchfund-bundle.tar.gz -C /opt/pitchfund",
  "sed -i 's/\r$//' /opt/pitchfund/server/*.sh /opt/pitchfund/compose.yml",
  "chmod +x /opt/pitchfund/server/*.sh",
  "/opt/pitchfund/server/deploy.sh $Tag"
)
$request = @{
  DocumentName = "AWS-RunShellScript"
  InstanceIds = @($instance)
  Comment = "PitchFund deploy $Tag"
  TimeoutSeconds = 600
  Parameters = @{ commands = $commands; executionTimeout = @("1800") }
} | ConvertTo-Json -Depth 5
$requestFile = [IO.Path]::GetTempFileName()

$status = ""
for ($attempt = 1; $attempt -le 20; $attempt++) {
  Step "Starting version $Tag on the server (attempt $attempt)"
  Write-Utf8 $requestFile $request
  $commandId = Invoke-Aws ssm send-command --cli-input-json "file://$requestFile" --query Command.CommandId --output text
  do {
    Start-Sleep -Seconds 5
    try {
      $status = Invoke-Aws ssm get-command-invocation --command-id $commandId --instance-id $instance --query Status --output text
    } catch { $status = "Pending" }
  } while (@("Pending", "InProgress", "Delayed") -contains $status)
  $stdout = Invoke-Aws ssm get-command-invocation --command-id $commandId --instance-id $instance --query StandardOutputContent --output text
  $stderr = Invoke-Aws ssm get-command-invocation --command-id $commandId --instance-id $instance --query StandardErrorContent --output text
  Write-Host $stdout
  if ($status -eq "Success") { break }
  if ($stdout -match "NOT_READY") {
    Write-Host "The server is still installing Docker after its first boot. Waiting 30 seconds..."
    Start-Sleep -Seconds 30
    continue
  }
  Write-Host $stderr -ForegroundColor Red
  break
}
Remove-Item $requestFile -Force -ErrorAction SilentlyContinue
if ($status -ne "Success") { Fail "The deployment did not finish ($status). The lines above show why." }

Put-Parameter "$prefix/IMAGE_TAG" $Tag "String"

# ------------------------------------------------------------------------------- check
Step "Checking the public address"
$ok = $false
for ($i = 0; $i -lt 12; $i++) {
  try {
    $resp = Invoke-WebRequest -Uri "$siteUrl/api/ready" -UseBasicParsing -TimeoutSec 20
    if ($resp.StatusCode -eq 200) { $ok = $true; Write-Host $resp.Content; break }
  } catch { Start-Sleep -Seconds 10 }
}
if (-not $ok) { Write-Host "The site did not answer yet through CloudFront; try $siteUrl in a minute." -ForegroundColor Yellow }

Write-Host ""
Write-Host "PitchFund version $Tag is live at: $siteUrl" -ForegroundColor Green
if ($cloudFront -and $siteUrl -notlike "*$cloudFront*") {
  # Own domain: the DNS records that point it at CloudFront (they stay the same on every deploy).
  Write-Host "Your domain's DNS records (Namecheap: Advanced DNS) must point at CloudFront:"
  Write-Host "  ALIAS  Host: @    Value: $cloudFront"
  Write-Host "  CNAME  Host: www  Value: $cloudFront"
  Write-Host "Backup address (keeps working if the domain ever stops): https://$cloudFront" -ForegroundColor Green
}
