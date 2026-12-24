"""SONOFF TRV-ZBT thermostatic radiator valve."""

import asyncio
from enum import IntEnum
from typing import Any
from zha.application.platforms.button import IdentifyButton, WriteAttributeButton

from zha.application.helpers import write_attributes_safe
from zha.application.platforms.climate import Thermostat as ZHAThermostat
from zha.application.platforms.climate.const import ClimateEntityFeature, HVACMode, Preset, ZCL_TEMP
from zha.application.platforms.number import (
    NumberConfigurationEntity,
    NumberMode,
    ThermostatLocalTempCalibration,
    ZCLTemperatureEntity,
)
from zha.application.platforms.select import ZCLEnumSelectEntity
from zha.exceptions import ZHAException

import zigpy.types as t
from zigpy.zcl import (
    AttributeReadEvent,
    AttributeReportedEvent,
    AttributeUpdatedEvent,
    AttributeWrittenEvent,
    foundation,
)
from zigpy.zcl.clusters.general import OnOff
from zigpy.zcl.clusters.hvac import SystemMode, Thermostat
from zigpy.zcl.foundation import Array, BaseAttributeDefs, BaseCommandDefs, ZCLAttributeDef, ZCLCommandDef

from zhaquirks import LocalDataCluster
from zhaquirks.builder.metadata import EntityFilter
from zhaquirks.builder import (
    PERCENTAGE,
    BinarySensorDeviceClass,
    EntityPlatform,
    EntityType,
    NumberDeviceClass,
    QuirkBuilder,
    SensorDeviceClass,
    SensorStateClass,
    UnitOfTemperature,
    UnitOfTime,
)
from zhaquirks.clusters import CustomCluster


def decode_window_state(value: Array) -> bool | None:
    """Decode the open window HVAC notification."""
    data = value.value
    if len(data) < 3 or data[0] != 0x00 or data[1] < 1:
        return None
    return data[2] == 0x01


class DisplayOrientation(t.enum8):
    """Display orientation."""

    _0_degrees = 0x00
    _90_degrees = 0x01
    _180_degrees = 0x02
    _270_degrees = 0x03


class SonoffLowBatteryValveState(t.enum8):
    """Valve position when the battery is too low."""

    Close = 0x00
    Open_30_percent = 0x1E


class SonoffOperatingMode(t.enum8):
    """Device operating mode."""

    Frost_protection = 0x02
    Manual = 0x03
    Schedule = 0x04
    Temporary_manual = 0x05


class SonoffOperationStatus(t.enum8):
    """Operation result."""

    Success = 0x00
    Failed = 0x01


class SonoffScheduleGroup(t.enum8):
    """Active weekly schedule group."""

    _1 = 0x00
    _2 = 0x01
    _3 = 0x02


class SonoffScheduleDay(t.enum8):
    """Weekly schedule day."""

    Monday = 0x02
    Tuesday = 0x04
    Wednesday = 0x08
    Thursday = 0x10
    Friday = 0x20
    Saturday = 0x40
    Sunday = 0x01


SonoffScheduleCopyTo = IntEnum(
    "SonoffScheduleCopyTo",
    {
        "All_days": 0x7F,
        "Weekdays": 0x3E,
        "Weekend": 0x41,
        **SonoffScheduleDay.__members__,
    },
)


SonoffScheduleTime = IntEnum(
    "SonoffScheduleTime",
    {
        "Not_set": 0xFFFF,
        **{f"{hour:02d}:00": hour * 60 for hour in range(24)},
    },
)


class SonoffTemperatureSensorStatus(t.enum8):
    """Temperature sensor status."""

    Internal = 0x00
    External = 0x01
    Internal_due_to_external_sensor_timeout = 0x02

    @classmethod
    def _missing_(cls, value):
        """The device report 0x03, which also represents the external temperature source."""
        if value == 0x03:
            return cls.External
        return super()._missing_(value)


class SonoffTemporaryMode(t.enum8):
    """Temporary heating mode."""

    Boost = 0x00
    Timer = 0x01
    Disabled = 0xFF


