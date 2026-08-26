# Android / Windows 客户端字体更新设计

## 状态

用户已取消此前的客户端视觉重设计。Android 与 Windows 保持当前布局、颜色、圆角、头像、颜文字、连接动画、信息顺序和交互行为；本轮只更新字体。

## 字体方案

- 不使用 Spotify 专属字体 Spotify Mix。
- 拉丁字母、数字和支持的标点使用 Manrope，视觉接近 Spotify 的现代无衬线风格。
- 中文继续使用平台原生字体：Android 使用系统中文无衬线字体；Windows 使用 PingFang SC、Microsoft YaHei UI、Microsoft YaHei 和系统无衬线回退。
- Manrope 随客户端离线打包，不访问 Google Fonts 或其他字体 CDN。
- 使用正常字距，不因更换字体修改现有字号、行高、组件尺寸或间距。

## 平台实现边界

### Windows

- 在现有全局字体栈前加入打包的 Manrope。
- 保留当前中文回退顺序。
- 不修改 `main.ts` 的 DOM 结构、文案、状态映射或交互。

### Android

- 将 Manrope 字体资源加入应用，并在现有 Material 主题中仅应用到拉丁字母和数字。
- 中文必须继续由系统中文字体渲染，不能因缺少中文字形显示方框或错误回退。
- 不修改 `HomeScreen.kt` 的组件结构、状态逻辑或动效。

## 授权与产物

- 随安装包保留 Manrope 的开源许可证文本。
- Windows 安装包与 Android APK 均必须离线包含所需字体资源。
- 不复用 `backend/static/admin/manrope-latin.woff2` 作为移动端或桌面端的唯一源文件；客户端使用与各自运行时和打包格式匹配的字体文件。

## 明确不做

- 不调整客户端 UI、配色、圆角、卡片、按钮或窗口尺寸。
- 不添加像素服务器动画、吉祥物或新的视觉组件。
- 不修改账号、激活、VPN Core、Rule/Global、应用分流、托盘或后端接口。
- 不增加字体切换设置或主题系统。

## 验收标准

1. Android 与 Windows 截图除字体外，与更新前布局和内容一致。
2. 英文标题、账号、节点、协议、数字指标和流量数值使用 Manrope。
3. 中文无缺字、方框、截断、重叠或异常字距。
4. 客户端断网启动时字体仍正常显示，不请求字体 CDN。
5. Android 构建、Windows 前端构建与现有测试全部通过。
6. 安装包或许可清单包含 Manrope 许可证。
