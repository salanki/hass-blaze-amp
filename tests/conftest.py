from __future__ import annotations

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.blaze_amp.const import DOMAIN

from .helpers import BLAZE_PARAMS, FakeClient


@pytest.hookimpl(trylast=True)
def pytest_runtest_setup(item):
    """Re-enable sockets for tests marked ``live`` so they reach a real amp.

    pytest-homeassistant-custom-component installs a setup hook that disables
    sockets before every test. Ours runs after (``trylast=True``) and undoes it
    for live tests only.
    """
    if item.get_closest_marker("live") is not None:
        import socket

        import pytest_socket

        pytest_socket.enable_socket()
        socket.socket.connect = pytest_socket._true_connect


@pytest.fixture(scope="session", autouse=True)
def _prewarm_aiohttp_shutdown_thread():
    """Pre-create + close an aiohttp session once at session start.

    pytest-homeassistant-custom-component strictly checks for new threads per
    test; aiohttp spawns a daemon shutdown thread on first session close.
    Touching it once at session scope keeps the per-test thread diff empty.
    """
    import asyncio

    import aiohttp

    async def _poke():
        session = aiohttp.ClientSession()
        await session.close()

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_poke())
    finally:
        loop.close()
    yield


@pytest.fixture
def blaze_params() -> dict[str, str]:
    return dict(BLAZE_PARAMS)


@pytest.fixture
def fake_client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def setup_integration(hass, enable_custom_integrations, monkeypatch):
    """Set up the integration backed by a FakeClient; returns (entry, client)."""

    async def _setup(params: dict[str, str] | None = None, before_setup=None):
        client = FakeClient(params)
        monkeypatch.setattr(
            "custom_components.blaze_amp.BlazeAmpClient",
            lambda *a, **k: client,
        )
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_HOST: "10.0.0.5", CONF_PORT: 7621},
            unique_id=client.params["SYSTEM.DEVICE.SERIAL"],
            title="Amp",
        )
        entry.add_to_hass(hass)
        if before_setup is not None:
            before_setup(entry)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry, client

    return _setup