class SonoffTRVZBTCluster(CustomCluster):
    """SONOFF TRV-ZBT private cluster."""

    cluster_id = 0xFC11
    ep_attribute = "sonoff_trv_zbt"

    class AttributeDefs(BaseAttributeDefs):
        """Private cluster attributes."""

        child_lock = ZCLAttributeDef(
            id=0x0000,
            type=t.Bool,
            access="rw",
            manufacturer_code=None,
        )
        fault_code = ZCLAttributeDef(
            id=0x0010,
            type=t.uint32_t,
            access="r",
            manufacturer_code=None,
        )
        operating_mode = ZCLAttributeDef(
            id=0x0018,
            type=t.uint8_t,
            access="r",
            manufacturer_code=None,
        )
        display_orientation = ZCLAttributeDef(
            id=0x0021,
            type=t.uint8_t,
            access="rw",
            manufacturer_code=None,
        )
        open_window_detection = ZCLAttributeDef(
            id=0x6000,
            type=t.Bool,
            access="rw",
            manufacturer_code=None,
        )
        frost_protection_temperature = ZCLAttributeDef(
            id=0x6002,
            type=t.int16s,
            access="rw",
            manufacturer_code=None,
        )
        valve_calibration_no_load_steps = ZCLAttributeDef(
            id=0x6003,
            type=t.uint16_t,
            access="r",
            manufacturer_code=None,
        )
        valve_closing_steps = ZCLAttributeDef(
            id=0x6004,
            type=t.uint16_t,
            access="r",
            manufacturer_code=None,
        )
        valve_opening_limit_voltage = ZCLAttributeDef(
            id=0x6005,
            type=t.uint16_t,
            access="r",
            manufacturer_code=None,
        )
        valve_closing_limit_voltage = ZCLAttributeDef(
            id=0x6006,
            type=t.uint16_t,
            access="r",
            manufacturer_code=None,
        )
        valve_motor_running_voltage = ZCLAttributeDef(
            id=0x6007,
            type=t.uint16_t,
            access="r",
            manufacturer_code=None,
        )
        heating_valve_position = ZCLAttributeDef(
            id=0x600B,
            type=t.uint8_t,
            access="rw",
            manufacturer_code=None,
        )
        idle_valve_position = ZCLAttributeDef(
            id=0x600C,
            type=t.uint8_t,
            access="rw",
            manufacturer_code=None,
        )
        external_temperature_sensor_value = ZCLAttributeDef(
            id=0x600D,
            type=t.int16s,
            access="rw",
            manufacturer_code=None,
        )
        temperature_sensor_select = ZCLAttributeDef(
            id=0x600E,
            type=t.uint8_t,
            access="rw",
            manufacturer_code=None,
        )
        heating_start_hysteresis = ZCLAttributeDef(
            id=0x6011,
            type=t.int16s,
            access="rw",
            manufacturer_code=None,
        )
        heating_stop_hysteresis = ZCLAttributeDef(
            id=0x6012,
            type=t.int16s,
            access="rw",
            manufacturer_code=None,
        )
        adaptive_temperature_control = ZCLAttributeDef(
            id=0x6013,
            type=t.enum8,
            access="rw",
            manufacturer_code=None,
        )
        temporary_mode = ZCLAttributeDef(
            id=0x6014,
            type=t.uint8_t,
            access="rw",
            manufacturer_code=None,
        )
        temporary_mode_duration = ZCLAttributeDef(
            id=0x6015,
            type=t.uint32_t,
            access="rw",
            manufacturer_code=None,
        )
        temporary_mode_setpoint_temperature = ZCLAttributeDef(
            id=0x6016,
            type=t.int16s,
            access="rw",
            manufacturer_code=None,
        )
        low_battery_valve_position = ZCLAttributeDef(
            id=0x601C,
            type=t.uint8_t,
            access="rw",
            manufacturer_code=None,
        )
        active_schedule_group = ZCLAttributeDef(
            id=0x601D,
            type=t.uint8_t,
            access="rw",
            manufacturer_code=None,
        )
        external_setpoint = ZCLAttributeDef(
            id=0x601E,
            type=Array,
            access="rw",
            manufacturer_code=None,
        )
        hvac_message_notification = ZCLAttributeDef(
            id=0x6030,
            type=Array,
            access="rp",
            manufacturer_code=None,
        )
        hourly_heating_percentage = ZCLAttributeDef(
            id=0x6033,
            type=t.uint8_t,
            access="rp",
            manufacturer_code=None,
        )
        valve_calibration = ZCLAttributeDef(
            id=0x6036,
            type=t.Bool,
            access="w",
            manufacturer_code=None,
        )
        valve_calibration_status = ZCLAttributeDef(
            id=0x6037,
            type=t.uint8_t,
            access="r",
            manufacturer_code=None,
        )
        valve_position = ZCLAttributeDef(
            id=0x6040,
            type=t.uint8_t,
            access="rp",
            manufacturer_code=None,
        )

    class ServerCommandDefs(BaseCommandDefs):
        """Commands sent to the device."""

        schedule_group = ZCLCommandDef(
            id=0x13,
            schema={"data": t.Bytes},
            manufacturer_code=None,
        )

        bluetooth_pairing = ZCLCommandDef(
            id=0x10,
            schema={
                "prefix": t.uint8_t,
                "action": t.uint8_t,
                "event_type": t.uint8_t,
            },
            manufacturer_code=None,
        )

    class ClientCommandDefs(BaseCommandDefs):
        """Commands received from the device."""

        schedule_group_response = ZCLCommandDef(
            id=0x13,
            schema={"data": t.Bytes},
            manufacturer_code=None,
        )

        bluetooth_pairing_response = ZCLCommandDef(
            id=0x10,
            schema={"prefix": t.uint8_t, "status": t.uint8_t},
            manufacturer_code=None,
        )

    def __init__(self, *args, **kwargs) -> None:
        """Listen for external setpoint attribute changes."""
        super().__init__(*args, **kwargs)
        for event_type in (
            AttributeReadEvent,
            AttributeReportedEvent,
            AttributeUpdatedEvent,
            AttributeWrittenEvent,
        ):
            self.on_event(event_type.event_type, self._handle_external_setpoint)

    def _handle_external_setpoint(
        self,
        event: AttributeReadEvent
        | AttributeReportedEvent
        | AttributeUpdatedEvent
        | AttributeWrittenEvent,
    ) -> None:
        """Synchronize external setpoint control from the device."""
        if event.attribute_id != self.AttributeDefs.external_setpoint.id:
            return
        if isinstance(event, AttributeWrittenEvent) and event.status != foundation.Status.SUCCESS:
            return
        self.endpoint.sonoff_trv_zbt_external_setpoint.update_external_setpoint_control(event.value)

    def handle_cluster_request(self, hdr, args, *, dst_addressing=None):
        """Handle Bluetooth pairing and weekly schedule responses."""
        if (
            hdr.direction == foundation.Direction.Server_to_Client
            and hdr.command_id == self.ClientCommandDefs.bluetooth_pairing_response.id
            and args.prefix == 0x03
        ):
            self.endpoint.sonoff_trv_zbt_local.update_attribute(
                SonoffTRVZBTLocalCluster.AttributeDefs.bluetooth_pairing_command_result.id,
                SonoffOperationStatus.Success
                if args.status == 0x00
                else SonoffOperationStatus.Failed,
            )
        elif (
            hdr.direction == foundation.Direction.Server_to_Client
            and hdr.command_id == self.ClientCommandDefs.schedule_group_response.id
        ):
            self.endpoint.sonoff_trv_zbt_schedule.handle_schedule_response(args.data)

        super().handle_cluster_request(hdr, args, dst_addressing=dst_addressing)


    async def apply_custom_configuration(self, *args, **kwargs) -> None:
        """Read initial device settings and active schedule."""
        try:
            await self.read_attributes(
                [
                    self.AttributeDefs.temporary_mode.id,
                    self.AttributeDefs.external_setpoint.id,
                    self.AttributeDefs.active_schedule_group.id,
                ]
            )

            group = self.get("active_schedule_group")
            if group is not None:
                await self.endpoint.sonoff_trv_zbt_schedule.write_attributes(
                    {"group_to_edit": group}
                )

        except Exception as exc:  # noqa: BLE001
            self.debug("Failed to configure device: %s", exc, exc_info=True)

