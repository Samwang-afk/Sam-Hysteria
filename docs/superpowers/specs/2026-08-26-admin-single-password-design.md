# 管理员单密码登录设计

日期：2026-08-26
状态：用户已完成书面复核并批准

## 目标

`admin.samutcheck.pro` 的固定管理员账号 `samwangafk` 改为只验证主密码。登录成功后直接进入后台，不再提供二级密码或 NFC 验证。现有主密码不可读取，只能重置；新密码只在用户自己的 Remote/SSH 终端显示一次。

本次不新增认证开关、多管理员、密码找回、TOTP、第三方身份服务或新的依赖。

## 选定方案

采用永久移除方案：删除二次验证的运行时入口、会话晋升路径、重置命令和安装初始化逻辑，而不是只绕过页面或保留可重新开启的配置开关。

主密码验证成功后复用现有 `AdminState.create_session()` 创建正式会话。保留现有精确 Origin 校验、CSRF、防暴力破解限速、scrypt 并发限制、8 小时固定会话期限、32 个会话上限和 `admin_version` 逐请求校验。

## 登录与会话流程

1. 浏览器向 `POST /admin/login` 提交固定用户名和主密码。
2. 服务继续执行 Origin、来源 IP、全局限速和 scrypt 验证。
3. 验证成功后直接创建正式会话并 `303` 跳转到 `/admin/`。
4. 正式 Cookie 使用 `Secure; HttpOnly; SameSite=Strict; Path=/admin`。登录和注销同时清除历史 `Path=/` 的 `sam_admin` Cookie，以及 `sam_admin_step`、`sam_admin_nfc` Cookie。
5. 登录页只说明主密码登录，不再显示二次验证或 NFC 文案。

以下旧入口统一返回 404，且不得创建、晋升或返回管理员会话：

- `GET /admin/step-up`
- `GET /admin/nfc-wait`
- `POST /admin/step-up/password`
- `POST /admin/step-up/nfc`
- `GET`、`HEAD` `/nfc` 与 `/nfc/*`

Nginx 在管理员域名上直接以关闭访问日志的 404 拒绝 `/nfc`，形成应用层之外的第二道拒绝；公共域名继续拒绝这些路径。

## 凭据与数据处理

现有 `admin-password-reset` 命令保留名称，但在一个 SQLite 写事务中完成以下操作：

1. 生成 24 字符随机主密码；
2. 删除 `admin_stepup_salt`、`admin_stepup_hash` 和 `admin_nfc_hash`；
3. 写入新的随机盐和 scrypt 主密码摘要；
4. 只递增一次 `admin_version`，使旧正式会话立即失效。

数据库不保存新主密码明文。安装脚本删除二级密码和 NFC 的自动生成、临时文件与提示逻辑，重复安装不得重建它们。迁移校验仍可容忍旧备份含历史字段，但运行时不再读取这些字段。

用户保存新密码并成功登录后，只读确认并精确删除遗留的 `/root/sam-control-initial-stepup.txt` 与 `/root/sam-control-nfc-url.txt`；不得对 `/root` 或其他宽目录执行递归删除。

## 错误与安全边界

- 错误用户名或密码继续返回统一失败结果，不暴露账号存在性或内部错误。
- Origin、CSRF、应用层和 Nginx 限速保持不变。
- 正式会话 token 和 CSRF token 继续独立随机生成。
- 服务重启清空内存中的旧正式会话和 pending 会话；密码重置的版本递增再提供持久失效保证。
- 日志只记录成功、失败和来源信息，不记录提交密码、Cookie、NFC token 或新密码。
- 取消二次验证会降低账号接管门槛，这是用户明确接受的取舍；不以隐藏开关保留重新启用路径。

## 代码范围

只修改认证行为直接涉及的文件：

- `backend/control.py`：单密码登录、Cookie、移除 pending/step-up/NFC 运行时与 CLI、更新内置自测；
- `backend/install-central.sh`：停止生成二次密码/NFC 及对应文件和提示；
- `backend/deploy/nginx.conf`：管理员域名的 `/nfc` 改为 404。

不改账号 API、公开状态页、客户端下载、节点探针、流量统计或其他服务器服务。

## 验证

本地候选版本必须通过：

- Python 编译检查；
- `control.py self-test`；
- 迁移验证；
- `sh -n backend/install-central.sh`；
- 差异与秘密扫描。

自测至少证明：

- 正确主密码直接得到正式 Cookie 并访问 `/admin/`；
- 登录响应不签发 pending/NFC Cookie；
- 错误 Origin、错误密码、登录限速、CSRF、8 小时期限和 32 会话上限保持有效；
- 注销与密码重置使旧会话失效；
- 所有旧 step-up/NFC 路径均为 404，且不签发 `sam_admin`；
- 即使测试数据库预置旧二次凭据，重置后相关键也为 0。

## 部署、交付与回滚

部署前先只读盘点当前服务、文件哈希、端口、磁盘和 Nginx 配置；运行现有备份并校验，同时保存部署专用的完整 SQLite 在线备份和本次涉及的代码、配置及哈希。备份目录为 `root:root`、目录模式 `0700`、文件模式 `0600`。

候选文件先在临时目录编译和自测，再原子替换。只重启 `sam-control`，Nginx 配置变化先通过 `nginx -t` 再 reload。验证登录页、后台旧路由、公开 API、状态页和下载页后，才执行密码重置。紧邻重置前短暂停止数据库写入服务，建立通过完整性与外键检查的最终 SQLite 灾难恢复点，并保存六个管理员 `meta` 键的 root-only 回滚快照。

部署验收后，在用户 Remote 桌面打开一个可见 SSH 终端并在其中执行密码重置；命令参数不包含密码，输出不经 Codex 工具、聊天、文件重定向或部署日志。用户把一次性显示的密码存入密码管理器并手动验证登录。

若密码重置前失败，恢复所有已替换的 `control.py`、安装脚本和活动 Nginx 配置并重启/重载，数据库无需回滚。若密码重置后必须回滚，则停止写入服务，恢复这些旧文件，并在一个事务中只恢复 `admin_salt`、`admin_hash`、`admin_version`、`admin_stepup_salt`、`admin_stepup_hash` 和 `admin_nfc_hash`，保留重置后产生的其他业务数据。仅在数据库损坏时才使用最终完整备份做灾难恢复。
