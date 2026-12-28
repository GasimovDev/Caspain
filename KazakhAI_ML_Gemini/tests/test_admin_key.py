import pytest

ADMIN = ["/api/v1/admin/refresh", "/api/v1/admin/weather"]

@pytest.mark.parametrize("path", ADMIN)
def test_only_the_right_key_opens(client, path):
    assert client.post(path).status_code == 401
    assert client.post(path, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.post(path, headers={"X-API-Key": "ключ".encode()}).status_code == 401
    assert client.post(path, headers={"X-API-Key": "test-admin-key"}).status_code == 200

@pytest.mark.parametrize("path", ADMIN)
def test_closed_when_no_key_is_set(client, monkeypatch, path):
    monkeypatch.setenv("ADMIN_API_KEY", "")
    assert client.post(path, headers={"X-API-Key": ""}).status_code == 503