class SonoffTRVZBTLocalCluster(LocalDataCluster):
    """Command results and settings."""

    cluster_id = 0xFCFE
    ep_attribute = "sonoff_trv_zbt_local"

    class AttributeDefs(BaseAttributeDefs):
        """Attribute definitions."""

        bluetooth_pairing_command_result = ZCLAttributeDef(
            id=0x0000,
            type=SonoffOperationStatus,
            manufacturer_code=None,
        )

        thermostat_boost_duration = ZCLAttributeDef(
            id=0x0001,
            type=t.uint16_t,
            manufacturer_code=None,
        )

        thermostat_timer_duration = ZCLAttributeDef(
            id=0x0002,
            type=t.uint16_t,
            manufacturer_code=None,
        )
        timer_setpoint_temperature = ZCLAttributeDef(
            id=0x0003,
            type=t.int16s,
            manufacturer_code=None,
        )

    _VALID_ATTRIBUTES = {AttributeDefs.bluetooth_pairing_command_result.id}
    _DEFAULT_VALUES = {
        AttributeDefs.thermostat_boost_duration.id: 5,
        AttributeDefs.thermostat_timer_duration.id: 5,
        AttributeDefs.timer_setpoint_temperature.id: 3000,
    }


class SonoffTRVZBTScheduleCluster(LocalDataCluster):
    """Weekly schedules."""

    cluster_id = 0xFCFC
    ep_attribute = "sonoff_trv_zbt_schedule"

    class AttributeDefs(BaseAttributeDefs):
        """Attribute definitions."""

        group_to_edit = ZCLAttributeDef(
            id=0x0000, type=SonoffScheduleGroup, manufacturer_code=None
        )
        day_to_edit = ZCLAttributeDef(
            id=0x0001, type=SonoffScheduleDay, manufacturer_code=None
        )
        schedule_monday = ZCLAttributeDef(
            id=0x0010, type=t.CharacterString, manufacturer_code=None
        )
        schedule_tuesday = ZCLAttributeDef(
            id=0x0011, type=t.CharacterString, manufacturer_code=None
        )
        schedule_wednesday = ZCLAttributeDef(
            id=0x0012, type=t.CharacterString, manufacturer_code=None
        )
        schedule_thursday = ZCLAttributeDef(
            id=0x0013, type=t.CharacterString, manufacturer_code=None
        )
        schedule_friday = ZCLAttributeDef(
            id=0x0014, type=t.CharacterString, manufacturer_code=None
        )
        schedule_saturday = ZCLAttributeDef(
            id=0x0015, type=t.CharacterString, manufacturer_code=None
        )
        schedule_sunday = ZCLAttributeDef(
            id=0x0016, type=t.CharacterString, manufacturer_code=None
        )

    _VALID_ATTRIBUTES = {
        AttributeDefs.group_to_edit.id,
        AttributeDefs.schedule_monday.id,
        AttributeDefs.schedule_tuesday.id,
        AttributeDefs.schedule_wednesday.id,
        AttributeDefs.schedule_thursday.id,
        AttributeDefs.schedule_friday.id,
        AttributeDefs.schedule_saturday.id,
        AttributeDefs.schedule_sunday.id,
    }

    _DEFAULT_VALUES = {
        AttributeDefs.day_to_edit.id: SonoffScheduleDay.Monday,
    }

    def __init__(self, *args, **kwargs) -> None:
        """Init."""
        super().__init__(*args, **kwargs)
        self._schedule_lock = asyncio.Lock()

    @property
    def schedule_name(self) -> str:
        """Return the schedule name for the selected day."""
        return f"schedule_{SonoffScheduleDay(self.get('day_to_edit')).name.lower()}"

    def get_period(self, period: int) -> tuple[str | None, float | None] | None:
        """Return the selected day's period."""
        schedule = self.get(self.schedule_name)
        if schedule is None:
            return None

        periods = schedule.split()
        if period > len(periods):
            return None

        time, temperature = periods[period - 1].split("/")
        return (
            time or None,
            float(temperature) if temperature else None,
        )

    async def set_period(
        self,
        period: int,
        *,
        new_time: str | None = None,
        new_temperature: float | None = None,
    ) -> None:
        """Update the period and send complete daily schedules."""
        async with self._schedule_lock:
            attribute = self.find_attribute(self.schedule_name)
            schedule = self.get(attribute.name)
            if schedule is None:
                raise ZHAException("Schedule has not been loaded")

            periods = schedule.split()
            periods.extend(["/"] * (period - len(periods)))
            time, temperature = periods[period - 1].split("/")

            if period != 1 and new_time == "Not set":
                complete = bool(time and temperature)
                time, temperature = "", ""
            else:
                time = "00:00" if period == 1 else new_time or time
                if new_temperature is not None:
                    temperature = f"{new_temperature:g}"
                complete = bool(time and temperature)

            periods[period - 1] = f"{time}/{temperature}"
            if complete:
                await self._write_schedule(self.get("day_to_edit"), periods)

            self.update_attribute(attribute.id, " ".join(periods))

    async def clear_periods(self) -> None:
        """Clear all periods except the first."""
        async with self._schedule_lock:
            attribute = self.find_attribute(self.schedule_name)
            schedule = self.get(attribute.name)
            if schedule is None:
                raise ZHAException("Schedule has not been loaded")

            schedule = await self._write_schedule(
                self.get("day_to_edit"), schedule.split()[:1]
            )

            self.update_attribute(attribute.id, schedule)

    async def copy_periods(self, day_mask: int) -> None:
        """Copy the selected schedule to other days."""
        async with self._schedule_lock:
            day_mask &= ~self.get("day_to_edit")
            if not day_mask:
                return

            schedule = self.get(self.schedule_name)
            if schedule is None:
                raise ZHAException("Schedule has not been loaded")

            schedule = await self._write_schedule(day_mask, schedule.split())

            for day in SonoffScheduleDay:
                if day_mask & day:
                    self.update_attribute(
                        self.find_attribute(f"schedule_{day.name.lower()}").id,
                        schedule,
                    )

    def handle_schedule_response(self, data: bytes) -> None:
        """Cache the received schedule for its days."""
        if (
            len(data) < 6
            or data[:2] != b"\x01\x00"
            or data[2] != self.get("group_to_edit")
        ):
            return

        period_count, day_mask, setpoint_mask = data[3:6]

        if not setpoint_mask & 0x01:
            return

        periods = []
        payload = data[6:]

        for _ in range(period_count):
            minutes, payload = t.uint16_t.deserialize(payload)
            temperature, payload = t.int16s.deserialize(payload)

            if setpoint_mask & 0x02:
                _, payload = t.int16s.deserialize(payload)

            periods.append(
                f"{minutes // 60:02d}:{minutes % 60:02d}/{temperature / 100:g}"
            )

        schedule = " ".join(sorted(set(periods)))

        for day in SonoffScheduleDay:
            if day_mask & day:
                self.update_attribute(
                    self.find_attribute(f"schedule_{day.name.lower()}").id,
                    schedule,
                )

    async def _write_schedule(self, day_mask: int, periods: list[str]) -> str:
        """Write complete periods to the selected days."""
        sorted_periods = sorted(
            (time, temperature)
            for time, temperature in (entry.split("/") for entry in periods)
            if time and temperature
        )

        if not sorted_periods or sorted_periods[0][0] != "00:00":
            raise ZHAException("The first period must start at 00:00")

        payload = bytes((
            0x01,
            0x01,
            self.get("group_to_edit"),
            len(sorted_periods),
            day_mask,
            0x01,
        ))

        for time, temperature in sorted_periods:
            hours, minutes = map(int, time.split(":"))
            payload += t.uint16_t(hours * 60 + minutes).serialize()
            payload += t.int16s(round(float(temperature) * 100)).serialize()

        response = await self.endpoint.sonoff_trv_zbt.schedule_group(
            payload,
            expect_reply=True,
            disable_default_response=True,
        )

        if getattr(response, "data", None) != payload[:3] + b"\x00":
            raise ZHAException("Schedule write failed")

        return " ".join(
            f"{time}/{temperature}" for time, temperature in sorted_periods
        )

    async def write_attributes(self, attributes, **kwargs):
        """Write editor attributes and load the selected group."""
        async with self._schedule_lock:
            load_group = (
                "group_to_edit" in attributes
                or self.AttributeDefs.group_to_edit.id in attributes
            )

            if load_group:
                for attr_id in self._VALID_ATTRIBUTES - {self.AttributeDefs.group_to_edit.id}:
                    self.update_attribute(attr_id, None)

            result = await super().write_attributes(attributes, **kwargs)

            if load_group:
                await self.endpoint.sonoff_trv_zbt.schedule_group(
                    bytes((0x01, 0x00, self.get("group_to_edit"))),
                    expect_reply=False,
                    disable_default_response=True,
                )

            return result


