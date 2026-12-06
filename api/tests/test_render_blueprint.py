"""
Drift guards for the Render blueprints in deploy/render (full and free tiers).

The properties checked are absences and mismatches, which no positive test
notices: a queue nobody consumes (the failure that once left account-erasure
tasks sitting in Redis), a secret committed as a literal, or a public database.
"""
import ast
import re
from pathlib import Path

import pytest
import yaml

from config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
BLUEPRINT = REPO_ROOT / "deploy" / "render" / "full.yaml"
FREE_BLUEPRINT = REPO_ROOT / "deploy" / "render" / "free.yaml"
CELERY_APP = REPO_ROOT / "api" / "workers" / "__init__.py"

SECRET_KEYS = {
    "INVITE_CODES",
    "SECRET_KEY",
    "MINIO_ACCESS_KEY",
    "MINIO_SECRET_KEY",
    "ONCOKB_API_TOKEN",
    "RESEND_API_KEY",
    "SENTRY_DSN",
}


@pytest.fixture(scope="module")
def blueprint() -> dict:
    return yaml.safe_load(BLUEPRINT.read_text())


def _task_routes() -> dict[str, dict]:
    """Read from source: other test modules replace `workers.celery_app` with a mock."""
    tree = ast.parse(CELERY_APP.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "update"
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "conf"
        ):
            for kw in node.keywords:
                if kw.arg == "task_routes":
                    return ast.literal_eval(kw.value)
    raise AssertionError("no task_routes found in celery_app.conf.update(...)")


def _services(blueprint, kind):
    return [s for s in blueprint["services"] if s["type"] == kind]


def _group_env(blueprint) -> dict[str, dict]:
    (group,) = blueprint["envVarGroups"]
    return {e["key"]: e for e in group["envVars"]}


def test_every_routed_queue_has_a_consumer(blueprint):
    routed = {r["queue"] for r in _task_routes().values() if "queue" in r}
    consumed: set[str] = set()
    for worker in _services(blueprint, "worker"):
        match = re.search(r"\s-Q\s+(\S+)", worker.get("dockerCommand", ""))
        if match:
            consumed.update(match.group(1).split(","))
    assert routed, "no queues found in task_routes"
    assert routed <= consumed, f"queues with no consumer: {sorted(routed - consumed)}"


def test_beat_runs_exactly_once(blueprint):
    beats = [
        w for w in _services(blueprint, "worker") if " beat" in w.get("dockerCommand", "")
    ]
    assert len(beats) == 1


def test_secrets_are_never_literals(blueprint):
    env = _group_env(blueprint)
    for key in SECRET_KEYS:
        entry = env[key]
        assert "value" not in entry, f"{key} is committed as a literal"
        assert entry.get("sync") is False or entry.get("generateValue") is True


def test_hosted_mode_is_hardened_invite_only(blueprint):
    env = _group_env(blueprint)
    assert env["ENVIRONMENT"]["value"] == "production"
    assert env["AUTH_MODE"]["value"] == "invite"
    assert env["MINIO_SECURE"]["value"] == "true"


def test_cors_names_only_the_public_site(blueprint):
    origins = yaml.safe_load(_group_env(blueprint)["CORS_ALLOW_ORIGINS"]["value"])
    assert origins and all(o.startswith("https://") for o in origins)
    assert not any("localhost" in o or o == "*" for o in origins)


def test_data_stores_are_not_publicly_reachable(blueprint):
    for db in blueprint["databases"]:
        assert db["ipAllowList"] == []
    for kv in _services(blueprint, "keyvalue"):
        assert kv["ipAllowList"] == []


def test_every_app_service_gets_database_and_redis(blueprint):
    for svc in _services(blueprint, "web") + _services(blueprint, "worker"):
        keys = {e.get("key") for e in svc["envVars"]}
        assert {"DATABASE_URL", "REDIS_URL"} <= keys, svc["name"]
        assert {"fromGroup": "openoncology-shared"} in svc["envVars"], svc["name"]


def test_api_migrates_before_serving(blueprint):
    (api,) = _services(blueprint, "web")
    assert api["preDeployCommand"] == "alembic upgrade head"
    assert api["healthCheckPath"] == "/ready"


def test_render_postgres_url_is_made_async():
    for raw in ("postgres://u:p@h:5432/d", "postgresql://u:p@h:5432/d"):
        cfg = Settings(_env_file=None, environment="test", database_url=raw)
        assert cfg.database_url == "postgresql+asyncpg://u:p@h:5432/d"


def test_explicit_driver_is_left_alone():
    url = "postgresql+asyncpg://u:p@h:5432/d"
    assert Settings(_env_file=None, environment="test", database_url=url).database_url == url


@pytest.fixture(scope="module")
def free() -> dict:
    return yaml.safe_load(FREE_BLUEPRINT.read_text())


def _free_env(free) -> dict[str, dict]:
    (api,) = _services(free, "web")
    return {e["key"]: e for e in api["envVars"]}


