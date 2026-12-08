"""HTTP routes, grouped by who uses them.

- ``core``: control-room operations (state, orders, hazards, cities, reports, emergencies)
- ``fleet``: vehicles and driver app (GPS, deliveries, team messages)
- ``public``: citizens (SOS, SMS SOS and alerts, safe check-ins, shelters)
- ``community``: missing people, volunteers, citizen chat, nearest team
- ``pages``: HTML pages, service worker and uploaded media
"""

from app.api import community, core, fleet, pages, public

ROUTERS = (core.router, fleet.router, public.router, community.router, pages.router)

__all__ = ["ROUTERS"]