class SonoffTRVZBTExternalSetpointCluster(LocalDataCluster):
    """External setpoint settings."""

    cluster_id = 0xFCFD
    ep_attribute = "sonoff_trv_zbt_external_setpoint"

    class AttributeDefs(BaseAttributeDefs):
        """Attribute definitions."""

        external_setpoint_control = ZCLAttributeDef(
            id=0x0004,
            type=t.Bool,
            manufacturer_code=None,
        )
        external_setpoint_temperature = ZCLAttributeDef(
            id=0x0005,
            type=t.int16s,
            manufacturer_code=None,
        )

    _DEFAULT_VALUES = {
        AttributeDefs.external_setpoint_control.id: False,
        AttributeDefs.external_setpoint_temperature.id: 2000,
    }

    @staticmethod
    def _encode_external_setpoint(enabled: bool, temperature: int) -> Array:
        """Encode external setpoint control and target temperature."""
        payload = [0x01, 0x01, 0x00, 0x02, 0x03, int(enabled)]
        payload.extend(t.int16s(temperature).serialize())
        return Array(type=0x20, value=t.LVList[t.uint8_t, t.uint16_t](payload))

    @staticmethod
    def _decode_external_setpoint_control(value: Array) -> bool | None:
        """Decode external setpoint control state."""
        if value is None:
            return None
        data = bytes(value.value)
        if len(data) < 3:
            return None

        item_count, remaining_data = data[0], data[3:]
        try:
            for _ in range(item_count):
                item_type, remaining_data = t.uint8_t.deserialize(remaining_data)
                payload, remaining_data = t.LVBytes.deserialize(remaining_data)
                if item_type == 0x02 and len(payload) == 3:
                    status = payload[0]
                    return bool(status & 0x01) if status < 4 else None
        except ValueError:
            return None
        return None

    def update_external_setpoint_control(self, value: Array) -> None:
        """Update the external setpoint control state."""
        enabled = self._decode_external_setpoint_control(value)
        if enabled is not None:
            self.update_attribute(
                self.AttributeDefs.external_setpoint_control.id, enabled
            )

    async def write_attributes(
        self,
        attributes: dict[str | int | ZCLAttributeDef, Any],
        **kwargs,
    ) -> list[list[foundation.WriteAttributesStatusRecord]]:
        """Translate external setpoint settings into a physical cluster write."""
        attributes = {
            self.find_attribute(attr).id: value
            for attr, value in attributes.items()
        }

        control_id = self.AttributeDefs.external_setpoint_control.id
        temperature_id = self.AttributeDefs.external_setpoint_temperature.id
        enabled = attributes.pop(control_id, None)

        results = await super().write_attributes(attributes, **kwargs)

        if enabled is None:
            enabled = self.get(control_id)
            if not enabled:
                return results

        return await self.endpoint.sonoff_trv_zbt.write_attributes(
            {
                SonoffTRVZBTCluster.AttributeDefs.external_setpoint.id: (
                    self._encode_external_setpoint(
                        enabled,
                        self.get(temperature_id),
                    )
                )
            }
        )


