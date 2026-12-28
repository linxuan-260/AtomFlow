# AF Lite V1（外部参考实现）

> 来源：同学提供的第三方轻量 HPC 监控工具 "AtomFlow Lite"（`AtomFlowLite.exe`，v1.0.0.0）。
> 放在这里作为**参考**，不是本仓库 AtomFlow 的构建产物，也不参与 `hf` 命令流程。

## 它是什么

一个给研究生用的极简 Slurm 状态查看器，界面只有三个页签：

```
集群情况 / 节点使用 / 账号情况
```

不提交作业、不查历史，只读实时状态。

## 包里有什么

| 文件 | 说明 |
| --- | --- |
| `AtomFlowLite.exe` | 主程序（.NET，277 KB） |
| `Renci.SshNet.dll`、`BouncyCastle.Cryptography.dll`、`System.*` 等 | Posh-SSH 4.0.0 打包携带的 SSH 依赖 |
| `NOTICE.txt` | Posh-SSH 4.0.0（Carlos Perez）授权说明 |

## 从程序里能看到的 Slurm 调用

```bash
sinfo -Nh -O 'NodeList:24,CPUsState:24,StateLong:24,Gres:48,GresUsed:64,Memory:18,FreeMem:18,Sockets:8,Cores:8,Threads:8'
squeue -rh -u $(id -un) -o 'J|%i|%T|%M|%L|%N|%j|%A|%C|%V|%Z'
```

## 为什么它刷新很快（可借鉴的点）

1. `-h` 去表头 + `-O 字段:宽度` 只取必要列；
2. `squeue -u $(id -un)` 只查自己，不扫全集群；
3. **不用 `sacct`**（会计库查询慢）；
4. 每条 ssh 外包硬超时：`timeout 6 ssh -o BatchMode=yes -o ConnectTimeout=3 -n ...`；
5. `BatchMode=yes` + `-n`：不等密码、不读 stdin，不会被交互卡住；
6. 不做重活（不扫 NFS、不 `scontrol show job` 全量）。

相比之下，刷新慢通常来自：用 `sacct` / 全量 `squeue` / 没有 timeout / 每次新建 SSH 连接。

## 安全

- 本目录**不含任何连接配置或凭据**（原程序的凭据在其本机的
  `%LOCALAPPDATA%\AtomFlowLiteStandalone\profiles\`，未随包携带）。
- exe / dll 是二进制，仅作阅读参考，不参与本仓库脚本。
