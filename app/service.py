"""Google Drive API Service wrapper (compatibility layer over app.drive/auth)."""

from app.auth import is_authenticated
from app.drive import build_drive_service


class OAuthService:
    """Lazy wrapper providing access to an authenticated Google Drive service."""

    @property
    def service(self):
        if not is_authenticated():
            return None
        return build_drive_service()


oauth_service = OAuthService()