class TRVZBTThermostat(ZHAThermostat):
    """Thermostat."""

    SYSTEM_TO_HVAC = {
        SystemMode.Off: HVACMode.OFF,
        SystemMode.Heat: HVACMode.HEAT,
        SystemMode.Auto: HVACMode.AUTO,
    }
    HVAC_TO_SYSTEM = {value: key for key, value in SYSTEM_TO_HVAC.items()}

    MODE_TO_PRESET = {
        SonoffTemporaryMode.Disabled: Preset.NONE,
        SonoffTemporaryMode.Boost: Preset.BOOST,
        SonoffTemporaryMode.Timer: "Timer",
    }
    PRESET_TO_MODE = {value: key for key, value in MODE_TO_PRESET.items()}

    def recompute_capabilities(self) -> None:
        """Expose temporary modes as presets."""
        super().recompute_capabilities()
        self._presets = list(self.PRESET_TO_MODE)
        self._supported_features |= ClimateEntityFeature.PRESET_MODE

    def on_add(self) -> None:
        """Listen for temporary mode changes."""
        super().on_add()
        cluster = self._cluster.endpoint.sonoff_trv_zbt
        for event_type in (
            AttributeReadEvent,
            AttributeReportedEvent,
            AttributeUpdatedEvent,
            AttributeWrittenEvent,
        ):
            self._on_remove_callbacks.append(
                cluster.on_event(event_type.event_type, self._handle_temporary_mode)
            )

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Return HVAC operation mode."""
        return self.SYSTEM_TO_HVAC.get(self._system_mode)

    @property
    def system_mode_string(self) -> str | None:
        """Return a formatted system mode string."""
        if self.hvac_mode is None:
            return None
        return f"[{self._system_mode}]/{self.hvac_mode}"

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Return supported thermostat modes."""
        return list(self.HVAC_TO_SYSTEM)

    @property
    def preset_mode(self) -> str | None:
        """Return the temporary mode reported by the device."""
        cluster = self._cluster.endpoint.sonoff_trv_zbt
        mode = cluster.get(SonoffTRVZBTCluster.AttributeDefs.temporary_mode.name)
        return self.MODE_TO_PRESET.get(mode)

    @property
    def target_temperature(self) -> float | None:
        """Return the occupied heating setpoint."""
        if self._occupied_heating_setpoint is None:
            return None
        return round(self._occupied_heating_setpoint / ZCL_TEMP, 1)

    def _handle_temporary_mode(
        self,
        event: AttributeReadEvent
        | AttributeReportedEvent
        | AttributeUpdatedEvent
        | AttributeWrittenEvent,
    ) -> None:
        """Refresh the climate state when the temporary mode changes."""
        if event.attribute_id == SonoffTRVZBTCluster.AttributeDefs.temporary_mode.id:
            self.maybe_emit_state_changed_event()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set the thermostat mode, including scheduled heating."""
        if hvac_mode not in self.HVAC_TO_SYSTEM:
            self.warning(
                "can't set '%s' mode. Supported modes are: %s",
                hvac_mode,
                self.hvac_modes,
            )
            return

        await write_attributes_safe(
            self._cluster,
            {Thermostat.AttributeDefs.system_mode.name: self.HVAC_TO_SYSTEM[hvac_mode]},
        )
        self.maybe_emit_state_changed_event()

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Activate or disable a temporary mode."""
        if preset_mode not in self.PRESET_TO_MODE:
            return

        mode = self.PRESET_TO_MODE[preset_mode]
        cluster = self._cluster.endpoint.sonoff_trv_zbt
        attrs = SonoffTRVZBTCluster.AttributeDefs
        if mode == SonoffTemporaryMode.Boost:
            duration = self._cluster.endpoint.sonoff_trv_zbt_local.get(
                SonoffTRVZBTLocalCluster.AttributeDefs.thermostat_boost_duration.name
            )
            await write_attributes_safe(
                cluster,
                {
                    attrs.temporary_mode_duration.name: duration * 60,
                    attrs.temporary_mode_setpoint_temperature.name: self._max_heat_setpoint_limit,
                },
            )
        elif mode == SonoffTemporaryMode.Timer:
            local_cluster = self._cluster.endpoint.sonoff_trv_zbt_local
            duration = local_cluster.get(
                SonoffTRVZBTLocalCluster.AttributeDefs.thermostat_timer_duration.name
            )
            temperature = local_cluster.get(
                SonoffTRVZBTLocalCluster.AttributeDefs.timer_setpoint_temperature.name
            )
            temperature = max(
                self._min_heat_setpoint_limit,
                min(temperature, self._max_heat_setpoint_limit),
            )
            await write_attributes_safe(
                cluster,
                {
                    attrs.temporary_mode_duration.name: duration * 60,
                    attrs.temporary_mode_setpoint_temperature.name: temperature,
                },
            )

        await write_attributes_safe(cluster, {attrs.temporary_mode.name: mode})
        self.maybe_emit_state_changed_event()

    async def async_set_temperature(
        self,
        target_temp_low: float | None = None,
        target_temp_high: float | None = None,
        temperature: float | None = None,
        hvac_mode: HVACMode | None = None,
    ) -> None:
        """Set the heating setpoint independently of the current mode."""
        if hvac_mode is not None:
            await self.async_set_hvac_mode(hvac_mode)

        if temperature is not None:
            await write_attributes_safe(
                self._cluster,
                {
                    Thermostat.AttributeDefs.occupied_heating_setpoint.name: int(
                        temperature * ZCL_TEMP
                    ),
                },
            )
            self.maybe_emit_state_changed_event()


class TRVZBTLocalTempCalibration(ThermostatLocalTempCalibration):
    """Local temperature calibration for SONOFF TRV-ZBT."""

    _attr_native_min_value = -10.0
    _attr_native_max_value = 10.0
    _attr_native_step = 0.2


class TRVZBTTimerSetpointTemperature(ZCLTemperatureEntity):
    """Timer setpoint temperature with dynamic heating limits."""

    _attribute_name = "timer_setpoint_temperature"
    _attr_native_step = 0.5

    _capability_attribute_names = frozenset(
        {
            Thermostat.AttributeDefs.min_heat_setpoint_limit.name,
            Thermostat.AttributeDefs.max_heat_setpoint_limit.name,
        }
    )

    def recompute_capabilities(self) -> None:
        """Recompute temperature limits."""
        super().recompute_capabilities()
        thermostat = self._cluster.endpoint.thermostat
        attrs = Thermostat.AttributeDefs

        self._attr_native_min_value = thermostat.get(
            attrs.min_heat_setpoint_limit.name, 500
        ) * self._multiplier

        self._attr_native_max_value = thermostat.get(
            attrs.max_heat_setpoint_limit.name, 3000
        ) * self._multiplier

    def on_add(self) -> None:
        """Listen for thermostat limit changes."""
        super().on_add()
        thermostat = self._cluster.endpoint.thermostat
        for event_type in (
            AttributeReadEvent,
            AttributeReportedEvent,
            AttributeUpdatedEvent,
            AttributeWrittenEvent,
        ):
            self._on_remove_callbacks.append(
                thermostat.on_event(event_type.event_type, self.handle_attribute_updated)
            )


