import pytest

from services.fiercycity_catalog import CatalogError, validate_catalog


def test_catalog_accepts_multiple_builds_and_normalizes_capabilities():
    catalog = validate_catalog({
        "schema": 2, "catalog_version": 3, "builds": [
            {"id": "Build-One", "name": "One", "manifest": {"provider": "github_raw",
             "url": "https://example.com/manifest.json"}, "capabilities": {"mods": 1},
             "operations": ["install", "update", "install"]},
            {"id": "build-two", "name": "Two"},
        ]
    })
    assert [item["id"] for item in catalog["builds"]] == ["build-one", "build-two"]
    assert catalog["builds"][0]["capabilities"]["mods"] is True
    assert catalog["builds"][0]["operations"] == ["install", "update"]


def test_catalog_rejects_duplicate_ids_and_non_https_manifests():
    with pytest.raises(CatalogError):
        validate_catalog({"schema": 2, "builds": [
            {"id": "same", "name": "One"}, {"id": "same", "name": "Two"}
        ]})
    with pytest.raises(CatalogError):
        validate_catalog({"schema": 2, "builds": [
            {"id": "one", "name": "One", "manifest": {"url": "http://example.com/m.json"}}
        ]})
