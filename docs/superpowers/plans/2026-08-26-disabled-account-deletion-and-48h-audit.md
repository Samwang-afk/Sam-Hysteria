# 停用账号安全删除与 48 小时审计实施计划

日期：2026-08-26  
依据：`docs/superpowers/specs/2026-08-26-disabled-account-deletion-and-48h-audit-design.md`

## 成功标准

1. 停用账号只有在全部启用节点都以新鲜心跳确认 `applied_auth_revision >= disabled_revision` 时才可永久删除；提交删除时必须在事务内重新判断。
2. 永久删除清理中央数据库中的账号、设备、激活码、用量与域名观测，并让所有已缓存的旧认证快照失效；节点不会因旧事件重放重新获得已删除账号。
3. 已删除设备不会被数据库提交后的旧心跳回调重新放回中央运行时连接表。
4. 管理后台账号 Tag 仅修正视觉对齐；小时流量审计固定显示最近 48 个 UTC+8 整点区间，精确到秒并含当前未完成小时。
5. 超过 48 小时的迟到事件仍计入月度账单，但不会重建已过期小时明细；保留边界按中央当前时间计算。
6. 旧 Agent、已升级 Agent 和新中央端按 Agent-first 顺序兼容；本地自测、静态检查及桌面/手机浏览器验收全部通过。

## 实施纪律

- 只修改 `server/node_agent.py`、`backend/control.py`、严格迁移验证器 `backend/validate-migration.py` 及其内置自测；不新增依赖或另建协议框架。
- 使用现有 SQLite 事务、签名响应、审计日志、Origin/CSRF 和管理员会话机制。
- `account_uid` 使用标准库生成至少 128 位随机值并建立唯一索引；删除表单同时提交数字 ID 与 UID，防止旧页面命中新复用 ID。
- 不把服务器密码、管理员密码、节点密钥、Cookie 或 token 写入命令参数、Git、聊天或捕获日志。
- 生产写入前先完成只读盘点与可验证备份；Agent-first 三节点全部验证后才升级中央端。
- 本功能只保证在线认证数据面与中央实时状态不复活账号；备份、日志保留策略和非认证事件队列不宣称即时物理擦除。

## Task 1：让节点 Agent 兼容认证修订协议

文件：

- 修改 `server/node_agent.py`

步骤：

1. 先扩展内置自测：旧快照无 `auth_revision` 仍可应用且心跳不发送该字段；新快照应用后在同一事务保存 `applied_auth_revision`，随后心跳发送该字段。
2. `validate_snapshot()` 接受可选的 `1..2^63-1` 整数 `auth_revision`（拒绝 bool），并严格覆盖有/无 migration digest 的旧、新快照四种形状；其他字段仍严格校验。
3. `apply_snapshot()` 在替换认证缓存的同一事务写入或删除 `applied_auth_revision`，避免缓存与确认修订不一致。
4. `heartbeat_payload()` 只在本地确有已应用修订时加入 `applied_auth_revision`，以兼容尚未升级的中央快照。
5. 对已经验签且 HTTP 状态为 409、正文精确为 `{"error":"snapshot_superseded"}` 的认证快照事件，事务性删除该旧事件并用下一序号排入最新快照；其他 409/错误仍按原路径失败。
6. 更新 Agent 版本号，不改变离线认证缓存、流量统计或探针行为。

验证：

```powershell
py -3 -m py_compile server/node_agent.py
py -3 server/node_agent.py self-test
git diff --check
```

提交：`feat: track applied auth revisions on nodes`

## Task 2：建立中央认证修订与节点同步门禁

文件：

- 修改 `backend/control.py`
- 修改 `backend/validate-migration.py`

步骤：