class SonoffScheduleStartTime(ZCLEnumSelectEntity):
    """Schedule period start time."""

    _enum = SonoffScheduleTime

    def __init__(self, *args: Any, period: int, **kwargs: Any) -> None:
        """Initialize the schedule period entity."""
        self._period = period
        super().__init__(*args, **kwargs)

    @property
    def options(self) -> list[str]:
        """Return the available start times."""
        if self._period == 1:
            return ["00:00"]

        lower, upper = "00:00", "24:00"

        for period in range(2, 13):
            if period == self._period:
                continue

            entry = self._cluster.get_period(period)
            if entry is None or entry[0] is None:
                continue

            if period < self._period:
                lower = max(lower, entry[0])
            else:
                upper = min(upper, entry[0])

        options = {
            option for option in super().options
            if lower < option < upper
        }

        if (current := self.current_option) not in (None, "Not set"):
            options.add(current)

        return ["Not set", *sorted(options)]

    @property
    def _attribute_name(self) -> str:
        return self._cluster.schedule_name

    @property
    def current_option(self) -> str | None:
        """Return the period start time."""
        if self._cluster.get(self._attribute_name) is None:
            return None
        period = self._cluster.get_period(self._period)
        return "Not set" if period is None or period[0] is None else period[0]

    async def async_select_option(self, option: str) -> None:
        """Set the period start time."""
        await self._cluster.set_period(self._period, new_time=option)

    def handle_attribute_updated(
        self,
        event: AttributeReadEvent
        | AttributeReportedEvent
        | AttributeUpdatedEvent
        | AttributeWrittenEvent,
    ) -> None:
        """Handle schedule changes."""
        if event.attribute_name in ("group_to_edit", "day_to_edit", self._attribute_name):
            self.maybe_emit_state_changed_event()


class SonoffScheduleTemperature(NumberConfigurationEntity):
    """Schedule period temperature."""

    _attr_native_min_value = 5
    _attr_native_max_value = 30
    _attr_native_step = 0.5
    _attr_mode = NumberMode.SLIDER
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, *args: Any, period: int, **kwargs: Any) -> None:
        """Initialize the schedule period entity."""
        self._period = period
        super().__init__(*args, **kwargs)

    @property
    def _attribute_name(self) -> str:
        return self._cluster.schedule_name

    @property
    def native_value(self) -> float | None:
        """Return the period temperature."""
        period = self._cluster.get_period(self._period)
        return None if period is None else period[1]

    async def async_set_native_value(self, value: float) -> None:
        """Set the period temperature."""
        await self._cluster.set_period(self._period, new_temperature=value)

    def handle_attribute_updated(
        self,
        event: AttributeReadEvent
        | AttributeReportedEvent
        | AttributeUpdatedEvent
        | AttributeWrittenEvent,
    ) -> None:
        """Handle schedule changes."""
        if event.attribute_name in ("group_to_edit", "day_to_edit", self._attribute_name):
            self.maybe_emit_state_changed_event()


class SonoffScheduleCopyToSelect(ZCLEnumSelectEntity):
    """Copy the selected day's schedule."""

    _attribute_name = SonoffTRVZBTScheduleCluster.AttributeDefs.day_to_edit.name
    _enum = SonoffScheduleCopyTo

    @property
    def options(self) -> list[str]:
        """Return available copy destinations."""
        day = SonoffScheduleDay(self._cluster.get("day_to_edit")).name
        return [" ", *(option for option in super().options if option != day)]

    @property
    def current_option(self) -> str:
        """Return an empty selection."""
        return " "

    async def async_select_option(self, option: str) -> None:
        """Copy the schedule to the selected days."""
        if option == " ":
            return

        await self._cluster.copy_periods(
            self._enum[option.replace(" ", "_")]
        )

    def handle_attribute_updated(
        self,
        event: AttributeReadEvent
        | AttributeReportedEvent
        | AttributeUpdatedEvent
        | AttributeWrittenEvent,
    ) -> None:
        """Update copy destinations."""
        if event.attribute_name == self._attribute_name:
            self.maybe_emit_state_changed_event()


