"""应用层异常。

放在单独模块里，避免应用层内部互相 import 才能拿到异常类型。
"""

from __future__ import annotations


class DatabaseNotReadyError(RuntimeError):
    """数据库文件不存在，或者还没建表。需要先运行 init-db。"""


class GeocodingError(RuntimeError):
    """地理编码失败：上游报错、网络不通、返回格式不对。"""


class GeocodingUnavailableError(GeocodingError):
    """没有配置地图服务，无法把地址转成坐标。"""


class LocationNotFoundError(GeocodingError):
    """地址没有解析出结果，或者结果不在目标城市内。"""


class VenueSearchError(RuntimeError):
    """场地搜索失败：地图服务报错、网络不通、返回格式不对。"""


class VenueServiceUnavailableError(VenueSearchError):
    """没有配置地图服务，无法在线搜索场地。"""


class VenueNotFoundError(VenueSearchError):
    """按关键词没有搜到场地。"""


class WebSearchError(RuntimeError):
    """联网检索失败：上游报错、网络不通、返回格式不对。"""


class WebSearchUnavailableError(WebSearchError):
    """没有配置搜索服务（Tavily key），联网线索功能关闭。"""


class RouteError(RuntimeError):
    """路线规划失败：上游报错、网络不通、没有可用路线。"""


class RouteUnavailableError(RouteError):
    """没有配置地图服务，无法规划路线。"""
