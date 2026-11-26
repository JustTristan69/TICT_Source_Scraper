"""
Web scraping and content retrieval for the TICT Knowledge Database.

Responsibilities:
- Enforce safety checks (public destinations, robots.txt compliance).
- Fetch page HTML with browser-like headers and resilient fallbacks
  (WAF/challenge detection and CloakBrowser stealth fallback for blocked/thin pages).
- Provide selector testing and end-to-end source scraping that returns a
  schema-ready extracted payload plus raw HTML for inspection.
"""

import hashlib
import ipaddress
import socket
import sys
import asyncio
if sys.platform == "win32":
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass
from typing import Any, Dict, List
from urllib.parse import urlparse
from html import escape as html_escape
import re
try:
    import pymupdf
except ImportError:  # pragma: no cover
    pymupdf = None
from urllib.robotparser import RobotFileParser

import requests
try:
    from cloakbrowser import launch as cloak_launch
except ImportError:  # pragma: no cover
    cloak_launch = None
from bs4 import BeautifulSoup

try:
    from .extractor import (
        derive_context,
        detect_target_collection,
        extract_tict_payload,
        normalize_text,
    )
except ImportError:  # pragma: no cover
    from extractor import (
        derive_context,
        detect_target_collection,
        extract_tict_payload,
        normalize_text,
    )


# Default browser-like request headers used for direct page fetches.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,nl;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Cache-Control": "max-age=0",
    "DNT": "1",
}
# Per-origin robots.txt parser cache to avoid repeated fetches.
_ROBOTS_CACHE: Dict[str, RobotFileParser] = {}

# Domains that frequently block direct scraping; prefer CloakBrowser fallback.
FALLBACK_DOMAINS = {
    "eur-lex.europa.eu",
    "genai.owasp.org",
    "owasp.org",
}
# HTTP status codes treated as blocked/challenged for fallback handling.
_BLOCK_STATUS_CODES = {401, 403, 429}


