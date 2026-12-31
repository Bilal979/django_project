#!/usr/bin/env python
"""Django's command-line utility for the HubSpot Deals ETL service."""

import os
import sys


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hubspot_deals_etl.settings")
    # Ensure tests always use SQLite so no MySQL server is required.
    if "test" in sys.argv:
        os.environ.setdefault("DB_ENGINE", "sqlite")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Ensure it is installed and available on "
            "your PYTHONPATH environment variable, and that your virtual "
            "environment is activated."
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
