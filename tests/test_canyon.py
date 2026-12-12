import httpx
import pytest

from screen.canyon import RequestFailed, connect

DEPLOYMENT = "https://app.canyonos.ai/guard/v1/deployments/dep-1"
ROUTE = f"{DEPLOYMENT}/wf-1"


def test_a_platform_deployment_is_called_at_its_url_and_status(monkeypatch):
    monkeypatch.setenv("SCREEN_API_KEY", "cos_test")
    canyon = connect(deployment=ROUTE + "/")

    assert canyon.route == ROUTE
    assert canyon.status_url == f"{DEPLOYMENT}/status"
    assert canyon.http.headers["Authorization"] == "Bearer cos_test"


def test_a_platform_deployment_serves_no_trace(monkeypatch):
    monkeypatch.setenv("SCREEN_API_KEY", "cos_test")
    canyon = connect(deployment=ROUTE)
    canyon.http = httpx.Client(transport=httpx.MockTransport(lambda request: pytest.fail(f"called {request.url}")))

    with pytest.raises(RequestFailed):
        canyon.trace("req-1", 0)


def test_an_answer_that_is_not_json_is_a_failed_request(monkeypatch):
    monkeypatch.setenv("SCREEN_API_KEY", "cos_test")
    canyon = connect(deployment=ROUTE)
    canyon.http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text="<html></html>")))

    with pytest.raises(RequestFailed):
        canyon._send("GET", f"{DEPLOYMENT}/status/req-1")

