#!/usr/bin/env python3
"""Download manga page images by chapter."""

from __future__ import annotations

import argparse
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

CHAPTER_DIGITS = 4
PAGE_DIGITS = 3
MAX_PAGES = 10**PAGE_DIGITS - 1  # 999
MAX_RETRIES = 3
RETRY_DELAY_SEC = 1.5

# Decimal probe interval → step in tenths of a chapter.
# 1 = whole chapters only; 0.5 → N.5; 0.1 → N.1, N.2, … until missing.
DECIMAL_INTERVAL_CHOICES = (0.1, 0.5, 1.0)
INTERVAL_TO_TENTHS = {0.1: 1, 0.5: 5, 1.0: 10}

ProgressCallback = Callable[[str], None]


class DownloadError(Exception):
    """User-facing download failure with a clear explanation."""


def _winerror(exc: BaseException) -> int | None:
    code = getattr(exc, "winerror", None)
    if isinstance(code, int):
        return code
    reason = getattr(exc, "reason", None)
    if isinstance(reason, BaseException):
        nested = getattr(reason, "winerror", None)
        if isinstance(nested, int):
            return nested
    return None


def _root_cause(exc: BaseException) -> BaseException:
    reason = getattr(exc, "reason", None)
    if isinstance(reason, BaseException):
        return reason
    return exc


def explain_error(
    exc: BaseException,
    *,
    url: str | None = None,
    chapter: str | None = None,
    page: int | None = None,
) -> str:
    """Turn low-level network/HTTP errors into plain-language messages."""
    root = _root_cause(exc)
    text = f"{exc} {root}".lower()
    win = _winerror(exc) or _winerror(root)

    if isinstance(exc, urllib.error.HTTPError):
        hints = {
            403: (
                "Access forbidden (HTTP 403). The server blocked the request — "
                "often hotlink protection, a missing/blocked referrer, or a ban."
            ),
            404: "Page not found (HTTP 404). This usually means the chapter ended.",
            408: "Request timed out on the server (HTTP 408). Try again.",
            429: (
                "Too many requests (HTTP 429). The server is rate-limiting you — "
                "wait and retry later."
            ),
            500: "Server error (HTTP 500). The site hit an internal problem.",
            502: "Bad gateway (HTTP 502). An upstream server failed.",
            503: (
                "Service unavailable (HTTP 503). The site may be overloaded "
                "or under maintenance."
            ),
            504: "Gateway timeout (HTTP 504). The upstream server took too long.",
        }
        summary = hints.get(
            exc.code,
            f"HTTP error {exc.code}. The server rejected or failed the request.",
        )
    elif (
        win == 10054
        or isinstance(root, ConnectionResetError)
        or "forcibly closed" in text
        or "connection reset" in text
    ):
        summary = (
            "The remote host forcibly closed the connection "
            "(Windows error 10054 / connection reset). "
            "This is usually temporary: the server dropped the socket, "
            "timed out idle traffic, restarted, or rate-limited you. "
            "It is not a problem with the image file itself — wait a bit "
            "and retry from this chapter/page."
        )
    elif (
        win == 10060
        or isinstance(root, TimeoutError)
        or isinstance(root, socket.timeout)
        or "timed out" in text
    ):
        summary = (
            "The connection timed out waiting for the server. "
            "Your network may be slow/unstable, or the host is not responding. "
            "Check connectivity and try again."
        )
    elif (
        win == 10061
        or isinstance(root, ConnectionRefusedError)
        or "connection refused" in text
    ):
        summary = (
            "Connection refused. Nothing accepted the connection on the "
            "remote host — the site may be down or blocking the port."
        )
    elif win == 10053 or "software caused connection abort" in text:
        summary = (
            "The connection was aborted on your machine (Windows error 10053). "
            "Often caused by VPN/firewall/antivirus interrupting the transfer, "
            "or a flaky network. Try again; disable VPN briefly if it keeps happening."
        )
    elif isinstance(root, ssl.SSLError) or "ssl" in text or "certificate" in text:
        summary = (
            "A secure connection (SSL/TLS) error occurred. "
            "Check that your system clock is correct, then retry. "
            "Corporate proxies or antivirus HTTPS scanning can also cause this."
        )
    elif isinstance(exc, urllib.error.URLError):
        summary = (
            f"Could not reach the server ({exc.reason}). "
            "Check the URL, your internet connection, and DNS."
        )
    elif isinstance(exc, OSError):
        summary = (
            f"A network or system error occurred ({exc}). "
            "This can be a dropped Wi‑Fi link, firewall block, or disk issue."
        )
    else:
        summary = f"Unexpected error while downloading: {exc}"

    lines = [summary]
    if chapter is not None and page is not None:
        lines.insert(
            0,
            f"Stopped on chapter {chapter}, page {page:0{PAGE_DIGITS}d}.",
        )
    elif chapter is not None:
        lines.insert(0, f"Stopped on chapter {chapter}.")
    if url:
        lines.append(f"URL: {url}")
    lines.append(f"Technical detail: {type(root).__name__}: {root}")
    return "\n".join(lines)


