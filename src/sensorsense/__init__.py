"""SensorSense: geotechnical asset monitoring - analytics, root cause analysis, BIM viewer,
agentic RAG - for dams, mines, lakes, metro stations and airports."""

import os
import sys

__version__ = "0.5.0"

# Some Windows machines enforce Application Control policies that block unsigned compiled
# extensions. SQLAlchemy ships an optional Cython speed-up; its pure-Python fallback is
# functionally identical, so prefer it on Windows. (Must run before SQLAlchemy is imported.)
if sys.platform == "win32":
    os.environ.setdefault("DISABLE_SQLALCHEMY_CEXT_RUNTIME", "1")
