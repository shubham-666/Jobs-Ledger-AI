# Cloud Provider Selection & Cost Comparison (Section 26)

> **Note**: No paid cloud infrastructure has been provisioned. All monthly figures below are **engineering estimates** based on typical public pricing tiers and must be verified against live provider calculators before provisioning.

## Viable Options Evaluated

| Criterion | Option 1: Vercel (Frontend) + Render/Railway (API/Worker/PG) | Option 2: Google Cloud (Cloud Run + Cloud SQL + GCS) | Option 3: AWS (ECS Fargate + RDS Postgres + S3) |
|---|---|---|---|
| **Persistent Workers** | Supported (Render Background Workers) | Supported (Cloud Run Jobs / GKE / Compute) | Native (ECS Fargate services) |
| **PostgreSQL + Backups** | Managed Postgres (automated daily backups) | Cloud SQL for PostgreSQL (PITR) | Amazon RDS PostgreSQL (PITR) |
| **Object Storage** | S3-compatible (Cloudflare R2 / AWS S3) | Google Cloud Storage (GCS) | Amazon S3 |
| **Secrets Management** | Platform Env / Vault | Secret Manager | AWS Secrets Manager |
| **India / Asia Availability** | Singapore / Mumbai (via R2/Vercel Edge) | `asia-south1` (Mumbai) | `ap-south-1` (Mumbai) |
| **Observability** | Logs + OpenTelemetry export | Cloud Logging / Trace | CloudWatch / X-Ray |

## Estimated Monthly Costs (USD — Engineering Estimates, Not Verified Live Quotes)

| Usage Tier | Option 1 (Vercel + Render + R2) | Option 2 (GCP Cloud Run + Cloud SQL) | Option 3 (AWS ECS + RDS + S3) |
|---|---|---|---|
| **Development** | ~\$0 – \$15 / mo | ~\$10 – \$25 / mo | ~\$15 – \$30 / mo |
| **Low-Volume Production** | ~\$25 – \$45 / mo | ~\$35 – \$65 / mo | ~\$45 – \$80 / mo |
| **Moderate Usage** | ~\$75 – \$140 / mo | ~\$100 – \$180 / mo | ~\$120 – \$220 / mo |
| **High-Volume Usage** | ~\$250 – \$500+ / mo | ~\$300 – \$600+ / mo | ~\$350 – \$700+ / mo |

## Recommendation
**Option 1 (Vercel for Next.js Frontend + Managed Container/Worker Host with Managed PostgreSQL + S3/R2)** for fastest time-to-production and lowest fixed overhead, or **Option 2 (GCP `asia-south1`)** if single-vendor IAM, KMS, and Mumbai data residency are prioritized. Requires explicit user approval before creating any billable resources.
