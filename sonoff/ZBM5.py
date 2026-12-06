"""Quirk for Sonoff ZBM5."""

from typing import Any, Final

from zigpy.exceptions import ZigbeeException
import zigpy.types as t
from zigpy.zcl import (
    AttributeReadEvent,
    AttributeReportedEvent,
    AttributeUpdatedEvent,
    AttributeWrittenEvent,
    ClusterType,
)
from zigpy.zcl.clusters.general import OnOff
from zigpy.zcl.foundation import BaseAttributeDefs, DataTypeId, Status, ZCLAttributeDef
from zigpy.zdo.types import MACCapabilityFlags, NodeDescriptor

from zhaquirks import LocalDataCluster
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


class SonoffDetachedRelayAction(t.enum8):
    """Detached relay action."""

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
        detach_relay_action = ZCLAttributeDef(
            id=0x0028,
            type=SonoffDetachedRelayAction,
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
        """Init and listen for attribute changes."""
        super().__init__(*args, **kwargs)
        self.on_event(
            AttributeReportedEvent.event_type,
            self._handle_button_event,
        )
        for event in (
            AttributeReadEvent,
            AttributeReportedEvent,
            AttributeUpdatedEvent,
            AttributeWrittenEvent,
        ):
            self.on_event(event.event_type, self._handle_mask_change)

    def _handle_mask_change(
        self,
        event: AttributeReadEvent
        | AttributeReportedEvent
        | AttributeUpdatedEvent
        | AttributeWrittenEvent,
    ) -> None:
        """Sync relay states to local config cluster on mask change."""
        if isinstance(event, AttributeWrittenEvent) and event.status != Status.SUCCESS:
            return
        if event.attribute_id in (
            self.AttributeDefs.detach_relay_mask.id,
            self.AttributeDefs.single_press_only_mask.id,
        ):
            self.endpoint.sonoff_input_config.update_states(
                event.attribute_id, event.value
            )

    def _handle_button_event(self, event: AttributeReportedEvent) -> None:
        """Handle detached relay button events."""
        if event.attribute_id != self.AttributeDefs.detach_relay_action.id:
            return

        if event.value == SonoffDetachedRelayAction.DoublePress:
            self.listener_event(ZHA_SEND_EVENT, "double_press", [])
        elif event.value == SonoffDetachedRelayAction.LongPress:
            self.listener_event(ZHA_SEND_EVENT, "long_press", [])

    async def apply_custom_configuration(self, *args, **kwargs):
        """Read configuration masks during pairing."""
        if self.endpoint.endpoint_id != 1:
            return
        # XXX: We should have a quirks v2 API for adding attributes to ZCL_INIT_ATTRS
        try:
            await self.read_attributes(
                [
                    self.AttributeDefs.detach_relay_mask.id,
                    self.AttributeDefs.single_press_only_mask.id,
                ]
            )
        except (TimeoutError, ZigbeeException) as exc:
            self.warning("Failed to read configuration masks: %s", exc)


class SonoffInputConfigCluster(LocalDataCluster):
    """Local cluster for individual relay configuration switches."""

    cluster_id = 0xFBFE
    ep_attribute = "sonoff_input_config"

    class AttributeDefs(BaseAttributeDefs):
        """Attribute definitions."""

        relay_1_detached: Final = ZCLAttributeDef(id=0x0000, type=t.Bool)
        relay_2_detached: Final = ZCLAttributeDef(id=0x0001, type=t.Bool)
        relay_3_detached: Final = ZCLAttributeDef(id=0x0002, type=t.Bool)
        relay_1_single_press_only: Final = ZCLAttributeDef(id=0x0003, type=t.Bool)
        relay_2_single_press_only: Final = ZCLAttributeDef(id=0x0004, type=t.Bool)
        relay_3_single_press_only: Final = ZCLAttributeDef(id=0x0005, type=t.Bool)

    _RELAY_BITS: dict[int, int] = {
        AttributeDefs.relay_1_detached.id: SonoffRelayMask.Relay1,
        AttributeDefs.relay_2_detached.id: SonoffRelayMask.Relay2,
        AttributeDefs.relay_3_detached.id: SonoffRelayMask.Relay3,
    }

    _SINGLE_PRESS_ONLY_BITS: dict[int, int] = {
        AttributeDefs.relay_1_single_press_only.id: SonoffRelayMask.Relay1,
        AttributeDefs.relay_2_single_press_only.id: SonoffRelayMask.Relay2,
        AttributeDefs.relay_3_single_press_only.id: SonoffRelayMask.Relay3,
    }

    _DEFAULT_VALUES = {
        AttributeDefs.relay_1_detached.id: t.Bool.false,
        AttributeDefs.relay_2_detached.id: t.Bool.false,
        AttributeDefs.relay_3_detached.id: t.Bool.false,
        AttributeDefs.relay_1_single_press_only.id: t.Bool.false,
        AttributeDefs.relay_2_single_press_only.id: t.Bool.false,
        AttributeDefs.relay_3_single_press_only.id: t.Bool.false,
    }

    def update_states(self, attr_id: int, mask: int) -> None:
        """Update individual configuration states from a bitmap mask."""
        if attr_id == SonoffCluster.AttributeDefs.detach_relay_mask.id:
            bits = self._RELAY_BITS
        elif attr_id == SonoffCluster.AttributeDefs.single_press_only_mask.id:
            bits = self._SINGLE_PRESS_ONLY_BITS

        for local_attr_id, bit in bits.items():
            self._update_attribute(local_attr_id, bool(mask & bit))

    async def write_attributes(
        self,
        attributes: dict[str | int | ZCLAttributeDef, Any],
        **kwargs,
    ) -> list:
        """Translate per-relay writes into a mask write on real SonoffCluster."""
        for attr, value in attributes.items():
            attr_id = self.find_attribute(attr).id

            if attr_id in self._RELAY_BITS:
                mask_attr_id = SonoffCluster.AttributeDefs.detach_relay_mask.id
                bit = self._RELAY_BITS[attr_id]
            elif attr_id in self._SINGLE_PRESS_ONLY_BITS:
                mask_attr_id = SonoffCluster.AttributeDefs.single_press_only_mask.id
                bit = self._SINGLE_PRESS_ONLY_BITS[attr_id]

            mask = self.endpoint.sonoff_cluster.get(mask_attr_id, 0)

            if value:
                mask |= bit
            else:
                mask &= ~bit

        return await self.endpoint.sonoff_cluster.write_attributes({mask_attr_id: mask})


class SonoffZBM5Device(CustomZigpyDevice):
    """Correct mains power capability for ZBM5 devices."""

    node_desc: NodeDescriptor | None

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
    .adds(SonoffInputConfigCluster)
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
    multi_press_support: bool = False,
) -> QuirkBuilder:
    """Configure channel devices, relay settings and button events."""
    attributes = SonoffInputConfigCluster.AttributeDefs

    for channel in range(1, channel_count + 1):
        button = (BUTTON_1, BUTTON_2, BUTTON_3)[channel - 1]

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
            .switch(
                getattr(attributes, f"relay_{channel}_detached").name,
                SonoffInputConfigCluster.cluster_id,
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

        if multi_press_support:
            if channel != 1:
                builder.replaces(SonoffCluster, endpoint_id=channel)

            builder.switch(
                getattr(attributes, f"relay_{channel}_single_press_only").name,
                SonoffInputConfigCluster.cluster_id,
                child_device_id=child_device_id,
                translation_key="single_press_only",
                fallback_name="Single press only",
            )

            triggers.update(
                {
                    (DOUBLE_PRESS, button): {
                        COMMAND: "double_press",
                        CLUSTER_ID: SonoffCluster.cluster_id,
                        ENDPOINT_ID: channel,
                    },
                    (LONG_PRESS, button): {
                        COMMAND: "long_press",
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

    zbm5_multi_press = zbm5_single_press.clone(omit_man_model_data=False)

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
            zbm5_multi_press,
            channel_count,
            multi_press_support=True,
        )
        .firmware_version_filter(
            min_version=MIN_FIRMWARE_VERSION,
            allow_missing=False,
        )
        .add_to_registry()
    )
