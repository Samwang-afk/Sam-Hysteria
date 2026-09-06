# 2026-09-06 交付工作进度

当前仍未达到“只剩邮箱与 DNS”。本报告记录本地实现和已经执行的验证，不代表最终包已发布或真机已验收。

**最新更新：用户补充香港管理访问并要求先上线，0.2.9 已完成生产切换、五节点 Agent 更新、持续监测部署和线上自动测试，更新清单已发布。Android / macOS 真机测试暂缓。详见 [生产上线记录](2026-09-06-production-029.md)。下文此前的阻塞及未发布状态为历史记录。**

**域名更新：`https://portal.samutcheck.pro` 已正式接入；证书续期演练、HTTPS 登录/退出与原 IP 跳转验证通过。邮件与 Support 仍待配置。**

## 联网保护与生产状态

- 用户更新：biuuu 不可用。当前旧 Windows 客户端与其 sing-box 保留运行，不吊销它使用的账号或设备凭据。
- 已用本机 settings 中的设备 ID 对照新生产快照，匹配到唯一启用账号；保护清单仅保存在未发布的 `output/readiness-0.2.9/protected-network.json`。
- 本轮生产操作为读取、备份、临时目录验证及增加公开下载测试用 1 MiB 随机文件，没有部署后端新代码、修改账号、重启节点或清理旧账号。
- 新备份：`/var/backups/sam-control-full/20260905T202052Z`。68 个文件的哈希检查通过，另含 104 条权限、属主与恢复路径元数据；包括 IP 证书和 Sam 相关 systemd service/timer。
- 快照含 20 个账号、29 台设备、5 个节点；SQLite 完整性与外键检查通过。保留 13,211 条域名审计记录，未因备份删除。
- 已在临时副本运行完整迁移校验：旧行、历史用量、Admin 凭据、节点倍率保留；新套餐/挂载记录初始为零；重复初始化摘要一致。没有把旧基础额度或余额自动转换成新套餐。
- 完整备份在独立临时目录恢复通过：69 个文件、6 个符号链接、104 项权限/属主；数据库 20 账号、29 设备、5 节点一致。未覆盖原路径、未启动恢复副本的服务，临时恢复目录已删除。证据：`output/readiness-0.2.9/full-restore.json`。

## 本地实现与验证

| 范围 | 已实现 | 本轮证据 |
| --- | --- | --- |
| 注册与账号 | Portal 注册入口；验证邮件后才创建账号；零基础额度；原生端注册转 Portal；公共激活/迁移接口返回 410 | `check_portal.py`、`check_portal_devices.py` 通过；SMTP 使用隔离替身 |
| 挂载套餐 | 首次挂载启动 30 天；追加不延期；幂等请求；到期与用尽不同；历史采样按样本时间归属套餐 | `check_plans.py`、`check_plan_migration.py` 通过，包括并发重试、到期与恢复 |
| Admin | 挂载与追加；操作前后额度、操作者、时间、到期日；移除旧操作分支；设备名称与最近联系 | `check_documentation.py` 和 Admin HTTP 操作检查通过 |
| 设备 | 独立命名、多节点订阅、轮换、撤销；撤销删除该设备原生会话；原生端上报名称，手工改名不被登录覆盖 | Portal HTTP 与并发测试通过；真实节点既有连接踢下线仍待验收 |
| 桌面 UI | 44px 顶栏、最小窗口布局、顶部介绍截取 `//` 前内容、closed 最后、删除两个设置按钮、Samwang-afk 致谢 | `check-delivery-ui.js` 通过；820×640、920×720 不溢出 |
| 动画 | 先启动视觉状态再请求连接；文字跟随阶段；KL 等真实连接后画服务器；切换与取消清理 | `check-connection.js` 通过，含普通/KL 双向切换、取消、重试、键盘、减少动态效果 |
| RTT / CPU | Windows 原生 ICMP，Mac 系统 ping；独立采样线程；Agent 心跳上报 CPU；切换和过期结果清空 | Windows 36 项 Rust 测试通过，含真实 ICMP 回环；`check_telemetry.py`、Agent 自测通过；UI 读取与失效检查通过 |
| 文档 | 独立“我如何选择节点？”页面；后台 Why/Specs；三张 24 小时图；倍率与套餐说明；连接方案对比 | 文档 HTTP/公开字段白名单检查通过；320/390/1280px、深浅色、元数据转义和空数据图表通过 |
| 文档观测器 | 复用已校验的非计费探针；ICMP、网站响应、本站 1 MiB 下载；每小时采样；48 小时保留 | 5 节点单次真实测量通过，见 measurements.json；小时任务与线上图表持久化尚未部署 |
| Android | 删除原生旧注册路径、上报设备名、新套餐失效文案 | Kotlin 编译与单元测试通过；一加后台与闪退仍待真机复验 |

RTT 当前实现覆盖已部署的 IPv4 节点。CPU 数据由节点采样，超过 45 秒不可用；ICMP 无响应时不使用 HTTP 耗时替代。文档观测来源是美国控制服务器，与用户本地网络测速分开。下载图是小文件整次请求平均速率，不是极限带宽。

