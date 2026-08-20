# Android 接后端与个人侧载发布设计

## 发布范围

首版只面向作者本人设备的签名侧载，不上架应用商店，不建设自动更新、支付、管理网页或多节点系统。目标设备为 `arm64-v8a`、Android 7.0 及以上。

## 技术方案

Android 保留现有 Kotlin、Jetpack Compose 首页，使用固定版本 sing-box `v1.13.19` 构建 `libbox.aar`。客户端通过 Android `VpnService` 创建系统 TUN，由 libbox 运行 Hysteria 2 出站。该方案直接支持 Hysteria 2 `server_ports` 和端口跳跃，不再引入独立 Hysteria 进程或 tun2socks。

数据流：

`激活页 -> HTTPS 控制后端 -> Keystore 加密本地资料 -> VpnService/libbox -> 台湾 Hysteria 2`

libbox 使用 GPL-3.0-or-later；本阶段不公开分发 APK。若以后向他人分发，发布前补齐 GPL 对应源码、构建材料和许可证通知。

## 后端迁移

在部署前备份 SQLite 数据库和当前服务文件，再原地迁移：

- `accounts` 允许重名，增加启用账号中唯一的四位 `tag` 和 `quota_bytes`。
- `activation_codes.account_id` 允许为空，`code-create --quota-gb 2048` 不再预建账号；默认每个账号每个 UTC 自然月 2 TB。
- 新增 `usage_monthly`，按 UTC 自然月累计账号上下行并只保留当月和上月。
- `POST /v1/activate` 原子完成激活码校验、账号和标签创建、设备绑定及激活码消费；相同请求可幂等重试。
- `GET /v1/profile` 使用设备凭据返回账号与本月订阅数据。
- 保留现有设备凭据和 Hysteria HTTP 鉴权行为，确保旧 Shadowrocket 配置不受影响。

后端继续仅使用 Python 标准库与 SQLite，不增加框架、容器或管理服务。

## Android 客户端

首次启动显示最小激活页，收集激活码和账号名后只提交一次请求。激活成功后保存账号资料与连接配置；设备凭据使用 Android Keystore 中不可导出的 AES 密钥以 AES-GCM 加密，再将密文写入应用私有 SharedPreferences。请求、日志和崩溃信息不得输出激活码或设备凭据。

连接时先请求系统 VPN 授权，再启动前台 `VpnService`。libbox 配置固定包含：

- Hysteria 2 服务域名、`17729:17749` 端口范围和 TLS SNI。
- 后端下发的设备凭据。
- TUN 入站、系统 DNS 和默认经隧道出站。
- 私有地址与本地网络直连；首版不下载远程规则集，不实现应用级分流。

首页改为真实状态：账号、标签、月流量和配额来自后端；连接状态与实时上下行来自本地隧道。首版不承诺主动延迟探测，未取得可靠数值时显示 `—`。设置项如尚未实现，显示真实的“全局 / 全部应用”，不保留虚假的“规则 / 12 个应用”。

视觉同时落实已确认的调整：删除时间、放宽字距、颜文字随连接状态变化，并在 Pixel 10 首屏完整展示内容。首次安装后的第一次 `PRO TIP` 固定为：

`CN2 GIA 线路价格不菲，好用记得去 GitHub/Samwang-afk 支持下作者！`

客户端记录首次展示状态；之后每次冷启动从本地列表随机一次，本次运行不轮播。清除应用数据或重新安装后重新视为首次展示。

## 错误与恢复

- 激活错误使用统一文案，不区分不存在、过期或已消费。
- 网络失败保留已加密的有效配置，允许稍后重试，不重复消费激活码。
- VPN 启动失败立即关闭 TUN、停止前台服务并恢复未连接状态。
- 凭据无法解密时清除失效本地会话并返回激活页，不绕过 Keystore。
- 后端迁移或线上验证失败时恢复备份文件和数据库，不带病切换服务。

## 发布与验收

1. 后端自检覆盖迁移、错误输入、并发单次消费、幂等重试、撤销、月流量累计和清理。
2. VPS 在线验证 TLS、新激活、重复请求、错误请求、`/v1/profile`、Hysteria 鉴权及旧凭据。
3. Android 通过单元测试、Lint、Release 构建、APK 签名验证和 SHA-256 校验。
4. Android 真机完成首次激活、VPN 权限、台湾出口 IP、DNS、断开重连和锁屏恢复测试。
5. 只有上述检查全部通过才标记可 release；未完成真机隧道测试时只能称为候选包。

发布产物为一个 `arm64-v8a` 签名 APK、SHA-256 和简短安装说明。签名密钥存放在 Git 忽略的本地目录，最终交付时明确提示备份。

## 依据

- sing-box Android 客户端使用 `VpnService` 提供非特权 TUN：https://github.com/SagerNet/sing-box/blob/testing/docs/clients/android/features.md
- sing-box Hysteria 2 支持 `server_ports` 与 `hop_interval`：https://sing-box.sagernet.org/configuration/outbound/hysteria2/
- Android VPN 服务需声明 `BIND_VPN_SERVICE` 并及时转为前台服务：https://developer.android.com/reference/android/net/VpnService
- Android Keystore 的密钥材料不可导出并可限制用途：https://developer.android.com/privacy-and-security/keystore