def is_transient_error(exc: BaseException) -> bool:
    """Whether the failure is worth retrying."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in {408, 425, 429, 500, 502, 503, 504}
    root = _root_cause(exc)
    text = f"{exc} {root}".lower()
    win = _winerror(exc) or _winerror(root)
    if win in {10054, 10053, 10060}:
        return True
    return isinstance(
        root,
        (
            ConnectionResetError,
            ConnectionAbortedError,
            ConnectionRefusedError,
            TimeoutError,
            socket.timeout,
        ),
    ) or "timed out" in text or "forcibly closed" in text or "connection reset" in text


def detect_extension(data: bytes) -> str:
    """Pick a file extension from image magic bytes (URL ext is often wrong)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return ".gif"
    return ".png"  # site URLs use .png; keep that if unknown


def download_image(url: str, output_stem: Path) -> Path:
    """Download url and save next to output_stem with the real image extension."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) "
            "Gecko/20100101 Firefox/158.0"
        ),
        "Accept": "image/avif,image/webp,image/png,image/*;q=0.8,*/*;q=0.5",
        "Referer": url,
    }

    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read()

    # Don't use Path.with_suffix: chapter IDs like 0050.5 make it treat
    # ".5-001" as the suffix and produce wrong names (e.g. 0050.jpg).
    dest = output_stem.parent / f"{output_stem.name}{detect_extension(data)}"
    dest.write_bytes(data)
    return dest.resolve()


class ChapterSpec(NamedTuple):
    """Chapter number: major=122, minor=1 → remote 0122.1 / local 0122x1."""

    major: int
    minor: int = 0  # 0 = whole chapter; 1–9 = .1–.9

    @property
    def index(self) -> int:
        """Tenths index for ordering: 122 → 1220, 122.1 → 1221, 122.5 → 1225."""
        return self.major * 10 + self.minor

    def remote_id(self) -> str:
        base = f"{self.major:0{CHAPTER_DIGITS}d}"
        return base if self.minor == 0 else f"{base}.{self.minor}"

    def local_id(self) -> str:
        """Explorer-friendly id: CCCC or CCCCxN (N = decimal digit)."""
        base = f"{self.major:0{CHAPTER_DIGITS}d}"
        return base if self.minor == 0 else f"{base}x{self.minor}"

    def advance(self, step_tenths: int) -> ChapterSpec:
        nxt = self.index + step_tenths
        return ChapterSpec(nxt // 10, nxt % 10)


_CHAPTER_SPEC_RE = re.compile(r"^(\d+)(?:\.([1-9]))?$")


def parse_chapter_spec(value: str | int | float | ChapterSpec) -> ChapterSpec:
    """Parse '50', '50.5', '122.1', etc. Single decimal digit 1–9 only."""
    if isinstance(value, ChapterSpec):
        if not (0 <= value.minor <= 9):
            raise ValueError(f"Invalid chapter minor: {value.minor}")
        return value
    if isinstance(value, bool):
        raise ValueError(f"Invalid chapter: {value!r}")
    if isinstance(value, int):
        if value < 0:
            raise ValueError("Chapter must be >= 0")
        return ChapterSpec(value, 0)
    if isinstance(value, float):
        if value < 0:
            raise ValueError("Chapter must be >= 0")
        major = int(value)
        frac = round(value - major, 1)
        if abs(frac) < 1e-9:
            return ChapterSpec(major, 0)
        minor = int(round(frac * 10))
        if minor < 1 or minor > 9 or abs(frac * 10 - minor) > 1e-9:
            raise ValueError("Chapter must be a whole number or .1–.9")
        return ChapterSpec(major, minor)

    text = str(value).strip()
    match = _CHAPTER_SPEC_RE.fullmatch(text)
    if not match:
        raise ValueError("Chapter must look like 50, 50.5, or 122.1")
    minor = int(match.group(2)) if match.group(2) else 0
    return ChapterSpec(int(match.group(1)), minor)


def parse_decimal_interval(value: str | float | int) -> float:
    """Parse decimal probe interval: 0.1, 0.5, or 1."""
    interval = float(value)
    if interval not in INTERVAL_TO_TENTHS:
        allowed = ", ".join(str(x) for x in DECIMAL_INTERVAL_CHOICES)
        raise ValueError(f"Decimal interval must be one of: {allowed}")
    return interval


def suggested_interval_for_specs(
    *specs: ChapterSpec | None,
) -> float | None:
    """Infer dropdown interval from explicit decimal chapter fields."""
    minors = [s.minor for s in specs if s is not None and s.minor]
    if not minors:
        return None
    if any(m != 5 for m in minors):
        return 0.1
    return 0.5


def local_chapter_id(remote_chapter_id: str) -> str:
    """Map remote CCCC or CCCC.N to local CCCC / CCCCxN."""
    if "." in remote_chapter_id:
        major, minor = remote_chapter_id.split(".", 1)
        return f"{major}x{minor}"
    return remote_chapter_id


DEFAULT_BASE_URL = "https://official.lowee.us/manga/"


def build_series_url(base_url: str, series: str) -> str:
    """Join site base + series folder into a trailing-slash series URL."""
    base = (base_url or "").strip()
    name = (series or "").strip().strip("/")
    if not base:
        raise ValueError("Base URL is required")
    if not name:
        raise ValueError("Series name is required")
    if not base.endswith("/"):
        base += "/"
    return f"{base}{name}/"


def page_url(base_url: str, chapter_id: str, page: int) -> str:
    # Site paths always use .png, even when the payload is JPEG.
    # base_url should be the series folder, e.g. .../manga/Horimiya/
    base = base_url if base_url.endswith("/") else base_url + "/"
    name = f"{chapter_id}-{page:0{PAGE_DIGITS}d}.png"
    return base + name


def _past_range(candidate: ChapterSpec, end: ChapterSpec, step_tenths: int) -> bool:
    """True if candidate should not be downloaded for this range/interval."""
    if candidate.index <= end.index:
        return False
    # After a whole-number end, still allow same-major decimal probes
    # (e.g. end=122 → try 122.1, 122.2, …) but never chapter end+1.
    if end.minor == 0 and step_tenths < 10:
        if candidate.major == end.major and candidate.minor > 0:
            return False
    return True


def _beyond_end_chapter(candidate: ChapterSpec, end: ChapterSpec) -> bool:
    """True if candidate's whole-chapter number is past the requested end."""
    return candidate.major > end.major


