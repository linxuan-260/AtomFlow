# AtomFlow Beta

**版本：v1.0.0-beta.2（Beta 测试版）**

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
├─ VERSION                   # 1.0.0-beta.2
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

### 1. 准备配置（不要提交到 Git）

```powershell
Copy-Item config.example.json config.json
# 编辑 config.json，填写你自己的服务器地址、端口、用户名、远程目录与计算节点列表
```

`config.json`、`tasks.json`、日志、`webui/data/`、`%USERPROFILE%\.hf_assistant\` 已被 `.gitignore` 忽略；**请勿将真实服务器地址、账号、密码、主机指纹或个人路径提交到公开仓库**。

### 2. 环境依赖

- Windows 10/11，Windows PowerShell 5.1
- Python 3.10+（Web UI 依赖见 `webui/requirements.txt`）
- PowerShell 模块 Posh-SSH（提供 `Renci.SshNet.dll`）用于 SSH/SFTP
- 桌面端另需 `desktop/requirements-desktop.txt` 与 Microsoft Edge WebView2 Runtime

```powershell
pip install -r webui/requirements.txt
Install-Module Posh-SSH -Scope CurrentUser   # 如尚未安装
```

### 3. 启动方式

- **Web UI**：双击 `webui\start.bat`，或 `python webui\run_webui.py`，浏览器访问 `http://127.0.0.1:8765/`。
- **桌面版**：`powershell -ExecutionPolicy Bypass -File desktop\build.ps1` 打包并安装到 `%LOCALAPPDATA%\Programs\AtomFlow\`，创建桌面与开始菜单快捷方式。
- 首次启动进入登录界面：填写服务器 SSH 信息 → 首次连接核对并确认主机指纹 → 登录成功后按向导配置个人工作空间。

### 4. 自动登录与离线模式

- 登录界面支持“记住密码（DPAPI）”“自动登录”；自动登录仅在凭据与主机指纹均已信任且验证连接成功时直接进入主界面。
- 离线进入：仅可查看本地历史任务与计算结果，不访问远端。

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

- 当前版本为 `v1.0.0-beta.2`，接口、界面与配置格式可能在后续版本调整。
- 问题反馈请通过仓库 Issues 提交，请勿在 Issue 中粘贴真实服务器地址、账号、密码、主机指纹或科研数据。

## Beta 2 组内验收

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
