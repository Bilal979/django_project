"""WSGI config for the HubSpot Deals ETL service."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hubspot_deals_etl.settings")

application = get_wsgi_application()
