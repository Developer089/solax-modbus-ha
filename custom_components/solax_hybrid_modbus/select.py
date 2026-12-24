"""Select entities: work mode, manual mode, lock state, remote-control mode."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .control_entity import SolaxControlEntity, SolaxSettingEntity
from .controls import SolaxControls
from .coordinator import SolaxConfigEntry, SolaxCoordinator
from .remote import REMOTE_MODES
from .settings import LOCK_STATES, SELECT, Setting

from .evc_coordinator import ChargerCoordinator
from .evc_entity import ChargerMode

PARALLEL_UPDATES = 1

KEY_LOCK: str = "lock_state"
KEY_REMOTE_MODE: str = "remote_control_mode"
_LOCK_READ = {0: "locked", 1: "unlocked", 2: "unlocked_advanced"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolaxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the select entities."""
    if isinstance(entry.runtime_data, ChargerCoordinator):
        async_add_entities([ChargerMode(entry.runtime_data)])
        return
    runtime = entry.runtime_data
    controls = runtime.controls
    if controls is None:
        return
    coordinator = runtime.coordinator
    entities: list[SelectEntity] = [
        SolaxSettingSelect(coordinator, controls, s)
        for s in controls.settings.values()
        if s.platform == SELECT
    ]
    entities.append(LockSelect(coordinator, controls))
    if controls.remote_supported:
        entities.append(RemoteModeSelect(coordinator, controls))
    async_add_entities(entities)


def select_keys(controls: SolaxControls) -> set[str]:
    """Return the keys of the select entities."""
    keys = {s.key for s in controls.settings.values() if s.platform == SELECT} | {KEY_LOCK}
    if controls.remote_supported:
        keys.add(KEY_REMOTE_MODE)
    return keys


class SolaxSettingSelect(SolaxSettingEntity, SelectEntity):
    """An enumerated inverter setting."""

    def __init__(
        self, coordinator: SolaxCoordinator, controls: SolaxControls, setting: Setting
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, controls, setting)
        assert setting.options is not None
        self._by_option = {name: raw for raw, name in setting.options.items()}
        self._attr_options = list(setting.options.values())

    @property
    def current_option(self) -> str | None:
        """Return the option read from the inverter (None if unknown)."""
        if self.raw is None or self.setting.options is None:
            return None
        return self.setting.options.get(self.raw)

    async def async_select_option(self, option: str) -> None:
        """Write the option (only if it differs from the inverter's)."""
        await self.controls.async_write_setting(self.setting, self._by_option[option])


class LockSelect(SolaxControlEntity, SelectEntity):
    """Unlock state of the settings (some firmware ignores writes while locked)."""

    _attr_options = list(LOCK_STATES.values())

    def __init__(self, coordinator: SolaxCoordinator, controls: SolaxControls) -> None:
        """Initialize."""
        super().__init__(coordinator, controls, KEY_LOCK)
        self._by_option = {name: password for password, name in LOCK_STATES.items()}

    @property
    def current_option(self) -> str | None:
        """Return the lock state the inverter reports."""
        raw = (self.coordinator.data or {}).get("lock_state")
        if isinstance(raw, str):
            return raw if raw in self._attr_options else None
        return _LOCK_READ.get(raw) if isinstance(raw, int) else None

    async def async_select_option(self, option: str) -> None:
        """Write the password for the option."""
        await self.controls.async_set_lock(self._by_option[option])
        await self.coordinator.async_request_refresh()


class RemoteModeSelect(SolaxControlEntity, SelectEntity):
    """Remote-control mode, repeated by the keepalive while not disabled."""

    _attr_options = list(REMOTE_MODES)
    _attr_entity_category = None

    def __init__(self, coordinator: SolaxCoordinator, controls: SolaxControls) -> None:
        """Initialize."""
        super().__init__(coordinator, controls, KEY_REMOTE_MODE)

    @property
    def current_option(self) -> str:
        """Return the selected mode."""
        return self.controls.remote_mode

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Return the last command and error."""
        command = self.controls.remote_last_command
        return {
            "active_power": command.active_power if command else None,
            "error": self.controls.remote_error,
        }

    async def async_select_option(self, option: str) -> None:
        """Start or stop a mode."""
        await self.controls.async_set_remote(mode=option)
