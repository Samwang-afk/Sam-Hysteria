# 中央控制面本地集成验收

执行时间：2026-08-26（UTC+8）

根仓库基线：`80214ad feat: migrate official clients to accounts`

状态页独立仓库基线：`3d5904e feat: connect central node status`

## 结论

本地与临时环境验收通过，可以进入新中央服务器的测试部署和生产节点 Agent 影子模式。尚不能直接切换生产 Auth 或导入真实生产库；必须先完成本文末尾列出的生产前置检查。

## 可重复回归

以下命令均返回 0：

```powershell
$python = 'C:\Users\wangm\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'

& $python backend/control.py self-test
& $python server/node_agent.py self-test
& $python backend/probe.py self-test

Set-Location client-prototype
npm.cmd run test:sites
npm.cmd run build

Set-Location ..\sites\sams-system-status
npm.cmd test
npm.cmd run check
npm.cmd run build
& $python -m unittest tests.test_monitor -v
```

结果：

- control、node agent、probe：三个 `self-test: OK`；
- 客户端站点 worker：4/4；
- 状态页数据与交互：9/9；状态页 worker：4/4；collector：6/6；
- TypeScript 检查及两个站点生产构建通过。

## 中央服务与双节点

额外临时 harness 启动了独立 `central-serve` 子进程、两个 NodeAgent 实例、两个假 Stats HTTP 服务和一个本机 HTTP 反代。脚本位于系统临时目录，不属于发布物；本次 SHA-256 为 `4d543f10cd1831b258c372d0ea1f18460e7c80c51ec6d9a77e67e5d694eec533`。

通过的断言：

- 旧 `/v1/activate`、`/v1/profile`、`/v1/sub/<credential>` 可用；
- v2 upgrade、首次 claim、账号密码 login 可用；v2 connection 不返回 `auth`；
- 活动节点从 node-a 切换到 node-b，`config_version` 从 1 单调更新到 3；
- 同一流量事件投递三次只计费一次，最终累计 `tx=140`、`rx=250`；
- 中央进程停止后，事件保留在 Agent 队列，本地 Auth cache 继续接受旧 credential；中央重启后事件补报；
- 最终中央测试库：accounts=1、devices=2、activation_codes=1、usage_hourly=1、nodes=2、node_events=6；抽样摘要为 `defed868e83ec01b87287e069194faa65666171a7ab71ffbccaf0b2cd7231d79`。

## 数据库副本迁移

测试只使用临时副本，覆盖 legacy v1 与 pre-central 两种仓库历史真实 schema。

### Pre-central schema

- accounts 3→3、devices 4→4、activation_codes 4→4；
- usage_hourly 4→4、usage_monthly 3→3、domain_observations 3→3；
- 共同字段全量摘要迁移前后均为 `6701acb3be5c6af57cb0860bf361b6a2cb44d3ce30cc99d1a7f1d8cb8707f1e5`；
- 固定 seed 抽样摘要迁移前后均为 `214b39bd2ce2e8540e790d59ca729d0d2a88e8dfa1d13be21532fc926476b0d6`；
- owner 的 2 TB、普通账号的 200 GB、自定义额度、bonus 和到期日逐值保留。

### Legacy v1 schema

- accounts 2→2、devices 3→3、activation_codes 3→3、usage_hourly 3→3；
- 共同字段全量摘要迁移前后均为 `ed16ba3da653e631b6e5e30d017cfe96dfcd82fa543c52491ac93db19684fb08`；
- 固定 seed 抽样摘要迁移前后均为 `0c8283bf2a352b8c3fc6d86bff2a2139737434f1b7e9f8541e3159a1e0f0a4d5`；
- 历史库没有到期字段，迁移后保持 `NULL`；tag 按账号 id 确定性生成。

两条路径均满足：`PRAGMA integrity_check = ok`、`PRAGMA foreign_key_check` 无行、第二次 `init_db` 幂等。

重要边界：真实生产库若缺少 `quota_policy_200gb_v1`，迁移会按既定一次性策略把 owner 调整为 2 TB、其他账号及未使用激活码调整为 200 GB。正式导入前必须在停写后的真实副本上逐项复核额度与到期日。

## 三入口浏览器验收

Playwright CLI 使用 1440×900 与 390×844 两种 viewport 验证 admin、download、status 三入口：

- 关键标题、管理员登录、平台下载按钮和七项状态组件存在；
- 六个页面均满足 `scrollWidth <= clientWidth`，无横向溢出；
- 本地 `/api/v2/status/auth` 返回 200，公开 JSON 顶层只包含 `nodes`；
- 页面正文、链接、资源 URL 与 status.json 未出现 credential、完整 `/v1/sub/<secret>`、`/nfc/<token>` 或 `hy2_*`。

截图保存在本机 `output/task9-integration/`：

| 文件 | SHA-256 |
| --- | --- |
| admin-desktop.png | `90e3cb7ca42f97d2b2b4a01675092bac848eef39e345a7213f6edf251c8ed692` |
| admin-mobile.png | `22994e5f88b09e7cb179a1d837de4ad939d42d25d977b32df1954b89922eea00` |
| download-desktop.png | `b06a6b22b9efc26ec603689b7346c6ba242bc9ac19ba71abd41fea6c4d1e2d0b` |
| download-mobile.png | `cdd07f9c50ef4efdcb2393a2ff0cc303e973ed2e28dd8a07170f239cd0c6071b` |
| status-desktop.png | `af20a28e2068edfacf3f03f689fab2be3886b4e00a791addf926b0ec4a54d7c0` |
| status-mobile.png | `8d91b3498badc7a360daddbfbf5d2314083d3328008f7ac1831cf00a7e3b1b62` |

状态 fixture 已超过 `staleAfterSeconds`，截图按契约显示 `Status data unavailable`，没有把旧数据误报为正常。

## 日志泄漏检查

- 三个 self-test 的 stdout/stderr 合并后扫描 8 个固定 canary，命中数为 0；
- 临时双节点 harness 对激活码、旧/新 credential、账号密码、三个 session token、NFC token 和完整订阅路径扫描，命中数为 0；
- Nginx 模板在 API、admin、download 三个 server block 的 `/v1/sub/` 和 `/nfc` location 均关闭 access log，并把 error log 指向 `/dev/null` 的 crit 级别；
- 节点快照和状态响应只包含 credential 摘要，不包含原始 credential。

## 已知限制与生产门禁

- 双 Agent 验收通过本机明文反代连接真实中央子进程，并只在内存中绕过 Agent 的 HTTPS 配置校验；尚未验证生产 Nginx、证书、DNS 和公网链路；
- Stats 为假 HTTP 服务，尚未对真实 Hysteria Stats 与真实 HY2 握手做端到端验收；
- 未读取真实生产数据库。正式割接必须先停写、创建 SQLite 一致性备份并复制 `master.key`，再做同样的行数、摘要、FK、integrity、额度和到期日比较；
- Android unit test、instrumentation APK 与 lint 已通过，但本机没有 ADB/AVD，未执行 `connectedDebugAndroidTest`；
- Windows 当前在连接前和手动重连时刷新节点；自动网络变化监听仍是 P2，当前 fallback 是断开后重连；
- 账号模式客户端尚未形成正式签名发布包。必须在中央测试部署和 Agent 影子模式通过后再构建并发布。

生产阶段只能先部署测试库和 Agent shadow；在真实备份校验、TLS、探针、回滚命令和旧 credential 鉴权全部通过前，不得执行 `switch-auth`。
