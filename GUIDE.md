# AtomFlow Beta

**版本：v1.0.0-beta.3（Beta 测试版）**

AtomFlow 是一个通用科研计算任务管理工具：支持 Windows 桌面应用与本地 Web UI，通过 SSH/SFTP 管理远程集群上的个人工作空间、计算任务、资源监控与结果归档。本 Beta 版本面向课题组/个人自建集群场景，默认只监听本机回环地址 `127.0.0.1:8765`。

## 功能概览

- **个人工作空间（多用户共享账户适配）**：首次登录后配置个人目录（家目录或共享数据目录下的子目录），生成唯一个人 UUID；任务目录 `个人目录/AtomFlow/runs/<任务名>_<时间戳>_<UUID8>/`，自动写入 `.atomflow-task.json` 元数据；支持换机关联已有工作空间。
- **任务归属与资源监控**：任务运行判定使用 PID + 进程启动时间 + 工作目录；节点进程显示归属（我的任务 / 其他任务 / 未识别任务）；全局资源视图不读取其他成员科研文件。
- **通用计算任务管理**：
  - 本地上传：本地文件夹、ZIP 压缩包、自定义 Shell 脚本；
  - 可选 `atomflow.json` 任务描述规范，由图形界面自动生成并可编辑；
  - 内置模板：VASP、GPUMD、NEP、ShengBTE、Python、自定义程序/Shell；
  - 基于文件组合自动识别计算软件，可手动修改模板；
  - 上传、识别、预检查阶段不执行任何上传包内脚本；提交前向用户展示运行命令并要求显式确认；GPU 被占用时需额外确认。
- **SFTP 远程结果文件浏览器**：只读浏览当前工作空间任务目录，支持多选、目录递归下载、文件/目录大小统计、推荐产物、自定义 glob/正则匹配规则；本地下载与 GitHub 上传分离，POTCAR、凭据、密钥等受限制文件自动排除于 GitHub 上传。
- **标准计算包与 GitHub 同步（可选）**：保留 `scripts/*.zip` 标准计算包、`start.sh`、`report.tar.gz` 归档与同步流程；GitHub 完全可选，未安装 Git/未配置仓库时仍可使用本地上传、模板、SFTP 结果浏览与下载。
- **安全与隐私**：密码仅通过 Windows DPAPI（Export-Clixml）加密保存；每台服务器/跳板机独立保存并校验 SSH 主机指纹，首次连接需人工确认；配置与凭据保存在本机 `%USERPROFILE%\.hf_assistant\`，不写入仓库；支持离线浏览本地历史结果；内测版关闭远程删除与共享账户远程终止任务功能。

## 目录结构

```
AtomFlow/
├─ README.md                 # 本文件
├─ VERSION                   # 1.0.0-beta.3
├─ config.example.json       # 配置模板（复制为 config.json 后填写，自行保留）
├─ hf.ps1 / hf.cmd           # PowerShell 命令行助手（标准计算包、登录、同步等）
├─ _hfssh.cs                 # SSH.NET + 主机指纹校验 + SFTP 工具类
├─ webui/                    # FastAPI 后端 + Vue3/Element Plus/ECharts 离线前端
│  ├─ backend/               # 认证、服务器配置、个人工作空间、任务、上传、结果浏览器
│  ├─ frontend/              # 本地化静态前端与 vendor 第三方库
│  ├─ run_webui.py / start.bat
│  └─ requirements.txt
└─ desktop/                  # AtomFlow Windows 桌面端（PyWebView + PyInstaller）
   ├─ launcher.py / AtomFlow.spec / build.ps1
   ├─ assets/                # 应用图标
   └─ requirements-desktop.txt
