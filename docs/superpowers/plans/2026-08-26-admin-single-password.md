# 管理员单密码登录实施计划

日期：2026-08-26
依据：`docs/superpowers/specs/2026-08-26-admin-single-password-design.md`

## 成功标准

1. 主密码正确时直接进入 `/admin/`，不再出现二级密码或 NFC。
2. 旧密码、旧会话和全部旧 step-up/NFC 路径失效，`admin_version` 在一次重置中精确增加 1。
3. 数据库不再含三个旧因子键，重复安装不会重建。
4. Origin、CSRF、登录限速、scrypt、Cookie 安全属性、会话期限和上限保持有效。
5. 本地与生产检查通过；新密码仅在用户可见终端显示一次。

## 实施纪律

- 只修改规格列出的三个运行时文件及其内置测试，不触碰无关未跟踪目录。
- 不新增依赖、认证开关或替代认证系统。
- 不把服务器密码、新管理员密码、Cookie 或 token 写入命令参数、Git、聊天或捕获日志。
- 除受控建立临时 SSH 公钥外，任何生产写入前先完成只读盘点和可验证备份。
- 密码重置前恢复所有已替换文件即可；重置后恢复这些文件并仅事务性恢复六个管理员 `meta` 键，完整数据库只用于灾难恢复。
- 临时 SSH 公钥一旦添加，所有成功和失败出口都必须按唯一注释精确移除远端公钥和本地临时密钥文件；不得遗留访问凭据。

## Task 1：实现单密码认证

文件：

- 修改 `backend/control.py`

步骤：

1. 先把内置 HTTP 自测改为单密码成功直达，并加入旧 step-up/NFC 路径 404、无管理员 Cookie、旧主密码与旧会话失效、`admin_version` 精确增加 1、重置清理旧因子和注销清除全部新旧 Cookie 路径的断言。
2. 主登录成功后复用 `AdminState.create_session()`，签发 `Path=/admin` 的正式 Cookie，同时清除历史正式、pending 和 NFC Cookie。
3. 登录页改为单密码文案；注销继续清除新旧 Cookie 路径。
4. 删除 pending 状态、step-up/NFC 页面、验证函数、会话晋升路由及对应 CLI。
5. 修改现有 `admin-password-reset`：同一事务删除三个旧因子键、写入新主密码摘要并只递增一次 `admin_version`。
6. 保留 Origin、CSRF、两层登录限速、scrypt 并发槽、8 小时期限和 32 会话上限。

验证：

```powershell
py -3 -m py_compile backend/control.py
py -3 backend/control.py self-test
```

提交：`feat: remove admin step-up authentication`

## Task 2：停止安装与代理层暴露

文件：

- 修改 `backend/install-central.sh`
- 修改 `backend/deploy/nginx.conf`

步骤：

1. 删除安装脚本中二级密码/NFC 检测、生成、临时文件和提示。
2. 将管理员域名的 `/nfc` location 改为关闭日志的 404；公共域名现有 404 保持不变。
3. 搜索确认安装脚本不再调用已删除 CLI，Nginx 不再代理 NFC。

验证：

```powershell
& 'C:\Program Files\Git\bin\bash.exe' -n backend/install-central.sh
git diff --check
$legacy = rg -n "admin-stepup-password-reset|admin-nfc-reset" backend/control.py backend/install-central.sh backend/deploy/nginx.conf
if ($LASTEXITCODE -eq 0) { $legacy; throw 'legacy MFA command remains' }
if ($LASTEXITCODE -ne 1) { exit $LASTEXITCODE }
rg -n -C 3 "location \^~ /nfc" backend/deploy/nginx.conf
```

提交：`chore: retire admin step-up deployment`

## Task 3：候选版本总验收

步骤：

1. 运行以下确定命令；迁移自测只使用脚本创建的临时数据库。
2. 以实施计划提交为基线审阅完整提交差异，确认只有三个预期运行时文件变化，且新增内容没有密码、token、IP 或私钥。
3. 记录候选提交 SHA；工作树除用户原有未跟踪目录外必须干净。

```powershell
py -3 -m py_compile backend/control.py
py -3 backend/control.py self-test
py -3 backend/validate-migration.py --self-test
& 'C:\Program Files\Git\bin\bash.exe' -n backend/install-central.sh
$baseSha = git log -1 --format=%H -- docs/superpowers/plans/2026-08-26-admin-single-password.md
git diff --check "$baseSha..HEAD"
git diff --name-only "$baseSha..HEAD"
git diff "$baseSha..HEAD" -- backend/control.py backend/install-central.sh backend/deploy/nginx.conf
git status --short
git rev-parse HEAD
```

