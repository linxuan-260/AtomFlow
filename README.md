<div align="center">
  <img src="desktop/assets/app.png" width="88" alt="AtomFlow 图标">
  <h1>AtomFlow</h1>
  <p><strong>在 Windows 桌面上管理 Linux 集群里的科研计算</strong></p>
  <p>v1.0.0-beta.2 · Windows 10 / 11 · SSH / SFTP</p>
  <p>
    <a href="#快速开始">快速开始</a> ·
    <a href="GUIDE.md">完整使用指南</a> ·
    <a href="examples/self-check/README.md">示例任务</a> ·
    <a href="https://github.com/linxuan-260/AtomFlow/issues">问题反馈</a>
  </p>
</div>

准备好输入文件后，你可以在 AtomFlow 里查看哪台节点有空、上传计算目录、确认运行命令，再把需要的结果下载回电脑。**日常提交和下载无需安装 Git，也无需手动登录每个节点。**

![AtomFlow 总览，左侧显示节点负载，右侧显示运行中的任务、预估剩余时间和 GPU 状态](docs/overview.png)

*上图来自内置模拟模式，展示的是示例任务和资源数据。*

## 从一次计算开始

| 你想做什么 | 在 AtomFlow 里怎么做 |
| --- | --- |
| 找一台合适的节点 | 对比 CPU 负载、可用内存、GPU 占用和显存。提交前若检测到 GPU 已有计算进程，会再次提醒。 |
| 提交已有的输入文件 | 选择文件夹、ZIP 或 Shell 脚本。核对自动识别的模板、启动命令和资源需求，确认后提交。 |
| 晚上关掉电脑 | 已启动的自定义任务在远端后台运行。重新连接后可继续查看同一任务的日志和状态。 |
| 排查异常退出 | 查看退出码和最近的日志。可以关闭本次提醒，也可以批量隐藏或恢复本机任务卡片。 |
| 只取回需要的结果 | 用 SFTP 浏览任务目录，勾选文件或文件夹下载。需要同步到 GitHub 时，再单独预览并确认。 |

> **下载结果与推送 GitHub**：SFTP 结果浏览器支持任意后缀的输出文件/目录（不限于 `report.tar.gz`）。勾选「下载后同时推送到 GitHub」后，本地下载完成会自动进入 GitHub 上传预览，仍需你核对并点击确认才会推送；也可只下载或只预览。标准计算包「拉取结果」旁也提供「拉取后同时推送 GitHub」选项。GitHub 上传会自动排除 POTCAR、凭据、密钥等受限制文件，并拒绝嵌套归档或超过 5 MiB 的报告；若其他成员使用自己的计算流程与输出格式，直接通过任务卡片的「下载 / 推送结果…」进入 SFTP 文件浏览器选择其实际输出文件即可。**GitHub 仓库结构可配置**：在「GitHub 同步」页或服务器配置管理中设置「GitHub 上传目录」（仓库内路径，例如 `results`、`archive/计算结果` 或留空/`/` 表示仓库根目录；每个服务器配置独立保存；旧配置保留原上传目录（默认 `计算结果`），新配置默认 `results`），推送路径为 `<上传目录>/<任务名>/<时间>/report.tar.gz`，不会覆盖目标目录中已有不同结果。

内置 **VASP、GPUMD、NEP、ShengBTE、Python 和自定义 Shell** 模板。GPUMD 和 VASP 任务可根据日志估算进度，其他程序也可以通过脚本接入。计算软件及其运行环境需要在集群上提前准备好。

## 适合你的集群吗？

AtomFlow 面向允许直接在计算节点运行任务的课题组集群。登录节点应支持 SSH、SFTP 和 Python 3，能通过 SSH 免密访问获准使用的计算节点，并与它们共享工作目录。

如果学校要求通过 Slurm 或 PBS 排队，请遵守集群的提交规则。当前版本直接在指定节点启动命令，**不会排队或预留资源**。节点负载和 GPU 占用仅反映查询时的情况。

## 快速开始

### 1. 安装 Windows 桌面版（推荐：双击安装）

