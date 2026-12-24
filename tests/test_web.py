from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import app
from app.web import add_web


def test_serves_the_built_ui_and_nothing_else(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index.js").write_text("let ui")
    (tmp_path / "index.html").write_text("<title>Genie</title>")
    (tmp_path.parent / "secret.txt").write_text("secret")
    site = FastAPI()
    add_web(site, tmp_path)
    client = TestClient(site)

    page = client.get("/")
    assert page.text == "<title>Genie</title>"
    assert page.headers["cache-control"] == "no-cache"
    assert client.get("/assets/index.js").text == "let ui"
    outside = "/assets/%2e%2e/%2e%2e/secret.txt"
    for path in ("/api/nope", "/mcp", "/health", "/assets/nope.js", outside):
        assert client.get(path).status_code == 404, path


def test_starts_without_a_build(tmp_path):
    site = FastAPI()
    add_web(site, tmp_path / "missing")
    assert TestClient(site).get("/").status_code == 404


def test_api_paths_are_not_shadowed():
    client = TestClient(app, follow_redirects=False)
    unknown = client.get("/api/nope")
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "Not Found"})
    assert client.post("/mcp").status_code == 401
    assert client.get("/health/").headers["location"].endswith("/health")
    assert client.get("/api/profile").json()["code"] == "not_authenticated"
