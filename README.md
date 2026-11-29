# 领充 Linchr 充电桩 · Home Assistant 集成

基于 `web.linchr.com.cn/v1/appserver/api` 的自定义集成（custom_components）。这套接口与领充 APP 使用的是同一套云端 API，登录后以 `token` 请求头访问，属于**云端轮询（cloud_polling）** 类型。

当前版本（1.1.0）支持**读取状态 + 写开关与预约时段**；启动/停止充电的接口在抓包中未出现，因此没有实现。

## 安装

手动安装（推荐先备份 `configuration.yaml` 与 `custom_components`）：

1. 把 `custom_components/linchr` 整个目录复制到 Home Assistant 配置目录：`/config/custom_components/linchr`（Docker 一般为 `配置挂载目录/custom_components/linchr`）。
2. 重启 Home Assistant。
3. 「设置 → 设备与服务 → 添加集成」，搜索 **领充 Linchr 充电桩**。

用 HACS 安装：仓库加入 HACS 自定义仓库后安装，目录结构已按 HACS 要求放置（根目录带 `hacs.json`）。

## 配置

| 字段 | 说明 |
| --- | --- |
| 手机号 | 领充 APP 登录手机号 |
| 密码 | APP 登录密码明文，集成内部按接口要求计算 32 位 MD5 |
| 密码已是 MD5 | 已从抓包得到 `password` 的 32 位 MD5 时可直接开启 |

登录成功后按账号 UUID 去重，一个账号只需添加一次；账号下新增充电桩会在下次轮询后自动重新加载实体。

扫描间隔在集成「配置」里调整，默认 60 秒，范围 15–600 秒。

## 实体

每台桩（每个充电枪）会生成以下实体，名称可在中文/英文界面自动切换：

**传感器**

| 实体 | 来源字段 | 单位 |
| --- | --- | --- |
| 充电状态 | `chargeStatus` / `gunStatus` / `power` | 枚举：空闲、已插枪待机、充电中、充电完成、故障 |
| 实时功率 | `power` | kW |
| 电压 | `voltage` | V |
| 电流 | `electric` | A |
| 电池电量 | `soc` | %（未充电且为 0 时不显示） |
| 本次充电电量 | `chargePower` | kWh |
| 本次充电时长 | `chargeTime` | min |
| 预计剩余时间 | `remainingTime` | min |
| 当前电价 | `price` | CNY/kWh |
| 预约时段 | `GetReserveTime` 起止时分 | `22:10-00:00` |
| 最近插枪时间 | `lastConnectTime` | 时间戳 |
| 周期统计电量 / 次数 / 平均电量 | `GetPowerInfo` 的 `power` / `count` / `averagePower` | kWh / 次 / kWh |
| 近 7 天充电电量 / 次数 / 最近一单电量 | `GetHistoryOrder` 订单汇总 | kWh / 次 / kWh |

**二进制传感器**

| 实体 | 判定 |
| --- | --- |
| 正在充电 | `power ≥ 0.1 kW` 或 `chargeStatus ∈ {1,2}` |

**开关（可写）**

| 实体 | 参数 ID | 读取接口 |
| --- | --- | --- |
| 预约充电 | 106012 | `GetReserveSwitch` |
| 无感充电 | 106011 | `GetNoFeelSwitch` |
| 设备锁定 | 106013 | `GetDeviceLockSwitch` |
| 本地充电 | 106009 | `GetLocalChargingSwitch` |

**时间（可写）**

| 实体 | 作用 |
| --- | --- |
| 预约开始时间 / 预约结束时间 | 写入 `POST /charge/SetReserveCharge`，改一端时另一端沿用当前值 |

## 接口链路

**读**

1. `GET /User/LoginInByPassword?phone=&password=<md5>` → 返回 `data.token`、`data.useruuid`。
2. 后续所有请求带请求头 `token: <上一步的 token>`。
3. `GET /UserDevice/GetDeviceList?uuid=<useruuid>` → 账号下充电桩列表。
4. 每台桩并发拉取：`Statistics/GetChargingRealTimeData`、`charge/GetPowerInfo`、`charge/GetReserveTime`、`charge/GetReserveSwitch`、`charge/GetNoFeelSwitch`、`charge/GetDeviceLockSwitch`、`charge/GetLocalChargingSwitch`（均以 `deviceid` 作为参数）。
5. 订单：`POST /Order/GetHistoryOrder`，JSON 体为 `pageIndex/pageCount/starttime/endtime/deviceid/uuid`，结果缓存 15 分钟。