trvzbt_base = (
    QuirkBuilder("SONOFF", "TRV-ZBT")
    .replaces(SonoffTRVZBTCluster)
    .adds(SonoffTRVZBTLocalCluster)
    .adds(SonoffTRVZBTExternalSetpointCluster)
    .adds(SonoffTRVZBTScheduleCluster)
    .child_device(
        "schedule",
        translation_key="schedule",
        fallback_name="Schedule",
    )
    .adds_entity(
        ZCLEnumSelectEntity,
        endpoint_id=1,
        cluster_id=SonoffTRVZBTScheduleCluster.cluster_id,
        attribute_name="group_to_edit",
        enum=SonoffScheduleGroup,
        entity_type=EntityType.STANDARD,
        force_create=True,
        unique_id_suffix="group_to_edit",
        child_device_id="schedule",
        translation_key="group_to_edit",
        fallback_name="Group to edit",
    )
    .enum(
        attribute_name="day_to_edit",
        enum_class=SonoffScheduleDay,
        cluster_id=SonoffTRVZBTScheduleCluster.cluster_id,
        entity_type=EntityType.STANDARD,
        unique_id_suffix="day_to_edit",
        child_device_id="schedule",
        translation_key="day_to_edit",
        fallback_name="Day to edit",
    )
    .command_button(
        "clear_periods",
        SonoffTRVZBTScheduleCluster.cluster_id,
        entity_type=EntityType.STANDARD,
        child_device_id="schedule",
        translation_key="clear_periods",
        fallback_name="Clear periods",
    )
    .adds_entity(
        SonoffScheduleCopyToSelect,
        endpoint_id=1,
        cluster_id=SonoffTRVZBTScheduleCluster.cluster_id,
        entity_type=EntityType.STANDARD,
        unique_id_suffix="copy_periods_to",
        child_device_id="schedule",
        translation_key="copy_periods_to",
        fallback_name="Copy periods to",
    )
    .removes(OnOff.cluster_id)
    # The Identify command has no visible effect on the device.
    .removes_entity(EntityFilter(entity_cls=IdentifyButton))
    .replaces_entity(
        ZHAThermostat,
        TRVZBTThermostat,
        endpoint_id=1,
        cluster_id=Thermostat.cluster_id,
    )
    .replaces_entity(
        ThermostatLocalTempCalibration,
        TRVZBTLocalTempCalibration,
        endpoint_id=1,
        cluster_id=Thermostat.cluster_id,
    )
    .switch(
        attribute_name="child_lock",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        translation_key="child_lock",
        fallback_name="Child lock",
    )
    .enum(
        attribute_name="display_orientation",
        enum_class=DisplayOrientation,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        translation_key="display_orientation",
        fallback_name="Display orientation",
    )
    .switch(
        attribute_name="open_window_detection",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        translation_key="open_window_detection",
        fallback_name="Open window detection",
    )
    .number(
        attribute_name="frost_protection_temperature",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        min_value=5,
        max_value=15,
        step=0.5,
        multiplier=0.01,
        device_class=NumberDeviceClass.TEMPERATURE,
        unit=UnitOfTemperature.CELSIUS,
        translation_key="frost_protection_temperature",
        fallback_name="Frost protection temperature",
    )
    .sensor(
        attribute_name="valve_calibration_no_load_steps",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_type=EntityType.DIAGNOSTIC,
        initially_disabled=True,
        suggested_display_precision=0,
        translation_key="valve_calibration_no_load_steps",
        fallback_name="Valve calibration no-load steps",
    )
    .sensor(
        attribute_name="valve_closing_steps",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_type=EntityType.DIAGNOSTIC,
        initially_disabled=True,
        suggested_display_precision=0,
        translation_key="valve_closing_steps",
        fallback_name="Valve closing steps",
    )
    .sensor(
        attribute_name="valve_opening_limit_voltage",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_type=EntityType.DIAGNOSTIC,
        initially_disabled=True,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.VOLTAGE,
        unit="mV",
        translation_key="valve_opening_limit_voltage",
        fallback_name="Valve opening limit voltage",
    )
    .sensor(
        attribute_name="valve_closing_limit_voltage",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_type=EntityType.DIAGNOSTIC,
        initially_disabled=True,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.VOLTAGE,
        unit="mV",
        translation_key="valve_closing_limit_voltage",
        fallback_name="Valve closing limit voltage",
    )
    .sensor(
        attribute_name="valve_motor_running_voltage",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_type=EntityType.DIAGNOSTIC,
        initially_disabled=True,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.VOLTAGE,
        unit="mV",
        translation_key="valve_motor_running_voltage",
        fallback_name="Valve motor running voltage",
    )
    .number(
        attribute_name="heating_valve_position",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        min_value=0,
        max_value=100,
        step=1,
        unit=PERCENTAGE,
        translation_key="heating_valve_position",
        fallback_name="Heating valve position",
    )
    .number(
        attribute_name="idle_valve_position",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        min_value=0,
        max_value=100,
        step=1,
        unit=PERCENTAGE,
        translation_key="idle_valve_position",
        fallback_name="Idle valve position",
    )
    .number(
        attribute_name="heating_start_hysteresis",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        min_value=-1,
        max_value=-0.2,
        step=0.1,
        multiplier=0.01,
        device_class=NumberDeviceClass.TEMPERATURE_DELTA,
        unit=UnitOfTemperature.CELSIUS,
        translation_key="heating_start_hysteresis",
        fallback_name="Heating start hysteresis",
    )
    .number(
        attribute_name="heating_stop_hysteresis",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        min_value=0,
        max_value=1,
        step=0.1,
        multiplier=0.01,
        device_class=NumberDeviceClass.TEMPERATURE_DELTA,
        unit=UnitOfTemperature.CELSIUS,
        translation_key="heating_stop_hysteresis",
        fallback_name="Heating stop hysteresis",
    )
    .switch(
        attribute_name="adaptive_temperature_control",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        on_value=2,
        off_value=1,
        translation_key="adaptive_temperature_control",
        fallback_name="Adaptive temperature control",
    )
    .enum(
        attribute_name="low_battery_valve_position",
        enum_class=SonoffLowBatteryValveState,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        translation_key="low_battery_valve_position",
        fallback_name="Low battery valve position",
    )
    .sensor(
        attribute_name="hourly_heating_percentage",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_type=EntityType.DIAGNOSTIC,
        initially_disabled=True,
        suggested_display_precision=0,
        unit=PERCENTAGE,
        translation_key="hourly_heating_percentage",
        fallback_name="Hourly heating percentage",
    )
    .enum(
        attribute_name="operating_mode",
        enum_class=SonoffOperatingMode,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_platform=EntityPlatform.SENSOR,
        entity_type=EntityType.STANDARD,
        translation_key="operating_mode",
        fallback_name="Operating mode",
    )
    .enum(
        attribute_name="valve_calibration_status",
        enum_class=SonoffOperationStatus,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_platform=EntityPlatform.SENSOR,
        entity_type=EntityType.DIAGNOSTIC,
        translation_key="valve_calibration_status",
        fallback_name="Valve calibration status",
    )
    .number(
        attribute_name="external_temperature_sensor_value",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_type=EntityType.STANDARD,
        min_value=-29.9,
        max_value=99.9,
        step=0.1,
        multiplier=0.01,
        mode="box",
        device_class=NumberDeviceClass.TEMPERATURE,
        unit=UnitOfTemperature.CELSIUS,
        translation_key="external_temperature_sensor_value",
        fallback_name="External temperature",
    )
    .switch(
        attribute_name="temperature_sensor_select",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        translation_key="external_temperature_sensor",
        fallback_name="External temperature sensor",
    )
    .enum(
        attribute_name="temperature_sensor_select",
        enum_class=SonoffTemperatureSensorStatus,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_platform=EntityPlatform.SENSOR,
        entity_type=EntityType.DIAGNOSTIC,
        initially_disabled=True,
        translation_key="temperature_sensor_status",
        fallback_name="Temperature sensor status",
    )
    .switch(
        attribute_name="external_setpoint_control",
        cluster_id=SonoffTRVZBTExternalSetpointCluster.cluster_id,
        translation_key="external_setpoint_control",
        fallback_name="External setpoint control",
    )
    .number(
        attribute_name="external_setpoint_temperature",
        cluster_id=SonoffTRVZBTExternalSetpointCluster.cluster_id,
        entity_type=EntityType.STANDARD,
        min_value=5,
        max_value=30,
        step=0.5,
        multiplier=0.01,
        device_class=NumberDeviceClass.TEMPERATURE,
        unit=UnitOfTemperature.CELSIUS,
        translation_key="external_setpoint_temperature",
        fallback_name="External setpoint temperature",
    )
    .enum(
        attribute_name="active_schedule_group",
        enum_class=SonoffScheduleGroup,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_type=EntityType.STANDARD,
        unique_id_suffix="active_group",
        child_device_id="schedule",
        translation_key="active_group",
        fallback_name="Active group",
    )
    .adds_entity(
        WriteAttributeButton,
        endpoint_id=1,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        attribute_name="valve_calibration",
        attribute_value=0x01,
        entity_type=EntityType.CONFIG,
        translation_key="calibrate_valve",
        fallback_name="Calibrate valve",
    )
    .binary_sensor(
        attribute_name="fault_code",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        attribute_converter=lambda value: bool(value & 0x0001),
        device_class=BinarySensorDeviceClass.PROBLEM,
        unique_id_suffix="temperature_sensor_issue",
        translation_key="temperature_sensor_issue",
        fallback_name="Temperature sensor issue",
    )
    .binary_sensor(
        attribute_name="fault_code",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        attribute_converter=lambda value: bool(value & 0x0002),
        device_class=BinarySensorDeviceClass.PROBLEM,
        unique_id_suffix="valve_adjustment_issue",
        translation_key="valve_adjustment_issue",
        fallback_name="Valve adjustment issue",
    )
    .binary_sensor(
        attribute_name="fault_code",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        attribute_converter=lambda value: bool(value & 0x0004),
        device_class=BinarySensorDeviceClass.BATTERY,
        initially_disabled=True,
        unique_id_suffix="low_battery",
        translation_key="battery_low",
        fallback_name="Battery low",
    )
    .binary_sensor(
        attribute_name="fault_code",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        attribute_converter=lambda value: bool(value & 0x0008),
        device_class=BinarySensorDeviceClass.PROBLEM,
        unique_id_suffix="firmware_update_battery_status",
        translation_key="firmware_update_battery_status",
        fallback_name="Firmware update battery status",
    )
    .binary_sensor(
        attribute_name="fault_code",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        attribute_converter=lambda value: bool(value & 0x0010),
        device_class=BinarySensorDeviceClass.PROBLEM,
        unique_id_suffix="battery_fault",
        translation_key="battery_fault",
        fallback_name="Battery fault",
    )
    .binary_sensor(
        attribute_name="fault_code",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        attribute_converter=lambda value: bool(value & 0x0020),
        device_class=BinarySensorDeviceClass.PROBLEM,
        unique_id_suffix="external_temperature_sensor_issue",
        translation_key="external_temperature_sensor_issue",
        fallback_name="External temperature sensor issue",
    )
    .binary_sensor(
        attribute_name="hvac_message_notification",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        attribute_converter=decode_window_state,
        entity_type=EntityType.STANDARD,
        device_class=BinarySensorDeviceClass.WINDOW,
        fallback_name="Window",
    )
    .number(
        attribute_name="thermostat_boost_duration",
        cluster_id=SonoffTRVZBTLocalCluster.cluster_id,
        min_value=1,
        max_value=180,
        step=1,
        unit=UnitOfTime.MINUTES,
        device_class=NumberDeviceClass.DURATION,
        mode="box",
        translation_key="thermostat_boost_duration",
        fallback_name="Boost duration",
    )
    .number(
        attribute_name="thermostat_timer_duration",
        cluster_id=SonoffTRVZBTLocalCluster.cluster_id,
        min_value=1,
        max_value=1440,
        step=1,
        unit=UnitOfTime.MINUTES,
        device_class=NumberDeviceClass.DURATION,
        mode="box",
        translation_key="thermostat_timer_duration",
        fallback_name="Timer duration",
    )
    .adds_entity(
        TRVZBTTimerSetpointTemperature,
        endpoint_id=1,
        cluster_id=SonoffTRVZBTLocalCluster.cluster_id,
        device_class=NumberDeviceClass.TEMPERATURE,
        mode="auto",
        translation_key="timer_setpoint_temperature",
        fallback_name="Timer setpoint temperature",
    )
    .command_button(
        command_name="bluetooth_pairing",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        command_kwargs={
            "prefix": 0x03,
            "action": 0x01,
            "event_type": 0x01,
            "expect_reply": False,
            "disable_default_response": True,
        },
        unique_id_suffix="start_bluetooth_pairing",
        translation_key="start_bluetooth_pairing",
        fallback_name="Start Bluetooth pairing",
    )
    .command_button(
        command_name="bluetooth_pairing",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        command_kwargs={
            "prefix": 0x03,
            "action": 0x01,
            "event_type": 0x02,
            "expect_reply": False,
            "disable_default_response": True,
        },
        unique_id_suffix="stop_bluetooth_pairing",
        translation_key="stop_bluetooth_pairing",
        fallback_name="Stop Bluetooth pairing",
    )
    .enum(
        attribute_name="bluetooth_pairing_command_result",
        enum_class=SonoffOperationStatus,
        cluster_id=SonoffTRVZBTLocalCluster.cluster_id,
        entity_platform=EntityPlatform.SENSOR,
        entity_type=EntityType.DIAGNOSTIC,
        initially_disabled=True,
        translation_key="bluetooth_pairing_command_result",
        fallback_name="Bluetooth pairing status",
    )
)

