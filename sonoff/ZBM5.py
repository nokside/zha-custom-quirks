"""Quirk for Sonoff ZBM5."""

from typing import Final

from zha.application.platforms import AttrConfig, ClusterConfig
from zha.application.platforms.switch import ConfigurableAttributeSwitch
import zigpy.types as t
from zigpy.zcl import AttributeReportedEvent, ClusterType
from zigpy.zcl.clusters.general import OnOff
from zigpy.zcl.foundation import BaseAttributeDefs, DataTypeId, ZCLAttributeDef
from zigpy.zdo.types import MACCapabilityFlags

from zhaquirks.builder import (
    BinarySensorDeviceClass,
    ButtonEvent,
    ButtonEventType,
    EntityFilter,
    EntityPlatform,
    EntityType,
    QuirkBuilder,
)
from zhaquirks.clusters import CustomCluster
from zhaquirks.const import (
    BUTTON_1,
    BUTTON_2,
    BUTTON_3,
    CLUSTER_ID,
    COMMAND,
    COMMAND_DOUBLE,
    COMMAND_HOLD,
    COMMAND_TOGGLE,
    DOUBLE_PRESS,
    ENDPOINT_ID,
    LONG_PRESS,
    SHORT_PRESS,
    ZHA_SEND_EVENT,
)
from zhaquirks.device import CustomZigpyDevice

MIN_FIRMWARE_VERSION: Final = 0x00001009


class SonoffWorkMode(t.enum8):
    """work mode."""

    EndDevice = 0x00
    Router = 0x01


class SonoffRelayMask(t.bitmap8):
    """Relay mask."""

    Relay1 = 0b00000001
    Relay2 = 0b00000010
    Relay3 = 0b00000100


class SonoffExtendedButtonAction(t.enum8):
    """Extended button action."""

    DoublePress = 0x02
    LongPress = 0x03


class SonoffCluster(CustomCluster):
    """Custom Sonoff cluster for real device attributes."""

    cluster_id = 0xFC11
    ep_attribute = "sonoff_cluster"

    class AttributeDefs(BaseAttributeDefs):
        """Attribute definitions."""

        network_indicator = ZCLAttributeDef(
            id=0x0001,
            type=t.Bool,
            manufacturer_code=None,
        )
        work_mode = ZCLAttributeDef(
            id=0x0018,
            type=SonoffWorkMode,
            manufacturer_code=None,
        )
        detach_relay_mask = ZCLAttributeDef(
            id=0x0019,
            type=SonoffRelayMask,
            manufacturer_code=None,
        )
        extended_button_action = ZCLAttributeDef(
            id=0x0028,
            type=SonoffExtendedButtonAction,
            zcl_type=DataTypeId.uint8,
            access="p",
            manufacturer_code=None,
        )
        single_press_only_mask = ZCLAttributeDef(
            id=0x002B,
            type=SonoffRelayMask,
            manufacturer_code=None,
        )

    def __init__(self, *args, **kwargs):
        """Initialize the cluster and listen for button reports."""
        super().__init__(*args, **kwargs)
        self.on_event(AttributeReportedEvent.event_type, self._handle_button_event)

    def _handle_button_event(self, event: AttributeReportedEvent) -> None:
        """Handle extended button events."""
        if event.attribute_id != self.AttributeDefs.extended_button_action.id:
            return

        if event.value == SonoffExtendedButtonAction.DoublePress:
            self.listener_event(ZHA_SEND_EVENT, COMMAND_DOUBLE, {})
        elif event.value == SonoffExtendedButtonAction.LongPress:
            self.listener_event(ZHA_SEND_EVENT, COMMAND_HOLD, {})


class SonoffRelayMaskSwitch(ConfigurableAttributeSwitch):
    """Configuration switch for an individual relay bit."""

    _server_cluster_config = {
        SonoffCluster.cluster_id: ClusterConfig(
            attributes={
                SonoffCluster.AttributeDefs.detach_relay_mask: AttrConfig(
                    read_on_startup=True
                ),
                SonoffCluster.AttributeDefs.single_press_only_mask: AttrConfig(
                    read_on_startup=True
                ),
            },
        ),
    }

    def __init__(self, *args, relay: SonoffRelayMask, **kwargs) -> None:
        """Initialize the switch for a relay bit."""
        self._relay = relay
        super().__init__(*args, **kwargs)

    @property
    def is_on(self) -> bool:
        """Return the state of the relay bit."""
        return bool(self._cluster.get(self._attribute_name) & self._relay)

    async def async_turn_on_off(self, state: bool) -> None:
        """Update the relay bit without changing the other bits."""
        mask = self._cluster.get(self._attribute_name)
        mask = (mask | self._relay) if state else (mask & ~self._relay)
        await self._cluster.write_attributes({self._attribute_name: mask})
        self.maybe_emit_state_changed_event()


class SonoffZBM5Device(CustomZigpyDevice):
    """Correct mains power capability for ZBM5 devices."""

    def __init__(self, *args, **kwargs):
        """Correct the node descriptor."""
        super().__init__(*args, **kwargs)

        if (
            self.node_desc is not None
            and self.node_desc.mac_capability_flags is not None
            and not self.node_desc.is_mains_powered
        ):
            self.node_desc = self.node_desc.replace(
                mac_capability_flags=(
                    self.node_desc.mac_capability_flags
                    | MACCapabilityFlags.MainsPowered
                )
            )


