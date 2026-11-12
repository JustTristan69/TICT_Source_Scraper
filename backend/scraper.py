"""
Web scraping and content retrieval for the TICT Knowledge Database.

Responsibilities:
- Enforce safety checks (public destinations, robots.txt compliance).
- Fetch page HTML with browser-like headers and resilient fallbacks
  (WAF/challenge detection and Jina reader proxy for blocked/thin pages).
- Provide selector testing and end-to-end source scraping that returns a
  schema-ready extracted payload plus raw HTML for inspection.
"""

import hashlib
import ipaddress
import socket
from typing import Any, Dict, List
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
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

# Domains that frequently block direct scraping; prefer/allow Jina proxy fallback.
JINA_PROXY_DOMAINS = {
    "eur-lex.europa.eu",
    "genai.owasp.org",
    "owasp.org",
}
JINA_API = "https://r.jina.ai/"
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
    return any(indicator in html_lower for indicator in waf_indicators)


def _fetch_via_jina(url: str, timeout: int = 30) -> str:
    """Fetch readable markdown/text content via the Jina reader proxy."""
    proxy_url = f"{JINA_API}{url}"
    response = requests.get(
        proxy_url,
        timeout=timeout,
        headers={"Accept": "text/plain, text/markdown, */*", "X-Return-Format": "markdown"},
        allow_redirects=True,
    )
    response.raise_for_status()
    text = response.text or ""
    if len(text.strip()) < 100:
        raise ValueError("Proxy fetch returned insufficient content.")
    return text


def _should_try_jina(html: str, hostname: str) -> bool:
    """Decide whether to attempt the Jina fallback for this response/host."""
    if not html or len(html.strip()) < 500:
        return True
    if _is_waf_challenge(html):
        return True
    return any(hostname == domain or hostname.endswith(f".{domain}") for domain in JINA_PROXY_DOMAINS)


def _try_jina(url: str, timeout: int, current_html: str) -> str:
    """Attempt Jina fallback and return improved wrapped content or current HTML."""
    try:
        jina_content = _fetch_via_jina(url, timeout=timeout)
        if jina_content and len(jina_content.strip()) > max(len((current_html or "").strip()), 100):
            return f"<html><body><article><pre>{jina_content}</pre></article></body></html>"
    except Exception:
        return current_html or ""
    return current_html or ""


def fetch_html(url: str, timeout: int = 15) -> str:
    """Fetch and return readable HTML for a public URL.

    Enforces safety/robots rules, performs direct fetch, and falls back to
    Jina when blocked, challenged, or content is insufficient.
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
            html = response.text
    except requests.HTTPError as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in _BLOCK_STATUS_CODES or any(domain in hostname for domain in JINA_PROXY_DOMAINS):
            direct_error = exc
        else:
            raise
    except requests.RequestException as exc:
        direct_error = exc

    # Fallback to Jina reader proxy for blocked/challenged/insufficient direct content
    if direct_error is not None or _should_try_jina(html, hostname):
        proxied = _try_jina(url, timeout=max(timeout, 30), current_html=html)
        if proxied and len(proxied.strip()) >= 100:
            html = proxied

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
    detected = detect_target_collection(html, source["url"])
    target_collection = detected
    context = derive_context(source["url"], target_collection)
    context["url"] = source["url"]
    
    # Call the extractor to generate the full payload with universal extraction
    payload = extract_tict_payload(html, target_collection, {}, context)
    
    # Include raw HTML for debugging/viewing
    payload["_raw_html"] = html
    
    return payload