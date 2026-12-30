import shlex
import tkinter as tk
from tkinter import ttk, messagebox
from queue import Queue, Empty
from threading import Thread
from time import monotonic
from contextlib import closing
from atomflow.adapters import SqliteJournal, snapshot_folder
from atomflow.core import Session
from dispatch import Dispatch, validate, confirm_once

LABEL = dict(rejected='未启动，请检查资源、调度器和连接',running='执行中',unconfirmed='状态未知，请核对，切勿重提',completed='前台退出 0',failed='前台失败')


class SendWindow:
    def __init__(self,parent,reader,folder=None,spec=None,required=()):
        self.remote = Dispatch(reader)
        self.db = reader.home/'m5-runs.sqlite'
        self.folder = folder
        self.queue = Queue()
        self.busy = False
        p = reader.profile
        w = self.w = tk.Toplevel(parent)
        w.title('M5 · 真实 SSH 任务')
        w.transient(parent)
        w.grab_set()
        w.protocol('WM_DELETE_WINDOW',self.close)
        endpoint = f'{p.endpoint.user}@{p.endpoint.host}:{p.endpoint.port}'
        self.root = self.remote.workspace['root'].rstrip('/')+'/AtomFlow/'
        ttk.Label(w,text=f'{endpoint}   ·   {self.root}',wraplength=690).pack(pady=8)
        self.text = tk.Text(w,width=85,height=14,wrap='word')
        self.text.pack(padx=14)
        self.status = tk.StringVar(w)
        ttk.Label(w,textvariable=self.status,wraplength=680).pack(pady=8)
        self.button = ttk.Button(w)
        if spec:
            self.spec,self.required = spec,required
            self.node = ttk.Combobox(w,state='readonly',values=p.nodes)
            self.node.pack()
            self.button.configure(text='核对输入文件',command=self.review)
            self.status.set('只允许在授权直连的节点运行。请选择目标节点。')
        else:
            self.button.configure(text='查询选中行的远端状态',command=self.refresh)
            self.history()
        self.button.pack(pady=10)

    def show(self,text):
        self.text.configure(state='normal')
        self.text.delete('1.0','end')
        self.text.insert('end',text)
        self.text.mark_set('insert','1.0')
        self.text.configure(state='disabled')

    def close(self):
        if not self.busy:
            parent = self.w.master
            self.w.destroy()
            if self.folder:
                parent.grab_set()

    def history(self):
        with closing(SqliteJournal(self.db)) as db:
            session = Session(self.remote.scope,db,self.remote,monotonic)
            self.rows = list(reversed(session.history()))
        def select(event):
            line = self.text.index(f'@{event.x},{event.y}').split('.')[0]
            self.text.mark_set('insert',line+'.0')
            self.text.tag_remove('sel','1.0','end')
            self.text.tag_add('sel',line+'.0',line+'.end')
            return 'break'
        self.text.bind('<Button-1>',select)
        self.show('\n'.join(f'{run.target}  {run.spec.name}  {LABEL[o.state]}  {o.exit_code if o.exit_code is not None else ""}  m5-{run.task_id}'
                            for run,o in self.rows))
        self.status.set('点击记录后查询。仅跟踪前台进程，脚本应等待后台计算结束。')

    def refresh(self):
        i = int(self.text.index('insert').split('.')[0])-1
        if 0 <= i < len(self.rows):
            self.go(self.rows[i][0].request_id)

    def review(self):
        node = self.node.get()
        if not node:
            return
        try:
            package = snapshot_folder(self.folder)
            validate(package)
            if not set(self.required).issubset(dict(package.files)):
                raise ValueError()
            with closing(SqliteJournal(self.db)) as db:
                self.session = Session(self.remote.scope,db,self.remote,monotonic)
                self.intent = self.session.prepare(node,self.spec,package)
        except (ValueError,OSError):
            self.status.set('请检查缺失输入、隐藏或敏感文件、链接及 16 MiB 上限。')
            return
        self.summary = (f'{self.spec.name} → {node} · CPU {self.spec.cpu} · GPU {self.spec.gpu}\n'
                        f'{shlex.join(self.spec.argv)}\n{self.folder}\n{len(package.files)} 个文件 · SHA256 {package.digest[:16]}')
        self.show(self.summary+'\n\n'+'\n'.join(name for name,_ in package.files))
        self.node.configure(state='disabled')
        self.status.set('将上传清单中所有文件并运行命令。确认有权限且没有密钥或隐私文件。直连不预留资源。')
        self.button.configure(text='确认真实提交…',command=self.confirm)

    def confirm(self):
        if not self.busy and messagebox.askyesno('真实计算 · 将使用服务器资源',
                self.summary+'\n确认允许直连、上传并执行？',default='no',parent=self.w):
            self.go(None)

    def go(self,key):
        if self.busy:
            return
        self.busy = True
        self.button.configure(state='disabled')
        self.status.set('正在查询…' if key else '正在提交，请勿重复操作…')
        def work():
            try:
                with closing(SqliteJournal(self.db)) as db:
                    if key:
                        obs = Session(self.remote.scope,db,self.remote,monotonic).reconcile(key)
                        msg = LABEL[obs.state]
                    else:
                        package = snapshot_folder(self.folder)
                        obs = confirm_once(self.session,db,self.intent,package)
                        if obs is None:
                            msg = '已有相同任务执行中或状态未知，已阻止重复提交。'
                        else:
                            msg = '提交返回 · '+LABEL[obs.state]+' · m5-'+db.read(self.remote.scope,self.intent.request_id)[0].task_id
            except Exception:
                msg = '未确认。请查看 M5 记录及远程目录，勿直接重试。'
            self.queue.put(msg)
        Thread(target=work,daemon=True).start()
        self.w.after(100,self.poll)

    def poll(self):
        try:
            msg = self.queue.get_nowait()
        except Empty:
            self.w.after(100,self.poll)
            return
        self.busy = False
        if not self.folder:
            self.history()
            self.button.configure(state='normal')
        else:
            self.button.configure(text='关闭并返回',command=self.close,state='normal')
        self.status.set(msg)
