"""领充（Linchr）云平台集成常量。"""

DOMAIN = "linchr"

API_BASE = "https://web.linchr.com.cn/v1/appserver/api"
WEB_URL = "https://web.linchr.com.cn"
USER_AGENT = "Dart/3.3 (dart:io)"
REQUEST_TIMEOUT = 20

# 配置项
CONF_PHONE = "phone"
CONF_PASSWORD = "password"
CONF_PASSWORD_MD5 = "password_md5"
CONF_PASSWORD_IS_MD5 = "password_is_md5"
CONF_SCAN_INTERVAL = "scan_interval"

DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 15
MAX_SCAN_INTERVAL = 600

# 充电订单缓存时间（秒），订单接口较重，不跟随实时轮询
ORDER_REFRESH_SECONDS = 900
# 订单统计回看天数
ORDER_LOOKBACK_DAYS = 7

# 设备参数 ID（SetParameters 的 ID 参数，写入值为 0/1）
PARAM_LOCAL_CHARGING = 106009
PARAM_NOFEEL = 106011
PARAM_RESERVE = 106012
PARAM_DEVICE_LOCK = 106013

# SetReserveCharge 的固定字段（抓包实测值）
RESERVE_TYPE = 255
RESERVE_UPDATE_TYPE = 0
RESERVE_CHARGE_TYPE = 1

# 写操作后的本地乐观显示窗口（秒），等待设备回读
WRITE_GRACE_SECONDS = 20
