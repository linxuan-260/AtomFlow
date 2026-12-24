# AtomFlow Desktop（Beta）

AtomFlow Windows 桌面端：PyWebView（WebView2）独立窗口 + 系统托盘，自动启动本地 FastAPI 后端（仅 `127.0.0.1`），通过 `launcher.py` 打包为 PyInstaller onedir 应用。

## 功能

- 独立登录界面（服务器/端口/用户名/密码、记住密码 DPAPI、自动登录、SSH 跳板机、首次连接主机指纹确认、离线进入）；
- 多服务器配置管理与左下角账户入口（切换服务器、清除凭据/指纹、注销登录）；
- 个人工作空间向导与多工作空间切换；
- 通用计算任务管理（本地上传/模板/atomflow.json/SFTP 结果文件浏览器/标准计算包与 GitHub 可选）；
- 后台任务异常监视（每 30 秒检查，系统通知同一次异常只通知一次；未登录/离线时不轮询远端任务）；
- 窗口位置/大小与最大化状态记忆。

## 安装（最终用户）

下载 `AtomFlow-Setup-1.0.0-beta.2.exe` 双击安装即可，安装到 `%LOCALAPPDATA%\Programs\AtomFlow`，无需管理员权限，无需安装 Python、pip、Git、Posh-SSH 或 WebView2 Runtime（缺 WebView2 时自动回退系统浏览器）。

- 安装包内自带 PyInstaller Python 运行时、SSH 组件（`runtime/ssh/Posh-SSH/4.0.0`）及 `hf.ps1` / `_hfssh.cs` / `config.example.json`；
- 不修改系统 PATH、不安装系统 Python、不影响已有 Python/Anaconda；
- 首次安装缺少 `config.json` 时生成占位模板；升级安装不覆盖既有 `config.json`；
- 卸载只移除程序文件与快捷方式，保留 `config.json`、`%USERPROFILE%\.hf_assistant\`（配置/凭据/工作空间）与本地结果/历史数据。

## 开发依赖与构建（从源码）

```powershell
pip install -r requirements-desktop.txt
```

另需：Windows 10/11、Python 3.10+（仅开发构建使用）、PowerShell 模块 Posh-SSH（仅开发机源码运行；安装版使用随包组件）。

```powershell
powershell -ExecutionPolicy Bypass -File ./build.ps1            # PyInstaller 构建并部署到 LOCALAPPDATA
powershell -ExecutionPolicy Bypass -File ./build_installer.ps1  # 生成 dist\AtomFlow-Setup-<版本>.exe
```

- `build_installer.ps1` 使用 PyInstaller 产物 + 根目录运行脚本 + `desktop/vendor/ssh` 组装独立安装目录，使用 Windows 自带 .NET `csc.exe` 编译安装器与卸载器，无需安装 Inno Setup。
- 安装器静默参数（用于测试/运维）：`/S` 静默安装、`/DIR=<绝对路径>` 指定目录；卸载器：`Uninstall.exe /S`。
- 开发调试：`python launcher.py`（或 `python launcher.py --smoke 14`、`--self-test`、`--browser`、`--no-tray`）。
- 应用运行需要读取根目录的 `config.json`、`hf.ps1`、`_hfssh.cs` 等运行文件；安装版放在同一安装目录，源码版按 `HF_ASSISTANT_HOME` → `%USERPROFILE%\.hf_assistant\home.txt` → 相邻目录顺序定位。请勿将 `config.json`、日志或凭据提交到 Git。

## 打包配置

`AtomFlow.spec`（PyInstaller）：入口 `launcher.py`，收集前端静态资源、PowerShell 脚本、`workspace_fs.py` 数据文件、pywebview/pystray/uvicorn 依赖，排除 tkinter/numpy 等无关库。`desktop/build.ps1` 自动运行 `--self-test` 验证本地服务与 `/api/meta`。

## 隐私与安全

- 仓库不包含真实服务器地址、凭据、主机指纹、个人目录或科研数据；配置与凭据保存在本机用户目录，不随应用或源码分发。
- 密码仅经 DPAPI 加密；主机指纹按服务器独立校验，变化时拒绝连接；接口不向浏览器返回密码。
- 内测版本关闭远程删除与共享账户远程终止任务功能；不自动重启、抢占或终止已有任务。
- 共享 Linux 账户模式仅提供应用层防误操作，无法保证成员间的安全隔离。
