"""What is recorded about a signed-in user's requests, and from which address."""
from types import SimpleNamespace

import pytest

from shared.audit import request_origin, user_activity as ua


def _request(host, forwarded=None):
    headers = {"x-forwarded-for": forwarded} if forwarded else {}
    return SimpleNamespace(client=SimpleNamespace(host=host), headers=headers)


def test_a_forwarded_header_is_believed_only_for_the_configured_number_of_proxies():
    request = _request("10.0.0.1", "198.51.100.9, 203.0.113.5")
    assert request_origin.client_ip(request, trusted_hops=0) == "10.0.0.1"          # anyone can send the header
    assert request_origin.client_ip(request, trusted_hops=1) == "203.0.113.5"
    assert request_origin.client_ip(request, trusted_hops=2) == "198.51.100.9"
    assert request_origin.client_ip(request, trusted_hops=5) == "10.0.0.1"


@pytest.mark.parametrize("method,path,disposition,kind", [
    ("POST", "/v1/cts/review/abc/decide", "", "ACTION"),
    ("DELETE", "/v1/admin/users/u1", "", "ACTION"),
    ("GET", "/v1/cts/reports/custody/csv", 'attachment; filename="custody.csv"', "DOWNLOAD"),
    ("GET", "/v1/cts/reports/custody", "", None),                 # looking is covered by the page record
    ("POST", "/v1/activity/page", "", None),
    ("POST", "/v1/auth/refresh", "", None),
    ("POST", "/v1/cts/review/heartbeat", "", None),
])
def test_actions_and_downloads_are_recorded_background_traffic_is_not(method, path, disposition, kind):
    assert ua.kind_of(method, path, disposition) == kind


def test_an_account_number_in_an_address_is_never_stored():
    assert ua.safe_path("/v1/cts/accounts/12345678901234/status") == "/v1/cts/accounts/****1234/status"
    assert ua.safe_path("/v1/cts/review/8920b90d-9d0b-433f-9ba6-3748b819b866") == \
        "/v1/cts/review/8920b90d-9d0b-433f-9ba6-3748b819b866"
