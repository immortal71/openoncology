# Runbook: hosted backend on Render (invite-only evaluation)

Connects the Vercel frontend at oncopurpose.com to a real API. Two Blueprints:

| File | Cost | What it runs |
| --- | --- | --- |
| `deploy/render/free.yaml` | Free | One web service. Celery tasks run inline, uploads sit on temporary disk, Render free Postgres and Key Value |
| `deploy/render/full.yaml` | Paid | API, four Celery workers, Celery Beat, Postgres, Key Value, S3-compatible storage |

Start with the free one. Choose the Blueprint file path in Render when creating it.

**Read before inviting anyone to upload real data.** This is research-use
software (`docs/ROADMAP_TO_CLINICAL_USE.md`). Three things are not yet true:

- A restore has never been exercised (`BACKLOG.md` OO-12). On the free tier,
  Render deletes the database 30 days after creation.
- Render does not sign a BAA on standard plans. Identifiable patient data needs
  a compliant host or a de-identification step before upload.
- Reviewers need documented permission to use each case. De-identify first
  where the permission does not cover identifiable data.

Invite-only access limits who can submit. It does not make the hosting
suitable for identifiable data.

## What the free tier does and does not do

- **Pre-annotated VCFs only.** There is no annotation toolchain on the host
  (`ALLOW_PREANNOTATED_VCF=true`). A VCF must carry `GENE` and `HGVS` in INFO;
  one with variant records and no `GENE` fails the submission visibly. Every
  result carries the warning that annotation was not performed by OpenOncology.
  FASTQ and BAM uploads need the full pipeline (OO-41) and will fail.
- **One case at a time.** Processing runs inside the upload request (about 20 s
  for a small VCF), so the frontend's upload timeout matters.
- **Sleeps after 15 minutes idle.** The first request afterwards takes about a minute.
- **Uploaded files are not kept.** They live on temporary disk and are gone after
  a restart. Results and mutations persist in Postgres.
- **No scheduled jobs.** Retention enforcement and the stale-submission sweep
  (Celery Beat) do not run.

## Steps (free)

1. Render dashboard → New → Blueprint → select `immortal71/openoncology`, branch
   `main`, Blueprint file path `deploy/render/free.yaml`.
2. Apply. Render generates `SECRET_KEY` and `INVITE_CODES` itself. Read the
   invite code from the `openoncology-api` service's Environment tab and share it
   with reviewers. To use several codes, replace the value with a comma-separated
   list, each 16+ characters, one per reviewer.

   For a temporary six-digit access code, set `INVITE_SHORT_CODE` to six ASCII
   digits and `INVITE_SHORT_CODE_EXPIRES_AT` to a Unix timestamp, then redeploy.
   The short code uses the first long invite code's identity, so it sees that
   reviewer's existing cases. Redis permits at most 20 short-code attempts in
   total before expiry. The long invite code remains available if the short
   code expires or is locked. Never commit either code to Git.
3. In Vercel (Root Directory `web`) → Environment Variables:
   - `NEXT_PUBLIC_API_URL` = the `openoncology-api` URL from Render
   - `NEXT_PUBLIC_AUTH_MODE` = `invite`

   Redeploy, since `NEXT_PUBLIC_*` values are fixed at build time.
4. Check it:

```bash
curl -s https://<api>.onrender.com/ready
curl -s -X POST https://<api>.onrender.com/api/auth/invite \
  -H 'Content-Type: application/json' -d '{"code":"wrong"}'   # expect 401
```

Then submit a synthetic annotated VCF from `samples/` through the site.

## Case intake switch

Production refuses every upload with `503 Case intake is not enabled for this
deployment` unless `CASE_UPLOAD_ENABLED=true`. The free Blueprint sets it to
`true` because the deployment is invite-only: `AUTH_MODE=invite` means nobody
reaches `/api/submit/` without a code you issued. Set it to `false` in the
Render Environment tab and redeploy to close intake immediately without
touching codes.

Leave it on only while the invite list is small and every reviewer has agreed
to use synthetic or consented data. The deployment has no backup of patient
data (OO-12), no annotation outside submitted VCFs (OO-41) and no BAA.