def test_free_blueprint_has_no_paid_resource(free):
    plans = [s["plan"] for s in free["services"]] + [d["plan"] for d in free["databases"]]
    assert plans and set(plans) == {"free"}


def test_free_blueprint_is_one_web_service_with_no_workers(free):
    assert len(_services(free, "web")) == 1
    assert not _services(free, "worker")


def test_free_blueprint_migrates_at_start_because_free_has_no_predeploy(free):
    (api,) = _services(free, "web")
    assert "preDeployCommand" not in api
    command = api["dockerCommand"]
    script_name = command.split()[-1]
    script = (REPO_ROOT / "api" / script_name).read_text()
    assert script.index("alembic upgrade head") < script.index("uvicorn")


def test_free_blueprint_runs_tasks_inline_on_local_storage(free):
    env = _free_env(free)
    assert env["CELERY_INLINE"]["value"] == "true"
    assert env["STORAGE_BACKEND"]["value"] == "local"
    assert env["AUTH_MODE"]["value"] == "invite"
    assert env["ENVIRONMENT"]["value"] == "production"


def test_free_blueprint_secrets_are_generated_not_committed(free):
    env = _free_env(free)
    for key in ("INVITE_CODES", "SECRET_KEY"):
        assert env[key].get("generateValue") is True
        assert "value" not in env[key]


def test_free_blueprint_stamps_unannotated_acceptance_explicitly(free):
    assert _free_env(free)["ALLOW_PREANNOTATED_VCF"]["value"] == "true"


def test_free_blueprint_opens_intake_only_for_invited_reviewers(free):
    env = _free_env(free)
    assert env["CASE_UPLOAD_ENABLED"]["value"] == "true"
    assert env["AUTH_MODE"]["value"] == "invite"
    assert "generateValue" in env["INVITE_CODES"]


def test_free_blueprint_data_stores_are_private(free):
    for db in free["databases"]:
        assert db["ipAllowList"] == []
    for kv in _services(free, "keyvalue"):
        assert kv["ipAllowList"] == []


def test_free_blueprint_origins_are_only_the_public_site(free):
    origins = yaml.safe_load(_free_env(free)["CORS_ALLOW_ORIGINS"]["value"])
    assert origins and all(o.startswith("https://") for o in origins)


DURABLE_BEGIN = "# --- durable-free-variant: begin ---"
DURABLE_END = "# --- durable-free-variant: end ---"


def _durable_variant_env() -> dict[str, dict]:
    """The commented durable variant, uncommented and parsed as the envVars it would become."""
    text = FREE_BLUEPRINT.read_text()
    block = text[text.index(DURABLE_BEGIN) + len(DURABLE_BEGIN):text.index(DURABLE_END)]
    entries = [line[1:] for line in block.splitlines() if line.startswith("#      ")]
    parsed = yaml.safe_load("\n".join(entries))
    return {e["key"]: e for e in parsed}


def test_durable_variant_stays_commented_so_the_default_is_unchanged(free):
    assert _free_env(free)["STORAGE_BACKEND"]["value"] == "local"
    assert "fromDatabase" in _free_env(free)["DATABASE_URL"]


def test_durable_variant_uses_real_setting_names():
    fields = {name.upper() for name in Settings.model_fields}
    assert set(_durable_variant_env()) <= fields


def test_durable_variant_points_at_secure_s3():
    env = _durable_variant_env()
    assert env["STORAGE_BACKEND"]["value"] == "s3"
    assert env["MINIO_SECURE"]["value"] == "true"


def test_durable_variant_secrets_are_entered_in_the_dashboard():
    env = _durable_variant_env()
    for key in ("MINIO_ENDPOINT", "MINIO_ACCESS_KEY", "MINIO_SECRET_KEY", "DATABASE_URL"):
        assert env[key].get("sync") is False, key
        assert "value" not in env[key], f"{key} is committed as a literal"


def test_durable_variant_adds_no_paid_resource():
    text = FREE_BLUEPRINT.read_text()
    plans = re.findall(r"plan:\s*(\S+)", text)
    assert plans and set(plans) == {"free"}


def test_documented_external_postgres_url_reaches_asyncpg_with_ssl():
    url = "postgresql://u:p@ep-x.ap-southeast-1.aws.neon.tech:5432/d?sslmode=require&channel_binding=require"
    rendered = Settings(_env_file=None, environment="test", database_url=url).database_url
    assert rendered == "postgresql+asyncpg://u:p@ep-x.ap-southeast-1.aws.neon.tech:5432/d?ssl=require"


def test_runbook_documents_the_durable_variant():
    runbook = (REPO_ROOT / "docs" / "RUNBOOK_RENDER_DEPLOY.md").read_text(encoding="utf-8")
    section = runbook[runbook.index("## Durable storage and database (free)"):]
    for key in _durable_variant_env():
        if not key.startswith("BUCKET_"):
            assert f"`{key}`" in section, key
    assert "sslmode=require" in section
    assert "sync_database_url" in section
