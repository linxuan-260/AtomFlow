# AtomFlow Web UI（Beta）

FastAPI 后端 + Vue 3 / Element Plus / ECharts 本地化前端（无外网依赖），仅监听 `127.0.0.1:8765`，资源全部来自 `frontend/vendor/`。

## 启动

```powershell
pip install -r requirements.txt
python run_webui.py
# 或双击 start.bat
```

也可用桌面版 `desktop/build.ps1` 打包为独立 EXE（WebView2 独立窗口 + 系统托盘）。

## 主要功能

- 登录界面、多服务器配置管理（DPAPI 凭据、独立 SSH 主机指纹、SSH 跳板机、离线进入）；
- 个人工作空间向导（个人目录、UUID、换机关联、多工作空间切换）；
- 通用计算任务管理：本地文件夹 / ZIP / Shell 脚本上传、atomflow.json 自动生成与编辑、VASP / GPUMD / NEP / ShengBTE / Python / 自定义模板、文件组合自动识别、确认前不执行脚本、运行命令显式确认；
- SFTP 远程结果文件浏览器：多选、目录下载、大小统计、推荐项、自定义 glob/正则匹配规则；本地下载与 GitHub 上传分离并排除 POTCAR/凭据等受限制文件；
- 节点/GPU 监控（任务归属：我的任务/其他任务/未识别任务）、计算任务进度与日志、异常监视、标准计算包与 GitHub 同步（可选）。

## 后端模块

| 文件 | 说明 |
| --- | --- |
| `backend/app.py` | FastAPI 路由与本地回环鉴权 |
| `backend/auth.py` | 登录、自动登录、离线模式、主机指纹确认、注销 |
| `backend/profiles.py` | 多服务器配置、DPAPI 凭据与指纹存储 |
| `backend/workspace.py` / `workspace_fs.py` | 个人工作空间、任务元数据、路径安全校验、升级备份 |
| `backend/task_spec.py` | atomflow.json 规范、模板、软件识别、压缩包安全、同步白名单 |
| `backend/uploads.py` | 本地上传草稿（文件夹/ZIP/脚本）管理 |
| `backend/service.py` / `mock.py` | live / mock 服务（任务、结果、SFTP 文件浏览、GitHub 预览发布） |
| `backend/ps_bridge.py` / `ps/hf_web.ps1` | PowerShell 白名单动作桥与远端操作 |
| `backend/ps/remote_workspace.py` / `remote_task.py` | 管理节点上的只读/工作空间 Python 脚本 |
| `frontend/app.js` / `app.css` / `index.html` | Vue3 单页前端（本地 vendor 库） |

## 安全与隐私

- 凭据仅通过 DPAPI 加密保存在 `%USERPROFILE%\.hf_assistant\`；接口不向浏览器返回密码；配置/凭据/日志/上传草稿不进入源码仓库。
- 所有远端操作经过 PowerShell 白名单动作；路径校验拒绝 `..`、绝对路径与符号链接越界；ZIP 拒绝符号链接、越界条目、压缩炸弹与超限。
- 上传/识别/预检查阶段不执行任何上传包内脚本；提交必须显式确认运行命令；GPU 被占用时需确认共享 GPU 风险。
- 本地下载与 GitHub 上传分离；POTCAR、凭据、密钥等受限制文件在 GitHub 预览中自动列出并排除，生成 `report.tar.gz` 后再次校验。
- 共享 Linux 账户模式仅提供应用层防误操作，无法保证成员之间的安全隔离。

## 开发与测试说明

- 可使用环境变量 `HF_WEB_MOCK=1` 启动 mock 模式（不访问超算、不执行脚本）；测试时建议设置隔离的 `HF_ASSISTANT_DIR` 与 `HF_WEB_DATA` 临时目录，避免改动本机真实配置。
- 测试期间不得启动真实科研计算或修改远端数据；建议使用临时目录与 mock 后端验证上传、识别、预检查、SFTP 浏览/下载与 GitHub 预览过滤逻辑。
