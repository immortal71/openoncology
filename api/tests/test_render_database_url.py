from config import Settings, sync_database_url


def test_render_postgres_url_uses_async_driver():
    settings = Settings(
        environment="test",
        database_url="postgresql://user:secret@database.internal:5432/openoncology",
    )

    assert settings.database_url == (
        "postgresql+asyncpg://user:secret@database.internal:5432/openoncology"
    )


def test_explicit_async_database_url_is_unchanged():
    settings = Settings(
        environment="test",
        database_url="postgresql+asyncpg://user:secret@database.internal:5432/openoncology",
    )

    assert settings.database_url.startswith("postgresql+asyncpg://")


NEON_URL = (
    "postgresql://user:secret@ep-x.ap-southeast-1.aws.neon.tech:5432/openoncology"
    "?sslmode=require&channel_binding=require"
)


def test_provider_sslmode_url_is_accepted_by_asyncpg():
    settings = Settings(environment="test", database_url=NEON_URL)

    assert settings.database_url == (
        "postgresql+asyncpg://user:secret@ep-x.ap-southeast-1.aws.neon.tech:5432/openoncology"
        "?ssl=require"
    )


def test_other_query_parameters_survive():
    settings = Settings(
        environment="test",
        database_url="postgres://u:p@h:5432/d?sslmode=verify-full&application_name=oo",
    )

    assert settings.database_url == "postgresql+asyncpg://u:p@h:5432/d?ssl=verify-full&application_name=oo"


def test_worker_url_goes_back_to_libpq_sslmode():
    settings = Settings(environment="test", database_url=NEON_URL)

    assert sync_database_url(settings.database_url) == (
        "postgresql+psycopg2://user:secret@ep-x.ap-southeast-1.aws.neon.tech:5432/openoncology"
        "?sslmode=require"
    )


def test_worker_url_without_query_and_sqlite_are_converted():
    assert sync_database_url("postgresql+asyncpg://u:p@h/d") == "postgresql+psycopg2://u:p@h/d"
    assert sync_database_url("sqlite+aiosqlite:///./dev.db") == "sqlite:///./dev.db"
