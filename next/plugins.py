"""Declarative, local-only task templates. No imports from selected folders."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import shlex
import stat
from atomflow.core import TaskSpec


@dataclass(frozen=True)
class Recipe:
    id: str
    required: tuple[str, ...]
    defaults: TaskSpec
    note: str


def regular(path):
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 1024


def load(path):
    if not regular(path):
        raise ValueError('需要普通 JSON 文件')
    with path.open('rb') as stream:
        raw = stream.read(16385)
    return parse_recipe(raw)


def parse_recipe(raw):
    if len(raw) > 16384:
        raise ValueError('插件超过 16 KiB')
    d = json.loads(raw.decode('utf-8-sig'))
    if (type(d) is not dict or set(d) != {'version','id','required','argv','cpu','gpu','note'}
            or type(d['version']) is not int or d['version'] != 1
            or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,31}', str(d['id']))
            or type(d['id']) is not str or type(d['note']) is not str
            or type(d['required']) is not list or not 1 <= len(d['required']) <= 32
            or any(type(n) is not str or not re.fullmatch(r'[\w-][\w.-]{0,127}', n)
                   for n in d['required'])
            or type(d['argv']) is not list):
        raise ValueError('插件格式错误')
    spec = TaskSpec(d['id'],tuple(d['argv']),d['cpu'],d['gpu'])
    if any(not s.isprintable() for s in (*spec.argv,d['note'])):
        raise ValueError('不支持控制字符')
    return Recipe(d['id'],tuple(d['required']),spec,d['note'])


def builtins():
    return tuple(load(p) for p in sorted(Path(__file__).with_name('recipes').glob('*.json')))


def inspect_folder(folder):
    # Only names and file types at the top level, never file contents.
    return {p.name for p in folder.iterdir() if regular(p)}


def candidates(names, recipes):
    return [r for r in recipes if names.issuperset(r.required)]


def plan(recipe, names, name, command, cpu, gpu):
    missing = [f for f in (recipe.required if recipe else ()) if f not in names]
    if missing:
        raise ValueError('缺少普通文件：' + '、'.join(missing))
    if not name.strip() or not name.isprintable() or not command.isprintable():
        raise ValueError('请填写任务名和单行命令')
    try:
        return TaskSpec(name.strip(),tuple(shlex.split(command)),int(cpu),int(gpu))
    except ValueError:
        raise ValueError('请检查命令引号和资源数量，CPU 至少 1，GPU 至少 0') from None
