"""Standalone M2 reader. No automatic remote calls, tray, or write actions."""
import os
from pathlib import Path, PurePosixPath
from queue import Empty, Queue
import sys
from threading import Thread
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from observer.bridge import ReadSession, HERE
from observer.catalog import profiles, binding, legacy, absolute
from observer.view import View, table
from planner import Planner
from send_window import SendWindow
from center import Center
from observer.meters import draw


class Preview:
    def __init__(self, root, home, install):
        self.root, self.home, self.install = root, home, install
        self.state = View()
        self.responses = Queue()
        self.current_dir = None
        self.items = []
        self.connected = False
        self.busy = False
        root.title('AtomFlow   /   M6 任务中心')
        root.geometry('1080x650')
        root.minsize(860, 500)
        root.configure(bg='#f2f6fa')
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('TButton', padding=(10, 7), background='#e3edf4', borderwidth=0)
        style.configure('Treeview', rowheight=32, foreground='#153653', background='white')
        style.configure('Treeview.Heading', background='#dfeaf1', padding=7)
        header = tk.Frame(root, bg='#12304a', padx=22, pady=16)
        header.pack(fill='x')
        tk.Label(header, text='AtomFlow    /    M6', fg='#64e7c9', bg='#12304a',
                 font=('Segoe UI', 16, 'bold')).pack(side='left')
        tk.Label(header, text='开发预览 · 支持真实 SSH 提交',
                 fg='white', bg='#12304a').pack(side='right')
        def bar():
            row = tk.Frame(root, bg='#f2f6fa')
            row.pack(fill='x', padx=20, pady=(14,0))
            return row
        def button(row, label, fn):
            ttk.Button(row, text=label, command=fn).pack(side='left', padx=(0,6))
        row = bar()
        self.combo = ttk.Combobox(row, state='readonly', width=42)
        self.combo.pack(side='left', padx=(0,8))
        self.combo.bind('<<ComboboxSelected>>', lambda e: self.select())
        button(row, '重读配置', self.reload)
        button(row, '查看本地 tasks.json', self.open_old)
        button(row, '断开并清屏', self.clear)
        row = bar()
        for code, name in [('nodes','节点使用'),('jobs','账号任务'),('history','工作空间记录')]:
            button(row, name, lambda k=code: self.query(k))
        self.cards = tk.BooleanVar(value=True)
        ttk.Checkbutton(row,text='节点卡片',variable=self.cards,command=self.render).pack(side='left')
        self.direct = tk.BooleanVar()
        ttk.Checkbutton(row, text='强制 SSH 监控', variable=self.direct).pack(side='left')
        row = bar()
        button(row, "任务预览与提交", lambda: Planner(root,self.reader()))
        button(row, "任务中心", self.records)
        button(row, '读取目录', lambda: self.query('list'))
        button(row, '上一级', self.parent)
        self.path = tk.StringVar(value='/')
        entry = ttk.Entry(row, textvariable=self.path)
        entry.pack(fill='x', expand=True, ipady=5)
        entry.bind('<Return>', lambda e: self.query('list'))
        self.status = tk.StringVar()
        tk.Label(root, textvariable=self.status, fg='#006353', bg='#f2f6fa', anchor='w',
                 justify='left', wraplength=810).pack(fill='x', padx=20, pady=12)
        host = tk.Frame(root)
        host.pack(fill='both', expand=True, padx=20, pady=(0,20))
        host.columnconfigure(0, weight=1)
        host.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(host, show='headings', selectmode='browse')
        self.tree.grid(row=0, column=0, sticky='nsew')
        for axis, r, c in [('y',0,1), ('x',1,0)]:
            scroll = ttk.Scrollbar(host, orient='vertical' if axis == 'y' else 'horizontal',
                                   command=getattr(self.tree, axis+'view'))
            scroll.grid(row=r, column=c, sticky='nsew')
            self.tree.configure(**{axis+'scrollcommand': scroll.set})
        self.panel = tk.Frame(host)
        self.panel.grid(row=0,column=0,rowspan=2,columnspan=2,sticky='nsew')
        self.canvas = tk.Canvas(self.panel,bg='#f2f6fa',highlightthickness=0)
        scroll = ttk.Scrollbar(self.panel, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda e:self.render())
        self.canvas.bind('<MouseWheel>',lambda e:self.canvas.yview_scroll(-int(e.delta/120),'units'))
        self.tree.bind('<Double-1>', self.open_child)
        self.reload()
        root.after(120, self.poll)

    def reader(self):
        if self.state.profile:
            return ReadSession(self.state.profile,self.home,self.install)

    def records(self):
        if not self.reader():
            self.status.set('请先选择服务器')
            return
        try:
            Center(self.root,self.reader())
        except (ValueError,OSError):
            self.status.set('请检查凭据、指纹、个人工作空间和本地记录')

    def clear(self):
        self.state.switch(None)
        self.connected = False
        self.busy = False
        self.direct.set(False)
        self.path.set('/')
        self.combo.set('')
        self.display((), [], '未连接 · 请选择服务器。已发出的只读查询可能仍在结束，结果将被丢弃。')

    def render(self):
        if self.node_rows and self.cards.get():
            self.panel.grid()
            self.panel.tkraise()
            draw(self.canvas,self.node_rows,self.slurm)
        else:
            self.panel.grid_remove()
            self.canvas.delete('all')

    def display(self, headings, rows, message):
        self.node_rows = rows if headings[:2] == ('节点','状态') else []
        self.slurm = 'GRES' in headings
        self.render()
        self.canvas.yview_moveto(0)
        self.current_dir = None
        self.tree.delete(*self.tree.get_children())
        self.tree['columns'] = tuple('c'+str(i) for i in range(len(headings)))
        for col, label in zip(self.tree['columns'], headings):
            self.tree.heading(col, text=label)
            self.tree.column(col, width=270 if label in ('名称','原始目录','运行目录','UUID') else 150)
        for row in rows:
            self.tree.insert('', 'end', values=tuple('—' if v is None else str(v) for v in row))
        self.status.set(message + (f'    ·    {len(rows)} 条' if headings else ''))

    def reload(self):
        self.clear()
        self.items = []
        self.combo['values'] = ()
        try:
            self.items = profiles(self.home)
        except Exception:
            self.status.set('未找到可用的 Beta 4 配置。仍可手动查看本地 tasks.json。')
            return
        self.combo['values'] = [f'{p.endpoint.user}@{p.endpoint.host}:{p.endpoint.port}   ·   {p.id}'
                                for p in self.items]
        self.status.set('已读取本机服务器列表 · 请选择服务器，点击查询才会联网')

    def select(self):
        index = self.combo.current()
        self.clear()
        if index < 0:
            return
        self.combo.current(index)
        p = self.items[index]
        self.state.switch(p)
        try:
            ws = binding(self.home, p)
            if ws:
                self.path.set(ws.root)
        except Exception:
            self.status.set('工作空间配置异常，可单独查询监控')
            return
        self.status.set(f'已选择 {len(p.nodes)} 个配置节点 · 不自动登录 · 查询时需原账户已保存的密码和指纹')

    def open_old(self):
        file = filedialog.askopenfilename(filetypes=[('旧任务记录','tasks.json')])
        if file:
            self.clear()
            try:
                self.display(*table('old', legacy(Path(file))))
            except Exception:
                self.status.set('无法读取本地旧任务记录')

    def query(self, op):
        if self.busy:
            return
        p = self.state.profile
        if not p:
            self.status.set('请先选择服务器')
            return
        if not self.connected:
            target = f'{p.endpoint.user}@{p.endpoint.host}:{p.endpoint.port}'
            if p.jump:
                target += f'  经 {p.jump.user}@{p.jump.host}:{p.jump.port}'
            if not messagebox.askokcancel('确认只读查询', target + '\n使用原有凭据及指纹。监控可能查询配置中的计算节点。'):
                return
            self.connected = True
        ticket = self.state.begin()
        self.busy = True
        path = self.path.get()
        mode = ('ssh' if self.direct.get() else 'monitor') if op in ('nodes','jobs') else op
        self.display((), [], '正在读取…  本次查询结束后释放连接')
        reader = ReadSession(p, self.home, self.install)

        def work():
            try:
                response = table(op, reader.query(mode, path))
            except Exception as exc:
                # Never echo bridge stderr, raw JSON, file contents or credential details.
                msg = str(exc) if type(exc) in (RuntimeError, ValueError) else ''
                response = ((), [], msg if msg and '\u4e00' <= msg[0] <= '\u9fff' else '读取失败，请检查配置、连接或数据格式')
            self.responses.put((ticket, op, path, response))
        Thread(target=work, daemon=True).start()

    def poll(self):
        try:
            while True:
                ticket, op, path, response = self.responses.get_nowait()
                if self.state.accepts(ticket):
                    self.busy = False
                    self.display(*response)
                    if op == 'list' and response[0]:
                        self.current_dir = absolute(path)
                        self.path.set(self.current_dir)
        except Empty:
            pass
        self.root.after(120, self.poll)

    def parent(self):
        if self.current_dir:
            self.path.set(str(PurePosixPath(self.current_dir).parent))
            self.query('list')

    def open_child(self, event):
        row = self.tree.identify_row(event.y)
        if row and self.current_dir and self.tree.set(row, 'c0') == '目录':
            self.path.set(str(PurePosixPath(self.current_dir) / self.tree.set(row, 'c1')))
            self.query('list')


