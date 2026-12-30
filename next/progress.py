"""Output evidence is advisory and never changes a recorded exit code."""
import re


def last(pattern, text):
    values = re.findall(pattern,text,re.M|re.I)
    return int(values[-1]) if values else None


def describe(label, step, limit):
    if step is None:
        return label+' · 暂无可识别进度'
    if limit and 0 <= step <= limit:
        return f'{label} · {step} / {limit}（{step/limit:.1%}）'
    return f'{label} · 最近记录 {step}'


def vasp(files, log):
    step = last(r'^\s*(\d+)\s+F\s*=',files.get('OSZICAR',''))
    incar = re.sub(r'[#!].*','',files.get('INCAR',''))
    return describe('VASP 离子步上限',step,last(r'(?:^|;)\s*NSW\s*=\s*(\d+)',incar))


def nep(files, log):
    step = last(r'^\s*(\d+)\s+[-+.0-9]',files.get('loss.out',''))
    return describe('NEP 训练代数',step,last(r'^\s*generation\s+(\d+)',files.get('nep.in','')))


def gpumd(files, log):
    step = last(r'\b(?:time\s*step|step)\s*[:=]?\s*(\d+)',log)
    runs = re.findall(r'^\s*run\s+(\d+)',files.get('run.in',''),re.M|re.I)
    return describe('GPUMD 步数',step,int(runs[0]) if len(runs)==1 else None)


PARSERS = {'OSZICAR':vasp,'loss.out':nep,'run.in':gpumd}


def progress(data):
    files = data['signals']
    active = [fn for name,fn in PARSERS.items() if name in files]
    if len(active) == 1:
        return active[0](files,data['log'])
    return '多种输出，请核对日志' if active else '没有可识别的进度数据'