```

## 快速开始

### 1. 安装桌面版（推荐）

从 [Releases](https://github.com/linxuan-260/AtomFlow/releases/tag/v1.0.0-beta.3) 下载 **`AtomFlow-Setup-1.0.0-beta.3.exe`** 并双击安装。安装程序仅写入当前用户目录（默认 `%LOCALAPPDATA%\Programs\AtomFlow`），创建桌面/开始菜单快捷方式与卸载入口，不请求管理员权限。

- 自带 PyInstaller 打包的 Python 运行时与 SSH 组件（`runtime/ssh` 中随包携带 Posh-SSH / SSH.NET），**不需要** Python、pip、Git、PowerShell Posh-SSH 模块。
- 不安装系统级 Python，不覆盖或修改电脑已有 Python / Anaconda，不修改 PATH。
- 首次安装若没有 `config.json` 会从 `config.example.json` 生成占位配置；已有 `config.json`、`%USERPROFILE%\.hf_assistant\` 中的服务器配置、DPAPI 凭据、主机指纹、个人工作空间、历史任务和本地计算结果在升级/卸载时均保留。卸载只移除程序文件与快捷方式。
- 缺少 WebView2 时自动回退系统浏览器入口。
- 打开软件后在登录界面填写服务器地址/端口/用户名/密码，首次连接核对主机指纹并按向导配置个人目录与允许的计算节点；无需手动编辑 `config.json`。

### 2. 从源码运行 / 开发构建（可选）

需要 Windows 10/11、PowerShell 5.1、Python 3.10+、WebView2 Runtime、Posh-SSH 模块。

```powershell
Copy-Item config.example.json config.json   # 首次配置；勿提交真实服务器地址/凭据
Install-Module Posh-SSH -Scope CurrentUser
python -m pip install -r ./desktop/requirements-desktop.txt
powershell -NoProfile -ExecutionPolicy Bypass -File ./desktop/build.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File ./desktop/build_installer.ps1   # 重新生成 Setup.exe
```

`config.json`、`tasks.json`、日志、`webui/data/`、`%USERPROFILE%\.hf_assistant\` 已被 `.gitignore` 忽略；**请勿将真实服务器地址、账号、密码、主机指纹或个人路径提交到公开仓库**。

### 3. 启动方式

- **桌面版**：运行安装后的 `AtomFlow.exe`（桌面/开始菜单快捷方式），或使用 `desktop/build.ps1` 部署到 `%LOCALAPPDATA%\Programs\AtomFlow\`。
- **Web UI（开发）**：双击 `webui\start.bat`，或 `python webui/run_webui.py`，访问 `http://127.0.0.1:8765/`。
- 首次启动进入登录界面：填写服务器 SSH 信息 → 核对并确认首次连接的主机指纹 → 登录成功后按向导配置个人工作空间。

### 4. 自动登录与离线模式

- 登录界面支持“记住密码（DPAPI）”“自动登录”；自动登录仅在凭据与主机指纹均已信任且验证连接成功时直接进入主界面。
- 离线进入：仅可查看本地历史任务与计算结果，不访问远端。

## 结果下载与 GitHub 推送

- **任意格式输出文件**：任务卡片「下载 / 推送结果…」打开 SFTP 结果浏览器，可浏览任意后缀的远程输出文件/目录并多选、按规则匹配或选择推荐项；本地下载保留目录结构，不要求 `report.tar.gz`。
- **上传 GitHub**。在结果浏览器选择文件，点击「预览 GitHub 上传」，也可勾选下载后预览。检查允许列表与排除原因，核对内容后勾选确认才会推送。
- **已有报告**。单独选中一个不超过 5 MiB 的 `.tar.gz` 或 `.tgz` 文件。预览会临时下载并检查包内路径，确认时重新校验内容是否变化。通过后以 `report.tar.gz` 保存原始字节。与其他文件混选时会排除压缩包。文件名检查无法识别正文中的敏感信息。
- **标准计算包**：计算结果页「拉取结果」旁有「拉取后同时推送 GitHub」选项，默认不勾选；不勾选时只下载本地，推送由你显式选择。
- **安全检查**：POTCAR、凭据、密钥、匹配排除规则的文件以及嵌套归档（zip/tar/tgz/tar.gz/7z/rar）和超过 5 MiB 的报告不会上传；GitHub 为可选功能，未配置仓库/未安装 Git 时仍可使用本地下载与浏览。

### GitHub 仓库上传目录（适配不同人的仓库结构）

- 不同成员的 GitHub 仓库目录结构不同，AtomFlow 不再假设报告一定放在根目录的 `计算结果/`。
- 在「GitHub 同步」页可直接编辑并保存当前服务器的 **上传目录（仓库内路径）**；也可在「服务器配置管理 → 编辑」中修改同一字段。
- 支持例如 `results`、`archive/results`、`A/B/计算结果`；留空、`.` 或 `/` 表示直接上传到仓库根目录。每个服务器配置独立保存：已有旧配置保留原上传目录（默认 `计算结果` 兼容旧仓库），新建配置默认 `results`。
- 推送路径为 `<上传目录>/<任务名>/<时间>/report.tar.gz`（同时写 `metadata.json`）；若目标目录已有不同结果，会拒绝覆盖并提示，不会破坏已有文件。
- 标准计算包批量同步与 SFTP 结果浏览器发布都使用该配置；GitHub 仍为可选功能。