协议比较基于 [Hysteria 2 官方规范](https://v2.hysteria.network/docs/developers/Protocol/)、[WireGuard 官方说明](https://www.wireguard.com/) 与 [OpenVPN 2.6 手册](https://openvpn.net/community-docs/community-articles/openvpn-2-6-manual.html)。目前没有商业服务商在同一网络的实测，不提供虚构排名。

## 尚未完成的交付条件

1. 后端全量 `control.py self-test` 已在 Windows 和隔离 Linux 环境通过；旧夹具已更新，安全、审计和 HTTP 覆盖保留。最新 Linux 13 项隔离检查全部通过，含发布配置、旧账号清理和并发测试，见 `output/readiness-0.2.9/linux-checks-final.json`。
2. 新旧账号映射、保护当前联网账号的切换演练、确认后清理旧账号；尚未执行生产清理。
3. 候选服务已在生产服务器的私有数据库副本启动并通过 HTTP 检查；真实各节点 RTT/CPU、文档观测、订阅刷新与既有连接吊销仍待验证。
4. Windows 实际安装/连接/退出/卸载；Mac Intel/Apple Silicon 与 OnePlus 15 真机生命周期验收。
5. 0.2.9 三端候选包、源码、哈希和本地下载清单已生成；仍需生产部署、发布清单和真机/第三方端到端验收。源码审计、端口检查和隔离控制面并发测试已经执行。
6. 邮件与 DNS 仍按用户要求留作最后外部接入项。

## 安全审计及端口复验

- Codex Security Standard 扫描 `bf844d6e-4372-42fe-9ff7-c00e5c4d84f3` 已完成；188 个完整源码/配置文件有审查记录。第三方二进制、依赖内部、历史文档和私有运行产物不计入安全覆盖；外部状态采集器源码不在本仓库。扫描提示工作树期间有变化，报告绑定原始快照，不代表之后的修复版本已重新整仓扫描。
- 3 个中等风险均已本地修复：兼容代理 HTTP 总读取时限；共享设备容量检查；原生登录取消跨账号全局锁定，保留按来源/身份限制及密码计算并发上限。
- 设备容量为每账号 32 个启用设备、128 条含历史记录，总库 16,384 条；已有设备重新登录不受新增上限影响。超过历史容量需 Support 维护；订阅轮换被拒绝时原凭据保持有效，不能以无限保留历史撑爆节点的全量鉴权快照。
- 回归：Portal HTTP、设备隔离/轮换/容量、兼容代理慢报头/慢正文、后端全量、节点 Agent 自测通过；分别恢复全局登录锁定、移除容量/时限修复的进程内对照均被测试检出。慢读取测试隔离了 TLS 握手，只验证握手后的 HTTP 读取，不宣称真实 TLS 攻击演练。
- 从日本节点独立验证控制服务器 TCP：22/80/443 开放，9999/18080/18090 不可达。IP HTTPS 正常，未认证 profile 返回 401，错误主机的 admin/internal 返回 421。证据：`external-ports.json`、`public-checks.json`；未更改防火墙。

## 0.2.9 候选包与后续验证

- 桌面和 Android 源码固定在本地提交 `de9e285`，未推送公开 monorepo。Windows NSIS 安装包、Android APK、macOS universal DMG 及含两端源码的 ZIP 位于 `output/delivery-0.2.9`；各自有 SHA-256 sidecar。`release.json` 仅在本地准备，尚未更新公开通道。
- Android 29 项单元测试与 release 构建通过；versionCode 15；签名证书与 0.2.8 相同。桌面 36 项 Windows Rust 测试通过，NSIS 构建完成。
- 私有 macOS CI `33994124465` 成功，源码提交 `5a9b7dd2ba54a1d4df6a393be320ef233b9f7ad9`。执行了 npm、Rust 测试、Intel/ARM 通用构建、DMG 挂载校验和 ad-hoc 签名检查；这些不替代实体 Mac 连接验收。首次运行只因 Rust 格式检查失败，已修正并重新构建。
- 发布脚本补齐 0.2.9/Android 15、macOS manifest、Docs、观测器和清理工具安装。现有 Portal、Support、邮件配置保留；未知字段或关键端口漂移仍拒绝升级。Linux shell 自测和实际 Python 模板执行检查通过。完整安装仍需要原有独立 status 项目作为 `STATUS_SOURCE_DIR`，此依赖不能称为已由本仓库替代。
- `retire_accounts.py` 默认预览，按唯一 UID 映射已准备好的新账号；保护当前联网账号、拒绝映射链、等待节点确认、重复运行跳过已删除账号。临时数据库演练通过；实际生产映射和删除尚未执行。
- 15 账号、8 worker、300 次资料读取发现并修复 Windows CRT 文件锁争抢超时。Windows 复测 15 次登录成功、无断连，HTTP P95 1485 ms；Linux 复测 15 次登录成功、300 次身份匹配读取，27 次受控过载重试，P95 24.5 ms，整个登录/读取阶段 1.97 秒。证据 `load-check.json` / `linux-load-check.json`。这是临时 SQLite/loopback HTTP 测试，不是实际 VPN 吞吐量或真机全流程验收。

截图位于本地未发布目录：`output/playwright/portal-node-docs.png`、`output/playwright/desktop-compact-connected.png`。其中使用的账号、节点和图表输入是隔离验收数据，不是生产实测。

## 候选服务启动演练

- 0.2.9 四个产物及四份哈希已上传到私有构建仓库的 draft release，并下载到服务器私有 `/srv/sam-release-stage-0.2.9`；八个文件逐一验证大小和 SHA-256。没有修改公开下载清单。
- 从生产 SQLite 在线备份新的隔离副本，包含 20 个账号、29 台设备、5 个节点。以实际 `sam-control` 用户、真实配置副本、真实候选产物运行 `control.py central-serve`，仅监听 `127.0.0.1:18929`。
- Portal/Docs 全部静态资源、文档数据、未登录拒绝、测试账号登录、未挂载状态、挂载 200 GB、追加 50 GB 不延长到期日、订阅 HTTP 响应、Host 隔离与注销后会话失效通过；数据库完整性和外键检查通过。账号和额度操作只在副本执行，未验证真实隧道。
- 首次演练因备份脚本未显式关闭 SQLite 连接而影响服务用户打开副本，已修正并重新演练通过。候选进程在检查后关闭；生产 `sam-control` 仍为 active。证据 `output/readiness-0.2.9/candidate-startup.json`，复验脚本 `stage-candidate-remote.py`。

## 观测器服务权限与节点升级前检查

- 使用 `sam-benchmark.service` 的实际权限与沙箱属性执行一次 transient systemd 任务，仅更换候选代码、配置和数据库路径。`PrivateTmp`、服务用户、只读系统及能力限制均保留。第一次将候选代码放在 `/var/tmp` 导致它被 PrivateTmp 隔离；随后放到独立 `/opt/sam-candidate-0.2.9` 并复验成功，没有放宽服务沙箱。
- 五个节点的 RTT、网站响应、1 MiB 下载平均速率实测成功，记录写入候选 SQLite，Docs 数据方法读回五组结果。任务 21.748 秒完成，内存峰值 52.1 MiB，随后退出；未安装线上定时器。证据 `output/readiness-0.2.9/benchmark-service.json`。
- 对四台可管理节点只读采样 `/proc/stat`，使用候选 Agent 的原始 CPU 函数和 15 秒间隔，结果范围 0–1%，均为有效整数。证据 `live-cpu.json`。这验证采样算法可在真实节点运行，不代表心跳摄取已部署。
- 四台 Evoxt 节点的 Agent / Hysteria 均 active，现网 Agent 源码哈希相同。现网控制面的 `validate_heartbeat` 不接受 `cpu_percent`：必须先切换控制面，再更新 Agent；不能直接升级 Agent 后把鉴权检查成功当作心跳兼容证据。
- 香港游戏节点 `221.128.248.74` 拒绝现有 SSH 密钥（仅提供 password 验证）。它的探针测速成功，但管理访问、Agent 更新与真实 CPU 验收仍缺访问条件；已向用户询问管理入口。
- 当前 ADB 没有连接设备；OnePlus 真机问题仍待实际设备。旧 Windows 客户端和 sing-box 的 PID 仍为 71964 / 91444。
- 找到发布脚本所需的现有独立 status 项目：`C:/Users/wangm/Documents/ChatGPT/Sam‘s Private Shadowsocks/sites/sams-system-status`。五个必需文件及已有 `dist/client/index.html` 均存在，可作为 `STATUS_SOURCE_DIR`；未将该独立项目擅自并入统一仓库，也未更改其页面或监测配置。

## 当前交付阻塞与恢复条件

- 最新只读生产检查：20 个账号，4 个设置过密码，零基础额度账号为 0，新 `account_plans` 表尚不存在。当前保护账号和设备均启用。证据 `output/readiness-0.2.9/cutover-gates.json`；未记录账号身份或凭据。
- 新计费契约不会自动承接旧额度，直接切换会令现有账号处于未挂载状态。当前 biuuu 不可用、旧 Windows 客户端是唯一已验证联网路径，因此不能直接切换控制面、撤销保护账号或替换该客户端来冒险验收。
- 原生验收还缺 OnePlus USB 调试设备与 Mac 实机/远程测试环境；游戏节点缺可用 SSH 管理入口。已分别询问所缺环境，未要求发送密码。
- 当前停在这些外部条件上，并非“只剩邮箱和 DNS”。恢复可验证的替代联网通道后，依次完成新客户端真实连接、新旧账号切换、控制面及 Agent 联合部署、定时观测、真实设备踢下线、三端/第三方验收，最后发布下载清单。游戏节点权限和两类实机环境也需补齐。
- 候选包、隔离测试和源码审计结果保留；没有通过修改测试口径将上述待办标为完成。公开发布清单、生产账号和正在工作的客户端保持原状。
