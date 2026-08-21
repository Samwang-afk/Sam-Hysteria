# Windows 桌面客户端设计

## 发布目标

交付一个 Windows 10/11 x64 桌面客户端，包含主窗口、系统托盘、账号激活、真实 Hysteria 2 TUN、Rule/Global 两种模式、状态动画、实时流量和月配额。首版不包含桌面宠物、节点切换、应用分流、日志页、自动更新、多账号或 Windows 服务。

首发版本为 `0.1.0`，产物为 NSIS 安装包、SHA-256、第三方许可说明和 GitHub 自动生成的对应源码。没有代码签名证书时明确说明 Windows SmartScreen 可能提示未知发布者。

## 技术方案

新建独立的 `windows-client/`，使用 Tauri 2、Rust、Vanilla TypeScript/CSS，并将固定版本 sing-box 1.13.19 作为 x86_64 Windows sidecar 随安装包发布。现有未跟踪的 `desktop-pet/` 不并入主客户端，也不作为运行依赖。

首版整个应用通过 Windows manifest 请求 `requireAdministrator`。用户每次启动客户端看到一次 UAC；之后主窗口隐藏到托盘时不重复请求。这样无需新增 Windows 服务、IPC 守护进程或第三方服务包装器。

组件边界：

- TypeScript/CSS：只负责界面、动画和向 Rust 命令发送用户操作，不直接读取文件、启动进程或保存凭据。
- Rust 控制层：负责激活与资料刷新、DPAPI、安全文件、配置生成、sing-box 生命周期、托盘和窗口状态。
- sing-box sidecar：负责 TUN、DNS、规则路由、Hysteria 2 和本地 Clash API。
- 随包规则集：固定版本的 `geosite-cn.srs` 与 `geoip-cn.srs`，带来源、版本和 SHA-256，不在启动时访问 GitHub。

## 账号和本地数据

Windows 继续调用现有 `POST /v1/activate`，使用随机安装 ID 和 `platform: "windows"`。其他新账号默认每月 200 GB，线上核对后的 `sammod #6738` 保持 2 TB。资料使用现有 `GET /v1/profile` 刷新。

设备凭据以 Windows DPAPI CurrentUser 加密后写入应用数据目录；账号显示名、配额周期、模式和首次 PRO TIP 状态可以明文保存。应用、前端控制台和崩溃信息均不得记录激活码或设备凭据。

连接时由 Rust 生成只允许当前用户和 Administrators 访问的临时 sing-box 配置。断开和正常退出后删除；运行时不可避免的明文凭据只存在受限文件和进程内存中。凭据无法解密时清除失效会话并返回激活页，不绕过 DPAPI。

## VPN Core 与生命周期

Rust 启动前先执行 `sing-box check -c <config>`；校验成功才运行 sidecar。sing-box 子进程加入带 `KILL_ON_JOB_CLOSE` 的 Windows Job Object，确保应用退出或崩溃时结束 Core。连接失败或主动断开时等待 Core 退出并删除临时配置。

TUN 使用：

- `auto_route: true`
- `strict_route: true`
- `stack: system`
- 私有与局域网地址直连
- Hysteria 2 地址 `168.93.198.4`
- 端口跳跃 `17729:17749`
- TLS SNI `hy2.localhost.gs.cn`
- 后端下发的独立设备凭据

服务器使用 IP 拨号和独立 SNI，因此启动 Core 不依赖系统 DNS 解析节点域名。`strict_route` 用于减少 Windows 多网卡 DNS 泄漏；若 VirtualBox 等软件受影响，首版显示可理解的兼容提示，但不静默关闭严格路由。

sing-box Clash API 只监听随机选择的 `127.0.0.1` 端口，并使用每次运行生成的随机 secret。Rust 使用它读取实时上下行和切换 `clash_mode`；不提供外部 UI、不监听局域网，也不把 secret 交给 WebView。

## Rule 与 Global

两种模式共享同一 TUN，不通过重启 Core 切换。Rust 调用本地 Clash API 更新模式，成功后持久化；失败时保持原模式并恢复 UI。

Rule：

1. DNS、协议嗅探和必要的内部规则优先。
2. 私有地址、局域网、中国域名和中国 IP 走 `direct`。
3. 其他流量走 `hysteria2`。
4. 中国域名使用直连的阿里公共 DNS over TLS（`223.5.5.5:853`，SNI `dns.alidns.com`），其他域名使用经 Hysteria 2 的 Cloudflare 加密 DNS。

