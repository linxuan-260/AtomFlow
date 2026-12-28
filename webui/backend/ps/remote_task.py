# -*- coding: utf-8 -*-
"""远端只读探测（在 admin 上通过 python3 运行，仅读取共享盘上的任务目录文件）。
用法: python3 - <mode> <dir> <name> <lines>
mode: probe | series | log
输出: @@PBEGIN<json>@@PEND
"""
import sys, os, json, time, fnmatch, re

def rd(path, n=None):
    try:
        with open(path, 'r', errors='replace') as f:
            if n is None:
                return f.read()
            return ''.join(f.readlines()[-n:])
    except Exception:
        return None

def head(path, n):
    try:
        out = []
        with open(path, 'r', errors='replace') as f:
            for i, ln in enumerate(f):
                if i >= n:
                    break
                out.append(ln)
        return ''.join(out)
    except Exception:
        return None

def count_lines(path):
    try:
        n = 0
        with open(path, 'r', errors='replace') as f:
            for _ in f:
                n += 1
        return n
    except Exception:
        return None

def collect_files(D, maxdepth=3):
    files = []
    base_depth = D.rstrip('/').count('/')
    for root, dirs, fs in os.walk(D):
        depth = root.rstrip('/').count('/') - base_depth
        if depth >= maxdepth:
            dirs[:] = []
        for x in fs:
            p = os.path.join(root, x)
            if os.path.islink(p):
                continue
            try:
                st = os.stat(p)
            except Exception:
                continue
            files.append({"path": os.path.relpath(p, D), "size": st.st_size, "mtime": st.st_mtime})
    files.sort(key=lambda x: -x["mtime"])
    return files

def latest(files, pattern, maxdepth=2):
    cands = [f for f in files
             if f["path"].count('/') <= maxdepth and fnmatch.fnmatch(os.path.basename(f["path"]), pattern)]
    cands.sort(key=lambda x: -x["mtime"])
    return cands[0] if cands else None

mode = sys.argv[1]
D = sys.argv[2]
NAME = sys.argv[3]
NL = int(sys.argv[4]) if len(sys.argv) > 4 else 400

res = {"ok": os.path.isdir(D), "dir": D, "mode": mode, "name": NAME, "now": time.time()}
if not res["ok"]:
    print('@@PBEGIN' + json.dumps(res) + '@@PEND')
    sys.exit(0)

files = collect_files(D)

