"""Exact DASH constraints for the locked engine builds, independent of user preferences."""

from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class EngineCapabilities:
    exact_codec: bool = False
    exact_height: bool = False
    exact_fps: bool = False
    exact_hdr: bool = False
    independent_audio: bool = False


# yutto's codec priority and quality preferences cannot guarantee an exact match.
# yt-dlp exposes vcodec/height and separate audio filters. Its Bilibili extractor
# converts frame rates to floats and infers dynamic range from quality IDs.
CAPABILITIES = MappingProxyType(
    {
        ("yutto", "2.3.1"): EngineCapabilities(),
        ("yt_dlp", "2026.12.12"): EngineCapabilities(
            exact_codec=True, exact_height=True, independent_audio=True
        ),
    }
)


def capabilities_for(engine: str, version: str) -> EngineCapabilities:
    if engine == "yt-dlp":
        engine = "yt_dlp"
    return CAPABILITIES.get((engine, version), EngineCapabilities())
