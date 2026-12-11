import json
from unittest import mock

import pytest
from django.core.cache import cache
from django.db import connection
from django.test import override_settings

from config import views

SECRET = "s3cret-key-that-must-not-leak"
DB_PASSWORD = "db-password-that-must-not-leak"

GEODATA = {
    "ip": "203.0.113.7",
    "city": "Council Bluffs",
    "region": "Iowa",
    "country": "US",
    "country_name": "United States",
    "latitude": 41.26,
    "longitude": -95.86,
    "org": "Google LLC",
    "token": "geodata-field-not-on-the-allowlist",
}


@pytest.fixture(autouse=True)
def clear_cache(db):
    cache.clear()


@pytest.fixture
def fake_geodata():
    response = mock.MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = json.dumps(GEODATA).encode()
    with mock.patch("config.views.urllib.request.urlopen", return_value=response) as urlopen:
        yield urlopen


@pytest.mark.django_db
def test_healthz_ok(client):
    response = client.get("/healthz/")
    assert response.status_code == 200
    assert response.content == b"ok\n"


@pytest.mark.django_db
def test_healthz_503_when_database_down(client):
    with mock.patch.object(connection, "ensure_connection", side_effect=Exception("down")):
        response = client.get("/healthz/")
    assert response.status_code == 503


@pytest.mark.django_db
@override_settings(ALLOWED_HOSTS=["callie.example.com"], SECURE_SSL_REDIRECT=True)
def test_healthz_skips_allowed_hosts_and_https_redirect(client):
    response = client.get("/healthz/", HTTP_HOST="10.128.0.5")
    assert response.status_code == 200
    # Other paths still get both checks.
    assert client.get("/server_info/", HTTP_HOST="10.128.0.5").status_code == 400
    redirect = client.get("/server_info/", HTTP_HOST="callie.example.com")
    assert redirect.status_code == 301
    assert redirect["Location"].startswith("https://")


@pytest.mark.django_db
def test_server_info_shows_instance_and_geodata(client, fake_geodata, settings):
    settings.INSTANCE_NAME = "callie-web-1"
    data = client.get("/server_info/").json()
    assert data["instance"] == "callie-web-1"
    assert data["server_geodata"]["city"] == "Council Bluffs"
    assert data["server_geodata"]["latitude"] == 41.26
    assert "token" not in data["server_geodata"]
    # Cached: a second view doesn't call the lookup service again.
    client.get("/server_info/")
    assert fake_geodata.call_count == 1


@pytest.mark.django_db
def test_server_info_survives_geodata_failure(client):
    with mock.patch("config.views.urllib.request.urlopen", side_effect=OSError("offline")):
        response = client.get("/server_info/")
    assert response.status_code == 200
    assert response.json()["server_geodata"] == {"error": "unavailable"}


@pytest.mark.django_db
def test_server_info_treats_an_error_body_as_unavailable(client):
    response = mock.MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = json.dumps(
        {"ip": "127.0.0.1", "error": True, "reason": "Reserved IP Address"}
    ).encode()
    with mock.patch("config.views.urllib.request.urlopen", return_value=response):
        data = client.get("/server_info/").json()
    assert data["server_geodata"] == {"error": "unavailable"}


@pytest.mark.django_db
def test_server_info_leaks_no_secrets(client, fake_geodata, settings, monkeypatch):
    settings.SECRET_KEY = SECRET
    monkeypatch.setitem(settings.DATABASES["default"], "PASSWORD", DB_PASSWORD)
    monkeypatch.setenv("SOME_API_KEY", "env-secret-that-must-not-leak")
    client.cookies["sessionid"] = "session-id-that-must-not-leak"

    body = client.get("/server_info/").content.decode()

    for secret in (
        SECRET,
        DB_PASSWORD,
        "env-secret-that-must-not-leak",
        "session-id-that-must-not-leak",
        "geodata-field-not-on-the-allowlist",
    ):
        assert secret not in body
    for word in ("SECRET_KEY", "PASSWORD", "DATABASE_URL", "sessionid"):
        assert word.lower() not in body.lower()
    data = json.loads(body)
    assert set(data) == {
        "instance",
        "git_sha",
        "server_geodata",
        "django",
        "python",
        "request_is_secure",
    }
    assert set(data["server_geodata"]) <= set(views.GEODATA_FIELDS)


def test_production_settings_defaults(settings):
    assert settings.SESSION_ENGINE == "django.contrib.sessions.backends.db"
    assert settings.CACHES["default"]["BACKEND"] == "django.core.cache.backends.db.DatabaseCache"
    assert settings.MIDDLEWARE[0] == "config.middleware.HealthCheckMiddleware"


@pytest.mark.django_db
def test_server_info_names_each_cloud_run_instance(client, fake_geodata, settings, monkeypatch):
    from config import views

    settings.INSTANCE_NAME = ""
    monkeypatch.setenv("K_REVISION", "callie-web-00042-abc")
    views._cloud_run_instance.cache_clear()
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = b"0087244a80a1b2c3d4e5f6"
    with mock.patch("config.views.urllib.request.urlopen", return_value=response) as urlopen:
        assert client.get("/server_info/").json()["instance"] == (
            "callie-web-00042-abc/0087244a80a1"
        )
    assert urlopen.call_args_list[0].args[0].get_header("Metadata-flavor") == "Google"
    views._cloud_run_instance.cache_clear()
