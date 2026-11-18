from fastapi.testclient import TestClient

from app.main import create_app


client = TestClient(create_app())
BASE = "/api/v1"
MISSION = "angola-southern-drought-candidate"


def test_health_and_missions() -> None:
    assert client.get(f"{BASE}/health").json() == {"status": "ok", "version": "0.1.0"}
    body = client.get(f"{BASE}/missions").json()
    assert body["items"][0]["id"] == MISSION
    assert body["items"][0]["status"] == "candidate"


def test_observations_filter_and_mock_labelling() -> None:
    response = client.get(
        f"{BASE}/missions/{MISSION}/observations",
        params={"region": "Cunene", "variable": "temperature", "start": "2019-02", "end": "2019-03"},
    )
    assert response.status_code == 200
    body = response.json()
    assert [point["month"] for point in body["observations"]] == ["2019-02", "2019-03"]
    assert body["observations"][0] == {"month": "2019-02", "value": None, "quality": "missing"}
    assert "MOCK" in body["source"]["version"]
    assert any("MOCK" in limitation for limitation in body["metadata"]["limitations"])


def test_analysis_and_scenario_are_explicitly_mock() -> None:
    analysis = client.get(f"{BASE}/missions/{MISSION}/analysis", params={"region": "Cunene"})
    scenario = client.get(
        f"{BASE}/missions/{MISSION}/scenario", params={"region": "Huíla", "scenario_id": "rain-minus-30"}
    )
    assert analysis.status_code == scenario.status_code == 200
    assert analysis.json()["evidence_status"] == "pending"
    assert any("MOCK" in limitation for limitation in analysis.json()["limitations"])
    assert any("MOCK" in limitation for limitation in scenario.json()["limitations"])


def test_domain_errors_use_the_public_envelope() -> None:
    cases = [
        (f"{BASE}/missions/nope/analysis?region=Cunene", 404, "MISSION_NOT_FOUND"),
        (f"{BASE}/missions/{MISSION}/observations?region=Cunene&variable=nope", 422, "INVALID_QUERY"),
        (f"{BASE}/missions/{MISSION}/observations?region=Namibe&variable=soil_moisture", 404, "DATA_NOT_AVAILABLE"),
        (f"{BASE}/missions/{MISSION}/observations?region=Cunene&variable=ndvi&start=2019-13", 422, "INVALID_QUERY"),
        (f"{BASE}/missions/{MISSION}/scenario?region=Cunene&scenario_id=nope", 404, "SCENARIO_NOT_FOUND"),
    ]
    for path, status, code in cases:
        response = client.get(path)
        assert response.status_code == status
        assert response.json()["error"]["code"] == code


def test_unknown_route_uses_error_envelope() -> None:
    response = client.get(f"{BASE}/nothing")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_explanation_is_grounded_and_has_safe_fallback() -> None:
    response = client.post(
        f"{BASE}/missions/{MISSION}/explanation",
        json={"region": "Cunene", "question": "O que mudou?", "audience": "explorer"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "fallback"
    assert body["provider"] == "deterministic-safe-fallback"
    assert body["grounded"] is True
    assert body["evidence"]
    assert all(item["status"] == "mock" for item in body["evidence"])
    assert any("não são observações NASA" in caveat for caveat in body["caveats"])


def test_versioned_openapi_yaml_is_downloadable() -> None:
    response = client.get("/openapi.yaml")
    assert response.status_code == 200
    assert "openapi: 3.1.0" in response.text
    assert "MOCK" in response.text
