/* AtomFlow Web UI — Vue 3 + Element Plus + ECharts（全部本地资源，无外网依赖） */
(function () {
  'use strict';
  const { createApp } = Vue;
  const EP = ElementPlus;

  // ------------------------------------------------------------------ API
  async function api(path, opts) {
    const res = await fetch(path, opts || {});
    let data = null;
    try { data = await res.json(); } catch (e) { /* ignore */ }
    if (!res.ok) {
      const code = data && data.code;
      if (res.status === 401 && code === 'UNAUTHENTICATED') {
        try { window.dispatchEvent(new CustomEvent('hf:unauthorized')); } catch (e) { /* ignore */ }
      }
      const msg = (data && (data.detail || data.error)) || ('HTTP ' + res.status);
      const err = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
      err.code = code; err.status = res.status;
      throw err;
    }
    return data;
  }
  function jpost(path, body) {
    return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  }

  // ------------------------------------------------------------------ ChartBox
  const ChartBox = {
    props: { option: Object, height: { type: String, default: '260px' } },
    template: '<div class="chart-box" ref="el" :style="{height: height}"></div>',
    mounted() {
      this.chart = echarts.init(this.$refs.el);
      if (this.option) this.chart.setOption(this.option, true);
      this._ro = new ResizeObserver(() => { if (this.chart) this.chart.resize(); });
      this._ro.observe(this.$refs.el);
      this._onWin = () => { if (this.chart) this.chart.resize(); };
      window.addEventListener('resize', this._onWin);
    },
    watch: {
      option: {
        deep: true,
        handler(v) { if (this.chart && v) this.chart.setOption(v, true); }
      }
    },
    beforeUnmount() {
      if (this._ro) this._ro.disconnect();
      window.removeEventListener('resize', this._onWin);
      if (this.chart) { this.chart.dispose(); this.chart = null; }
    }
  };

  const PAL = { T: '#38bdf8', P: '#fbbf24', V: '#34d399', E: '#a78bfa', scf: '#f472b6' };

  // ------------------------------------------------------------------ App
  const App = {
    components: { ChartBox },
    data() {
      return {
        taskQuery: '',
        nav: [
          { key: 'overview', glyph: '▦', label: '总览', title: '总览', sub: '超算资源与任务一屏掌握' },
          { key: 'monitor', glyph: '◫', label: '精简监控', title: '精简监控', sub: '集群与账号 · 只读' },
          { key: 'nodes', glyph: '▤', label: '超算节点', title: '超算节点', sub: '计算节点资源与进程' },
          { key: 'gpu', glyph: '◈', label: 'GPU 监控', title: 'GPU 监控', sub: 'GPU 利用率 · 显存 · 进程' },
          { key: 'studio', glyph: '◇', label: '任务中心', title: '任务中心', sub: '插件任务 · 工作空间任务' },
          { key: 'tasks', glyph: '▷', label: '工作空间任务', title: '工作空间任务', sub: '进度与 ETA 由真实日志计算' },
          { key: 'packages', glyph: '□', label: '计算包', title: '通用计算任务管理', sub: '本地上传 · 模板 · atomflow.json · 标准计算包（GitHub 可选）' },
          { key: 'results', glyph: '⇩', label: '计算结果', title: '计算结果', sub: '本地报告归档与拉取' },
          { key: 'history', glyph: '◷', label: '历史记录', title: '历史记录', sub: '历次任务与结果归档' },
          { key: 'sync', glyph: '⌘', label: 'GitHub 同步', title: 'GitHub 同步', sub: '计算结果归档推送' },
          { key: 'settings', glyph: '⚙', label: '系统设置', title: '系统设置', sub: '认证状态 · 刷新 · 安全说明' }
        ],
        page: 'overview',
        dark: true,
        themeTick: 0,
        autoRefresh: true,
        refreshSec: 10,
        now: new Date(),
        lastUpdate: null,
        loading: false,
        errorMsg: '',
        meta: null,
        settings: null,
        lite: false, monitorTab: 'all', monitorQuery: '',
        ov: null, monitor: null, monitorMode: 'auto', sessionEpoch: 0, refreshId: null, taskHint: '',
        nodeData: { nodes: [], disks: [], generated_at: null },
        taskData: [],
        pkgData: null,
        resultsData: null,
        historyData: null,
        actionTitle: '',
        actionOut: '',
        actionBusy: false,
        logDlg: { visible: false, task: '', taskUuid: '', path: '', meta: '', text: '', loading: false, error: '', auto: true },
        curvesDlg: { visible: false, task: '', taskUuid: '', meta: '', loading: false, error: '', data: null },
        procsDlg: { visible: false, node: '', procs: [], topText: '', topLoading: false },
        submitDlg: { visible: false, step: 0, package: '', node: '', pre: null, confirm: false, checking: false, receipt: '', submitting: false, out: '', gpuAck: false },
        gpuWarnDlg: { visible: false, ctx: '', info: null },
        anomalyDlg: { visible: false, task: null },
        entered: false,
        bootMsg: '',
        auth: { ready: false, loggedIn: false, offline: false, profile: null, hostInfo: null, mock: false, lastError: '', autoLoginAvailable: false },
        servers: [],
        savedOpen: false,
        login: { profileId: '', name: '', host: '', port: 22, user: '', password: '', showPwd: false,
                 rememberPassword: true, autoLogin: false, jumpEnabled: false, jumpHost: '', jumpPort: 22, jumpUser: '',
                 jumpPassword: '', showJumpPwd: false, error: '', busy: false, needFp: false, fp: '', jfp: '' },
        fpDlg: { visible: false, fingerprint: '', jumpFingerprint: '', host: '', port: 22, user: '', busy: false, error: '' },
        serverMgr: { visible: false, mode: 'list', editing: null, saving: false, error: '', busyId: '' },
        accountOpen: false,
        ws: { loaded: false, configured: false, mock: false, active: null, workspaces: [], home: '', homeError: '',
              sharedAccountWarning: '', deleteEnabled: false, terminateEnabled: false, note: '' },
        wsWizard: { visible: false, mode: 'first', nickname: '', identifier: '', personalDir: '', localResultDir: '',
                    relink: false, needsRelink: false, existing: null, saving: false, error: '' },
        pyRun: {visible:false, node:'', args:''},
        sftp: {visible:false, browser:null, cache:new Map(), busy:false, input:'', path:'', parent:'', entries:[], notice:'', error:''},
        wsBrowser: { visible: false, path: '', parent: '', entries: [], roots: [], loading: false, error: '', newName: '' },
        localBrowser: { visible: false, path: '', parent: '', roots: [], entries: [], loading: false, error: '' },
        wsScopeOnly: true,
        selectedRuns: [], showHiddenRuns: false, taskPrefs: {},
        gitOpening: '', pkgTab: 'upload',
        fetchAlsoSync: false,
        repoPathDraft: '',
        repoPathDirty: false,
        draft: null,
        upload: { kind: 'folder', name: '', template: 'auto', scriptName: 'run.sh', scriptContent: '#!/bin/bash\necho "hello from AtomFlow task"\n', busy: false, error: '', progress: '' },
        customSubmitDlg: { visible: false, node: '', pre: null, command: '', confirm: false, gpuAck: false, checking: false, receipt: '', submitting: false, out: '', error: '' },
        remoteFilesDlg: { visible: false, taskName: '', taskUuid: '', path: '', entries: [], selected: {}, rulesText: '', loading: false, error: '', downloading: false, alsoPush: false, preview: null, ghConfirm: false, publishing: false, out: '', dest: '' },
        refreshTicks: 0, _timer: null, _logTimer: null, _atomRaf: null, _atomResize: null
      };
    },
    computed: {
      liteActive() { return this.lite && !this.isOffline && this.page === 'monitor'; },
      monitorJobs() {
        const rows = this.monitor ? this.monitor.jobs : [];
        const q = this.monitorQuery.trim().toLowerCase();
        return q ? rows.filter(r => [r.nodes,r.name,r.program,r.id,r.state,...(r.pids || [])]
          .some(v => String(v || '').toLowerCase().includes(q))) : rows;
      },
      isMock() { return !!((this.meta && this.meta.mock) || (this.auth && this.auth.mock)); },
      isMockEnv() { return !!(this.settings && this.settings.mockEnv); },
      isOffline() { return !!(this.auth && this.auth.offline); },
      activeProfile() {
        if (this.auth && this.auth.profile && this.auth.profile.id) return this.auth.profile;
        return (this.servers || []).find(s => s.active) || null;
      },
      accountInitial() {
        const p = this.activeProfile;
        const nm = (p && (p.name || p.host)) || 'A';
        return String(nm).trim().slice(0, 1).toUpperCase() || 'A';
      },
      authText() {
        if (this.isOffline) return '离线模式 · 本地浏览';
        if (this.auth && this.auth.loggedIn) return '已连接 · 主机指纹已校验';
        const a = this.meta && this.meta.auth;
        if (a && a.loggedIn && a.hasFingerprint) return '已保存登录 · 待连接';
        return '未登录';
      },
      authOk() { return !!(this.auth && this.auth.loggedIn); },
      loginHasSavedPwd() {
        const p = this.servers.find(x => x.id === this.login.profileId);
        return !!(p && p.hasStoredPassword);
      },
      loginPwdPlaceholder() {
        const p = this.servers.find(x => x.id === this.login.profileId);
        if (p && p.hasStoredPassword) return '已保存密码（DPAPI 加密），留空使用已保存密码';
        return 'SSH 密码（不会明文保存）';
      },
      loginHasSavedJumpPwd() {
        const p = this.servers.find(x => x.id === this.login.profileId);
        return !!(p && p.hasStoredJumpPassword);
      },
      inTaskCenter() { return ['studio', 'tasks'].includes(this.page); },
      sidebarItems() { return this.nav.filter(n => n.key !== 'tasks'); },
      pageInfo() { return this.nav.find(n => n.key === (this.inTaskCenter ? 'studio' : this.page)) || this.nav[0]; },
      pageTitle() { return this.pageInfo.title; },
      pageSub() { return this.pageInfo.sub; },
      lastUpdateText() { return this.lastUpdate ? this.fmtClock(this.lastUpdate) : '—'; },
      runningCount() {
        if (this.page !== 'overview' || !this.ov) {
          return this.taskData.filter(t => t.status === 'running').length;
        }
        return (this.ov.tasks && this.ov.tasks.running) || 0;
      },
      allNodes() { return (this.nodeData && this.nodeData.nodes) || []; },
      onlineNodes() { return this.allNodes.filter(n => n.online); },
      gpuList() {
        const out = [];
        this.onlineNodes.forEach(n => {
          (n.gpus || []).forEach(g => {
            out.push({
              node: n.node, name: g.name, index: g.index, util: g.util, mem_used: g.mem_used,
              mem_total: g.mem_total, temp: g.temp, apps: n.gpu_apps || [],
              memPct: g.mem_total ? Math.round(1000 * g.mem_used / g.mem_total) / 10 : 0
            });
          });
        });
        return out;
      },
      submitDraft() { return this.customSubmitDlg.git || this.draft; },
      pkgs() { return (this.pkgData && this.pkgData.pkgs) || []; },
      localPkgs() { return (this.pkgData && this.pkgData.localPkgs) || []; },
      remoteDirs() {
        const raw = (this.pkgData && this.pkgData.remoteRaw) || '';
        const out = { runs: [], incoming: [] };
        let cur = null;
        raw.split('\n').forEach(ln => {
          const s = ln.trim();
          if (s === '[runs]') { cur = 'runs'; return; }
          if (s === '[incoming]') { cur = 'incoming'; return; }
          if (cur && s) out[cur].push(s);
        });
        return out;
      },
      resultsItems() { return (this.resultsData && this.resultsData.items) || []; },
      historyTasks() { return (this.historyData && this.historyData.tasks) || []; },
      activeWorkspace() { return (this.ws && this.ws.active) ? this.ws.active : null; },
      wsWorkspaceList() { return (this.ws && this.ws.workspaces) || []; },
      scopedTasks() {
        const all = this.taskData || [];
        if (!this.ws || !this.ws.configured) return all;
        if (!this.wsScopeOnly) return all;
        return all.filter(t => t.ownerType === 'mine' || t.ownerType === 'legacy_mine');
      },
      otherTaskCount() {
        const all = this.taskData || [];
        return all.filter(t => !(t.ownerType === 'mine' || t.ownerType === 'legacy_mine')).length;
      },
      myRunningCount() {
        return (this.taskData || []).filter(t => t.status === 'running' && (t.ownerType === 'mine' || t.ownerType === 'legacy_mine')).length;
      },
      hiddenRuns() { return this.scopedTasks.filter(t => this.isHiddenRun(t)); },
      visibleTasks() {
        const rows = this.showHiddenRuns ? this.hiddenRuns : this.scopedTasks.filter(t => !this.isHiddenRun(t));
        const q = this.taskQuery.trim().toLowerCase();
        return q ? rows.filter(t => [t.name,t.node,t.taskUuid,t.id].join(' ').toLowerCase().includes(q)) : rows;
      },
      chosenRuns() {
        return this.visibleTasks.filter(t => this.canHideRun(t) && this.selectedRuns.includes(this.runKey(t)));
      },
      currentAlerts() {
        return this.showHiddenRuns ? [] : this.visibleTasks.filter(t => ['failed', 'stalled'].includes(t.status));
      },
      anomalyTasks() { return this.currentAlerts.filter(t => !this.taskPrefs[this.alertKey(t)]); },
      browserTasks() { return (this.taskData || []).filter(t => t.workspace && t.taskUuid && t.ownerType === 'mine'); },
      remoteSelectedList() {
        const d = this.remoteFilesDlg || {};
        return (d.entries || []).filter(e => d.selected && d.selected[e.path]);
      },
      remoteSelectedCount() { return this.remoteSelectedList.length; },
      remoteSelectedSize() { return this.remoteSelectedList.reduce((a, e) => a + (e.size || 0), 0); },
      gpuWarnView() {
        const i = this.gpuWarnDlg.info;
        if (!i) return null;
        const g = (i.gpus && i.gpus[0]) || {};
        const pre = this.submitDlg.pre || {};
        return {
          node: i.node || this.submitDlg.node || '—',
          device: g.name || pre.gpu_name || 'GPU',
          util: g.util != null ? g.util : '—',
          memUsed: g.mem_used != null ? g.mem_used : '—',
          memTotal: g.mem_total != null ? g.mem_total : '—',
          processes: i.processes || []
        };
      },
      // ---- curves (depend on themeTick to rebuild colors on theme switch)
      curves() { return this.curvesDlg.data; },
      curveT() { const _ = this.themeTick; const c = this.curves; if (!c) return null; if (c.kind === 'vasp') { if (!c.T || !c.T.some(v => v != null)) return null; } return this.lineOpt('温度 T (K)', c.time_ps, c.T, PAL.T, 'ps', 'K'); },
      curveP() { const _ = this.themeTick; const c = this.curves; if (!c || c.kind !== 'gpumd') return null; return this.lineOpt('压力 P (GPa)', c.time_ps, c.P, PAL.P, 'ps', 'GPa'); },
      curveV() { const _ = this.themeTick; const c = this.curves; if (!c || c.kind !== 'gpumd') return null; return this.lineOpt('体积 V (Å³)', c.time_ps, c.V, PAL.V, 'ps', 'Å³'); },
      curveE() {
        const _ = this.themeTick; const c = this.curves;
        if (!c) return null;
        if (c.kind === 'gpumd') return this.lineOpt('能量 U / K+U (eV)', c.time_ps, c.E, PAL.E, 'ps', 'eV');
        if (c.kind === 'vasp') return this.lineOpt('能量 E0 (eV)', c.time_ps, c.E0, PAL.E, 'ps', 'eV');
        return null;
      },
      curveScf() {
        const _ = this.themeTick; const c = this.curves;
        if (!c || c.kind !== 'vasp' || !c.scf_last || !c.scf_last.length) return null;
        return this.scfOpt(c.scf_last);
      }
    },
    methods: {
      openPython(name, log = '') {
        this.pyRun = {visible:true, busy:false, path:this.sftp.path, name, log,
          node:'', args:'', output:'', error:''};
      },
      async pythonAction() {
        const r = this.pyRun;
        if (r.busy || !r.node) return;
        r.busy = true; r.error = '';
        const body = {node:r.node, path:r.path, name:r.log || r.name,
          args:r.args.split(/\r?\n/).filter(Boolean)};
        const call = action => api('/api/files/' + action, {method:'POST',
          headers:{'Content-Type':'application/json','X-AtomFlow-Files':'1'}, body:JSON.stringify(body)});
        try {
          if (!r.log) {
            const preview = await call('preview');
            const msg = [body.node + ' · CPU 后处理', body.path, preview.command,
              '日志：' + preview.log, '仅运行你信任的脚本。脚本可能修改当前目录中的文件。'].join('\n');
            try {
              await EP.ElMessageBox.confirm(Vue.h('pre', {style:'white-space:pre-wrap;overflow-wrap:anywhere'}, msg),
                '确认后台运行', {confirmButtonText:'确认运行',cancelButtonText:'取消',type:'warning'});
            } catch (_) { return; }
            if (!r.visible || !this.sftp.visible) return;
            body.token = preview.token; body.confirm = true;
            r.log = preview.log;
            const res = await call('run');
            if (!/PID=\d+/.test(res.output)) throw Error('未收到启动进程号');
            r.output = '已启动 ' + res.output + '，请刷新日志查看退出码。';
          } else {
            const res = await call('log');
            r.output = res.output || '暂无输出，请稍后刷新。';
          }
        } catch (e) {
          r.error = (body.confirm ? '启动未确认，请先检查日志，避免重复运行。' : '') + e.message;
        } finally { r.busy = false; }
      },
      closeRemote() {
        const f = this.sftp, browser = f.browser;
        f.browser = null;
        f.cache.clear();
        f.path = f.input = f.parent = f.notice = f.error = '';
        f.entries = [];
        f.visible = f.busy = false;
        if (browser) api('/api/files/close', {method:'POST', keepalive:true,
          headers:{'Content-Type':'application/json','X-AtomFlow-Files':'1'},
          body:JSON.stringify({browser})}).catch(() => {});
      },
      async manageRemote(op, arg) {
        const f = this.sftp;
        if (f.busy) return;
        if (op === 'open') {
          this.closeRemote();
          f.browser = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,'0')).join('');
        }
        const browser = f.browser;
        if (!browser) return;
        const call = (action, body) => api('/api/files/' + action, {
          method: 'POST', headers: {'Content-Type':'application/json','X-AtomFlow-Files':'1'},
          body: JSON.stringify(body)
        });
        f.busy = true;
        f.error = ''; f.notice = '';
        try {
          let path = f.path;
          if (op === 'open') {
            f.visible = true;
            f.path = f.input = path = '';
            f.entries = [];
          } else if (op === 'list' || op === 'refresh') {
            path = arg;
          } else if (op === 'download') {
            if (!window.confirm('下载到本机 Downloads/AtomFlow？文件夹将递归下载。\\n' + arg)) return;
            const result = await call(op, {path, name:arg});
            if (browser !== f.browser) return;
            f.notice = '已下载至 ' + result.destDir;
            return;
          } else if (op === 'upload') {
            const file = arg.files[0];
            arg.value = '';
            if (!file) return;
            if (file.size > 16 * 1024 * 1024) throw Error('单文件上传上限为 16 MiB');
            if (f.entries.some(e => e.name === file.name)) throw Error('已有同名文件，请先在本地改名');
            if (!window.confirm('仅上传，不执行。确认目标目录属于你本人：\\n' + path + '/' + file.name)) return;
            const data = await new Promise((resolve, reject) => {
              const reader = new FileReader();
              reader.onload = () => resolve(reader.result.split(',')[1]);
              reader.onerror = () => reject(Error('无法读取文件'));
              reader.readAsDataURL(file);
            });
            if (!f.visible || browser !== f.browser) return;
            f.cache.clear();
            await call(op, {path, name:file.name, data});
            if (browser !== f.browser) return;
            f.notice = '已上传 ' + file.name;
          }
          const hit = op === 'list' && f.cache.get(path);
          const cached = hit && Date.now() - hit.at < 15000;
          if (op === 'refresh') f.cache.delete(path);
          const result = cached ? hit.result : await call('list', {path, browser});
          if (browser !== f.browser) return;
          if (!cached && result.entries.length <= 2000) {
            f.cache.delete(result.path);
            if (f.cache.size >= 16) f.cache.delete(f.cache.keys().next().value);
            f.cache.set(result.path, {at:Date.now(), result});
          }
          f.path = f.input = result.path;
          f.parent = result.parent;
          f.entries = result.entries;
          if (cached) f.notice = '已显示最近 15 秒内的缓存，点击「打开 / 刷新」获取最新内容';
          else if (op === 'refresh') f.notice = '目录已刷新 · ' + new Date().toLocaleTimeString();
        } catch (err) {
          if (browser !== f.browser) return;
          f.input = f.path;
          f.error = err.message;
        } finally { if (browser === f.browser) f.busy = false; }
      },
      // ---------- auth / login / servers ----------
      resetMainData() {
        this.pyRun.visible = false;
        this.closeRemote();
        this.ov = null; this.monitor = null; this.monitorQuery = ''; this.monitorTab = 'all'; this.monitorMode = 'auto'; this.sessionEpoch++; this.taskHint = '';
        this.nodeData = { nodes: [], disks: [], generated_at: null };
        this.taskData = []; this.pkgData = null; this.resultsData = null; this.historyData = null;
        this.lastUpdate = null; this.errorMsg = '';
        this.logDlg.visible = false; this.curvesDlg.visible = false; this.procsDlg.visible = false;
        this.submitDlg.visible = false; this.anomalyDlg.visible = false; this.gpuWarnDlg.visible = false;
        this.wsWizard.visible = false; this.wsBrowser.visible = false; this.localBrowser.visible = false;
        this.customSubmitDlg.visible = false; this.remoteFilesDlg.visible = false;
        this.ws = { loaded: false, configured: false, mock: false, active: null, workspaces: [], home: '', homeError: '',
                    sharedAccountWarning: '', deleteEnabled: false, terminateEnabled: false, note: '' };
        this.accountOpen = false;
        this.actionOut = ''; this.actionTitle = '';
      },
      navDisabled(key) {
        if (!this.isOffline) return false;
        return !['history', 'results', 'settings'].includes(key);
      },
      // ---------- 个人工作空间 ----------
      async loadWorkspace(force) {
        if (this.isOffline) return null;
        try {
          const st = await api('/api/workspace/state');
          if (st && st.ok !== false) {
            this.ws = Object.assign({}, this.ws, st, { loaded: true });
            return this.ws;
          }
        } catch (e) { /* 忽略瞬时错误，保留旧状态 */ }
        return this.ws;
      },
      openWsWizard(mode) {
        if (this.isOffline) { EP.ElMessage.info('离线模式不可配置工作空间'); return; }
        this.accountOpen = false;
        const act = this.activeWorkspace;
        this.wsWizard = {
          visible: true, mode: mode || (act ? 'edit' : 'first'),
          nickname: act ? (act.nickname || '') : '',
          identifier: act ? (act.identifier || '') : '',
          personalDir: act ? (act.remoteDir || '') : '',
          localResultDir: act ? (act.localResultDir || '') : '',
          relink: false, needsRelink: false, existing: null, saving: false, error: ''
        };
        if (!this.ws.loaded) this.loadWorkspace(true).then(st => {
          if (st && st.active && this.wsWizard.visible && !this.wsWizard.personalDir) {
            this.wsWizard.nickname = st.active.nickname || '';
            this.wsWizard.identifier = st.active.identifier || '';
            this.wsWizard.personalDir = st.active.remoteDir || '';
            this.wsWizard.localResultDir = st.active.localResultDir || '';
          }
        }).catch(() => {});
      },
      async openRemoteBrowser() {
        this.wsBrowser.visible = true; this.wsBrowser.error = ''; this.wsBrowser.newName = '';
        let start = this.wsWizard.personalDir || '';
        // 已选目录不存在时，从其父目录开始浏览
        await this.browseRemoteTo(start);
        if (this.wsBrowser.error && start) await this.browseRemoteTo('');
      },
      async browseRemoteTo(path) {
        this.wsBrowser.loading = true; this.wsBrowser.error = '';
        try {
          const r = await jpost('/api/workspace/browse', { path: path || '' });
          if (!r || r.ok === false) {
            this.wsBrowser.error = (r && r.error) || '无法浏览远程目录';
            if (path) { /* 保留当前视图 */ }
            return;
          }
          this.wsBrowser.path = r.path || '';
          this.wsBrowser.parent = r.parent || '';
          this.wsBrowser.roots = r.roots || [];
          this.wsBrowser.entries = r.entries || [];
        } catch (e) {
          this.wsBrowser.error = e.message || String(e);
        } finally { this.wsBrowser.loading = false; }
      },
      wsBrowseEnter(ent) {
        if (!ent || ent.escape || ent.allowed === false) { EP.ElMessage.warning('该符号链接指向共享家目录之外，禁止进入'); return; }
        this.browseRemoteTo(ent.path);
      },
      wsBrowseUp() { if (this.wsBrowser.parent) this.browseRemoteTo(this.wsBrowser.parent); },
      wsBrowsePick(path) {
        this.wsWizard.personalDir = path || this.wsBrowser.path;
        this.wsWizard.needsRelink = false; this.wsWizard.existing = null;
        this.wsBrowser.visible = false;
      },
      wsBrowseNewFolder() {
        const nm = (this.wsBrowser.newName || '').trim();
        if (!nm) { EP.ElMessage.warning('请输入新目录名称'); return; }
        if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(nm)) { EP.ElMessage.warning('目录名仅支持字母、数字、_ . -，且以字母或数字开头'); return; }
        const base = (this.wsBrowser.path || '').replace(/[\\/]+$/, '');
        this.wsBrowsePick(base + '/' + nm);
        EP.ElMessage.info('完成配置时将自动创建该个人目录');
      },
      async openLocalBrowser() {
        this.localBrowser.visible = true; this.localBrowser.error = '';
        await this.localBrowseTo(this.wsWizard.localResultDir || '');
      },
      async localBrowseTo(path) {
        this.localBrowser.loading = true; this.localBrowser.error = '';
        try {
          const r = await jpost('/api/workspace/local_browse', { path: path || '' });
          if (!r || r.ok === false) { this.localBrowser.error = (r && r.error) || '无法读取本机目录'; return; }
          this.localBrowser.path = r.path || '';
          this.localBrowser.parent = r.parent || '';
          this.localBrowser.roots = r.roots || [];
          this.localBrowser.entries = r.entries || [];
        } catch (e) { this.localBrowser.error = e.message || String(e); }
        finally { this.localBrowser.loading = false; }
      },
      localBrowseUp() { if (this.localBrowser.parent) this.localBrowseTo(this.localBrowser.parent); },
      localBrowsePick(path) {
        this.wsWizard.localResultDir = path || this.localBrowser.path;
        this.localBrowser.visible = false;
      },
      async submitWsSetup(forceRelink) {
        const w = this.wsWizard;
        const nickname = (w.nickname || '').trim();
        const identifier = (w.identifier || '').trim();
        const personalDir = (w.personalDir || '').trim();
        if (!nickname) { w.error = '请填写个人昵称'; return; }
        if (!/^[A-Za-z][A-Za-z0-9_.-]{1,31}$/.test(identifier)) { w.error = '个人标识需为 2-32 位字母数字（以字母开头，可含 _ . -）'; return; }
        const absDir = personalDir && (personalDir[0] === '/' || (personalDir.length > 2 && /^[A-Za-z]$/.test(personalDir[0]) && personalDir[1] === ':' && (personalDir[2] === '/' || personalDir[2].charCodeAt(0) === 92)));
        if (!absDir) { w.error = '个人目录需填写远程绝对路径（例如通过「浏览远程目录」选择）'; return; }
        w.saving = true; w.error = '';
        try {
          const r = await jpost('/api/workspace/setup', {
            nickname, identifier, personalDir, localResultDir: (w.localResultDir || '').trim(),
            relink: !!(forceRelink || w.relink)
          });
          if (!r || r.ok === false) { w.error = (r && r.error) || '保存工作空间配置失败'; return; }
          if (r.needsRelink) {
            w.needsRelink = true; w.existing = r.existing || {};
            if (r.resolvedDir) w.personalDir = r.resolvedDir;
            return;
          }
          this.ws = Object.assign({}, this.ws, r, { loaded: true });
          w.visible = false;
          EP.ElMessage.success(r.relinked ? '已重新关联已有个人工作空间' : '个人工作空间已创建');
          await this.refresh(true);
        } catch (e) { w.error = e.message || String(e); }
        finally { w.saving = false; }
      },
      async activateWorkspace(w) {
        if (!w || !w.uuid) return;
        this.accountOpen = false;
        try {
          const r = await jpost('/api/workspace/activate', { uuid: w.uuid });
          if (!r || r.ok === false) { EP.ElMessage.error((r && r.error) || '切换工作空间失败'); return; }
          this.ws = Object.assign({}, this.ws, r, { loaded: true });
          this.page = 'tasks';
          EP.ElMessage.success('已切换到工作空间：' + (w.nickname || w.identifier));
          await this.refresh(true);
        } catch (e) { EP.ElMessage.error('切换工作空间失败：' + (e.message || e)); }
      },
      async refreshServers() {
        try { this.servers = (await api('/api/servers')).servers || []; } catch (e) { /* ignore */ }
      },
      async bootAuth() {
        await this.refreshServers();
        let st = null;
        try { st = await api('/api/auth/state'); } catch (e) { st = null; }
        if (st) this.auth = Object.assign({}, this.auth, st, { ready: true });
        if (st && st.loggedIn) { this.login.error = ''; this.enterMain(); return; }
        if (st && st.autoLoginAvailable) {
          this.bootMsg = '检测到自动登录，正在验证连接…';
          try {
            const r = await jpost('/api/auth/auto', {});
            if (r && r.ok) {
              this.bootMsg = ''; this.login.error = '';
              this.auth = Object.assign({}, this.auth, r.state || {}, { loggedIn: true, offline: false, ready: true });
              await this.refreshServers();
              this.enterMain();
              return;
            }
            this.login.error = (r && r.error) || '自动登录失败，请重新连接';
          } catch (e) { this.login.error = '自动登录失败：' + (e && e.message ? e.message : e); }
          this.bootMsg = '';
        }
        this.prefillLogin();
      },
      prefillLogin(profile) {
        let p = profile;
        if (!p) {
          const act = (this.auth && this.auth.profile) || null;
          const aid = act ? act.id : ((this.servers.find(s => s.active) || {}).id);
          p = this.servers.find(s => s.id === aid) || this.servers[0] || null;
        }
        if (p) this.applyProfileToLogin(p);
        else this.login = Object.assign(this.login, { profileId: '', name: '', host: '', port: 22, user: '', password: '', showPwd: false, rememberPassword: true, autoLogin: false, jumpEnabled: false, jumpHost: '', jumpPort: 22, jumpUser: '', jumpPassword: '', showJumpPwd: false, error: this.login.error || '', needFp: false, fp: '', jfp: '' });
      },
      applyProfileToLogin(p) {
        const j = p.jump || {};
        const keepErr = this.login.error || '';
        this.login = {
          profileId: p.id || '', name: p.name || '', host: p.host || '', port: p.port || 22, user: p.user || '',
          password: '', showPwd: false,
          rememberPassword: p.hasStoredPassword ? true : !!p.rememberPassword,
          autoLogin: !!p.autoLogin,
          jumpEnabled: !!j.enabled, jumpHost: j.host || '', jumpPort: j.port || 22, jumpUser: j.user || '',
          jumpPassword: '', showJumpPwd: false,
          error: keepErr, needFp: false, fp: '', jfp: ''
        };
      },
      selectSavedServer(p) { this.applyProfileToLogin(p); this.login.error = ''; this.savedOpen = false; },
      validateLogin() {
        const l = this.login;
        const host = String(l.host || '').trim();
        if (!host) return '请输入服务器地址';
        if (/[\s/\\]/.test(host)) return '服务器地址不能包含空白或斜杠';
        const port = parseInt(l.port, 10);
        if (!isFinite(port) || port < 1 || port > 65535) return 'SSH 端口必须是 1-65535 的整数';
        if (!String(l.user || '').trim()) return '请输入用户名';
        const savedPwd = !!this.loginHasSavedPwd;
        if (!l.password && !savedPwd) return '请输入密码';
        if (!l.rememberPassword && !l.password) return '未勾选「记住密码」时请输入密码（不会使用已保存密码）';
        if (l.jumpEnabled) {
          const jh = String(l.jumpHost || '').trim();
          if (!jh) return '请输入跳板机地址';
          if (/[\s/\\]/.test(jh)) return '跳板机地址不能包含空白或斜杠';
          if (!String(l.jumpUser || '').trim()) return '请输入跳板机用户名';
          const savedJump = !!this.loginHasSavedJumpPwd;
          if (!l.jumpPassword && !savedJump) return '请输入跳板机密码';
          if (!l.rememberPassword && !l.jumpPassword) return '未勾选「记住密码」时请输入跳板机密码';
        }
        return '';
      },
      buildConnectPayload(trustFp, trustJfp) {
        const l = this.login;
        const payload = {
          password: l.password || '',
          jump_password: l.jumpPassword || '',
          rememberPassword: !!l.rememberPassword,
          autoLogin: !!l.autoLogin,
          profile: {
            name: String(l.name || '').trim() || String(l.host || '').trim(),
            host: String(l.host || '').trim(),
            port: parseInt(l.port, 10) || 22,
            user: String(l.user || '').trim(),
            jump: {
              enabled: !!l.jumpEnabled,
              host: String(l.jumpHost || '').trim(),
              port: parseInt(l.jumpPort, 10) || 22,
              user: String(l.jumpUser || '').trim()
            }
          }
        };
        if (l.profileId) { payload.profile_id = l.profileId; payload.profile.id = l.profileId; }
        if (trustFp) payload.trustFingerprint = trustFp;
        if (trustJfp) payload.trustJumpFingerprint = trustJfp;
        return payload;
      },
      async submitLogin() {
        if (this.login.busy) return;
        const v = this.validateLogin();
        if (v) { this.login.error = v; return; }
        this.login.error = '';
        this.login.busy = true;
        try {
          const r = await jpost('/api/auth/connect', this.buildConnectPayload('', ''));
          await this.handleConnectResult(r);
        } catch (e) {
          this.login.error = '连接失败：' + (e && e.message ? e.message : e);
        } finally { this.login.busy = false; }
      },
      async handleConnectResult(r) {
        if (r && r.ok) {
          this.login.password = ''; this.login.jumpPassword = '';
          this.auth = Object.assign({}, this.auth, r.state || {}, { loggedIn: true, offline: false, ready: true });
          await this.refreshServers();
          EP.ElMessage.success('连接成功');
          this.enterMain();
          return;
        }
        if (r && r.code === 'needs_fingerprint_confirm') {
          this.fpDlg = { visible: true, fingerprint: r.fingerprint || '', jumpFingerprint: r.jumpFingerprint || '', host: this.login.host, port: this.login.port, user: this.login.user, busy: false, error: '' };
          return;
        }
        this.login.error = (r && r.error) || '连接失败';
      },
      cancelFp() {
        this.fpDlg.visible = false;
        this.login.error = '已取消信任主机指纹，未保存指纹与凭据';
      },
      async confirmFp() {
        if (this.fpDlg.busy) return;
        this.fpDlg.busy = true; this.fpDlg.error = '';
        try {
          const r = await jpost('/api/auth/connect', this.buildConnectPayload(this.fpDlg.fingerprint, this.fpDlg.jumpFingerprint));
          if (r && r.ok) {
            this.fpDlg.visible = false;
            this.login.password = ''; this.login.jumpPassword = '';
            this.auth = Object.assign({}, this.auth, r.state || {}, { loggedIn: true, offline: false, ready: true });
            await this.refreshServers();
            EP.ElMessage.success('主机指纹已确认，连接成功');
            this.enterMain();
          } else if (r && r.code === 'needs_fingerprint_confirm') {
            this.fpDlg.fingerprint = r.fingerprint || this.fpDlg.fingerprint;
            this.fpDlg.jumpFingerprint = r.jumpFingerprint || this.fpDlg.jumpFingerprint;
            this.fpDlg.error = '主机返回了新的指纹，请重新核对';
          } else {
            this.fpDlg.error = (r && r.error) || '连接失败';
          }
        } catch (e) {
          this.fpDlg.error = '连接失败：' + (e && e.message ? e.message : e);
        } finally { this.fpDlg.busy = false; }
      },
      async enterOffline() {
        try {
          const r = await jpost('/api/auth/offline', {});
          this.auth = Object.assign({}, this.auth, r.state || {}, { offline: true, loggedIn: false, ready: true });
          this.login.password = ''; this.login.jumpPassword = '';
          this.page = 'history';
          this.enterMain();
          EP.ElMessage.info('已进入离线模式，仅显示本地历史任务与计算结果');
        } catch (e) { this.login.error = '离线进入失败：' + (e && e.message ? e.message : e); }
      },
      setLite(enabled) {
        this.lite = enabled;
        this.monitorTab = 'all';
        try { localStorage.setItem('af_lite', enabled ? '1' : '0'); } catch (_) {}
        if (this.entered && !enabled && !this.isOffline) {
          this.loadMeta().catch(() => {});
          this.loadWorkspace();
        }
      },
      enterMain() {
        this.entered = true;
        this.bootMsg = '';
        this.accountOpen = false;
        this.stopAtomAnim();
        this.errorMsg = '';
        const h = (location.hash || '').replace('#', '');
        if (this.isOffline) this.page = 'history';
        else if (this.lite) this.page = 'monitor';
        else if (h && this.nav.some(n => n.key === h)) this.page = h;
        else this.page = 'overview';
        if (this.liteActive) {
          this.$nextTick(() => this.refresh(true));
          return;
        }
        this.loadMeta().catch(() => {});
        this.loadSettings().then(s => {
          if (s && s.refresh_seconds) this.refreshSec = s.refresh_seconds;
        }).catch(() => {});
        this.$nextTick(() => { this.refresh(true); });
        if (!this.isOffline) {
          this.loadWorkspace().then(st => {
            if (st && !st.configured && this.entered && !this.isOffline && !this.liteActive) this.openWsWizard('first');
          }).catch(() => {});
        } else {
          this.ws = Object.assign({}, this.ws, { loaded: true, configured: false });
        }
      },
      async leaveMain(msg) {
        this.entered = false;
        this.accountOpen = false;
        this.serverMgr.visible = false;
        this.resetMainData();
        this.page = 'overview';
        try { const st = await api('/api/auth/state'); this.auth = Object.assign({}, this.auth, st, { ready: true }); } catch (e) { /* ignore */ }
        await this.refreshServers();
        this.prefillLogin();
        if (msg) this.login.error = msg;
        this.$nextTick(() => this.startAtomAnim());
      },
      async doLogout() {
        this.accountOpen = false;
        try {
          const r = await jpost('/api/auth/logout', { clearCredential: false });
          this.auth = Object.assign({}, this.auth, r.state || {}, { loggedIn: false, offline: false, ready: true });
          await this.refreshServers();
          this.entered = false;
          this.resetMainData();
          this.page = 'overview';
          this.prefillLogin();
          EP.ElMessage.success('已退出登录');
          this.$nextTick(() => this.startAtomAnim());
        } catch (e) { EP.ElMessage.error('退出登录失败：' + (e && e.message ? e.message : e)); }
      },
      async bumpServersUi() {
        try { const st = await api('/api/auth/state'); this.auth = Object.assign({}, this.auth, st); } catch (e) { /* ignore */ }
      },
      async clearCredential(profileId) {
        const pid = profileId || (this.activeProfile && this.activeProfile.id);
        if (!pid) return;
        try {
          await EP.ElMessageBox.confirm('清除该服务器在本机保存的 DPAPI 加密密码？清除后下次连接需要重新输入密码（不影响远端任务）。', '清除凭据', { confirmButtonText: '清除', cancelButtonText: '取消', type: 'warning' });
        } catch (e) { return; }
        this.accountOpen = false; this.serverMgr.busyId = pid;
        try {
          const r = await jpost('/api/auth/clear-credential', { profile_id: pid });
          if (!r.ok) { EP.ElMessage.error(r.error || '清除凭据失败'); return; }
          await this.refreshServers();
          if (r.state) this.auth = Object.assign({}, this.auth, r.state);
          EP.ElMessage.success('已清除该服务器的保存凭据');
          if (this.entered && !this.auth.loggedIn && !this.auth.offline) { await this.leaveMain('凭据已清除，请重新登录'); }
          else if (!this.entered) this.prefillLogin();
          else await this.bumpServersUi();
        } catch (e) { EP.ElMessage.error('清除凭据失败：' + (e && e.message ? e.message : e)); }
        finally { this.serverMgr.busyId = ''; }
      },
      async clearFingerprint(profileId) {
        const pid = profileId || (this.activeProfile && this.activeProfile.id);
        if (!pid) return;
        try {
          await EP.ElMessageBox.confirm('清除该服务器已信任的 SSH 主机指纹？清除后下次连接必须重新人工核对指纹（不影响远端任务）。', '清除主机指纹', { confirmButtonText: '清除', cancelButtonText: '取消', type: 'warning' });
        } catch (e) { return; }
        this.accountOpen = false; this.serverMgr.busyId = pid;
        try {
          const r = await jpost('/api/auth/clear-fingerprint', { profile_id: pid });
          if (!r.ok) { EP.ElMessage.error(r.error || '清除指纹失败'); return; }
          await this.refreshServers();
          if (r.state) this.auth = Object.assign({}, this.auth, r.state);
          EP.ElMessage.success('已清除主机指纹（下次连接需重新人工确认）');
          if (this.entered && !this.auth.loggedIn && !this.auth.offline) { await this.leaveMain('主机指纹已清除，请重新连接并确认指纹'); }
          else if (!this.entered) this.prefillLogin();
          else await this.bumpServersUi();
        } catch (e) { EP.ElMessage.error('清除指纹失败：' + (e && e.message ? e.message : e)); }
        finally { this.serverMgr.busyId = ''; }
      },
      async switchServer(p) {
        this.accountOpen = false; this.serverMgr.visible = false;
        if (!p) return;
        if (this.isOffline) { this.prefillLogin(p); await this.leaveMain(''); return; }
        if (this.activeProfile && p.id === this.activeProfile.id) return;
        this.closeRemote();
        const prevProfileId = this.login.profileId;
        this.prefillLogin(p);
        const j = p.jump || {};
        const jumpReady = !j.enabled || (p.hasStoredJumpPassword && p.hasJumpFingerprint);
        if (p.hasStoredPassword && p.hasFingerprint && jumpReady) {
          this.bootMsg = '正在切换到 ' + p.name + ' …';
          try {
            const r = await jpost('/api/auth/connect', { profile_id: p.id, rememberPassword: true, autoLogin: !!p.autoLogin });
            this.bootMsg = '';
            if (r && r.ok) {
              this.auth = Object.assign({}, this.auth, r.state || {}, { loggedIn: true, offline: false, ready: true });
              await this.refreshServers();
              this.resetMainData();
              this.entered = true;
              this.page = this.lite ? 'monitor' : 'overview';
              if (!this.lite) this.loadMeta().catch(() => {});
              this.$nextTick(() => this.refresh(true));
              EP.ElMessage.success('已切换到 ' + p.name);
              return;
            }
            this.entered = false;
            this.resetMainData();
            if (this.auth) this.auth.loggedIn = false;
            this.login.error = (r && r.error) || '切换服务器失败';
          } catch (e) {
            this.bootMsg = '';
            this.entered = false; this.resetMainData();
            if (this.auth) this.auth.loggedIn = false;
            this.login.error = '切换服务器失败：' + (e && e.message ? e.message : e);
          }
          this.refreshServers();
          this.$nextTick(() => this.startAtomAnim());
        } else {
          this.entered = false;
          this.resetMainData();
          if (this.auth) { this.auth.loggedIn = false; this.auth.offline = false; }
          this.login.error = '';
          this.$nextTick(() => this.startAtomAnim());
        }
      },
      // ---------- server manager dialog ----------
      openServerMgr(mode, p) {
        this.accountOpen = false; this.savedOpen = false;
        this.serverMgr.error = '';
        this.serverMgr.visible = true;
        if (mode === 'edit' && p) { this.serverMgr.mode = 'edit'; this.serverMgr.editing = this.blankServer(p); }
        else if (mode === 'new') { this.serverMgr.mode = 'edit'; this.serverMgr.editing = this.blankServer(null); }
        else { this.serverMgr.mode = 'list'; this.serverMgr.editing = null; }
        this.refreshServers();
      },
      labNodes() {
        return Array.from({length:17}, (_, i) => 'node' + String(i + 4).padStart(2, '0'));
      },
      blankServer(p) {
        const base = p || {};
        const j = base.jump || {};
        const act = this.activeProfile || {};
        const isEdit = !!p;
        return {
          id: base.id || '', name: base.name || '', host: base.host || '', port: base.port || 22, user: base.user || '',
          authMethod: base.authMethod || 'password', password: '', jump_password: '',
          jumpEnabled: !!j.enabled, jumpHost: j.host || '', jumpPort: j.port || 22, jumpUser: j.user || '',
          nodesText: ((base.nodes != null ? base.nodes : (isEdit ? [] : this.labNodes()))).join(' '),
          remoteBase: base.remoteBase || (isEdit ? '' : (act.remoteBase || '')),
          remoteIncoming: base.remoteIncoming || 'incoming', remoteRuns: base.remoteRuns || 'runs',
          localRoot: base.localRoot || (isEdit ? '' : (act.localRoot || '')),
          pkgDir: base.pkgDir || (isEdit ? '' : (act.pkgDir || '')),
          resultDir: base.resultDir || (isEdit ? '' : (act.resultDir || '')),
          backupDir: base.backupDir || (isEdit ? '' : (act.backupDir || '')),
          repo: base.repo != null ? base.repo : (isEdit ? '' : (act.repo || '')),
          branch: base.branch || (isEdit ? 'main' : (act.branch || 'main')),
          repoDir: base.repoDir || (isEdit ? '' : (act.repoDir || '')),
          repoPath: base.repoPath != null ? base.repoPath : (isEdit ? '' : 'results'),
          gpumdPath: base.gpumdPath || '', vaspPath: base.vaspPath || '',
          rememberPassword: isEdit ? !!base.hasStoredPassword : (base.rememberPassword == null ? true : !!base.rememberPassword),
          autoLogin: !!base.autoLogin,
          hasStoredPassword: !!base.hasStoredPassword, hasStoredJumpPassword: !!base.hasStoredJumpPassword,
          hasFingerprint: !!base.hasFingerprint, fingerprintMasked: base.fingerprintMasked || ''
        };
      },
      editServer(p) { this.serverMgr.error = ''; this.serverMgr.mode = 'edit'; this.serverMgr.editing = this.blankServer(p); },
      newServer() { this.serverMgr.error = ''; this.serverMgr.mode = 'edit'; this.serverMgr.editing = this.blankServer(null); },
      backServerList() { this.serverMgr.error = ''; this.serverMgr.mode = 'list'; this.serverMgr.editing = null; this.refreshServers(); },
      async saveServer() {
        const e = this.serverMgr.editing;
        if (!e || this.serverMgr.saving) return;
        this.serverMgr.error = '';
        const body = {
          name: String(e.name || '').trim(), host: String(e.host || '').trim(), port: parseInt(e.port, 10) || 22,
          user: String(e.user || '').trim(), authMethod: e.authMethod || 'password',
          jump: { enabled: !!e.jumpEnabled, host: String(e.jumpHost || '').trim(), port: parseInt(e.jumpPort, 10) || 22, user: String(e.jumpUser || '').trim() },
          nodes: String(e.nodesText || '').split(/[\s,;，；]+/).filter(Boolean),
          remoteBase: String(e.remoteBase || '').trim(), remoteIncoming: e.remoteIncoming || 'incoming', remoteRuns: e.remoteRuns || 'runs',
          localRoot: String(e.localRoot || '').trim(), pkgDir: String(e.pkgDir || '').trim(), resultDir: String(e.resultDir || '').trim(),
          backupDir: String(e.backupDir || '').trim(),
          repo: String(e.repo || '').trim(), branch: String(e.branch || 'main').trim(), repoDir: String(e.repoDir || '').trim(), repoPath: String(e.repoPath || '').trim(),
          gpumdPath: String(e.gpumdPath || '').trim(), vaspPath: String(e.vaspPath || '').trim(),
          rememberPassword: !!e.rememberPassword, autoLogin: !!e.autoLogin
        };
        if (e.password) body.password = e.password;
        if (e.jump_password) body.jump_password = e.jump_password;
        this.serverMgr.saving = true;
        try {
          const r = e.id
            ? await api('/api/servers/' + encodeURIComponent(e.id), { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
            : await jpost('/api/servers', body);
          if (!r || r.ok === false) { this.serverMgr.error = (r && r.error) || '保存失败'; return; }
          await this.refreshServers();
          await this.bumpServersUi();
          EP.ElMessage.success('服务器配置已保存');
          this.serverMgr.mode = 'list';
          this.serverMgr.editing = null;
          if (!this.entered) this.prefillLogin();
          else if (this.auth && this.auth.profile) this.loadMeta().catch(() => {});
        } catch (err) {
          this.serverMgr.error = err && err.message ? err.message : String(err);
        } finally { this.serverMgr.saving = false; }
      },
      async deleteServer(p) {
        if (!p) return;
        try {
          await EP.ElMessageBox.confirm('删除服务器配置「' + p.name + '」将同时删除该服务器在本机保存的 DPAPI 凭据与主机指纹（不影响远端服务器及正在运行的任务），确定删除？', '删除服务器', { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' });
        } catch (e) { return; }
        this.serverMgr.busyId = p.id;
        try {
          const res = await api('/api/servers/' + encodeURIComponent(p.id), { method: 'DELETE' });
          if (!res || res.ok === false) { EP.ElMessage.error((res && res.error) || '删除失败'); return; }
          await this.refreshServers();
          if (res.state) {
            this.auth = Object.assign({}, this.auth, res.state);
            if (this.entered && !res.state.loggedIn && !res.state.offline) { await this.leaveMain('当前服务器配置已删除，请重新选择服务器'); return; }
          }
          if (!this.entered) this.prefillLogin();
          EP.ElMessage.success('已删除服务器配置');
        } catch (e) { EP.ElMessage.error('删除失败：' + (e && e.message ? e.message : e)); }
        finally { this.serverMgr.busyId = ''; }
      },
      useServerFromMgr(p) {
        this.serverMgr.visible = false;
        if (this.entered) { this.switchServer(p); return; }
        this.applyProfileToLogin(p); this.login.error = '';
        this.$nextTick(() => this.startAtomAnim());
      },
      // ---------- atom background (canvas) ----------
      startAtomAnim() {
        this.stopAtomAnim();
        const canvas = this.$refs.atomCanvas;
        if (!canvas) return;
        const ctx = canvas.getContext('2d');
        if (!ctx) return;
        let w = 600, h = 600;
        const resize = () => {
          const r = canvas.parentElement ? canvas.parentElement.getBoundingClientRect() : { width: 600, height: 600 };
          const dpr = window.devicePixelRatio || 1;
          w = Math.max(200, r.width); h = Math.max(200, r.height);
          canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
          canvas.style.width = w + 'px'; canvas.style.height = h + 'px';
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        };
        resize();
        this._atomResize = resize;
        window.addEventListener('resize', resize);
        const particles = [];
        for (let i = 0; i < 46; i++) particles.push({ x: Math.random() * 900, y: Math.random() * 900, r: 1 + Math.random() * 2.2, a: 0.15 + Math.random() * 0.45, vx: (Math.random() - .5) * 0.25, vy: (Math.random() - .5) * 0.25, ph: Math.random() * 6.28 });
        const orbits = [
          { rx: 1.35, ry: 0.56, rot: 0.0, speed: 0.55, color: '56,189,248', n: 2 },
          { rx: 1.18, ry: 0.50, rot: 1.05, speed: -0.42, color: '99,102,241', n: 2 },
          { rx: 1.48, ry: 0.62, rot: -1.0, speed: 0.34, color: '52,211,153', n: 2 }
        ];
        const draw = (ts) => {
          if (!this._atomRaf) return;
          const t = ts / 1000;
          ctx.clearRect(0, 0, w, h);
          const cx = w * 0.5, cy = h * 0.47;
          const grd = ctx.createRadialGradient(cx, cy, 10, cx, cy, Math.max(w, h) * 0.66);
          grd.addColorStop(0, 'rgba(56,189,248,0.13)');
          grd.addColorStop(0.45, 'rgba(99,102,241,0.06)');
          grd.addColorStop(1, 'rgba(0,0,0,0)');
          ctx.fillStyle = grd; ctx.fillRect(0, 0, w, h);
          particles.forEach(p => {
            const px = ((p.x + t * p.vx * 30) % (w + 40) + w + 40) % (w + 40) - 20;
            const py = ((p.y + t * p.vy * 30) % (h + 40) + h + 40) % (h + 40) - 20;
            const tw = 0.55 + 0.45 * Math.sin(t * 1.3 + p.ph);
            ctx.beginPath(); ctx.arc(px, py, p.r, 0, Math.PI * 2);
            ctx.fillStyle = 'rgba(125,211,252,' + (p.a * tw).toFixed(3) + ')'; ctx.fill();
          });
          const R = Math.min(w, h) * 0.24;
          orbits.forEach((o, oi) => {
            ctx.save(); ctx.translate(cx, cy); ctx.rotate(o.rot + Math.sin(t * 0.25 + oi) * 0.08);
            ctx.beginPath(); ctx.ellipse(0, 0, R * o.rx, R * o.ry, 0, 0, Math.PI * 2);
            ctx.strokeStyle = 'rgba(' + o.color + ',0.28)'; ctx.lineWidth = 1.1; ctx.stroke();
            ctx.beginPath(); ctx.ellipse(0, 0, R * o.rx * 0.74, R * o.ry * 0.70, 0, 0, Math.PI * 2);
            ctx.strokeStyle = 'rgba(' + o.color + ',0.08)'; ctx.lineWidth = 8; ctx.stroke();
            for (let k = 0; k < o.n; k++) {
              const ang = t * o.speed + k * (Math.PI * 2 / o.n) + oi * 1.3;
              const ex = Math.cos(ang) * R * o.rx, ey = Math.sin(ang) * R * o.ry;
              const eg = ctx.createRadialGradient(ex, ey, 0, ex, ey, 14);
              eg.addColorStop(0, 'rgba(' + o.color + ',0.95)'); eg.addColorStop(1, 'rgba(' + o.color + ',0)');
              ctx.beginPath(); ctx.arc(ex, ey, 14, 0, Math.PI * 2); ctx.fillStyle = eg; ctx.fill();
              ctx.beginPath(); ctx.arc(ex, ey, 3.4, 0, Math.PI * 2); ctx.fillStyle = 'rgba(240,250,255,0.95)'; ctx.fill();
            }
            ctx.restore();
          });
          const pulse = 1 + 0.05 * Math.sin(t * 1.8);
          const ng = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 0.62);
          ng.addColorStop(0, 'rgba(186,230,253,0.98)');
          ng.addColorStop(0.35, 'rgba(56,189,248,0.85)');
          ng.addColorStop(1, 'rgba(56,189,248,0)');
          ctx.beginPath(); ctx.arc(cx, cy, R * 0.62 * pulse, 0, Math.PI * 2); ctx.fillStyle = ng; ctx.fill();
          ctx.beginPath(); ctx.arc(cx, cy, R * 0.22 * pulse, 0, Math.PI * 2); ctx.fillStyle = 'rgba(240,250,255,0.98)'; ctx.fill();
          for (let k = 0; k < 6; k++) {
            const ang = t * 0.12 + k * Math.PI / 3;
            const bx = cx + Math.cos(ang) * R * 0.95 * pulse, by = cy + Math.sin(ang) * R * 0.46 * pulse;
            ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(bx, by);
            ctx.strokeStyle = 'rgba(56,189,248,0.20)'; ctx.lineWidth = 1; ctx.stroke();
            ctx.beginPath(); ctx.arc(bx, by, 3.6, 0, Math.PI * 2); ctx.fillStyle = 'rgba(125,211,252,0.78)'; ctx.fill();
          }
          this._atomRaf = requestAnimationFrame(draw);
        };
        this._atomRaf = requestAnimationFrame(draw);
      },
      stopAtomAnim() {
        if (this._atomRaf) { cancelAnimationFrame(this._atomRaf); this._atomRaf = null; }
        if (this._atomResize) { window.removeEventListener('resize', this._atomResize); this._atomResize = null; }
      },
      // ---------- formatting ----------
      fmtClock(d) { if (!(d instanceof Date)) return String(d || ''); const p = n => String(n).padStart(2, '0'); return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds()); },
      fmtHms(sec) {
        if (sec == null || isNaN(sec)) return '未知';
        sec = Math.max(0, Math.round(Number(sec)));
        const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
        return String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
      },
      fmtBytes(n) {
        if (n == null) return '—';
        if (n < 1024) return n + ' B';
        if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
        if (n < 1073741824) return (n / 1048576).toFixed(1) + ' MB';
        return (n / 1073741824).toFixed(2) + ' GB';
      },
      fmtGB(mib) { return (mib / 1024).toFixed(1); },
      fmtMb(rss_kb) { return Math.round(rss_kb / 1024) + ' MB'; },
      fmtMs(ts) { if (!ts) return '—'; return this.fmtClock(new Date(ts * 1000)); },
      pctClass(v) { return v >= 90 ? 'c-red' : (v >= 70 ? 'c-amber' : 'c-blue'); },
      hasProg(t) { return t ? (t.progressKnown === false ? false : (t.progress != null)) : false; },
      statusText(s) { return ({ running: '🟢 运行中', completed: '🔵 已完成', failed: '🔴 异常退出', stalled: '🟠 疑似卡死', unreachable: '⚪ 无法连接', inactive: '未运行', unknown: '未知', online: '在线', offline: '离线' })[s] || s || '未知'; },
      kindText(k) { return ({ gpumd: 'GPUMD', vasp: 'VASP' })[k] || '—'; },
      needText(pkg) {
        const p = this.pkgs.find(x => x.name === pkg);
        const n = (p && p.need) || { cpu: '?', gpu: '?' };
        return 'CPU ' + n.cpu + ' 核 · GPU ' + n.gpu + ' 块';
      },
      nodeSummary(node) {
        const n = this.allNodes.find(x => x.node === node);
        if (!n) return '—';
        if (!n.online) return '离线 / 无响应';
        return n.model + ' · ' + n.phys + ' 核 · 内存可用 ' + n.mem_avail_gb + '/' + n.mem_total_gb + ' GB · 计算进程 ' + (n.compute ? n.compute.total : 0) + (n.has_gpu ? ' · ' + n.gpu_name : ' · 无 GPU');
      },
      // ---------- theme / nav ----------
      applyTheme() {
        document.documentElement.classList.toggle('dark', this.dark);
        try { localStorage.setItem('hf_theme', this.dark ? 'dark' : 'light'); } catch (e) { /* ignore */ }
        this.themeTick++;
      },
      toggleTheme() { this.dark = !this.dark; this.applyTheme(); },
      go(key) {
        if (!this.entered) return;
        if (this.navDisabled(key)) { EP.ElMessage.info('离线模式仅支持查看本地历史任务与计算结果'); return; }
        if (this.page === key && !this.errorMsg) { this.manualRefresh(); return; }
        // Let a read-only snapshot start even if the overview is still probing directories.
        if (this.loading && this.page === 'overview' && key === 'monitor') {
          this.loading = false;
          this.refreshId = null;
        }
        this.page = key;
        try { history.replaceState(null, '', '#' + key); } catch (e) { /* ignore */ }
        this.refresh(false);
      },
      // ---------- loading ----------
      async loadMeta() { this.meta = await api('/api/meta'); },
      async loadSettings() { this.settings = await api('/api/settings'); return this.settings; },
      async loadOverview(force, id) {
        const epoch = this.sessionEpoch;
        const ov = await api('/api/overview?resources_only=1' + (force ? '&force=1' : ''));
        if (id !== this.refreshId || epoch !== this.sessionEpoch || this.page !== 'overview') return;
        ov.tasks = this.ov ? this.ov.tasks : { running:'—', completed:'—', total:'—', runningList:[] };
        this.ov = ov;
        this.lastUpdate = new Date();
        this.taskHint = '正在更新任务…';
        try {
          const data = await api('/api/tasks' + (force ? '?force=1' : ''));
          if (id !== this.refreshId || epoch !== this.sessionEpoch) return;
          const rows = data.tasks || [];
          const runningList = rows.filter(t => t.status === 'running');
          this.ov.tasks = { total:rows.length, running:runningList.length, runningList,
                            completed:rows.filter(t => t.status === 'completed').length };
          this.taskHint = '';
        } catch (e) {
          if (id === this.refreshId && epoch === this.sessionEpoch) this.taskHint = '任务未更新';
          throw e;
        }
      },
      async loadNodes(force) { this.nodeData = await api('/api/nodes' + (force ? '?force=1' : '')); this.lastUpdate = new Date(); },
      async loadTasks(force) { const r = await api('/api/tasks' + (force ? '?force=1' : '')); this.taskData = r.tasks || []; this.lastUpdate = new Date(); },
      async loadPackages(force) { this.pkgData = await api('/api/packages' + (force ? '?force=1' : '')); this.lastUpdate = new Date(); },
      async loadResults(force) { this.resultsData = await api('/api/results' + (force ? '?force=1' : '')); this.lastUpdate = new Date(); },
      async loadHistory() {
        this.historyData = await api('/api/history');
        if (this.isOffline) { this.taskData = (this.historyData && this.historyData.tasks) || []; }
        this.lastUpdate = new Date();
      },
      async manualRefresh() {
        if (this.loading) { EP.ElMessage.info('正在刷新，请稍候'); return; }
        const page = this.page;
        await this.refresh(true);
        if (page !== this.page) return;
        if (this.errorMsg) EP.ElMessage.error('刷新失败：' + this.errorMsg);
        else EP.ElMessage.success({message:'刷新完成', duration:1500});
      },
      async refresh(force) {
        if (!this.entered) return;
        if (this.loading) return;
        if (this.isOffline && !['history', 'results', 'settings'].includes(this.page)) { this.page = 'history'; }
        this.errorMsg = '';
        const p = this.page;
        const epoch = this.sessionEpoch;
        const id = this.refreshId = Symbol();
        try {
          this.loading = true;
          if (p === 'overview') { await this.loadOverview(force, id); }
          else if (p === 'studio' && force && this.$refs.studio) { await this.$refs.studio.reload(); }
          else if (p === 'monitor') {
            const snapshot = await api('/api/monitor?mode=' + this.monitorMode);
            if (epoch === this.sessionEpoch && this.page === p) {
              this.monitor = snapshot;
              this.lastUpdate = new Date();
            }
          }
          else if (p === 'nodes' || p === 'gpu') { await this.loadNodes(force); }
          else if (p === 'tasks') { await this.loadTasks(force); }
          else if (p === 'packages') { await this.loadPackages(force); await this.loadNodes(force); }
          else if (p === 'results') { await this.loadResults(force); await this.loadNodes(force); }
          else if (p === 'history') { await this.loadHistory(); }
          else if (p === 'sync') { await this.loadMeta(); await this.loadPackages(force); await this.loadResults(force); if (!this.repoPathDirty) { const ap = this.activeProfile; this.repoPathDraft = ap ? (ap.repoPath != null ? ap.repoPath : '计算结果') : ''; } }
          else if (p === 'settings') {
            await this.loadMeta(); await this.loadSettings();
            if (!this.isOffline) await this.loadNodes(force);
          }
        } catch (e) {
          if (id === this.refreshId && epoch === this.sessionEpoch) this.errorMsg = (e && e.message) || String(e);
        } finally {
          if (id === this.refreshId) {
            this.loading = false;
            if (this.entered && (this.page !== p || epoch !== this.sessionEpoch)) this.refresh(false);
          }
        }
      },
      tick() {
        this.now = new Date();
        this.refreshTicks++;
        if (!this.entered) return;
        if (this.isOffline || !this.auth.loggedIn) return;
        const sec = this.page === 'monitor' ? 30 : Number(this.refreshSec) || 10;
        if (this.refreshTicks % sec !== 0) return;
        if (!this.autoRefresh || document.hidden || this.loading || this.actionBusy) return;
        if (this.submitDlg.submitting || this.customSubmitDlg.submitting || this.submitDlg.checking || this.customSubmitDlg.checking || this.curvesDlg.loading || this.logDlg.loading) return;
        if (this.page === 'packages' || this.page === 'settings') {
          // 这些页面涉及 git/配置操作，自动刷新只刷新节点快照
          if (this.page === 'packages') this.loadNodes().catch(() => {});
          return;
        }
        this.refresh(false);
      },
      // ---------- log dialog ----------
      openLog(task) {
        this.logDlg.visible = true; this.logDlg.task = task.name; this.logDlg.taskUuid = task.taskUuid || ''; this.logDlg.text = ''; this.logDlg.error = '';
        this.logDlg.path = ''; this.logDlg.meta = ''; this.logDlg.auto = true;
        this.reloadLog();
        if (this._logTimer) clearInterval(this._logTimer);
        this._logTimer = setInterval(() => {
          if (this.logDlg.visible && this.logDlg.auto && !this.logDlg.loading) this.reloadLog();
        }, 5000);
      },
      async reloadLog() {
        if (!this.logDlg.task) return;
        this.logDlg.loading = true;
        try {
          const l = await api('/api/tasks/' + encodeURIComponent(this.logDlg.task) + '/log?lines=300' + (this.logDlg.taskUuid ? ('&taskUuid=' + encodeURIComponent(this.logDlg.taskUuid)) : ''));
          this.logDlg.path = l.path || '';
          this.logDlg.text = l.text || '';
          this.logDlg.error = l.error || '';
          this.logDlg.meta = (l.lines_total != null ? ('共 ' + l.lines_total + ' 行 · ') : '') + (l.mtime ? ('更新于 ' + this.fmtMs(l.mtime)) : '');
        } catch (e) {
          this.logDlg.error = e.message || String(e);
        } finally {
          this.logDlg.loading = false;
          this.$nextTick(() => {
            const el = this.$refs.logPre;
            if (el && this.logDlg.auto) el.scrollTop = el.scrollHeight;
          });
        }
      },
      // ---------- curves dialog ----------
      openCurves(task) {
        this.curvesDlg.visible = true; this.curvesDlg.task = task.name; this.curvesDlg.taskUuid = task.taskUuid || ''; this.curvesDlg.data = null;
        this.curvesDlg.error = ''; this.curvesDlg.meta = '';
        this.loadCurves(task.name, task.taskUuid || '');
      },
      async loadCurves(name, taskUuid) {
        this.curvesDlg.loading = true; this.curvesDlg.error = '';
        try {
          const c = await api('/api/tasks/' + encodeURIComponent(name) + '/curves?lines=1500' + (taskUuid ? ('&taskUuid=' + encodeURIComponent(taskUuid)) : ''));
          this.curvesDlg.data = c;
          if (c && c.kind) {
            this.curvesDlg.meta = (c.path || '') + ' · ' + (c.n || 0) + ' 点' + (c.updatedAt ? ' · 数据时间 ' + this.fmtMs(c.updatedAt) : '');
          } else {
            this.curvesDlg.error = (c && c.error) || '该任务暂无可用曲线数据';
          }
        } catch (e) {
          this.curvesDlg.error = e.message || String(e);
          this.curvesDlg.data = null;
        } finally {
          this.curvesDlg.loading = false;
        }
      },
      // Local presentation only. Do not filter the task source used by other pages.
      runKey(t) {
        return JSON.stringify([this.activeProfile?.id, t.ownerUuid || this.activeWorkspace?.uuid,
          t.taskUuid || [t.node, t.dir, t.name, t.startTime, t.pid]]);
      },
      alertKey(t) { return JSON.stringify([this.runKey(t), t.anomaly?.id || [t.status, t.reason]]); },
      canHideRun(t) {
        return ['completed', 'failed'].includes(t.status) ||
          (t.status === 'unknown' && t.submitFailed);
      },
      isHiddenRun(t) { return this.canHideRun(t) && !!this.taskPrefs[this.runKey(t)]; },
      markLocal(keys, value) {
        for (const key of keys) {
          if (value) this.taskPrefs[key] = true;
          else delete this.taskPrefs[key];
        }
        try { localStorage.setItem('af_task_view_v1', JSON.stringify(this.taskPrefs)); }
        catch (_) { EP.ElMessage.warning('无法保存到本机，本次选择仅在当前窗口有效'); }
      },
      toggleHiddenView() {
        this.selectedRuns = [];
        this.showHiddenRuns = !this.showHiddenRuns;
      },
      moveRuns() {
        const restore = this.showHiddenRuns;
        const keys = this.chosenRuns.map(t => this.runKey(t));
        if (!keys.length) return;
        this.markLocal(keys, !restore);
        this.selectedRuns = [];
        if (!this.hiddenRuns.length) this.showHiddenRuns = false;
        EP.ElMessage.success((restore ? '已恢复 ' : '已从本机列表隐藏 ') + keys.length + ' 项');
      },
      // ---------- anomaly detail ----------
      openAnomalyDetail(t) { this.anomalyDlg.visible = true; this.anomalyDlg.task = t; },
      anomalyLogText(t) { return (((t || {}).anomaly || {}).logTail || []).join('\n'); },
      // ---------- procs dialog ----------
      openProcs(n) { this.procsDlg.visible = true; this.procsDlg.node = n.node; this.procsDlg.procs = n.procs || []; this.procsDlg.topText = ''; },
      async loadTop() {
        this.procsDlg.topLoading = true;
        try {
          const r = await api('/api/nodes/' + encodeURIComponent(this.procsDlg.node) + '/top');
          this.procsDlg.topText = r.out || '（无输出）';
        } catch (e) {
          this.procsDlg.topText = '加载失败: ' + (e.message || e);
        } finally { this.procsDlg.topLoading = false; }
      },
      // ---------- submit wizard ----------
      openSubmit(pkg) {
        this.submitDlg = { visible: true, step: 0, package: pkg || (this.pkgs[0] ? this.pkgs[0].name : ''), node: '', pre: null, confirm: false, checking: false, receipt: '', submitting: false, out: '', gpuAck: false };
      },
      onSubmitPkgChange() { this.submitDlg.node = ''; this.submitDlg.pre = null; this.submitDlg.gpuAck = false; },
      async runPrecheck() {
        const d = this.submitDlg;
        if (!d.node || d.checking || d.submitting || d.receipt) return;
        d.checking = true; d.confirm = false;
        this.submitDlg.pre = null; this.submitDlg.gpuAck = false; this.submitDlg.out = '';
        try {
          const r = await jpost('/api/tasks/submit/precheck', { package: this.submitDlg.package, node: this.submitDlg.node });
          if (r && r.ok === false) { this.submitDlg.pre = { ok: false, checks: [], error: r.error || '检查失败' }; this.submitDlg.step = 2; return; }
          this.submitDlg.pre = r;
          this.submitDlg.step = 2;
          if (r && r.can_submit && r.requires_gpu_ack && r.gpu_check && r.gpu_check.ok) {
            this.openGpuWarn(r.gpu_check, 'precheck');
          }
        } catch (e) {
          EP.ElMessage.error(e.message || String(e));
        } finally { d.checking = false; }
      },
      nextFromPrecheck() {
        const pre = this.submitDlg.pre;
        if (pre && pre.requires_gpu_ack && !this.submitDlg.gpuAck) {
          this.openGpuWarn(pre.gpu_check, 'precheck');
          return;
        }
        this.submitDlg.step = 3;
      },
      openGpuWarn(gc, ctx) {
        this.submitDlg.gpuAck = false;
        this.gpuWarnDlg.info = gc || {};
        this.gpuWarnDlg.ctx = ctx || 'precheck';
        this.gpuWarnDlg.visible = true;
      },
      closeGpuWarn(action) { this._gpuWarnAct = action; this.gpuWarnDlg.visible = false; },
      focusGpuCancel() {
        try {
          const b = this.$refs.gpuCancelBtn;
          const el = b && (b.$el || b);
          if (el && el.focus) el.focus();
        } catch (e) { /* ignore */ }
      },
      onGpuWarnClosed() {
        const act = this._gpuWarnAct || 'cancel';
        const ctx = this.gpuWarnDlg.ctx;
        this._gpuWarnAct = null;
        if (act === 'ack') {
          this.submitDlg.gpuAck = true;
          if (ctx === 'precheck') { this.submitDlg.step = 3; }
          else if (ctx === 'submit') { this.doSubmit(); }
        } else {
          this.submitDlg.gpuAck = false;
          if (ctx === 'precheck') {
            this.submitDlg.visible = false;
            EP.ElMessage.info('已取消提交');
          } else {
            this.submitDlg.out = '已取消提交：GPU 正在被其他任务使用';
          }
        }
      },
      submissionDone(d, r, name) {
        d.receipt = r.mock ? '模拟提交完成，未执行计算' :
          '提交成功 · ' + name + ' → ' + d.node + (r.pid ? ' · PID ' + r.pid : '') + '。可在任务列表查看进度。';
        d.confirm = false;
        d.out = r.out || '';
        EP.ElMessage.success({message:d.receipt, duration:4500});
      },
      async doSubmit() {
        const d = this.submitDlg;
        if (d.submitting || d.checking || d.receipt || !d.confirm || !d.pre || !d.pre.can_submit) return;
        d.submitting = true; d.out = '';
        try {
          const r = await jpost('/api/tasks/submit', {
            package: d.package, node: d.node,
            token: d.pre && d.pre.token,
            confirm: !!d.confirm, gpu_ack: !!d.gpuAck
          });
          if (r.ok === false) {
            if (r.needs_gpu_ack && r.gpu_check) {
              d.gpuAck = false;
              d.pre = Object.assign({}, d.pre || {}, { gpu_check: r.gpu_check, requires_gpu_ack: true });
              this.openGpuWarn(r.gpu_check, 'submit');
            } else {
              d.confirm = false; d.pre.can_submit = false;
              d.out = (r.error || '提交失败') + (r.out ? ('\n' + r.out) : '');
              if (r.gpu_check && r.gpu_check.ok === false) EP.ElMessage.error(r.error || '无法确认 GPU 是否空闲，已取消提交');
            }
          } else {
            if (r.ok !== true) throw Error('未收到提交确认');
            this.submissionDone(d, r, d.package);
          }
        } catch (e) {
          d.confirm = false; d.pre.can_submit = false; d.out = '提交结果未确认，请先查看任务列表，避免重复提交。' + (e.message || e);
        } finally { d.submitting = false; }
      },
      // ---------- actions (fetch / sync) ----------
      async runAction(title, fn) {
        this.actionTitle = title; this.actionOut = '执行中…'; this.actionBusy = true;
        try {
          const r = await fn();
          const out = (r && (r.out || r.text)) || JSON.stringify(r);
          this.actionOut = out || '（无输出）';
          if (r && r.ok === false) EP.ElMessage.warning(title + ' 返回失败');
          else EP.ElMessage.success(title + ' 完成');
        } catch (e) {
          this.actionOut = '失败: ' + (e.message || e);
          EP.ElMessage.error(title + ' 失败');
        } finally {
          this.actionBusy = false;
          if (this.page === 'results') this.refresh(false);
          if (this.page === 'sync') this.refresh(false);
        }
      },
      confirmThen(msg, fn) {
        EP.ElMessageBox.confirm(msg, '请确认', { confirmButtonText: '继续', cancelButtonText: '取消', type: 'warning' })
          .then(() => fn()).catch(() => {});
      },
      doFetch(pkg) {
        if (!pkg) { EP.ElMessage.warning('请选择计算包'); return; }
        const also = !!this.fetchAlsoSync;
        const msg = also
          ? '将拉取 ' + pkg + ' 最新报告到本地「计算结果」，随后调用 GitHub 同步归档并将通过检查的报告推送到 GitHub，是否继续？'
          : '将调用 hf.ps1 fetch ' + pkg + '：从超算下载最新报告到本地「计算结果」，不推送到 GitHub，是否继续？（如需推送，请勾选「拉取后同时推送 GitHub」或使用 SFTP 结果浏览器）';
        this.confirmThen(msg, async () => {
          this.actionTitle = '拉取结果 · ' + pkg; this.actionOut = '执行中…'; this.actionBusy = true;
          try {
            const r = await jpost('/api/actions/fetch', { package: pkg });
            let out = (r && (r.out || r.text)) || JSON.stringify(r);
            if (also && r && r.code === 0) {
              const sy = await jpost('/api/actions/sync', {});
              out += ' | [GitHub 同步] ' + ((sy && (sy.out || sy.text)) || JSON.stringify(sy));
              if (sy && sy.ok === false) EP.ElMessage.warning('拉取完成，但 GitHub 同步失败');
              else EP.ElMessage.success('拉取并推送到 GitHub 完成');
            } else if (also) {
              EP.ElMessage.warning('拉取失败，未执行 GitHub 同步');
            } else {
              EP.ElMessage.success('拉取完成（未推送 GitHub）');
            }
            this.actionOut = out || '（无输出）';
          } catch (e) {
            this.actionOut = '失败: ' + (e.message || e);
            EP.ElMessage.error('拉取结果失败');
          } finally {
            this.actionBusy = false;
            if (this.page === 'results') this.refresh(false);
            if (this.page === 'sync') this.refresh(false);
          }
        });
      },
      doSync() {
        const ap = this.activeProfile || {}; const rp = (ap.repoPath != null ? ap.repoPath : '计算结果');
        this.confirmThen('批量同步至 ' + ((this.meta && this.meta.config && this.meta.config.repo) || '未配置仓库') + ' @ ' + ((this.meta && this.meta.config && this.meta.config.branch) || 'main') + '，上传目录：/' + (rp ? rp + '/' : '（仓库根目录）') + '<任务名>/<时间>/，是否继续？', () => {
          this.runAction('同步归档计算结果', () => jpost('/api/actions/sync', {}));
        });
      },
      async saveGitTarget() {
        const p = this.activeProfile;
        if (!p) { EP.ElMessage.warning('尚未选择服务器配置'); return; }
        this.actionBusy = true;
        try {
          const body = {
            name: p.name, host: p.host, port: p.port, user: p.user, authMethod: p.authMethod || 'password',
            jump: p.jump || { enabled: false, host: '', port: 22, user: '' }, nodes: p.nodes || [],
            remoteBase: p.remoteBase || '', remoteIncoming: p.remoteIncoming || 'incoming', remoteRuns: p.remoteRuns || 'runs',
            localRoot: p.localRoot || '', pkgDir: p.pkgDir || '', resultDir: p.resultDir || '', backupDir: p.backupDir || '',
            repo: p.repo || '', branch: p.branch || 'main', repoDir: p.repoDir || '',
            repoPath: String(this.repoPathDraft == null ? '' : this.repoPathDraft).trim(),
            gpumdPath: p.gpumdPath || '', vaspPath: p.vaspPath || '',
            rememberPassword: !!p.rememberPassword, autoLogin: !!p.autoLogin
          };
          const r = await api('/api/servers/' + encodeURIComponent(p.id), { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
          if (!r || r.ok === false) { EP.ElMessage.error((r && r.error) || '保存 GitHub 上传目录失败'); return; }
          this.repoPathDirty = false;
          await this.refreshServers();
          try {
            const st = await api('/api/auth/state');
            if (st && st.profile) { this.auth = Object.assign({}, this.auth, st, { profile: st.profile }); this.repoPathDraft = st.profile.repoPath != null ? st.profile.repoPath : '计算结果'; }
          } catch (e) { /* ignore */ }
          EP.ElMessage.success('GitHub 上传目录已保存：/' + (this.repoPathDraft ? this.repoPathDraft : '（仓库根目录）'));
          this.loadMeta().catch(() => {});
        } catch (e) { EP.ElMessage.error('保存失败：' + (e.message || e)); }
        finally { this.actionBusy = false; }
      },
      taskKey(t) { return (t && (t.taskUuid || ((t.legacy || t.isLegacy) ? ('legacy:' + t.name + ':' + (t.startTime || '')) : t.name))) || ''; },
      ownerClass(t) {
        const o = (t && t.ownerType) || 'unknown';
        if (o === 'mine' || o === 'legacy_mine') return 'mine';
        if (o === 'other') return 'other';
        return 'unknown';
      },
      procOwnerText(n) {
        const ps = (n && n.procs) || [];
        let m = 0, o = 0, u = 0;
        ps.forEach(p => { if (p.ownerType === 'mine') m++; else if (p.ownerType === 'other') o++; else u++; });
        return '我的 ' + m + ' · 其他 ' + o + ' · 未识别 ' + u;
      },
      // ---------- 通用任务：上传 / atomflow.json / 模板 ----------
      switchPkgTab(t) { this.pkgTab = t; },
      async refreshDraft(id) {
        try { const r = await api('/api/uploads/' + encodeURIComponent(id)); if (r.ok) this.draft = r; else this.upload.error = r.error || '草稿读取失败'; }
        catch (e) { this.upload.error = e.message || String(e); }
      },
      async onFolderPick(e) {
        const fl = Array.from((e.target && e.target.files) || []);
        if (!fl.length) return;
        this.upload.busy = true; this.upload.error = ''; this.upload.progress = '正在创建上传草稿…';
        try {
          const first = fl[0].webkitRelativePath || fl[0].name;
          const top = first.indexOf('/') > 0 ? first.split('/')[0] : '';
          const nm = this.upload.name || top || ('task_' + Date.now().toString().slice(-6));
          const d = await jpost('/api/uploads/init', { kind: 'folder', name: nm });
          if (!d.ok) { this.upload.error = d.error || '初始化失败'; return; }
          let i = 0;
          for (const f of fl) {
            let rel = f.webkitRelativePath || f.name;
            if (top && rel.indexOf(top + '/') === 0) rel = rel.slice(top.length + 1);
            const buf = await f.arrayBuffer();
            const r = await api('/api/uploads/' + d.id + '/file?path=' + encodeURIComponent(rel), { method: 'POST', body: buf });
            if (!r || r.ok === false) throw new Error((r && r.error) || ('上传失败: ' + rel));
            i++; this.upload.progress = '正在上传 ' + i + '/' + fl.length + '：' + rel;
          }
          await this.refreshDraft(d.id);
          this.upload.progress = '已上传 ' + fl.length + ' 个文件（未执行任何脚本）';
          EP.ElMessage.success('本地文件夹上传完成，已自动识别并生成 atomflow.json');
        } catch (err) { this.upload.error = err.message || String(err); }
        finally { this.upload.busy = false; e.target.value = ''; }
      },
      async onZipPick(e) {
        const f = (e.target && e.target.files && e.target.files[0]);
        if (!f) return;
        this.upload.busy = true; this.upload.error = ''; this.upload.progress = '正在上传并安全校验 ZIP…';
        try {
          const nm = this.upload.name || f.name.replace(/\.zip$/i, '');
          const d = await jpost('/api/uploads/init', { kind: 'zip', name: nm });
          if (!d.ok) { this.upload.error = d.error || '初始化失败'; return; }
          const buf = await f.arrayBuffer();
          const r = await api('/api/uploads/' + d.id + '/zip', { method: 'POST', body: buf });
          if (!r || r.ok === false) throw new Error((r && r.error) || 'ZIP 上传失败');
          this.draft = r;
          this.upload.progress = 'ZIP 解压并识别完成（已拒绝符号链接/越界/危险压缩包）';
          EP.ElMessage.success('ZIP 上传完成，已自动识别并生成 atomflow.json');
        } catch (err) { this.upload.error = err.message || String(err); }
        finally { this.upload.busy = false; e.target.value = ''; }
      },
      async uploadScript() {
        this.upload.busy = true; this.upload.error = ''; this.upload.progress = '正在保存 Shell 脚本草稿…';
        try {
          const d = await jpost('/api/uploads/init', { kind: 'script', name: this.upload.name || 'script_task' });
          if (!d.ok) { this.upload.error = d.error || '初始化失败'; return; }
          const r = await jpost('/api/uploads/' + d.id + '/script', { filename: this.upload.scriptName || 'run.sh', content: this.upload.scriptContent || '' });
          if (!r || r.ok === false) throw new Error((r && r.error) || '脚本保存失败');
          this.draft = r; this.upload.progress = '脚本草稿已保存（仅保存文本，未执行）';
          EP.ElMessage.success('Shell 脚本草稿已生成');
        } catch (err) { this.upload.error = err.message || String(err); }
        finally { this.upload.busy = false; }
      },
      async previewDraft(file) {
        if (!this.draft || !this.draft.files) return;
        await this.refreshDraft(this.draft.id);
      },
      async draftTemplateChange(t) {
        if (!this.draft) return;
        try {
          const r = await jpost('/api/uploads/' + this.draft.id + '/detect', { template: t });
          if (r.ok === false) { this.upload.error = r.error || '模板切换失败'; return; }
          this.draft = r;
          EP.ElMessage.success('已按模板重新生成 atomflow.json');
        } catch (e) { this.upload.error = e.message || String(e); }
      },
      async autoDetectDraft() {
        if (!this.draft) return;
        try {
          const r = await jpost('/api/uploads/' + this.draft.id + '/detect', {});
          if (r.ok === false) { this.upload.error = r.error || '自动识别失败'; return; }
          this.draft = r;
          EP.ElMessage.success('已重新按文件组合自动识别软件');
        } catch (e) { this.upload.error = e.message || String(e); }
      },
      async saveDraftSpec() {
        if (!this.draft || !this.draft.spec) return;
        try {
          const r = await api('/api/uploads/' + this.draft.id + '/spec', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ spec: this.draft.spec }) });
          if (r.ok === false) { this.upload.error = r.error || '保存失败'; return; }
          this.draft = r;
          EP.ElMessage.success('atomflow.json 已保存');
        } catch (e) { this.upload.error = e.message || String(e); }
      },
      async discardDraft() {
        if (!this.draft) return;
        try { await jpost('/api/uploads/' + this.draft.id + '/discard', {}); } catch (e) { /* ignore */ }
        this.draft = null; this.upload.progress = '';
        EP.ElMessage.info('已丢弃本地草稿');
      },
      async openGitPackage(row) {
        if (this.isMock) { this.openSubmit(row.name); return; }
        if (this.gitOpening) return;
        this.gitOpening = row.path;
        const profile = this.activeProfile && this.activeProfile.id;
        try {
          const g = await jpost('/api/packages/draft', {path:row.path, commit:this.pkgData.commit});
          if (!g.ok) throw Error(g.error);
          if (!this.entered || profile !== (this.activeProfile && this.activeProfile.id)) {
            await jpost('/api/uploads/' + g.id + '/discard', {});
            return;
          }
          g.key = 'af_package_v1:' + JSON.stringify([profile,g.repo,g.branch,g.path]);
          let saved;
          try { saved = JSON.parse(localStorage.getItem(g.key)); } catch (_) {}
          g.changed = !!saved && saved.digest !== g.digest;
          g.remember = !!saved;
          if (saved && !g.changed) {
            Object.assign(g.spec, {name:saved.name, command:saved.command});
            Object.assign(g.spec.resources, {cpu:saved.cpu, gpu:saved.gpu});
            g.source = '本机上次成功提交的配置';
          }
          this.showSubmitDraft(g);
        } catch (e) { EP.ElMessage.error(e.message); }
        finally { this.gitOpening = ''; }
      },
      clearGitCheck() {
        Object.assign(this.customSubmitDlg, {pre:null, confirm:false, gpuAck:false, error:'', out:''});
      },
      discardGitPackage() {
        const d = this.customSubmitDlg;
        if (!d.git || d.visible) return;
        const id = d.git.id;
        d.git = null;
        jpost('/api/uploads/' + id + '/discard', {}).catch(() => {});
      },
      saveGitChoice(g) {
        try {
          if (!g.remember) { localStorage.removeItem(g.key); return; }
          const {name,command,resources} = g.spec;
          localStorage.setItem(g.key, JSON.stringify({digest:g.digest,name,command,cpu:resources.cpu,gpu:resources.gpu}));
        } catch (_) { EP.ElMessage.warning('任务已提交，但未能保存本机配置'); }
      },
      openCustomSubmit() { this.showSubmitDraft(null); },
      showSubmitDraft(git) {
        const draft = git || this.draft;
        if (!draft || !draft.spec) { EP.ElMessage.warning('请先上传文件并保存 atomflow.json'); return; }
        this.customSubmitDlg = { git, visible: true, node: '', pre: null, command: draft.spec.command || '', confirm: false, gpuAck: false, checking: false, receipt: '', submitting: false, out: '', error: '' };
      },
      async runCustomPrecheck() {
        const d = this.customSubmitDlg;
        const draft = d.git || this.draft;
        if (!d.node) { EP.ElMessage.warning('请选择节点'); return; }
        if (!draft || d.checking || d.submitting || d.receipt) return;
        d.checking = true;
        d.pre = null; d.error = ''; d.out = ''; d.confirm = false; d.gpuAck = false;
        try {
          if (d.git) {
            const {command,resources} = draft.spec;
            if (!command.trim() || !Number.isInteger(resources.cpu) || resources.cpu < 1 ||
                ![0,1].includes(resources.gpu)) throw Error('请填写运行命令、CPU 核数和 GPU 块数');
            const saved = await api('/api/uploads/' + draft.id + '/spec', {
              method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({spec:draft.spec})
            });
            if (!saved.ok) throw Error(saved.error);
            draft.spec = saved.spec;
          }
          const r = await jpost('/api/tasks/custom/precheck', { draftId: draft.id, node: d.node });
          if (r && r.ok === false) { d.error = r.error || '预检查失败'; return; }
          d.pre = r; d.command = r.runCommand || (draft.spec && draft.spec.command) || '';
          if (!r.can_submit && r.checks) d.error = '存在未通过项，无法提交';
        } catch (e) { d.error = e.message || String(e); }
        finally { d.checking = false; }
      },
      async submitCustom() {
        const d = this.customSubmitDlg;
        const draft = d.git || this.draft;
        if (d.submitting || d.checking || d.receipt || !d.pre || !d.pre.can_submit) return;
        if (!d.confirm) { EP.ElMessage.warning('请勾选确认执行上方运行命令'); return; }
        if (d.pre.requires_gpu_ack && !d.gpuAck) { EP.ElMessage.warning('请先确认共享 GPU 风险'); return; }
        d.submitting = true; d.out = ''; d.error = '';
        try {
          const r = await jpost('/api/tasks/custom/submit', { draftId: draft.id, node: d.node, token: d.pre.token, confirm: true, runCommand: d.command, gpu_ack: !!d.gpuAck });
          if (r && r.ok === false) {
            d.error = r.error || '提交失败'; d.out = r.out || '';
            if (r.needs_gpu_ack) { d.gpuAck = false; d.pre = { ...d.pre, requires_gpu_ack: true, gpu_check: r.gpu_check }; }
            else { d.confirm = false; d.pre = null; }
            return;
          }
          if (!r || r.ok !== true) throw Error('未收到提交确认');
          this.submissionDone(d, r, draft.spec.name);
          if (d.git) this.saveGitChoice(d.git);
          this.refresh(false);
        } catch (e) { d.confirm = false; d.pre = null; d.error = '提交结果未确认，请先查看任务列表，避免重复提交。' + e.message; }
        finally { d.submitting = false; }
      },
      openRemoteByUuid(uuid) {
        const t = (this.browserTasks || []).find(x => x.taskUuid === uuid);
        if (t) this.openRemoteFiles(t);
      },
      // ---------- SFTP 远程结果文件浏览器 ----------
      async openRemoteFiles(task) {
        if (!task || !task.taskUuid) { EP.ElMessage.info('仅当前个人工作空间的任务支持 SFTP 远程文件浏览'); return; }
        this.remoteFilesDlg = { visible: true, taskName: task.name, taskUuid: task.taskUuid, path: '', entries: [], selected: {}, rulesText: '', loading: false, error: '', downloading: false, alsoPush: false, preview: null, ghConfirm: false, publishing: false, out: '', dest: '' };
        await this.loadRemoteFiles('');
      },
      async loadRemoteFiles(path) {
        const d = this.remoteFilesDlg;
        d.loading = true; d.error = ''; d.preview = null; d.ghConfirm = false;
        try {
          const rules = (d.rulesText || '').split(/[\n,;]+/).map(x => x.trim()).filter(Boolean).slice(0, 30);
          const r = await jpost('/api/results/remote-list', { name: d.taskName, taskUuid: d.taskUuid, path: path || '', rules });
          if (!r || r.ok === false) { d.error = (r && r.error) || '远程文件列表加载失败'; return; }
          d.path = r.path || ''; d.entries = r.entries || []; d.selected = {};
        } catch (e) { d.error = e.message || String(e); }
        finally { d.loading = false; }
      },
      remoteGoUp() {
        const p = this.remoteFilesDlg.path || '';
        if (!p) return;
        const parts = p.split('/'); parts.pop();
        this.loadRemoteFiles(parts.join('/'));
      },
      remoteEnter(e) { if (e && e.type === 'dir') this.loadRemoteFiles(e.path); },
      toggleRemoteEntry(e) { this.remoteFilesDlg.selected = Object.assign({}, this.remoteFilesDlg.selected, { [e.path]: !this.remoteFilesDlg.selected[e.path] }); },
      selectAllRemote() { const sel = {}; (this.remoteFilesDlg.entries || []).forEach(e => { sel[e.path] = true; }); this.remoteFilesDlg.selected = sel; },
      selectRecommendedRemote() { const sel = {}; (this.remoteFilesDlg.entries || []).forEach(e => { if (e.recommended) sel[e.path] = true; }); this.remoteFilesDlg.selected = sel; if (!Object.keys(sel).length) EP.ElMessage.info('当前目录没有推荐项'); },
      selectMatchedRemote() { const sel = {}; (this.remoteFilesDlg.entries || []).forEach(e => { if (e.matchedRule) sel[e.path] = true; }); this.remoteFilesDlg.selected = sel; if (!Object.keys(sel).length) EP.ElMessage.info('没有匹配自定义规则的文件'); },
      clearRemoteSelection() { this.remoteFilesDlg.selected = {}; },
      applyRemoteRules() { this.loadRemoteFiles(this.remoteFilesDlg.path || ''); },
      remoteSelectedPaths() { return this.remoteSelectedList.map(e => e.path); },
      async downloadRemoteSelected() {
        const d = this.remoteFilesDlg;
        const paths = this.remoteSelectedPaths();
        if (!paths.length) { EP.ElMessage.warning('请先选择要下载的文件或目录'); return; }
        d.downloading = true; d.error = ''; d.out = ''; d.preview = null;
        try {
          const r = await jpost('/api/results/download', { name: d.taskName, taskUuid: d.taskUuid, paths, rules: d.rulesText ? d.rulesText.split(/[\n,;]+/).map(x => x.trim()).filter(Boolean) : [] });
          if (!r || r.ok === false) { d.error = (r && r.error) || '下载失败'; return; }
                    d.dest = r.destDir; d.out = '已下载到本地：' + r.destDir + ' ｜ 文件数：' + r.fileCount + ' · 总大小：' + this.fmtBytes(r.totalSize) + (d.alsoPush ? ' ｜ 正在生成 GitHub 上传预览，请核对后确认推送…' : ' ｜ 未勾选推送 GitHub：仅本地下载');
          EP.ElMessage.success('SFTP 本地下载完成：' + r.fileCount + ' 个文件');
          if (d.alsoPush) { await this.previewGithubPublish(); }
        } catch (e) { d.error = e.message || String(e); }
        finally { d.downloading = false; }
      },
      async previewGithubPublish() {
        const d = this.remoteFilesDlg;
        if (d.previewing || d.publishing) return;
        const paths = this.remoteSelectedPaths();
        if (!paths.length) { EP.ElMessage.warning('请先选择要发布到 GitHub 的文件或目录'); return; }
        d.previewing = true; d.preview = null; d.ghConfirm = false; d.error = ''; d.out = '';
        try {
          const r = await jpost('/api/results/github-preview', { name: d.taskName, taskUuid: d.taskUuid, paths, rules: d.rulesText ? d.rulesText.split(/[\n,;]+/).map(x => x.trim()).filter(Boolean) : [] });
          if (!r || r.ok === false) { d.error = (r && r.error) || 'GitHub 发布预览失败'; return; }
          if (JSON.stringify(paths) !== JSON.stringify(this.remoteSelectedPaths())) {
            d.error = '选择已改变，请重新预览'; return;
          }
          d.preview = r;
        } catch (e) { d.error = e.message || String(e); }
        finally { d.previewing = false; }
      },
      async publishGithub() {
        const d = this.remoteFilesDlg;
        if (!d.preview || !d.ghConfirm) { EP.ElMessage.warning('请先预览并勾选确认上传到 GitHub'); return; }
        d.publishing = true; d.error = ''; d.out = '';
        try {
          const r = await jpost('/api/results/github-publish', { name: d.taskName, taskUuid: d.taskUuid, paths: this.remoteSelectedPaths(), rules: d.rulesText ? d.rulesText.split(/[\n,;]+/).map(x => x.trim()).filter(Boolean) : [], token: d.preview.token, confirm: true });
          if (!r || r.ok === false) { d.error = (r && r.error) || 'GitHub 发布失败'; d.out = r && r.out ? r.out : ''; return; }
          d.out = (r.mock ? '[模拟模式] ' : '') + (r.out || '已上传允许的文件到 GitHub（受限制文件已排除）');
          d.preview = null; d.ghConfirm = false;
          EP.ElMessage.success('GitHub 发布完成（已排除受限制文件）');
          await this.refresh(true);
        } catch (e) { d.error = e.message || String(e); }
        finally { d.publishing = false; }
      },
      // ---------- settings ----------
      async patchSettings(patch, after) {
        try {
          this.settings = await jpost('/api/settings', patch);
          if (after) await after();
          EP.ElMessage.success('已保存');
        } catch (e) { EP.ElMessage.error(e.message || String(e)); }
      },
      setRefreshSec(v) {
        this.refreshSec = v;
        this.patchSettings({ refresh_seconds: v });
      },
      setAutoRefresh(v) { this.autoRefresh = !!v; try { localStorage.setItem('hf_auto', this.autoRefresh ? '1' : '0'); } catch (e) { /* ignore */ } },
      toggleMock(v) {
        this.patchSettings({ mock: !!v }, async () => {
          this.ov = null; this.monitor = null; this.monitorQuery = ''; this.monitorTab = 'all'; this.monitorMode = 'auto'; this.sessionEpoch++; this.taskHint = ''; this.nodeData = { nodes: [], disks: [] }; this.taskData = []; this.pkgData = null; this.resultsData = null; this.historyData = null;
          await this.loadMeta(); await this.refresh(true);
        });
      },
      toggleSubmit(v) { this.patchSettings({ allow_submit: !!v }); },
      setStallThreshold(key, v) {
        const n = parseInt(v, 10);
        if (!isFinite(n) || n <= 0) { EP.ElMessage.warning('请输入正整数秒数'); return; }
        this.patchSettings({ [key]: n });
      },
      // ---------- charts ----------
      chartColors() {
        const isDark = document.documentElement.classList.contains('dark');
        return { isDark, text: isDark ? '#8194ad' : '#64748b', line: isDark ? '#1e293b' : '#dbe3ef', split: isDark ? '#182233' : '#eef2f8', tipBg: isDark ? '#0f172a' : '#ffffff', tipFg: isDark ? '#e6edf7' : '#0f172a' };
      },
      lineOpt(title, xs, ys, color, xUnit, yUnit) {
        const c = this.chartColors();
        const data = [];
        if (xs && ys) {
          const n = Math.min(xs.length, ys.length);
          for (let i = 0; i < n; i++) { if (ys[i] == null) continue; data.push([xs[i], ys[i]]); }
        }
        return {
          animation: false,
          title: { text: title, left: 8, top: 4, textStyle: { color: c.text, fontSize: 12, fontWeight: 500 } },
          tooltip: {
            trigger: 'axis', backgroundColor: c.tipBg, borderColor: c.line, borderWidth: 1,
            textStyle: { color: c.tipFg, fontSize: 12 },
            formatter: p => { const it = p[0]; return it.value[0] + ' ' + xUnit + '<br/>' + yUnit + ': ' + it.value[1]; }
          },
          grid: { left: 62, right: 18, top: 34, bottom: 26 },
          xAxis: {
            type: 'value', name: xUnit, nameTextStyle: { color: c.text, fontSize: 10 }, nameGap: 6,
            axisLine: { lineStyle: { color: c.line } }, axisLabel: { color: c.text, fontSize: 10 }, splitLine: { show: false },
            min: 'dataMin', max: 'dataMax'
          },
          yAxis: {
            type: 'value', scale: true, axisLine: { show: false }, axisTick: { show: false },
            axisLabel: { color: c.text, fontSize: 10 }, splitLine: { lineStyle: { color: c.split } }
          },
          series: [{ type: 'line', data: data, showSymbol: false, smooth: false, sampling: 'lttb', lineStyle: { width: 1.5, color: color }, itemStyle: { color: color } }]
        };
      },
      scfOpt(list) {
        const c = this.chartColors();
        const data = list.map(x => [x.i, Math.max(x.dE, 1e-12)]);
        return {
          animation: false,
          title: { text: '电子自洽收敛 |ΔE| (eV) — 对数坐标', left: 8, top: 4, textStyle: { color: c.text, fontSize: 12, fontWeight: 500 } },
          tooltip: {
            trigger: 'axis', backgroundColor: c.tipBg, borderColor: c.line, borderWidth: 1,
            textStyle: { color: c.tipFg, fontSize: 12 },
            formatter: p => { const it = p[0]; return '电子迭代 ' + it.value[0] + '<br/>|ΔE| = ' + it.value[1].toExponential(3) + ' eV'; }
          },
          grid: { left: 72, right: 18, top: 34, bottom: 26 },
          xAxis: { type: 'category', data: list.map(x => x.i), name: 'iter', nameTextStyle: { color: c.text, fontSize: 10 }, axisLine: { lineStyle: { color: c.line } }, axisLabel: { color: c.text, fontSize: 10 } },
          yAxis: { type: 'log', axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: c.text, fontSize: 10, formatter: v => Number(v).toExponential(0) }, splitLine: { lineStyle: { color: c.split } } },
          series: [{ type: 'line', data: data.map(d => d[1]), showSymbol: true, symbolSize: 5, lineStyle: { width: 1.6, color: PAL.scf }, itemStyle: { color: PAL.scf } }]
        };
      }
    },
    watch: {
      'logDlg.visible'(v) { if (!v && this._logTimer) { clearInterval(this._logTimer); this._logTimer = null; } }
    },
    async mounted() {
      try {
        const saved = JSON.parse(localStorage.getItem('af_task_view_v1'));
        if (saved && typeof saved === 'object' && !Array.isArray(saved)) this.taskPrefs = saved;
      } catch (_) { /* leave tasks visible if local storage is unavailable */ }
      try { const th = localStorage.getItem('hf_theme'); this.dark = th ? (th === 'dark') : true; } catch (e) { /* ignore */ }
      this.applyTheme();
      try { this.lite = localStorage.getItem('af_lite') === '1'; } catch (_) {}
      try { const ar = localStorage.getItem('hf_auto'); if (ar !== null) this.autoRefresh = ar === '1'; } catch (e) { /* ignore */ }
      try {
        const s = await this.loadSettings();
        if (s && s.refresh_seconds) this.refreshSec = s.refresh_seconds;
        if (s && s.default_dark != null && !localStorage.getItem('hf_theme')) { this.dark = !!s.default_dark; this.applyTheme(); }
      } catch (e) { /* ignore */ }
      await this.bootAuth();
      if (!this.entered) this.$nextTick(() => this.startAtomAnim());
      this._timer = setInterval(() => this.tick(), 1000);
      this._onHash = () => {
        if (this.liteActive) return;
        if (!this.entered) return;
        const h = (location.hash || '').replace('#', '');
        if (h && h !== this.page && this.nav.some(n => n.key === h) && !this.navDisabled(h)) { this.page = h; this.refresh(false); }
      };
      window.addEventListener('hashchange', this._onHash);
      this._onRefresh = () => { if (this.entered) this.manualRefresh(); };
      window.addEventListener('hf:refresh', this._onRefresh);
      this._onUnauthorized = () => {
        if (this.entered) { this.auth.loggedIn = false; this.leaveMain('登录状态已失效，请重新连接服务器'); }
      };
      window.addEventListener('hf:unauthorized', this._onUnauthorized);
      window.addEventListener('pagehide', this.closeRemote);
    },
    beforeUnmount() {
      window.removeEventListener('pagehide', this.closeRemote);
      this.closeRemote();
      if (this._timer) clearInterval(this._timer);
      if (this._logTimer) clearInterval(this._logTimer);
      this.stopAtomAnim();
      if (this._onHash) window.removeEventListener('hashchange', this._onHash);
      if (this._onRefresh) window.removeEventListener('hf:refresh', this._onRefresh);
      if (this._onUnauthorized) window.removeEventListener('hf:unauthorized', this._onUnauthorized);
    },
    template: `
<div class="root-wrap">
<div v-if="!entered" class="login-page">
  <div class="login-left">
    <canvas ref="atomCanvas" class="atom-canvas"></canvas>
    <div class="login-grid-bg"></div>
    <div class="login-left-glow"></div>
    <div class="login-brand">
      <div class="login-logo"><span class="logo-orb"></span></div>
      <h1 class="login-title">AtomFlow</h1>
      <div class="login-subtitle">科研计算工作空间</div>
      <p class="login-tagline">连接超算集群 · 管理计算任务 · 实时监控 GPU · 归档科研结果</p>
      <div class="login-feats">
        <span class="feat-chip">SSH 指纹校验</span>
        <span class="feat-chip">DPAPI 凭据加密</span>
        <span class="feat-chip">多服务器配置</span>
        <span class="feat-chip">离线本地浏览</span>
      </div>
    </div>
    <div class="login-left-foot">ATOMFLOW · RESEARCH COMPUTING WORKSPACE</div>
  </div>
  <div class="login-right">
    <div class="login-card">
      <div class="login-card-head">
        <div>
          <h2>登录服务器</h2>
          <div class="small muted">选择已保存的服务器，或填写 SSH 连接信息</div>
        </div>
        <div class="login-head-mark">⌁</div>
      </div>
      <div v-if="bootMsg" class="login-boot"><span class="spinner"></span>{{ bootMsg }}</div>
      <div class="login-fields">
        <div class="lf-row"><label>服务器地址</label>
          <el-input v-model="login.host" placeholder="IP 或主机名" size="large" clearable :disabled="login.busy" @keyup.enter="submitLogin"></el-input>
        </div>
        <div class="lf-row"><label>SSH 端口</label>
          <el-input v-model="login.port" type="number" size="large" :disabled="login.busy" @keyup.enter="submitLogin"></el-input>
        </div>
        <div class="lf-row"><label>用户名</label>
          <el-input v-model="login.user" placeholder="SSH 用户名" size="large" :disabled="login.busy" @keyup.enter="submitLogin"></el-input>
        </div>
        <div class="lf-row"><label>密码</label>
          <el-input v-model="login.password" :type="login.showPwd ? 'text' : 'password'" :placeholder="loginPwdPlaceholder" size="large" :disabled="login.busy" @keyup.enter="submitLogin">
            <template #suffix><span class="pwd-eye" title="显示/隐藏密码" @click="login.showPwd = !login.showPwd">{{ login.showPwd ? '🙈' : '👁' }}</span></template>
          </el-input>
        </div>
        <div class="lf-jump">
          <el-checkbox v-model="login.jumpEnabled" :disabled="login.busy">经 SSH 跳板机连接</el-checkbox>
        </div>
        <template v-if="login.jumpEnabled">
          <div class="lf-row"><label>跳板机地址</label>
            <el-input v-model="login.jumpHost" placeholder="跳板机 IP / 主机名" size="large" :disabled="login.busy"></el-input>
          </div>
          <div class="lf-row"><label>跳板机端口</label>
            <el-input v-model="login.jumpPort" type="number" size="large" :disabled="login.busy"></el-input>
          </div>
          <div class="lf-row"><label>跳板机用户名</label>
            <el-input v-model="login.jumpUser" size="large" :disabled="login.busy"></el-input>
          </div>
          <div class="lf-row"><label>跳板机密码</label>
            <el-input v-model="login.jumpPassword" :type="login.showJumpPwd ? 'text' : 'password'" :placeholder="loginHasSavedJumpPwd ? '已保存跳板机密码，留空使用已保存密码' : '跳板机密码'" size="large" :disabled="login.busy">
              <template #suffix><span class="pwd-eye" title="显示/隐藏密码" @click="login.showJumpPwd = !login.showJumpPwd">{{ login.showJumpPwd ? '🙈' : '👁' }}</span></template>
            </el-input>
          </div>
        </template>
      </div>
      <div class="login-checks" style="flex-wrap:wrap">
        <el-checkbox :model-value="lite" @change="setLite" :disabled="login.busy">精简监控</el-checkbox>
        <el-checkbox v-model="login.rememberPassword" :disabled="login.busy">记住密码</el-checkbox>
        <el-checkbox v-model="login.autoLogin" :disabled="login.busy">自动登录</el-checkbox>
      </div>
      <div v-if="login.error" class="login-error">
        <span class="err-ico">⚠</span><span class="err-text">{{ login.error }}</span>
        <el-button size="small" :loading="login.busy" @click="submitLogin">重新连接</el-button>
      </div>
      <el-button type="primary" class="login-btn" size="large" :loading="login.busy" @click="submitLogin">连接服务器</el-button>
      <div class="saved-servers">
        <button type="button" class="saved-toggle" @click="savedOpen = !savedOpen">
          <span>已保存的服务器</span><span class="saved-count" v-if="servers.length">{{ servers.length }}</span>
          <span class="spacer"></span><span class="caret">{{ savedOpen ? '▴' : '▾' }}</span>
        </button>
        <div v-if="savedOpen" class="saved-list">
          <div v-if="!servers.length" class="saved-empty">暂无已保存的服务器，点击下方「+ 添加服务器」创建配置。</div>
          <div v-for="p in servers" :key="p.id" class="saved-item" :class="{active: login.profileId === p.id}" @click="selectSavedServer(p)">
            <div class="si-main">
              <div class="si-name"><span>{{ p.name }}</span><span v-if="p.active" class="si-tag">当前</span><span v-if="p.legacy" class="si-tag muted">兼容</span></div>
              <div class="si-sub">{{ p.user }}@{{ p.host }}:{{ p.port }} · {{ (p.nodes || []).length }} 节点</div>
            </div>
            <div class="si-flags">
              <span :class="p.hasStoredPassword ? 'fl ok' : 'fl'">{{ p.hasStoredPassword ? '● 密码已存' : '○ 无密码' }}</span>
              <span :class="p.hasFingerprint ? 'fl ok' : 'fl'">{{ p.hasFingerprint ? '● 指纹已信任' : '○ 未确认指纹' }}</span>
              <span v-if="p.autoLogin" class="fl ok">● 自动登录</span>
              <span v-if="p.jump && p.jump.enabled" class="fl">经跳板机</span>
            </div>
          </div>
        </div>
        <div class="saved-actions">
          <el-button class="add-server-btn" size="small" @click="openServerMgr('new')">+ 添加服务器</el-button>
          <el-button class="add-server-btn" size="small" text @click="openServerMgr('list')">服务器管理</el-button>
        </div>
      </div>
      <div class="login-offline">
        <el-button text @click="enterOffline">离线进入（查看本地历史与计算结果）</el-button>
      </div>
    </div>
    <div class="login-right-foot">本机回环访问 · 凭据 DPAPI 加密 · 首次连接需人工确认 SSH 主机指纹</div>
  </div>
</div>
<div v-else class="shell">
  <aside class="sidebar">
    <div class="brand">
      <div class="brand-title"><span class="dot"></span>AtomFlow <small style="font-size:11px">Beta 5.0</small></div>
    </div>
    <nav v-if="liteActive" class="nav">
      <div v-for="tab in [{key:'all',label:'集群概况'},{key:'nodes',label:'节点使用'},{key:'jobs',label:'账号监控'}]"
           :key="tab.key" class="nav-item" :class="{active:monitorTab===tab.key}" @click="monitorTab=tab.key">{{ tab.label }}</div>
      <div class="nav-item" @click="setLite(false)">返回完整版</div>
    </nav>
    <nav v-else class="nav">
      <div v-for="it in sidebarItems" :key="it.key" class="nav-item" :class="{active: it.key === 'studio' ? inTaskCenter : page === it.key, disabled: navDisabled(it.key)}" @click="go(it.key === 'studio' && inTaskCenter ? page : it.key)">
        <span class="nav-glyph">{{ it.glyph }}</span><span>{{ it.label }}</span>
        <span v-if="it.key === 'studio' && runningCount > 0" class="nav-badge" title="工作空间运行中">{{ runningCount }}</span>
      </div>
    </nav>
    <div class="sidebar-foot">
      <div><span :class="authOk ? 'ok' : 'warn'">●</span> {{ authText }}</div>
      <div v-if="meta && meta.config && meta.config.repo">{{ meta.config.repo }} · {{ meta.config.branch }}</div>
    </div>
    <div class="account-wrap">
      <div class="account-entry" :class="{open: accountOpen}" @click="accountOpen = !accountOpen">
        <div class="avatar" :class="{offline: isOffline}">{{ accountInitial }}</div>
        <div class="acc-main">
          <div class="acc-name">{{ activeProfile ? activeProfile.name : '未选择服务器' }}</div>
          <div class="acc-sub">{{ isOffline ? '离线模式 · 本地浏览' : (activeProfile ? (activeProfile.user + '@' + activeProfile.host + ':' + activeProfile.port) : '—') }}</div>
          <div class="acc-ws" v-if="!isOffline && ws.configured && activeWorkspace">WS · {{ activeWorkspace.nickname }}（{{ activeWorkspace.identifier }}）</div>
        </div>
        <span class="acc-caret">{{ accountOpen ? '▾' : '▴' }}</span>
      </div>
      <div v-if="accountOpen" class="account-pop" @click.stop>
        <div class="ap-head">
          <div class="ap-title">{{ activeProfile ? activeProfile.name : '未选择服务器' }}</div>
          <div class="ap-sub" v-if="activeProfile">{{ activeProfile.user }}@{{ activeProfile.host }}:{{ activeProfile.port }}</div>
          <div class="ap-flags" v-if="activeProfile">
            <span :class="activeProfile.hasStoredPassword ? 'fl ok' : 'fl'">{{ activeProfile.hasStoredPassword ? '● 密码已保存（DPAPI）' : '○ 未保存密码' }}</span>
            <span :class="activeProfile.hasFingerprint ? 'fl ok' : 'fl'">{{ activeProfile.hasFingerprint ? '● 主机指纹已信任' : '○ 未确认指纹' }}</span>
            <span v-if="activeProfile.autoLogin" class="fl ok">● 自动登录</span>
          </div>
          <div class="ap-host" v-if="auth.hostInfo && !isOffline">远端：{{ auth.hostInfo.hostname }} · {{ auth.hostInfo.whoami }}<span v-if="auth.hostInfo.date"> · {{ auth.hostInfo.date }}</span></div>
          <div class="ap-host offline" v-if="isOffline">⚪ 当前处于离线模式，仅可查看本地历史任务与计算结果</div>
        </div>
        <template v-if="!liteActive">
        <div class="ap-section">个人工作空间</div>
        <div v-if="ws.configured && activeWorkspace" class="ap-ws">
          <div class="ap-ws-title"><b>{{ activeWorkspace.nickname }}（{{ activeWorkspace.identifier }}）</b><span class="fl ok">● 已配置</span></div>
          <div class="small muted">UUID {{ activeWorkspace.uuid }}</div>
          <div class="small muted mono-path">目录 {{ activeWorkspace.remoteDir }}</div>
          <div class="small muted">默认计算目录 AtomFlow/runs · 本地结果 {{ activeWorkspace.localResultDir || '—' }}</div>
          <div class="ap-ws-btns">
            <el-button size="small" @click="openWsWizard('edit')">工作空间设置</el-button>
            <el-button size="small" @click="openWsWizard('relink')">重新关联已有工作空间</el-button>
          </div>
          <div v-if="wsWorkspaceList.length > 1" class="ap-ws-list">
            <div class="small muted" style="margin:6px 0 4px">切换本机关联的工作空间</div>
            <div v-for="w in wsWorkspaceList" :key="'ws-' + w.uuid" class="ap-server" :class="{current: w.uuid === (activeWorkspace && activeWorkspace.uuid)}" @click="w.uuid !== (activeWorkspace && activeWorkspace.uuid) && activateWorkspace(w)">
              <span class="ap-srv-dot" :class="w.uuid === (activeWorkspace && activeWorkspace.uuid) ? 'ok' : ''"></span>
              <span class="ap-srv-name">{{ w.nickname }}（{{ w.identifier }}）</span>
              <span class="ap-srv-host mono-path">{{ w.remoteDir }}</span>
              <span v-if="w.uuid === (activeWorkspace && activeWorkspace.uuid)" class="ap-srv-flag">当前</span>
            </div>
          </div>
        </div>
        <div v-else class="ap-ws none">
          <div class="small muted" style="margin-bottom:8px">尚未配置个人工作空间。配置后才能提交新任务；旧任务仍只读展示。</div>
          <el-button size="small" type="primary" @click="openWsWizard('first')">创建 / 关联个人工作空间</el-button>
        </div>
        <div class="ap-ws-warn">⚠ {{ ws.sharedAccountWarning || '共享 Linux 账户模式仅提供应用层防误操作，无法保证成员之间的安全隔离。' }}</div>
        </template>
        <div class="ap-section">切换服务器</div>
        <div class="ap-servers">
          <div v-for="p in servers" :key="'sw-' + p.id" class="ap-server" :class="{current: login.profileId === p.id}" @click="switchServer(p)">
            <span class="ap-srv-dot" :class="p.hasFingerprint ? 'ok' : ''"></span>
            <span class="ap-srv-name">{{ p.name }}</span>
            <span class="ap-srv-host">{{ p.user }}@{{ p.host }}</span>
            <span v-if="p.hasStoredPassword" class="ap-srv-flag">已存密码</span>
            <span v-else class="ap-srv-flag warn">需输入密码</span>
          </div>
          <div v-if="!servers.length" class="small muted" style="padding:6px 4px">暂无服务器配置</div>
        </div>
        <div class="ap-actions">
          <el-button size="small" @click="openServerMgr('list')">服务器管理</el-button>
          <el-button size="small" v-if="isOffline" type="primary" @click="leaveMain('')">返回登录 / 重新连接</el-button>
          <template v-else>
            <el-button size="small" :disabled="!(activeProfile && activeProfile.hasStoredPassword)" @click="clearCredential()">清除凭据</el-button>
            <el-button size="small" type="danger" plain @click="doLogout()">注销登录</el-button>
          </template>
        </div>
      </div>
    </div>
  </aside>

  <div class="main">
    <header class="topbar">
      <h1>{{ pageTitle }}</h1><span class="sub">{{ pageSub }}</span>
      <div class="topbar-right">
        <span v-if="isMock" class="top-pill mock">模拟模式</span>
        <span v-if="page==='studio'" class="top-pill">插件工作区</span>
        <span v-else class="top-pill"><span class="live-dot" :class="{off: !autoRefresh}"></span>自动刷新 {{ page === 'monitor' ? 30 : refreshSec }}s</span>
        <span>更新于 {{ lastUpdateText }}</span>
        <el-button v-if="!liteActive" size="small" :disabled="sftp.busy || isOffline" @click="manageRemote('open')">远程文件</el-button>
        <el-button size="small" title="手动刷新" :loading="loading" @click="manualRefresh()">{{ loading ? '刷新中…' : '⟳ 刷新' }}</el-button>
        <div class="icon-btn" :title="dark ? '切换浅色模式' : '切换深色模式'" @click="toggleTheme">{{ dark ? '☾' : '☀' }}</div>
      </div>
    </header>

    <div class="content">
      <div class="content-inner">
        <div v-if="isOffline" class="offline-banner">
          <span class="ob-ico">⚪</span>
          <span>离线模式 · 仅显示本地历史任务与计算结果（未连接超算，不访问远端）</span>
          <span style="flex:1"></span>
          <el-button size="small" @click="leaveMain('')">返回登录 / 重新连接</el-button>
        </div>
        <div v-if="errorMsg" class="err-banner">
          <span>⚠ {{ errorMsg }}</span>
          <span style="flex:1"></span>
          <el-button size="small" :loading="loading" @click="manualRefresh()">重试</el-button>
        </div>

        <template v-if="page === 'monitor'">
          <div class="card" style="margin-bottom:16px">
            <div class="card-head">
              <span class="title">{{ monitorTab==='jobs' ? '账号监控' : monitorTab==='nodes' ? '节点使用' : '集群概况' }}</span>
              <span v-if="monitor" class="small muted">{{ monitor.mode === 'slurm' ? 'Slurm' : 'SSH' }} · {{ monitor.nodes.length }} 个节点</span>
              <span class="spacer"></span>
              <el-button v-if="!liteActive" size="small" @click="setLite(true)">切换到精简模式</el-button>
              <el-radio-group size="small" v-model="monitorMode" :disabled="loading" @change="monitor=null; refresh(true)">
                <el-radio-button label="auto">自动识别</el-radio-button>
                <el-radio-button label="ssh">直连 SSH</el-radio-button>
              </el-radio-group>
            </div>
            <div v-if="!monitor" class="empty">{{ loading ? '正在获取监控快照…' : '暂无快照' }}</div>
            <template v-else>
              <div v-if="monitor.fallback" class="small muted">Slurm 查询失败，已切换到 SSH。</div>
              <div v-if="monitor.mode==='ssh' && monitor.nodes.some(n=>n.state==='未响应')" class="small muted">未响应节点 {{ monitor.nodes.filter(n=>n.state==='未响应').map(n=>n.node).join('、') }}，这些节点的进程未计入。</div>
              <el-table v-if="monitorTab!=='jobs'" :data="monitor.nodes" size="small" :max-height="monitorTab==='nodes' ? 620 : 330" empty-text="没有可查询的节点，请检查服务器配置">
                <el-table-column prop="node" label="节点" sortable></el-table-column>
                <el-table-column prop="state" label="状态"></el-table-column>
                <el-table-column prop="cpu" min-width="175" :label="monitor.mode==='ssh' ? '1 分钟负载 / 线程' : 'CPU 已分配/空闲/其他/总数'"></el-table-column>
                <el-table-column prop="memory" min-width="128" :label="monitor.mode==='ssh' ? '可用内存 MiB' : '总内存 MiB'"></el-table-column>
                <el-table-column prop="gpu" min-width="140" :label="monitor.mode==='ssh' ? 'GPU 利用率 %' : '配置资源 GRES'"></el-table-column>
              </el-table>
            </template>
          </div>
          <div v-if="monitor && monitorTab!=='nodes'" class="card">
            <div class="card-head"><span class="title">{{ monitor.account }} · {{ monitor.jobs.length }} {{ monitor.mode==='ssh' ? '组进程' : '个作业' }}</span>
              <span class="spacer"></span><span class="small muted">共享账号可能包含其他成员的任务</span></div>
            <p class="small muted">{{ monitor.mode==='ssh' ? '仅统计已响应节点上的常见计算程序和高 CPU 进程，按节点、进程组、程序和目录分组。' : '剩余时限由 Slurm 提供。查看未通过 Slurm 提交的进程，请切换到「直连 SSH」。' }}</p>
            <el-input size="small" v-model="monitorQuery" clearable style="max-width:360px;margin-bottom:10px" :placeholder="monitor.mode==='ssh' ? '搜索节点、程序、目录、PID 或 PGID' : '搜索节点、作业号、名称或状态'"></el-input>
            <el-table :data="monitorJobs" size="small" stripe :empty-text="monitorQuery ? '没有匹配的任务' : '本次未检测到任务'">
              <el-table-column v-if="monitor.mode==='ssh'" type="expand">
                <template #default="s"><div style="padding:8px 16px;overflow-wrap:anywhere">进程 PID · {{ (s.row.pids || []).join('、') }}</div></template>
              </el-table-column>
              <el-table-column prop="nodes" label="节点" sortable></el-table-column>
              <el-table-column prop="name" min-width="145" :label="monitor.mode==='ssh' ? '工作目录名' : '作业名'"></el-table-column>
              <el-table-column prop="id" :label="monitor.mode==='ssh' ? 'PGID' : '作业号'"></el-table-column>
              <el-table-column v-if="monitor.mode==='ssh'" prop="program" label="程序"></el-table-column>
              <el-table-column v-else prop="state" label="状态"></el-table-column>
              <el-table-column v-if="monitor.mode==='ssh'" prop="count" label="进程数"></el-table-column>
              <el-table-column v-else prop="cpu" label="CPU"></el-table-column>
              <el-table-column prop="elapsed" label="已运行" min-width="105"></el-table-column>
              <el-table-column v-if="monitor.mode==='slurm'" prop="remaining" label="剩余时限" min-width="105"></el-table-column>
            </el-table>
          </div>
        </template>

        <div v-if="inTaskCenter" class="ws-task-bar card" style="flex-wrap:wrap">
          <el-radio-group :model-value="page" @change="go" size="small" aria-label="任务来源">
            <el-radio-button value="studio" label="studio">插件任务</el-radio-button>
            <el-radio-button value="tasks" label="tasks">工作空间任务</el-radio-button>
          </el-radio-group>
          <span style="flex:1"></span>
          <el-input v-model="taskQuery" size="small" placeholder="搜索任务名、节点或 ID" clearable style="width:250px;max-width:100%"/>
        </div>
        <atom-studio v-model:query="taskQuery" v-if="page === 'studio'" ref="studio" :key="sessionEpoch + ':' + (activeWorkspace?.uuid || '')" :profile="activeProfile?.id" :mock="isMock" @open-page="go"></atom-studio>
        <!-- ================= 总览 ================= -->
        <template v-if="page === 'overview'">
          <div class="af-actions">
            <button @click="go('studio')"><b>◇　任务中心</b><span>插件任务 · 工作空间任务</span></button>
            <button @click="go('packages')"><b>□　计算包</b><span>本地文件 · GitHub 导入</span></button>
            <button @click="manageRemote('open')" :disabled="sftp.busy"><b>⇅　远程文件</b><span>浏览目录 · 上传与下载</span></button>
          </div>
          <template v-if="ov">
            <div class="stats-grid">
              <div class="stat-card">
                <div class="label">在线节点</div>
                <div class="value">{{ ov.nodes.online }}<span class="unit">/ {{ ov.nodes.total }}</span></div>
                <div class="sub">{{ ov.nodes.offline && ov.nodes.offline.length ? ('离线: ' + ov.nodes.offline.join(', ')) : '全部在线' }}</div>
                <div class="mini-bar"><i class="c-green" :style="{width: (100 * ov.nodes.online / Math.max(1, ov.nodes.total)) + '%'}"></i></div>
              </div>
              <div class="stat-card">
                <div class="label">CPU 使用（节点平均）</div>
                <div class="value">{{ ov.nodes.cpuAvgPct }}<span class="unit">%</span></div>
                <div class="sub">核心占用 {{ ov.nodes.coresBusy }} / {{ ov.nodes.coresTotal }} · 计算进程 {{ ov.nodes.computeProcs }}</div>
                <div class="mini-bar"><i :class="pctClass(ov.nodes.cpuAvgPct)" :style="{width: ov.nodes.cpuAvgPct + '%'}"></i></div>
              </div>
              <div class="stat-card">
                <div class="label">GPU 使用率</div>
                <div class="value">{{ ov.gpu.utilAvg == null ? '—' : ov.gpu.utilAvg }}<span class="unit">%</span></div>
                <div class="sub">{{ ov.gpu.count }} 块 GPU · 均温 {{ ov.gpu.list.length ? Math.round(ov.gpu.list.reduce((a, g) => a + (g.temp || 0), 0) / ov.gpu.list.length) : 0 }} °C</div>
                <div class="mini-bar"><i :class="pctClass(ov.gpu.utilAvg || 0)" :style="{width: (ov.gpu.utilAvg || 0) + '%'}"></i></div>
              </div>
              <div class="stat-card">
                <div class="label">显存占用</div>
                <div class="value">{{ ov.gpu.memPct }}<span class="unit">%</span></div>
                <div class="sub">{{ fmtGB(ov.gpu.memUsed) }} / {{ fmtGB(ov.gpu.memTotal) }} GB</div>
                <div class="mini-bar"><i class="c-purple" :style="{width: ov.gpu.memPct + '%'}"></i></div>
              </div>
              <div class="stat-card">
                <div class="label">正在运行的任务</div>
                <div class="value">{{ ov.tasks.running }}<span class="unit">个</span></div>
                <div class="sub">{{ taskHint || (ov.tasks.runningList.length ? ov.tasks.runningList.map(t => t.name).join(' · ') : '无') }}</div>
              </div>
              <div class="stat-card">
                <div class="label">已完成任务</div>
                <div class="value">{{ ov.tasks.completed }}<span class="unit">个</span></div>
                <div class="sub">{{ taskHint || ('任务记录共 ' + ov.tasks.total + ' 条') }}</div>
              </div>
              <div class="stat-card">
                <div class="label">共享磁盘剩余</div>
                <div class="value">{{ ov.disk ? ov.disk.avail_gb : '—' }}<span class="unit">GB</span></div>
                <div class="sub" v-if="ov.disk">{{ ov.disk.mount }} · 已用 {{ ov.disk.pct }}% · 总 {{ ov.disk.total_gb }} GB</div>
                <div class="mini-bar"><i :class="pctClass(ov.disk ? ov.disk.pct : 0)" :style="{width: (ov.disk ? ov.disk.pct : 0) + '%'}"></i></div>
              </div>
            </div>

            <div class="two-col">
              <div class="card">
                <div class="card-head">
                  <span class="title">节点资源</span><span class="hint">CPU% = load1 ÷ 物理核 · 实时快照</span>
                  <span class="spacer"></span>
                  <el-button size="small" @click="go('nodes')">全部节点</el-button>
                </div>
                <div v-for="n in ov.nodes.list" :key="n.node" class="ov-node-row">
                  <span class="ov-node-name">{{ n.node }}</span>
                  <span class="status-badge" :class="n.online ? 'online' : 'offline'"><span class="d"></span>{{ n.online ? '在线' : '离线' }}</span>
                  <template v-if="n.online">
                    <div class="bar-row ov-bar"><span class="bar-label">CPU</span><div class="bar-track"><div class="bar-fill" :class="pctClass(n.cpuPct)" :style="{width: n.cpuPct + '%'}"></div></div><span class="bar-val">{{ n.cpuPct }}%</span></div>
                    <div class="bar-row ov-bar"><span class="bar-label">内存</span><div class="bar-track"><div class="bar-fill c-purple" :style="{width: n.memPct + '%'}"></div></div><span class="bar-val">{{ n.memPct }}%</span></div>
                    <div class="bar-row ov-bar"><span class="bar-label">GPU</span><div class="bar-track"><div class="bar-fill" :class="pctClass(n.gpu ? n.gpu.util : 0)" :style="{width: (n.gpu ? n.gpu.util : 0) + '%'}"></div></div><span class="bar-val">{{ n.gpu ? (n.gpu.util + '%') : '—' }}</span></div>
                  </template>
                  <template v-else>
                    <span class="muted small" style="flex:1">连接失败 / 无响应</span>
                  </template>
                </div>
              </div>

              <div>
                <div class="card">
                  <div class="card-head">
                    <span class="title">运行中的任务</span><span class="spacer"></span>
                    <el-button size="small" @click="go('tasks')">全部任务</el-button>
                  </div>
                  <div v-if="!ov.tasks.runningList.length" class="empty">{{ taskHint || '当前没有运行中的任务' }}</div>
                  <div v-for="t in ov.tasks.runningList" :key="t.name" class="task-mini" @click="openCurves(t)">
                    <div class="task-mini-head">
                      <span class="task-mini-name">{{ t.name }}</span>
                      <span class="status-badge running"><span class="d"></span>运行中</span>
                      <span class="spacer"></span>
                      <span class="mono-pct">{{ hasProg(t) ? (t.progress.toFixed(1) + '%') : '未知' }}</span>
                    </div>
                    <div class="task-mini-meta">{{ t.node }}<span v-if="t.gpu"> · {{ t.gpu }}</span> · 当前阶段：{{ t.stageText }}</div>
                    <div class="track"><div class="fill" :style="{width: (hasProg(t) ? Math.min(100, t.progress) : 30) + '%'}"></div></div>
                    <div class="task-mini-foot">已运行 {{ t.elapsedText }} · 预计剩余 {{ t.etaText }}</div>
                  </div>
                </div>

                <div class="card">
                  <div class="card-head"><span class="title">GPU 状态</span><span class="spacer"></span><el-button size="small" @click="go('gpu')">详情</el-button></div>
                  <div v-if="!ov.gpu.list.length" class="empty">未检测到 GPU</div>
                  <div v-for="(g, i) in ov.gpu.list" :key="i" class="gpu-mini">
                    <div class="gpu-mini-head"><span class="mono-name">{{ g.node }}</span><span class="small muted">{{ g.name }}</span><span class="spacer"></span><span class="mono-pct">{{ g.util }}%</span></div>
                    <div class="bar-row" style="margin:4px 0"><span class="bar-label">显存</span><div class="bar-track"><div class="bar-fill c-purple" :style="{width: (100 * g.mem_used / g.mem_total) + '%'}"></div></div><span class="bar-val">{{ fmtGB(g.mem_used) }} / {{ fmtGB(g.mem_total) }} GB · {{ g.temp }}°C</span></div>
                  </div>
                </div>

                <div class="card" v-if="ov.disks && ov.disks.length">
                  <div class="card-head"><span class="title">共享磁盘</span></div>
                  <div v-for="d in ov.disks" :key="d.mount" class="bar-row">
                    <span class="bar-label" style="width:86px;flex-basis:86px">{{ d.mount }}</span>
                    <div class="bar-track"><div class="bar-fill" :class="pctClass(d.pct)" :style="{width: d.pct + '%'}"></div></div>
                    <span class="bar-val wide">余 {{ d.avail_gb }} GB / {{ d.total_gb }} GB</span>
                  </div>
                </div>
              </div>
            </div>
          </template>
          <div v-else class="empty">加载中…</div>
        </template>

        <!-- ================= 超算节点 ================= -->
        <template v-if="page === 'nodes'">
          <div class="nodes-grid">
            <div v-for="n in allNodes" :key="n.node" class="card node-card" :class="{offline: !n.online}">
              <div class="node-head">
                <span class="node-name">{{ n.node }}</span>
                <span class="status-badge" :class="n.online ? 'online' : 'offline'"><span class="d"></span>{{ n.online ? '在线' : '离线' }}</span>
                <span class="spacer" style="flex:1"></span>
                <span class="small muted" v-if="n.online">{{ n.phys }} 核 · {{ n.logical }} 线程</span>
              </div>
              <div class="node-model">{{ n.online ? n.model : '连接失败 / 无响应' }}</div>
              <template v-if="n.online">
                <div class="bar-row"><span class="bar-label">CPU</span><div class="bar-track"><div class="bar-fill" :class="pctClass(n.cpu_pct)" :style="{width: n.cpu_pct + '%'}"></div></div><span class="bar-val">{{ n.cpu_pct }}% · load {{ n.load1 }}</span></div>
                <div class="bar-row"><span class="bar-label">内存</span><div class="bar-track"><div class="bar-fill c-purple" :style="{width: n.mem_pct + '%'}"></div></div><span class="bar-val">{{ n.mem_used_gb }} / {{ n.mem_total_gb }} GB</span></div>
                <div class="bar-row" v-if="n.has_gpu"><span class="bar-label">GPU</span><div class="bar-track"><div class="bar-fill" :class="pctClass(n.gpus[0].util)" :style="{width: n.gpus[0].util + '%'}"></div></div><span class="bar-val">{{ n.gpus[0].util }}% · {{ fmtGB(n.gpus[0].mem_used) }}/{{ fmtGB(n.gpus[0].mem_total) }} GB</span></div>
                <div class="bar-row" v-else><span class="bar-label">GPU</span><span class="small muted">无 GPU</span></div>
                <div class="node-foot" style="flex-wrap:wrap;gap:6px">
                  <span>计算进程 {{ n.compute.total }}<span v-if="n.compute.vasp"> · VASP {{ n.compute.vasp }}</span><span v-if="n.compute.gpumd"> · GPUMD {{ n.compute.gpumd }}</span></span>
                  <span class="small muted">{{ procOwnerText(n) }}</span>
                  <el-button size="small" @click="openProcs(n)">进程列表</el-button>
                </div>
              </template>
            </div>
          </div>
        </template>

        <!-- ================= GPU 监控 ================= -->
        <template v-if="page === 'gpu'">
          <div v-if="!gpuList.length" class="empty">未检测到在线 GPU</div>
          <div class="nodes-grid">
            <div v-for="(g, i) in gpuList" :key="i" class="card">
              <div class="node-head">
                <span class="node-name">{{ g.node }}</span>
                <span class="status-badge online"><span class="d"></span>GPU {{ g.index }}</span>
                <span class="spacer" style="flex:1"></span>
                <span class="small muted">{{ g.temp }} °C</span>
              </div>
              <div class="node-model">{{ g.name }}</div>
              <div class="bar-row"><span class="bar-label">使用率</span><div class="bar-track"><div class="bar-fill" :class="pctClass(g.util)" :style="{width: g.util + '%'}"></div></div><span class="bar-val">{{ g.util }}%</span></div>
              <div class="bar-row"><span class="bar-label">显存</span><div class="bar-track"><div class="bar-fill c-purple" :style="{width: g.memPct + '%'}"></div></div><span class="bar-val">{{ fmtGB(g.mem_used) }} / {{ fmtGB(g.mem_total) }} GB ({{ g.memPct }}%)</span></div>
              <div class="node-foot" style="display:block">
                <div class="small muted" style="margin-bottom:6px">GPU 进程（nvidia-smi 只读快照）</div>
                <div v-if="!g.apps.length" class="small muted">无</div>
                <div v-for="(a, j) in g.apps" :key="j" class="gpu-app-row">
                  <span class="chip">PID {{ a.pid }}</span><span class="small">{{ a.mem }} MiB</span><span class="small muted mono-path">{{ a.name }}</span>
                </div>
              </div>
            </div>
          </div>
        </template>

        <!-- ================= 计算任务 ================= -->
        <template v-if="page === 'tasks'">
          <div class="ws-task-bar card">
            <template v-if="ws.configured && activeWorkspace">
              <span class="owner-tag mine">我的任务</span>
              <b>{{ activeWorkspace.nickname }}（{{ activeWorkspace.identifier }}）</b>
              <span class="small muted">UUID {{ activeWorkspace.uuid }}</span>
              <span class="small muted mono-path">· {{ activeWorkspace.remoteDir }}/AtomFlow/runs</span>
              <span class="spacer" style="flex:1"></span>
              <el-checkbox v-model="wsScopeOnly" size="small">仅当前工作空间（其他/未识别 {{ otherTaskCount }}）</el-checkbox>
              <el-button size="small" @click="openWsWizard('edit')">工作空间设置</el-button>
            </template>
            <template v-else>
              <span class="owner-tag unknown">未配置个人工作空间</span>
              <span class="small">配置后新任务写入 AtomFlow/runs/&lt;任务名&gt;_&lt;时间戳&gt;_&lt;UUID&gt;/ 并按个人 UUID 归属；旧任务只读展示。</span>
              <span class="spacer" style="flex:1"></span>
              <el-button size="small" type="primary" @click="openWsWizard('first')">配置个人工作空间</el-button>
            </template>
          </div>
          <div class="small muted ws-note">共享 Linux 账户模式仅提供应用层防误操作，无法保证成员之间的安全隔离 · 内测版本已关闭远程删除与远程终止任务功能 · 旧版任务只读展示（无法确认归属时显示未识别）</div>
          <div class="ws-task-bar card">
            <el-button size="small" @click="toggleHiddenView" :disabled="!showHiddenRuns && !hiddenRuns.length">{{ showHiddenRuns ? '返回任务列表' : '已隐藏 (' + hiddenRuns.length + ')' }}</el-button>
            <el-button size="small" type="primary" :disabled="!chosenRuns.length" @click="moveRuns">{{ showHiddenRuns ? '恢复所选' : '隐藏所选' }} ({{ chosenRuns.length }})</el-button>
            <span class="small muted">仅影响本机列表，保留历史记录和服务器文件</span>
            <span style="flex:1"></span>
            <el-button v-if="currentAlerts.length > anomalyTasks.length" size="small" @click="markLocal(currentAlerts.map(alertKey), false)">重新显示提醒 ({{ currentAlerts.length - anomalyTasks.length }})</el-button>
          </div>
          <div v-if="anomalyTasks.length" class="anomaly-panel">
            <div v-for="t in anomalyTasks" :key="alertKey(t)" class="card anomaly-card" :class="t.status">
              <div class="anomaly-head">
                <span class="anomaly-title">{{ t.status === 'failed' ? '🔴 计算任务异常退出' : '🟠 计算任务疑似卡死' }}</span>
                <span class="spacer"></span>
                <span class="small muted" v-if="t.anomaly && t.anomaly.detectedText">检测于 {{ t.anomaly.detectedText }} · 已保留最后 100 行日志</span>
                <el-button size="small" aria-label="关闭本次提醒" @click="markLocal([alertKey(t)], true)">× 关闭提醒</el-button>
              </div>
              <div class="anomaly-body">
                <div class="an-row"><span class="k">任务名称：</span><b>{{ t.name }}</b></div>
                <div class="an-row"><span class="k">计算节点：</span>{{ t.node }}</div>
                <div class="an-row"><span class="k">运行时间：</span>{{ (t.anomaly && t.anomaly.elapsedText) || t.elapsedText }}</div>
                <div class="an-row reason"><span class="k">异常原因：</span>{{ (t.anomaly && t.anomaly.reason) || t.reason || t.note }}</div>
              </div>
              <div class="anomaly-actions">
                <el-button size="small" @click="openLog(t)">查看日志</el-button>
                <el-button size="small" type="primary" @click="openAnomalyDetail(t)">查看详情</el-button>
              </div>
            </div>
          </div>
          <div class="card-head" style="margin-bottom:12px">
            <span class="hint">进度与 ETA 由真实日志计算：GPUMD 读 thermo.out 行数 + stages.csv/run.in；VASP 读 OSZICAR。速率依据后端采样窗口；无法确定时显示「未知」。</span>
            <span class="spacer"></span>
            <el-button size="small" :loading="loading" @click="manualRefresh()">刷新</el-button>
          </div>
          <div v-if="!visibleTasks.length" class="empty">{{ taskQuery.trim() ? '没有匹配的工作空间任务' : showHiddenRuns ? '暂无隐藏任务' : hiddenRuns.length ? '当前列表为空，可在「已隐藏」中恢复任务' : ws.configured ? '当前工作空间暂无任务（可取消「仅当前工作空间」查看其他/未识别旧记录）' : '暂无任务记录（tasks.json 为空）' }}</div>
          <div class="tasks-grid">
            <div v-for="t in visibleTasks" :key="runKey(t)" class="card task-card" :class="t.status">
              <div class="accent"></div>
              <div class="task-body">
                <div class="task-top">
                  <input v-if="canHideRun(t)" class="run-select" type="checkbox" v-model="selectedRuns" :value="runKey(t)" :aria-label="'选择任务 ' + t.name" />
                  <div>
                    <div class="task-name">{{ t.name }} <span class="owner-tag" :class="ownerClass(t)">{{ t.ownerLabel || '未识别任务' }}</span><span v-if="t.readOnly" class="ro-tag">只读</span></div>
                    <div class="task-meta">{{ t.node }}<span v-if="t.gpu"> · {{ t.gpu }}</span><span v-if="t.kind"> · {{ kindText(t.kind) }}</span><span v-if="t.ownerIdentifier"> · 归属 {{ t.ownerIdentifier }}</span><span v-if="t.taskUuid"> · 任务 UUID {{ String(t.taskUuid).slice(0, 8) }}…</span></div>
                  </div>
                  <span class="spacer"></span>
                  <span class="status-badge" :class="t.status"><span class="d"></span>{{ statusText(t.status) }}</span>
                </div>
                <div class="task-stage">
                  <span class="k">当前阶段：</span><span class="v">{{ t.stageText }}</span>
                  <span v-if="t.stageCount && t.stageIndex != null" class="muted small" style="margin-left:8px">阶段 {{ t.stageIndex + 1 }}/{{ t.stageCount }}</span>
                  <span v-if="t.stageProgress != null" class="muted small" style="margin-left:8px">本阶段 {{ t.stageProgress }}%</span>
                </div>
                <div class="task-progress">
                  <div class="track"><div class="fill" :class="{done: t.status === 'completed', failed: t.status === 'failed', stalled: t.status === 'stalled', unknown: !hasProg(t)}" :style="{width: hasProg(t) ? Math.min(100, t.progress) + '%' : '30%'}"></div></div>
                  <div class="pct">{{ hasProg(t) ? t.progress.toFixed(1) + '%' : '未知' }}</div>
                </div>
                <div class="task-times">
                  <span>已运行<b>{{ t.elapsedText }}</b></span>
                  <span :class="{eta: t.status === 'running'}">预计剩余<b>{{ t.etaText }}</b></span>
                  <span v-if="t.done != null && t.total">步数<b>{{ t.done }} / {{ t.total }}</b></span>
                </div>
                <div v-if="t.reason && t.status !== 'running'" class="task-note" :class="'re-' + t.status">{{ t.status === 'failed' ? '🔴 ' : (t.status === 'stalled' ? '🟠 ' : '⚪ ') }}{{ t.reason }}</div>
                <div v-if="t.note && !t.reason" class="task-note">⚠ {{ t.note }}</div>
              </div>
              <div class="task-actions">
                <el-button v-if="t.anomaly" size="small" @click="openAnomalyDetail(t)">异常详情</el-button>
                <el-button size="small" @click="openLog(t)">查看日志</el-button>
                <el-button size="small" @click="openCurves(t)">查看曲线</el-button>
                <el-button size="small" type="primary" plain v-if="t.workspace && t.taskUuid" @click="openRemoteFiles(t)">下载 / 推送结果…</el-button>
                <el-tooltip v-else :disabled="t.report" content="标准计算包任务尚未生成 report.tar.gz" placement="top">
                  <span><el-button size="small" :disabled="!t.report" @click="doFetch(t.name)">下载结果</el-button></span>
                </el-tooltip>
                <span style="flex:1"></span>
                <span class="small muted" v-if="t.updatedAt">数据 {{ fmtMs(t.updatedAt) }}</span>
              </div>
            </div>
          </div>
        </template>

        <!-- ================= 通用计算任务管理 ================= -->
        <template v-if="page === 'packages'">
          <div class="card">
            <div class="card-head">
              <span class="title">通用计算任务管理</span>
              <span class="hint">本地上传 / 模板 / atomflow.json 不需要 Git；GitHub 完全可选</span>
              <span class="spacer"></span>
              <el-button size="small" :loading="loading" @click="manualRefresh()">刷新</el-button>
            </div>
            <el-tabs v-model="pkgTab">
              <el-tab-pane label="本地上传 / 模板 / atomflow.json" name="upload">
                <div class="upload-grid">
                  <div class="up-box">
                    <div class="section-title">1. 选择上传方式</div>
                    <el-radio-group v-model="upload.kind" size="small">
                      <el-radio-button label="folder">本地文件夹</el-radio-button>
                      <el-radio-button label="zip">ZIP 压缩包</el-radio-button>
                      <el-radio-button label="script">自定义 Shell 脚本</el-radio-button>
                    </el-radio-group>
                    <div class="kv" style="margin-top:10px">
                      <div class="k">任务名称（可选）</div>
                      <div class="v"><el-input v-model="upload.name" size="small" style="width:260px" placeholder="默认取文件夹 / ZIP 名称或自动生成"></el-input></div>
                    </div>
                    <div v-if="upload.kind === 'folder'" class="up-method">
                      <div class="small muted">选择本地文件夹（递归上传其相对路径）；后端进行路径规范化与文件大小校验。</div>
                      <input type="file" webkitdirectory multiple class="plain-file" @change="onFolderPick">
                    </div>
                    <div v-else-if="upload.kind === 'zip'" class="up-method">
                      <div class="small muted">上传 ZIP 压缩包；后端拒绝 ../ 越界、绝对路径、符号链接条目与危险压缩比。</div>
                      <input type="file" accept=".zip,application/zip" class="plain-file" @change="onZipPick">
                    </div>
                    <div v-else class="up-method">
                      <div class="kv">
                        <div class="k">脚本文件名</div>
                        <div class="v"><el-input v-model="upload.scriptName" size="small" style="width:180px" placeholder="run.sh"></el-input></div>
                      </div>
                      <el-input v-model="upload.scriptContent" type="textarea" :rows="8" class="mono" style="margin-top:8px" placeholder="#!/bin/bash&#10;echo hello"></el-input>
                      <div class="small muted" style="margin-top:6px">仅保存脚本文本并自动生成 atomflow.json（custom 模板，命令 bash run.sh）；在用户确认提交前不会执行任何脚本。</div>
                      <el-button size="small" type="primary" style="margin-top:8px" :loading="upload.busy" @click="uploadScript()">保存脚本并生成任务描述</el-button>
                    </div>
                    <div v-if="upload.busy" class="small" style="margin-top:8px;color:#38bdf8">{{ upload.progress || '处理中…' }}</div>
                    <div v-else-if="upload.progress" class="small muted" style="margin-top:8px">{{ upload.progress }}</div>
                    <div v-if="upload.error" class="err-banner" style="margin-top:8px">⚠ {{ upload.error }}</div>
                    <el-alert type="warning" :closable="false" show-icon style="margin-top:12px" title="安全提示：用户确认前不得执行上传包内任何脚本（包括预检查脚本）；运行命令会先展示给你确认。POTCAR、凭据等受限制文件可本地下载但不会自动同步至 GitHub。"></el-alert>
                  </div>
                  <div class="up-box draft-box" v-if="draft">
                    <div class="card-head" style="margin-bottom:6px">
                      <span class="title">2. 任务文件与 atomflow.json</span>
                      <span class="chip">{{ draft.kind }}</span>
                      <span class="spacer"></span>
                      <el-button size="small" :disabled="upload.busy" @click="discardDraft()">丢弃草稿</el-button>
                      <el-button size="small" type="primary" :disabled="!draft.spec || upload.busy" @click="openCustomSubmit()">提交任务…</el-button>
                    </div>
                    <div class="small muted" style="margin-bottom:6px">
                      任务：<b>{{ draft.name }}</b> · {{ draft.fileCount }} 个文件 · {{ fmtBytes(draft.totalSize) }}
                      <span v-if="draft.files && draft.files.some(f => f.restricted)" style="color:#fbbf24"> · 含受限制文件（仅本地下载允许，GitHub 自动排除）</span>
                    </div>
                    <el-table :data="draft.files" size="small" max-height="150">
                      <el-table-column prop="path" label="相对路径"></el-table-column>
                      <el-table-column label="大小" width="90"><template #default="x">{{ fmtBytes(x.row.size) }}</template></el-table-column>
                      <el-table-column label="标记" width="120"><template #default="x"><span v-if="x.row.restricted" class="owner-tag other">受限制（禁同步）</span><span v-else class="small muted">—</span></template></el-table-column>
                    </el-table>
                    <div class="detect-box" v-if="draft.detection">
                      <div class="section-title" style="margin-top:10px">3. 基于文件组合的软件识别</div>
                      <div class="small">
                        当前识别：<span class="owner-tag mine">{{ draft.detection.selectedType || '未识别' }}</span>
                        <span class="muted">（{{ draft.detection.method === 'manual' ? '手动修改' : '自动识别' }}）</span>
                        <span class="muted" v-if="draft.detection.reasons && draft.detection.reasons.length"> · {{ draft.detection.reasons.join('；') }}</span>
                      </div>
                      <div class="chip-list" style="margin-top:6px">
                        <span v-for="c in draft.detection.candidates" :key="c.type" class="chip">{{ c.label }} · 置信度 {{ c.confidence }}%</span>
                      </div>
                      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:8px">
                        <span class="small muted">手动修改模板：</span>
                        <el-select :model-value="(draft.spec && draft.spec.type) || draft.detection.selectedType" size="small" style="width:190px" @change="draftTemplateChange">
                          <el-option v-for="t in draft.templates" :key="t.type" :label="t.label + '（' + t.program + '）'" :value="t.type"></el-option>
                        </el-select>
                        <el-button size="small" @click="autoDetectDraft()">重新自动识别</el-button>
                      </div>
                    </div>
                    <template v-if="draft.spec">
                      <div class="section-title" style="margin-top:10px">4. atomflow.json 任务描述（可图形化修改）</div>
                      <div class="spec-grid">
                        <label class="fld"><span>任务名称</span><el-input v-model="draft.spec.name" size="small"></el-input></label>
                        <label class="fld"><span>软件模板</span><el-input :model-value="draft.spec.type" readonly size="small"></el-input></label>
                        <label class="fld wide"><span>运行命令（提交前会展示确认）</span><el-input v-model="draft.spec.command" size="small" class="mono"></el-input></label>
                        <label class="fld"><span>CPU 核心数</span><el-input v-model.number="draft.spec.resources.cpu" type="number" size="small"></el-input></label>
                        <label class="fld"><span>GPU 块数</span><el-input v-model.number="draft.spec.resources.gpu" type="number" size="small"></el-input></label>
                        <label class="fld"><span>工作目录（相对任务目录）</span><el-input v-model="draft.spec.workdir" size="small" placeholder="."></el-input></label>
                        <label class="fld wide"><span>预期产物（逗号分隔，用于推荐/完成判定）</span>
                          <el-input :model-value="(draft.spec.expected_outputs || []).join(', ')" size="small" @change="draft.spec.expected_outputs = String($event || '').split(',').map(x => x.trim()).filter(Boolean)"></el-input>
                        </label>
                        <label class="fld wide"><span>说明（可选）</span><el-input v-model="draft.spec.description" size="small"></el-input></label>
                      </div>
                      <div class="small muted" style="margin-top:4px">自动同步排除：{{ ((draft.spec.files && draft.spec.files.sync_exclude) || []).join(', ') || '无' }}（POTCAR、cred.xml、密钥等默认受限制）</div>
                      <div style="display:flex;gap:8px;margin-top:8px;flex-wrap:wrap">
                        <el-button size="small" type="primary" @click="saveDraftSpec()">保存 atomflow.json</el-button>
                        <el-button size="small" @click="openCustomSubmit()">下一步：提交任务…</el-button>
                      </div>
                      <details style="margin-top:8px">
                        <summary class="small muted">查看自动生成的 atomflow.json 预览</summary>
                        <pre class="mono out-pre" style="max-height:220px">{{ JSON.stringify(draft.spec, null, 2) }}</pre>
                      </details>
                    </template>
                    <div v-else class="small muted" style="margin-top:8px">尚未生成 atomflow.json，请重新上传或点击自动识别。</div>
                  </div>
                </div>
              </el-tab-pane>
              <el-tab-pane label="标准计算包（GitHub，可选）" name="github">
                <div class="small muted" style="margin-bottom:8px">GitHub 为可选项；普通用户无需安装 Git：未配置仓库/未安装 Git 时仍可使用「本地上传/模板」和 SFTP 结果下载。选择 scripts/ 下的 ZIP，读取包内配置或选择脚本，也可手动填写命令。</div>
                <el-table :data="pkgs" size="small">
                  <el-table-column prop="name" label="计算包" width="150"></el-table-column>
                  <el-table-column prop="path" label="仓库路径" min-width="220"></el-table-column>
                  <el-table-column label="大小" width="100"><template #default="s">{{ fmtBytes(s.row.size) }}</template></el-table-column>
                  <el-table-column label="资源需求" width="170"><template #default="s">打开后识别，可修改</template></el-table-column>
                  <el-table-column label="操作" width="120" align="right"><template #default="s"><el-button size="small" type="primary" :loading="gitOpening===s.row.path" :disabled="!!gitOpening" @click="openGitPackage(s.row)">提交任务</el-button></template></el-table-column>
                </el-table>
                <div class="muted small" style="margin-top:8px">{{ pkgData && pkgData.fetchMsg }}</div>
              </el-tab-pane>
            </el-tabs>
          </div>

          <div class="two-col" style="margin-top:14px">
            <div class="card">
              <div class="card-head"><span class="title">本地计算包</span><span class="hint">{{ meta && meta.config ? meta.config.pkgDirName : '' }} 目录</span></div>
              <el-table :data="localPkgs" size="small" v-if="localPkgs.length">
                <el-table-column prop="name" label="名称" width="140"></el-table-column>
                <el-table-column label="大小" width="100"><template #default="s">{{ fmtBytes(s.row.size) }}</template></el-table-column>
                <el-table-column prop="mtime" label="修改时间"></el-table-column>
              </el-table>
              <div v-else class="empty">本地暂无已导出的 zip</div>
            </div>
            <div class="card">
              <div class="card-head"><span class="title">超算任务目录</span><span class="hint">runs / incoming 只读列表</span></div>
              <div class="kv">
                <div class="k">runs</div>
                <div class="v"><div class="chip-list"><span class="chip" v-for="r in remoteDirs.runs" :key="r">{{ r }}</span><span v-if="!remoteDirs.runs.length" class="muted">—</span></div></div>
                <div class="k">incoming</div>
                <div class="v"><div class="chip-list"><span class="chip" v-for="r in remoteDirs.incoming" :key="r">{{ r }}</span><span v-if="!remoteDirs.incoming.length" class="muted">—</span></div></div>
              </div>
            </div>
          </div>
        </template>

        <!-- ================= 计算结果 ================= -->
        <template v-if="page === 'results'">
          <div class="card">
            <div class="card-head">
              <span class="title">SFTP 远程结果文件浏览器</span>
              <span class="hint">多选 · 目录下载 · 文件大小统计 · 推荐选择 · 自定义匹配规则 · 本地下载与 GitHub 上传分离</span>
            </div>
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
              <el-select :model-value="remoteFilesDlg.taskUuid" placeholder="选择当前工作空间任务" style="width:280px" size="small" @change="openRemoteByUuid">
                <el-option v-for="t in browserTasks" :key="t.taskUuid" :label="t.name + ' · ' + String(t.taskUuid).slice(0, 8)" :value="t.taskUuid"></el-option>
              </el-select>
              <el-button size="small" type="primary" :disabled="!browserTasks.length" @click="openRemoteFiles(browserTasks[0])">打开 SFTP 文件浏览器</el-button>
              <span v-if="!browserTasks.length" class="small muted">当前工作空间暂无可用任务（旧记录请使用下方结果列表与拉取功能）</span>
            </div>
            <div class="small muted" style="margin-top:6px">通过 SFTP 只读浏览当前个人工作空间任务目录：支持任意后缀的输出文件/目录多选下载；勾选“下载后同时推送到 GitHub”可一次完成本地下载并进入 GitHub 上传预览确认；也可仅预览 GitHub 上传。POTCAR、凭据、密钥等受限制文件自动排除，嵌套归档/超 5MiB 文件按安全规则排除。</div>
          </div>

          <div class="card">
            <div class="card-head">
              <span class="title">拉取新结果（标准计算包）</span>
              <span class="hint">仅用于标准计算包最新 *_report.tar.gz（不推送）；其他格式输出/自定义任务请用上方 SFTP 结果浏览器</span>
              <span class="spacer"></span>
              <el-select v-model="fetchPkg" placeholder="选择计算包" style="width:220px" size="small">
                <el-option v-for="p in pkgs" :key="p.name" :label="p.name" :value="p.name"></el-option>
              </el-select>
              <el-checkbox v-model="fetchAlsoSync" size="small">拉取后同时推送 GitHub</el-checkbox>
              <el-button size="small" type="primary" :disabled="!fetchPkg || actionBusy" @click="doFetch(fetchPkg)">拉取结果</el-button>
            </div>
            <div v-if="actionOut">
              <div class="small muted" style="margin-bottom:6px">{{ actionTitle }}</div>
              <pre class="mono out-pre">{{ actionOut }}</pre>
            </div>
          </div>

          <div class="card" v-for="it in resultsItems" :key="it.package + '/' + it.stamp">
            <div class="card-head">
              <span class="title">{{ it.package }}</span>
              <span class="chip">{{ it.stamp }}</span>
              <span class="spacer"></span>
              <span class="small muted">本地 {{ meta && meta.config ? meta.config.resultDirName : '计算结果' }}/{{ it.package }}</span>
            </div>
            <div class="kv">
              <div class="k">报告文件</div>
              <div class="v">
                <div v-for="(tf, i) in it.tars" :key="i">{{ tf.name }} · {{ fmtBytes(tf.size) }} · {{ tf.mtime }}</div>
                <span v-if="!it.tars.length" class="muted">仅有 metadata</span>
              </div>
              <div class="k">归档元数据</div>
              <div class="v" v-if="it.metadata">
                SHA256 {{ String(it.metadata.report_sha256 || '').slice(0, 16) }}… · 报告{{ it.metadata.report_archived ? '已入库' : '未入库' }} · 节点 {{ it.metadata.node || '—' }} · 下载 {{ it.metadata.download_time || '—' }}
              </div>
              <div class="k" v-else>归档元数据</div>
            </div>
            <div class="small muted" v-if="!it.metadata" style="margin-top:4px">尚未归档（可到 GitHub 同步 页执行 sync）</div>
          </div>
          <div v-if="!resultsItems.length" class="card"><div class="empty">本地暂无计算结果</div></div>
        </template>

        <!-- ================= 历史记录 ================= -->
        <template v-if="page === 'history'">
          <div class="card">
            <div class="card-head"><span class="title">任务历史</span><span class="hint">tasks.json + 实时状态</span></div>
            <el-table :data="taskData" size="small">
              <el-table-column prop="name" label="任务" width="120"></el-table-column>
              <el-table-column prop="node" label="节点" width="90"></el-table-column>
              <el-table-column prop="startTime" label="记录时间" width="170"></el-table-column>
              <el-table-column label="状态" width="110"><template #default="s"><span class="status-badge" :class="s.row.status"><span class="d"></span>{{ statusText(s.row.status) }}</span></template></el-table-column>
              <el-table-column label="进度" width="90"><template #default="s">{{ hasProg(s.row) ? (s.row.progress.toFixed(1) + '%') : '未知' }}</template></el-table-column>
              <el-table-column prop="stageText" label="阶段"></el-table-column>
              <el-table-column label="已运行" width="100"><template #default="s">{{ s.row.elapsedText }}</template></el-table-column>
              <el-table-column label="本地结果" width="160"><template #default="s"><span class="chip" v-if="historyData && historyData.results && historyData.results[s.row.name]">{{ historyData.results[s.row.name].latest }} ({{ historyData.results[s.row.name].count }})</span><span v-else class="muted">—</span></template></el-table-column>
              <el-table-column label="操作" width="150"><template #default="s"><template v-if="!isOffline"><el-button size="small" @click="openLog(s.row)">日志</el-button> <el-button size="small" @click="openCurves(s.row)">曲线</el-button></template><span v-else class="small muted">离线仅本地</span></template></el-table-column>
            </el-table>
          </div>
          <div class="card">
            <div class="card-head"><span class="title">命令行日志（最近）</span><span class="hint">logs/hf_*.log</span></div>
            <pre class="mono out-pre">{{ (historyData && historyData.logTail) || '（无）' }}</pre>
          </div>
        </template>

        <!-- ================= GitHub 同步 ================= -->
        <template v-if="page === 'sync'">
          <div class="card">
            <div class="card-head"><span class="title">GitHub 仓库</span><span class="spacer"></span><el-button size="small" :loading="loading" @click="manualRefresh()">刷新</el-button></div>
            <div class="kv">
              <div class="k">仓库 / 分支</div><div class="v">{{ meta && meta.config ? meta.config.repo : '—' }} @ {{ meta && meta.config ? meta.config.branch : '—' }}</div>
              <div class="k">上传目录（仓库内）</div>
              <div class="v">
                <el-input v-model="repoPathDraft" size="small" style="width:280px" placeholder="留空表示仓库根目录，例如 results 或 计算结果" @input="repoPathDirty = true"></el-input>
                <el-button size="small" type="primary" style="margin-left:8px" :loading="actionBusy" @click="saveGitTarget()">保存上传目录</el-button>
                <div class="small muted" style="margin-top:4px">推送路径：<code>/{{ repoPathDraft || '' }}{{ repoPathDraft ? '/' : '' }}&lt;任务名&gt;/&lt;时间&gt;/report.tar.gz</code>（每个服务器配置独立保存；默认「计算结果」，留空或 / 表示仓库根目录）</div>
              </div>
              <div class="k">最新提交</div><div class="v">{{ pkgData ? pkgData.commit : '—' }}</div>
              <div class="k">提交时间</div><div class="v">{{ pkgData ? pkgData.date : '—' }}</div>
              <div class="k">计算包数量</div><div class="v">{{ pkgs.length }} 个 zip（scripts/）</div>
              <div class="k">本地结果条目</div><div class="v">{{ resultsItems.length }} 条</div>
            </div>
          </div>
          <div class="card">
            <div class="card-head">
              <span class="title">同步归档计算结果</span>
              <span class="hint">批量同步：把本地「计算结果」中的报告提交并 push 到 origin/{{ meta && meta.config ? meta.config.branch : 'main' }}；仓库上传目录可在上方设置</span>
              <span class="spacer"></span>
              <el-button size="small" type="primary" :loading="actionBusy" @click="doSync()">同步归档</el-button>
            </div>
            <div class="small muted">说明：仅同步通过检查且不超过 5 MiB 的报告，推送后核对远端提交；不会修改超算上的任何文件。</div>
            <div v-if="actionOut" style="margin-top:10px">
              <div class="small muted" style="margin-bottom:6px">{{ actionTitle }}</div>
              <pre class="mono out-pre">{{ actionOut }}</pre>
            </div>
          </div>
        </template>

        <!-- ================= 系统设置 ================= -->
        <template v-if="page === 'settings'">
          <div class="two-col">
            <div>
              <div class="card">
                <div class="card-head"><span class="title">认证与服务器</span><span class="spacer"></span>
                  <el-button size="small" @click="openServerMgr('list')">服务器管理</el-button>
                </div>
                <div class="kv">
                  <div class="k">认证状态</div><div class="v"><span :class="authOk ? 'auth-ok' : (isOffline ? 'warn' : 'auth-bad')">●</span> {{ authText }}</div>
                  <div class="k">当前服务器</div><div class="v">{{ activeProfile ? (activeProfile.name + ' · ' + activeProfile.user + '@' + activeProfile.host + ':' + activeProfile.port) : '—' }}</div>
                  <div class="k">主机指纹</div><div class="v">{{ activeProfile ? (activeProfile.fingerprintMasked || '未保存（首次连接需人工确认）') : '—' }}</div>
                  <div class="k">保存的密码</div><div class="v">{{ activeProfile && activeProfile.hasStoredPassword ? '已保存（DPAPI 加密 · 不向浏览器返回）' : (authOk ? '仅当前会话（进程内存，不落盘）' : '未保存') }}</div>
                  <div class="k">SSH 跳板机</div><div class="v"><template v-if="activeProfile && activeProfile.jump && activeProfile.jump.enabled">{{ activeProfile.jump.user }}@{{ activeProfile.jump.host }}:{{ activeProfile.jump.port }} · 指纹{{ activeProfile.hasJumpFingerprint ? '已信任' : '未确认' }}</template><span v-else class="muted">未启用</span></div>
                  <div class="k">白名单节点</div><div class="v"><div class="chip-list"><span class="chip" v-for="n in (activeProfile && activeProfile.nodes ? activeProfile.nodes : (meta && meta.config ? meta.config.allowedNodes : []))" :key="n">{{ n }}</span></div></div>
                </div>
                <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap">
                  <el-button size="small" @click="openServerMgr('list')">服务器配置管理</el-button>
                  <el-button size="small" :disabled="!(activeProfile && activeProfile.hasStoredPassword)" @click="clearCredential()">清除保存的凭据</el-button>
                  <el-button size="small" v-if="isOffline" @click="leaveMain('')">返回登录</el-button>
                </div>
                <div v-if="!authOk && !isOffline" class="err-banner" style="margin-top:12px">尚未连接服务器：请返回登录界面连接（首次连接需人工确认 SSH 主机指纹）。</div>
              </div>
              <div class="card">
                <div class="card-head"><span class="title">个人工作空间</span><span class="spacer"></span>
                  <el-button size="small" @click="openWsWizard('edit')">工作空间设置</el-button>
                  <el-button size="small" @click="openWsWizard('relink')">重新关联已有工作空间</el-button>
                </div>
                <template v-if="ws.configured && activeWorkspace">
                  <div class="kv">
                    <div class="k">昵称 / 标识</div><div class="v">{{ activeWorkspace.nickname }} · <b>{{ activeWorkspace.identifier }}</b></div>
                    <div class="k">个人 UUID</div><div class="v"><code class="fp-code" style="font-size:11px">{{ activeWorkspace.uuid }}</code></div>
                    <div class="k">个人目录</div><div class="v mono-path">{{ activeWorkspace.remoteDir }}</div>
                    <div class="k">默认计算目录</div><div class="v">AtomFlow/runs（任务目录：&lt;任务名&gt;_&lt;时间戳&gt;_&lt;UUID&gt;/）</div>
                    <div class="k">远程配置</div><div class="v">AtomFlow/.atomflow/profile.json · archive：AtomFlow/archive</div>
                    <div class="k">本地结果目录</div><div class="v mono-path">{{ activeWorkspace.localResultDir || '—' }}</div>
                    <div class="k">绑定服务器</div><div class="v">{{ activeProfile ? (activeProfile.name + ' · ' + activeProfile.user + '@' + activeProfile.host) : '—' }}（本机配置，与服务器配置绑定）</div>
                  </div>
                  <div v-if="wsWorkspaceList.length > 1" style="margin-top:10px">
                    <div class="small muted" style="margin-bottom:6px">本机已关联的多个工作空间（切换只影响任务归属过滤与提交目标，不会修改远端文件）</div>
                    <div class="chip-list">
                      <el-button v-for="w in wsWorkspaceList" :key="'ws-set-' + w.uuid" size="small" :type="w.uuid === (activeWorkspace && activeWorkspace.uuid) ? 'primary' : 'default'" :disabled="w.uuid === (activeWorkspace && activeWorkspace.uuid)" @click="activateWorkspace(w)">{{ w.nickname }}（{{ w.identifier }}）{{ w.uuid === (activeWorkspace && activeWorkspace.uuid) ? ' · 当前' : '' }}</el-button>
                    </div>
                  </div>
                </template>
                <div v-else class="small" style="padding:4px 0">尚未配置个人工作空间；请点击「工作空间设置」创建，或在换电脑后通过「重新关联已有工作空间」选择已有个人目录（自动读取已有 profile.json 的 UUID）。</div>
                <div class="ws-warn-box">⚠ {{ ws.sharedAccountWarning || '共享 Linux 账户模式仅提供应用层防误操作，无法保证成员之间的安全隔离。' }}</div>
                <div class="small muted" style="margin-top:6px">{{ ws.note || '内测版本已关闭远程删除与共享账户远程终止任务功能。' }}</div>
              </div>
              <div class="card">
                <div class="card-head"><span class="title">界面与刷新</span></div>
                <div class="kv">
                  <div class="k">自动刷新</div><div class="v"><el-switch v-model="autoRefresh" @change="setAutoRefresh"></el-switch></div>
                  <div class="k">刷新间隔</div><div class="v">
                    <el-select :model-value="refreshSec" size="small" style="width:140px" @change="setRefreshSec">
                      <el-option v-for="v in [5, 10, 15, 30, 60]" :key="v" :label="v + ' 秒'" :value="v"></el-option>
                    </el-select>
                  </div>
                  <div class="k">深色模式</div><div class="v"><el-switch :model-value="dark" @change="toggleTheme"></el-switch></div>
                  <div class="k">默认设置</div><div class="v">刷新间隔保存于 webui/data/settings.json</div>
                </div>
              </div>
              <div class="card">
                <div class="card-head"><span class="title">数据模式与提交</span></div>
                <div class="kv">
                  <div class="k">模拟模式</div><div class="v"><el-switch :model-value="isMock" :disabled="isMockEnv" @change="toggleMock"></el-switch> <span class="small muted" style="margin-left:8px">{{ isMockEnv ? '由环境变量 HF_WEB_MOCK 强制' : '开启后使用内置模拟数据（不访问超算）' }}</span></div>
                  <div class="k">允许提交任务</div><div class="v"><el-switch :model-value="settings ? settings.allow_submit : true" :disabled="isMock" @change="toggleSubmit"></el-switch> <span class="small muted" style="margin-left:8px">关闭后后端拒绝 /api/tasks/submit</span></div>
                </div>
              </div>
            </div>
            <div>
              <div class="card">
                <div class="card-head"><span class="title">异常监视阈值</span><span class="hint">每 30 秒自动监视</span></div>
                <div class="kv">
                  <div class="k">GPUMD 卡死阈值（秒）</div>
                  <div class="v"><el-input size="small" style="width:150px" type="number" :model-value="settings ? settings.stall_gpumd_seconds : 300" @change="setStallThreshold('stall_gpumd_seconds', $event)"></el-input></div>
                  <div class="k">VASP 卡死阈值（秒）</div>
                  <div class="v"><el-input size="small" style="width:150px" type="number" :model-value="settings ? settings.stall_vasp_seconds : 1800" @change="setStallThreshold('stall_vasp_seconds', $event)"></el-input></div>
                  <div class="k">判定依据</div>
                  <div class="v small muted">运行中任务的数据文件（thermo.out / OSZICAR）超过阈值无更新 → 疑似卡死；SSH/校园网断开标记「无法连接」，不判为异常；不自动重启、不终止任务。</div>
                </div>
              </div>
              <div class="card">
                <div class="card-head"><span class="title">安全约束</span></div>
                <ul class="sec-list">
                  <li>仅监听 <b>127.0.0.1:8765</b>，并校验 Host 与来源地址，拒绝非回环请求。</li>
                  <li>不向浏览器暴露密码、私钥、Token；仅返回主机指纹掩码与任务名/目录。</li>
                  <li>禁止任意 Shell：后端所有远端操作只调用 hf_web.ps1 的白名单动作（nodes / task_probe / task_log / task_curves / packages / results / fetch / sync / submit / top）。</li>
                  <li>沿用 DPAPI（Export-Clixml）加密凭据；每台服务器独立保存与校验 SSH 主机指纹，首次连接需人工确认指纹，指纹变化会拒绝登录；不保存明文密码。</li>
                  <li>服务器配置、凭据与主机指纹保存在本机用户目录（%USERPROFILE%\.hf_assistant），不写入公开源码仓库；支持注销与清除凭据/指纹。</li>
                  <li>禁止在 admin 上运行计算；提交需通过资源检查、重复提交检查、确认令牌与二次确认。</li>
                  <li>不提供任何终止任务的接口，不会自动 kill 正在运行的计算；内测版本关闭远程删除与共享账户模式远程终止任务。</li>
                  <li>个人工作空间配置保存在本机用户目录并与服务器配置绑定；远程 profile.json / .atomflow-task.json 使用个人 UUID 与任务 UUID 标识归属，禁止仅凭 SSH 用户名或 PID 判断归属（进程匹配同时校验 PID + 启动时间 + 工作目录）。</li>
                  <li>所有文件操作在后端做路径规范化与真实路径校验，拒绝 ../ 与符号链接越界；任务目录排他创建、元数据排他写入，禁止覆盖其他工作空间文件；旧任务按已有记录与工作目录关联，无法确认时只读展示。</li>
                  <li>全局资源视图仅展示进程资源占用与归属标签（我的任务 / 其他任务 / 未识别任务），不读取其他成员科研文件与日志。</li>
                  <li>共享 Linux 账户模式仅提供应用层防误操作，无法保证成员之间的安全隔离；服务器权限、SSH 配置与其他成员文件均不被修改。</li>
                  <li>升级前自动备份本地配置（servers.json / active_config.json / config.json / settings.json / tasks.json），普通备份文件不包含任何 DPAPI 凭据。</li>
                </ul>
              </div>
              <div class="card">
                <div class="card-head"><span class="title">关于</span></div>
                <div class="kv">
                  <div class="k">应用</div><div class="v">AtomFlow · 科研助手 Web UI</div>
                  <div class="k">版本</div><div class="v">{{ meta ? meta.version : '—' }}</div>
                  <div class="k">后端</div><div class="v">FastAPI (Python) · 仅本机回环</div>
                  <div class="k">前端</div><div class="v">Vue 3 · Element Plus · ECharts（资源全部本地化，离线可用）</div>
                  <div class="k">命令行</div><div class="v">hf.cmd / hf.ps1 功能保持不变，Web UI 与其共用 config.json、_hfssh.cs、DPAPI 凭据</div>
                </div>
              </div>
            </div>
          </div>
        </template>

      </div>
    </div>
  </div>

  <!-- ============ 日志对话框 ============ -->
  <el-dialog v-model="logDlg.visible" :title="'日志 · ' + logDlg.task + (logDlg.path ? ' — ' + logDlg.path : '')" width="82%" top="5vh" destroy-on-close>
    <div class="card-head" style="margin-bottom:8px">
      <span class="hint">{{ logDlg.meta || '尾部 300 行' }}</span>
      <span class="spacer"></span>
      <el-switch v-model="logDlg.auto" size="small" active-text="自动刷新"></el-switch>
      <el-button size="small" :loading="logDlg.loading" @click="reloadLog()">刷新</el-button>
    </div>
    <pre ref="logPre" class="mono log-pre">{{ logDlg.text || (logDlg.loading ? '加载中…' : (logDlg.error || '无内容')) }}</pre>
  </el-dialog>

  <!-- ============ 曲线对话框 ============ -->
  <el-dialog v-model="curvesDlg.visible" :title="'实时科研曲线 · ' + curvesDlg.task" width="90%" top="4vh" destroy-on-close>
    <div class="card-head" style="margin-bottom:8px">
      <span class="hint">{{ curvesDlg.meta || '自动解析 thermo.out / OSZICAR' }}</span>
      <span class="spacer"></span>
      <el-button size="small" :loading="curvesDlg.loading" @click="loadCurves(curvesDlg.task, curvesDlg.taskUuid)">刷新数据</el-button>
    </div>
    <div v-if="curvesDlg.error" class="err-banner" style="margin-bottom:10px">⚠ {{ curvesDlg.error }}</div>
    <div v-if="curves && curves.kind === 'gpumd'" class="chart-grid">
      <div class="chart-cell" v-if="curveT"><chart-box :option="curveT" height="248px"></chart-box><div class="cap">温度 T (K) — 时间 (ps)</div></div>
      <div class="chart-cell" v-if="curveP"><chart-box :option="curveP" height="248px"></chart-box><div class="cap">压力 P (GPa) — 时间 (ps)</div></div>
      <div class="chart-cell" v-if="curveV"><chart-box :option="curveV" height="248px"></chart-box><div class="cap">体积 V (Å³) — 时间 (ps)</div></div>
      <div class="chart-cell" v-if="curveE"><chart-box :option="curveE" height="248px"></chart-box><div class="cap">能量 K+U (eV) — 时间 (ps)</div></div>
    </div>
    <div v-else-if="curves && curves.kind === 'vasp'" class="chart-grid">
      <div class="chart-cell" v-if="curveT"><chart-box :option="curveT" height="248px"></chart-box><div class="cap">温度 T (K)</div></div>
      <div class="chart-cell" v-if="curveE"><chart-box :option="curveE" height="248px"></chart-box><div class="cap">能量 E0 (eV)</div></div>
      <div class="chart-cell" v-if="curveScf" style="grid-column: 1 / -1"><chart-box :option="curveScf" height="280px"></chart-box><div class="cap">VASP 电子自洽收敛 |ΔE| (eV, 对数坐标) — 电子迭代步</div></div>
      <div class="chart-cell" style="grid-column: 1/-1" v-if="!curveScf"><div class="cap">该 OSZICAR 尾部没有电子迭代记录</div></div>
    </div>
    <div v-else-if="!curvesDlg.loading" class="empty">暂无曲线数据</div>
    <div v-else class="empty">加载中…</div>
  </el-dialog>

  <!-- ============ 进程对话框 ============ -->
  <el-dialog v-model="procsDlg.visible" :title="'进程列表 · ' + procsDlg.node" width="88%" top="5vh" destroy-on-close>
    <el-table :data="procsDlg.procs" size="small" height="380">
      <el-table-column prop="pid" label="PID" width="80"></el-table-column>
      <el-table-column prop="comm" label="进程" width="120"></el-table-column>
      <el-table-column label="归属" width="150"><template #default="s"><span class="owner-tag" :class="s.row.ownerType === 'mine' ? 'mine' : (s.row.ownerType === 'other' ? 'other' : 'unknown')">{{ s.row.ownerLabel || '未识别任务' }}<template v-if="s.row.ownerTask"> · {{ s.row.ownerTask }}</template></span></template></el-table-column>
      <el-table-column label="已运行" width="100"><template #default="s">{{ fmtHms(s.row.etimes) }}</template></el-table-column>
      <el-table-column label="CPU%" width="80"><template #default="s">{{ s.row.pcpu.toFixed(1) }}</template></el-table-column>
      <el-table-column label="MEM%" width="80"><template #default="s">{{ s.row.pmem.toFixed(1) }}</template></el-table-column>
      <el-table-column label="RSS" width="90"><template #default="s">{{ fmtMb(s.row.rss_kb) }}</template></el-table-column>
      <el-table-column prop="args" label="命令行" min-width="260" show-overflow-tooltip></el-table-column>
    </el-table>
    <div class="card-head" style="margin-top:12px;margin-bottom:8px">
      <span class="hint">节点 top -b -n 1 快照（只读）</span>
      <span class="spacer"></span>
      <el-button size="small" :loading="procsDlg.topLoading" @click="loadTop()">加载 top</el-button>
    </div>
    <pre v-if="procsDlg.topText" class="mono console">{{ procsDlg.topText }}</pre>
  </el-dialog>

  <!-- ============ 异常详情对话框 ============ -->
  <el-dialog v-model="anomalyDlg.visible" title="异常详情" width="82%" top="5vh" destroy-on-close>
    <template v-if="anomalyDlg.task">
      <div class="kv">
        <div class="k">任务名称</div><div class="v">{{ anomalyDlg.task.name }}</div>
        <div class="k">计算节点</div><div class="v">{{ anomalyDlg.task.node }}</div>
        <div class="k">当前状态</div><div class="v"><span class="status-badge" :class="anomalyDlg.task.status"><span class="d"></span>{{ statusText(anomalyDlg.task.status) }}</span></div>
        <div class="k">运行时间</div><div class="v">{{ (anomalyDlg.task.anomaly && anomalyDlg.task.anomaly.elapsedText) || anomalyDlg.task.elapsedText }}</div>
        <div class="k">异常原因</div><div class="v" style="color:var(--red)">{{ (anomalyDlg.task.anomaly && anomalyDlg.task.anomaly.reason) || anomalyDlg.task.reason || '—' }}</div>
        <div class="k">异常类型</div><div class="v">{{ (anomalyDlg.task.anomaly && anomalyDlg.task.anomaly.category) || anomalyDlg.task.reasonCategory || '—' }}</div>
        <div class="k">检测时间</div><div class="v">{{ (anomalyDlg.task.anomaly && anomalyDlg.task.anomaly.detectedText) || '—' }}</div>
        <div class="k">日志文件</div><div class="v">{{ (anomalyDlg.task.anomaly && anomalyDlg.task.anomaly.logPath) || '—' }}</div>
      </div>
      <div class="card-head" style="margin:12px 0 6px">
        <span class="title">异常时最后 100 行日志</span><span class="spacer"></span>
        <el-button size="small" @click="openLog(anomalyDlg.task)">打开实时日志</el-button>
      </div>
      <pre class="mono log-pre anomaly-log">{{ anomalyLogText(anomalyDlg.task) || '（未捕获到日志）' }}</pre>
    </template>
  </el-dialog>

  <!-- ============ GPU 占用警告对话框 ============ -->
  <el-dialog v-model="gpuWarnDlg.visible" width="580px" top="12vh" class="gpu-warn-dialog" append-to-body
             :close-on-click-modal="false" @opened="focusGpuCancel" @closed="onGpuWarnClosed">
    <template #header><span class="gpu-warn-title">⚠️ GPU 正在被其他任务使用</span></template>
    <template v-if="gpuWarnView">
      <div class="kv gpu-warn-kv">
        <div class="k">节点：</div><div class="v">{{ gpuWarnView.node }}</div>
        <div class="k">设备：</div><div class="v">{{ gpuWarnView.device }}</div>
        <div class="k">GPU 利用率：</div><div class="v">{{ gpuWarnView.util }}%</div>
        <div class="k">显存占用：</div><div class="v">{{ gpuWarnView.memUsed }} / {{ gpuWarnView.memTotal }} MiB</div>
      </div>
      <div class="gpu-warn-sub">当前计算进程：</div>
      <table class="gpu-proc-table">
        <thead><tr><th>用户</th><th>PID</th><th>程序</th><th>显存</th></tr></thead>
        <tbody>
          <tr v-for="p in gpuWarnView.processes" :key="p.pid">
            <td>{{ p.user }}</td><td>{{ p.pid }}</td><td>{{ p.program }}</td><td>{{ p.mem_mib }} MiB</td>
          </tr>
        </tbody>
      </table>
      <div class="gpu-warn-note">同一 SSH 账户下的其他计算任务也显示在上表；<br>共享 GPU 可能导致计算速度下降，课题组建议尽量独占 GPU。</div>
      <div class="gpu-warn-actions">
        <el-button ref="gpuCancelBtn" @click="closeGpuWarn('cancel')">取消提交</el-button>
        <el-button type="warning" @click="closeGpuWarn('ack')">仍然提交</el-button>
      </div>
    </template>
  </el-dialog>

  <!-- ============ 提交向导 ============ -->
  <el-dialog v-model="submitDlg.visible" :show-close="!(submitDlg.checking || submitDlg.submitting)" :close-on-press-escape="!(submitDlg.checking || submitDlg.submitting)" title="提交计算任务" :close-on-click-modal="false" width="760px" top="6vh" destroy-on-close>
    <el-steps :active="submitDlg.step" finish-status="success" simple>
      <el-step title="选择计算包"></el-step>
      <el-step title="选择节点"></el-step>
      <el-step title="资源检查"></el-step>
      <el-step title="确认提交"></el-step>
    </el-steps>
    <div style="margin-top:16px">
      <div v-if="submitDlg.step === 0">
        <div class="kv">
          <div class="k">计算包</div>
          <div class="v"><el-select v-model="submitDlg.package" style="width:280px" @change="onSubmitPkgChange"><el-option v-for="p in pkgs" :key="p.name" :label="p.name" :value="p.name"></el-option></el-select></div>
          <div class="k">资源需求</div><div class="v">{{ needText(submitDlg.package) }}</div>
        </div>
        <el-alert type="info" :closable="false" show-icon style="margin-top:14px" title="提交将在个人工作空间 AtomFlow/runs/<任务名>_<时间戳>_<任务UUID>/ 中写入 .atomflow-task.json、上传计算包并在目标节点启动 start.sh；必须通过资源检查（含个人工作空间检查）并确认后才会执行；不会在 admin 上运行。"></el-alert>
        <div class="small muted" style="margin-top:8px" v-if="activeWorkspace">提交归属：{{ activeWorkspace.nickname }}（{{ activeWorkspace.identifier }}） · UUID {{ activeWorkspace.uuid }}</div>
        <div class="small" style="margin-top:8px;color:var(--red)" v-else>尚未配置个人工作空间，资源检查将无法通过；请先完成配置向导。</div>
        <div style="text-align:right;margin-top:16px"><el-button type="primary" :disabled="!submitDlg.package" @click="submitDlg.step = 1">下一步：选择节点</el-button></div>
      </div>
      <div v-else-if="submitDlg.step === 1">
        <div class="kv">
          <div class="k">选择节点</div>
          <div class="v">
            <el-select :disabled="submitDlg.checking || submitDlg.submitting || !!submitDlg.receipt" v-model="submitDlg.node" style="width:360px" placeholder="选择一个在线节点">
              <el-option v-for="n in allNodes" :key="n.node" :value="n.node" :disabled="!n.online"
                :label="n.node + (n.online ? '' : '（离线）') + (n.has_gpu ? ' · GPU' : ' · 无 GPU') + ' · 计算进程 ' + n.compute.total"></el-option>
            </el-select>
          </div>
          <div class="k">节点状态</div><div class="v small">{{ nodeSummary(submitDlg.node) }}</div>
        </div>
        <div style="display:flex;justify-content:space-between;margin-top:16px">
          <el-button :disabled="submitDlg.checking" @click="submitDlg.step = 0">上一步</el-button>
          <el-button type="primary" :loading="submitDlg.checking" :disabled="!submitDlg.node || submitDlg.checking || submitDlg.submitting || !!submitDlg.receipt" @click="runPrecheck()">{{ submitDlg.checking ? '正在检查节点…' : '下一步：资源检查' }}</el-button>
        </div>
      </div>
      <div v-else-if="submitDlg.step === 2">
        <div v-if="submitDlg.pre && submitDlg.pre.checks && submitDlg.pre.checks.length" class="check-list">
          <div v-for="(c, i) in submitDlg.pre.checks" :key="i" class="check-item" :class="c.ok ? 'ok' : 'bad'">
            <span class="ico">{{ c.ok ? '✓' : '✗' }}</span><span class="nm">{{ c.name }}</span><span class="dt">{{ c.detail }}</span>
          </div>
        </div>
        <div v-else-if="submitDlg.pre && submitDlg.pre.error" class="err-banner">⚠ {{ submitDlg.pre.error }}</div>
        <div v-else class="empty">正在检查资源…</div>
        <div class="muted small" v-if="submitDlg.pre && submitDlg.pre.ok">
          命令 bash {{ submitDlg.pre.need.script }} {{ submitDlg.pre.need.arg }} · 目标 {{ submitDlg.node }} · 需要 CPU {{ submitDlg.pre.need.cpu }} 核 / GPU {{ submitDlg.pre.need.gpu }} 块 · 估算空闲 CPU {{ submitDlg.pre.free_cpu }} 核
        </div>
        <div style="display:flex;justify-content:space-between;margin-top:16px">
          <el-button @click="submitDlg.step = 1">上一步</el-button>
          <el-button type="primary" :disabled="!(submitDlg.pre && submitDlg.pre.can_submit)" @click="nextFromPrecheck()">下一步：确认提交</el-button>
        </div>
      </div>
      <div v-else>
        <div class="kv">
          <div class="k">计算包</div><div class="v">{{ submitDlg.package }}</div>
          <div class="k">目标节点</div><div class="v">{{ submitDlg.node }} · {{ nodeSummary(submitDlg.node) }}</div>
          <div class="k">任务归属</div>
          <div class="v" v-if="submitDlg.pre && submitDlg.pre.workspace">个人标识 {{ submitDlg.pre.workspace.identifier }} · UUID {{ String(submitDlg.pre.workspace.uuid).slice(0, 8) }}… · {{ submitDlg.pre.workspace.remoteDir }}</div>
          <div class="v" v-else style="color:var(--red)">未配置个人工作空间</div>
          <div class="k">资源检查</div><div class="v"><span class="auth-ok">● 通过</span></div>
          <template v-if="submitDlg.pre && submitDlg.pre.need && submitDlg.pre.need.gpu > 0">
            <div class="k">GPU 占用</div>
            <div class="v">
              <template v-if="submitDlg.pre.requires_gpu_ack"><span style="color:var(--amber)">⚠ 检测到其他计算进程 · 已确认「仍然提交」</span></template>
              <template v-else-if="submitDlg.pre.gpu_check && submitDlg.pre.gpu_check.ok"><span class="auth-ok">● 未发现 GPU 计算进程（空闲）</span></template>
              <template v-else><span style="color:var(--red)">✗ 无法确认 GPU 是否空闲</span></template>
            </div>
          </template>
        </div>
        <el-alert v-if="submitDlg.receipt" role="status" type="success" show-icon :closable="false" :title="submitDlg.receipt" />
        <el-checkbox v-else-if="submitDlg.pre && submitDlg.pre.can_submit" :disabled="submitDlg.submitting" v-model="submitDlg.confirm" style="margin-top:14px">我已确认节点资源与任务信息，提交后在后台运行</el-checkbox>
        <div style="display:flex;justify-content:space-between;margin-top:16px">
          <el-button v-if="!submitDlg.receipt" :disabled="submitDlg.submitting" @click="submitDlg.step = submitDlg.pre.can_submit ? 2 : 1">{{ submitDlg.pre.can_submit ? '上一步' : '返回重新检查' }}</el-button>
          <el-button v-if="submitDlg.receipt" type="success" disabled>已提交</el-button>
          <el-button v-if="!submitDlg.receipt" type="danger" :loading="submitDlg.submitting" :disabled="!submitDlg.confirm || !submitDlg.pre || !submitDlg.pre.can_submit" @click="doSubmit()">{{ submitDlg.submitting ? '正在提交，请稍候…' : '确认提交' }}</el-button>
        </div>
        <pre v-if="submitDlg.out" class="mono out-pre" style="margin-top:12px">{{ submitDlg.out }}</pre>
      </div>
    </div>
  </el-dialog>
</div>

  <!-- ============ 首次连接：确认主机指纹 ============ -->
  <el-dialog v-model="fpDlg.visible" title="首次连接 · 确认主机指纹" width="640px" top="14vh" :close-on-click-modal="false" :close-on-press-escape="false" :show-close="false" append-to-body>
    <div class="fp-body">
      <el-alert type="warning" :closable="false" show-icon title="首次连接该主机，请人工核对 SSH 主机指纹（SHA256）。确认后按服务器独立保存；今后如指纹发生变化将拒绝登录。"></el-alert>
      <div class="kv" style="margin-top:14px">
        <div class="k">服务器</div><div class="v">{{ fpDlg.user }}@{{ fpDlg.host }}:{{ fpDlg.port }}</div>
        <div class="k">目标主机指纹</div><div class="v"><code class="fp-code">{{ fpDlg.fingerprint }}</code></div>
        <template v-if="fpDlg.jumpFingerprint">
          <div class="k">跳板机指纹</div><div class="v"><code class="fp-code">{{ fpDlg.jumpFingerprint }}</code></div>
        </template>
        <div class="k">保存位置</div><div class="v small muted">本机用户目录（按服务器独立保存），不写入源码仓库，也不发送到前端存储。</div>
      </div>
      <div v-if="fpDlg.error" class="err-banner" style="margin-top:12px">⚠ {{ fpDlg.error }}</div>
      <div class="fp-actions">
        <el-button :disabled="fpDlg.busy" @click="cancelFp()">取消（不信任）</el-button>
        <el-button type="primary" :loading="fpDlg.busy" @click="confirmFp()">确认指纹并连接</el-button>
      </div>
    </div>
  </el-dialog>

  <!-- ============ 服务器配置管理 ============ -->
  <el-dialog v-model="serverMgr.visible" :title="serverMgr.mode === 'edit' ? (serverMgr.editing && serverMgr.editing.id ? '编辑服务器配置' : '添加服务器') : '服务器配置管理'" width="88%" top="4vh" destroy-on-close append-to-body class="server-mgr-dialog">
    <template v-if="serverMgr.mode === 'list'">
      <div class="card-head" style="margin-bottom:10px">
        <span class="hint">多套服务器配置独立管理；密码仅以 DPAPI 加密保存在本机用户目录，主机指纹按服务器独立保存与校验，不写入公开源码。</span>
        <span class="spacer"></span>
        <el-button size="small" type="primary" @click="newServer()">+ 添加服务器</el-button>
      </div>
      <el-table :data="servers" size="small" max-height="450">
        <el-table-column label="名称" min-width="130">
          <template #default="s"><b>{{ s.row.name }}</b> <el-tag v-if="s.row.active" size="small" effect="dark" type="success">当前</el-tag></template>
        </el-table-column>
        <el-table-column label="服务器地址" min-width="170">
          <template #default="s">{{ s.row.user }}@{{ s.row.host }}:{{ s.row.port }}</template>
        </el-table-column>
        <el-table-column label="计算节点" min-width="140">
          <template #default="s"><span class="small muted">{{ (s.row.nodes || []).length }} 个</span> <span class="small">{{ (s.row.nodes || []).slice(0, 3).join(' ') }}{{ (s.row.nodes || []).length > 3 ? ' …' : '' }}</span></template>
        </el-table-column>
        <el-table-column label="凭据 / 指纹" min-width="190">
          <template #default="s">
            <div class="small"><span :class="s.row.hasStoredPassword ? 'auth-ok' : 'muted'">{{ s.row.hasStoredPassword ? '● 已保存密码（DPAPI）' : '○ 未保存密码' }}</span></div>
            <div class="small"><span :class="s.row.hasFingerprint ? 'auth-ok' : 'muted'">{{ s.row.hasFingerprint ? '● 主机指纹已信任' : '○ 未确认主机指纹' }}</span></div>
            <div class="small muted" v-if="s.row.jump && s.row.jump.enabled">跳板机 {{ s.row.jump.user }}@{{ s.row.jump.host }}:{{ s.row.jump.port }} · {{ s.row.hasStoredJumpPassword ? '密码已保存' : '未保存密码' }} · {{ s.row.hasJumpFingerprint ? '指纹已信任' : '指纹未确认' }}</div>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="320" align="right">
          <template #default="s">
            <el-button size="small" type="primary" @click="useServerFromMgr(s.row)">{{ entered ? '连接/切换' : '用于登录' }}</el-button>
            <el-button size="small" @click="editServer(s.row)">编辑</el-button>
            <el-button size="small" :disabled="!s.row.hasFingerprint" :loading="serverMgr.busyId === s.row.id" @click="clearFingerprint(s.row.id)">清除指纹</el-button>
            <el-button size="small" :disabled="!s.row.hasStoredPassword" :loading="serverMgr.busyId === s.row.id" @click="clearCredential(s.row.id)">清除凭据</el-button>
            <el-button size="small" type="danger" plain :loading="serverMgr.busyId === s.row.id" @click="deleteServer(s.row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!servers.length" class="empty">暂无服务器配置，点击「+ 添加服务器」创建。</div>
    </template>
    <template v-else>
      <div class="server-form" v-if="serverMgr.editing">
        <div class="section-title">基本信息</div>
        <div class="form-grid">
          <label class="fld"><span>服务器名称</span><el-input v-model="serverMgr.editing.name" placeholder="例如：超算 A / 实验室集群" size="small"></el-input></label>
          <label class="fld"><span>服务器地址</span><el-input v-model="serverMgr.editing.host" placeholder="IP 或主机名" size="small"></el-input></label>
          <label class="fld"><span>SSH 端口</span><el-input v-model="serverMgr.editing.port" type="number" size="small"></el-input></label>
          <label class="fld"><span>用户名</span><el-input v-model="serverMgr.editing.user" size="small"></el-input></label>
          <label class="fld"><span>认证方式</span><el-select v-model="serverMgr.editing.authMethod" size="small"><el-option label="密码认证（DPAPI 加密保存）" value="password"></el-option></el-select></label>
          <label class="fld"><span>密码 {{ serverMgr.editing.hasStoredPassword ? '（已保存，留空保持不变）' : '（可选；勾选记住密码才会保存）' }}</span><el-input v-model="serverMgr.editing.password" type="password" show-password size="small" placeholder="不显示已保存密码"></el-input></label>
        </div>
        <div class="form-inline">
          <el-checkbox v-model="serverMgr.editing.rememberPassword">记住密码（DPAPI 加密）</el-checkbox>
          <el-checkbox v-model="serverMgr.editing.autoLogin">自动登录</el-checkbox>
        </div>

        <div class="section-title">SSH 跳板机（可选）</div>
        <div class="form-inline"><el-checkbox v-model="serverMgr.editing.jumpEnabled">启用 SSH 跳板机</el-checkbox></div>
        <div class="form-grid" v-if="serverMgr.editing.jumpEnabled">
          <label class="fld"><span>跳板机地址</span><el-input v-model="serverMgr.editing.jumpHost" size="small"></el-input></label>
          <label class="fld"><span>跳板机端口</span><el-input v-model="serverMgr.editing.jumpPort" type="number" size="small"></el-input></label>
          <label class="fld"><span>跳板机用户名</span><el-input v-model="serverMgr.editing.jumpUser" size="small"></el-input></label>
          <label class="fld"><span>跳板机密码 {{ serverMgr.editing.hasStoredJumpPassword ? '（已保存，留空保持不变）' : '' }}</span><el-input v-model="serverMgr.editing.jump_password" type="password" show-password size="small" placeholder="不显示已保存密码"></el-input></label>
        </div>

        <div class="section-title">计算节点与远程目录</div>
        <div class="form-grid">
          <label class="fld wide"><span>计算节点列表（禁止 admin） <el-button type="primary" link size="small" @click.prevent="serverMgr.editing.nodesText=labNodes().join(' ')">填入 node04–node20（17 个）</el-button></span><el-input v-model="serverMgr.editing.nodesText" type="textarea" :rows="2" placeholder="node04 node05 … node20" size="small"></el-input></label>
          <label class="fld wide"><span>远程工作目录</span><el-input v-model="serverMgr.editing.remoteBase" placeholder="/path/to/remote/project" size="small"></el-input></label>
        </div>

        <div class="section-title">本地目录</div>
        <div class="form-grid">
          <label class="fld"><span>本地根目录</span><el-input v-model="serverMgr.editing.localRoot" size="small"></el-input></label>
          <label class="fld"><span>计算包目录</span><el-input v-model="serverMgr.editing.pkgDir" size="small"></el-input></label>
          <label class="fld"><span>结果目录</span><el-input v-model="serverMgr.editing.resultDir" size="small"></el-input></label>
          <label class="fld"><span>备份目录</span><el-input v-model="serverMgr.editing.backupDir" size="small"></el-input></label>
        </div>

        <div class="section-title">GitHub 仓库配置（可选）</div>
        <div class="form-grid">
          <label class="fld"><span>仓库（owner/repo）</span><el-input v-model="serverMgr.editing.repo" placeholder="owner/repo" size="small"></el-input></label>
          <label class="fld"><span>分支</span><el-input v-model="serverMgr.editing.branch" size="small"></el-input></label>
          <label class="fld wide"><span>本地仓库目录</span><el-input v-model="serverMgr.editing.repoDir" size="small"></el-input></label>
          <label class="fld wide"><span>GitHub 上传目录（仓库内路径，留空或 / 表示仓库根目录）</span><el-input v-model="serverMgr.editing.repoPath" size="small" placeholder="例如 results 或 计算结果（不同仓库结构可在此自定义）"></el-input></label>
        </div>

        <div class="section-title">程序路径</div>
        <div class="form-grid">
          <label class="fld"><span>GPUMD 可执行文件</span><el-input v-model="serverMgr.editing.gpumdPath" placeholder="/opt/gpumd/bin/gpumd" size="small"></el-input></label>
          <label class="fld"><span>VASP 可执行文件</span><el-input v-model="serverMgr.editing.vaspPath" placeholder="/usr/local/bin/vasp_std" size="small"></el-input></label>
        </div>
      </div>
      <div v-if="serverMgr.error" class="err-banner" style="margin-top:12px">⚠ {{ serverMgr.error }}</div>
      <div class="server-form-actions">
        <span class="small muted">密码仅通过 DPAPI 加密保存到本机用户目录；不会写入源码仓库，也不会返回浏览器。</span>
        <span class="spacer"></span>
        <el-button @click="backServerList()">取消</el-button>
        <el-button type="primary" :loading="serverMgr.saving" @click="saveServer()">保存配置</el-button>
      </div>
    </template>
  </el-dialog>

  <!-- ============ 个人工作空间配置向导 ============ -->
  <el-dialog v-model="wsWizard.visible" :title="wsWizard.mode === 'edit' ? '个人工作空间设置' : (wsWizard.mode === 'relink' ? '重新关联已有个人工作空间' : '创建个人工作空间')" width="680px" top="7vh" :close-on-click-modal="false" append-to-body class="ws-wizard-dialog">
    <div class="ws-wizard-body">
      <el-alert type="warning" :closable="false" show-icon :title="ws.sharedAccountWarning || '共享 Linux 账户模式仅提供应用层防误操作，无法保证成员之间的安全隔离。'"></el-alert>
      <div class="small muted" style="margin:10px 0 4px">
        个人配置保存在本机并与服务器配置绑定；支持选择已有个人科研目录、在共享账户家目录内新建个人目录，或换电脑后重新关联已有工作空间（自动读取已有 profile.json 的 UUID）。不允许直接把共享账户根目录设为个人工作空间；不会移动/覆盖/删除任何已有科研文件。
      </div>
      <div class="ws-form">
        <div class="ws-row">
          <label>个人昵称</label>
          <el-input v-model="wsWizard.nickname" maxlength="40" placeholder="例如：姓名或常用称呼" size="small"></el-input>
        </div>
        <div class="ws-row">
          <label>个人标识</label>
          <el-input v-model="wsWizard.identifier" maxlength="32" placeholder="2-32 位字母数字（如 LX01）" size="small"></el-input>
        </div>
        <div class="ws-row">
          <label>个人目录</label>
          <el-input v-model="wsWizard.personalDir" placeholder="选择或输入远程个人科研目录（家目录内的子目录）" size="small"></el-input>
          <el-button size="small" @click="openRemoteBrowser()">浏览远程目录</el-button>
        </div>
        <div class="small muted ws-hint">支持选择已有目录，或在浏览窗口中输入新目录名（完成配置时在允许路径下创建）。账户家目录与共享数据根目录均可浏览，但不能直接选根目录本身，请选择或新建其子目录作为个人目录。同一个人有多个科研目录时，可分别创建/关联为多个工作空间（每个目录一个，各自独立 UUID 与任务列表），在左下角账户入口切换。个人工作空间会在所选目录下新建 AtomFlow/.atomflow/profile.json、AtomFlow/runs、AtomFlow/archive。</div>
        <div class="ws-row">
          <label>默认计算目录</label>
          <el-input model-value="AtomFlow/runs" readonly size="small"></el-input>
        </div>
        <div class="ws-row">
          <label>本地结果目录</label>
          <el-input v-model="wsWizard.localResultDir" placeholder="选择本地文件夹（用于归档下载的计算结果）" size="small"></el-input>
          <el-button size="small" @click="openLocalBrowser()">选择本地文件夹</el-button>
        </div>
        <div v-if="wsWizard.mode === 'relink'" class="small muted ws-hint">换电脑重新关联：在「个人目录」选择已有工作空间的个人目录并点击完成配置；若该目录已包含 AtomFlow/.atomflow/profile.json，将提示关联并沿用原有个人 UUID。</div>
        <div v-if="wsWizard.needsRelink && wsWizard.existing" class="ws-relink-box">
          <div><b>检测到已有个人工作空间</b></div>
          <div class="small">标识：{{ wsWizard.existing.identifier }} · 昵称：{{ wsWizard.existing.nickname || '—' }}</div>
          <div class="small">已有 UUID：<code class="fp-code" style="font-size:11px">{{ wsWizard.existing.uuid }}</code></div>
          <div class="small muted">不会修改或覆盖远端已有 profile.json；确认后将本机关联到该已有工作空间（沿用其 UUID 与标识）。</div>
          <div style="margin-top:8px"><el-button size="small" type="primary" :loading="wsWizard.saving" @click="submitWsSetup(true)">关联已有工作空间</el-button></div>
        </div>
      </div>
      <div v-if="wsWizard.error" class="err-banner" style="margin-top:12px">⚠ {{ wsWizard.error }}</div>
      <div class="small muted" style="margin-top:10px">任务元数据写入每个任务目录的 .atomflow-task.json（个人 UUID、标识、任务 UUID、名称、节点、提交时间、PID 与进程启动时间、工作目录、程序、CPU/GPU、状态与退出码）；个人任务列表仅显示当前工作空间任务。</div>
    </div>
    <template #footer>
      <el-button @click="wsWizard.visible = false">稍后配置</el-button>
      <el-button type="primary" :loading="wsWizard.saving" @click="submitWsSetup(false)">完成配置</el-button>
    </template>
  </el-dialog>

  <!-- ============ 浏览远程目录 ============ -->
  <el-dialog v-model="wsBrowser.visible" title="浏览远程目录（共享账户家目录内）" width="640px" top="10vh" append-to-body destroy-on-close>
    <div class="card-head" style="margin-bottom:8px">
      <span class="small mono-path">当前：{{ wsBrowser.path || '—' }}</span>
      <span class="spacer"></span>
      <el-button size="small" :disabled="!wsBrowser.parent || wsBrowser.loading" @click="wsBrowseUp()">上一级</el-button>
      <el-button size="small" type="primary" :disabled="!wsBrowser.path || wsBrowser.loading" @click="wsBrowsePick()">选择当前目录</el-button>
    </div>
    <div v-if="wsBrowser.error" class="err-banner" style="margin-bottom:8px">⚠ {{ wsBrowser.error }}</div>
    <div v-if="wsBrowser.roots && wsBrowser.roots.length > 1" class="chip-list" style="margin-bottom:8px">
      <span class="small muted" style="align-self:center">允许的根目录：</span>
      <el-button v-for="r in wsBrowser.roots" :key="'wroot-' + r" size="small" :type="wsBrowser.path === r ? 'primary' : 'default'" @click="browseRemoteTo(r)">{{ r }}</el-button>
    </div>
    <div class="browse-list">
      <div v-if="wsBrowser.loading" class="empty">加载中…</div>
      <template v-else>
        <div v-if="!wsBrowser.entries.length" class="empty">该目录下没有子目录</div>
        <div v-for="e in wsBrowser.entries" :key="e.path" class="browse-item" :class="{disabled: e.escape || e.allowed === false}" @click="wsBrowseEnter(e)">
          <span class="bi-ico">📁</span>
          <span class="bi-name">{{ e.name }}</span>
          <span v-if="e.escape" class="owner-tag unknown">链接越界 · 禁止进入</span>
          <span v-else-if="e.isSymlink" class="small muted">符号链接</span>
          <span v-if="e.isWorkspace" class="owner-tag mine">已有工作空间 {{ e.identifier || '' }}</span>
          <span class="spacer" style="flex:1"></span>
          <span class="small muted">进入 ›</span>
        </div>
      </template>
    </div>
    <div class="browse-new">
      <span class="small muted">在当前目录下新建子目录：</span>
      <el-input v-model="wsBrowser.newName" size="small" style="width:200px" placeholder="新目录名"></el-input>
      <el-button size="small" @click="wsBrowseNewFolder()">创建并选择</el-button>
    </div>
    <div class="small muted" style="margin-top:8px">仅列出共享账户家目录内的目录；不显示或读取科研文件内容。指向家目录外的符号链接禁止进入。</div>
  </el-dialog>

  <!-- ============ 选择本地结果文件夹 ============ -->
  <el-dialog v-model="localBrowser.visible" title="选择本地结果文件夹" width="620px" top="10vh" append-to-body destroy-on-close>
    <div class="card-head" style="margin-bottom:8px">
      <span class="small mono-path">当前：{{ localBrowser.path || '—' }}</span>
      <span class="spacer"></span>
      <el-button size="small" :disabled="!localBrowser.parent" @click="localBrowseUp()">上一级</el-button>
      <el-button size="small" type="primary" :disabled="!localBrowser.path" @click="localBrowsePick()">选择当前文件夹</el-button>
    </div>
    <div v-if="localBrowser.error" class="err-banner" style="margin-bottom:8px">⚠ {{ localBrowser.error }}</div>
    <div v-if="localBrowser.roots && localBrowser.roots.length" class="chip-list" style="margin-bottom:8px">
      <el-button v-for="r in localBrowser.roots" :key="r" size="small" @click="localBrowseTo(r)">{{ r }}</el-button>
    </div>
    <div class="browse-list">
      <div v-if="localBrowser.loading" class="empty">加载中…</div>
      <template v-else>
        <div v-if="!localBrowser.entries.length" class="empty">该目录下没有子文件夹</div>
        <div v-for="e in localBrowser.entries" :key="e.path" class="browse-item" @click="localBrowseTo(e.path)">
          <span class="bi-ico">📁</span><span class="bi-name">{{ e.name }}</span>
          <span class="spacer" style="flex:1"></span><span class="small muted">进入 ›</span>
        </div>
      </template>
    </div>
    <div class="small muted" style="margin-top:8px">本地结果目录用于归档下载的计算结果；若不存在将在完成配置时创建。</div>
  </el-dialog>

  <!-- ============ 自定义任务提交确认 ============ -->
  <el-dialog v-model="customSubmitDlg.visible" :show-close="!(customSubmitDlg.checking || customSubmitDlg.submitting)" :close-on-press-escape="!(customSubmitDlg.checking || customSubmitDlg.submitting)" @closed="discardGitPackage" :title="customSubmitDlg.git ? '配置并提交 GitHub 计算包' : '提交自定义任务'"  width="780px" top="6vh" :close-on-click-modal="false" destroy-on-close append-to-body>
    <template v-if="customSubmitDlg.git">
      <div class="small muted" style="overflow-wrap:anywhere">{{ submitDraft.path }} · {{ submitDraft.commit.slice(0,8) }} · {{ submitDraft.source }}</div>
      <el-alert v-if="submitDraft.cached" type="warning" :closable="false" title="正在使用本机缓存，可能不是最新版本。" />
      <el-alert v-if="submitDraft.changed" type="warning" :closable="false" title="计算包内容已变化，未套用上次配置。请重新核对命令和资源。" />
      <el-form label-width="84px" size="small" style="margin-top:14px" :disabled="customSubmitDlg.checking || customSubmitDlg.submitting || !!customSubmitDlg.receipt">
        <el-form-item label="任务名称"><el-input v-model="submitDraft.spec.name" maxlength="64" @input="clearGitCheck" /></el-form-item>
        <el-form-item v-if="submitDraft.commands.length" label="候选脚本">
          <el-select placeholder="选择后替换运行命令，请自行补充参数" @change="v => { submitDraft.spec.command = v; clearGitCheck(); }">
            <el-option v-for="cmd in submitDraft.commands" :key="cmd" :label="cmd" :value="cmd" />
          </el-select>
        </el-form-item>
        <el-form-item label="运行命令"><el-input v-model="submitDraft.spec.command" placeholder="输入单行命令，例如 bash start.sh full" @input="clearGitCheck" /></el-form-item>
        <el-form-item label="资源需求">
          CPU 核数　<el-input-number v-model="submitDraft.spec.resources.cpu" :min="1" :max="1024" :precision="0" @change="clearGitCheck" />
          　GPU 块数　<el-input-number v-model="submitDraft.spec.resources.gpu" :min="0" :max="1" :precision="0" @change="clearGitCheck" />
        </el-form-item>
        <el-form-item><el-checkbox v-model="submitDraft.remember">提交成功后在本机记住此包的配置（命令中请勿填写密码或密钥）</el-checkbox></el-form-item>
      </el-form>
    </template>
    <div class="kv" v-if="submitDraft && submitDraft.spec">
      <div class="k">任务名称</div><div class="v"><b>{{ submitDraft.spec.name }}</b> · {{ submitDraft.spec.type }} · {{ submitDraft.spec.program }}</div>
      <div class="k">上传文件</div><div class="v">{{ submitDraft.fileCount }} 个 · {{ fmtBytes(submitDraft.totalSize) }}</div>
      <div class="k">工作空间</div><div class="v" v-if="activeWorkspace">{{ activeWorkspace.nickname }}（{{ activeWorkspace.identifier }}） · {{ activeWorkspace.remoteDir }}/AtomFlow/runs</div>
      <div class="k">选择节点</div><div class="v">
        <el-select :disabled="customSubmitDlg.checking || customSubmitDlg.submitting || !!customSubmitDlg.receipt" v-model="customSubmitDlg.node" size="small" style="width:300px" placeholder="选择在线节点" @change="customSubmitDlg.pre = null; customSubmitDlg.confirm = false; customSubmitDlg.gpuAck = false">
          <el-option v-for="n in allNodes" :key="n.node" :value="n.node" :disabled="!n.online" :label="n.node + (n.online ? '' : '（离线）') + (n.has_gpu ? ' · GPU' : '')"></el-option>
        </el-select>
        <el-button size="small" type="primary" style="margin-left:8px" :loading="customSubmitDlg.checking" :disabled="!customSubmitDlg.node || customSubmitDlg.checking || customSubmitDlg.submitting || !!customSubmitDlg.receipt" @click="runCustomPrecheck()">{{ customSubmitDlg.checking ? '正在检查节点…' : '资源检查' }}</el-button>
      </div>
    </div>
    <div class="run-cmd-box" v-if="submitDraft && submitDraft.spec">
      <div class="small muted">将在目标节点执行的运行命令（必须由你确认；确认前不会执行上传包内任何脚本，包括预检查脚本）：</div>
      <pre class="mono run-cmd">{{ customSubmitDlg.git ? submitDraft.spec.command : (customSubmitDlg.command || submitDraft.spec.command) }}</pre>
      <div class="small muted">工作目录：任务目录下 {{ submitDraft.spec.workdir || '.' }} · 资源需求 CPU {{ submitDraft.spec.resources.cpu }} 核 / GPU {{ submitDraft.spec.resources.gpu }} 块</div>
    </div>
    <div v-if="customSubmitDlg.pre && customSubmitDlg.pre.checks" class="check-list" style="margin-top:12px">
      <div v-for="(c, i) in customSubmitDlg.pre.checks" :key="i" class="check-item" :class="c.ok ? 'ok' : 'bad'">
        <span class="ico">{{ c.ok ? '✓' : '✗' }}</span><span class="nm">{{ c.name }}</span><span class="dt">{{ c.detail }}</span>
      </div>
    </div>
    <div v-if="customSubmitDlg.pre && customSubmitDlg.pre.requires_gpu_ack" class="gpu-inline-warn">
      ⚠ 检测到目标 GPU 正在被其他任务使用（同一 SSH 用户名下的任务也包含在内）。共享 GPU 可能导致计算速度下降：
      <ul>
        <li v-for="p in ((customSubmitDlg.pre.gpu_check || {}).processes || [])" :key="p.pid">{{ p.user }} · PID {{ p.pid }} · {{ p.program }} · {{ p.mem_mib }} MiB</li>
      </ul>
      <el-checkbox :disabled="customSubmitDlg.submitting || !!customSubmitDlg.receipt" v-model="customSubmitDlg.gpuAck">我已了解共享 GPU 风险，仍然提交</el-checkbox>
    </div>
    <div v-if="customSubmitDlg.pre && customSubmitDlg.pre.can_submit" style="margin-top:12px">
      <el-alert v-if="customSubmitDlg.receipt" role="status" type="success" show-icon :closable="false" :title="customSubmitDlg.receipt" />
      <el-checkbox v-else :disabled="customSubmitDlg.submitting" v-model="customSubmitDlg.confirm">我已核对上方运行命令与资源，确认在目标节点执行（之后才会执行上传包内的命令/脚本）</el-checkbox>
    </div>
    <div v-if="customSubmitDlg.error" class="err-banner" style="margin-top:10px">⚠ {{ customSubmitDlg.error }}</div>
    <pre v-if="customSubmitDlg.out" class="mono out-pre" style="margin-top:10px">{{ customSubmitDlg.out }}</pre>
    <template #footer>
      <el-button :disabled="customSubmitDlg.checking || customSubmitDlg.submitting" @click="customSubmitDlg.visible = false">{{ customSubmitDlg.receipt ? '关闭' : '取消' }}</el-button>
      <el-button v-if="!customSubmitDlg.receipt" type="danger" :loading="customSubmitDlg.submitting" :disabled="!(customSubmitDlg.pre && customSubmitDlg.pre.can_submit && customSubmitDlg.confirm && (!customSubmitDlg.pre.requires_gpu_ack || customSubmitDlg.gpuAck))" @click="submitCustom()">{{ customSubmitDlg.submitting ? '正在提交，请稍候…' : '确认提交并执行运行命令' }}</el-button>
    </template>
  </el-dialog>

  <!-- ============ SFTP 远程结果文件浏览器 ============ -->
  <el-dialog v-model="pyRun.visible" :title="pyRun.log ? '脚本日志' : '在当前目录运行 Python'" width="600px" append-to-body :close-on-click-modal="false">
    <p style="overflow-wrap:anywhere">{{ pyRun.path }} / {{ pyRun.log || pyRun.name }}</p>
    <el-select v-model="pyRun.node" placeholder="选择计算节点" :disabled="pyRun.busy" @change="pyRun.output=''">
      <el-option v-for="n in allNodes" :key="n.node" :value="n.node" :disabled="!n.online" :label="n.node + (n.online ? '' : '（离线）') + (n.has_gpu ? ' · GPU 节点，请优先选 CPU 节点' : '')" />
    </el-select>
    <template v-if="!pyRun.log">
      <p>仅限 CPU 后处理，默认隐藏 CUDA 设备。参数每行一个，含空格的路径无需加引号。</p>
      <el-input type="textarea" :rows="3" v-model="pyRun.args" :disabled="pyRun.busy" placeholder="例如 dump.xyz 或轨迹文件的绝对路径" />
    </template>
    <template v-else>
      <p>显示末尾 8 KiB。exit=0 表示正常退出。关闭后刷新远程目录可下载结果。</p>
      <pre style="max-height:36vh;overflow:auto;white-space:pre-wrap;user-select:text">{{ pyRun.output }}</pre>
    </template>
    <el-alert v-if="pyRun.error" :title="pyRun.error" type="error" :closable="false" />
    <template #footer>
      <el-button @click="pyRun.visible=false">关闭</el-button>
      <el-button type="primary" :disabled="!pyRun.node" :loading="pyRun.busy" @click="pythonAction()">{{ pyRun.log ? '刷新日志' : '预览命令' }}</el-button>
    </template>
  </el-dialog>
  <el-dialog v-model="sftp.visible" @close="closeRemote" title="远程文件 · SFTP" width="88%" top="6vh" append-to-body destroy-on-close :close-on-click-modal="false">
    <div style="display:flex;gap:8px;margin-bottom:12px">
      <el-button :disabled="sftp.busy" @click="manageRemote('list','')">起始目录</el-button>
      <el-button :disabled="sftp.busy || !sftp.path || sftp.path==='/'" @click="manageRemote('list',sftp.parent)">上一级</el-button>
      <el-input v-model="sftp.input" :disabled="sftp.busy" placeholder="输入远程绝对目录，回车打开" @keyup.enter="manageRemote('refresh',sftp.input)" />
      <el-button :loading="sftp.busy" @click="manageRemote('refresh',sftp.input)">打开 / 刷新</el-button>
    </div>
    <div class="small" style="margin-bottom:10px;overflow-wrap:anywhere">当前目录：{{ sftp.path || '未打开' }} · 共享账号下请只操作自己的文件</div>
    <el-table :data="sftp.entries" height="46vh" v-loading="sftp.busy" empty-text="暂无可显示的文件">
      <el-table-column label="名称" min-width="220">
        <template #default="{row}">
          <el-button v-if="row.type==='dir'" link type="primary" :disabled="sftp.busy" @click="manageRemote('list',(sftp.path==='/'?'':sftp.path)+'/'+row.name)">📁 {{ row.name }}</el-button>
          <span v-else>{{ row.name }}</span>
        </template>
      </el-table-column>
      <el-table-column label="大小（字节）" width="145"><template #default="{row}">{{ row.type==='dir'?'—':Number(row.size).toLocaleString() }}</template></el-table-column>
      <el-table-column prop="mtime" label="修改时间" width="180" />
      <el-table-column width="145"><template #default="{row}">
        <el-button v-if="row.type==='file' && row.name.endsWith('.py')" link type="primary" :disabled="sftp.busy" @click="openPython(row.name)">运行</el-button>
        <el-button v-if="row.type==='file' && row.name.startsWith('atomflow-') && row.name.endsWith('.log')" link type="primary" :disabled="sftp.busy" @click="openPython('',row.name)">日志</el-button>
        <el-button link type="primary" :disabled="sftp.busy" @click="manageRemote('download',row.name)">下载</el-button></template></el-table-column>
    </el-table>
    <p v-if="sftp.notice" style="user-select:text;overflow-wrap:anywhere">{{ sftp.notice }}</p>
    <el-alert v-if="sftp.error" :title="sftp.error" type="error" :closable="false" />
    <template #footer>
      <span class="small muted">单文件 ≤ 16 MiB · 不覆盖同名文件 · 不自动运行　</span>
      <input ref="sftpPicker" type="file" hidden @change="manageRemote('upload',$event.target)" />
      <el-button type="primary" :disabled="!sftp.path || sftp.busy || sftp.input!==sftp.path" @click="$refs.sftpPicker.click()">上传文件</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="remoteFilesDlg.visible" :title="'SFTP 远程文件浏览器 · ' + remoteFilesDlg.taskName" width="92%" top="4vh" destroy-on-close append-to-body>
    <div class="card-head" style="margin-bottom:8px;flex-wrap:wrap;gap:8px">
      <span class="chip">任务 UUID {{ String(remoteFilesDlg.taskUuid).slice(0, 8) }}…</span>
      <span class="small mono-path">路径：/{{ remoteFilesDlg.path || '' }}</span>
      <span class="spacer"></span>
      <el-button size="small" :disabled="!remoteFilesDlg.path || remoteFilesDlg.loading" @click="remoteGoUp()">上一级</el-button>
      <el-button size="small" :loading="remoteFilesDlg.loading" @click="loadRemoteFiles(remoteFilesDlg.path)">刷新</el-button>
    </div>
    <div class="remote-rules">
      <span class="small muted">自定义匹配规则（glob 或 /regex/，逗号/分号分隔）：</span>
      <el-input v-model="remoteFilesDlg.rulesText" size="small" style="width:300px" placeholder="例如 *.xml, OUTCAR*, /^BTE\./"></el-input>
      <el-button size="small" @click="applyRemoteRules()">应用规则</el-button>
      <span class="spacer"></span>
      <el-button size="small" @click="selectRecommendedRemote()">选择推荐项</el-button>
      <el-button size="small" @click="selectMatchedRemote()">选择匹配项</el-button>
      <el-button size="small" @click="selectAllRemote()">全选</el-button>
      <el-button size="small" @click="clearRemoteSelection()">清空选择</el-button>
    </div>
    <div v-if="remoteFilesDlg.error" class="err-banner" style="margin:8px 0">⚠ {{ remoteFilesDlg.error }}</div>
    <el-table :data="remoteFilesDlg.entries" size="small" max-height="360" @row-dblclick="remoteEnter" class="remote-files-table">
      <el-table-column width="46"><template #default="x"><input type="checkbox" :checked="!!remoteFilesDlg.selected[x.row.path]" @change="toggleRemoteEntry(x.row)"></template></el-table-column>
      <el-table-column label="名称" min-width="240"><template #default="x"><span class="rf-ico">{{ x.row.type === 'dir' ? '📁' : '📄' }}</span>
        <a v-if="x.row.type === 'dir'" href="javascript:void(0)" class="rf-name" @click="remoteEnter(x.row)">{{ x.row.name }}/</a>
        <span v-else class="rf-name">{{ x.row.name }}</span>
        <span v-if="x.row.recommended" class="owner-tag mine" style="margin-left:6px">★ 推荐</span>
        <span v-if="x.row.matchedRule" class="owner-tag other" style="margin-left:6px">匹配规则</span>
        <div v-if="x.row.reasons && x.row.reasons.length" class="small muted">{{ x.row.reasons.join(' · ') }}</div>
      </template></el-table-column>
      <el-table-column label="类型" width="80"><template #default="x">{{ x.row.type === 'dir' ? '目录' : '文件' }}</template></el-table-column>
      <el-table-column label="大小" width="110"><template #default="x">{{ fmtBytes(x.row.size || 0) }}<span v-if="x.row.type === 'dir'" class="small muted"> ({{ x.row.fileCount || 0 }} 个文件)</span></template></el-table-column>
      <el-table-column prop="mtime" label="修改时间" width="160"></el-table-column>
    </el-table>
    <div class="remote-summary">
      <span>已选择 <b>{{ remoteSelectedCount }}</b> 项 · 大小合计 <b>{{ fmtBytes(remoteSelectedSize) }}</b></span>
      <span class="spacer" style="flex:1"></span>
      <el-checkbox v-model="remoteFilesDlg.alsoPush" size="small">下载后同时推送到 GitHub（可选，仍需预览确认）</el-checkbox>
      <el-button size="small" type="primary" :loading="remoteFilesDlg.downloading" :disabled="!remoteSelectedCount" @click="downloadRemoteSelected()">下载所选到本地（SFTP）</el-button>
      <el-button size="small" :loading="remoteFilesDlg.previewing" :disabled="!remoteSelectedCount || remoteFilesDlg.publishing" @click="previewGithubPublish()">预览 GitHub 上传（报告会临时下载校验）</el-button>
    </div>
    <div v-if="remoteFilesDlg.dest" class="small" style="margin-top:6px;color:#34d399">本地保存目录：<span class="mono-path">{{ remoteFilesDlg.dest }}</span></div>
    <div v-if="remoteFilesDlg.preview" class="gh-preview-box">
      <div class="card-head"><span class="title">GitHub 上传预览（与本地下载分离）</span><span class="spacer"></span>
        <span class="small muted">允许 {{ remoteFilesDlg.preview.includedCount }} 个（{{ fmtBytes(remoteFilesDlg.preview.includedSize) }}） · 排除 {{ remoteFilesDlg.preview.excludedCount }} 个</span>
      </div>
      <div class="small muted">{{ remoteFilesDlg.preview.target }} · {{ remoteFilesDlg.preview.note }}
        <div v-for="f in remoteFilesDlg.preview.included" :key="f.path">{{ f.path }} · {{ fmtBytes(f.size) }}</div></div>
      <div v-if="remoteFilesDlg.preview.excluded && remoteFilesDlg.preview.excluded.length" style="margin-top:6px">
        <div class="small" style="color:#fbbf24">以下文件不会上传到 GitHub：</div>
        <div class="chip-list"><span v-for="e in remoteFilesDlg.preview.excluded" :key="'ex-' + e.path" class="chip">{{ e.path }} · {{ fmtBytes(e.size || 0) }} · {{ e.reason }}</span></div>
      </div>
      <div v-if="!remoteFilesDlg.preview.gitAvailable" class="small" style="color:#fbbf24;margin-top:6px">GitHub 为可选项：当前未配置仓库/分支或未安装 Git，仅可使用本地下载。</div>
      <template v-else>
        <div class="small muted" style="margin-top:6px">将包含：{{ (remoteFilesDlg.preview.included || []).map(x => x.path).join(', ') }}</div>
        <el-checkbox v-model="remoteFilesDlg.ghConfirm" style="margin-top:6px">我已核对将上传到 GitHub 的文件列表，确认排除受限制文件后上传</el-checkbox>
        <el-button size="small" type="warning" style="margin-left:8px" :loading="remoteFilesDlg.publishing" :disabled="!remoteFilesDlg.ghConfirm || !remoteFilesDlg.preview.includedCount" @click="publishGithub()">确认上传到 GitHub</el-button>
      </template>
    </div>
    <pre v-if="remoteFilesDlg.out" class="mono out-pre" style="margin-top:10px">{{ remoteFilesDlg.out }}</pre>
  </el-dialog>
</div>`
  };

  const app = createApp(App);
  // Element Plus 中文化
  try {
    if (window.ElementPlusLocaleZhCn) app.use(EP, { locale: window.ElementPlusLocaleZhCn });
    else app.use(EP);
  } catch (e) { app.use(EP); }
  if (window.AtomStudio) app.component('atom-studio',window.AtomStudio);
  app.mount('#app');
})();
