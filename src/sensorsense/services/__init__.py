"""SensorSense services: catalog, assets, sensors, analytics, agent, and the gateway.

Each service is a package with router.py (HTTP), service.py (use cases), repository.py
(its tables) and app.py (standalone app). Services call each other only through service.py.
"""
