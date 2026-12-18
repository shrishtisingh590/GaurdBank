"""Start the app from the project root.

The application code lives in the backend/ folder. Some hosts run the server
from the project root (for example gunicorn app:app) instead of from backend/.
This small entry point puts backend/ on the import path and exposes its Flask
app, so the server starts correctly either way.
"""
import importlib.util
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.join(_HERE, "backend")
sys.path.insert(0, _BACKEND)

_spec = importlib.util.spec_from_file_location(
    "minibank_backend_app", os.path.join(_BACKEND, "app.py")
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

app = _module.app
