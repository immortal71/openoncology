# Laptop worker

Runs the heavy part of OpenOncology on your own Windows laptop: the genomic
task, which now includes annotation of unannotated VCFs, then the analysis and
notification tasks. The website stays on Vercel and the API stays on Render. The
laptop only makes outbound connections to the hosted database, Redis and object
storage, so it opens no ports and needs no tunnel.

```text
browser ──> Vercel (web) ──> Render (API) ──> Redis queue ──> laptop worker
                                  │                              │
                                  └──── Postgres + R2 storage ───┘
```

While the laptop is off, submissions wait in the queue as "queued" and are
processed when the worker starts. After six hours the stale sweeper marks a
stuck submission failed with a visible reason.

This is still a research pilot. It does not make the service suitable for
identifiable patient data. See OO-12 and OO-41 in `BACKLOG.md`.

## What it can and cannot process

| Input | Result |
|---|---|
| VCF already carrying `GENE=` and `HGVS_P=` in INFO | Used as submitted, with the existing notice that annotation was not performed here |
| VCF without annotation | Annotated with SnpEff on canonical transcripts, then analysed. The result records `annotation_source: snpeff:<database>:canonical` |
| FASTQ, BAM | Refused at upload when `INTAKE_VCF_ONLY=true`. Alignment and variant calling need the Nextflow stack, which this worker does not have |

SnpEff does not supply ClinVar IDs, so those stay empty. COSMIC IDs are kept
only when the submitted VCF already has them in the ID column.

## Requirements

- Windows 10 or 11, 8 GB RAM or more (SnpEff uses 4 GB by default; lower
  `SNPEFF_MEMORY` if needed), about 5 GB free disk.
- Java 21: `winget install EclipseAdoptium.Temurin.21.JRE`
- Python 3.12: `winget install Python.Python.3.12`

## Hosted services the worker must reach

The free Render setup keeps uploads on the API's own disk and runs tasks inside
the API. A separate worker needs shared versions of three things:

1. **Object storage.** Set up Cloudflare R2 as described in
   `docs/RUNBOOK_RENDER_DEPLOY.md`, "Durable storage and database (free)", and
   do the synthetic test upload it asks for. The laptop reads uploads from it.
2. **Postgres reachable from outside Render.** Render's free Postgres shows an
   "External Database URL", and Neon or Supabase also work. Paste the URL as the
   provider gives it.
3. **Redis reachable from outside Render.** Render Key Value exposes an external
   URL only for the IP addresses in its `ipAllowList`; the free blueprint sets
   that list empty, so add your laptop's public IP in the dashboard. Check in the
   Render dashboard that an external URL is offered on your plan. If it is not,
   use a free external Redis such as Upstash, keeping in mind that Celery polls
   the broker continuously and free command quotas can run out.

## Setup

1. From the repository root, run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\laptop\setup.ps1
   ```

   It downloads SnpEff and its GRCh38 database to `C:\openoncology-worker`,
   creates a virtual environment there, and copies `worker.env.example` to
   `deploy\laptop\worker.env`, which git ignores.
2. Fill in `deploy\laptop\worker.env`. Copy `SECRET_KEY`, `INVITE_CODES` and
   the storage values from the Render service, and use the external database
   and Redis URLs.
3. On Render, change the `openoncology-api` service's environment:

   | Variable | Value |
   |---|---|
   | `CELERY_INLINE` | `false` |
   | `STORAGE_BACKEND` | `s3`, with the R2 values |
   | `DATABASE_URL` | unchanged if it is Render's own Postgres |
   | `REDIS_URL` | the same Redis the laptop uses |
   | `INTAKE_VCF_ONLY` | `true` |

   Without `INTAKE_VCF_ONLY`, a queued deployment accepts FASTQ uploads that this
   worker cannot process.
4. Start the worker:

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\laptop\start-worker.ps1
   ```

## Check it

Submit, through the site, a synthetic VCF with no INFO annotation, for example
one line for KRAS G12C on GRCh38 (`12  25245350  .  C  A`, with a `GT:AD:DP`
sample column). The worker log should show SnpEff running, the submission should
reach complete, and the result's sample QC should show
`annotation_source: snpeff:GRCh38.p14:canonical`. Then submit a pre-annotated
sample from `samples/` and confirm it still shows the "annotation was not
performed" notice.

## Scientific review still needed

The transcript rule, the first SnpEff effect on a canonical transcript, decides
which protein change the evidence lookup sees. That is the same class of
decision as OO-21. Compare SnpEff's protein changes against the hard-benchmark
cases (OO-42) before relying on unannotated submissions.