for period in range(1, 13):
    (
        trvzbt_base.adds_entity(
            SonoffScheduleStartTime,
            endpoint_id=1,
            cluster_id=SonoffTRVZBTScheduleCluster.cluster_id,
            period=period,
            force_create=True,
            unique_id_suffix=f"schedule_period_{period}_start_time",
            child_device_id="schedule",
            translation_key="schedule_period_start_time",
            translation_placeholders={"index": str(period)},
            fallback_name=f"Period {period:02d} start time",
        )
        .adds_entity(
            SonoffScheduleTemperature,
            endpoint_id=1,
            cluster_id=SonoffTRVZBTScheduleCluster.cluster_id,
            period=period,
            force_create=True,
            unique_id_suffix=f"schedule_period_{period}_temperature",
            child_device_id="schedule",
            translation_key="schedule_period_temperature",
            translation_placeholders={"index": str(period)},
            fallback_name=f"Period {period:02d} temperature",
        )
    )


(
    trvzbt_base.clone(omit_man_model_data=False)
    .firmware_version_filter(max_version=0x00001106, allow_missing=True)
    .add_to_registry()
)

(
    trvzbt_base.clone(omit_man_model_data=False)
    .firmware_version_filter(min_version=0x00001106, allow_missing=False)
    .sensor(
        attribute_name="valve_position",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        unit=PERCENTAGE,
        translation_key="valve_position",
        fallback_name="Valve position",
    )
    .add_to_registry()
)
