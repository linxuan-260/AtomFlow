"""Publish explicitly selected reports without changing the user's index or checkout."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import task_spec


def destination(config):
    return tuple(str(config.get(k) or '') for k in ('repo', 'branch', 'repoDir'))


def validate_remote(url, repo):
    match = re.fullmatch(r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+)', url, re.I)
    if not match or not repo or re.sub(r'\.git$', '', match[1]).lower() != repo.lower():
        raise ValueError('Git 远程仓库与配置不一致，已取消发布')


def publish(config, reports):
    repo, branch, checkout = destination(config)
    if not (repo and branch and checkout and Path(checkout).is_dir()):
        raise ValueError('请配置 Git 仓库、分支和本地目录')
    if not reports:
        raise ValueError('未找到可同步的报告')
    ref = 'refs/heads/' + branch
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / 'index'), GIT_TERMINAL_PROMPT='0')

        def git(*args, data=b''):
            proc = subprocess.run(['git', '-C', checkout, *args], env=env, input=data,
                                  capture_output=True, timeout=180,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if proc.returncode:
                raise ValueError('Git %s 失败，请检查网络、仓库权限和分支，未确认同步成功' % args[0])
            return proc.stdout.decode('utf-8').strip()

        git('check-ref-format', ref)
        for flag in [(), ('--push',)]:
            validate_remote(git('remote', 'get-url', *flag, '--all', 'origin'), repo)
        git('fetch', '--no-tags', 'origin', ref)
        base = git('rev-parse', '--verify', 'FETCH_HEAD^{commit}')
        git('read-tree', base)
        changes = 0
        for report in reports:
            report = Path(report)
            name, stamp = report.parent.parent.name, report.parent.name
            if not task_spec.NAME_RE.fullmatch(name) or not re.fullmatch(r'[0-9][\w.-]*', stamp):
                raise ValueError('报告目录格式不正确')
            if not re.fullmatch(r'[\w.-]+\.tar\.gz', report.name) or task_spec.is_restricted(report.name):
                raise ValueError('报告文件名不符合发布规则')
            if report.stat().st_size > 5 * 1024**2:
                raise ValueError('报告超过 5 MiB，已保留在本地，请缩小发布范围')
            data = report.read_bytes()
            # Inspect the same bytes we will commit.
            snapshot = Path(tmp) / 'report.tar.gz'
            snapshot.write_bytes(data)
            if task_spec.scan_tar_restricted(snapshot):
                raise ValueError('报告含受限文件、嵌套归档或无法校验，已取消同步')
            stamp = re.sub(r'^(\d{4})(\d{2})(\d{2})_', r'\1-\2-\3_', stamp)
            folder = f'计算结果/{name}/{stamp}'
            meta = {'task_name': name, 'report_sha256': hashlib.sha256(data).hexdigest(),
                    'report_size': len(data), 'report_archived': True}
            path = folder + '/' + report.name
            blob = git('hash-object', '-w', '--stdin', data=data)
            existing = git('ls-files', '-s', '--', folder + '/')
            if existing:
                if git('ls-files', '-s', '--', path).startswith('100644 ' + blob + ' '):
                    continue
                raise ValueError('目标目录已有不同结果，拒绝覆盖')
            git('update-index', '--add', '--cacheinfo', '100644', blob, path)
            meta_blob = git('hash-object', '-w', '--stdin', data=json.dumps(meta).encode())
            git('update-index', '--add', '--cacheinfo', '100644', meta_blob, folder + '/metadata.json')
            changes += 1
        if not changes:
            return '报告已在目标分支，无需重复上传'
        tree = git('write-tree')
        commit = git('commit-tree', tree, '-p', base, '-m', 'Archive %d AtomFlow report(s)' % changes)
        git('push', 'origin', commit + ':' + ref)
        if git('ls-remote', '--exit-code', 'origin', ref).split()[0] != commit:
            raise ValueError('远端提交未确认，请核对后再试')
        return '已验证远端提交 ' + commit


def batch(config):
    root = config.get('resultDir')
    if not root or not Path(root).is_dir():
        raise ValueError('结果目录未配置或不可用')
    reports = sorted(Path(root).glob('*/*/*.tar.gz'))
    if any(x.is_symlink() or getattr(x, 'is_junction', lambda: False)()
           for p in reports for x in (p, p.parent, p.parent.parent)):
        raise ValueError('结果目录含链接，请手动检查')
    return publish(config, reports)


if __name__ == '__main__':
    try:
        print(batch(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'))))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
