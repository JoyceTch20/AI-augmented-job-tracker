from sqlalchemy.engine import make_url


def libpq_url(sqlalchemy_url: str) -> str:
    """Convert a SQLAlchemy URL (postgresql+asyncpg://...) to a libpq URI for psycopg."""
    return (
        make_url(sqlalchemy_url).set(drivername="postgresql").render_as_string(hide_password=False)
    )
