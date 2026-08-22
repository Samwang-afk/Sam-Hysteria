# Windows 启动入口错误修复设计

## 问题与根因

Windows `0.1.0` 在启动 UI 前提示找不到 `TaskDialogIndirect`。发布版 EXE 静态导入了该函数，但自定义 release manifest 只保留 `requireAdministrator`，覆盖 Tauri 默认 manifest 时遗漏了 `Microsoft.Windows.Common-Controls` v6 依赖。Windows 因此绑定到不提供该函数的 Common Controls v5。

## 修复范围

仅修改 `windows-client/src-tauri/manifest.xml`：保留现有管理员权限声明，并补回 Tauri 标准的 `Microsoft.Windows.Common-Controls` `6.0.0.0` 依赖（`processorArchitecture="*"`、`publicKeyToken="6595b64144ccf1df"`、`language="*"`）。客户端业务逻辑、界面、托盘、VPN 配置、Cargo 功能和后端均不改动。

不采用以下方案：

- 禁用 Tauri 的 `common-controls-v6`，因为会扩大 Cargo 功能与托盘行为的变更范围。
- 移除管理员权限 manifest，因为 TUN 仍需要提权。
- 让用户下载 DLL 或重装 WebView2，因为它们没有解决 manifest 绑定错误。

## 验证与发布

1. 重建前端、Rust 测试和 NSIS 安装包。
2. 从 release EXE 提取嵌入式 manifest，确认同时包含 `requireAdministrator` 与 `Microsoft.Windows.Common-Controls` v6。
3. 启动 release EXE，确认经过 UAC 后进入主窗口，不再出现入口错误。
4. 将版本提升为 `0.1.1`，生成并核对 SHA-256。
5. 创建新的 GitHub prerelease `windows-v0.1.1`，不覆盖 `0.1.0`；更新公开下载页指向新安装包。

支持口径维持 Windows 10/11 x64。安装包仍未签名，因此 SmartScreen 提示不在本次修复范围内。

## 成功标准

- 新 EXE 不再因 `TaskDialogIndirect` 在进入 `main` 前失败。
- 管理员权限、系统托盘、Rule/Global 模式和既有测试保持有效。
- GitHub 安装包与校验文件可公开下载，下载页不再指向有缺陷的 `0.1.0`。