def download_chapter(
    base_url: str,
    chapter_id: str,
    target_folder: Path | None = None,
    on_progress: ProgressCallback | None = None,
) -> int:
    """Download one chapter's pages until a 404. Returns images saved."""
    log = on_progress or print
    is_decimal = "." in chapter_id
    local_id = local_chapter_id(chapter_id)

    # Explicit folder: save images there. Default: ./CCCC/ or ./CCCCxN/
    # Created on first successful page so missing decimals leave no empty folder.
    dest_dir = target_folder if target_folder is not None else Path(local_id)

    saved = 0
    for page in range(1, MAX_PAGES + 1):
        url = page_url(base_url, chapter_id, page)
        stem = dest_dir / f"{local_id}-{page:0{PAGE_DIGITS}d}"
        attempt = 0
        while True:
            attempt += 1
            try:
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest = download_image(url, stem)
                saved += 1
                log(f"Saved {dest}")
                break
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    if saved == 0 and is_decimal:
                        log(f"No decimal chapter {chapter_id} found")
                    else:
                        log(f"Chapter {chapter_id} ended at page {page - 1}")
                    return saved
                if is_transient_error(e) and attempt < MAX_RETRIES:
                    log(
                        f"Temporary HTTP {e.code} on {chapter_id} page "
                        f"{page:0{PAGE_DIGITS}d} "
                        f"(attempt {attempt}/{MAX_RETRIES}). Retrying…"
                    )
                    time.sleep(RETRY_DELAY_SEC * attempt)
                    continue
                raise DownloadError(
                    explain_error(e, url=url, chapter=chapter_id, page=page)
                ) from e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if is_transient_error(e) and attempt < MAX_RETRIES:
                    log(
                        f"Temporary network error on {chapter_id} page "
                        f"{page:0{PAGE_DIGITS}d} "
                        f"(attempt {attempt}/{MAX_RETRIES}): "
                        f"{_root_cause(e)}. Retrying…"
                    )
                    time.sleep(RETRY_DELAY_SEC * attempt)
                    continue
                raise DownloadError(
                    explain_error(e, url=url, chapter=chapter_id, page=page)
                ) from e

    if saved == 0:
        log(f"No pages found for chapter {chapter_id}")

    return saved


