import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from app.core.errors import AppError, ErrorCode
from app.documents.checks import ClamdScanner, NoScanner, scanner_from_settings, sniff_type
from tests.conftest import make_settings


@pytest.mark.parametrize(
    ("data", "kind"),
    [(b"%PDF-1.7\n...", "application/pdf"), (b"\x89PNG\r\n\x1a\n...", "image/png"),
     (b"\xff\xd8\xff\xe0...", "image/jpeg"), (b"<html>%PDF-", None), (b"MZ\x90\x00", None),
     (b"", None)],
    ids=["pdf", "png", "jpeg", "html-with-pdf-inside", "windows-exe", "empty"],
)  # fmt: skip
def test_type_comes_from_the_leading_bytes_only(data: bytes, kind: str | None) -> None:
    assert sniff_type(data) == kind


def test_no_scanner_by_default() -> None:
    assert isinstance(scanner_from_settings(make_settings()), NoScanner)


def test_clamav_setting_builds_the_clamd_scanner() -> None:
    settings = make_settings().model_copy(
        update={"malware_scanner": "clamav", "clamav_host": "localhost"}
    )

    assert isinstance(scanner_from_settings(settings), ClamdScanner)


@asynccontextmanager
async def fake_clamd(reply: bytes | None) -> AsyncIterator[tuple[ClamdScanner, list[bytes]]]:
    """A local clamd stand-in: decodes the INSTREAM framing, records the file, answers
    `reply` (or never answers if None)."""
    received: list[bytes] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if reply is None:
            await asyncio.sleep(10)
            return
        assert await reader.readexactly(10) == b"zINSTREAM\0"
        data = b""
        while size := int.from_bytes(await reader.readexactly(4), "big"):
            data += await reader.readexactly(size)
        received.append(data)
        writer.write(reply)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield ClamdScanner("127.0.0.1", server.sockets[0].getsockname()[1], 0.5), received
    finally:
        server.close()


@pytest.mark.asyncio
async def test_clean_file_passes_and_is_sent_whole() -> None:
    data = b"%PDF-" + bytes(200_000)  # several chunks
    async with fake_clamd(b"stream: OK\0") as (scanner, received):
        assert await scanner.is_clean(data) is True
    assert received == [data]


@pytest.mark.asyncio
async def test_infected_file_is_rejected() -> None:
    async with fake_clamd(b"stream: Eicar-Test-Signature FOUND\0") as (scanner, _):
        assert await scanner.is_clean(b"synthetic") is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply", [b"INSTREAM size limit exceeded. ERROR\0", b"", None], ids=["error", "empty", "silent"]
)
async def test_bad_or_missing_reply_fails_closed(reply: bytes | None) -> None:
    async with fake_clamd(reply) as (scanner, _):
        with pytest.raises(AppError) as caught:
            await scanner.is_clean(b"synthetic")
    assert caught.value.code is ErrorCode.DEPENDENCY_UNAVAILABLE


@pytest.mark.asyncio
async def test_unreachable_clamd_fails_closed() -> None:
    async with fake_clamd(b"") as (scanner, _):
        pass  # the server is closed again: nothing listens on its port

    with pytest.raises(AppError) as caught:
        await scanner.is_clean(b"synthetic")
    assert caught.value.code is ErrorCode.DEPENDENCY_UNAVAILABLE
