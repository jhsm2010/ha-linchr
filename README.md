# 领充 Linchr 充电桩 · Home Assistant 集成

基于 `web.linchr.com.cn/v1/appserver/api` 的自定义集成（custom_components）。这套接口与领充 APP 使用的是同一套云端 API，登录后以 `token` 请求头访问，属于**云端轮询（cloud_polling）** 类型。

当前版本（1.3.1）支持**读取状态 + 写开关与预约时段 + 充电总开关 + 物联网卡到期提醒 + 历年累计统计 + 充电明细折线统计**；实体 ID 固定为「序列号_键」，重命名设备也不会变。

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
| 历史统计年限 | 首次配置时拉取近几年的充电记录用于累计统计，默认 3 年；填 0 表示从设备入网年份起全部年份，无数据的年份自动跳过 |

登录成功后按账号 UUID 去重，一个账号只需添加一次；账号下新增充电桩会在下次轮询后自动重新加载实体。

扫描间隔在集成「配置」里调整，默认 30 秒，范围 10–600 秒，只作用于实时数据（见下文「刷新机制」）。

## 刷新机制

一轮刷新被拆成快慢两档，避免为了电压电流把整轮接口都跑一遍：

| 数据 | 接口 | 频率 |
| --- | --- | --- |
| 实时功率/电压/电流/状态/本次电量/SOC | `GetChargingRealTimeData`（单请求，实测约 35 ms） | 跟随扫描间隔，默认 30 秒 |
| 周期电量、预约时段、4 个开关快照 | `GetPowerInfo`、`GetReserveTime`、4 个 `Get*Switch` | 300 秒 |
| 最近 7 天订单统计 | `GetHistoryOrder` | 900 秒 |
| 物联网卡到期 | `trafficcard/querycardendtime` | 6 小时 |
| 历年累计 + 明细统计 | 逐年分页订单 | 24 小时，或年限变更时 |

**为什么还觉得慢**：领充云端的设备数据是设备侧**每分钟上传一次**（实测 `lastConnectTime` 每约 60 秒才变一次），集成再快也只能拿到云端的旧值。把扫描间隔设成 10–30 秒，是为了让云端一更新就能马上被 HA 取到，而不是再多等一个周期。

写开关/预约后会立即清掉该桩的重接口缓存，并在 20 秒后主动回读一次，所以写入的实体不会因为缓存而显示旧值。

排查卡顿时看「充电状态」实体的属性：`polled_at` 是本地拉取时间，`last_connect_time` 是设备在云端的最近上报时间。`polled_at` 一直在走而数值不变，说明是云端/设备侧没更新；两者都停住才是集成没刷新。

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
| 累计充电电量 / 累计充电次数 | 历年订单全量汇总（见下文） | kWh / 次 |
| 物联网卡到期时间 / 剩余天数（诊断） | `trafficcard/querycardendtime` 的 `info` 文本 | 时间戳 / 天 |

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

**充电总开关（可写，`switch.charge_switch`）**

| 状态 | 含义 |
| --- | --- |
| 开 | 设备回读为充电中（`power ≥ 0.1 kW` 或 `chargeStatus ∈ {1,2}`） |
| 关 | 未充电 |

打开下发 `GET /charge/Charge?deviceid=&userid=&usernickname=`，关闭下发 `GET /charge/StopCharge?…`，成功都返回 `data: true`。

状态不是靠本地猜测：指令受理后先按目标状态显示 25 秒（乐观窗口），期间在 5 秒、20 秒各回读一次实时数据，设备一旦上报真实状态就覆盖。云端拒绝时（如「当前设备状态不支持停止充电」「设备未连接，请连接后启动充电!」）直接抛错并把开关打回回读到的真实位置，不会留在错误状态。

### 实体 ID 规则

实体 ID 是写死的，格式为 `<平台>.<序列号>_<键>`：序列号取设备 `deviceSN`，转小写并把非字母数字换成下划线；拿不到序列号时退回 `deviceid` 前 12 位。本机（SN `9324080003303101050349A0`）实际是：

- `sensor.9324080003303101050349a0_status`、`sensor.9324080003303101050349a0_power`、`sensor.9324080003303101050349a0_lifetime_energy`
- `binary_sensor.9324080003303101050349a0_charging`
- `switch.9324080003303101050349a0_reserve_enabled`（其余开关同理）
- `time.9324080003303101050349a0_reserve_start` / `..._reserve_end`