## 从 GitHub 提交不同格式的计算包

打开「标准计算包（GitHub，可选）」，按仓库路径选择 `scripts/` 下的 ZIP，点击「提交任务」。AtomFlow 从本机 Git 缓存读取列表所示的提交版本，打开配置窗口，不执行脚本。同步失败时请先核对缓存版本。

- 有 `atomflow.json` 时优先采用文件中的设置。旧包保留原有启动参数。无配置时列出 `.sh` 和 `.py` 脚本，选择候选项后请核对参数。找不到脚本时直接填写命令即可。
- 核对任务名、命令、CPU 核数和 GPU 块数（当前支持 0 或 1）。例如需要 full 参数时填 `bash start.sh full`。只运行可信的计算包。选择在线计算节点，点击「资源检查」，再核对命令并确认提交。修改参数后需重新检查。
- 可勾选在本机记住设置。成功提交后，按服务器配置、仓库、分支和文件路径保存任务名、命令与 CPU/GPU 数量。命令以明文保存在本机，请勿包含凭据。ZIP 内容变化后不自动套用旧配置。每次仍需选择节点并确认。
- ZIP 按本地上传的规则校验。与包同名的单层外目录或包含配置的单层外目录会被展开。无效配置请修正后重新打包。导入后的草稿独立于本地上传草稿，提交使用已预览的副本。

## 通用任务与 atomflow.json

上传本地文件夹/ZIP/脚本后，AtomFlow 将根据文件组合识别软件并生成 `atomflow.json`，你可以在界面中修改任务名称、运行命令、资源需求、工作目录与预期产物。提交时必须核对运行命令并勾选确认；确认前不会执行上传包内任何脚本（含预检查脚本）。

示例（VASP）：

```json
{
  "schema": "atomflow.task.v1",
  "name": "vasp_demo",
  "type": "vasp",
  "program": "VASP",
  "command": "mpirun -np 20 vasp_std",
  "workdir": ".",
  "resources": {"cpu": 20, "gpu": 0, "memory_gb": 0},
  "expected_outputs": ["OUTCAR", "OSZICAR", "CONTCAR", "vasprun.xml", "report.tar.gz"],
  "files": {"restricted": [], "sync_exclude": ["POTCAR"]},
  "detection": {"method": "auto", "selectedType": "vasp", "reasons": ["检测到 VASP 文件"]}
}
```

## 隐私与安全说明

- 本仓库不包含任何真实服务器地址、账号、密码、主机指纹、个人目录或科研数据；示例配置仅使用占位符。
- 密码仅通过 DPAPI 加密保存于本机用户目录；配置与指纹按服务器独立保存；仓库中 `.gitignore` 已排除本地配置、日志、结果、报告与凭据。
- 共享 Linux 账户模式下，AtomFlow 仅提供应用层防误操作（路径校验、归属校验、确认前不执行脚本等），无法阻止拥有同一 SSH 账户权限的成员绕过应用直接访问文件。
- 内测版本关闭远程删除与共享账户远程终止任务功能；不会自动重启、抢占或终止已有任务。

## Beta 说明

- 当前版本为 `v1.0.0-beta.3`，接口、界面与配置格式可能在后续版本调整。
- 问题反馈请通过仓库 Issues 提交，请勿在 Issue 中粘贴真实服务器地址、账号、密码、主机指纹或科研数据。

## Beta 3 组内验收

本版保留个人工作空间。升级时请同时更新桌面程序、`_hfssh.cs` 和 `hf.ps1`，保留本机的服务器配置、凭据和历史记录。旧版任务不会自动补写退出码。