if mode == 'probe':
    res["file_count"] = len(files)
    res["files"] = files[:90]
    f = latest(files, 'start.sh', 2)
    if f:
        res["start_sh_path"] = f["path"]
        res["start_sh"] = head(os.path.join(D, f["path"]), 220)
    runins = {}
    for f in files:
        b = os.path.basename(f["path"])
        if re.match(r'^run.*\.in$', b) and f["path"].count('/') <= 2 and len(runins) < 8:
            runins[f["path"]] = head(os.path.join(D, f["path"]), 120)
    res["runins"] = runins
    f = latest(files, 'stages.csv', 3)
    if f:
        res["stages_csv_path"] = f["path"]
        res["stages_csv"] = rd(os.path.join(D, f["path"]), 40)
    f = latest(files, 'status.log', 3)
    if f:
        res["status_path"] = f["path"]
        res["status_size"] = f["size"]
        res["status_mtime"] = f["mtime"]
        res["status_log"] = rd(os.path.join(D, f["path"]), 160)
    f = latest(files, 'pid', 3)
    if f:
        try:
            ptxt = (rd(os.path.join(D, f["path"])) or '').strip().split()
            if ptxt:
                res["worker_pid"] = int(ptxt[0])
        except Exception:
            pass
    res["reports"] = [x["path"] for x in files if x["path"].lower().endswith(".tar.gz")][:12]
    f = latest(files, 'atomflow_run.log', 0) or latest(files, 'log', 3)
    if f:
        p = os.path.join(D, f["path"])
        res["log_path"] = f["path"]
        res["log_size"] = f["size"]
        res["log_mtime"] = f["mtime"]
        res["log_tail"] = rd(p, 120)
        txt = rd(p)
        if txt:
            nums = re.findall(r'^\s*(\d+)\s+steps completed', txt, re.M)
            res["log_steps"] = int(nums[-1]) if nums else None
            res["log_steps_count"] = len(nums)
            res["log_finished"] = bool(re.search(r'Finished running GPUMD', txt))
            res["log_fatal"] = None
            for fl in txt.splitlines():
                if re.search(r'error while loading shared libraries:.*No such file or directory|CUDA\s+out\s+of\s+memory|cudaError|CUDA\s+[Ee]rror|out\s+of\s+memory|Segmentation\s+fault', fl, re.I):
                    res["log_fatal"] = fl.strip()[:240]
            res["log_finished"] = res.get("log_finished", False)
    f = latest(files, 'vasp.log', 3)
    if f:
        p = os.path.join(D, f["path"])
        res["vasp_log_path"] = f["path"]
        res["vasp_log_size"] = f["size"]
        res["vasp_log_mtime"] = f["mtime"]
        vt = rd(p, 120)
        res["vasp_log_tail"] = vt
        res["vasp_finished"] = bool(vt and ('General timing and accounting' in vt))
    f = latest(files, 'thermo.out', 3)
    if f:
        p = os.path.join(D, f["path"])
        res["thermo"] = {"path": f["path"], "size": f["size"], "mtime": f["mtime"],
                         "lines": count_lines(p), "head": head(p, 2), "tail": rd(p, 2)}
    f = latest(files, 'OSZICAR', 3)
    if f:
        p = os.path.join(D, f["path"])
        res["oszicar"] = {"path": f["path"], "size": f["size"], "mtime": f["mtime"],
                          "lines": count_lines(p), "tail": rd(p, 80)}
    f = latest(files, 'INCAR', 3)
    if f:
        res["incar_path"] = f["path"]
        res["incar"] = head(os.path.join(D, f["path"]), 80)
    f = latest(files, 'OUTCAR', 3)
    if f:
        p = os.path.join(D, f["path"])
        o = {"path": f["path"], "size": f["size"], "mtime": f["mtime"], "nsw": None, "encut": None}
        try:
            with open(p, 'r', errors='replace') as fh:
                for i, ln in enumerate(fh):
                    if i > 3000:
                        break
                    if o["nsw"] is None:
                        m = re.search(r'\bNSW\s*=\s*(\d+)', ln)
                        if m:
                            o["nsw"] = int(m.group(1))
                    if o["encut"] is None:
                        m = re.search(r'\bENCUT\s*=\s*([\d.]+)', ln)
                        if m:
                            o["encut"] = float(m.group(1))
        except Exception:
            pass
        res["outcar"] = o

elif mode == 'series':
    f = latest(files, 'thermo.out', 3)
    if f:
        p = os.path.join(D, f["path"])
        res["kind"] = "gpumd"
        res["path"] = f["path"]
        res["mtime"] = f["mtime"]
        res["lines_total"] = count_lines(p)
        res["text"] = rd(p, NL)
    else:
        f = latest(files, 'OSZICAR', 3)
        if f:
            p = os.path.join(D, f["path"])
            res["kind"] = "vasp"
            res["path"] = f["path"]
            res["mtime"] = f["mtime"]
            res["lines_total"] = count_lines(p)
            res["text"] = rd(p, NL)
        else:
            res["kind"] = None
            res["text"] = None

elif mode == 'log':
    f = latest(files, 'atomflow_run.log', 0) or latest(files, 'log', 3) or latest(files, 'vasp.log', 3)
    if f:
        p = os.path.join(D, f["path"])
        res["path"] = f["path"]
        res["size"] = f["size"]
        res["mtime"] = f["mtime"]
        res["text"] = rd(p, NL)
        res["lines_total"] = count_lines(p)
    else:
        f = latest(files, 'status.log', 3)
        if f:
            p = os.path.join(D, f["path"])
            res["path"] = f["path"]
            res["size"] = f["size"]
            res["mtime"] = f["mtime"]
            res["text"] = rd(p, NL)
            res["lines_total"] = count_lines(p)

print('@@PBEGIN' + json.dumps(res, ensure_ascii=True) + '@@PEND')
