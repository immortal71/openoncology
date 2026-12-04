# Free synthetic VCF pilot

This isolated FastAPI service runs the repository's genomic VCF parser and
sample QC on two committed synthetic fixtures. It has no patient upload,
database, queue, object storage, Nextflow run or drug ranking. It is a technical
smoke check, not the OpenOncology case-processing backend.

The Render Blueprint in `render.yaml` creates one **Free** web service. Its
`onrender.com` URL exposes:

- `/health` — whether the pilot process is responding.
- `/pilot/cases` — the available synthetic case IDs.
- `/pilot/cases/kras-g12c` — one invented KRAS call parsed and QC checked.
- `/pilot/cases/no-calls` — an empty VCF with indeterminate QC.

The service does not accept files. Do not connect the public site's Submit flow
to it or describe its health check as proof that patient processing works.
The free instance may sleep and its local filesystem is ephemeral; the two
fixtures are part of the image and are read only.

Before deploying, run the direct fixture checks and Ruff. On Render, verify
both case responses, the unknown-case 404 and the absence of a submit route.
No paid resources or databases belong to this Blueprint.
