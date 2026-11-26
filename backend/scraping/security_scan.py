# VirusTotal-backed source URL security scans.
from datetime import datetime, timezone
import os
import shlex
import time
from pathlib import Path
from typing import Any, Dict
from urllib.parse import urlparse
import base64
import requests


def _configured_api_key(api_key: str | None = None, env_file: str | None = None) -> str | None:
    # Resolve a non-placeholder API key from process env or the project .env.
    def usable(value: str | None) -> str | None:
        candidate = (value or "").strip()
        if not candidate:
            return None
        lowered = candidate.casefold()
        # Reject common placeholder patterns: exact matches, keys that
        # contain "your", "example", "changeme", "replace", "placeholder",
        # or are shorter than 20 chars (real VT keys are 64+ chars).
        placeholder_tokens = {
            "your_virustotal_api_key", "your-api-key", "your_virustotal_api_key_here",
            "changeme", "replace_me", "placeholder", "your_key_here",
        }
        if lowered in placeholder_tokens:
            return None
        if any(token in lowered for token in ("your_", "example", "changeme", "replace_me", "placeholder")):
            return None
        if len(candidate) < 20:
            return None
        return candidate
    configured = usable(api_key) or usable(os.getenv("VIRUSTOTAL_API_KEY"))
    path = Path(env_file) if env_file else Path(__file__).resolve().parent.parent.parent / ".env"
    try:
        env_value = None
        for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            name, separator, raw_value = line.partition("=")
            if separator and name.strip() == "VIRUSTOTAL_API_KEY":
                try:
                    parts = shlex.split(raw_value, comments=True, posix=True)
                    value = parts[0] if parts else ""
                except ValueError:
                    value = raw_value.strip().strip("\\\"").strip("'")
                env_value = usable(value)
                break
    except OSError:
        pass
    return configured or env_value

def virustotal_configuration_status(env_file: str | None = None) -> Dict[str, Any]:
    # Return non-sensitive VirusTotal setup status for dashboard display.
    configured = _configured_api_key(env_file=env_file) is not None
    return {
        "provider": "VirusTotal",
        "configured": configured,
        "message": "API key detected; URL reputation scans are enabled." if configured else "API key not found. Add VIRUSTOTAL_API_KEY to the project-root .env or process environment, then restart the app.",
    }


def _unavailable(reason: str) -> Dict[str, Any]:
    return {
        "provider": "VirusTotal",
        "status": "unavailable",
        "verdict": "unavailable",
        "score": None,
        "reasons": [reason],
        "scope": "VirusTotal public URL reputation scan; the submitted URL is shared with VirusTotal.",
        "scanned_at": datetime.now(timezone.utc),
    }


def scan_source_url(source: Dict[str, Any], api_key: str | None = None) -> Dict[str, Any]:
    # Submit the URL to VirusTotal, poll its analysis, then fetch its reputation report.
    url = str(source.get("url") or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return {
            **_unavailable("A valid public HTTP(S) URL is required for a VirusTotal scan."),
            "status": "completed",
            "verdict": "flag",
            "reasons": ["Invalid source URL; it was not submitted to VirusTotal."],
        }

    key = _configured_api_key(api_key)
    if not key:
        return _unavailable("VirusTotal API key is not configured (set VIRUSTOTAL_API_KEY).")


    base_url = "https://www.virustotal.com/api/v3"
    headers = {"accept": "application/json", "x-apikey": key}
    stage = "URL submission"
    try:
        submission = requests.post(
            f"{base_url}/urls",
            headers={**headers, "content-type": "application/x-www-form-urlencoded"},
            data={"url": url},
            timeout=20,
        )
        submission.raise_for_status()
        submission_body = submission.json()
        analysis_id = (submission_body.get("data") or {}).get("id")
        if not analysis_id:
            return _unavailable("VirusTotal accepted the URL but returned no analysis identifier.")

        deadline = time.monotonic() + 60
        analysis_attributes = {}
        stage = "analysis status lookup"
        while time.monotonic() < deadline:
            analysis_response = requests.get(
                f"{base_url}/analyses/{analysis_id}", headers=headers, timeout=20
            )
            analysis_response.raise_for_status()
            analysis_body = analysis_response.json()
            analysis_attributes = (analysis_body.get("data") or {}).get("attributes") or {}
            if analysis_attributes.get("status") == "completed":
                break
            time.sleep(2)
        else:
            return _unavailable("VirusTotal analysis is still processing; retry after it completes.")

        url_id = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        stage = "URL report lookup"
        report_response = requests.get(
            f"{base_url}/urls/{url_id}", headers=headers, timeout=20
        )
        report_response.raise_for_status()
        report_body = report_response.json()
        report_attributes = (report_body.get("data") or {}).get("attributes") or {}
        report_stats = report_attributes.get("last_analysis_stats") or analysis_attributes.get("stats") or {}
        if not isinstance(report_stats, dict) or not report_stats:
            return _unavailable("VirusTotal returned no completed URL reputation statistics.")
        stats = report_stats
        if not isinstance(stats, dict) or not stats:
            return _unavailable("VirusTotal returned no completed engine statistics for this URL.")
        malicious = int(stats.get("malicious", 0) or 0)
        suspicious = int(stats.get("suspicious", 0) or 0)
        harmless = int(stats.get("harmless", 0) or 0)
        undetected = int(stats.get("undetected", 0) or 0)
        verdict = "flag" if malicious > 0 or suspicious > 0 else "accept"
        reasons = [
            f"VirusTotal engines: {malicious} malicious, {suspicious} suspicious, "
            f"{harmless} harmless, {undetected} undetected."
        ]
        if verdict == "flag":
            reasons.insert(0, "VirusTotal reported malicious or suspicious detections.")
        return {
            "provider": "VirusTotal",
            "status": "completed",
            "verdict": verdict,
            "score": malicious + suspicious,
            "stats": {"malicious": malicious, "suspicious": suspicious, "harmless": harmless, "undetected": undetected},
            "analysis_id": analysis_id,
            "reasons": reasons,
            "scope": "VirusTotal public URL reputation scan; the submitted URL is shared with VirusTotal.",
            "scanned_at": datetime.now(timezone.utc),
        }
    except Exception as exc:
        # Return the exact request stage and safe provider error details.
        # Never include request headers, since they contain the API key.
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        error_code = ""
        error_message = ""
        if response is not None and status is None:
            status = getattr(response, "status", None)
        if response is not None:
            try:
                error_body = response.json()
                error = error_body.get("error") or {}
                error_code = str(error.get("code") or "")
                error_message = str(error.get("message") or "")
            except (AttributeError, TypeError, ValueError):
                pass
        detail = f"VirusTotal {stage} failed (HTTP {status}" if status else f"VirusTotal {stage} failed"
        if error_code:
            detail += f", {error_code}"
        detail += ")"
        if error_message:
            detail += f": {error_message}"
        if status == 401:
            detail += ". Check that the configured API key is valid and active."
        elif status == 403:
            detail += ". VirusTotal denied this specific API operation; this response alone does not establish that the account plan is the cause."
        elif status == 429:
            detail += ". VirusTotal rate limit exceeded; wait before retrying."
        else:
            detail += f" ({type(exc).__name__})."
        detail += " Approval is blocked until a scan completes."
        result = _unavailable(detail)
        result.update({"stage": stage, "http_status": status, "error_code": error_code or None})
        return result

# Backward compatibility for existing imports; this now performs a real URL scan.
scan_source_metadata = scan_source_url
