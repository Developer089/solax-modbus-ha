"""Local charger HTTP tests. No connection to a charger or cloud service."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import pytest
from aiohttp import web
from homeassistant.components.diagnostics import REDACTED
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.solax_hybrid_modbus.const import DOMAIN
from custom_components.solax_hybrid_modbus.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.solax_hybrid_modbus.evc import (
    CURRENT,
    MODE,
    ChargerClient,
    ChargerError,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")
SECRET = "dummy&private+value"


class Dongle:
    """Anonymised G1 idle sample. Identifiers, clock and unrelated fields removed."""

    def __init__(self):
        self.info = [11.000, 1, "C3110MASKED", 1, 1.13, 1.01, 0, 0, 0, 1]
        self.data = [
            0,
            0,
            24105,
            24175,
            24087,
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            20541,
            0,
            34,
            65499,
            41,
            64118,
            65443,
            65346,
            63837,
            0,
            17,
            0,
            0,
            15,
            0,
            0,
            0,
            0,
            0,
            4986,
            4984,
            4990,
        ] + [0] * 65
        self.settings = [0] * 97
        self.settings[76] = 16
        self.calls = []
        self.writes = []
        self.status = 200
        self.ignore = False
        self.delay = 0
        self.password = SECRET

    async def handle(self, request):
        assert request.path_qs == "/"
        args = await request.post()
        assert args["pwd"] == self.password or self.status != 200
        operation = args["optType"]
        self.calls.append(operation)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.status != 200:
            return web.Response(status=self.status, text=SECRET)
        if operation == "ReadRealTimeData":
            return web.json_response(
                {
                    "SN": SECRET,
                    "ver": "3.007.04",
                    "type": 1,
                    "Data": self.data,
                    "Information": self.info,
                    "QRContent": SECRET,
                },
                content_type="text/plain",
            )
        if operation == "ReadSetData":
            return web.json_response(self.settings)
        assert operation == "setReg"
        assert b"&data={" in await request.read()
        payload = json.loads(args["data"])
        assert payload["num"] == 1
        (command,) = payload["Data"]
        reg, val = command["reg"], command["val"]
        self.writes.append((reg, val))
        if not self.ignore:
            self.settings[{2: 1, 82: 76, 52: 1, 54: 3}[reg]] = int(val)
        return web.Response(text='Y:code,message:"success"}')


@pytest.fixture
async def dongle(aiohttp_server):
    device = Dongle()
    app = web.Application()
    app.router.add_post("/", device.handle)
    server = await aiohttp_server(app)
    device.host = server.make_url("/").authority
    return device


async def submit(hass, device):
    flow = hass.config_entries.flow
    menu = await flow.async_init(DOMAIN, context={"source": "user"})
    choice = await flow.async_configure(menu["flow_id"], {"next_step_id": "ev_charger"})
    form = await flow.async_configure(choice["flow_id"], {"next_step_id": "ev_http"})
    assert form["data_schema"].schema[CONF_PASSWORD].config["type"] == "password"
    result = await flow.async_configure(
        form["flow_id"], {CONF_HOST: device.host, CONF_PASSWORD: SECRET}
    )
    await hass.async_block_till_done()
    return result


async def controls(hass, entry, enabled):
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    assert form["step_id"] == "ev_charger"
    result = await flow.async_configure(
        form["flow_id"],
        {
            "scan_interval": 10,
            "timeout": 3,
            "controls_enabled": enabled,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def refresh(hass, runtime):
    runtime._next_poll = 0  # no 10 s pacing of the dongle in tests
    await runtime.async_refresh()
    await hass.async_block_till_done()


async def test_live_charger_saves_and_reloads_energy(hass, dongle, freezer, hass_storage):
    from .conftest import poll

    entry = (await submit(hass, dongle))["result"]
    runtime = entry.runtime_data
    sample = runtime.charger.decode(dongle.data)
    with patch.object(runtime, "_live", return_value=sample):
        await poll(hass, freezer, times=8)
    saved = hass_storage[runtime._store.key]["data"]["validator"]
    assert saved["keys"]["evc_energy_total"]["value"] == 2054.1
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data.data["evc_energy_total"] == 2054.1


@pytest.mark.parametrize("valid_time", [True, False])
async def test_legacy_charger_baseline_is_kept_on_upgrade(hass, dongle, valid_time):
    entry = (await submit(hass, dongle))["result"]
    runtime = entry.runtime_data
    await hass.config_entries.async_unload(entry.entry_id)
    await runtime._store.async_save(
        {"evc_energy_total": 2054.1, "time": runtime.last_success.timestamp() if valid_time else None}
    )
    dongle.data[14] = 40000
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.runtime_data.data["evc_energy_total"] == 2054.1
    assert entry.runtime_data.last_success is None
    assert "evc_status" not in entry.runtime_data.data
    dongle.data[14] = 20541
    await refresh(hass, entry.runtime_data)
    assert entry.runtime_data.last_success is not None


@pytest.mark.parametrize("bad_count", [0, 20540, 40000])
async def test_repeated_bad_energy_cannot_publish_new_session_data(hass, dongle, bad_count):
    entry = (await submit(hass, dongle))["result"]
    runtime = entry.runtime_data
    await refresh(hass, runtime)
    before = runtime.last_success
    dongle.data[14] = bad_count
    dongle.data[12] = 70
    for _ in range(3):
        await refresh(hass, runtime)
        assert not runtime.last_update_success
        assert runtime.last_success == before
        assert runtime.data["evc_energy_session"] == 0
        assert runtime.data["evc_energy_total"] == 2054.1
    dongle.data[14] = 20541
    await refresh(hass, runtime)
    assert runtime.last_update_success


def entity(hass, entry, domain, key):
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{entry.unique_id}-{key}")


async def test_idle_sample_read_only_and_redaction(hass, dongle, caplog):
    result = await submit(hass, dongle)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    runtime = entry.runtime_data
    assert runtime.update_interval.total_seconds() == 10
    assert dongle.calls == ["ReadRealTimeData"]
    # A lifetime counter without a stored baseline is published once a second
    # sample confirms it (validation.py, initial confirmation).
    assert hass.states.get(entity(hass, entry, "sensor", "evc_energy_total")).state == "unavailable"
    await refresh(hass, runtime)
    for key, value in {
        "evc_status": "available",
        MODE: "stop",
        "evc_power": "0",
        "evc_fault": "clear",
        "evc_voltage_l1": "241.05",
        "evc_voltage_l2": "241.75",
        "evc_voltage_l3": "240.87",
        "evc_energy_total": "2054.1",
        "evc_energy_session": "0.0",
        "evc_temperature": "17",
    }.items():
        assert hass.states.get(entity(hass, entry, "sensor", key)).state == value
    assert not entity(hass, entry, "select", MODE)
    with pytest.raises(HomeAssistantError):
        await runtime.write(MODE, 1)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["entry"]["data"][CONF_PASSWORD] == REDACTED
    assert diagnostics["entry"]["data"][CONF_HOST] == REDACTED
    visible = (
        str(diagnostics)
        + caplog.text
        + str(hass.states.async_all())
        + entry.title
        + entry.unique_id
    )
    assert SECRET not in visible and dongle.info[2] not in visible
    assert (await submit(hass, dongle))["reason"] == "already_configured"
    assert dongle.writes == []


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (401, "invalid_auth"),
        (405, "unsupported_charger"),
        (500, "charger_unreachable"),
        (200, "unsupported_charger"),
    ],
)
async def test_setup_errors_do_not_echo_password(hass, dongle, caplog, status, reason):
    dongle.status = status
    dongle.info[2] = "unknown"
    result = await submit(hass, dongle)
    assert result["errors"] == {"base": reason}
    assert SECRET not in str(result) + caplog.text
    assert dongle.calls == ["ReadRealTimeData"]


async def test_timeout_no_retry(hass, dongle):
    dongle.delay = 0.15
    client = ChargerClient(async_get_clientsession(hass), dongle.host, SECRET, timeout=0.05)
    with pytest.raises(ChargerError):
        await client.read()
    assert dongle.calls == ["ReadRealTimeData"]


async def test_reconfigure_never_prefills_secret_or_accepts_another_charger(hass, dongle):
    entry = (await submit(hass, dongle))["result"]
    flow = hass.config_entries.flow
    result = await flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    form = await flow.async_configure(result["flow_id"], {"next_step_id": "ev_http"})
    assert SECRET not in str(form["data_schema"].schema)
    dongle.info[2] = "C3110OTHER"
    result = await flow.async_configure(
        form["flow_id"], {CONF_HOST: dongle.host, CONF_PASSWORD: SECRET}
    )
    assert result["reason"] == "unique_id_mismatch"
    assert not dongle.writes


async def test_rejected_password_stops_polling_and_asks_for_a_new_one(
    hass, dongle, freezer, caplog
):
    from .conftest import poll

    entry = (await submit(hass, dongle))["result"]
    dongle.status = 401
    await refresh(hass, entry.runtime_data)
    assert not entry.runtime_data.last_update_success
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert (flow["context"]["source"], flow["step_id"]) == ("reauth", "reauth_confirm")
    calls = len(dongle.calls)
    await poll(hass, freezer, times=6)
    assert len(dongle.calls) == calls  # the rejected password is not sent again

    configure = hass.config_entries.flow.async_configure
    form = await configure(flow["flow_id"], {CONF_PASSWORD: SECRET})
    assert form["errors"] == {"base": "invalid_auth"}
    assert SECRET not in str(form["data_schema"].schema)
    dongle.status = 200
    dongle.password = "new&password"
    hass.config_entries.async_update_entry(entry, options={"timeout": 17})
    with patch(
        "custom_components.solax_hybrid_modbus.config_flow.ChargerClient", wraps=ChargerClient
    ) as client:
        result = await configure(flow["flow_id"], {CONF_PASSWORD: dongle.password})
    assert client.call_args.args[-1] == 17  # the timeout from the options
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data == {**entry.data, CONF_HOST: dongle.host, CONF_PASSWORD: dongle.password}
    assert entry.runtime_data.last_update_success
    assert SECRET not in caplog.text and dongle.password not in caplog.text


async def test_password_rejected_during_setup_asks_for_a_new_one(hass, dongle):
    entry = (await submit(hass, dongle))["result"]
    dongle.status = 403
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    dongle.status = 200
    dongle.info[2] = "C3110OTHER"
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_PASSWORD: SECRET}
    )
    assert result["reason"] == "unique_id_mismatch"


async def test_missing_current_setting_and_rate_limit(hass, dongle):
    dongle.settings = [0, 0]
    entry = (await submit(hass, dongle))["result"]
    await controls(hass, entry, True)
    runtime = entry.runtime_data
    with pytest.raises(HomeAssistantError):
        await runtime.write(CURRENT, 10)
    assert not dongle.writes
    for i in range(12):
        await runtime.write(MODE, 1 + i % 2)
    with pytest.raises(HomeAssistantError):
        await runtime.write(MODE, 3)
    await runtime.write(MODE, 0)
    assert len(dongle.writes) == 13 and dongle.writes[-1] == (2, "0")


async def test_g1_controls_and_readback(hass, dongle):
    entry = (await submit(hass, dongle))["result"]
    await controls(hass, entry, True)
    assert not dongle.writes
    switch = entity(hass, entry, "switch", MODE)
    select = entity(hass, entry, "select", MODE)
    number = entity(hass, entry, "number", CURRENT)
    assert hass.states.get(number).attributes["max"] == 16
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert hass.states.get(select).state == "green"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": select, "option": "fast"}, blocking=True
    )
    for _ in range(2):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": number, "value": 10}, blocking=True
        )
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    assert dongle.writes == [(2, "3"), (2, "1"), (82, "10"), (2, "0")]
    dongle.ignore = True
    runtime = entry.runtime_data
    with pytest.raises(HomeAssistantError):
        await runtime.write(MODE, 2)
    assert dongle.calls[-2:] == ["setReg", "ReadSetData"]
    assert hass.states.get(select).state == "stop"
    with pytest.raises(HomeAssistantError):
        await runtime.write(CURRENT, 17)
    await controls(hass, entry, False)
    with pytest.raises(HomeAssistantError):
        await runtime.write(MODE, 1)
    assert len(dongle.writes) == 5


async def test_hac_offsets_and_settings(hass, dongle):
    dongle.info[2] = "5030MMASKED"
    dongle.info[4] = 2.03
    dongle.data[:17] = [4, 0, 2, 23000, 23100, 23300, 600, 0, 0, 1380, 0, 0, 1380, 12, 0, 5, 1]
    dongle.data[25] = 31
    dongle.data[28] = 8
    dongle.settings[3] = 32
    entry = (await submit(hass, dongle))["result"]
    await controls(hass, entry, True)
    runtime = entry.runtime_data
    await refresh(hass, runtime)
    assert runtime.data["evc_status"] == "faulted"
    assert runtime.data["evc_fault_code"] == 8
    assert runtime.data["evc_energy_total"] == 6554.1
    assert runtime.data["evc_energy_session"] == 1.2
    assert runtime.data["evc_power_l1"] == 1380
    assert runtime.data["evc_current_l1"] == 6
    assert runtime.data["evc_temperature"] == 31
    await runtime.write(CURRENT, 25)
    await runtime.write(MODE, 2)
    assert dongle.writes == [(54, "25"), (52, "2")]


async def test_x1_validation_heartbeat_and_device_identity(hass, dongle):
    dongle.info[2] = "C1071MASKED"
    dongle.info[4] = 1.17
    dongle.data[26] = 7
    entry = (await submit(hass, dongle))["result"]
    assert not entity(hass, entry, "sensor", "evc_current_l2")
    await controls(hass, entry, True)
    runtime = entry.runtime_data
    await refresh(hass, runtime)
    assert runtime.data["evc_status"] == "suspended_ev"
    last = runtime.last_success
    for index, value in [(14, 0), (14, 40000), (2, 65535), (5, -1), (11, 99999), (1, 12)]:
        previous = dongle.data[index]
        dongle.data[index] = value
        await runtime.async_refresh()
        assert not runtime.last_update_success and runtime.last_success == last
        dongle.data[index] = previous
        # A clean sample in between: a register that stays broken over two
        # polls is held, but is no proof of a corrupted sample any more.
        await runtime.async_refresh()
        assert runtime.last_update_success and runtime.data["evc_energy_total"] == 2054.1
        last = runtime.last_success
    dongle.info[2] = "C1071OTHER"
    with pytest.raises(HomeAssistantError):
        await runtime.write(MODE, 2)
    assert not dongle.writes
