# PitchFund on AWS

The full step-by-step guide with screenshots is the **Setup and Deployment Guide** in the
project's `Report` folder next to the repository (Part 4). This page is the short version for someone who knows AWS.

## What gets created

```
Browser ──HTTPS──> CloudFront (free *.cloudfront.net address and certificate)
                      │  HTTP + secret header (X-PF-Origin-Verify)
                      ▼
                 EC2 (t3.small live; t3.micro is the cheapest), Ubuntu 24.04, Docker Compose
                   web (Caddy + Angular) :80 ──> backend (Flask API) + worker ──> db (PostgreSQL 17 + pgvector)
                      │ IAM role (no access keys)
                      ├── S3 bucket: uploads (versioned) + nightly database backups
                      ├── ECR: pitchfund/backend, pitchfund/web images
                      └── SSM Parameter Store /pitchfund/prod/*: settings and secrets
```

| File | Purpose |
|---|---|
| `pitchfund-stack.yaml` | CloudFormation template: every AWS resource above |
| `compose.yml` | The containers on the server (images from ECR, tuned for 1 GiB) |
| `deploy.ps1` | Laptop: build, push to ECR, ship `server/` and start the new version through Systems Manager |
| `set-secret.ps1` | Laptop: store one secret (API key, admin password) in Parameter Store, typed at a hidden prompt |
| `server/deploy.sh` | Server: Parameter Store -> `.env`, pull, back up the database, start, wait for `/api/ready`, install the backup timer |
| `server/backup.sh`, `restore.sh` | Server: database dump to S3 every night; restore from a dump |

## First deployment

```powershell
aws login                                                     # sign in the AWS CLI (browser)
.\deploy\aws\deploy.ps1 -CreateStack -Region ap-southeast-1   # creates the stack (or use the console)
.\deploy\aws\set-secret.ps1 -Name BOOTSTRAP_ADMIN_EMAIL -Plain
.\deploy\aws\set-secret.ps1 -Name BOOTSTRAP_ADMIN_PASSWORD
.\deploy\aws\set-secret.ps1 -Name GEMINI_API_KEY             # optional: the real Pitch Coach
.\deploy\aws\set-secret.ps1 -Name GROQ_API_KEY               # optional: the real AI Judge
.\deploy\aws\deploy.ps1                                       # build, push, start
```

`deploy.ps1` creates `SECRET_KEY` and `POSTGRES_PASSWORD` once and never changes them.

## Own domain (live: https://pitchfund.xyz)

```powershell
.\deploy\aws\domain.ps1 -DomainName pitchfund.xyz      # free certificate (us-east-1); add its 2 CNAME records
.\deploy\aws\deploy.ps1 -CreateStack -SkipBuild -DomainName pitchfund.xyz -CertificateArn <arn>
```

Then point the domain at CloudFront at the DNS provider: `ALIAS @` and `CNAME www` to the
CloudFront address that `deploy.ps1` prints. `www` redirects to the domain. The CloudFront
address itself stays open as a **backup address**: if the domain ever stops resolving, people
keep working there (each address has its own sign-in). `-DomainName "" -CertificateArn ""`
goes back to the CloudFront address only.

## Everyday tasks

| Task | Command |
|---|---|
| Deploy new code | `.\deploy\aws\deploy.ps1` |
| Apply a changed setting | `.\deploy\aws\set-secret.ps1 -Name X` then `.\deploy\aws\deploy.ps1 -SkipBuild` |
| Roll back | `.\deploy\aws\deploy.ps1 -SkipBuild -Tag <older tag>` (tags are listed in ECR) |
| Shell on the server | EC2 console -> instance -> Connect -> Session Manager, then `sudo -i; cd /opt/pitchfund` |
| Logs | `docker compose logs -f backend` (in that shell) |
| Backup now / restore | `server/backup.sh` / `server/restore.sh <key>` |
| Bigger server | `deploy.ps1 -CreateStack -InstanceType t3.medium`: this REPLACES the server (new empty disk), so back up first, add `-AllowServerReplacement`, then restore |
| Stop paying for it | Delete the stack. The S3 bucket is kept on purpose: empty and delete it by hand. |

## Scaling up later

The app is stateless apart from PostgreSQL and S3: rate limits, the email outbox and the job
queue live in the database, migrations take a database lock, and the images come from ECR.

1. **Bigger server:** `InstanceType=t3.medium` or larger.
2. **Managed database:** create Amazon RDS for PostgreSQL 17 (pgvector is available there).
   Connect as the RDS master user, because the first migration creates the `vector` extension
   and the `pitchfund_app` role. Restore a dump with `pg_restore`, set `DATABASE_URL` in
   Parameter Store and redeploy.
3. **Several API servers:** run the same images on ECS Fargate behind an Application Load
   Balancer, with CloudFront in front. Set `RUN_WORKER_IN_PROCESS=false` on the API service
   and run one worker service (`python -m app.worker`), and `RUN_MIGRATIONS=false` on all but one.