从 [Releases](https://github.com/linxuan-260/AtomFlow/releases/tag/v1.0.0-beta.2) 下载 **`AtomFlow-Setup-1.0.0-beta.2.exe`**，双击运行，按向导完成安装。安装到当前用户目录（默认 `%LOCALAPPDATA%\Programs\AtomFlow`），无需管理员权限，自动创建桌面与开始菜单快捷方式。

- **自带独立运行环境**：安装包内已包含 Python 运行时（PyInstaller 封装）与 SSH 组件（Posh-SSH / SSH.NET），不需要安装 Python、pip、Git 或 PowerShell 模块。
- **不修改系统环境**：不会安装系统级 Python，不覆盖或影响电脑上已有的 Python / Anaconda，不修改 PATH，也不修改已有 Python 环境。
- **保留个人数据**：首次安装仅在缺少 `config.json` 时生成占位配置；升级安装与卸载均保留 `config.json`、`%USERPROFILE%\.hf_assistant\`（服务器配置、DPAPI 凭据、主机指纹、个人工作空间）以及本地计算结果和历史记录；卸载只移除 AtomFlow 程序文件与快捷方式。
- **WebView2**：Windows 11 通常已自带 WebView2 Runtime；若缺失，AtomFlow 会自动回退到系统浏览器入口，不影响使用。
- 安装完成后打开 AtomFlow，在登录界面填写服务器地址、SSH 端口、用户名和密码；首次连接核对我们显示的主机指纹，然后按向导选择个人工作空间。计算节点白名单可在登录前的「服务器管理」或登录后的设置中编辑（也可在 `config.json` 的 `allowedNodes` 中填写）。

<details>
<summary>开发者：从源码运行 / 重新构建（可选）</summary>

需要 Windows 10/11、Windows PowerShell 5.1、Python 3.10+、Microsoft Edge WebView2 Runtime 与 Posh-SSH 模块（源码运行才需要；安装版用户无需安装）。

```powershell
if (-not (Test-Path .\config.json)) { Copy-Item .\config.example.json .\config.json }
notepad .\config.json
Install-Module Posh-SSH -Scope CurrentUser
python -m pip install -r ./desktop/requirements-desktop.txt
powershell -NoProfile -ExecutionPolicy Bypass -File ./desktop/build.ps1
# 生成一键安装程序（需要 .NET Framework 自带 csc.exe，无需安装 Inno Setup）：
powershell -NoProfile -ExecutionPolicy Bypass -File ./desktop/build_installer.ps1
```

安装包构建脚本会先运行 PyInstaller，再随包放入 `hf.ps1`、`_hfssh.cs`、`config.example.json` 与 `desktop/vendor/ssh` 中的 SSH 组件，输出 `desktop\dist\AtomFlow-Setup-<版本>.exe`。也可以使用[本地 Web 界面](webui/README.md)。

</details>

### 2. 连接服务器

打开 AtomFlow，向管理员核对首次连接时显示的 SSH 主机指纹，再按向导选择个人工作目录。每次提交都会创建独立的任务目录，同名任务也能分别查看。

### 3. 用 45 秒跑一次小测试

在「任务/计算包」中选择本地 ZIP，导入 [AFcheckOK.zip](examples/self-check/AFcheckOK.zip)。确认命令为 `bash run.sh`，资源为 **1 CPU、0 GPU**，选择获准使用的空闲计算节点提交。

完成后打开「浏览结果」，下载 `results/summary.csv`。第二行应为 `AFcheckOK,5050`。这就验证了从上传、执行到取回文件的完整流程。还可以继续测试[异常退出与重新连接](examples/self-check/README.md)。

## 数据与权限

- **本机凭据**：选择记住密码时，AtomFlow 使用 Windows DPAPI 加密保存。请勿公开个人配置、凭据、真实主机信息和科研数据。
- **共享账号**：个人工作空间通过 UUID 区分任务归属，无法提供 Linux 账号级权限隔离。当前内测版关闭远端删除和远端终止功能。
- **科研结果**：退出码 0 表示命令正常结束。计算是否收敛、输出是否完整，仍需结合具体软件和研究问题判断。

## 更多文档

[配置与使用指南](GUIDE.md) · [桌面版构建说明](desktop/README.md) · [Web 界面说明](webui/README.md) · [验收包说明](examples/self-check/README.md)

欢迎通过 [Issues](https://github.com/linxuan-260/AtomFlow/issues) 反馈问题。请附上版本号、操作步骤、预期结果和实际现象，分享截图或日志前记得隐去敏感信息。