1. 先加入迁移与协议自测，再扩展 schema：`meta.auth_revision`、账号 `account_uid/disabled_at/disabled_revision`、节点 `required_auth_revision`；旧库先加可空列、回填 UID，再建立唯一索引。修订 helper 严格拒绝损坏值与溢出。
2. 为迁移时已停用账号分配同一迁移修订；新账号生成 UID，重新启用账号时增加修订并清空停用字段，停用账号时在 `BEGIN IMMEDIATE` 内增加修订并记录时间与修订号。
3. 认证快照带上事务内读取的 `auth_revision`；心跳严格接受旧形状或新增可选 `applied_auth_revision`，并将其持久化到节点健康状态。
4. 复用现有时间与健康数据实现一个最小删除就绪判断：每个 `enabled=1` 节点必须同时满足中央接收心跳不超过 45 秒、Agent `checked_at` 不超过 45 秒、`auth_ok/cache_ok` 为真、`last_sync_at` 不超过 120 秒、已应用修订不小于账号停用修订；统计、探针和模式状态不参与认证门禁。
5. 禁用节点重新加入时强制先处于 `enabled=1, active=0, selectable=0`，记录 `required_auth_revision`；只有新鲜心跳确认应用到该修订后才允许激活/可选并清除要求。迁移时删除并重建相关 SQLite trigger，避免 `CREATE TRIGGER IF NOT EXISTS` 留下旧约束。
6. 同步迁移验证器的严格账号/节点列清单、UID 唯一索引和 `auth_revision` 检查；新旧 fixture 均必须通过，不能为迁移放宽未知列校验。

验证：

```powershell
py -3 -m py_compile backend/control.py
py -3 backend/control.py self-test
py -3 backend/validate-migration.py --self-test
git diff --check
```

提交：`feat: gate account deletion on node auth sync`

## Task 3：实现事务性永久删除与防复活

文件：

- 修改 `backend/control.py`

步骤：

1. 先加入内置自测，覆盖：仍启用账号、错误 UID、缺失/过期节点确认、修订不足均拒绝；全部启用节点确认后才成功；禁用节点不阻塞。
2. 新增事务性 `account_delete`：`BEGIN IMMEDIATE` 后按 ID 读取账号、常量时间比较 `account_uid`、重算门禁、增加全局修订，再按外键依赖清理激活码、小时/月度用量、历史基线、域名观测、设备和账号。
3. 在同一事务中把全部认证快照 `node_events` 的缓存响应原位改成状态 409 与固定 `snapshot_superseded` 正文；保留事件行和序号高水位，使返回时继续由现有响应层签名。
4. 在数据库提交后、释放同一运行时锁前，从连接表移除已删设备，并把设备 ID 加入进程内已删除集合；旧心跳回调不得重新插入。进程重启自然清空该集合与旧回调。
5. 删除失败完整回滚；审计日志只记录账号 ID/别名和结果，不记录密钥、设备凭据或内部快照。

验证：

```powershell
py -3 -m py_compile backend/control.py
py -3 backend/control.py self-test
git diff --check
```

提交：`feat: permanently delete synced disabled accounts`

## Task 4：修正 Tag 布局并加入删除管理界面

文件：

- 修改 `backend/control.py`

步骤：

1. 先扩展管理页 HTTP 自测，断言 overview 中 Name 与 Tag 为独立列，账号详情包含正确 UID 的删除表单，并保持 Manrope 与现有权限保护。
2. overview 将账号名称和 Tag 拆成独立单元格；详情标题区使用基线对齐的 flex，Tag 不换行且数字采用 tabular numerals。只改布局，不改 Tag 值或生成逻辑。
3. 停用账号详情新增危险操作面板：逐节点列出启用状态、心跳/同步状态与阻塞原因；就绪前禁用永久删除按钮，就绪后显示明确不可撤销提示。
4. 新增 `POST /admin/account/<id>/delete`，复用现有 Origin、CSRF、会话与审计链，提交 `account_uid`；服务端永远以 Task 3 的事务重检为准，页面状态仅作提示。
5. 删除成功回到账号列表并显示结果；门禁变化或旧页面提交返回安全错误，不暴露节点地址、密钥或内部错误。

验证：

```powershell
py -3 backend/control.py self-test
git diff --check
```

提交：`feat: add safe account deletion controls`

## Task 5：将小时流量审计收敛为固定 48 个整点区间

文件：

- 修改 `backend/control.py`

步骤：

