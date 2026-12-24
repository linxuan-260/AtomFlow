# AtomFlow Desktop（Beta）

AtomFlow Windows 桌面端：PyWebView（WebView2）独立窗口 + 系统托盘，自动启动本地 FastAPI 后端（仅 `127.0.0.1`），通过 `launcher.py` 打包为 PyInstaller onedir 应用。

## 功能

- 独立登录界面（服务器/端口/用户名/密码、记住密码 DPAPI、自动登录、SSH 跳板机、首次连接主机指纹确认、离线进入）；
- 多服务器配置管理与左下角账户入口（切换服务器、清除凭据/指纹、注销登录）；
- 个人工作空间向导与多工作空间切换；
- 通用计算任务管理（本地上传/模板/atomflow.json/SFTP 结果文件浏览器/标准计算包与 GitHub 可选）；
- 后台任务异常监视（每 30 秒检查，系统通知同一次异常只通知一次；未登录/离线时不轮询远端任务）；
- 窗口位置/大小与最大化状态记忆。

## 依赖

```powershell
pip install -r requirements-desktop.txt
```

另需：Windows 10/11、Python 3.10+、WebView2 Runtime（Win11 一般自带）、PowerShell 模块 Posh-SSH（SSH/SFTP 所需 `Renci.SshNet.dll`）。

## 打包与安装

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

- `build.ps1` 生成图标 → PyInstaller 打包 → 部署到 `%LOCALAPPDATA%\Programs\AtomFlow\`（安装目录默认使用英文/通用名，避免中文路径带来的低完整性权限问题）→ 创建桌面与开始菜单快捷方式 → `--self-test` 自检。
- 开发调试：`python launcher.py`（或 `python launcher.py --smoke 14`、`--self-test`、`--browser`、`--no-tray`）。
- 应用运行需要读取根目录的 `config.json`、`hf.ps1`、`_hfssh.cs` 等运行文件；`launcher.py` 按 `HF_ASSISTANT_HOME` 环境变量 → `%USERPROFILE%\.hf_assistant\home.txt` 指向路径 → 可执行文件/源码相邻目录 → 默认目录顺序定位。请勿将 `config.json`、日志或凭据提交到 Git。

## 打包配置

`AtomFlow.spec`（PyInstaller）：入口 `launcher.py`，收集前端静态资源、PowerShell 脚本、`workspace_fs.py` 数据文件、pywebview/pystray/uvicorn 依赖，排除 tkinter/numpy 等无关库。`desktop/build.ps1` 自动运行 `--self-test` 验证本地服务与 `/api/meta`。

## 隐私与安全

- 仓库不包含真实服务器地址、凭据、主机指纹、个人目录或科研数据；配置与凭据保存在本机用户目录，不随应用或源码分发。
- 密码仅经 DPAPI 加密；主机指纹按服务器独立校验，变化时拒绝连接；接口不向浏览器返回密码。
- 内测版本关闭远程删除与共享账户远程终止任务功能；不自动重启、抢占或终止已有任务。
- 共享 Linux 账户模式仅提供应用层防误操作，无法保证成员间的安全隔离。