## One invite code per reviewer

Give each reviewer their own code, so their cases stay separate and one person
can be revoked without affecting the others.

1. Generate one code per reviewer on your own machine:

   ```bash
   openssl rand -base64 24
   ```

   That gives 32 characters, above the 16-character minimum. Keep a private note
   of which code belongs to which reviewer, outside this repository.
2. In Render → `openoncology-api` → Environment, set `INVITE_CODES` to the codes
   joined with commas, with no spaces and no duplicates:
   `<code-for-reviewer-a>,<code-for-reviewer-b>`. Save, and let the service
   redeploy.
3. Send each reviewer only their own code, over a private channel.

To revoke a reviewer, delete their code from `INVITE_CODES` and save. The code
stops logging in after the redeploy. A token issued before revocation keeps
working until it expires (`INVITE_TOKEN_TTL_MINUTES`, 480 by default). To cut
everyone off immediately, rotate `SECRET_KEY` as well, which invalidates every
outstanding invite token.

Results are isolated per code. Each code maps to its own identity, a hash of the
code, and the status, results, PDF and dashboard routes only return submissions
owned by the caller's identity. Another reviewer's submission id returns 404.
`api/tests/test_invite_auth.py` checks this with real invite tokens. Two
consequences follow:

- Re-adding a revoked code restores that reviewer's earlier cases, because the
  identity is derived from the code.
- `INVITE_SHORT_CODE` signs in as the first code in `INVITE_CODES`. Anyone using
  the short code shares that reviewer's cases, so give the first slot to a
  maintainer rather than an outside reviewer.

Never commit a real code to Git, paste one into an issue or PR, or put one in a
Blueprint file.

## Full stack (paid)

Use `deploy/render/full.yaml`. Create three S3-compatible buckets
(`openoncology-raw`, `openoncology-vcf`, `openoncology-reports`; Cloudflare R2 works) and
fill the values marked `sync: false` in the `openoncology-shared` group:
`INVITE_CODES`, `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, and
optionally `SENTRY_DSN` and `ONCOKB_API_TOKEN`. This variant still has no
annotation toolchain, so it carries the same VCF limitation until OO-41 is done.
Revoke a reviewer by removing their code and redeploying; issued tokens last
`INVITE_TOKEN_TTL_MINUTES` (480).

## Durable storage and database (free)

The default free Blueprint loses uploaded files on every restart, and Render
deletes its free Postgres 30 days after creation. Both can be replaced by free
external services without paying for anything on Render. The commented
`durable-free-variant` block at the end of `deploy/render/free.yaml` lists the
exact entries. Only storage and the database move; the web service and Key
Value stay as they are.

### Uploads: a free S3-compatible bucket (Cloudflare R2)

The app reads these settings (`api/config.py`, used by `api/services/storage.py`):

| Variable | Value for R2 |
| --- | --- |
| `STORAGE_BACKEND` | `s3` |
| `MINIO_ENDPOINT` | `<account-id>.r2.cloudflarestorage.com`, host only, no `https://` (the client adds the scheme) |
| `MINIO_SECURE` | `true` |
| `MINIO_ACCESS_KEY` | the R2 API token's Access Key ID (`sync: false`) |
| `MINIO_SECRET_KEY` | the R2 API token's Secret Access Key (`sync: false`) |
| `BUCKET_RAW`, `BUCKET_VCF`, `BUCKET_REPORTS` | defaults `openoncology-raw`, `openoncology-vcf`, `openoncology-reports` |

Steps:

1. Cloudflare dashboard → R2 → create the three buckets above. Create them by
   hand: the app calls `CreateBucket` only when `HeadBucket` fails, and a token
   scoped to objects cannot create buckets.
2. R2 → Manage API tokens → create a token with Object Read & Write, limited to
   those three buckets. Copy the Access Key ID and Secret Access Key; they are
   shown only once.
3. In Render, set the variables in the table on `openoncology-api` and redeploy.

There is no region setting. The client is built with region `us-east-1`, which
R2 treats as an alias for its `auto` region, so nothing needs changing. A
provider that insists on a different region will not work without a code change.