if __name__ == '__main__':
    root = tk.Tk()
    if '--self-test' in sys.argv:
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / 'servers.json').write_text('{"servers":[{"id":"srv-test","host":"demo.invalid","user":"demo"}]}')
            app = Preview(root, base, base)
            app.combo.current(0)
            app.select()
            assert app.state.profile.id == 'srv-test'
            app.display(('节点','状态'), [('node04','在线','1','20/100','60,1,2','25')], 'test')
            root.update()
            assert app.canvas.find_all()
            panel = Planner(root)
            for filename in ("run.in","model.xyz"):
                (base / filename).touch()
            panel.use(base)
            panel.preview()
            assert "GPUMD" in panel.result.get()
            from unittest.mock import patch
            with patch.object(messagebox,"askokcancel",return_value=True):
                panel.rehearse()
                panel.rehearse()
            assert panel.demo.executor.starts == 1
            from types import SimpleNamespace
            from atomflow.core import TaskSpec
            inputs = base/'inputs'
            inputs.mkdir()
            (inputs/'main.py').write_text('raise AssertionError')
            fake = SimpleNamespace(home=base,profile=app.state.profile,
                                   request=lambda op:dict(workspace=dict(root='/demo',uuid='fixture',identifier='demo')))
            win = SendWindow(panel.window,fake,inputs,TaskSpec('test',('python','main.py')))
            win.node.set('node04')
            win.review()
            assert win.intent.target == 'node04'
            win.close()
            center = Center(root,fake)
            root.update()
            from atomflow.adapters import SqliteJournal
            from atomflow.core import RunRecord, Observation
            db = SqliteJournal(center.db)
            db.claim(RunRecord(center.remote.scope,'request','a'*32,'node04',win.spec,'test'))
            db.close()
            center.load()
            center.tasks.selection_set('request')
            center.change()
            center.queue.put(('details','request',({'log':'example','signals':{'run.in':'run 200'}},
                                                   Observation('running'))))
            center.poll()
            assert center.log.get('1.0','end').strip() == 'example'
            center.queue.put(('files','request',[['work','D',0]]))
            center.poll()
            assert center.files.get_children()
            center.close()
            panel.window.destroy()
            app.clear()
            root.update()
            assert all((HERE / f).is_file() for f in ('query.ps1','monitor.sh','scan.py','worker.py','results.py','_hfssh.cs'))
            root.destroy()
    else:
        home = Path(os.environ.get('HF_ASSISTANT_DIR') or Path.home() / '.hf_assistant')
        install = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'Programs/AtomFlow'
        app = Preview(root, home, install)
        root.mainloop()
