import time

from services.discord_rpc import DiscordPresence, PAGE_STATUS


def test_without_application_id_rpc_is_silently_disabled():
    rpc = DiscordPresence(enabled=True, application_id="")
    rpc.start()
    rpc.set_page(1)
    rpc.in_game("1.21.1", "FiercyZombi")
    rpc.stop()
    assert rpc.status == "no_app_id"


def test_disabled_rpc_never_starts_a_thread():
    rpc = DiscordPresence(enabled=False, application_id="123456789012345678")
    rpc.start()
    assert rpc._thread is None and rpc.status == "disabled"


def test_missing_discord_does_not_raise_and_stops_quickly():
    rpc = DiscordPresence(enabled=True, application_id="123456789012345678")
    rpc.start()
    rpc.set_page(2)
    rpc.launching("1.21.1")
    time.sleep(0.6)
    started = time.time()
    rpc.stop()
    assert time.time() - started < 3
    assert rpc.status in {"waiting", "no_library", "idle", "connected"}


def test_every_launcher_page_has_a_status_text():
    assert set(PAGE_STATUS) == {0, 1, 2, 3, 4}


def test_payload_contains_buttons_and_limits_text():
    rpc = DiscordPresence(enabled=False, application_id="1")
    presence = rpc._make("x" * 400, "state", "minecraft", "k", 100)
    payload = presence.payload(rpc._buttons)
    assert len(payload["details"]) <= 128
    assert all(b["url"].startswith("https://") for b in payload["buttons"])
    assert payload["start"] == 100