- **自定义任务**使用前台命令，例如 `bash run.sh`。AtomFlow 负责后台运行并写入 `atomflow_run.log` 和 `.atomflow-exit`。脚本如果自行后台化，请等待计算进程并传递退出码。退出码 0 仅表示命令正常结束，仍需核对推荐产物及科学收敛性。失联和缺少退出证据会分别显示无法连接和未知。
- **标准包**的已知入口及资源见 `webui/backend/package_plan.py`。桌面版支持旧版单层同名文件夹，Hf_check 使用 `bash run.sh quick`。未知包请用通用上传向导导入 ZIP，自行核对根目录、命令和 CPU/GPU。自定义模板以任务根目录为起点，如需要，请在确认命令中显式切换到子目录。当前仅支持 CPU 或单 GPU。共享警告无法锁定硬件，仍须遵守组内资源使用约定。
- **下载与发布**分离。`fetch` 只下载。结果浏览器按任务预览并发布所选文件。单独的批量同步操作扫描配置的 `resultDir` 下两级目录中的报告，和个人工作空间的下载目录可能不同。命令行 `hf.cmd sync` 需要 Python 3.10+。同步使用配置的 Git 仓库、独立临时索引及当前 Git 身份，不改动当前分支或用户暂存区。推送后核对远端提交。超过 5 MiB、包含受限文件名或常见嵌套归档、无法验证的报告将被拒绝。文件名筛查无法判断文件正文是否敏感，发布前请人工复核。

### 离线回归

在 Linux 或 WSL 中运行 `python3 -B -m unittest discover -s tests -v`，需要 Bash 和 Git。有相邻的 HfO2 仓库时会解压其历史计算包并执行 `bash -n`，缺少时仅跳过该集成用例。测试使用临时目录、模拟 SSH 返回值和本地裸仓库，不提交科研计算。

### Windows 放行前检查

1. 先用测试配置启动桌面版，确认工具栏、节点列表和历史任务能读取。断开网络、切换工作空间时不应弹出任务异常退出通知。
2. 在获准的测试节点用两个无科研数据的短脚本验证正常和非零退出。检查 PID、日志、退出码和重启应用后的状态。重复点击提交不能产生两个任务。
3. 检查已占用 GPU 的提醒并取消提交。核对同一账号下的其他计算进程也会触发提醒。
4. 用临时结果目录测试 SFTP 单文件、单文件夹及同名任务下载。确认下载时不会推送。使用专用测试仓库核对预览、上传范围和推送失败提示。

## 在远程目录运行 Python 后处理脚本

在「远程文件」中打开自己的工作目录，点击可信的 .py 文件旁的「运行」。选择在线计算节点，参数每行一个，例如与脚本同目录的 dump.xyz，也可填写计算节点能访问的绝对路径。无需添加引号，参数不会按 Shell 命令展开。检查预览中的目录、节点和命令后再确认。

脚本使用计算节点环境中的 python3 后台运行，工作目录为当前远程目录。仅适合允许直接运行的 CPU 后处理，默认隐藏 CUDA 设备。脚本拥有当前服务器账号的权限，可能修改已有文件。关闭窗口不会停止脚本。

点击「刷新日志」查看最近 8 KiB 输出。重新打开时，刷新目录，点击对应 atomflow-*.log 旁的「日志」，选择原节点查看。exit=0 表示进程正常退出，仍应核对脚本输出。未收到启动确认时先检查日志，避免重复运行。刷新目录后可下载结果。此类运行暂不进入任务列表。

## 精简监控（beta.4 开发分支）

登录后点击「精简监控」，无需导入计算包。开启自动刷新后，该页在前台每 30 秒尝试更新，也可手动刷新。实际耗时受网络和节点响应影响，尚未在真实集群测速。

- **自动识别**通过 Slurm 的 sinfo 查询集群资源，squeue 只查当前账号。剩余时限是作业可用的剩余时间，不能据此判断计算进度。这里不提交或取消作业。
- **直连 SSH**适合查看绕过调度器启动的计算。自动模式找不到 Slurm 或查询失败时也会尝试此方式。管理节点需能免交互登录已配置的计算节点，并信任其主机密钥。未响应节点上的进程无法统计。
- **账号范围**包括共享该账号的其他人。SSH 视图按节点、进程组、程序和目录名合并常见计算程序及高 CPU 进程，可能漏掉低占用程序。进程组数和作业数不能直接比较。

总览先显示节点，再更新任务。自动刷新最多复用 5 分钟已结束任务的目录探测结果，手动刷新会重新探测。旧版启动脚本提前返回 0 时，若任务目录、启动时间和后台进程吻合，计算任务页会保留原退出码并显示运行状态。该判断覆盖 GPUMD、NEP、常见 VASP 程序和 start.sh worker，不能保证识别任意自定义脚本。
