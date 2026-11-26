from backend.scraping import security_scan
class FakeResponse:
    def __init__(self, body, status_code=200):
        self.body = body
        self.status_code = status_code
    def raise_for_status(self):
        if self.status_code >= 400:
            error = security_scan.requests.HTTPError(f"HTTP {self.status_code}")
            error.response = self
            raise error
    def json(self):
        return self.body

def test_virustotal_api_v3_submission_and_analysis(monkeypatch):
    calls = []
    analysis_responses = iter([
        FakeResponse(dict(data=dict(attributes=dict(status="queued")))),
        FakeResponse(dict(data=dict(attributes=dict(status="completed", stats=dict(malicious=1, suspicious=0))))),
    ])

    def fake_post(url, **kwargs):
        calls.append(("POST", url, kwargs))
        return FakeResponse({"data": {"id": "analysis-1"}})

    def fake_get(url, **kwargs):
        calls.append(("GET", url, kwargs))
        if "/analyses/" in url:
            return next(analysis_responses)
        return FakeResponse(dict(data=dict(attributes=dict(last_analysis_stats=dict(malicious=1, suspicious=0, harmless=20, undetected=4)))))

    monkeypatch.setattr(security_scan.requests, "post", fake_post)
    monkeypatch.setattr(security_scan.requests, "get", fake_get)
    monkeypatch.setattr(security_scan.time, "sleep", lambda _seconds: None)
    result = security_scan.scan_source_url({"url": "https://example.com/report"}, api_key="test-api-key-1234567890")

    assert result["provider"] == "VirusTotal"
    assert result["status"] == "completed"
    assert result["verdict"] == "flag"
    assert result["stats"]["malicious"] == 1
    assert calls[0][0:2] == ("POST", "https://www.virustotal.com/api/v3/urls")
    assert calls[0][2]["data"] == {"url": "https://example.com/report"}
    assert calls[0][2]["headers"]["x-apikey"] == "test-api-key-1234567890"
    assert [call[1] for call in calls[1:3]] == [
        "https://www.virustotal.com/api/v3/analyses/analysis-1",
        "https://www.virustotal.com/api/v3/analyses/analysis-1",
    ]
    assert calls[3][1] == "https://www.virustotal.com/api/v3/urls/aHR0cHM6Ly9leGFtcGxlLmNvbS9yZXBvcnQ"


def test_virustotal_scan_requires_configured_key(monkeypatch):
    monkeypatch.setattr(security_scan, "_configured_api_key", lambda _api_key=None: None)
    result = security_scan.scan_source_url({"url": "https://example.com/report"})
    assert result["status"] == "unavailable"
    assert result["verdict"] == "unavailable"
    assert "API key" in result["reasons"][0]


def test_virustotal_403_reports_api_stage_and_provider_message(monkeypatch):
    monkeypatch.setattr(security_scan, "_configured_api_key", lambda _api_key=None: "test-api-key-1234567890")
    response = FakeResponse({"error": {
        "code": "ForbiddenError",
        "message": "You are not allowed to perform the requested operation.",
    }}, status_code=403)
    monkeypatch.setattr(security_scan.requests, "post", lambda *_args, **_kwargs: response)

    result = security_scan.scan_source_url({"url": "https://example.com/report"})

    reason = result["reasons"][0]
    assert result["status"] == "unavailable"
    assert result["stage"] == "URL submission"
    assert result["http_status"] == 403
    assert result["error_code"] == "ForbiddenError"
    assert "URL submission failed (HTTP 403, ForbiddenError)" in reason
    assert "You are not allowed to perform the requested operation." in reason
    assert "does not establish that the account plan is the cause" in reason

def test_virustotal_report_403_identifies_report_endpoint(monkeypatch):
    monkeypatch.setattr(security_scan, "_configured_api_key", lambda _api_key=None: "test-api-key-1234567890")
    monkeypatch.setattr(security_scan.requests, "post", lambda *_args, **_kwargs: FakeResponse({"data": {"id": "analysis-1"}}))
    monkeypatch.setattr(security_scan.requests, "get", lambda *_args, **_kwargs: FakeResponse({"error": {"code": "ForbiddenError", "message": "Forbidden"}}, status_code=403))

    result = security_scan.scan_source_url({"url": "https://example.com/report"})

    assert "analysis status lookup failed (HTTP 403, ForbiddenError)" in result["reasons"][0]
