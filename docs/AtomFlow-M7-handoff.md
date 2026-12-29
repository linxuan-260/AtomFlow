# AtomFlow M7 · Windows 本地开发交接

**下一步是核对本地 M7 项目并做隔离验收。** 用户已在 Codex 桌面端打开 M7，尚未确认该目录是源码、源码压缩包解压目录还是便携程序。新会话不必重做 M0–M6，也不要把打开项目当作自动继承聊天或执行权限。

## 1. 先确认位置和版本

- 仓库 [linxuan-260/AtomFlow](https://github.com/linxuan-260/AtomFlow/tree/refactor/desktop-m7)，分支 `refactor/desktop-m7`。本交接对应的程序提交是 `a3c3214`，交接文档提交在它之后。不要误用 HfO2 仓库或 main。
- 在 Windows PowerShell 先检查以下信息。若远端 URL 含令牌，不要在回复中回显。

```powershell
Get-Location
Get-ChildItem -Force -Name
git rev-parse --show-toplevel
git status --short --branch
git log -1 --oneline
git remote get-url origin
```

- 源码根目录应包含 `desktop/build_m7.ps1`、`next`、`webui`。只有 EXE、_internal 和 runtime 的是便携程序。源码 ZIP 可能没有 .git。缺少 Git 仓库时，可在独立空目录克隆开发分支，保留原目录。
- 确认仓库归属后可用 `git fetch origin refactor/desktop-m7`、`git log -1 --oneline FETCH_HEAD` 对照远端。若正在正确分支且工作区干净，可用 `git merge --ff-only FETCH_HEAD`。有本地改动或分叉时先说明差异，不做强制同步。

## 2. 产品方向与沟通

面向不会 Linux 的科研新手，也保留熟练用户的精简监控。中文简洁交流，按需读文件，先说结果和风险。用户特别喜欢 Beta 4 的侧栏、主题、资源卡片和可视化占用条。M7 延续这套界面。新科研软件优先做声明式插件，避免把组内包名写死到核心。刷新要有反馈，真实提交需防连点、二次确认和明确结果。

## 3. 代码入口

| 范围 | 首选文件 |
|---|---|
| Windows 启动与独立打包 | desktop/launcher.py、desktop/AtomFlow.spec、desktop/build_m7.ps1 |
| 原版总览、账号、GitHub、远程文件 | webui/frontend/app.js、app.css，webui/backend/app.py、auth.py、profiles.py、ps_bridge.py |
| 新任务中心与提交确认 | webui/frontend/studio.js、webui/backend/studio_api.py |
| 通用任务与防重 | next/atomflow/core.py、adapters.py、next/dispatch.py |
| 插件与示例 | next/plugins.py、next/recipes/*.json、next/examples/python.json |
| SSH、日志、GPU、下载 | next/observer/bridge.py、query.ps1、worker.py、results.py，next/progress.py、transfers.py |

M7 在原桌面外壳中接入新核心。旧版「工作空间任务」「任务/计算包」「GitHub 同步」和新版「任务中心」是两套记录入口。新版结果下载到本机，尚未验证直接走旧版 GitHub 归档。M2–M6 的 Tk 预览不再是 M7 主界面。详见 [M7 使用说明](../next/M7.md)。

## 4. 已验证与待验收

- 用户本地已验证 M5 在 node11 提交 CPU 小任务 M5Smoke，M6 重读历史、退出码 0、日志和下载成功。无需重提。output.log 应有两行 M5_SMOKE_OK，work/input.txt 应有一行。
- M7 的 [Windows 构建](https://github.com/linxuan-260/AtomFlow/actions/runs/52457368166) 已通过，[便携包](https://github.com/linxuan-260/AtomFlow/actions/runs/52457368166/artifacts/18117764014) 可能需要登录或到期后重建。云端新套件 45 项通过，原版 43 项通过、1 跳过，前端 10 项通过。浏览器模拟验证过总览、主题切换和 GPUMD 预览。没有 M7 本机真实超算验收结论。
- 优先在隔离环境测试。Python 3.11、Node.js、Git for Windows。建议使用项目外的独立虚拟环境。在仓库根目录用以下命令，按需安装依赖。构建脚本会重建 desktop/dist/AtomFlow-M7，先确认该目录没有用户文件或运行中的程序。

```powershell
python -m pip install -r desktop/requirements-desktop.txt
python -B -m unittest discover -s next/tests
python -B -m unittest discover -s tests
node --test tests/submission_feedback.test.js
.\desktop\build_m7.ps1
```

构建脚本已在临时配置下运行模拟自检。产物为 `desktop/dist/AtomFlow-M7/AtomFlow-M7.exe` 和完整依赖目录。使用 M7 专用脚本，旧的 build.ps1 默认安装到原版位置。开发包未签名，不关闭 Windows 安全防护。

## 5. 本机接手顺序

1. 先报告实际工作目录、分支、相对远端差异和是否存在独立 M7 包。仅打开项目不能证明已经运行 M7。
2. 保留 Beta 4、M2、M4、M5、M6 和用户修改。M7 自带运行库，但默认共享用户目录 .hf_assistant 内的服务器、凭据、工作空间及 m5-runs.sqlite。正式启动可能按原设置自动联网。确认此次授权范围后再用真实配置。不要把敏感文件、令牌、服务器地址或计算输入提交到仓库。
3. 在允许联网后，先复用 M5Smoke 验证状态、日志和下载。再核对自动登录、远程目录切换、GitHub 计算包读取及预览。只读验收不需要上传、发布、提交计算或终止任务。
4. GPU 实机环境仍待验证。此前部分节点的 CUDA 依赖登录环境。M7 的 GPU 检查仅看驱动和路径，不证明实际计算成功。真实 GPU 作业、提交到 main、发布 Release 等需另有明确授权。
5. 当前新版真实提交仅适用于允许直连的 SSH 节点，Slurm 监控不代表已支持排队提交。状态未知时查原记录和进程，不直接重试。前台退出码 0 不证明后台计算成功。后续优先按本地验收发现修复，再考虑统一两套任务入口。
