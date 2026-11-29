"""把云端拉取的充电订单明细写入 Home Assistant 长期统计。

统计 id 形如 ``linchr:<device>_energy``，每笔订单贡献一个数据点，
供 ``statistics-graph`` 卡片直接画折线（chart_type: line, stat_types: [change]）。
"""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .util import order_statistic_points, statistic_object_id

_LOGGER = logging.getLogger(__name__)

SOURCE = "linchr"
UNIT = "kWh"

try:  # HA 2025.2+ 要求显式 mean_type
    from homeassistant.components.recorder.statistics import StatisticMeanType
except ImportError:  # pragma: no cover - 旧版本没有该枚举
    StatisticMeanType = None  # type: ignore[assignment]


def statistic_id(device_id: str) -> str:
    return f"{SOURCE}:{statistic_object_id(device_id)}"


def _metadata(device_id: str, name: str) -> Any:
    from homeassistant.components.recorder.statistics import StatisticMetaData

    kwargs: dict[str, Any] = {
        "has_mean": False,
        "has_sum": True,
        "name": f"领充 {name} 充电明细",
        "source": SOURCE,
        "statistic_id": statistic_id(device_id),
        "unit_of_measurement": UNIT,
        "unit_class": "energy",
    }
    if StatisticMeanType is not None:
        kwargs["mean_type"] = StatisticMeanType.NONE
    try:
        return StatisticMetaData(**kwargs)
    except TypeError:  # pragma: no cover - 兼容更旧的 HA
        kwargs.pop("mean_type", None)
        return StatisticMetaData(**kwargs)


async def async_import_orders(
    hass: HomeAssistant,
    device_id: str,
    name: str,
    rows: list[dict[str, Any] | None],
) -> bool:
    """把订单明细写入长期统计；每次重算先清空旧点，避免重复。

    返回是否真的写入了数据点。
    """
    if "recorder" not in hass.config.components:
        _LOGGER.debug("未启用 recorder，跳过充电明细统计导入")
        return False

    points = order_statistic_points(rows)
    if not points:
        return False

    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import (
        StatisticData,
        async_add_external_statistics,
    )

    sid = statistic_id(device_id)
    try:
        from homeassistant.components.recorder.statistics import (
            async_clear_statistics,
        )

        # 该函数签名在不同 HA 版本间变过（hass / Recorder 实例），两种都试
        try:
            await async_clear_statistics(hass, [sid])
        except TypeError:
            await async_clear_statistics(get_instance(hass), [sid])
    except ImportError:  # pragma: no cover
        pass
    except Exception as err:  # noqa: BLE001 - 清除失败不应中断导入
        _LOGGER.debug("清除旧统计 %s 失败：%s", sid, err)

    payload = [
        StatisticData(
            start=dt_util.as_local(item["start"]),
            state=item["state"],
            sum=item["sum"],
        )
        for item in points
    ]
    try:
        async_add_external_statistics(hass, _metadata(device_id, name), payload)
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("写入充电明细统计 %s 失败：%s", sid, err)
        return False
    _LOGGER.info("充电明细统计已更新：%s，共 %s 个数据点", sid, len(payload))
    return True
