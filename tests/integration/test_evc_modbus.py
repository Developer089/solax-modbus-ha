"""Charger profiles against synthetic Modbus input and holding register banks."""

from unittest.mock import patch

import pytest

from custom_components.solax_hybrid_modbus.const import DOMAIN
from custom_components.solax_hybrid_modbus.evc import (
    CURRENT,
    MODE,
    Charger,
    UnsupportedCharger,
)

from .conftest import FakeClient, FakeSerialClient
from .test_evc import controls


@pytest.mark.parametrize(
    ("prefix", "version", "model", "limit"),
    [
        ("C1070", 111, "X1-EVC 7.2 kW G1", 32),
        ("C1071", 707, "X1-EVC 7.2 kW G2", 32),
        ("C3110", 113, "X3-EVC 11 kW G1", 16),
        ("C3221", 707, "X3-EVC 22 kW G2", 32),
        ("50204", 203, "X1-HAC 4.6 kW G2", 20),
        ("5030B", 203, "X3-HAC 11 kW G2", 16),
        ("50407", 203, "A1-HAC 7.2 kW G2", 32),
        ("50507", 203, "J1-HAC 7.2 kW G2", 32),
        ("50607", 203, "X1-HAC-S 7.2 kW G2", 32),
        ("5070M", 203, "X3-HAC-S 22 kW G2", 32),
        ("50807", 203, "C1-HAC 7.2 kW G2", 32),
        ("5090B", 203, "C3-HAC 11 kW G2", 16),
    ],
)
def test_model_identification(prefix, version, model, limit):
    charger = Charger.identify([0, 0, prefix + "MASKED", 0, version / 100])
    assert charger.model == model and charger.max_current == limit
    assert charger == Charger.from_serial(prefix + "MASKED", version)
    live = [0] * 101
    live[1 + int(charger.gen2)] = 2
    assert charger.decode(live)[MODE] == "eco"


@pytest.mark.parametrize("serial", ["C3110MASKED", "5030MMASKED", "C1070MASKED"])
@pytest.mark.parametrize("step", ["ev_usb", "ev_tcp"])
async def test_charger_modbus_flow_and_commands(hass, sim, serial, step):
    firmware = {"C3110MASKED": 113, "5030MMASKED": 203, "C1070MASKED": 108}[serial]
    settings = {0x60D: 2, 0x668: 1600}
    writes = []
    data = [0] * 32
    data[:3] = [23000, 23100, 23200]
    data[4] = 1000
    data[8] = 0 if firmware == 113 else 2300
    data[11] = 2300
    data[15] = 45
    data[16:18] = [21, 1] if firmware == 203 else [1, 21]
    data[28:32] = [24, 0 if firmware == 113 else 2, 0, 0]

    async def read(self, function, address, count):
        assert self.unit == 70 and self.retries == 0
        if function == 3:
            if address == 0x600:
                raw = serial.encode().ljust(14, b"\0")
                return [int.from_bytes(raw[i : i + 2], "big") for i in range(0, 14, 2)]
            return [settings[address]]
        return {(0, 32): data, (0x25, 1): [firmware], (0x100, 7): [2300, 0, 0, 0, 0, 0, 2]}[
            address, count
        ]

    async def write(self, address, value):
        settings[address] = value
        writes.append((address, value))

    flow = hass.config_entries.flow
    menu = await flow.async_init(DOMAIN, context={"source": "user"})
    choice = await flow.async_configure(menu["flow_id"], {"next_step_id": "ev_charger"})
    with (
        patch.object(FakeClient, "_read", read),
        patch.object(FakeClient, "write_register", write),
        patch(
            "custom_components.solax_hybrid_modbus.config_flow.scan_serial_ports", return_value={}
        ),
    ):
        form = await flow.async_configure(choice["flow_id"], {"next_step_id": step})
        assert "generation" not in form["data_schema"].schema
        if step == "ev_usb":
            args = {"device": "/dev/ttyTEST", "baudrate": "9600", "parity": "none", "stopbits": "1"}
        else:
            args = {"host": "charger.invalid", "port": 502}
        result = await flow.async_configure(form["flow_id"], {**args, "unit": 70})
        await hass.async_block_till_done()
        entry = result["result"]
        assert isinstance(entry.runtime_data.client.client, FakeSerialClient) == (step == "ev_usb")
        # The lifetime counter is published once a second sample confirms it.
        assert entry.runtime_data.data["evc_energy_total"] is None
        await entry.runtime_data.async_refresh()
        readings = entry.runtime_data.data
        assert readings["evc_energy_total"] == 6555.7
        assert readings["evc_energy_session"] == 4.5
        assert readings["evc_power_l1"] == 2300
        assert readings["evc_status"] == "charging"
        assert readings[MODE] == "eco"
        assert not writes
        await controls(hass, entry, True)
        assert not writes
        await entry.runtime_data.write(MODE, 1)
        await entry.runtime_data.write(CURRENT, 12)
        assert writes == [(0x60D, 1), (0x668, 1200)]
        assert entry.runtime_data.settings == {MODE: 1, CURRENT: 12}
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert all(client.closed for client in FakeClient.instances)


@pytest.mark.parametrize("serial", ["5020MMASKED", "50304MASKED", "C9990MASKED", ""])
def test_unknown_model_rejected(serial):
    with pytest.raises(UnsupportedCharger):
        Charger.from_serial(serial, 113)