Global：

1. 私有地址和局域网保持 `direct`，避免打印机、路由器和 NAS 失联。
2. 其他 TCP、UDP 和 DNS 全部走 `hysteria2`；DNS 使用 Cloudflare 加密 DNS，不回落到本机运营商 DNS。

规则集损坏或校验不匹配时禁止启动 Rule 模式，不降级成来源不明的路由；Global 仍可使用。模式标签明确显示 `Rule` 或 `Global`，不使用含糊的“自动”。

## 主窗口与托盘

主窗口默认 `920 × 720`，允许缩放，最小 `820 × 640`。视觉沿用 Android 客户端的米白背景、深绿色强调、头像、PRO TIP、连接卡、流量卡、圆角、字体层级和颜文字，但重新排成适合桌面的双栏布局。

- 顶部：头像、`Sam's Hysteria2 Windows client` 和真实连接状态。
- PRO TIP：首次固定显示支持作者文案；之后每次冷启动从现有本地列表选一条，本次运行不轮播。
- 左侧连接卡：连接阶段、台湾节点、Hysteria 2、连接/断开、延迟占位和实时上下行。
- 右侧流量卡：本月用量、200 GB 或账号真实配额、进度和账号显示名。
- 底部：清晰的 `Rule / Global` 分段切换。

首版不显示无法兑现的节点、日志、应用分流或订阅管理入口。没有可靠延迟时显示 `—`，不伪造数字。

状态至少包含未连接、连接中、认证中、建立 TUN、应用规则、已连接、重连中和失败。颜色、数字和颜文字使用 180–320 ms 动画；连接中阶段允许轻量循环动画。检测 `prefers-reduced-motion` 后关闭非必要动画。

关闭主窗口只隐藏到系统托盘。托盘提供显示/隐藏、连接/断开、Rule、Global 和退出；菜单状态与主窗口共享同一 Rust 状态源。`退出` 必须先停止 Core、清理配置，再结束应用。

## 错误与恢复

- UAC 被拒绝：程序无法启动并由 Windows 结束，不尝试退化成不完整的系统代理模式。
- 激活失败：统一文案，不泄露激活码状态。
- 配额用尽：显示月用量和下次 UTC 重置时间，保持未连接。
- 网络断开：有限指数退避重连；用户主动断开后不重连。
- 模式切换失败：保持原模式和现有隧道，不写入错误偏好。
- Core 异常退出：终止重连循环上限后显示失败，不无限占用 CPU。
- 规则损坏：禁用 Rule，保留 Global，并提示重新安装或更新客户端。
- 应用启动时如发现上次异常退出的临时配置则安全删除；不枚举或终止无关 sing-box 进程。

## 测试与 Release

最小可执行检查：

1. Rust 单元测试覆盖配置生成、Rule/Global 路由差异、DPAPI 往返、状态转换、退避上限和路径权限。
2. TypeScript 测试覆盖连接按钮、模式切换、托盘同步所依赖的状态映射和减少动画。
3. 每个生成配置都运行 `sing-box check`。
4. 本机端到端验证新激活、幂等重试、Rule、Global、Google 代理、中国站点直连、局域网访问、DNS、实时流量、配额刷新、断开清理和应用重启。
5. 安装包在 Windows 10/11 x64 上验证安装、UAC、托盘、覆盖升级和卸载；卸载不删除用户明确需要保留的账号资料，除非卸载器获得确认。
6. 构建后验证 sidecar 和规则集 SHA-256、NSIS 安装包 SHA-256、许可证文件与版本号一致。

只有测试全部通过才创建正式 GitHub Release；若缺少干净系统验证，则先标记 prerelease。Release 包含安装包、SHA-256、安装和 SmartScreen 提示、Rule/Global 说明、已知限制与源码链接。

当前仓库没有 Git remote。上传前必须由用户确认目标 GitHub 仓库；不擅自新建公开仓库或覆盖现有 Release。

## 依据

- sing-box Windows TUN 与 `strict_route`：https://sing-box.sagernet.org/configuration/inbound/tun/
- sing-box Rule Set 迁移示例：https://sing-box.sagernet.org/migration/
- sing-box Clash API：https://sing-box.sagernet.org/configuration/experimental/clash-api/
- Tauri sidecar：https://v2.tauri.app/develop/sidecar/
- Tauri Windows NSIS/WiX 打包：https://v2.tauri.app/distribute/windows-installer/
