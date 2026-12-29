"""Task centre. A single user-selected job drives all network reads."""
from contextlib import closing
from queue import Queue, Empty
from threading import Thread, Event
from time import monotonic
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

from atomflow.adapters import SqliteJournal
from atomflow.core import Session
from dispatch import Dispatch
from progress import progress
from transfers import download, select

STATES = {'running':'运行中','completed':'已完成','failed':'失败',
          'rejected':'未启动','unconfirmed':'待核实'}


class Center:
    def __init__(self,parent,reader):
        self.remote = Dispatch(reader)
        self.db = reader.home/'m5-runs.sqlite'
        self.queue = Queue()
        self.busy = False
        self.cancel = Event()
        self.next_poll = None
        self.active = None
        self.items = []
        self.w = w = tk.Toplevel(parent)
        w.title('AtomFlow M6 · 任务中心')
        w.geometry('1040x740')
        w.minsize(860,600)
        w.transient(parent)
        w.grab_set()
        w.protocol('WM_DELETE_WINDOW',self.close)
        p = reader.profile.endpoint
        head = tk.Frame(w,bg='#12304a')
        head.pack(fill='x')
        tk.Label(head,text=f'任务中心    /    {p.user}@{p.host}    ·    {self.remote.workspace["identifier"]}',
                 bg='#12304a',fg='white',font=('Segoe UI',13,'bold')).pack(side='left',padx=16,pady=12)
        self.filter = ttk.Combobox(head,values=['全部',*STATES.values()],state='readonly',width=12)
        self.filter.current(0)
        self.filter.pack(side='right',padx=18)
        self.filter.bind('<<ComboboxSelected>>',lambda e:self.load())
        def tree(parent,columns,widths):
            frame = ttk.Frame(parent)
            frame.pack(fill='both',expand=True,padx=12,pady=6)
            t = ttk.Treeview(frame,columns=columns,show='headings',height=5,selectmode='browse')
            scroll = ttk.Scrollbar(frame,command=t.yview)
            scroll.pack(side='right',fill='y')
            t.configure(yscrollcommand=scroll.set)
            for key,size in zip(columns,widths):
                t.heading(key,text=key)
                t.column(key,width=size)
            t.pack(fill='both',expand=True)
            return t
        self.tasks = tree(w,('名称','节点','状态','退出码','CPU / GPU','任务 ID'),(150,90,90,70,100,290))
        self.tasks.bind('<<TreeviewSelect>>', self.change)
        row = ttk.Frame(w)
        row.pack(fill='x',padx=12)
        self.auto = tk.BooleanVar()
        ttk.Button(row,text='刷新状态与日志',command=self.refresh).pack(side='left')
        ttk.Checkbutton(row,text='每 15 秒跟踪',variable=self.auto,command=self.follow).pack(side='left',padx=10)
        ttk.Button(row,text='节点 GPU 环境',command=self.gpu).pack(side='right')
        self.metric = tk.StringVar(w)
        ttk.Label(row,textvariable=self.metric,foreground='#006353').pack(side='left')
        self.tabs = ttk.Notebook(w)
        self.tabs.pack(fill='both',expand=True,padx=12,pady=8)
        self.log = ScrolledText(self.tabs,height=9,wrap='word',bg='#10263a',fg='#daf3ed',
                                font=('Consolas',10),state='disabled')
        self.tabs.add(self.log,text='  output.log · 末尾 32 KiB  ')
        files = ttk.Frame(self.tabs)
        self.tabs.add(files,text='  结果文件  ')
        tools = ttk.Frame(files)
        tools.pack(fill='x',padx=10,pady=6)
        for name,fn in [('刷新文件清单',self.listing),('下载选中文件或目录',self.save),
                        ('下载整个任务',lambda:self.save(True))]:
            ttk.Button(tools,text=name,command=fn).pack(side='left',padx=4)
        self.cancel_button = ttk.Button(tools,text='当前文件后停止',state='disabled',command=self.cancel.set)
        self.cancel_button.pack(side='right')
        self.files = tree(files,('相对路径','类型','字节'),(580,100,120))
        self.status = tk.StringVar(w)
        ttk.Label(w,textvariable=self.status,wraplength=810).pack(anchor='w',padx=16,pady=10)
        self.load()

    def close(self):
        if self.busy:
            self.status.set('操作进行中，请等待结束再关闭')
            return
        self.stop()
        self.w.destroy()

    def stop(self):
        if self.next_poll:
            self.w.after_cancel(self.next_poll)
            self.next_poll = None
        self.auto.set(False)

    def follow(self):
        if self.auto.get():
            self.refresh()
        else:
            self.stop()

    def write(self,text):
        self.log.configure(state='normal')
        self.log.delete('1.0','end')
        self.log.insert('end',text)
        self.log.see('end')
        self.log.configure(state='disabled')

    def change(self,event=None):
        selection = self.tasks.selection()
        key = selection[0] if selection else None
        if key == self.active:
            return
        self.stop()
        self.active = key
        self.metric.set('')
        self.write('')
        self.items = []
        self.files.delete(*self.files.get_children())
        self.status.set('点击刷新读取所选任务。状态仅指前台命令，进度来自输出文件。')

    def load(self):
        with closing(SqliteJournal(self.db)) as db:
            rows = Session(self.remote.scope,db,self.remote,monotonic).history()
        self.runs = {}
        self.tasks.delete(*self.tasks.get_children())
        for run,obs in reversed(rows):
            state = STATES[obs.state]
            if self.filter.get() not in ('全部',state):
                continue
            self.runs[run.request_id] = run
            self.tasks.insert('','end',iid=run.request_id,values=(run.spec.name,run.target,state,
                obs.exit_code if obs.terminal and obs.exit_code is not None else '—',
                f'{run.spec.cpu} / {run.spec.gpu}',run.task_id))
        if self.active in self.runs:
            self.tasks.selection_set(self.active)
        self.change()
        self.status.set(f'本机记录 {len(self.runs)} 条 · 请选择任务后刷新。前台退出不代表科学计算成功。')

    def refresh(self):
        def fetch(run):
            result = self.remote.call(run,'details')
            with closing(SqliteJournal(self.db)) as db:
                obs = db.record(run,self.remote.observation(result))
            return result,obs
        self.start('details',fetch)

    def gpu(self):
        self.start('gpu',lambda run:self.remote.call(run,'gpu'))

    def listing(self):
        self.start('files',lambda run:self.remote.call(run,'files')['items'])

    def save(self,whole=False):
        if self.busy or not self.active:
            return
        selected = self.files.selection()
        if not self.items or (not whole and not selected):
            self.status.set('请先刷新清单并选择一项')
            return
        items = self.items
        choice = '' if whole else items[int(selected[0])][0]
        try:
            batch = select(items,choice)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        self.stop()
        parent = filedialog.askdirectory(parent=self.w,mustexist=True)
        if parent and messagebox.askyesno('确认下载',
            f'{choice or "整个任务（含上传的输入）"}\n共 {len(batch)} 项，{sum(x[2] for x in batch):,} 字节。\n'
            '将保留目录结构，跳过链接和特殊文件。请确保有权保存这些数据。',parent=self.w):
            self.cancel.clear()
            self.cancel_button.configure(state='normal')
            def transfer(run):
                def notify(msg):
                    if self.cancel.is_set():
                        raise ValueError('下载已取消，本次未完整的下载目录已清理')
                    self.queue.put(('notice',run.request_id,msg))
                return download(self.remote,run,items,choice,parent,notify)
            self.start('save',transfer)

    def start(self,kind,fn):
        if self.busy:
            return
        if not self.active:
            self.stop()
            self.status.set('请先选中任务')
            return
        run = self.runs[self.active]
        if self.next_poll:
            self.w.after_cancel(self.next_poll)
            self.next_poll = None
        self.busy = True
        self.filter.configure(state='disabled')
        self.status.set('正在读取…')
        def work():
            try:
                self.queue.put((kind,run.request_id,fn(run)))
            except Exception as e:
                self.queue.put(('error',run.request_id,str(e) if type(e)==ValueError and not str(e)[:1].isascii()
                                else '读取失败，请核对节点、连接、工作空间或任务目录'))
        Thread(target=work,daemon=True).start()
        self.w.after(120,self.poll)

    def poll(self):
        try:
            kind,key,data = self.queue.get_nowait()
        except Empty:
            self.w.after(120,self.poll)
            return
        if kind=='notice':
            self.status.set(data)
            self.w.after(10,self.poll)
            return
        self.busy = False
        self.filter.configure(state='readonly')
        self.cancel_button.configure(state='disabled')
        if kind=='save':
            self.status.set('已下载至 '+str(data))
            return
        if key!=self.active:
            self.stop()
            return
        if kind=='error':
            self.stop()
            self.status.set(data)
            return
        if kind=='gpu':
            report = ['设备、驱动、使用率、已用及总显存',data['cards'] or '未获取到 nvidia-smi 输出',
                      '', '登录环境中的 libcusolver.so.10', *list(data['libs'] or ['未在库路径或缓存中发现']),
                      '', '登录环境 PATH']
            report.extend(name+'  '+(path or '未找到') for name,path in data['programs'].items())
            report.append('仅检查路径与驱动输出，未验证二进制兼容性，也未启动计算。')
            self.status.set('已读取节点环境')
            messagebox.showinfo(self.runs[key].target+' · GPU 环境','\n'.join(report),parent=self.w)
        elif kind=='details':
            info,obs = data
            self.load()
            if key!=self.active:
                self.status.set('任务状态已变更，已移出当前分类')
                return
            self.write(info['log'] or '日志暂为空')
            self.metric.set(progress(info))
            if obs.terminal:
                self.stop()
            self.status.set('已刷新 · '+STATES[obs.state]+' · 状态表示前台进程，不能替代结果校验。')
        elif kind=='files':
            self.items = data
            self.files.delete(*self.files.get_children())
            for i,(name,t,size) in enumerate(data):
                self.files.insert('','end',iid=str(i),values=(name,{'D':'目录','F':'文件','skip':'跳过'}[t],size))
            self.status.set(f'共 {len(data)} 项 · 目录可整棵下载')
        if self.auto.get():
            self.next_poll = self.w.after(15000,self.refresh)
