# 马来西亚节点全新部署设计

## 目标

在马来西亚吉隆坡 VPS `168.93.198.4` 上全新部署现有 Hysteria 2、账号控制后端和 Android 下载服务。节点统一使用 `hy2.localhost.gs.cn`，不迁移旧服务器的账号、激活码、用量或密钥。

## 约束

- VPS 为 Debian 13、1 vCPU、464 MiB 内存、5 GB 系统盘。
- 域名 `hy2.localhost.gs.cn` 已解析到该 VPS。
- 首版不使用 Cloudflare 代理、Docker、Nginx、Apache、外部数据库或管理面板。
- SSH 继续使用 `22/TCP` 和现有 root 密码登录；本次不在没有公钥回退的情况下禁用密码登录。

## 架构

- Hysteria 2 以低权限 `hysteria` 用户监听 `17744/UDP`。
- nftables 将公网 `17729–17749/UDP` 重定向至 `17744/UDP`，客户端使用端口跳跃。
- Python 标准库控制后端以低权限 `hysteria-control` 用户提供：
  - `17748/TCP`：HTTPS 激活、资料和公开下载接口。
  - `127.0.0.1:18080`：Hysteria HTTP 鉴权。
- SQLite 保存账号、设备、激活码和 UTC 自然月流量；默认账号月额度为 2 TiB。
- Let’s Encrypt 为 `hy2.localhost.gs.cn` 签发证书，Hysteria 和控制后端各自读取权限受限的证书副本。
- 添加 512 MiB Swap，降低小内存机器安装和运行期间触发 OOM 的风险。

## 网络与安全

nftables 默认拒绝未允许的入站连接，只开放：

- `22/TCP`：SSH。
- `80/TCP`：ACME HTTP-01 首次签发和自动续期。
- `17748/TCP`：控制 API 和下载。
- `17729–17749/UDP`：Hysteria 2。

保留已建立连接、回环和必要 ICMP/ICMPv6。服务进程使用 systemd 沙箱和独立低权限账号；Hysteria ACL 拒绝私有网段、组播地址和常见 SMTP 端口，避免节点访问内网或被用于发信。

## 数据与客户端

部署创建全新数据库和全新服务器密钥，不读取旧机数据。部署完成后生成一个一次性激活码用于验收。Android 客户端后续改为：

- API：`https://hy2.localhost.gs.cn:17748`
- Hysteria：`hy2.localhost.gs.cn:17729-17749`
- TLS SNI：`hy2.localhost.gs.cn`

现有 APK 在重新构建前仍指向旧服务器，不能作为新节点验收包。

## 失败与恢复

- 安装前记录初始端口、nftables 和服务状态。
- 每个安装阶段先验证再启用下一项；证书签发失败时不启动对外服务。
- 防火墙加载前先验证 nftables 配置语法，并始终保留当前 SSH 连接和 `22/TCP`。
- 服务安装失败时保留日志，不生成或展示可用激活码。
- 因为是空白 VPS 且明确全新安装，恢复方式为停用新增服务和删除新增的专用配置，不覆盖任何既有业务数据。

## 验收

1. `hy2.localhost.gs.cn` 的 A 记录和正式 TLS 证书匹配。
2. Hysteria、端口跳跃和控制后端均由 systemd 正常运行，且无失败单元。
3. 公网仅暴露设计中的端口；SQLite、鉴权和统计接口仅在本机可达。
4. 错误凭据被拒绝，新激活码只能消费一次，资料接口返回 2 TiB 月额度。
5. 从 VPS 外部完成 Hysteria 握手、HTTPS 访问、DNS 解析和出口 IP 检查。
6. 本地 Android 单元测试、Lint、Release 构建、签名和 SHA-256 检查通过；真机成功激活和联网后才标记为 release。
