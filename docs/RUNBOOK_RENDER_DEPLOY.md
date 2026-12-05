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
