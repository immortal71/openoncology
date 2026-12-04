# Runbook: hosted backend on Render (invite-only evaluation)

Connects the Vercel frontend at oncopurpose.com to a real API, workers,
Postgres, Redis and object storage. Defined in `render.yaml` at the repo root.

**Read before inviting anyone to upload real data.** This is research-use
software (`docs/ROADMAP_TO_CLINICAL_USE.md`). Three things are not yet true:

- A restore has never been exercised (`BACKLOG.md` OO-12). Uploaded files and
  results are not recoverable if the database or bucket is lost.
- Render does not sign a BAA on standard plans. Identifiable patient data needs
  a compliant host or a de-identification step before upload.
- Reviewers need documented permission to use each case. De-identify first
  where the permission does not cover identifiable data.

Invite-only access limits who can submit. It does not make the hosting
suitable for identifiable data.

## Known blocker: VCF annotation in production

`_run_nextflow_pipeline` only skips Nextflow for a VCF when
`ENVIRONMENT=development`. The API image has no Nextflow, so on this deployment
the genomic worker fails every submission at that step. Decide one of:

1. Run the real pipeline: a worker image with Nextflow, Conda and the
   OpenCRAVAT reference databases (multi-GB) on a larger instance.
2. Accept only pre-annotated VCFs behind an explicit setting, with the report
   stating that annotation was not performed here.

Option 2 changes what the evidence step sees, so it is recorded as a
decision in `BACKLOG.md` rather than made in this change.

## Steps

### 1. Object storage (Cloudflare R2 or any S3-compatible bucket)

Create three buckets named `openoncology-raw`, `openoncology-vcf`,
`openoncology-reports`, and an access key limited to them. Keep the endpoint
(`<account>.r2.cloudflarestorage.com`), access key and secret for step 3.

### 2. Create the Blueprint

Render dashboard → New → Blueprint → select `immortal71/openoncology`,
branch `main`. Render reads `render.yaml` and creates the database, Key Value
instance, API, four Celery workers and Celery Beat. Autodeploy is off, so every
release is a manual deploy.

### 3. Fill the values marked `sync: false`

In the `openoncology-shared` environment group:

| Key | Value |
| --- | --- |
| `INVITE_CODES` | Comma-separated codes, each 16+ characters. One per reviewer, so each gets a separate identity |
| `MINIO_ENDPOINT` | Bucket endpoint without `https://` |
| `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` | The key from step 1 |
| `SENTRY_DSN` | Optional, recommended |
| `ONCOKB_API_TOKEN` | Optional; without it the curated static table is used |

Generate codes with `python -c "import secrets; print(secrets.token_urlsafe(24))"`.
Revoke a reviewer by removing their code and redeploying; tokens already
issued last `INVITE_TOKEN_TTL_MINUTES` (480).

### 4. Point the frontend at it

In the Vercel project (Root Directory `web`) → Settings → Environment Variables:

- `NEXT_PUBLIC_API_URL` = the `openoncology-api` URL from Render
- `NEXT_PUBLIC_AUTH_MODE` = `invite`

Redeploy, since `NEXT_PUBLIC_*` values are fixed at build time. The submit page
then asks for the invite code before uploading.

### 5. Check it

```bash
curl -s https://<api>.onrender.com/ready
curl -s -X POST https://<api>.onrender.com/api/auth/invite \
  -H 'Content-Type: application/json' -d '{"code":"wrong"}'   # expect 401
```

Then submit a synthetic VCF from `samples/` through the site and watch the
worker logs.