def is_private_or_local_destination(url: str) -> bool:
    """Return True if the URL resolves to a local/private/non-public destination.

    Raises ValueError for invalid URLs or unresolvable hosts.
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("A valid http or https URL is required.")
    hostname = parsed.hostname.lower().rstrip(".")
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return True
    try:
        addresses = {entry[4][0] for entry in socket.getaddrinfo(hostname, None)}
    except socket.gaierror:
        raise ValueError(f"Could not resolve source host: {hostname}")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return True
    return False


def _is_waf_challenge(html: str) -> bool:
    """Detect whether HTML content looks like a WAF/challenge/interstitial page."""
    waf_indicators = [
        "awsWafCookieDomainList",
        "gokuProps",
        "x-amzn-waf-action",
        "window.awsWaf",
        "challenge complete",
        "please wait while we verify",
        "checking your browser",
        "access denied",
        "cloudfront",
        "cf-browser-verification",
        "__cf_chl_captcha_tk__",
        "just a moment...",
        "enable javascript and cookies",
        "attention required",
    ]
    html_lower = html.lower()
    return any(indicator.lower() in html_lower for indicator in waf_indicators)


def _should_fallback(html: str, hostname: str) -> bool:
    """Decide whether to attempt the CloakBrowser fallback for this response/host."""
    if not html or len(html.strip()) < 500:
        return True
    if _is_waf_challenge(html):
        return True
    return any(hostname == domain or hostname.endswith(f".{domain}") for domain in FALLBACK_DOMAINS)


def _fetch_via_cloakbrowser(url: str, timeout: int = 30) -> str:
    """Fetch page HTML using the CloakBrowser stealth Chromium (Playwright API).

    Returns the rendered HTML or raises on failure. Security checks (private
    destinations, robots.txt) must be performed before calling this helper.

    CloakBrowser requires a free license key (even for the non-Pro build). If
    no key is configured, this helper raises so callers can fall back to the
    standard requests-based fetch.
    """
    if cloak_launch is None:
        raise RuntimeError("CloakBrowser is not installed.")
    import os
    if not os.environ.get("CLOAKBROWSER_LICENSE_KEY"):
        # Also check the default key file location.
        key_file = os.path.join(os.path.expanduser("~"), ".cloakbrowser", "license.key")
        if not os.path.exists(key_file):
            raise RuntimeError("CloakBrowser license key not configured; set CLOAKBROWSER_LICENSE_KEY or run 'cloakbrowser login'.")
    browser = None
    try:
        browser = cloak_launch(headless=True, timeout=timeout * 1000)
        page = browser.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
        # Allow dynamic content to settle briefly.
        try:
            page.wait_for_timeout(1500)
        except Exception:
            pass
        html = page.content()
        return html or ""
    finally:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass


def _pdf_to_text(pdf_bytes: bytes) -> str:
    # Extract readable text from a PDF, enforcing basic size/page safety limits.
    if pymupdf is None:
        raise ValueError("PDF support is unavailable; install the PyMuPDF dependency.")
    if len(pdf_bytes) > 25 * 1024 * 1024:
        raise ValueError("PDF is larger than the 25 MB scraping limit.")
    try:
        document = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise ValueError("The URL returned an invalid or unreadable PDF.") from exc
    if document.page_count > 500:
        document.close()
        raise ValueError("PDF exceeds the 500-page extraction limit.")
    try:
        text = "\n\n".join(page.get_text("text") for page in document)
    finally:
        document.close()
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise ValueError("The PDF contains no extractable text. Scanned/image-only PDFs are not supported yet.")
    return text

def fetch_html(url: str, timeout: int = 15) -> str:
    """Fetch and return readable HTML for a public URL.

    Enforces safety/robots rules, performs direct fetch, and falls back to
    CloakBrowser when blocked, challenged, or content is insufficient.
    """
    if is_private_or_local_destination(url):
        raise ValueError("Scraping local or private network destinations is not allowed.")
    
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    hostname = parsed.hostname.lower().rstrip(".") if parsed.hostname else ""
    
    # Check robots.txt
    if origin not in _ROBOTS_CACHE:
        robots_url = f"{origin}/robots.txt"
        robots_response = requests.get(
            robots_url,
            timeout=timeout,
            headers=HEADERS,
            allow_redirects=False,
        )
        if 300 <= robots_response.status_code < 400:
            raise ValueError("The robots.txt URL redirects; scraping is stopped for safety.")
        if robots_response.status_code >= 500:
            robots_response.raise_for_status()
        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(robots_response.text.splitlines() if robots_response.status_code == 200 else [])
        _ROBOTS_CACHE[origin] = parser
    if not _ROBOTS_CACHE[origin].can_fetch("*", url):
        raise ValueError("The source site's robots.txt disallows scraping this URL.")
    
    if urlparse(url).path.lower().endswith(".pdf"):
        try:
            pdf_response = requests.get(url, timeout=timeout, headers=HEADERS, allow_redirects=True, stream=True)
            pdf_response.raise_for_status()
            content_length = int(pdf_response.headers.get("Content-Length", "0") or 0)
            if content_length > 25 * 1024 * 1024:
                raise ValueError("PDF is larger than the 25 MB scraping limit.")
            pdf_bytes = bytearray()
            for chunk in pdf_response.iter_content(chunk_size=64 * 1024):
                pdf_bytes.extend(chunk)
                if len(pdf_bytes) > 25 * 1024 * 1024:
                    raise ValueError("PDF is larger than the 25 MB scraping limit.")
            if is_private_or_local_destination(pdf_response.url):
                raise ValueError("PDF redirect points to a local or private network destination.")
            if not ("application/pdf" in pdf_response.headers.get("Content-Type", "").lower() or bytes(pdf_bytes[:5]) == b"%PDF-"):
                raise ValueError("The .pdf URL did not return a PDF document.")
            text = _pdf_to_text(bytes(pdf_bytes))
            title = BeautifulSoup(urlparse(url).path.split("/")[-1], "html.parser").get_text() or "PDF document"
            return f"<html><head><title>{html_escape(title)}</title></head><body><pre>{html_escape(text)}</pre></body></html>"
        except requests.RequestException as exc:
            raise ValueError(f"Could not fetch PDF: {exc}") from exc
    # Try direct fetch with browser-like headers
    html = ""
    direct_error: Exception | None = None
    try:
        response = requests.get(
            url,
            timeout=timeout,
            headers=HEADERS,
            allow_redirects=True,
        )
        if 300 <= response.status_code < 400:
            raise ValueError("Redirects could not be resolved to a final public page. Update the source URL.")
        if response.status_code in _BLOCK_STATUS_CODES:
            direct_error = requests.HTTPError(f"{response.status_code} blocked", response=response)
        else:
            response.raise_for_status()
            content_type = response.headers.get("Content-Type", "").lower()
            is_pdf = "application/pdf" in content_type or response.content[:5] == b"%PDF-" or urlparse(response.url).path.lower().endswith(".pdf")
            if is_pdf:
                if is_private_or_local_destination(response.url):
                    raise ValueError("PDF redirect points to a local or private network destination.")
                if len(response.content) > 25 * 1024 * 1024:
                    raise ValueError("PDF is larger than the 25 MB scraping limit.")
                pdf_text = _pdf_to_text(response.content)
                title = BeautifulSoup(urlparse(url).path.split("/")[-1], "html.parser").get_text() or "PDF document"
                return f"<html><head><title>{html_escape(title)}</title></head><body><pre>{html_escape(pdf_text)}</pre></body></html>"
            html = response.text
    except requests.HTTPError as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in _BLOCK_STATUS_CODES or any(domain in hostname for domain in FALLBACK_DOMAINS):
            direct_error = exc
        else:
            raise
    except requests.RequestException as exc:
        direct_error = exc

    # Fallback to CloakBrowser stealth Chromium for blocked/challenged/insufficient content.
    if direct_error is not None or _should_fallback(html, hostname):
        try:
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(_fetch_via_cloakbrowser, url, timeout=max(timeout, 30))
                cloaked = future.result(timeout=max(timeout, 30) + 10)
            if cloaked and len(cloaked.strip()) >= 100:
                html = cloaked
                direct_error = None
        except Exception as exc:
            # CloakBrowser unavailable (no license key, not installed, etc.) — fall back
            # to the standard requests result; keep original error only if no content.
            if direct_error is None and not html:
                direct_error = exc

    if direct_error is not None and (not html or len(html.strip()) < 100):
        raise direct_error
    if not html or len(html.strip()) < 100:
        raise ValueError("The page returned no readable content.")
    return html


def test_selectors(url: str, selectors: Dict[str, str]) -> Dict[str, Any]:
    """Evaluate selector extraction (or auto behavior) for key fields on a URL."""
    html = fetch_html(url)
    soup = BeautifulSoup(html, "html.parser")
    results: Dict[str, Any] = {}
    # Test universal extraction without selectors
    for field in ["title", "description", "body"]:
        selector = selectors.get(field) if selectors else None
        try:
            nodes = soup.select(selector) if selector else []
        except Exception as exc:
            raise ValueError(f"Invalid CSS selector for {field}: {selector}") from exc
        values = []
        for node in nodes:
            value = (
                node.get("content")
                or node.get("datetime")
                or node.get("value")
                or node.get_text(" ", strip=True)
            )
            text = normalize_text(value)
            if text:
                values.append(text)
        results[field] = {
            "selector": selector or "auto",
            "value": values[0] if values else None,
            "count": len(values),
        }
    return {"html_length": len(html), "results": results}


def scrape_source(source: Dict[str, Any]) -> Dict[str, Any]:
    """Scrape any public page: detect the record type and ids automatically.
    
    Works for any website by using universal extraction with heading-based
    section detection. No manual selectors or configuration needed.
    """
    html = fetch_html(source["url"])
    if not html or len(html.strip()) < 30:
        raise ValueError("Scraping returned insufficient content.")
    detected = detect_target_collection(html, source["url"])
    target_collection = detected
    context = derive_context(source["url"], target_collection)
    context["url"] = source["url"]
    # Preserve the originating source so knowledge records can be linked back.
    context["source_id"] = str(source.get("_id"))
    context["source_name"] = source.get("name")
    
    # Call the extractor to generate the full payload with universal extraction
    payload = extract_tict_payload(html, target_collection, {}, context)
    
    # Use the source's user-provided name as the record title/name (not the scraped page title).
    source_name = source.get("name")
    if source_name:
        if target_collection in {"categories", "courses", "sources"}:
            payload["title"] = source_name
        elif target_collection == "branches":
            payload["name"] = source_name
        elif target_collection == "coursesSections":
            payload["title"] = source_name
    
    # Include raw HTML for debugging/viewing
    payload["_raw_html"] = html
    
    return payload