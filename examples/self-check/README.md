# AtomFlow 单人验收

每次下载一个 ZIP，在桌面端的通用上传向导里选本地 ZIP。任务名用文件名去掉扩展名。核对自定义 Shell、命令 `bash run.sh`、1 CPU、0 GPU，选组内允许且有空闲资源的计算节点。不要在管理节点提交。三个包都只用 Bash 和常用 Linux 命令，主要时间在等待。后台运行和退出码记录由 AtomFlow 负责。

| 顺序 | 文件 | 等待时间 | 验收方法 |
| --- | --- | --- | --- |
| 1 | [AFcheckOK.zip](AFcheckOK.zip) | 约 45 秒 | 应显示完成。用结果浏览器下载 `results/summary.csv`，第二行应为 `AFcheckOK,5050`。 |
| 2 | [AFcheckFail.zip](AFcheckFail.zip) | 约 45 秒 | 故意以 17 退出，应显示失败。检查 `atomflow_run.log` 末行是否为 `AF_EXPECTED_EXIT_17`。不生成 summary.csv。 |
| 3 | [AFcheckResume.zip](AFcheckResume.zip) | 约 3 分钟 | 确认已启动，记下任务 ID 或目录。退出应用约一分钟后重开，确认同一任务继续更新。完成后下载 `results/heartbeat.csv`，除表头外应有连续 1 到 36 的记录。 |

每项结束后留出一次界面刷新时间。第三项也可以在方便时断开本机网络再重连。它检验客户端离线后能否重新看到远端任务，不涉及计算节点重启或断点续算。重连时若状态未知，先查原任务日志，避免重复提交。heartbeat 中 elapsed_target_s 是计划等待秒数。

可选检查：再次上传正常包并使用相同任务名，检查新旧任务目录是否独立，旧结果是否仍可下载。此项只能验证个人工作流，无法证明共享账号下不同用户之间有权限隔离。

这些是测试数据，无需同步到科研仓库。可用 `python build.py` 在本目录重新生成三个 ZIP，每个包只有根目录的 run.sh。
