"""SONOFF TRV-ZBT thermostatic radiator valve."""

from typing import Any

from zha.application.helpers import write_attributes_safe
from zha.application.platforms.climate import Thermostat as ZHAThermostat
from zha.application.platforms.climate.const import ClimateEntityFeature, HVACMode, Preset, ZCL_TEMP
from zha.application.platforms.number import (
    MaxHeatSetpointLimit,
    MinHeatSetpointLimit,
    ThermostatLocalTempCalibration,
)
import zigpy.types as t
from zigpy.zcl import (
    AttributeReadEvent,
    AttributeReportedEvent,
    AttributeUpdatedEvent,
    AttributeWrittenEvent,
    foundation,
)
from zigpy.zcl.clusters.hvac import SystemMode, Thermostat
from zigpy.zcl.foundation import Array, BaseAttributeDefs, BaseCommandDefs, ZCLAttributeDef, ZCLCommandDef

from zhaquirks import LocalDataCluster
from zhaquirks.builder import (
    PERCENTAGE,
    BinarySensorDeviceClass,
    EntityFilter,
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


def decode_open_window(value: Array) -> bool | None:
    """Decode the open window HVAC notification."""
    # Verify whether an empty notification should be treated as a closed window instead of unknown.
    data = value.value
    if len(data) < 3 or data[0] != 0x00 or data[1] < 1:
        return None
    return data[2] == 0x01


class SonoffScreenDirection(t.enum8):
    """Display orientation."""

    Degree_0 = 0x00
    Degree_90 = 0x01
    Degree_180 = 0x02
    Degree_270 = 0x03


class SonoffLowBatteryValveState(t.enum8):
    """Valve position when the battery is too low."""

    Close = 0x00
    Open_30 = 0x1E


class SonoffDeviceWorkMode(t.enum8):
    """Device operating mode."""

    # Verify supported work modes and reporting behavior of attribute 0x0018.
    Single_fire = 0x00
    Zero_fire = 0x01
    Frost_protection = 0x02
    Manual = 0x03
    Schedule = 0x04
    Temporary_manual = 0x05


class SonoffOperationStatus(t.enum8):
    """Operation result."""

    # TODO: Verify whether these represent the current status or the last operation
    # result, and confirm the supported values before finalizing entity names.
    # 0x6037: Check startup, during/after manual and automatic calibration, and reboot.
    # 0x10: Check whether the response confirms the command or actual pairing,
    # and whether further responses occur on timeout or disconnection.
    Success = 0x00
    Failed = 0x01


class SonoffScheduleGroup(t.enum8):
    """Active weekly schedule group."""

    Schedule_1 = 0x00
    Schedule_2 = 0x01
    Schedule_3 = 0x02


class SonoffTemperatureSensorStatus(t.enum8):
    """Temperature sensor status."""

    Internal = 0x00
    External = 0x01
    External_offline = 0x02
    External_reconnected = 0x03
    # TODO: Verify when 0x03 is reported and whether 0x02 always coincides
    # with fault_code bit 0x0020. If the switch and fault sensor cover all
    # relevant states, remove the redundant diagnostic enum sensor.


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
        device_work_mode = ZCLAttributeDef(
            id=0x0018,
            type=t.uint8_t,
            access="r",
            manufacturer_code=None,
        )
        screen_direction = ZCLAttributeDef(
            id=0x0021,
            type=t.uint8_t,
            access="rw",
            manufacturer_code=None,
        )
        open_window = ZCLAttributeDef(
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
        temperature_control_accuracy = ZCLAttributeDef(
            id=0x6011,
            type=t.int16s,
            access="rw",
            manufacturer_code=None,
        )
        # Verify attribute support and value range on the device.
        temperature_trigger_of_valve_closing = ZCLAttributeDef(
            id=0x6012,
            type=t.int16s,
            access="rw",
            manufacturer_code=None,
        )
        temperature_control_mode = ZCLAttributeDef(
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
        temporary_mode_target_temperature = ZCLAttributeDef(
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
        weekly_schedule_active_num = ZCLAttributeDef(
            id=0x601D,
            type=t.uint8_t,
            access="rw",
            manufacturer_code=None,
        )
        remote_attribute_linkage = ZCLAttributeDef(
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
        heat_percentage_hour = ZCLAttributeDef(
            id=0x6033,
            type=t.uint8_t,
            access="r",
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

        bluetooth_pairing = ZCLCommandDef(
            id=0x10,
            schema={
                "prefix": t.uint8_t,
                "action": t.uint8_t,
                "event_type": t.uint8_t,
            },
            direction=foundation.Direction.Client_to_Server,
            manufacturer_code=None,
        )

    class ClientCommandDefs(BaseCommandDefs):
        """Commands received from the device."""

        bluetooth_pairing_response = ZCLCommandDef(
            id=0x10,
            schema={"prefix": t.uint8_t, "status": t.uint8_t},
            direction=foundation.Direction.Server_to_Client,
            manufacturer_code=None,
        )

    def __init__(self, *args, **kwargs) -> None:
        """Listen for thermostat linkage attribute changes."""
        super().__init__(*args, **kwargs)
        for event_type in (
            AttributeReadEvent,
            AttributeReportedEvent,
            AttributeUpdatedEvent,
            AttributeWrittenEvent,
        ):
            self.on_event(event_type.event_type, self._handle_thermostat_linkage)

    def _handle_thermostat_linkage(
        self,
        event: AttributeReadEvent
        | AttributeReportedEvent
        | AttributeUpdatedEvent
        | AttributeWrittenEvent,
    ) -> None:
        """Synchronize thermostat linkage settings from the device."""
        if event.attribute_id != self.AttributeDefs.remote_attribute_linkage.id:
            return
        if isinstance(event, AttributeWrittenEvent) and event.status != foundation.Status.SUCCESS:
            return
        self.endpoint.sonoff_trv_zbt_linkage.update_thermostat_linkage(event.value)

    def handle_cluster_request(self, hdr, args, *, dst_addressing=None):
        """Handle Bluetooth pairing responses."""
        if (
            hdr.direction == foundation.Direction.Server_to_Client
            and hdr.command_id == self.ClientCommandDefs.bluetooth_pairing_response.id
            and args.prefix == 0x03
        ):
            self.endpoint.sonoff_trv_zbt_local.update_attribute(
                SonoffTRVZBTLocalCluster.AttributeDefs.bluetooth_pairing_status.id,
                SonoffOperationStatus.Success
                if args.status == 0x00
                else SonoffOperationStatus.Failed,
            )
        super().handle_cluster_request(hdr, args, dst_addressing=dst_addressing)


    async def apply_custom_configuration(self, *args, **kwargs) -> None:
        """Read attributes used by climate presets and local linkage entities."""
        try:
            await self.read_attributes(
                [
                    self.AttributeDefs.temporary_mode.id,
                    self.AttributeDefs.remote_attribute_linkage.id,
                ]
            )
        except Exception as exc:  # noqa: BLE001
            self.debug("Failed to read attributes: %s", exc, exc_info=True)

class SonoffTRVZBTLocalCluster(LocalDataCluster):
    """Local command results and settings."""

    cluster_id = 0xFCFE
    ep_attribute = "sonoff_trv_zbt_local"

    class AttributeDefs(BaseAttributeDefs):
        """Local attributes."""

        bluetooth_pairing_status = ZCLAttributeDef(
            id=0x0000,
            type=SonoffOperationStatus,
            manufacturer_code=None,
        )

        boost_duration = ZCLAttributeDef(
            id=0x0001,
            type=t.uint16_t,
            manufacturer_code=None,
        )

        timer_duration = ZCLAttributeDef(
            id=0x0002,
            type=t.uint16_t,
            manufacturer_code=None,
        )
        timer_target_temperature = ZCLAttributeDef(
            id=0x0003,
            type=t.int16s,
            manufacturer_code=None,
        )

    _VALID_ATTRIBUTES = {AttributeDefs.bluetooth_pairing_status.id}
    _DEFAULT_VALUES = {
        AttributeDefs.boost_duration.id: 5,
        AttributeDefs.timer_duration.id: 5,
        AttributeDefs.timer_target_temperature.id: 3000,
    }

    # TODO: Apply duration and timer temperature changes to the active preset.
    # Verify whether individual parameter writes restart the countdown.


class SonoffTRVZBTLinkageCluster(LocalDataCluster):
    """Local thermostat linkage settings."""

    cluster_id = 0xFCFD
    ep_attribute = "sonoff_trv_zbt_linkage"

    class AttributeDefs(BaseAttributeDefs):
        """Local thermostat linkage attributes."""

        remote_temperature_linkage = ZCLAttributeDef(
            id=0x0004,
            type=t.Bool,
            manufacturer_code=None,
        )
        remote_setpoint_temperature = ZCLAttributeDef(
            id=0x0005,
            type=t.int16s,
            manufacturer_code=None,
        )

    _DEFAULT_VALUES = {
        AttributeDefs.remote_temperature_linkage.id: False,
        AttributeDefs.remote_setpoint_temperature.id: 2000,
    }

    @staticmethod
    def _encode_thermostat_linkage(linkage: bool, temperature: int) -> Array:
        """Encode thermostat linkage status and raw target temperature."""
        payload = [0x01, 0x01, 0x00, 0x02, 0x03, int(linkage)]
        payload.extend(t.int16s(temperature).serialize())
        return Array(type=0x20, value=t.LVList[t.uint8_t, t.uint16_t](payload))

    @staticmethod
    def _decode_thermostat_linkage(value: Array) -> bool | None:
        """Decode thermostat linkage status."""
        if value is None:
            return None
        data = bytes(value.value)
        if len(data) < 3:
            return None

        count, rest = data[0], data[3:]
        try:
            for _ in range(count):
                item_type, rest = t.uint8_t.deserialize(rest)
                payload, rest = t.LVBytes.deserialize(rest)
                if item_type == 0x02 and len(payload) == 3:
                    status = payload[0]
                    return bool(status & 0x01) if status < 4 else None
        except ValueError:
            return None
        return None

    def update_thermostat_linkage(self, value: Array) -> None:
        """Update the thermostat linkage state."""
        linkage = self._decode_thermostat_linkage(value)
        if linkage is not None:
            self.update_attribute(
                self.AttributeDefs.remote_temperature_linkage.id, linkage
            )

    async def write_attributes(
        self,
        attributes: dict[str | int | ZCLAttributeDef, Any],
        **kwargs,
    ) -> list[list[foundation.WriteAttributesStatusRecord]]:
        """Translate linkage settings into a write on the physical cluster."""
        attributes = {
            self.find_attribute(attr).id: value
            for attr, value in attributes.items()
        }

        linkage_id = self.AttributeDefs.remote_temperature_linkage.id
        temperature_id = self.AttributeDefs.remote_setpoint_temperature.id
        linkage = attributes.pop(linkage_id, None)

        results = await super().write_attributes(attributes, **kwargs)

        if linkage is None:
            linkage = self.get(linkage_id)
            if not linkage:
                return results

        return await self.endpoint.sonoff_trv_zbt.write_attributes(
            {
                SonoffTRVZBTCluster.AttributeDefs.remote_attribute_linkage.id: (
                    self._encode_thermostat_linkage(
                        linkage,
                        self.get(temperature_id),
                    )
                )
            }
        )


class TRVZBTThermostat(ZHAThermostat):
    """TRV-ZBT climate with scheduled heating and a single setpoint."""

    DEFAULT_MAX_TEMP = 30
    DEFAULT_MIN_TEMP = 5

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
        # Verify that the device supports writing 0x6015 and 0x6016 together.
        if mode == SonoffTemporaryMode.Boost:
            duration = self._cluster.endpoint.sonoff_trv_zbt_local.get(
                SonoffTRVZBTLocalCluster.AttributeDefs.boost_duration.name
            )
            await write_attributes_safe(
                cluster,
                {
                    attrs.temporary_mode_duration.name: duration * 60,
                    attrs.temporary_mode_target_temperature.name: 3000,
                },
            )
        elif mode == SonoffTemporaryMode.Timer:
            local_cluster = self._cluster.endpoint.sonoff_trv_zbt_local
            duration = local_cluster.get(
                SonoffTRVZBTLocalCluster.AttributeDefs.timer_duration.name
            )
            temperature = local_cluster.get(
                SonoffTRVZBTLocalCluster.AttributeDefs.timer_target_temperature.name
            )
            await write_attributes_safe(
                cluster,
                {
                    attrs.temporary_mode_duration.name: duration * 60,
                    attrs.temporary_mode_target_temperature.name: temperature,
                },
            )

        # Verify that the device supports exiting temporary mode by writing 0xFF.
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


trvzbt_base = (
    QuirkBuilder("SONOFF", "TRV-ZBT")
    .replaces(SonoffTRVZBTCluster)
    .adds(SonoffTRVZBTLocalCluster)
    .adds(SonoffTRVZBTLinkageCluster)
    .removes_entity(
        EntityFilter(entity_cls=MinHeatSetpointLimit, endpoint_id=1),
        EntityFilter(entity_cls=MaxHeatSetpointLimit, endpoint_id=1),
    )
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
        attribute_name="screen_direction",
        enum_class=SonoffScreenDirection,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        translation_key="screen_direction",
        fallback_name="Screen direction",
    )
    .switch(
        attribute_name="open_window",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        translation_key="open_window",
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
        attribute_name="temperature_control_accuracy",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        min_value=-1,
        max_value=-0.2,
        step=0.2,
        multiplier=0.01,
        device_class=NumberDeviceClass.TEMPERATURE_DELTA,
        unit=UnitOfTemperature.CELSIUS,
        translation_key="temperature_control_accuracy",
        fallback_name="Temperature control accuracy",
    )
    .switch(
        attribute_name="temperature_control_mode",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        on_value=2,
        off_value=1,
        translation_key="temperature_control_mode",
        fallback_name="Smart temperature control",
    )
    .enum(
        attribute_name="low_battery_valve_position",
        enum_class=SonoffLowBatteryValveState,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        translation_key="low_battery_valve_position",
        fallback_name="Low battery valve position",
    )
    .sensor(
        attribute_name="heat_percentage_hour",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_type=EntityType.DIAGNOSTIC,
        suggested_display_precision=0,
        unit=PERCENTAGE,
        translation_key="heat_percentage_hour",
        fallback_name="Heating percentage over the last hour",
    )
    .enum(
        attribute_name="device_work_mode",
        enum_class=SonoffDeviceWorkMode,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        entity_platform=EntityPlatform.SENSOR,
        entity_type=EntityType.DIAGNOSTIC,
        translation_key="device_work_mode",
        fallback_name="Device work mode",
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
        # Verify the value range on the device.
        min_value=-10,
        max_value=50,
        step=0.1,
        multiplier=0.01,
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
        unique_id_suffix="temperature_sensor_status",
        translation_key="temperature_sensor_status",
        fallback_name="Temperature sensor status",
    )
    .switch(
        attribute_name="remote_temperature_linkage",
        cluster_id=SonoffTRVZBTLinkageCluster.cluster_id,
        translation_key="remote_temperature_linkage",
        fallback_name="Thermostat linkage",
    )
    .number(
        attribute_name="remote_setpoint_temperature",
        cluster_id=SonoffTRVZBTLinkageCluster.cluster_id,
        min_value=5,
        max_value=30,
        step=0.5,
        multiplier=0.01,
        device_class=NumberDeviceClass.TEMPERATURE,
        unit=UnitOfTemperature.CELSIUS,
        translation_key="remote_setpoint_temperature",
        fallback_name="Thermostat linkage target temperature",
    )
    .enum(
        attribute_name="weekly_schedule_active_num",
        enum_class=SonoffScheduleGroup,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        translation_key="weekly_schedule_active_num",
        fallback_name="Active schedule group",
    )
    .write_attr_button(
        attribute_name="valve_calibration",
        attribute_value=0x01,
        cluster_id=SonoffTRVZBTCluster.cluster_id,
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
        unique_id_suffix="low_battery_for_firmware_upgrade",
        translation_key="low_battery_for_firmware_upgrade",
        fallback_name="Low battery for firmware upgrade",
    )
    .binary_sensor(
        attribute_name="fault_code",
        cluster_id=SonoffTRVZBTCluster.cluster_id,
        attribute_converter=lambda value: bool(value & 0x0010),
        device_class=BinarySensorDeviceClass.PROBLEM,
        unique_id_suffix="battery_status_abnormal",
        translation_key="battery_status_abnormal",
        fallback_name="Battery status abnormal",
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
        attribute_converter=decode_open_window,
        entity_type=EntityType.STANDARD,
        device_class=BinarySensorDeviceClass.WINDOW,
        translation_key="open_window_detected",
        fallback_name="Open window detected",
    )
    .number(
        attribute_name="boost_duration",
        cluster_id=SonoffTRVZBTLocalCluster.cluster_id,
        entity_type=EntityType.STANDARD,
        min_value=1,
        max_value=180,
        step=1,
        unit=UnitOfTime.MINUTES,
        translation_key="boost_duration",
        fallback_name="Boost duration",
    )
    .number(
        attribute_name="timer_duration",
        cluster_id=SonoffTRVZBTLocalCluster.cluster_id,
        entity_type=EntityType.STANDARD,
        min_value=1,
        max_value=1440,
        step=1,
        unit=UnitOfTime.MINUTES,
        translation_key="timer_duration",
        fallback_name="Timer duration",
    )
    .number(
        attribute_name="timer_target_temperature",
        cluster_id=SonoffTRVZBTLocalCluster.cluster_id,
        entity_type=EntityType.STANDARD,
        min_value=5,
        max_value=30,
        step=0.5,
        multiplier=0.01,
        device_class=NumberDeviceClass.TEMPERATURE,
        unit=UnitOfTemperature.CELSIUS,
        translation_key="timer_target_temperature",
        fallback_name="Timer target temperature",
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
        unique_id_suffix="bluetooth_pairing_start",
        translation_key="bluetooth_pairing_start",
        fallback_name="Bluetooth pairing start",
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
        unique_id_suffix="bluetooth_pairing_stop",
        translation_key="bluetooth_pairing_stop",
        fallback_name="Bluetooth pairing stop",
    )
    .enum(
        attribute_name="bluetooth_pairing_status",
        enum_class=SonoffOperationStatus,
        cluster_id=SonoffTRVZBTLocalCluster.cluster_id,
        entity_platform=EntityPlatform.SENSOR,
        entity_type=EntityType.DIAGNOSTIC,
        translation_key="bluetooth_pairing_status",
        fallback_name="Bluetooth pairing status",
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
        entity_type=EntityType.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        unit=PERCENTAGE,
        # TODO: Verify when 0xFF or values above 100 are reported and whether
        # they should be ignored before caching to preserve the last valid position.
        translation_key="valve_position",
        fallback_name="Valve position",
    )
    .add_to_registry()
)
