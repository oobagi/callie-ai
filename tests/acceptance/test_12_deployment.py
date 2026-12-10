"""Scenario 12, Deployment: HTTPS, two app instances, `/server_info/` shows non-secret config
(docs/architecture.md#deployment). The redeploy check is manual (docs/acceptance.md)."""

import json
import re

import pytest

SECRET = re.compile(r"(re_[A-Za-z0-9_]{16,}|sk-[A-Za-z0-9]{16,}|SECRET_KEY|PASSWORD|postgres://)")


def test_server_info_is_non_secret(site):
    page = site.new_page()
    response = page.goto("/server_info/")
    assert response.status == 200
    body = response.text()
    info = json.loads(body)
    assert {"instance", "git_sha", "django", "python"} <= info.keys()
    assert not SECRET.search(body), SECRET.search(body)
    if site.hosted:
        assert info["django"]["debug"] is False
        assert info["request_is_secure"] is True


@pytest.mark.hosted_only
def test_https_and_two_instances(site):
    page = site.new_page()
    assert site.url.startswith("https://")
    plain = page.context.request.get(
        site.url.replace("https://", "http://") + "/healthz/", max_redirects=0
    )
    assert plain.status in (301, 302, 307, 308) or plain.url.startswith("https://")
    seen = set()
    for _ in range(40):
        reply = page.context.request.get(
            f"{site.url}/server_info/", headers={"Connection": "close"}
        )
        seen.add(reply.json()["instance"])
        if len(seen) > 1:
            break
    # Cloud Run's hostname is "localhost" in every instance, so this needs INSTANCE_NAME set per
    # instance. Otherwise check min instances by hand (docs/acceptance.md, Hosted run).
    assert len(seen) >= 2, f"/server_info/ instance names: {seen}"