zbm5 = (
    QuirkBuilder()
    .zigpy_device_class(SonoffZBM5Device)
    .replaces(SonoffCluster)
    .enum(
        SonoffCluster.AttributeDefs.work_mode.name,
        SonoffWorkMode,
        SonoffCluster.cluster_id,
        entity_type=EntityType.DIAGNOSTIC,
        entity_platform=EntityPlatform.SENSOR,
        child_device_id=None,
        translation_key="work_mode",
        fallback_name="Work mode",
    )
    .switch(
        SonoffCluster.AttributeDefs.network_indicator.name,
        SonoffCluster.cluster_id,
        child_device_id=None,
        translation_key="network_indicator",
        fallback_name="Network indicator",
    )
)


def _configure_channels(
    builder: QuirkBuilder,
    channel_count: int,
    *,
    extended_action_support: bool = False,
) -> QuirkBuilder:
    """Configure channel devices, relay settings and button events."""
    attributes = SonoffCluster.AttributeDefs

    for channel in range(1, channel_count + 1):
        button = (BUTTON_1, BUTTON_2, BUTTON_3)[channel - 1]
        relay = SonoffRelayMask(1 << (channel - 1))

        if channel_count > 1:
            child_device_id = str(channel)
            unique_id_suffix = f"button_{channel}"

            builder.child_device(
                child_device_id,
                endpoint_id=channel,
                translation_key="channel",
                translation_placeholders={"index": child_device_id},
                fallback_name=f"Channel {channel}",
            )
        else:
            child_device_id = None
            unique_id_suffix = "button"

        (
            builder.adds(
                OnOff,
                endpoint_id=channel,
                cluster_type=ClusterType.Client,
            )
            .removes_entity(
                EntityFilter(
                    endpoint_id=channel,
                    cluster_id=OnOff.cluster_id,
                    device_class=BinarySensorDeviceClass.OPENING,
                )
            )
            .adds_entity(
                SonoffRelayMaskSwitch,
                endpoint_id=1,
                cluster_id=SonoffCluster.cluster_id,
                attribute_name=attributes.detach_relay_mask.name,
                relay=relay,
                unique_id_suffix=f"relay_{channel}_detached",
                child_device_id=child_device_id,
                translation_key="detach_relay",
                fallback_name="Detach relay",
            )
        )

        triggers = {
            (SHORT_PRESS, button): {
                COMMAND: COMMAND_TOGGLE,
                ENDPOINT_ID: channel,
            }
        }

        events = [
            ButtonEvent(
                event_type=ButtonEventType.SINGLE_PRESS,
                trigger=(SHORT_PRESS, button),
            )
        ]

        if extended_action_support:
            if channel != 1:
                builder.replaces(SonoffCluster, endpoint_id=channel)

            builder.adds_entity(
                SonoffRelayMaskSwitch,
                endpoint_id=1,
                cluster_id=SonoffCluster.cluster_id,
                attribute_name=attributes.single_press_only_mask.name,
                relay=relay,
                unique_id_suffix=f"relay_{channel}_single_press_only",
                child_device_id=child_device_id,
                translation_key="single_press_only",
                fallback_name="Single-press only",
            )

            triggers.update(
                {
                    (DOUBLE_PRESS, button): {
                        COMMAND: COMMAND_DOUBLE,
                        CLUSTER_ID: SonoffCluster.cluster_id,
                        ENDPOINT_ID: channel,
                    },
                    (LONG_PRESS, button): {
                        COMMAND: COMMAND_HOLD,
                        CLUSTER_ID: SonoffCluster.cluster_id,
                        ENDPOINT_ID: channel,
                    },
                }
            )

            events.extend(
                [
                    ButtonEvent(
                        event_type=ButtonEventType.MULTI_PRESS,
                        trigger=(DOUBLE_PRESS, button),
                        press_count=2,
                    ),
                    ButtonEvent(
                        event_type=ButtonEventType.LONG_PRESS_START,
                        trigger=(LONG_PRESS, button),
                    ),
                ]
            )

        builder.device_automation_triggers(triggers).button_event(
            events=events,
            cluster_id=OnOff.cluster_id,
            cluster_type=ClusterType.Client,
            endpoint_id=channel,
            unique_id_suffix=unique_id_suffix,
            translation_key="button",
            fallback_name="Button",
        )

    return builder


for channel_count in (1, 2, 3):
    zbm5_single_press = (
        zbm5.clone()
        .applies_to("SONOFF", f"ZBM5-{channel_count}C-80/86")
        .applies_to("SONOFF", f"ZBM5-{channel_count}C-120")
    )

    zbm5_extended_action = zbm5_single_press.clone(omit_man_model_data=False)

    (
        _configure_channels(zbm5_single_press, channel_count)
        .firmware_version_filter(
            max_version=MIN_FIRMWARE_VERSION,
            allow_missing=True,
        )
        .add_to_registry()
    )

    (
        _configure_channels(
            zbm5_extended_action,
            channel_count,
            extended_action_support=True,
        )
        .firmware_version_filter(
            min_version=MIN_FIRMWARE_VERSION,
            allow_missing=False,
        )
        .add_to_registry()
    )
