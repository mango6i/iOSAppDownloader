# iOS App Downloader

<p align="center">
  <a href="https://mango6i.github.io/iOSAppDownloader/?lang=en"><kbd>English</kbd></a>
  &nbsp;|&nbsp;
  <a href="https://mango6i.github.io/iOSAppDownloader/?lang=zh"><kbd>中文</kbd></a>
</p>

<p>
  <strong><font color="#d00000" size="5">本软件以开源并且免费，切勿上当受骗！！！</font></strong><br>
  <strong><font color="#d00000" size="4">本软件从未收集用户账号密码，代码公开透明！！！</font></strong>
</p>

一个简单易用的 Windows iOS 旧版应用下载工具。它可以搜索 App Store 应用、查看历史版本，并将指定版本下载为 IPA 文件，方便后续使用爱思助手、iMazing 等工具安装。

## 功能

- Apple ID 邮箱 / 手机号登录，支持双重认证验证码（内置官方 ipatool v2.8.1）
- 登录自动尝试系统代理、本机代理端口和直连，不要求手动切换节点
- 账号会话只在本次运行期间有效，注销、退出或下次启动都会清理
- 历史版本支持“官方版本列表”和“免登录查询”两种方式
- 下载队列支持最多同时下载 10 个任务
- 每个任务独立显示大小、速度、进度、用时和剩余时间
- 下载完成后可直接打开保存文件夹
- 设置中支持“跟随系统 / 简体中文 / English”，跟随系统时会自动读取 Windows 系统语言

## 使用说明

1. 双击 `iOSAppDownloader_v1.0.9.exe`。
2. 点击右上角设置按钮，登录 Apple ID；如果账号启用了双重认证，在验证码框输入 6 位验证码。
3. 在“APP搜索”中输入应用名称并搜索，双击应用进入“历史版本”。
4. 选择“官方版本列表”或“免登录查询”，勾选需要的版本后加入下载队列。
5. 下载完成后，点击任务中的“打开”或使用设置页的“打开”按钮查看 IPA 文件。

**如果登录失败，请自行开代理（VPN），本软件不提供。**

选择中国区以外的区域时，软件会提示需要拥有对应区域 App Store 权限的 Apple ID。没有对应区域账号时，免登录查询仍可用于查看资料，但官方版本获取和下载可能无法完成。

## 软件截图

以下为软件实际界面截图。截图中的账号、下载路径均为公开示例信息，不涉及用户隐私。

### 应用搜索

![应用搜索](images/01-search.png)

### 历史版本

![历史版本](images/02-history.png)

### 下载队列

![下载队列](images/03-downloads.png)

### Apple ID 设置

![Apple ID 设置](images/04-settings.png)

## 发布说明

仓库提供项目源码，Windows 成品统一放在右侧的 GitHub Releases 中：

- `iOSAppDownloader_v版本号.exe`：Releases 中的开箱即用 Windows 成品
- `ios_old_app_downloader.py`：主程序源码
- `ios_old_app_downloader.spec`、`appstore.ico`：打包配置与图标；版本号和 EXE 文件属性会从主程序自动生成
- `requirements.txt`：Python 构建依赖
- `engine_adapter.py`：官方引擎的接口适配、独立会话与进程取消
- `build_engine.py`、`ipatool/compat/`：基于官方 2.8.1 源码可复现构建，补齐程序私有 Apple 根证书、共享区域映射和安全区域元数据；不安装系统证书、不关闭 HTTPS 校验
- `ipatool/majd/`：官方 ipatool v2.8.1 许可与校验说明；构建前由 `prepare_engine.py` 从官方准备组件，EXE 成品已内置
- `docs/releases/`：仅保留当前版本发布说明；历史变更统一查看 `CHANGELOG.md` 或 Git 历史
- `docs/PROJECT_AUDIT.md`：当前代码检查范围、修复项和验证限制

普通用户直接从 Releases 下载最新版 EXE；开发者可以查看源码并按自己的环境重新打包。

### 修改语言和首页提示

中英文界面文案集中在 `ios_old_app_downloader.py` 顶部的 `TRANSLATIONS` 字典；首页“请先登录”弹窗在 `startup_login_message()` 中修改。默认“跟随系统”会按 Windows/Qt 系统区域自动选择中文或 English，设置中手动选择后立即生效。

## 接口来源

本软件的 Apple ID 登录、版本列表和 IPA 下载能力基于 [majd/ipatool v2.8.1](https://github.com/majd/ipatool/releases/tag/v2.8.1) 的 Windows 兼容构建：将官方 Apple 根证书固定到认证进程内部，解决证书下载 HTTP 403；加入共享区域映射及安全区域元数据，修复已知商店区域发现失败并同步登录后的搜索区域。没有浏览器登录，不修改系统证书，也不使用第三方签名服务器或之前弃用的独立 Python 认证方案。

当前版本为 **v1.0.9**。升级到新版认证及本地 Anisette 配置，支持登录准备进度、手机号账号、官方版本列表和版本号补全、指定历史版本下载；暂不开放 macOS/tvOS/watchOS/visionOS 或 MCP 服务。

每次运行使用独立账号目录与随机加密口令，退出后删除账号凭据及 Cookie；非敏感运行组件缓存单独保留。Apple 是否要求双重认证、是否向手机推送由 Apple 决定，软件不能强制其每次发通知。首次认证如缺少运行组件，官方引擎会自动下载并校验，可能耗时较长。

源码运行 / 构建：先 `pip install -r requirements.txt`，再 `python prepare_engine.py`（校验并构建固定上游源码和私有证书兼容修复；构建工具只用于临时目录，已有正确组件则不重复构建）。开发验证：`python -m unittest test_engine_adapter -v`；打包：`pyinstaller --clean --noconfirm ios_old_app_downloader.spec`。成品支持离线检查：`iOSAppDownloader_v1.0.9.exe --self-test 检查报告.json`，不使用账号、不发起登录或购买。建议使用独立 Python 环境，避免系统升级后残留不兼容的 Qt 扩展。普通用户无需 Python、Go 或手动安装证书。
