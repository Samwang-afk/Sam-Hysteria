# Samutcheck 中央控制面实施计划

日期：2026-08-25
依据：`docs/superpowers/specs/2026-08-25-central-control-plane-admin-design.md`

## 成功标准

1. 现有 `backend/control.py self-test` 全部继续通过。
2. 旧数据库可无损迁移，旧设备凭据、未使用激活码、额度、到期和流量保持有效。
3. 中央 API、管理员后台、节点 Agent、Auth 探针和三个域名在低配 VPS 上稳定运行。
4. 中央不可达时，节点使用最后有效缓存继续鉴权并显示降级状态。
5. 正式切换前完成本地集成测试、临时 VPS 验证和可恢复备份；任何失败不向旧 Android 返回错误凭据状态。

## 实施纪律

- 每个任务只修改列出的文件；任务完成后运行对应检查并单独提交。
- 不触碰未纳入范围的 untracked 目录和用户文件。
- 不把服务器密码、设备凭据、节点密钥、NFC token 或订阅 URL 写入 Git、日志或命令输出。
- 新服务器部署可以在本地验证后进行；旧生产数据切换必须执行规格中的冻结、最终备份和整体回滚流程。
- 使用现有 Python 标准库与 SQLite；除固定 Tabler/Manrope 资产和官方 Hysteria 探针外不新增运行时依赖。

## Task 1：数据库兼容迁移与账号密码原语

文件：

- 修改 `backend/control.py`

步骤：

1. 扩展幂等 schema migration，增加账号密码字段、账号 session、迁移码、节点和节点事件表；节点同时保存 server、SNI、端口范围、优先级、启用状态、`config_version`、0600 密钥文件引用、探针凭据摘要与保留 device ID。
2. 保留现有表、外键、账号 ID、设备摘要、激活码摘要和 UTC+8 月份迁移结果。
3. 复用现有 scrypt 参数，增加全局最多 2 个并发槽。
4. 实现账号密码设置、验证和管理员重置原语；设置或重置时同事务撤销账号 API session 和未使用迁移码，但不撤销 HY2 设备。
5. 在现有 `self_test()` 增加旧库迁移、重复迁移、并发设置、session 撤销和原数据不变断言。

验证：

```powershell
py -3 -m py_compile backend/control.py
py -3 backend/control.py self-test
```

提交：`feat: add central account schema`

## Task 2：v2 账号、旧设备升级与节点配置 API

文件：

- 修改 `backend/control.py`

步骤：

1. 增加 `POST /api/v2/session/upgrade`：旧 Bearer 定位原设备和账号，返回 opaque 新版 session 与不含 `auth` 的节点配置，不旋转旧凭据；客户端合并本地 HY2 凭据。
2. 增加条件自动认领：仅未设密码、单启用设备、官方平台、设备 ID 匹配时允许设置密码。
3. 增加管理员迁移码认领和 `name#tag + password` 登录；新设备生成独立随机 HY2 凭据。
4. 增加 v2 profile；每次返回不含长期凭据的 connection、`config_version`、账号额度与到期状态。
5. 保持 `/v1/activate`、`/v1/profile`、旧订阅和 Hysteria `/auth` 行为兼容。
6. 对公开密码入口加入 Nginx 之外的应用级 IP/账号限速和统一错误。
7. 用内置 HTTP 测试覆盖旧 credential 升级、自动认领、迁移码、并发认领、登录、设备独立撤销和旧客户端兼容。

验证：

```powershell
py -3 backend/control.py self-test
py -3 -m py_compile backend/control.py
```

提交：`feat: add compatible account sessions`

## Task 3：中央运行模式、节点签名与内部 API

文件：

- 修改 `backend/control.py`

步骤：

