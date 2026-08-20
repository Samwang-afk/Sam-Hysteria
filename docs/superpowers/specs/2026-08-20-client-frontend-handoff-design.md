# 双平台客户端前端与后端交接设计

## 实现顺序

1. 先做一份可交互的 Android 首页前端原型，作为 Android 的视觉基准和 Android/Windows 共用的字段基准。
2. 原型确认后，Android 用 Kotlin/Jetpack Compose 落地，Windows 按同一数据契约同步开发，但不强求照搬手机排版。
3. 本阶段不改 `backend/control.py`，只在本文固化后端需要补齐的契约。

> 本阶段交付的是可本地预览的前端原型，不是 APK。这样可以先低成本锁定界面，再让两个原生客户端并行落地。

## 首页视觉基准

唯一视觉基准是已选定的 Material You 图稿。除下述两项外，保持现有标题、头像、时间、日期、Quote、连接卡、流量卡、设置列表、颜色、圆角和信息层级。

- 流量卡底部左侧的“切换节点”改为不可点击的 `Signed in as sam #9178`。
- 保留右侧“查看订阅”；整行删除“扫码导入 / 节点 / 日志”，下方设置列表自然上移。

固定文案：

- 标题：`Sam's Hysteria2 Android client`，保持单行。
- 副标题：`连接已加密`。
- Quote：暂用 `"Stay curious. Stay connected."`；用户后续提供文案后，从客户端本地列表随机选取。
- 身份示例：`Signed in as sam #9178`。
- 已连接卡保留紧凑的矩形“断开”按钮和已选定的文字颜文字，不增加大圆形电源按钮。

## 首页交互

- 默认状态是“已连接”。点击“断开”切换到未连接状态，同一位置可再次连接。
- “查看订阅”本阶段仅保留现有入口外观，不自行新增弹层或页面。
- `Signed in as ...` 只用于身份核验，不是切换账号入口。
- 设置列表本阶段保持视觉态，不额外建立节点、扫码或日志页面。

## 双平台数据归属

| 首页数据 | 来源 | 说明 |
| --- | --- | --- |
| 时间、日期 | 本机 | 跟随系统时区 |
| Quote | 客户端本地 | 用户后续提供列表，客户端随机选取 |
| 已连接、延迟、实时上下行 | 客户端隧道 | 两端各自采集，不上传后端 |
| 节点名、协议信息 | 激活配置 | 激活成功后本地持久化 |
| 账号名和四位标签 | 后端 | 两端都直接显示后端返回的 `display_name` |
| 本月已用、限额、周期 | 后端 | 原型先用固定 mock |

## 后端交接契约

现有 `/v1/activate` 是“先建账号、再绑定激活码”，与已确认的“先拿到一次性激活码，再填账号名”不一致。后端实现时需保持原子消费，但将账号创建移到激活事务内。

前端流程上先收集激活码，再收集账号名；只在第二步提交一次原子激活请求，不新增“验证激活码”接口。

最小数据与 CLI 变更：

- `accounts.name` 不再唯一；新增全局唯一的四位 `tag`，身份以 `name + tag` 核验。
- `activation_codes.account_id` 改为可空，发码时不预建账号；激活成功时再写入账号。
- CLI 改为 `code-create --quota-gb 100`，不再要求账号名；配额跟随激活码写入新账号。
- 既有 `account-add` 仅保留给旧凭据迁移，不参与新客户端激活流程。

`POST /v1/activate`

```json
{
  "code": "one-time-code",
  "account_name": "sam",
  "device_id": "random-install-id",
  "platform": "android"
}
```

成功响应：

```json
{
  "account": {
    "name": "sam",
    "tag": "9178",
    "display_name": "sam #9178"
  },
  "subscription": {
    "used_bytes": 73443940762,
    "quota_bytes": 107374182400,
    "period_start": "2026-08-01T00:00:00Z",
    "period_end": "2026-09-01T00:00:00Z"
  },
  "connection": {
    "server": "example.com:10000-10010",
    "auth": "device-credential",
    "tls": { "sni": "example.com" },
    "config_version": 1
  }
}
```

后端要求：

- `account_name` 使用现有 ASCII 账号规则，最长 32 个字符。
- `tag` 是后端分配的四位字符串，必须保留前导零，并在启用账号中唯一。
- 激活码校验、账号创建、标签分配、设备绑定和激活码消费必须在同一个 SQLite 事务中完成。
- 同一激活码在网络丢响应后，使用完全相同的 `account_name + device_id + platform` 重试必须返回同一账号、标签和设备凭据；任一字段不同则拒绝。
- 失败继续返回统一的 `401 {"error":"activation failed"}`，不暴露激活码或账号状态。
- 设备凭据必须分别保存在 Android Keystore 和 Windows DPAPI 保护的本地存储中，不写入明文配置文件或日志。

现有 `usage_hourly` 只保留 7 天，不能直接生成“本月流量”。后端需增加最小月汇总：

- `accounts` 保存 `quota_bytes`，来源为发码时的 `--quota-gb`。
- 新增 `usage_monthly(account_id, period_start, tx, rx)`，每次读取 Hysteria 增量流量时，与 7 日小时审计在同一事务中累加。
- 周期固定为 UTC 自然月；`used_bytes = tx + rx`，不从 7 日表反推。
- 月表只保留当月和上月，不建账单、支付或历史报表。

订阅刷新使用一个最小接口：

`GET /v1/profile`

- 头：`Authorization: Bearer <device-credential>`
- 成功响应只返回上述 `account` 和 `subscription`。
- 无效、撤销或禁用的凭据统一返回 `401`。

## 验收标准

1. Pixel 10 视口中的首页与已选图稿在排版、间距、色彩和圆角上保持一致。
2. 首页仅出现 `Signed in as sam #9178` 和“查看订阅”，不出现“切换节点”、“扫码导入”、“节点”或“日志”快捷入口。
3. 连接按钮可往返切换状态；“查看订阅”不在本阶段扩展新页面或弹层。
4. 前端的 mock 字段名与本文 API 完全一致，Android 和 Windows 不需要各自重新命名。
5. 本地运行时检查、构建、主交互和截图对比全部通过，无 P0/P1/P2 视觉问题。