Not yet verified against R2: uploads are sent with
`ServerSideEncryption="AES256"`, and Cloudflare's S3 compatibility table lists
that header as not implemented (R2 encrypts every object at rest regardless).
Before inviting anyone, upload one synthetic VCF from `samples/` and confirm
the object appears in `openoncology-vcf`. If the upload fails on that header,
stay on `STORAGE_BACKEND=local` and record it in `BACKLOG.md`; do not edit the
storage service during a deploy.

R2 free tier, per Cloudflare's pricing page at the time of writing: 10 GB-month
of Standard storage, 1 million Class A and 10 million Class B operations a
month, and no egress fees. Enabling R2 asks for a payment method even on the
free tier, and usage past those limits is billed. A pilot with a handful of
reviewers stays far below them, but watch the R2 usage page during the pilot.

`MINIO_SECRET_KEY` must be set: with `ENVIRONMENT=production` and
`STORAGE_BACKEND=s3`, the app refuses to start while it is the default.

### Database: a free external Postgres (Neon or Supabase)

The app reads one variable, `DATABASE_URL`. A plain `postgres://` or
`postgresql://` URL is rewritten to `postgresql+asyncpg://` at start-up
(`_use_asyncpg_driver` in `api/config.py`), and `api/start_render.sh` runs
`alembic upgrade head` with the same URL before starting the server.

**Paste the provider's URL as-is.** Both providers hand out URLs ending in
`?sslmode=require`, and Neon adds `&channel_binding=require`:

```text
postgresql://user:password@host:5432/dbname?sslmode=require&channel_binding=require
```

asyncpg, which the API uses, rejects libpq's `sslmode` and `channel_binding`,
so `api/config.py` rewrites `sslmode` to asyncpg's `ssl` with the same mode and
drops `channel_binding`. The Celery workers use psycopg2, which goes through
libpq and rejects `ssl`, so `sync_database_url` turns it back into `sslmode`
for them. Do not hand-edit the query to `?ssl=require`: the API would start,
but every worker job would fail to connect. `sslmode=require` encrypts the
connection without verifying the server certificate. Enter the URL in the
Render dashboard as a `sync: false` value; never commit it.

**Neon.** Create the project in AWS Singapore, next to the Render service. Use
the **direct** connection string, not the one with `-pooler` in the host: the
pooled endpoint runs PgBouncer in transaction mode, which breaks asyncpg's
prepared statements. At the time of writing the free plan gives about 0.5 GB of
storage per project and a monthly compute allowance, and compute scales to zero
after 5 minutes idle, so the first query after a pause is slower. Data is kept
while the project exists; there is no 30-day deletion.

**Supabase.** Project Settings → Database → Connection string. The direct host
(`db.<ref>.supabase.co`) is IPv6-only on the free plan and Render connects over
IPv4, so use the **Session pooler** URL (port 5432 on `*.pooler.supabase.com`,
user `postgres.<ref>`). Do not use the Transaction pooler on port 6543, for the
same prepared-statement reason. At the time of writing the free plan gives
500 MB of database storage and pauses a project after a week without activity;
a paused project must be restored from the Supabase dashboard before the API
can start again. The session pooler's connection limit on the smallest compute
is below the API's default pool (20 plus 10 overflow). One free instance
processing one case at a time does not approach it, but several instances
sharing the database would.

Neither free plan includes point-in-time recovery or a tested restore, so OO-12
still applies: an external database survives Render's 30-day deletion, not
data loss. Check each provider's current pricing page before relying on any
figure here.

### Switching an existing free deployment

1. Create the buckets, token and database above.
2. On `openoncology-api` → Environment: set `STORAGE_BACKEND=s3` and the
   `MINIO_*` values, then replace `DATABASE_URL` (it is linked to the Render
   database; remove the link and enter the external URL).
3. Redeploy. `alembic upgrade head` creates the schema in the new database at
   start-up. Cases in the Render database are not copied; reviewers start fresh
   unless you `pg_dump` and restore them yourself.
4. Run the checks in step 4 of "Steps (free)", submit one synthetic VCF, confirm
   the object is in R2, then restart the service and confirm the case is still
   listed.
5. Delete the unused `openoncology-db` from Render once nothing points at it.