**写**

1. 开关：`GET /charge/SetParameters?deviceid=&pointType=1&ID=<参数ID>&value=0|1`，返回 `{"code":1,"data":true}`。
2. 预约时段：`POST /charge/SetReserveCharge`，JSON 体
   `{"deviceid","userid"=<账号uuid>,"starthour":"22","startminute":"10","endhour":"00","endminute":"00","reserveType":255,"reserveUpdateType":0,"reserveChargeType":1}`，时分是**两位字符串**。

令牌失效（HTTP 401/403 或响应 `code != 1` 且消息含「登录/过期/失效」）时会自动重新登录并重试一次，并发请求共用同一次登录；连续失败会触发 HA 的重新认证流程。

## 写入的回读延迟

抓包里可以看到：写入 `SetParameters` 后立刻读 `GetXxxSwitch`，返回的仍是**旧值**（例如设 `106013=0` 后读回 `"1"`，设 `106012=1` 后读回 `"0"`）。说明云端受理与设备回读之间有延迟。

集成的处理方式：写成功后先在本地保持目标状态 20 秒（乐观显示），20 秒后再主动刷新一次真值。若你的桩回读更慢，把 `const.py` 里的 `WRITE_GRACE_SECONDS` 调大即可。

## 已知限制

- **没有启动/停止充电**：两次抓包都没有 `StartCharge` 之类的接口，所以不做猜测实现。若你能抓一次"APP 上点开始充电/停止充电"的请求，可按同一套架构补 `button` 平台。
- `SOC 目标`、`静音模式`、`配置功率` 三个读接口对该桩返回 `data: null`（`GetVINSetValue` 直接 404），判定为设备不支持，未做实体。
- `chargeStatus`、`gunStatus` 的状态码含义部分来自实测推断（`gunStatus=4` 与插枪时间同步更新，判为「已插枪待机」）。如与实车不符，改 `util.py` 里的 `CHARGE_STATUS_MAP` / `GUN_STATUS_MAP`，原始码保留在实体属性 `gun_status`、`charge_status` 中。
- `soc` 对交流桩通常无 BMS 数据，未充电时恒为 0，故在未充电阶段置为不可用。
- 周期统计电量（`GetPowerInfo`）的统计周期由服务端决定，文档未明确，按测量值呈现，不参与能源面板累加。

## 从 1.0.0 升级

1.0.0 里的三个只读二进制传感器（预约充电开关、无感充电开关、设备锁定开关）已换成可写 `switch` 实体，`unique_id` 改用 `-control-` 前缀以避免冲突。升级后旧的三个 `binary_sensor` 条目会显示为不可用，在「设置 → 设备与服务 → 实体」里删掉即可。

## 调试

纯函数单测：

```powershell
python -m unittest discover -s tests -v
```

真实账号只读自检（不会启动充电，也不会改开关）：

```powershell
python scripts\live_check.py --phone 13800000000 --password "明文密码" --orders
```

日志：`设置 → 系统 → 日志`，筛选 `custom_components.linchr`。可临时把 `custom_components.linchr.api` 的日志级别调成 debug 查看接口重试过程。

## 目录结构

```
custom_components/linchr/
├── __init__.py        # 入口：登录、协调器、账号设备
├── api.py             # HTTP 客户端、token 复用与重登、读写接口
├── config_flow.py     # 登录 / 重新认证 / 选项
├── coordinator.py     # 轮询、快照合并、订单缓存
├── entity.py          # 可写实体基类（设备信息、写后乐观状态）
├── sensor.py          # 17 个传感器
├── binary_sensor.py   # 正在充电
├── switch.py          # 4 个可写开关
├── time.py            # 预约开始/结束时间
├── util.py            # 纯函数（MD5、状态映射、时长/时间解析、订单汇总）
├── const.py
├── manifest.json
├── strings.json
└── translations/{en,zh-Hans}.json
```
