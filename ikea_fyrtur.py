"""Quirk for IKEA of Sweden FYRTUR blind."""

from zigpy.zcl.clusters.general import PollControl

from zhaquirks import CustomCluster
from zhaquirks.builder import QuirkBuilder
from zhaquirks.ikea import IKEA, DoublingPowerConfigClusterIKEA


class FyrturPollControl(CustomCluster, PollControl):
    """FYRTUR poll control cluster."""

    async def apply_custom_configuration(self, *args, **kwargs) -> None:
        """Configure polling intervals."""
        try:
            await self.set_long_poll_interval(8) # def 4
            await self.set_short_poll_interval(2) # def 4
        except Exception as exc:  # noqa: BLE001
            self.debug("Failed to configure polling intervals: %s", exc, exc_info=True)


(
    QuirkBuilder(IKEA, "FYRTUR block-out roller blind")
    .replaces(DoublingPowerConfigClusterIKEA, endpoint_id=1)
    .replaces(FyrturPollControl, endpoint_id=1)
    .add_to_registry()
)