这样重命名设备、切换界面语言都不会改变 entity_id，自动化与卡片可以放心引用。升级到 1.2.4 后首次加载会把旧实体 ID 一次性迁移成新格式（unique_id 不变，历史状态与统计不丢），原来卡片、自动化里写旧的 entity_id 需要同步替换。

设备名称也追加了序列号（`设备名 + SN`），多桩场景在界面上更容易区分。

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
3. 开始/停止充电：`GET /charge/Charge` 与 `GET /charge/StopCharge`，参数 `deviceid`、`userid=<账号uuid>`、`usernickname=<昵称>`，成功返回 `{"code":1,"data":true}`；`code` 为 0 时 `message` 就是设备拒绝的原因（如「设备未连接，请连接后启动充电!」）。

令牌失效（HTTP 401/403 或响应 `code != 1` 且消息含「登录/过期/失效」）时会自动重新登录并重试一次，并发请求共用同一次登录；连续失败会触发 HA 的重新认证流程。

## 物联网卡（流量卡）

`GET /trafficcard/querycardendtime?devicecode=<设备SN>&phone=<账号手机号>`，返回

```json
{"time": "2026-11-30T01:08:47+08:00", "falg": false, "info": "…到期时间:09/30/2027 23:59:59…"}
```

`falg` 是云端给出的到期告警位，`info` 是给用户看的整段中文提示。集成从 `info` 里用正则提取「到期时间:MM/DD/YYYY HH:MM:SS」，转成带时区的时间戳：

- `sensor.物联网卡到期时间`：时间戳（`device_class: timestamp`），可直接拿去写自动化。
- `sensor.物联网卡剩余天数`：与当前时间的差值，属性里带 ICCID、原始提示文案、`falg` 告警位与查询时间。

示例自动化：剩余天数低于 60 天时提醒续费。

**集成自带提醒**：剩余天数 ≤ 30 天（`CARD_WARNING_DAYS`）时，集成会在 HA 的「通知/消息」里自动留一条提醒，包含剩余天数、到期时刻与 ICCID；同一台桩每天最多提醒一次。到期后续费成功，提醒随实体状态更新，旧通知可在消息中心手动关闭。

```yaml
automation:
  - alias: 充电桩物联网卡续费提醒
    trigger:
      - platform: numeric_state
        entity_id: sensor.xxxx_iot_card_days_left
        below: 60
    action:
      - service: notify.persistent_notification
        data:
          title: 充电桩物联网卡即将到期
          message: >-
            距离到期还有 {{ states('sensor.xxxx_iot_card_days_left') }} 天，
            请及时续费，否则远程控制会失效。
```

## 令牌缓存与自动重登

登录接口的 `token` 有效期有限，但没必要每次启动都登录：

1. 首次配置登录后，把 `token` 与 `useruuid` 一起写回配置条目（`entry.data`）。
2. 后续启动直接用缓存令牌拉设备列表，**正常情况零登录**；只有当令牌确实过期（服务端返回 401/403 或业务码提示登录失效）才重新登录一次，`_request` 内部带锁，并发请求共享同一次重登。
3. 重登成功后新令牌再写回配置条目。扫描间隔不变时不会因此触发重载（update listener 只在选项里的间隔变化才 reload），避免"写回 → 重载 → 再登录"的死循环。
4. 连续 3 次重登都失败（`AUTH_RETRY_LIMIT`）说明密码已改或被风控，抛 `ConfigEntryAuthFailed`，**同时在 HA 消息中心发一条「领充账号登录失败」通知**（附最后一次失败原因与处理建议），HA 会在集成卡片上提示重新认证，输入新密码即可，旧令牌自动作废。重登成功后该通知自动撤回。

## 历年累计（首次配置全量拉取）

`Order/GetHistoryOrder` 支持任意时间区间，所以累计统计的做法是：

