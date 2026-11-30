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
# 登录令牌缓存，减少每次启动都登录；仅作加速，失效会自动重登
CONF_TOKEN = "token"
CONF_USER_UUID = "user_uuid"

# 扫描间隔只作用于「实时数据」这一个轻接口；重接口与物联网卡另有缓存周期
DEFAULT_SCAN_INTERVAL = 30
MIN_SCAN_INTERVAL = 10
MAX_SCAN_INTERVAL = 600

# 重接口（周期电量、预约、4 个开关快照）缓存时间（秒）
HEAVY_REFRESH_SECONDS = 300
# 物联网卡到期信息缓存时间（秒），几乎不变，没必要每轮都查
TRAFFIC_REFRESH_SECONDS = 6 * 3600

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
# 开始/停止充电后设备状态刷新更慢，乐观窗口与回读时机单独给
CHARGE_COMMAND_GRACE_SECONDS = 25
CHARGE_POLL_AFTER_COMMAND = (5, 20)

# 历史充电数据（全部年份）本地缓存
STORAGE_VERSION = 1
STORAGE_KEY_TEMPLATE = "linchr.{entry_id}.lifetime"
LIFETIME_REFRESH_SECONDS = 24 * 3600
LIFETIME_MAX_PAGES_PER_YEAR = 20

# 历史统计回看年限（0 表示从设备入网年起全部年份）
CONF_HISTORY_YEARS = "history_years"
DEFAULT_HISTORY_YEARS = 3
MAX_HISTORY_YEARS = 20

# 物联网卡到期前的提醒阈值（天）
CARD_WARNING_DAYS = 30

# 令牌失效时先自动重登，连续失败达到该次数才要求用户重新认证
AUTH_RETRY_LIMIT = 3
