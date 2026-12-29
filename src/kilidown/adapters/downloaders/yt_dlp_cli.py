"""yt-dlp can write its cookie jar back on exit. Only guest launches are supported."""

from kilidown.adapters.auth import EngineAccess
from kilidown.domain import require


def check_access(access):
    require(isinstance(access, EngineAccess), "VAULT")
    access.require_guest("yt_dlp")