1. 时间窗在配置里可选（首次配置表单 / 集成选项里的「历史统计年限」）：默认 **近 3 年**，填 0 表示从 `bandTime` 入网年份起全部年份，上限 20 年。起始年份不会早于入网年份，也不会超过今年。
2. 首次配置（或本地没有缓存、或年限被改动）时，按年逐年拉取，每年最多 20 页 × 100 条，直到累计条数达到服务端返回的 `total`；**某年第一页就是空记录时直接跳过该年**，不发多余请求。
3. 汇总结果写入 `homeassistant.helpers.storage.Store`（key 为 `linchr.<entry_id>.lifetime`），保存设备维度的：
   `total_energy`、`sessions`、`by_year`、`first`/`last`、`updated`、以及本次统计用的 `years`。
3. 之后每 24 小时（`LIFETIME_REFRESH_SECONDS`）在后台重算一次；`by_year` 与首末单时间挂在 `累计充电电量` 实体的属性里，可直接用于报表。
4. 全部年份按订单 `starttime` 归年，跨零点的单归入开始那天所属的年份。

实测同一账号（入网 2024-09，截至 2026-11-29）累计为 **283 单 / 5074.107 kWh**，分年 2024 822.608、2025 2200.06、2026 2051.439 kWh，可作为口径参照。

## 充电明细折线图

现有实体保持不变：集成额外把**每一笔订单**写进 Home Assistant 长期统计表，统计 id 为

```
linchr:<device_id 清洗后的下划线形式>_energy
```

例：`linchr:2535c329_6118_4ba1_96fc_58abbadf8d4f_energy`。每个数据点对应一笔订单，`state` 是该单电量，`sum` 是累计电量。

写入时机：首次配置、每 24 小时重算、以及修改「历史统计年限」后。每次重算先清空该统计的旧点再全量写入，所以曲线口径始终等于当前年限窗口。**升级到含统计功能的版本时，本地汇总缓存的 `stats_written` 标记缺失会强制重算一次并补写统计**，不需要手动改选项。未启用 `recorder` 时自动跳过（只打 debug 日志），不影响任何实体。

用 HA 内建统计图卡片画折线（不需要装任何前端卡片）：

```yaml
type: statistics-graph
title: 充电明细（每单电量）
chart_type: line
period: day
days_to_show: 30
stat_types:
  - change
entities:
  - linchr:2535c329_6118_4ba1_96fc_58abbadf8d4f_energy
```

- `stat_types: [change]` 画每单/每天的增量，`[sum]` 画累计曲线。
- `period: month` + `days_to_show: 365` 可看全年月度走势。
- 统计 id 可在「设置 → 设备与服务 → 统计」或开发者工具里确认；每台桩一条，按设备 ID 区分。
- 同一天多单会各自成为一个点，X 轴按订单开始时间分布，更接近“明细”而不是日聚合。

想要更细的样式（面积渐变、悬浮明细），把同一个统计 id 交给 `apexcharts-card`：

```yaml
type: custom:apexcharts-card
graph_span: 90d
header:
  show: true
  title: 充电明细
series:
  - entity: linchr:2535c329_6118_4ba1_96fc_58abbadf8d4f_energy
    type: line
    statistics:
      type: change
      period: day
```

现成的整套仪表盘卡片（概览 + 折线 + 实时）在 [`lovelace/linchr_card.yaml`](lovelace/linchr_card.yaml)，含零依赖版与 apexcharts + card-mod 精致版，直接复制到仪表盘「手动」添加即可。

## 写入的回读延迟

抓包里可以看到：写入 `SetParameters` 后立刻读 `GetXxxSwitch`，返回的仍是**旧值**（例如设 `106013=0` 后读回 `"1"`，设 `106012=1` 后读回 `"0"`）。说明云端受理与设备回读之间有延迟。

集成的处理方式：写成功后先在本地保持目标状态 20 秒（乐观显示），20 秒后再主动刷新一次真值。若你的桩回读更慢，把 `const.py` 里的 `WRITE_GRACE_SECONDS` 调大即可。

## 已知限制

