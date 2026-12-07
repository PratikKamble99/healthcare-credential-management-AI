"""Upload checks (SECURITY.md §Uploads): file type from the file's own bytes, and the
malware-scan hook. The client's file name and Content-Type header are never trusted."""

import asyncio
from typing import Protocol

import structlog

from app.core.config import Settings, SettingsError
from app.core.errors import AppError, ErrorCode

log = structlog.get_logger()

# Leading bytes of each allowed type. Anything else is "not allowed", whatever it claims.
_SIGNATURES = {
    b"%PDF-": "application/pdf",
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
}


def sniff_type(data: bytes) -> str | None:
    """The file's real type from its signature, or None if it is not one we know."""
    return next((kind for magic, kind in _SIGNATURES.items() if data.startswith(magic)), None)


class MalwareScanner(Protocol):
    async def is_clean(self, data: bytes) -> bool:
        """False if the file must be rejected. Raises if the scan could not run."""


class NoScanner:
    """Development and tests only: every file passes. Refused in production (config)."""

    async def is_clean(self, data: bytes) -> bool:
        return True


class ClamdScanner:
    """ClamAV's clamd daemon over TCP, using its INSTREAM command: the file is sent as
    length-prefixed chunks and clamd answers `stream: OK` or `stream: <name> FOUND`.
    Anything else (down, timeout, an ERROR reply) raises 503: the upload fails closed."""

    _CHUNK = 64 * 1024

    def __init__(self, host: str, port: int, timeout_seconds: float) -> None:
        self._host, self._port, self._timeout = host, port, timeout_seconds

    async def is_clean(self, data: bytes) -> bool:
        try:
            async with asyncio.timeout(self._timeout):
                reply = await self._scan(data)
        except (OSError, TimeoutError) as exc:
            log.warning("malware_scan.failed", error_type=type(exc).__name__)
            raise AppError(ErrorCode.DEPENDENCY_UNAVAILABLE) from None
        if reply.endswith(b" FOUND"):
            log.warning("malware_scan.rejected")
            return False
        if reply == b"stream: OK":
            return True
        log.warning("malware_scan.failed", error_type="unexpected_reply")
        raise AppError(ErrorCode.DEPENDENCY_UNAVAILABLE)

    async def _scan(self, data: bytes) -> bytes:
        reader, writer = await asyncio.open_connection(self._host, self._port)
        try:
            writer.write(b"zINSTREAM\0")
            for start in range(0, len(data), self._CHUNK):
                chunk = data[start : start + self._CHUNK]
                writer.write(len(chunk).to_bytes(4, "big") + chunk)
                await writer.drain()
            writer.write(b"\0\0\0\0")  # zero-length chunk: end of stream
            await writer.drain()
            return (await reader.read()).rstrip(b"\0").strip()
        finally:
            writer.close()


def scanner_from_settings(settings: Settings) -> MalwareScanner:
    if settings.malware_scanner == "none":
        return NoScanner()  # rejected in production by the settings themselves
    if settings.clamav_host is None:  # the settings require it; never fall back to no scan
        raise SettingsError("CLAMAV_HOST is required when MALWARE_SCANNER=clamav")
    return ClamdScanner(settings.clamav_host, settings.clamav_port, settings.clamav_timeout_seconds)