1. 增加独立 `central-serve` 模式：只在 loopback 提供明文 HTTP/API/admin，不启动本地 Hysteria Auth、Stats、域名采集、下载文件服务或内建 TLS；现有 `serve` 行为保持不变。
2. 仅当 socket 对端是 loopback 时接受 Nginx 传来的 `Host`、`X-Real-IP` 和 scheme，拒绝未知 Host，并继续由应用校验 Origin/CSRF。
3. 实现节点 HMAC-SHA256 请求验证，覆盖 node、instance、sequence、method、path、timestamp 和正文摘要。
4. 60 秒时间窗内接受请求；完全相同的序号重试幂等返回，冲突正文拒绝。
5. 增加鉴权快照、流量事件、域名桶、当前连接和健康心跳内部路由；鉴权快照只返回随机用户凭据摘要、device ID、状态、到期与配置版本。
6. 节点流量使用 `(node_id, instance_id, sequence)` 去重；事务成功后才确认。
7. 增加 `node-register`、`node-config-set`、`node-disable` CLI：密钥只从 stdin 或 0600 文件读取，配置写入同一事务并递增版本，任一时刻最多一个活动节点。
8. 增加公开脱敏 `GET /api/v2/status/auth`。
9. 自测覆盖中央模式不启动本地循环、伪造代理头、错误签名、过期时间、重放、节点重装、重复流量、节点配置版本、跨账号域名隔离和脱敏状态输出。

验证：

```powershell
py -3 backend/control.py self-test
```

提交：`feat: add signed node control API`

## Task 4：轻量节点 Agent

文件：

- 新增 `server/node_agent.py`
- 新增 `server/install-node-agent.sh`
- 必要时最小修改 `server/install-hysteria.sh`

步骤：

1. 使用 Python 标准库实现可配置的本地 Auth；影子验证监听 `127.0.0.1:18081`，避免占用旧控制服务的 `18080`。
2. 使用受限 SQLite 保存鉴权缓存、累计流量基线、待发事件、instance ID 与 sequence。
3. 每 30 秒同步完整鉴权快照并原子替换；中央失联时使用最后缓存，超过 24 小时拒绝新鉴权。
4. 配置只有 `shadow` 与 `active` 两种模式且默认 `shadow`；shadow 只运行 Auth、缓存同步和健康上报，禁止读取 Stats 流量、在线和域名端点。
5. active 每 60 秒读取不清零的 `/traffic` 和 `/online`，原子计算增量并入队；计数器降低时建立新基线。
6. active 每 5 秒读取 `/dump/streams` 并聚合五分钟域名桶；当前连接只保留短期状态；所有 Stats 与域名事件显式过滤保留的探针 device ID。
7. 每 15 秒检查 Auth、cache 和 Stats 状态并上报；快照使设备失效、过期或超额时调用本机 Stats `/kick` 清理对应在线会话。
8. 安装脚本创建低权限用户、`0600` 密钥/数据库和 systemd sandbox；提供一条显式 `switch-auth` 与对应 `rollback-auth` 命令：验证 Hysteria Auth URL 后才原子切为 active，回滚时先切回 shadow 再恢复旧 Auth，默认不切换生产 Auth。
9. `self-test` 使用本地假 Stats 与假中央服务验证 shadow 不访问 Stats、active 基线、探针过滤、缓存鉴权、离线、kick、重试、去重、重启恢复和切换回滚。

验证：

```powershell
py -3 -m py_compile server/node_agent.py
py -3 server/node_agent.py self-test
```

提交：`feat: add local node agent`

## Task 5：Tabler 管理后台与管理员 step-up

文件：

- 修改 `backend/control.py`
- 新增 `backend/static/admin/tabler.min.css`
- 新增 `backend/static/admin/manrope-latin.woff2`
- 新增或更新第三方许可证说明

步骤：

