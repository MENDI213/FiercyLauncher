from __future__ import annotations

import sys
import types

try:
    import PyQt5.QtCore  # noqa: F401
except ModuleNotFoundError:
    pyqt5 = types.ModuleType("PyQt5")
    qtcore = types.ModuleType("PyQt5.QtCore")

    class FakeQThread:
        pass

    qtcore.QThread = FakeQThread
    qtcore.pyqtSignal = lambda *_args, **_kwargs: None
    pyqt5.QtCore = qtcore
    sys.modules.setdefault("PyQt5", pyqt5)
    sys.modules.setdefault("PyQt5.QtCore", qtcore)

import services.github_service as github_service
class FakeResponse:
    def __init__(self, payload, status_code=200, headers=None, text=""):
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text
        self.url = "https://api.github.com/repos/MENDI213/FiercyLauncher/releases?per_page=20"

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def close(self):
        pass


def test_release_list_supports_prereleases(monkeypatch, tmp_path):
    monkeypatch.setattr(github_service, "_release_cache_path", lambda: tmp_path / "release-cache.json")
    calls = []
    release = {
        "tag_name": "v1.0.3.0-beta.1",
        "draft": False,
        "body": "beta",
        "html_url": "https://github.com/MENDI213/FiercyLauncher/releases/tag/v1.0.3.0-beta.1",
        "assets": [{
            "name": "FiercyLauncher-source.zip",
            "size": 1000,
            "digest": "sha256:" + "a" * 64,
            "browser_download_url": "https://github.com/MENDI213/FiercyLauncher/releases/download/v1.0.3.0-beta.1/FiercyLauncher-source.zip",
        }],
    }

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse([release])

    monkeypatch.setattr(github_service.requests, "get", fake_get)
    result = github_service.check_latest_release(
        "https://api.github.com/repos/MENDI213/FiercyLauncher/releases?per_page=20"
    )
    assert result["latest_version"] == "1.0.3.0-beta.1"
    assert result["update_available"] is True
    assert calls[0][1]["allow_redirects"] is False


def test_github_redirect_to_untrusted_host_is_rejected(monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return FakeResponse({}, 302, {"Location": "https://example.invalid/secret"})

    monkeypatch.setattr(github_service.requests, "get", fake_get)
    try:
        github_service._safe_github_get(
            "https://raw.githubusercontent.com/MENDI213/FiercyLauncher/main/content/news.json",
            allowed_hosts={"raw.githubusercontent.com"},
        )
    except ValueError as exc:
        assert "небезопасный" in str(exc)
    else:
        raise AssertionError("Untrusted GitHub redirect must be rejected")
    assert len(calls) == 1


def _sample_release(tag="v1.0.3.0-beta.1"):
    return {
        "tag_name": tag,
        "draft": False,
        "body": "cached release",
        "html_url": f"https://github.com/MENDI213/FiercyLauncher/releases/tag/{tag}",
        "assets": [{
            "name": "FiercyLauncher-source.zip",
            "size": 1000,
            "digest": "sha256:" + "b" * 64,
            "browser_download_url": f"https://github.com/MENDI213/FiercyLauncher/releases/download/{tag}/FiercyLauncher-source.zip",
        }],
    }


def test_release_check_reuses_fresh_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(github_service, "_release_cache_path", lambda: tmp_path / "release-cache.json")
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return FakeResponse([_sample_release()])

    monkeypatch.setattr(github_service.requests, "get", fake_get)
    url = "https://api.github.com/repos/MENDI213/FiercyLauncher/releases?per_page=20"
    first = github_service.check_latest_release(url)
    second = github_service.check_latest_release(url)
    assert first["update_available"] is True
    assert second["latest_version"] == first["latest_version"]
    assert len(calls) == 1


def test_release_check_uses_verified_cache_after_rate_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(github_service, "_release_cache_path", lambda: tmp_path / "release-cache.json")
    url = "https://api.github.com/repos/MENDI213/FiercyLauncher/releases?per_page=20"
    github_service._write_release_cache(url, [_sample_release()], checked_at=github_service.time.time() - 3600)

    def rate_limited_get(_url, **_kwargs):
        return FakeResponse({}, status_code=403, headers={"X-RateLimit-Remaining": "0"}, text="API rate limit exceeded")

    monkeypatch.setattr(github_service.requests, "get", rate_limited_get)
    result = github_service.check_latest_release(url)
    assert result["update_available"] is True
    assert result["metadata_stale"] is True
    assert "кеш" in result["metadata_warning"]


def test_release_rate_limit_without_cache_raises_friendly_error(monkeypatch, tmp_path):
    monkeypatch.setattr(github_service, "_release_cache_path", lambda: tmp_path / "release-cache.json")
    url = "https://api.github.com/repos/MENDI213/FiercyLauncher/releases?per_page=20"

    def rate_limited_get(_url, **_kwargs):
        return FakeResponse({}, status_code=403, headers={"X-RateLimit-Remaining": "0"}, text="API rate limit exceeded")

    monkeypatch.setattr(github_service.requests, "get", rate_limited_get)
    try:
        github_service.check_latest_release(url)
    except github_service.GitHubRateLimitError as exc:
        assert "ограничил" in str(exc)
    else:
        raise AssertionError("Expected a friendly rate-limit error")
