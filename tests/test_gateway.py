from packy_bridge.gateway import require_gateway_key


def test_gateway_key_accepts_bearer(client_request, sample_config):
    request = client_request(headers={"authorization": "Bearer client-key"})
    assert require_gateway_key(request, sample_config) is None


def test_gateway_key_rejects_invalid(client_request, sample_config):
    request = client_request(headers={"x-api-key": "wrong"})
    response = require_gateway_key(request, sample_config)
    assert response.status_code == 401
