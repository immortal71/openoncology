"""
Drift guards for render.yaml, the hosted-evaluation blueprint.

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
BLUEPRINT = REPO_ROOT / "render.yaml"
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