- **蓝牙直连未实现**：设备的 `startupmode` 是「4G,蓝牙」，APP 走蓝牙前会请求 `GET /CheckMD5/GetBluetoothMD5?sn=<SN>` 拿到 `cipherText`（形如 `<md5>-<时间戳>`）做鉴权，之后的 BLE 协议尚未抓取，所以断网时还不能用蓝牙本地控制。
- `SOC 目标`、`静音模式`、`配置功率` 三个读接口对该桩返回 `data: null`（`GetVINSetValue` 直接 404），判定为设备不支持，未做实体。
- `chargeStatus`、`gunStatus` 的状态码含义部分来自实测推断（`gunStatus=4` 与插枪时间同步更新，判为「已插枪待机」）。如与实车不符，改 `util.py` 里的 `CHARGE_STATUS_MAP` / `GUN_STATUS_MAP`，原始码保留在实体属性 `gun_status`、`charge_status` 中。
- `soc` 对交流桩通常无 BMS 数据，未充电时恒为 0，故在未充电阶段置为不可用。
- 周期统计电量（`GetPowerInfo`）的统计周期由服务端决定，文档未明确，按测量值呈现，不参与能源面板累加。
- 物联网卡到期时间是从 `info` 中文文案里正则提取的（`到期时间:MM/DD/YYYY HH:MM:SS`），云端改了文案格式就会解析不到，此时两个卡片实体为空，剩余天数为 `None`；接口本身未返回结构化到期字段。
- 累计统计依赖订单接口分页，单年订单超过 2000 条（20 页 × 100）会被截断；正常家用桩远达不到。

## 从 1.2.5 升级

新增「充电开关」一个实体（`switch.<SN>_charge_switch`），开=开始充电、关=停止充电，状态跟随设备回读。1.3.0 里那两个按钮已合并进来，升级后按钮实体会消失，请把自动化/卡片里的 `button.*_start_charge` / `button.*_stop_charge` 换成 `switch.*_charge_switch`。

## 从 1.2.4 升级

刷新拆成快慢两档：实时数据单独高频轮询，开关/预约/周期电量与物联网卡走缓存。默认扫描间隔从 60 秒改成 30 秒，最小 10 秒，可在「配置」里改。升级后建议把间隔调到 10–20 秒，能明显减少「数值半天不动」的感觉。

## 从 1.2.3 升级

实体 ID 改为「序列号_键」的固定形式（见上文「实体 ID 规则」），重载后会自动迁移；请核对卡片与自动化里的旧 entity_id 并替换。设备名后面会加上 SN。

## 从 1.2.2 升级

如果你的统计表里还没有 `linchr:...` 条目（`recorder.get_statistics` 返回 `statistics: {}`），升级到 1.2.3 并重载集成即可：本地缓存缺 `stats_written` 标记时会强制重算一次，日志出现 `充电明细统计已更新：linchr:…` 就说明写进去了。

## 从 1.2.1 升级

实体、unique_id 全部不变。重启后 24 小时内（或首次启动即刻）集成会把已拉取的订单明细写入长期统计，随后即可用上面的 `statistics-graph` 卡片画折线。历史统计只在有订单明细写入时不重复干扰其它统计。

## 从 1.2.0 升级

重启即可。默认统计窗口变为「近 3 年」，与 1.2.0 的实测窗口一致，因此首次升级会按 `years` 缺失判定重算一次（约 10–30 秒），之后每天刷新。想改成全部年份，在集成「配置」里把「历史统计年限」填 0。

## 从 1.1.0 升级

无需任何手工操作：升级后重启 Home Assistant，集成会在后台补登录令牌缓存与历年统计（首次统计需拉取历史订单，视订单量约 10–60 秒完成，期间不影响其它实体）。新增的 4 个实体自动出现在设备页的「诊断」区（到期时间、剩余天数）与主区（累计电量、累计次数）。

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
├── api.py             # HTTP 客户端、token 复用与重登、流量卡、全量订单分页
├── config_flow.py     # 登录 / 重新认证 / 选项
├── coordinator.py     # 轮询、快照合并、订单缓存、历年汇总与持久化
├── entity.py          # 可写实体基类（设备信息、写后乐观状态）
├── sensor.py          # 21 个传感器（含物联网卡与累计统计）
├── binary_sensor.py   # 正在充电
├── switch.py          # 4 个可写开关
├── time.py            # 预约开始/结束时间
├── util.py            # 纯函数（MD5、状态映射、时长/时间解析、订单汇总、统计点）
├── statistics.py      # 订单明细 → HA 长期统计（折线图数据源）
├── const.py
├── manifest.json
├── strings.json
└── translations/{en,zh-Hans}.json
```