## Task 4：生产只读盘点与备份

步骤：

1. 先尝试现有 SSH 公钥访问；若不可用，才通过用户可见的 Remote 终端认证并添加一把带唯一注释的任务专用临时公钥。不得在工具命令中传递 root 密码，并记录该公钥以便成功或失败时精确移除。
2. 只读核对 `sam-control`、Nginx、相关 timers、loopback 监听、磁盘、当前文件哈希和实际配置路径。
3. 运行现有控制面备份并执行 `--check`。
4. 额外创建不删除 `domain_observations` 的完整 SQLite 在线备份，单独执行 `PRAGMA integrity_check` 与 `PRAGMA foreign_key_check`；同时保存当前 `control.py`、已安装安装脚本、活动 Nginx 站点配置、相关 unit、SHA-256 清单，以及存在的两个旧 step-up/NFC 文件。现有已验证备份负责保存 config、master key 和 node keys，避免重复复制。
5. 权限固定为目录 `root:root 0700`、文件 `root:root 0600`；记录精确回滚目录，不输出其中内容。

任何备份校验失败、磁盘不足或运行版本与候选假设不符时停止部署，不执行删除或重置，并在退出前精确移除远端任务公钥和本地临时密钥文件。

## Task 5：分阶段部署与验证

步骤：

1. 上传包含 `control.py`、`static/admin` 两项现有资产、安装脚本和 Nginx 模板的最小候选树到 root-only 临时目录，在服务器上运行编译、自测和 `/bin/sh -n`。
2. 原子替换 `control.py` 与已安装安装脚本。以当前活动 Nginx 站点文件为输入，只把管理员 `/nfc` 代理块改成 404，生成已渲染候选并备份原文件；原子放入活动路径后运行 `nginx -t`，失败立即恢复原文件且不 reload，通过后才 reload。
3. 重启 `sam-control` 以清空内存会话；确认服务 active、仅监听 `127.0.0.1:18090` 且无 traceback。
4. 验证管理员登录页 200、旧 step-up/NFC 路径 404；验证公开 API、状态页和下载页未回归。
5. 运行现有 `/usr/local/lib/sam-control/install-central.sh --check` 做部署总验收；本阶段保留旧 step-up/NFC 文件用于失败回滚。

若此阶段失败且尚未重置密码，恢复全部已替换文件并重启/重载后重新验收，再精确移除远端任务公钥和本地临时密钥文件。

## Task 6：重置密码并交付

步骤：

1. 紧邻重置前停止 `sam-control` 和 retention writer/timer；用 SQLite backup API 建立通过完整性与外键检查的最终灾难恢复点，并把 `admin_salt`、`admin_hash`、`admin_version`、`admin_stepup_salt`、`admin_stepup_hash`、`admin_nfc_hash` 保存为独立的 root-only 回滚快照。暂停期间不允许其他数据库写入。
2. 在用户 Remote 桌面打开可见 SSH 终端，在该终端运行 `/usr/local/sbin/samctl admin-password-reset`；先确认包装器以 `sam-control` 用户执行，且不捕获或重定向输出。终端退出处理必须恢复服务。
3. 用户把一次性显示的新密码保存到密码管理器；若错过输出，在服务恢复前再次重置，不为此长期保留临时密钥。
4. 启动 `sam-control` 和 retention timer，执行部署总验收；用户亲自确认单次主密码登录直达后台。
5. 只读确认三个旧因子键数量为 0、旧路径仍为 404、服务和日志健康；不读取新密码。
6. 用户确认已保存密码且登录成功后，只读确认精确路径，再删除 `/root/sam-control-initial-stepup.txt` 与 `/root/sam-control-nfc-url.txt`；不存在视为已清理。
7. 精确移除远端任务公钥和本地临时密钥文件。
8. 提醒用户轮换此前在聊天中暴露的所有服务器 root 密码，并改用独立部署用户与 SSH 公钥。

若重置后验证失败，停止数据库写入，恢复旧 `control.py`、安装脚本和活动 Nginx 配置，并在一个 `BEGIN IMMEDIATE` 事务中只恢复六个管理员 `meta` 键；重启会清除新内存会话，其他业务表保持当前值。只有数据库损坏时才恢复最终完整备份并明确处理 `control.db-wal`/`control.db-shm`、owner 和 `0600` 权限。完成验收后精确移除远端任务公钥和本地临时密钥文件。