1. 固定并校验 Tabler 与 Manrope 版本；只引入后台实际使用的静态资产。
2. 保留现有 SSR、表单 action、CSRF、Origin、HTML 转义和当前连接 DOM 契约。
3. 首页直接显示状态摘要和账号表；账号行进入详情，不增加独立账号列表页。
4. 账号详情增加迁移状态、迁移码和账号密码重置；保留额度、到期、设备和审计能力。
5. 管理主密码后增加二级密码 step-up；两个密码独立 scrypt、限速和重置。
6. 增加单张 NFC pending 流程、一次性消费、全新正式 session、日志关闭和 Bonjour 跳转；不制作多卡 UI。
7. 资源全部同源，手机表格可滚动，键盘焦点和 label 完整。
8. 自测检查 Cookie、CSP、CSRF、step-up、NFC 无 pending、token 不进入页面与日志配置。

验证：

```powershell
py -3 backend/control.py self-test
```

随后用本地 HTTPS/反向代理预览和 Playwright 检查桌面、窄屏、登录、账号表、账号详情与 5 秒刷新。

提交：`feat: redesign central admin dashboard`

## Task 6：状态页与下载域名

文件：

- 在独立嵌套仓库中修改 `sites/sams-system-status/src/App.tsx`
- 修改 `sites/sams-system-status/tests/status-data.test.ts`
- 必要时最小修改 `sites/sams-system-status/src/status-data.ts`
- 修改 `sites/sams-system-status/monitor/collector.py`
- 修改 `sites/sams-system-status/monitor/config.example.json`
- 修改 `sites/sams-system-status/tests/test_monitor.py`
- 修改 `backend/control.py` 下载页域名链接与隐私说明

步骤：

1. 保留 `sites/sams-system-status` 为现有独立 Git 仓库，不删除其 `.git`、不在根仓库创建隐式 gitlink；在该仓库单独提交，并在集成报告记录提交哈希。
2. 保持它的可复现输入完整：锁定的 package/配置、`src/`、`public/`、`worker/`、构建脚本和三项现有测试；不纳入 `node_modules`、`dist`、`output`、截图或缓存。
3. 现有 collector 每轮只读取一次中央脱敏节点状态并写入完整七组件 `status.json`；缺失或非法响应不写样本，180 秒后自然变为未知。Nginx 同源提供这份完整文档，状态页每 30 秒读取，展示节点状态和 UTC+8 检查时间；独立 Auth canary 完成前保持未知。
4. 保留当前状态页设计，不重新设计其他区域。
5. 下载页 HTML 和元数据以 `backend/control.py` 为唯一来源；Nginx 仅将 `/files/` 映射到 `/srv/sam-download` 中当前版与上一版二进制，原生提供 HEAD/Range。
6. 明确披露域名采样边界、24 小时保留以及不保存 TLS 明文。
7. 构建并运行现有状态站点测试。

验证：

```powershell
cd sites/sams-system-status
npm test
npm run build
```

提交：`feat: connect public status and downloads`

## Task 7：中央服务器部署包

文件：

- 新增 `backend/install-central.sh`
- 新增 `backend/deploy/nginx.conf`
- 新增 `backend/probe.py`
- 新增 `backend/deploy/sam-probe.service`
- 新增 `backend/deploy/sam-probe.timer`
- 新增 `backend/backup-control.sh`
- 更新部署文档或脚本内帮助

步骤：

1. 安装 Nginx、Certbot、Python 和 512 MiB swap；不安装 Docker/Node。
2. 为三个域名配置 TLS、HTTPS 跳转、静态状态/下载和 loopback control upstream；下载域名只把 `POST /v1/activate` 与 `GET/HEAD /v1/sub/*` 精确代理到 API Host，并以激活后可读取订阅的集成测试验证。
3. `/v1/sub/` 与 `/nfc/` 显式关闭 access log，error log 不包含完整 URI。
4. `probe.py` 由 timer 按次调用固定版本、固定 SHA-256 的官方 Hysteria 客户端和 0600 配置中的专用探针凭据，完成真实 HY2/Auth 握手并只上报脱敏结果；对应摘要和保留 device ID 随节点快照下发，Agent 单独接受且永不写入用户流量、在线或域名统计；离线自测使用假二进制并断言零计费。
5. 配置 sam-control、probe 和备份 systemd units/timers，先以测试数据库和禁用生产节点模式启动。
6. SQLite backup API 每晚备份并本机保留 7 份；异地加密副本在恢复公钥可用后启用。
7. 安装脚本重复运行保持数据库、密钥和管理员凭据，不覆盖现有状态。
8. 提供 `--check` 或等价只读检查：证书、磁盘、内存、端口、探针校验值、配置、数据库完整性与服务状态。

