"""La Suite Meet room URL builder.

EdudataHub embeds the self-hosted La Suite Meet instance (the product that
replaced Jitsi in the La Suite stack) for boardroom meetings, live classes
and tuition sessions. The instance is configured with two settings read from
the environment:

    LA_SUITE_MEET_URL     e.g. https://meet.edudatahub.com   (no trailing /)
    LA_SUITE_MEET_API_KEY (optional; used for JWT-signed moderator tokens)
    LA_SUITE_MEET_SECRET  (optional; HS256 secret for the JWT above)

When LA_SUITE_MEET_URL is not configured the helpers fall back to the public
meet.jit.si service so existing rooms keep working before credentials are
entered. Room behaviour (screen sharing, chat, recording) is configured via
URL config flags supported by the Meet frontend.
"""
from urllib.parse import quote

from django.conf import settings


def meet_base_url():
    """Base URL of the self-hosted La Suite Meet instance (or fallback)."""
    return (getattr(settings, "LA_SUITE_MEET_URL", "") or "").rstrip("/")


def meet_credentials_configured():
    """True when a self-hosted instance URL + API key have been provided."""
    return bool(
        getattr(settings, "LA_SUITE_MEET_URL", "")
        and getattr(settings, "LA_SUITE_MEET_API_KEY", "")
    )


def build_meet_url(room_name, display_name="", moderator=False):
    """Build the embeddable conference URL for ``room_name``.

    - display_name is URL-encoded into the userInfo fragment so the joiner
      does not have to type it (same UX as before).
    - prejoin is disabled and audio starts unmuted, matching the previous
      one-click join behaviour.
    - when API credentials exist and the joiner is a moderator/host, a short
      signed token is attached so the instance can grant moderator rights.
    """
    room = quote((room_name or "").strip(), safe="")
    if not room:
        return ""
    base = meet_base_url() or "https://meet.jit.si"
    display = quote((display_name or "").strip(), safe="")  # space → %20
    flags = "config.prejoinPageEnabled=false&config.startWithAudioMuted=false"
    url = f"{base}/{room}?userInfo.displayName={display}#{flags}"
    token = build_meet_token(room, display_name) if moderator else ""
    return f"{url}&token={token}" if token else url


def build_meet_token(room_name, display_name=""):
    """Sign a short-lived HS256 moderator token for the La Suite Meet API.

    Returns "" when API credentials are not configured. The token is valid
    for one hour — enough to join and chair a meeting.
    """
    import hmac
    import hashlib
    import base64
    import json
    import time

    api_key = getattr(settings, "LA_SUITE_MEET_API_KEY", "")
    secret = getattr(settings, "LA_SUITE_MEET_SECRET", "")
    if not (api_key and secret):
        return ""
    header = base64.urlsafe_b64encode(
        json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=")
    now = int(time.time())
    payload = base64.urlsafe_b64encode(json.dumps({
        "iss": api_key,
        "room": room_name,
        "name": display_name,
        "moderator": True,
        "iat": now,
        "exp": now + 3600,
    }).encode()).rstrip(b"=")
    signing_input = header + b"." + payload
    sig = base64.urlsafe_b64encode(
        hmac.new(secret.encode(), signing_input, hashlib.sha256).digest()
    ).rstrip(b"=")
    return (signing_input + b"." + sig).decode()
