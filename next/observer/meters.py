"""Keep scheduler allocations distinct from measured device utilization."""
import tkinter as tk
from parsers import parse_monitor


def parse(raw):
    data = parse_monitor(raw)
    for line in raw.splitlines():
        fields = line.split('|')
        if len(fields) == 4 and fields[0] == 'SSH' and fields[2] == 'BUSY':
            for n in data['nodes']:
                if n['node'] == fields[1]:
                    n['busy'] = fields[3]
    return data


def ratio(label, used, total='100', unit='%'):
    try:
        a, b = int(used), int(total)
        if 0 <= a <= b and b > 0:
            text = f'{a}%' if unit == '%' else f'{a} / {b} {unit}'
            return label, text, a/b
    except (TypeError, ValueError):
        pass
    return label, '未知', None


def bars(row, slurm):
    node,state,cpu,mem,gpu = row[:5]
    if slurm:
        parts = str(cpu).split('/')
        yield ratio('CPU 已分配',parts[0],parts[-1] if len(parts)==4 else None,'核')
        yield '总内存', f'{mem} MiB', None
        yield 'GRES', gpu or '—', None
        return
    yield ratio('CPU',row[5])
    try:
        available,total = map(int, str(mem).split('/'))
        yield ratio('内存',total-available,total,'MiB')
    except ValueError:
        yield '内存','未知',None
    for i,device in enumerate(str(gpu or '').split(';')):
        parts = device.split(',')
        yield ratio(f'GPU {i}' if gpu and gpu != '—' else 'GPU',parts[0])
        if len(parts)==3:
            yield ratio(f'显存 {i}',parts[1],parts[2],'MiB')


def draw(canvas, rows, slurm):
    canvas.delete('all')
    y = 12
    width = max(660,canvas.winfo_width()-24)
    for row in rows:
        metrics = list(bars(row,slurm))
        bottom = y + 46 + 28*len(metrics)
        canvas.create_rectangle(12,y,width,bottom,fill='white',outline='#dbe6ee')
        canvas.create_text(30,y+20,anchor='w',text=f'{row[0]}    ·    {row[1]}',
                           font=('Segoe UI',11,'bold'),fill='#143450')
        for i,(title,value,fraction) in enumerate(metrics):
            line = y+47+i*28
            canvas.create_text(30,line,anchor='w',text=title)
            canvas.create_rectangle(155,line-5,width-240,line+5,fill='#e4edf4',outline='')
            if fraction:
                color = '#119e87' if fraction < .7 else '#dc951e' if fraction < .9 else '#dc5757'
                canvas.create_rectangle(155,line-5,155+(width-395)*fraction,line+5,fill=color,outline='')
            canvas.create_text(width-16,line,anchor='e',text=value,fill='#143450')
        y = bottom+12
    canvas.configure(scrollregion=(0,0,width,y))
