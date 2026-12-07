"""Print the OpenAPI document (committed to packages/api-contract; CI checks for drift)."""

import json
import sys

from careerpilot.main import create_app
from careerpilot.settings import Settings


def main() -> None:
    # Placeholder URLs: building the schema never connects to the database.
    settings = Settings(
        env="dev",
        database_url="postgresql+asyncpg://openapi@localhost/openapi",
        migration_database_url="postgresql+asyncpg://openapi@localhost/openapi",
        log_json=True,
    )
    json.dump(create_app(settings).openapi(), sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
