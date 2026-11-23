from backend import security_scan
class FakeResponse:
    def __init__(self, body):
        self.body = body
    def raise_for_status(self):
        pass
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
