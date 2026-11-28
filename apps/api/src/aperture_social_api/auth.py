"""Who is signed in. IAP authenticates every request and passes a signed header;
the app verifies that header itself and never trusts the plain email headers."""

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from .config import Settings, get_settings

IAP_HEADER = "x-goog-iap-jwt-assertion"
# The web service passes IAP's assertion on under this name: Google's front end
# drops x-goog-iap-* headers from a request to a service that IAP is not on.
# The name carries no trust; the signature is verified either way.
FORWARDED_HEADER = "x-iap-assertion"
IAP_CERTS_URL = "https://www.gstatic.com/iap/verify/public_key"
IAP_ISSUER = "https://cloud.google.com/iap"

_transport = google_requests.Request()


@dataclass(frozen=True)
class User:
    email: str
    subject: str


def verify_iap_jwt(token: str, audience: str) -> User:
    """Verify signature, expiry, audience and issuer. Raises ValueError if any fail."""
    claims = id_token.verify_token(
        token, _transport, audience=audience, certs_url=IAP_CERTS_URL
    )
    if claims.get("iss") != IAP_ISSUER:
        raise ValueError("unexpected issuer")
    email = claims.get("email")
    if not email:
        raise ValueError("no email claim")
    return User(email=email, subject=claims.get("sub", ""))


def current_user(request: Request, settings: Settings = Depends(get_settings)) -> User:
    if not settings.iap_audience:
        # Local development only: no IAP in front, so a named stand-in user.
        if settings.local_dev_user:
            return User(email=settings.local_dev_user, subject="local")
        raise HTTPException(503, "Sign-in is not configured")

    token = request.headers.get(FORWARDED_HEADER) or request.headers.get(IAP_HEADER)
    if not token:
        raise HTTPException(401, "Missing sign-in header")
    try:
        return verify_iap_jwt(token, settings.iap_audience)
    except ValueError as exc:
        raise HTTPException(401, "Invalid sign-in header") from exc