验证：

```bash
shellcheck backend/install-central.sh backend/backup-control.sh
python3 /usr/local/lib/sam-control/control.py self-test
python3 /usr/local/lib/sam-control/probe.py self-test
nginx -t
```

提交：`feat: add central deployment package`

## Task 8：官方客户端兼容升级

文件：

- 修改 `android-client/app/src/main/java/win/niin/sam/hysteria/ClientData.kt`
- 修改 `android-client/app/src/main/java/win/niin/sam/hysteria/HomeScreen.kt`
- 修改 `android-client/app/src/main/java/win/niin/sam/hysteria/TunnelService.kt`
- 新增 `android-client/app/src/androidTest/java/win/niin/sam/hysteria/SessionMigrationTest.kt`
- 修改 `windows-client/src-tauri/src/lib.rs`
- 修改 `windows-client/src/main.ts`
- 必要时最小修改 `windows-client/src/styles.css`

步骤：

1. 保持包 ID、签名、数据目录与旧 session 解析兼容。
2. 启动检测旧 session 后调用 v2 upgrade；失败保留旧凭据，不清空 session。
3. 增加 `name#tag + password` 登录、首次认领和完整 profile 更新。
4. 客户端把 profile 节点配置与本地 HY2 凭据合并；本地凭据丢失时先生成新的 `device_id` 再使用迁移码。
5. connection `config_version` 更新时原子保存新节点配置；保存失败继续使用旧配置。
6. 保持激活码入口作为未激活/兼容路径。
7. 添加旧 session fixture、401/timeout、原子保存和设备独立 credential 测试。

验证：

```powershell
cd android-client
.\gradlew.bat testDebugUnitTest
.\gradlew.bat connectedDebugAndroidTest

cd ..\windows-client\src-tauri
cargo test
```

提交：`feat: migrate official clients to accounts`

## Task 9：本地与临时环境集成验收

文件：

- 新增 `docs/superpowers/reports/2026-08-25-central-control-plane-integration.md`

步骤：

1. 启动临时中央服务、两个假节点/Agent 和假 Stats API。
2. 验证旧激活、旧 profile、v2 upgrade、账号登录、节点切换、重复事件和中央离线。
3. 用数据库副本执行迁移并比较行数、外键、额度、到期与随机摘要。
4. Playwright 检查三个域名对应页面的桌面与手机布局。
5. 搜索日志，确认凭据、订阅路径和 NFC token 未出现。
6. 记录可重复的验收结果和已知限制。

提交：`test: verify central control integration`

## Task 10：生产部署与割接

步骤：

1. 在新中央 VPS 部署测试数据库、三域名 TLS、静态页面和禁用生产写入的 control 服务。
2. 在生产节点安装 Agent 影子模式，只测试健康与鉴权，不读取/清除计费流量。
3. 验证备份、回滚命令、SSH 和旧服务精确单元名。
4. 进入维护窗口：停止旧控制写入，创建最终 SQLite backup并复制 `master.key`。
5. 导入中央数据库，核对并本地验证旧 credential；失败立即恢复旧服务。
6. 同步首份鉴权缓存，切换本地 Auth 和旧 `/v1` 兼容代理。
7. 旧统计循环停止后记录新 Agent 流量基线，再启用计费/域名上报。
8. 验证旧 Android、Windows、第三方订阅、状态页、后台和下载。
9. 观察稳定后发布账号模式客户端；旧 API 与旧备份继续保留。

生产验收必须形成最终报告：服务状态、端口、证书、数据库校验、旧凭据测试、Auth 探针、页面截图、日志泄漏扫描、备份路径和回滚入口。
