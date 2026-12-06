"""Routing and health surface."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_health_endpoint_checks_the_database(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_openapi_documents_both_endpoints(client):
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]
    assert "/api/mini/podcast/episodes/{episode_id}/play-url" in paths
    assert "/podcast/audio/{filename}" in paths
    assert "get" in paths["/api/mini/podcast/episodes/{episode_id}/play-url"]
    assert "get" in paths["/podcast/audio/{filename}"]


def test_stable_link_is_not_writable(client):
    assert client.post("/podcast/audio/ep.mp3").status_code == 405


def test_unknown_route_is_404(client):
    assert client.get("/podcast/audio").status_code in (404, 405)


def test_app_can_be_built_from_environment(settings):
    application = create_app(settings)
    try:
        with TestClient(application) as client:
            assert client.get("/healthz").status_code == 200
    finally:
        application.state.engine.dispose()
