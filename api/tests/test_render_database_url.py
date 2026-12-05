from config import Settings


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
