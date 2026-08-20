# Hysteria 节点优化设计

## 目标

在不扩大 Hysteria 运行权限、不引入第三方反代的前提下，降低单个 UDP 端口被限速或封锁的影响，并让未认证探测得到正常的本机静态站点响应。

## 端口跳跃

- 对外端口范围为 `17729–17749/UDP`。
- Hysteria 继续以低权限 `hysteria` 用户监听 `17744/UDP`。
- 独立的 root oneshot systemd 服务管理专用 nftables 表，将该范围重定向到 `17744`。
- nftables 规则只处理该 UDP 范围，不修改现有 filter 策略或其他表。
- 客户端使用多端口地址并采用 Hysteria 默认的 30 秒跳跃间隔。

不采用 Hysteria 内置端口范围，因为它要求代理进程持续获得 `CAP_NET_ADMIN`。不启用 Salamander；只有确认网络专门阻断 QUIC/HTTP/3 时再考虑混淆。

## 静态伪装

- 使用 Hysteria `file` masquerade 模式。
- 安装一个无脚本、无外部资源、无访客记录的普通静态页面。
- 静态目录只读，由 `hysteria` 用户读取。

## 客户端与凭据

- 保留当前测试账号，不在本次变更中引入手工多账号管理。
- 更新官方客户端配置为多端口地址。
- 重新生成 Shadowrocket URI 与二维码；旧二维码停止作为推荐入口。
- 继续使用 Let's Encrypt 证书和标准 TLS 校验。

## 失败与回滚

- nftables 规则加载失败时，安装过程报错，不替换客户端配置。
- Hysteria 本体始终保留 `17744/UDP` 监听，因此可以用旧单端口配置回退。
- 回滚时停止端口跳跃 oneshot 服务、删除其专用 nftables 表，并恢复单端口客户端地址。

## 验证标准

1. oneshot 服务和 Hysteria 服务均为 active，Hysteria 仍以非 root 用户运行。
2. `17729`、`17744`、`17749` 均能完成 Hysteria 握手。
3. 多端口客户端持续连接并能通过台湾出口访问 HTTPS。
4. 流量统计仍按测试账号累计，统计 API 仍只监听回环地址。
5. Hysteria journal 不产生源 IP 或目标地址连接明细。
6. 新 Shadowrocket 二维码可导入且不包含 `insecure` 或私有 CA 参数。
