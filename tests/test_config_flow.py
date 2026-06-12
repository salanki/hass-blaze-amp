from __future__ import annotations

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.blaze_amp.const import DOMAIN

from .helpers import FakeClient


@pytest.fixture(autouse=True)
def _patch_client(monkeypatch, enable_custom_integrations):
    monkeypatch.setattr(
        "custom_components.blaze_amp.config_flow.BlazeAmpClient",
        lambda *a, **k: FakeClient(),
    )


async def test_user_flow_creates_entry(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "10.0.0.5", CONF_PORT: 7621}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Blaze Kitchen-WineRoom"
    assert result["data"] == {CONF_HOST: "10.0.0.5", CONF_PORT: 7621}
    assert result["result"].unique_id == "2542060703P00138"


async def test_user_flow_cannot_connect(hass, monkeypatch):
    from custom_components.blaze_amp.pyblazeamp import BlazeAmpError

    class DeadClient(FakeClient):
        async def async_get(self, params):
            raise BlazeAmpError("no route")

    monkeypatch.setattr(
        "custom_components.blaze_amp.config_flow.BlazeAmpClient",
        lambda *a, **k: DeadClient(),
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "10.0.0.9"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_reconfigure_updates_host(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: "10.0.0.5", CONF_PORT: 7621},
        unique_id="2542060703P00138",
    )
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "10.0.0.8", CONF_PORT: 7621}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_HOST] == "10.0.0.8"
    # No second entry created.
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_reconfigure_wrong_device_aborts(hass, monkeypatch):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: "10.0.0.5", CONF_PORT: 7621},
        unique_id="DIFFERENT-SERIAL",
    )
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "10.0.0.8", CONF_PORT: 7621}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    # Host must NOT change when the serial doesn't match.
    assert entry.data[CONF_HOST] == "10.0.0.5"


async def test_duplicate_serial_aborts(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: "10.0.0.5", CONF_PORT: 7621},
        unique_id="2542060703P00138",
    )
    existing.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "10.0.0.7"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    # Host update should be pushed onto the existing entry.
    assert existing.data[CONF_HOST] == "10.0.0.7"
