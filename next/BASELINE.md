# M0 · Beta 4 兼容基线

发布标签 v1.0.0-beta.4，提交 1b8a54e381e5c68b34a754251225fa2037f8c75b。已核对本地留存的原版安装包 [AtomFlow-Setup-1.0.0-beta.4.exe](https://github.com/linxuan-260/AtomFlow/releases/tag/v1.0.0-beta.4)，SHA-256 为
`77ddf8c18d658eca9db67fbf1bdcca1ec9305d3b825644fa44e74b004315990d`。

tests/fixtures/beta4.json 仅含人工合成的字段子集，禁止提交用户文件。测试对照 Python 的旧 Web 规则，CLI 另有 Get-StartPlan，缺 Hf_check。手工包名只断言没有旧规则，有效清单和用户确认仍可提供启动参数。后续只读适配按以下表验收。

| 来源 | 新版映射 | 保留或拒绝 |
|---|---|---|
| servers.json | 服务器 ID，活动项，显式节点列表 | 同名节点跨服务器隔离；保留记住密码和自动登录两个选择，不扩大白名单 |
| cred.xml、jump_cred.xml、两端指纹 | 旧宿主引用 | 不复制、不解密导出；任一端不受信任就停止，旧确认令牌无效 |
| tasks.json 单对象或数组 | 服务器、原始目录、时间与 PID | 按旧记录只读展示，不能按名字合并或认领 |
| workspaces.json、远端 profile.json | 服务器 + 工作空间 UUID | 重联核对归属，不创建替代 UUID |
| .atomflow-task.json、.atomflow-exit | 加任务 UUID、原始退出证据 | 不调用会写回的旧列表扫描。PID 须结合目录和进程启动时间核对 |
| atomflow.json、ZIP、普通目录 | 清单和不可变快照 | 输入和运行记录同为 atomflow.task.v1，以来源和字段分开识别 |
| 结果、下载、Git 预览 | 原始位置与来源 | 本地下载不触发发布；无插件保留文件；发布须重新确认 |

M0/M1 不接管上述真实数据。回退只需退出示例，继续用原版客户端。后续真实迁移前必须验证 Windows 用户凭据、跳板机、重复导入、损坏记录、只读校验值和升级回退。数据不一致时暂停切换，禁止回写旧索引和自动重发计算。
