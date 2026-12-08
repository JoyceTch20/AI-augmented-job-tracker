"""The published contract: every schema keeps a plain name (the web client is typed by it)."""

from careerpilot.main import create_app
from careerpilot.settings import Settings


def test_schema_names_do_not_collide() -> None:
    # Two models with the same class name in different modules get module-qualified names
    # ("careerpilot__jobs__api__router__RunOut"), which silently renames both in the client.
    settings = Settings(
        env="dev",
        database_url="postgresql+asyncpg://openapi@localhost/openapi",
        migration_database_url="postgresql+asyncpg://openapi@localhost/openapi",
    )
    names = create_app(settings).openapi()["components"]["schemas"]
    assert [n for n in names if n.startswith("careerpilot__")] == []