1. 先加入保留边界与渲染自测：当前小时减 47 小时为最早保留桶，输出恒为 48 行；空桶为零；区间格式为 `HH:00:00–HH:59:59 UTC+8`，跨日时带日期；总时长含秒。
2. `_record_stats()` 用中央当前小时决定保留边界；样本小时在边界内才写 `usage_hourly`，所有合法样本继续写 `usage_monthly`。
3. `cleanup_retained_data()` 与详情查询统一为 `keep_from = current_hour - 47 * 3600`，删除 `hour < keep_from`，避免 49 桶和迟到事件重建旧行。
4. 详情页仅把“小时流量审计”改为 48 小时固定表，逐桶展示 UTC+8 起止时间、总时长、上下行和总量；月度账单与其他历史视图保持不变。

验证：

```powershell
py -3 -m py_compile backend/control.py
py -3 backend/control.py self-test
py -3 backend/validate-migration.py --self-test
git diff --check
```

提交：`feat: retain 48 fixed hourly audit buckets`

## Task 6：候选版本本地总验收

步骤：

1. 运行完整编译、自测、迁移自测和 shell 语法检查。
2. 以本计划提交为基线审阅完整差异，确认运行时代码仅改三个预期文件，且没有密码、token、IP、私钥或无关格式化。
3. 启动临时本地后台，使用真实浏览器分别以桌面和手机视口检查账号列表 Tag、详情危险面板、阻塞/就绪状态和 48 小时表；保存截图并确认控制台无错误。
4. 记录候选提交 SHA，保持实现工作树干净。

```powershell
py -3 -m py_compile backend/control.py server/node_agent.py
py -3 backend/control.py self-test
py -3 server/node_agent.py self-test
py -3 backend/validate-migration.py --self-test
& 'C:\Program Files\Git\bin\bash.exe' -n backend/install-central.sh
& 'C:\Program Files\Git\bin\bash.exe' -n server/install-node-agent.sh
$baseSha = git log -1 --format=%H -- docs/superpowers/plans/2026-08-26-disabled-account-deletion-and-48h-audit.md
git diff --check "$baseSha..HEAD"
git diff --name-only "$baseSha..HEAD"
git status --short
git rev-parse HEAD
```

## Task 7：生产备份与 Agent-first 三节点部署

步骤：

1. 仅通过用户可见 Remote 终端或临时 SSH 公钥认证，不在工具参数中使用聊天中出现过的 root 密码；先只读核对三个节点与中央服务器的服务、版本、配置路径、磁盘和运行状态。
2. 分别备份中央数据库/配置和三个节点的 Agent 数据库/配置，执行 SQLite 完整性与外键检查并记录回滚路径；任何节点不可达或备份失败即停止。
3. 逐个节点部署 Task 1 Agent，确认服务 active、旧中央兼容、认证缓存健康、心跳与日志无错误；三个节点全部完成后才升级中央端。
4. 部署中央候选，运行迁移与服务自测，重启后核对 loopback 监听、公开状态页、管理员登录、账号列表和三节点新修订心跳。
5. 将曾禁用的节点按 staging 流程重新加入；未达到要求修订前不得 active/selectable。
6. 用专用演示账号验证停用后按钮先阻塞、三节点确认后放行、删除后旧快照重放被 409 替代；不得拿真实用户账号做首轮删除测试。
7. 任一步失败按该阶段备份回滚，并确认不会留下可选但未同步的节点。

## Task 8：收尾旧认证文件与安全交付

步骤：

1. 用户已确认新单密码管理员登录成功；恢复中央连接后，先只读确认精确路径，再删除 `/root/sam-control-initial-stepup.txt` 与 `/root/sam-control-nfc-url.txt`，不存在视为已清理，不输出内容。
2. 精确移除任务专用临时 SSH 公钥和本地临时密钥文件。
3. 提醒用户立即轮换此前在聊天中暴露的所有服务器 root 密码，并改用临时部署用户与 SSH 公钥。
4. 最终报告明确区分：本地已完成、生产已部署、尚未验证或受阻；未实际执行的服务器操作不得声称成功。
