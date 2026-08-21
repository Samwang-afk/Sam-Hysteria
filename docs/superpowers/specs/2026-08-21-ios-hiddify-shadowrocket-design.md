# iOS Hiddify 与 Shadowrocket 接入设计

## 目标与范围

iOS 首版不开发自有客户端，也不安装 Hiddify Manager。普通用户安装 Hiddify 或 Shadowrocket，通过现有控制后台激活并导入个人订阅；账号、设备凭据、月流量、配额、撤销和 Hysteria 2 鉴权继续由现有 Python/SQLite 后台负责。

每台 iPhone 或 iPad 激活一次，同时获得 Hiddify 与 Shadowrocket 两种导入方式。两者使用同一设备凭据和同一月配额，用户应二选一，不因更换客户端重复领取额度。

本设计只修改 `backend/control.py`，不增加 Hiddify 面板、Web 框架、模板引擎、新数据库表或第三方前端依赖。

## 配额规则

- 新激活码和新账号默认每个 UTC 自然月 `200 × 1024³` 字节。
- 线上核对后的现有账号 `sammod #6738` 保持 `2 × 1024⁴` 字节。
- 部署迁移在一个 SQLite 事务内完成：除 `sammod #6738` 外的现有账号调整为 200 GB，所有尚未使用的激活码调整为 200 GB。
- 已用流量继续从 `usage_monthly` 读取；达到配额后沿用现有统计任务踢下在线连接，并拒绝后续鉴权。
- 系统限制的是每个激活账号，而不是现实身份。运营时执行一人一码；用户分享订阅时，多台设备共同消耗该账号额度。

## 激活页面

公开服务新增 `GET/HEAD /ios/`，沿用下载页的文档式视觉：米白或系统深色背景、深绿色强调色、系统字体、清晰分隔线，不增加营销卡片或动画。

页面包含：

1. Hiddify 与 Shadowrocket 的官方商店链接和最低系统要求提示。
2. 账号名与一次性激活码表单。
3. 浏览器使用 `crypto.getRandomValues` 生成符合现有 `TOKEN_RE` 的随机设备 ID，并在提交前写入 `localStorage`。
4. 调用现有 `POST /v1/activate`，固定发送 `platform: "ios"`。
5. 激活成功后显示账号身份、月已用和月配额，以及 Hiddify 和 Shadowrocket 的导入操作。

浏览器只持久化设备 ID，不保存账号名、激活码、设备凭据或订阅地址。网络丢失响应时，用户用相同账号名和激活码重试；现有激活幂等逻辑会返回相同账号和凭据。清除 Safari 网站数据后视为新安装，需要新的激活码。

后台平台白名单增加 `ios`。错误继续使用统一的“激活失败”文案，不区分不存在、过期、已消费或字段不匹配。

## 订阅接口

公开服务新增：

```text
GET /v1/sub/<device-credential>
HEAD /v1/sub/<device-credential>
```

路径中的设备凭据是不可猜测的现有 bearer。服务端对其做现有哈希查询，只允许启用的设备和账号访问；无效或撤销凭据统一返回 401。订阅地址属于密码，不写入公开 HTML、服务日志、错误信息或浏览器地址栏。

共同响应头：

```text
Content-Type: text/plain; charset=utf-8
Cache-Control: no-store
X-Content-Type-Options: nosniff
Profile-Title: Sam's Hysteria2
Profile-Update-Interval: 6
Subscription-Userinfo: upload=<monthly-rx>; download=<monthly-tx>; total=<quota>; expire=<period-end-unix>
```

Hysteria 的服务端 `tx` 对应客户端下载，`rx` 对应客户端上传。`GET` 返回正文，`HEAD` 只返回相同状态和响应头。月配额用数据库真实值，不在订阅函数中硬编码。

规范节点固定使用服务器实际监听的 UDP 17744，以避免第三方客户端对多端口 URI 的兼容差异：

```text
hysteria2://<percent-encoded-credential>@168.93.198.4:17744/?sni=hy2.localhost.gs.cn#Sam-Hysteria2
```

证书必须正常验证，不添加 `insecure=1`。认证信息、节点名和查询参数均使用标准 URL 编码。

### Hiddify

默认订阅响应正文是一行未编码的 `hysteria2://` URI。激活页提供：

- `导入 Hiddify`：打开 `hiddify://import/https://hy2.localhost.gs.cn:17748/v1/sub/<credential>#Sam-Hysteria2`。
- `复制 Hiddify 订阅`：复制对应 HTTPS 订阅地址，作为一键导入失败时的可靠兜底。

Hiddify 用户也可在首页选择 `+`、`Add from clipboard` 后连接。

### Shadowrocket

Shadowrocket 使用显式格式参数：

```text
https://hy2.localhost.gs.cn:17748/v1/sub/<credential>?format=base64
```

响应正文是上述单行节点 URI 的标准 Base64 编码。首版不依赖 Shadowrocket 未公开的深链协议，只提供 `复制 Shadowrocket 订阅`。用户在 Shadowrocket 中选择右上角 `+`、类型 `Subscribe`、粘贴 URL、完成后开启连接。

不支持的 `format` 参数返回 400；默认无参数保持 Hiddify 的纯文本格式。

## 下载页调整

现有 `/download/` 不再把 iOS 标为“开发中”，新增普通文本入口 `iPhone / iPad 使用 Hiddify 或 Shadowrocket`，链接到 `/ios/`。Android 下载、源码、SHA-256、Range 下载和隐私说明保持不变。

## 安全与错误处理

- 激活页仅由同源 HTTPS 提供，不加载远程脚本、字体、统计或广告。
- 页面脚本不输出响应对象、激活码、凭据或订阅 URL 到控制台。
- 剪贴板失败时显示可选择的订阅文本，但不自动写入页面 URL或持久存储。
- 订阅接口和激活页面均设置 `Cache-Control: no-store`。
- 撤销设备后，订阅刷新被拒绝，Hysteria 鉴权也被拒绝；需要立即断开时继续调用 Hysteria stats API 的 `/kick`。
- 配额用尽仍允许订阅端显示真实用量，但 Hysteria 鉴权拒绝或踢下连接。

## 验收与部署

现有 `control.py self-test` 增加：

1. `platform=ios` 激活、完全相同请求幂等，以及不同设备重放失败。
2. 节点 URI 对凭据、SNI 和名称正确编码，固定为 UDP 17744，且不含 `insecure`。
3. Hiddify GET/HEAD 的正文、响应头、无正文 HEAD、撤销拒绝和无效格式。
4. Shadowrocket Base64 解码后与规范 URI 完全一致。
5. `/ios/` GET/HEAD、表单、两个客户端入口，以及未激活 HTML 中不含测试凭据。
6. 默认 200 GB、现有 `sammod #6738` 2 TB 和未使用激活码迁移。

部署前备份数据库和 `control.py`，运行自测后再重启公开控制服务。线上验证一次新的 iOS 激活、Hiddify 导入、Shadowrocket Subscribe 导入、月流量头、撤销和 Hysteria 鉴权。失败时恢复备份，不保留半完成迁移。

## 依据

- Hiddify 支持 Hysteria、远程订阅、自动更新和流量信息：https://github.com/hiddify/hiddify-app
- Hiddify 导入与订阅响应头：https://hiddify.com/app/URL-Scheme/
- Shadowrocket App Store：https://apps.apple.com/us/app/shadowrocket/id932747118
- Hysteria 2 URI 规范：https://v2.hysteria.network/docs/developers/URI-Scheme/