def download_chapters(
    base_url: str,
    chapter: str | int | float | ChapterSpec,
    end_chapter: str | int | float | ChapterSpec | None = None,
    target_folder: Path | None = None,
    on_progress: ProgressCallback | None = None,
    decimal_interval: float = 1.0,
) -> int:
    """Download chapters from chapter..end_chapter inclusive.

    decimal_interval:
      1   — whole chapters only
      0.5 — after each whole chapter, try N.5; on miss, next whole (if in range)
      0.1 — try N.1, N.2, …; on miss, skip to next whole if still ≤ end chapter
            (end=122 and miss on 122.4 → stop; do not continue to 123)
    """
    log = on_progress or print

    try:
        start = parse_chapter_spec(chapter)
        end = parse_chapter_spec(end_chapter) if end_chapter is not None else start
        interval = parse_decimal_interval(decimal_interval)
    except ValueError as e:
        raise DownloadError(str(e)) from e

    if end.index < start.index:
        raise DownloadError("endChapter must be greater than or equal to chapter")

    step_tenths = INTERVAL_TO_TENTHS[interval]
    current = start
    total = 0

    while True:
        chapter_id = current.remote_id()
        log(f"--- Chapter {chapter_id} ---")
        try:
            saved = download_chapter(
                base_url, chapter_id, target_folder, on_progress
            )
        except DownloadError as e:
            log(str(e))
            raise DownloadError(
                f"{e}\n\nSaved {total} image(s) before stopping."
            ) from e

        if current.minor != 0 and saved == 0:
            # Missing decimal → next whole only if that whole is still in range.
            nxt = ChapterSpec(current.major + 1, 0)
            if _beyond_end_chapter(nxt, end) or _past_range(nxt, end, step_tenths):
                log(
                    f"No {chapter_id}; finished at end chapter "
                    f"{end.remote_id()} (not continuing to {nxt.remote_id()})."
                )
                break
            log(
                f"No {chapter_id}; continuing at chapter {nxt.remote_id()} "
                f"(interval {interval:g})"
            )
            current = nxt
            continue

        total += saved

        nxt = current.advance(step_tenths)
        if _past_range(nxt, end, step_tenths):
            log(f"Finished requested range through {end.remote_id()}.")
            break
        current = nxt

    return total


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Batch-download manga pages for chapter(s) (CCCC-PPP.png)."
    )
    parser.add_argument(
        "series",
        help="Series folder name, e.g. Horimiya or Shangri-La-Frontier",
    )
    parser.add_argument(
        "--baseUrl",
        default=DEFAULT_BASE_URL,
        dest="base_url",
        help=f"Site manga root URL (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--chapter",
        type=parse_chapter_spec,
        required=True,
        help="Starting chapter (e.g. 36, 50.5, or 122.1)",
    )
    parser.add_argument(
        "--endChapter",
        type=parse_chapter_spec,
        default=None,
        dest="end_chapter",
        help="Ending chapter inclusive (e.g. 40 or 122.1). Omit for a single chapter.",
    )
    parser.add_argument(
        "--targetFolder",
        type=Path,
        default=None,
        dest="target_folder",
        help="Directory to save images into. If omitted, saves under ./CCCC/",
    )
    parser.add_argument(
        "--decimalInterval",
        type=parse_decimal_interval,
        default=1.0,
        dest="decimal_interval",
        help="Decimal probe step: 0.1, 0.5, or 1 (whole only). Default: 1.",
    )
    args = parser.parse_args()

    if args.end_chapter is not None and args.end_chapter.index < args.chapter.index:
        parser.error("--endChapter must be >= --chapter")

    interval = args.decimal_interval
    suggested = suggested_interval_for_specs(args.chapter, args.end_chapter)
    if suggested is not None and (
        interval == 1.0 or suggested < interval
    ):
        # Explicit .1/.5 in the range implies at least that fine a probe step.
        interval = suggested

    try:
        series_url = build_series_url(args.base_url, args.series)
        download_chapters(
            series_url,
            args.chapter,
            args.end_chapter,
            args.target_folder,
            decimal_interval=interval,
        )
    except ValueError as e:
        raise SystemExit(str(e)) from e
    except DownloadError as e:
        raise SystemExit(str(e)) from e


if __name__ == "__main__":
    main()
