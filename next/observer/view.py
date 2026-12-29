"""Formatting and generation checks, kept testable without a window server."""
class View:
    def __init__(self):
        self.switch(None)

    def switch(self, profile):
        self.profile = profile
        self.generation = object()

    def begin(self):
        self.generation = object()
        return self.generation

    def accepts(self, ticket):
        return self.generation is ticket


def table(op, data):
    if op == 'list':
        return ('类型', '名称', '大小 B', '修改时间 UTC'), [
            ('目录' if k == 'D' else '文件', name, size, stamp)
            for k, name, size, stamp in data], 'SFTP 只读 · 双击目录进入'
    if op == 'old':
        rows, skipped = data
        return ('任务', '节点', '原始目录', '提交时间', 'PID'), rows, (
            f'旧记录无可靠账号归属，仅本地显示 · 跳过 {skipped} 条')
    if op == 'history':
        rows = [(r['taskName'], r['node'], r['directory'], r['submitTime'], r['pid'],
                 r['exitCode'], r['observedExit'], r['taskUuid']) for r in data['rows']]
        return ('任务', '节点', '运行目录', '提交时间', 'PID', '记录退出码', '退出文件', 'UUID'), rows, (
            f'只读元数据 · 退出码不代表后台计算已完成 · 跳过 {data["skipped"]} 条')
    slurm = data['mode'] == 'slurm'
    title = 'Slurm' if slurm else ('Slurm 不可用，已回退 SSH' if data['fallback'] else 'SSH')
    title += ' · ' + data['account'] + ' · 共享账号可能包含其他成员的任务'
    if not slurm:
        missing = sum(n['state'] == '未响应' for n in data['nodes'])
        title += f' · 未响应 {missing} 个节点'
    if op == 'jobs':
        if slurm:
            cols = ('节点','作业名','作业号','状态','已运行','剩余时限')
            keys = ('nodes','name','id','state','elapsed','remaining')
        else:
            cols = ('节点','目录','PGID','程序','进程数','已运行')
            keys = ('nodes','name','id','program','count','elapsed')
        return cols, [tuple(r[k] for k in keys) for r in data['jobs']], title
    cols = (('节点','状态','CPU 分配/空闲/其他/总','总内存 MiB','GRES') if slurm else
            ('节点','状态','负载 / 线程','可用/总内存 MiB','GPU %、已用及总显存 MiB','CPU %'))
    keys = ('node','state','cpu','memory','gpu') + (() if slurm else ('busy',))
    return cols, [tuple(n.get(k) for k in keys)
                  for n in data['nodes']], title
