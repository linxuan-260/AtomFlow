import shlex
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk
from atomflow.core import TaskSpec
from plugins import Recipe, builtins, candidates, inspect_folder, load, plan


class Planner:
    def __init__(self, parent):
        w = self.window = tk.Toplevel(parent)
        w.title('AtomFlow  /  本地任务预览')
        w.transient(parent)
        w.grab_set()
        frame = ttk.Frame(w, padding=20)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(1, weight=1)
        self.folder = None
        self.recipes = [Recipe('自定义', (), TaskSpec('task',('python','main.py')),
                                '请写出程序和参数，复杂流程可填写 bash start.sh full。'), *builtins()]
        self.path = tk.StringVar(w, '请选择一个普通文件夹')
        self.note = tk.StringVar(w)
        self.result = tk.StringVar(w)
        ttk.Button(frame,text='选择文件夹',command=self.choose).grid(row=0,column=0)
        ttk.Label(frame,textvariable=self.path,wraplength=480).grid(row=0,column=1,sticky='w')
        ttk.Button(frame,text='导入 JSON 插件',command=self.add).grid(row=1,column=0)
        self.combo = ttk.Combobox(frame,state='readonly',width=54)
        self.combo.grid(row=1,column=1,sticky='ew',pady=10)
        self.combo.bind('<<ComboboxSelected>>',lambda e:self.select(self.combo.current()))
        ttk.Label(frame,textvariable=self.note,wraplength=580).grid(row=2,columnspan=2,sticky='w')
        self.fields = []
        for i, label in enumerate(('任务名','启动命令','CPU 核数','GPU 数量'),3):
            v = tk.StringVar(w)
            v.trace_add('write',lambda *_:self.result.set(''))
            self.fields.append(v)
            ttk.Label(frame,text=label).grid(row=i,column=0,sticky='w')
            ttk.Entry(frame,textvariable=v).grid(row=i,column=1,sticky='ew',pady=6)
        ttk.Button(frame,text='检查并预览',command=self.preview).grid(row=7,column=0)
        ttk.Label(frame,text='仅检查文件名和参数，不执行命令、不上传、不提交。').grid(row=7,column=1)
        ttk.Label(frame,textvariable=self.result,wraplength=580,foreground='#006353').grid(
            row=8,columnspan=2,sticky='w',pady=10)
        self.select(0)

    def select(self, index):
        r = self.recipes[index]
        self.combo['values'] = [x.id for x in self.recipes]
        self.combo.current(index)
        self.note.set('必需文件：' + ('、'.join(r.required) or '无') + '\n' + r.note)
        for field, value in zip(self.fields[1:],(shlex.join(r.defaults.argv),r.defaults.cpu,r.defaults.gpu)):
            field.set(value)

    def choose(self):
        path = filedialog.askdirectory(parent=self.window)
        if path:
            self.use(Path(path))

    def use(self, folder):
        self.folder = folder
        self.path.set(str(folder))
        self.fields[0].set(folder.name)
        self.select(0)
        try:
            matches = candidates(inspect_folder(folder),self.recipes[1:])
        except OSError:
            self.result.set('无法读取文件夹')
            return
        if len(matches) == 1:
            self.select(self.recipes.index(matches[0]))
        elif matches:
            self.result.set('匹配多个插件，请手动选择：' + '、'.join(r.id for r in matches))
        else:
            self.result.set('未完整匹配，可手选插件检查缺失文件或使用自定义命令。')

    def add(self):
        path = filedialog.askopenfilename(parent=self.window,filetypes=[('插件','*.json')])
        if path:
            try:
                r = load(Path(path))
            except (OSError,ValueError,RecursionError):
                self.result.set('插件读取失败，请核对 JSON 格式和版本')
                return
            if any(x.id.lower() == r.id.lower() for x in self.recipes):
                self.result.set('同名插件已存在，未覆盖')
                return
            self.recipes.append(r)
            self.select(len(self.recipes)-1)

    def preview(self):
        if self.folder is None:
            self.result.set('请先选择文件夹')
            return
        r = self.recipes[self.combo.current()]
        try:
            spec = plan(r,inspect_folder(self.folder),*(v.get() for v in self.fields))
        except ValueError as exc:
            self.result.set(str(exc))
        except OSError:
            self.result.set('无法读取文件夹')
        else:
            self.result.set(f'{r.id} · {spec.name} · CPU {spec.cpu} 核 · GPU {spec.gpu} 张\n'
                            f'{shlex.join(spec.argv)}\n基础检查通过，尚未验证服务器环境与输入内容。')
