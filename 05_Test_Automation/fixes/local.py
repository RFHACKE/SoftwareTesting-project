"""Hardened local settings applied by the QA team before regression (round 2).
Loaded automatically at the end of bakerydemo/settings/dev.py."""
import os

from .base import INSTALLED_APPS, MIDDLEWARE  # noqa: F401

# BUG-08: never run the public site with DEBUG enabled (stops URLconf/traceback disclosure)
DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

# BUG-09: secret key comes from the environment (.env), not from source control
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]

# BUG-02: brute-force protection for the admin login (django-axes)
INSTALLED_APPS = INSTALLED_APPS + ["axes"]
MIDDLEWARE = (["bakerydemo.qa_security.AdminCSPReportOnlyMiddleware"]  # BUG-18 (cycle 2)
              + MIDDLEWARE + ["axes.middleware.AxesMiddleware"])
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
AXES_FAILURE_LIMIT = 5                       # lock after 5 consecutive failures
AXES_COOLOFF_TIME = 0.25                     # hours (15 minutes)
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True

# BUG-15 (cycle 2): with DEBUG=False Django no longer serves /media/; serve it explicitly
# (production recommendation: let the web server / object storage serve media)
SERVE_MEDIA_FILES = True
