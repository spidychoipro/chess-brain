"""외부 입력 크기 상한.

PGN/ZIP/HTTP 응답은 악성 파일·서버 응답 하나로 메모리를 고갈시킬 수
있다. 모든 외부 입력은 선언 크기를 먼저 검사하고, 실제 읽기도
스트리밍으로 상한까지만 읽는다. 상한은 정상 사용(수만 판 아카이브,
한 달치 API 응답)을 막지 않을 만큼 넉넉하게 잡는다.
"""
from __future__ import annotations

import os
from typing import BinaryIO, List

MiB = 1024 * 1024

# PGN 한 덩어리(파일 하나/아카이브 한 달/다운로드 한 페이지).
# 대국 1판이 대략 1~3KB라 256MiB면 십만 판 이상이다.
MAX_PGN_BYTES = 256 * MiB
# ZIP: 항목 수/항목 크기/전체 해제 크기. 항목 선언 크기를 먼저 본다.
MAX_ZIP_ENTRIES = 10_000
MAX_ZIP_ENTRY_BYTES = MAX_PGN_BYTES
MAX_ZIP_TOTAL_BYTES = 512 * MiB
# HTTP 응답. 아카이브 JSON(한 달 대국 전체)이 가장 크다.
MAX_HTTP_BYTES = 128 * MiB
MAX_JSON_BYTES = 16 * MiB
# CDP 대상 목록/웹소켓 프레임 같은 로컬 제어 채널.
MAX_CDP_BYTES = 16 * MiB
# 한 번의 가져오기에서 처리할 대국 수와 대국 하나의 모양 상한.
MAX_GAMES_PER_INGEST = 200_000
MAX_HEADER_COUNT = 128
MAX_HEADER_VALUE_CHARS = 4096
MAX_PLIES_PER_GAME = 20_000

_CHUNK = 1024 * 1024


class InputTooLargeError(ValueError):
    """입력 크기 상한 초과. 호출자는 해당 파일/응답만 건너뛴다."""


def _check_declared(stream, limit: int, label: str) -> None:
    headers = getattr(stream, "headers", None)
    if headers is None:
        return
    try:
        declared = int(headers.get("Content-Length") or 0)
    except (TypeError, ValueError, AttributeError):
        return
    if declared > limit:
        raise InputTooLargeError(
            f"{label} 크기가 상한({limit // MiB}MiB)을 넘습니다: "
            f"선언 {declared // MiB}MiB")


def read_stream_capped(stream: BinaryIO, limit: int, label: str) -> bytes:
    """스트림을 상한까지만 읽는다. 넘으면 InputTooLargeError."""
    _check_declared(stream, limit, label)
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = stream.read(min(_CHUNK, limit + 1 - total))
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise InputTooLargeError(
                f"{label} 크기가 상한({limit // MiB}MiB)을 넘습니다.")
        chunks.append(chunk)
    return b"".join(chunks)


def read_file_bytes_capped(path, limit=None, label: str = "파일") -> bytes:
    """파일 크기를 먼저 검사한 뒤 상한까지만 읽는다(읽는 중 커져도 차단)."""
    if limit is None:
        limit = MAX_PGN_BYTES
    size = os.path.getsize(path)
    if size > limit:
        raise InputTooLargeError(
            f"{label} 크기가 상한({limit // MiB}MiB)을 넘습니다: "
            f"{size // MiB}MiB ({os.path.basename(str(path))})")
    with open(path, "rb") as fh:
        return read_stream_capped(fh, limit, label)


def read_file_text_capped(path, limit=None, label: str = "파일") -> str:
    return read_file_bytes_capped(path, limit, label).decode(
        "utf-8", errors="replace")


def check_pgn_text_size(text: str, label: str = "PGN") -> None:
    if text is not None and len(text) > MAX_PGN_BYTES:
        raise InputTooLargeError(
            f"{label} 크기가 상한({MAX_PGN_BYTES // MiB}MiB)을 넘습니다.")


def pgn_zip_entries(zf) -> list:
    """ZIP 안 PGN 항목 목록. 개수/선언 크기를 해제 전에 검사한다."""
    infos = zf.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise InputTooLargeError(
            f"ZIP 항목 수가 상한({MAX_ZIP_ENTRIES}개)을 넘습니다: "
            f"{len(infos)}개")
    entries = [i for i in infos if i.filename.lower().endswith(".pgn")]
    total = 0
    for info in entries:
        if info.file_size > MAX_ZIP_ENTRY_BYTES:
            raise InputTooLargeError(
                f"ZIP 항목 크기가 상한({MAX_ZIP_ENTRY_BYTES // MiB}MiB)을 "
                f"넘습니다: {info.filename} {info.file_size // MiB}MiB")
        total += info.file_size
        if total > MAX_ZIP_TOTAL_BYTES:
            raise InputTooLargeError(
                f"ZIP 전체 해제 크기가 상한"
                f"({MAX_ZIP_TOTAL_BYTES // MiB}MiB)을 넘습니다.")
    return entries


def read_zip_entry_text(zf, info) -> str:
    """ZIP 항목을 스트리밍 상한으로 읽는다(선언 크기가 거짓이어도 차단)."""
    with zf.open(info) as stream:
        data = read_stream_capped(
            stream, MAX_ZIP_ENTRY_BYTES, f"ZIP 항목 {info.filename}")
    return data.decode("utf-8", errors="replace")


def header_shape_ok(headers) -> bool:
    """헤더 개수/값 길이 상한. 거대한 헤더로 DB·판정을 오염시키지 않는다."""
    try:
        items = list(headers.items())
    except AttributeError:
        return False
    if len(items) > MAX_HEADER_COUNT:
        return False
    return all(len(str(k)) <= 128 and len(str(v or "")) <= MAX_HEADER_VALUE_CHARS
               for k, v in items)
