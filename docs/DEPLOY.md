# Deploying to AWS

The weather app runs on AWS from two CloudFormation stacks. This runbook covers what gets
created and why each control is there, then the commands in order. Each command gets one line on
what it does and its Azure counterpart.

## What gets created

```mermaid
flowchart LR
    user["Browser"] --> cf["CloudFront<br/>HTTPS, security headers"]
    cf -- "/ (static)" --> site["S3 site bucket<br/>private, OAC only"]
    cf -- "/v1/*" --> apigw["API Gateway HTTP API<br/>GET only, throttled"]
    apigw --> api["Lambda: API<br/>arm64 container"]
    api -- "weather, geocode" --> ext["weather.gov, Nominatim"]
    api -- "read scoreboard.json only" --> lake["S3 lake bucket<br/>SSE-KMS, versioned"]
    sched["EventBridge Scheduler<br/>:10 every hour"] --> pipe["Lambda: pipeline<br/>300 s timeout"]
    pipe -- "observations, forecasts" --> ext
    pipe -- "read and write lake/" --> lake
    kms["KMS key, rotated"] -.-> lake
    kms -.-> logs["CloudWatch Logs<br/>14 days"]
    api -.-> logs
    pipe -.-> logs
```

| Control | Where | Why |
| :-- | :-- | :-- |
| TLS only | both bucket policies deny `aws:SecureTransport=false`; CloudFront redirects to HTTPS; the API origin is HTTPS with TLS 1.2 | data in transit is always encrypted, even from inside the account |
| Encryption at rest with our own key | lake and log groups use a customer managed KMS key with yearly rotation; S3 Bucket Keys cut KMS calls | the key can be audited, rotated, or disabled independently of S3 |
| Least privilege | the API role may read one object (`lake/scoreboard.json`); the pipeline role may read and write `lake/*` and list only that prefix; KMS use only through S3 (`kms:ViaService`) | a bug or a compromised function cannot reach anything else |
| No public buckets | Block Public Access on both; the site bucket is readable only by this CloudFront distribution (Origin Access Control) | nothing is served except through the CDN and its headers |
| Recoverable writes | lake versioning; old versions expire after 30 days | a bad pipeline run can be rolled back object by object |
| Exact deploys | images pushed with immutable tags, deployed by `sha256` digest; scanned on push | the stack runs exactly the image that passed the gates |
| One pipeline at a time | the run times out at 300 s, the schedule fires every 3600 s, and the scheduler never retries; `RESERVE=true` adds reserved concurrency 1 once the account limit allows it | two scheduled runs can never write the lake at once |
| Throttling | HTTP API: 10 requests per second, burst 20 | a burst cannot run up cost or flood weather.gov |
| Privacy in logs | access logs and app logs record paths, never query strings | a search is the user's location |

Expected cost is about $1.50 a month, most of it the KMS key ($1). The pipeline's 720 runs a month
(about 15 s each at 1 GB) use under 3 percent of the Lambda free tier. Image storage is about
$0.40, and CloudFront, API Gateway, S3, and the scheduler stay in their free tiers at this traffic.

## Before the first deploy

- **Credentials.** `aws sts get-caller-identity` shows the account you are about to deploy into.
- **Gates.** `caffeinate -i make verify` and `caffeinate -i make image-smoke` pass, and the tree is
  committed (the image tag is the commit).
- **Templates.** `make lint-deploy` runs cfn-lint on both templates.
- **Streamlit.** This deploy pushes nothing to GitHub. When the rebuild is pushed later, the move
  to `legacy/` breaks the 2025 app on share.streamlit.io, so check it first.

## Deploy, in order

Run from the repository root. Each step prints what the next one needs.

### 1. Registry (once)

```bash
deploy/aws/deploy.sh registry
```

Creates the ECR repository: immutable tags, scan on push, keep the last 10 images, and a policy that
lets only this account's `weather-app-*` functions pull. Azure counterpart is Azure Container
Registry (ACR) from a Bicep file.

### 2. Image

```bash
deploy/aws/deploy.sh image
```

Logs Docker in to ECR with a 12-hour token, builds the arm64 image tagged with the commit, pushes
it, and saves the `repository@sha256:digest` for step 3. Azure counterpart is `az acr login`
then `docker push`, or `az acr build`.

### 3. App stack

```bash
deploy/aws/deploy.sh app
```

Creates or updates everything in the diagram, pinned to the digest from step 2. The first run takes
5 to 10 minutes, mostly CloudFront. Reserved concurrency is off by default, because a new account's
Lambda limit is 10 and AWS keeps all 10 unreserved. After raising the limit in Service Quotas,
`RESERVE=true deploy/aws/deploy.sh app` turns it on. Azure counterpart is `az deployment group create` with a Bicep file
(Container Apps or Functions, Storage with customer managed keys in Key Vault, Front Door).

### 4. Site

```bash
deploy/aws/deploy.sh site
```

Builds the static export in API mode, syncs it to the site bucket (hashed assets cached for a
year, everything else revalidated), and invalidates CloudFront. Azure counterpart is
`az storage blob sync` and `az afd endpoint purge`.

### 5. First pipeline run

```bash
deploy/aws/deploy.sh pipeline
```

Invokes the pipeline now instead of waiting for 10 minutes past the hour, and prints its summary
(`ok` should be 12). Azure counterpart is `az functionapp function invoke`, or triggering the Logic
App or timer by hand.

### 6. Smoke test

```bash
deploy/aws/deploy.sh smoke
```

Expects 200 from the site and `/v1/weather`, a green deep health check, and 200 from `/v1/scores`.
Then it loads the page in Chromium and WebKit, on a phone and a desktop, and fails unless the
forecast and the accuracy panel render with no page errors or CSP violations. Screenshots land in
`web/e2e/shots/live-*.png`. Until the first forecast hours are scored, the panel reads "Collecting".

## Updating

Commit, run the gates, then run steps 2 and 3 for code changes, or step 4 alone for web-only
changes. CloudFormation replaces only what changed. A new image digest updates both functions in
place.

## Rollback

- **Code.** Put an earlier digest in `deploy/aws/.image-uri` (`aws ecr describe-images
  --repository-name weather-app` lists them) and rerun step 3.
- **Lake data.** Restore an object's previous version within 30 days with `aws s3api
  list-object-versions` and `aws s3api copy-object`.
- **Pause the pipeline.** Rerun step 3 with `--parameter-overrides ScheduleState=DISABLED` added.

## Debugging in the cloud

The [debugging runbook](DEBUGGING.md) applies unchanged. Logs are in `/weather-app/api`,
`/weather-app/pipeline`, and `/weather-app/http-api`. To trace one request in CloudWatch Logs
Insights, select `/weather-app/api` and run the query below.

```text
fields @timestamp, outcome, host, path, status, ms
| filter request_id = "deploy-smoke"
| sort @timestamp asc
```

## Tear down

Delete the app stack, then the registry stack. Both buckets must be emptied first, including old
versions in the lake. The KMS key enters a 7 to 30 day pending deletion, and anything it encrypted
becomes unreadable after that.

## Cost gate

`tools/cost_gate.py` reads the templates in `deploy/aws` and fails when one adds a resource that
bills for existing (a KMS key, a NAT gateway, a database) or a log group with no retention period.
It runs in `make lint-deploy`, so `make verify` and CI enforce it, and in the commit hook after a
one-time `make hooks`. To accept a charge, add the resource to `deploy/aws/cost-approved.txt` with
the reason. The only approved charge today is the data key at $1 a month.
