# 香港与日本 Hysteria 2 测试节点部署设计

## 目标

部署两个独立 Hysteria 2 测试节点：香港节点使用 `retard.asia`，日本节点使用现有 `teineki.com`。两台均监听 `17744/UDP`，并将 `17729–17749/UDP` 端口跳跃重定向到该端口。

## 香港节点

- 目标主机为 `108.165.155.107`，部署前必须再次核对 SSH 主机身份与域名解析。
- 保留 Debian、SSH、root 访问和系统基础组件。
- 删除已确认的旧业务目录 `/opt/novel-reader`、`/opt/hokbp`、`/var/www/zmjjkk`，删除旧业务数据库 `zmjjkk`、旧 Nginx 站点和旧业务证书。
- 停用不再承载业务的 Nginx、PHP-FPM、MariaDB 和旧应用服务；不删除未确认归属的文件。
- 为 `retard.asia` 重新签发 Let's Encrypt 证书并部署独立 Hysteria 2 服务。

用户已明确允许香港旧生产数据不备份直接清除。

## 日本节点

- 目标主机为 `136.0.11.72`，现有域名为 `teineki.com`。
- 不删除或改写任何 WordPress、Apache、MariaDB、Node、证书或现有网站数据。
- 复用现有有效证书的受限副本；新增专用续期 hook。
- 新增独立 Hysteria 2 systemd 单元和独立 nftables 表，不刷新全局规则集，不占用现有 TCP `80/443`。

## 共用配置

- 固定使用已校验的 Hysteria `2.12.1` amd64 二进制及 SHA-256。
- 低权限 `hysteria` 用户运行，userpass 鉴权；每台生成不同的随机测试密码和统计密钥。
- TLS `sniGuard` 使用 strict；首轮测试不启用 ECH 或混淆。
- ACL 拒绝私网、组播及 SMTP 端口；统计接口仅监听 `127.0.0.1:9999`。
- systemd 启用最小权限沙箱；nftables 只新增/替换 `inet hysteria_port_hopping` 表。
- 证书私钥、测试密码和统计密钥不写入 Git 或公开日志。

## 失败边界

- DNS、证书或配置校验失败时不启动节点。
- 香港删除前逐项验证精确绝对路径；不使用通配符或递归删除工作目录之外的推导路径。
- 日本发现 UDP 端口冲突或全局防火墙依赖时停止，不覆盖现有规则。
- 新服务失败时只停用新增的 Hysteria 服务与 nftables 表，现有 SSH 和日本生产服务保持不变。

## 验收

1. 两个域名均解析到对应节点，TLS SAN 与域名匹配。
2. 两台 Hysteria 服务、端口跳跃服务和本地统计接口正常。
3. 公网 UDP `17729`、`17744`、`17749` 可完成 Hysteria 握手；错误凭据被拒绝。
4. 日本的 Apache、MariaDB、Node 和网站在部署前后状态一致。
5. 香港旧业务目录、数据库和旧站点配置已清除，SSH 始终可用。
6. 最终仅通过私密交付提供两个测试连接，不在仓库保存凭据。
