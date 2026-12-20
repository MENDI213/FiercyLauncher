"""Application version and configurable remote service endpoints."""
from services.remote_sources import remote_url

LAUNCHER_NAME = "FiercyLauncher"
LAUNCHER_VERSION = "1.0.2.15"
GITHUB_REPOSITORY = "MENDI213/FiercyLauncher"
GITHUB_API_LATEST = remote_url("releases_api")
CONTENT_URL = remote_url("launcher_content")
VERSIONS_URL = remote_url("versions")
USER_AGENT = f"{LAUNCHER_NAME}/{LAUNCHER_VERSION}"
