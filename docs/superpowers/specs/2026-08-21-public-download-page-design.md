# Android 公开下载页设计

## 目标

在现有 VPS 上公开提供 Android arm64 签名 APK，解决 Codex Remote 本地文件无法直接传到用户手机的问题。不引入第三方网盘、新域名、账号系统或访问统计。

## 地址与内容

- 公开页：`https://localhost.gs.cn:17748/download/`
- APK：`Sam-Hysteria-0.1.0-arm64.apk`
- 对应源码：`Sam-Hysteria-0.1.0-source.zip`
- 页面显示版本、arm64 架构、文件大小、APK SHA-256、源码与 GPL 说明。
- 不提供目录浏览、上传接口或可执行的服务端模板。

## 实现

复用已有 Python HTTPS 服务和 Let's Encrypt 证书，不再安装 Nginx/Caddy。后端新增三个只读 GET 路由：页面、APK、源码包。二进制文件从固定目录流式输出，禁止用 URL 选择任意文件。

下载请求最多同时 4 个，避免 76 MB APK 的慢下载占满激活 API 线程。超过限制返回 `503` 和 `Retry-After`。其他现有 API 行为不变。

## 源码与许可

由于 APK 公开分发且内置 GPL-3.0-or-later 的 sing-box/libbox，页面同时提供对应源码包。包内包含当前 Android 应用源码、构建说明、sing-box v1.13.19 源码及锁定的 Android 子模块；不包含签名密钥、服务器密密、激活码或构建缓存。

## 部署与验收

1. 在本地校验 APK 签名与 SHA-256，生成可审查的源码包。
2. 服务端更新前备份现有代码和数据库，上传两个只读文件并重启 HTTPS 服务。
3. 自测覆盖页面、非法路径、文件头和文件内容。
4. 从本机经公网 HTTPS 下载 APK，重新校验字节数、SHA-256 和 APK 签名。
5. 同时确认 `/v1/profile` 和 Hysteria 鉴权仍正常。
