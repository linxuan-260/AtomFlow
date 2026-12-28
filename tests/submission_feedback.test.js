// Run with node --test tests/submission_feedback.test.js. No server or SSH needed.
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../webui/frontend/app.js'), 'utf8');

function fixture(fetch, localStorage) {
  let methods;
  const messages = [];
  const notify = message => messages.push(message);
  vm.runInNewContext(source, {
    fetch, localStorage, crypto: require('node:crypto').webcrypto, window: {},
    Vue: { createApp(app) { methods = app.methods; return { use() {}, mount() {} }; } },
    ElementPlus: { ElMessage: { success: notify, error: notify, info: notify } }
  });
  return { ...methods, messages, entered: true, page: 'tasks',
    draft: { id: 'draft', spec: { name: 'sample', command: 'bash run.sh' } } };
}

const response = data => ({ ok: true, json: async () => data });

test('manual refresh shows busy state, requests fresh data and clears on error', async () => {
  const paths = [];
  const ui = fixture(async path => {
    paths.push(path);
    if (paths.length > 1) throw Error('offline');
    return response({ tasks: [] });
  });
  const first = ui.manualRefresh();
  assert.equal(ui.loading, true);
  await Promise.all([first, ui.manualRefresh()]);
  assert.deepEqual(paths, ['/api/tasks?force=1']);
  assert.equal(ui.loading, false);
  assert.equal(ui.messages.at(-1).message, '刷新完成');
  await ui.manualRefresh();
  assert.equal(ui.loading, false);
  assert.match(ui.messages.at(-1), /刷新失败/);
});

for (const [dialog, open, check, submit] of [
  ['submitDlg', 'openSubmit', 'runPrecheck', 'doSubmit'],
  ['customSubmitDlg', 'openCustomSubmit', 'runCustomPrecheck', 'submitCustom']
]) {
  test(dialog + ' accepts one check and one submission per confirmation', async () => {
    const calls = [];
    const ui = fixture(async path => {
      calls.push(path);
      return response({ ok: true, can_submit: true, token: 'test', pid: 42 });
    });
    ui.refresh = async () => {};
    ui[open]('sample');
    const d = ui[dialog];
    d.node = 'node01';
    const burst = method => Promise.all(Array.from({ length: 8 }, () => ui[method]()));
    const checking = burst(check);
    assert.equal(d.checking, true);
    await checking;
    assert.equal(d.checking, false);
    assert.equal(calls.length, 1);
    d.confirm = true;
    const sending = burst(submit);
    assert.equal(d.submitting, true);
    await sending;
    assert.equal(d.submitting, false);
    assert.match(d.receipt, /提交成功.*node01.*42/);
    d.confirm = true;
    await ui[submit]();
    assert.equal(calls.length, 2);
  });

  test(dialog + ' blocks resubmission after lost response', async () => {
    let calls = 0;
    const ui = fixture(async () => { calls++; throw Error('timeout'); });
    ui[open]('sample');
    const d = ui[dialog];
    d.node = 'node01';
    d.pre = { can_submit: true, token: 'test' };
    d.confirm = true;
    await ui[submit]();
    assert.match(d.error || d.out, /未确认/);
    assert.equal(d.receipt, '');
    d.confirm = true;
    await ui[submit]();
    assert.equal(calls, 1);
  });
}

test('Git settings are opt-in and scoped to the exact repository path and ZIP content', async () => {
  const store = new Map();
  const storage = {getItem:k => store.get(k), setItem:(k,v) => store.set(k,v), removeItem:k => store.delete(k)};
  let digest = 'first';
  const ui = fixture(async (url, opts) => {
    const body = JSON.parse(opts.body);
    if (url.endsWith('/draft')) return response({
      ok:true, id:'git', digest, path:body.path, repo:'team/project', branch:'main',
      spec:{ name:'sample', command:'bash run.sh', resources:{cpu:1,gpu:0} }
    });
    if (url.endsWith('/spec')) return response({ok:true,spec:body.spec});
    if (url.endsWith('/precheck')) return response({ok:true,can_submit:true,token:'preview'});
    return response({ok:true,pid:123});
  }, storage);
  ui.refresh = async () => {};
  ui.pkgData = {commit:'rev'};
  const row = {path:'scripts/a/sample.zip'};
  await ui.openGitPackage(row);
  const d = ui.customSubmitDlg;
  assert.equal(d.git.remember,false);
  d.git.remember = true;
  d.git.spec.command = 'bash run.sh full';
  d.git.spec.resources.cpu = 4;
  d.node = 'node01';
  await ui.runCustomPrecheck();
  assert.equal(store.size,0);
  d.confirm = true;
  await ui.submitCustom();
  assert.equal(store.size,1);
  await ui.openGitPackage(row);
  assert.equal(ui.customSubmitDlg.git.spec.resources.cpu,4);
  assert.equal(ui.customSubmitDlg.git.spec.command,'bash run.sh full');
  assert.equal(ui.customSubmitDlg.confirm,false);
  await ui.openGitPackage({path:'scripts/b/sample.zip'});
  assert.equal(ui.customSubmitDlg.git.spec.resources.cpu,1);
  digest = 'changed';
  await ui.openGitPackage(row);
  assert.equal(ui.customSubmitDlg.git.changed,true);
  assert.equal(ui.customSubmitDlg.git.spec.command,'bash run.sh');
  assert.equal(ui.draft.id,'draft');
});

test('monitor can open during overview probes and ignores old errors', async () => {
  let fail;
  const ui = fixture(async path => {
    if (path.startsWith('/api/overview')) return response({nodes:{online:3}});
    if (path.startsWith('/api/tasks')) return new Promise((_, reject) => { fail = reject; });
    if (path === '/api/monitor?mode=auto') return response({account:'demo'});
    throw Error(path);
  });
  ui.page = 'overview';
  ui.monitorMode = 'auto';
  const pending = ui.refresh(false);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(ui.ov.nodes.online, 3);
  assert.equal(ui.ov.tasks.running, '—');
  ui.go('monitor');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(ui.monitor.account, 'demo');
  fail(Error('late'));
  await pending;
  assert.equal(ui.errorMsg, '');
  assert.equal(ui.loading, false);
});

test('new profile covers node04 through node20 and preserves existing lists', () => {
  const ui = fixture();
  const nodes = ui.blankServer(null).nodesText.split(' ');
  assert.equal(nodes.length, 17);
  assert.equal(nodes[0], 'node04');
  assert.equal(nodes.at(-1), 'node20');
  assert.equal(ui.blankServer({nodes:['node07']}).nodesText, 'node07');
});

test('lite mode is opt-in and can be switched off', () => {
  const prefs = new Map();
  const ui = fixture(null, { setItem: (k, v) => prefs.set(k, v) });
  ui.entered = false;
  ui.setLite(true);
  assert.equal(prefs.get('af_lite'), '1');
  ui.setLite(false);
  assert.equal(prefs.get('af_lite'), '0');
});

test('file browser caches navigation, bypasses on refresh and rejects late results', async () => {
  const calls = [];
  let release;
  const ui = fixture(async (url, opts) => {
    calls.push(url);
    const path = JSON.parse(opts.body).path || '/home';
    if (path === '/slow') await new Promise(r => {release = r;});
    return response({path, entries:[], parent:'/'});
  });
  ui.sftp = {cache:new Map()};
  await ui.manageRemote('open');
  await ui.manageRemote('list','/home/child');
  await ui.manageRemote('list','/home');
  assert.equal(calls.length,2);
  await ui.manageRemote('refresh','/home');
  assert.equal(calls.length,3);
  ui.sftp.cache.get('/home').at -= 16000;
  await ui.manageRemote('list','/home');
  assert.equal(calls.length,4);
  const slow = ui.manageRemote('list','/slow');
  ui.closeRemote();
  release();
  await slow;
  assert.equal(calls.at(-1),'/api/files/close');
  assert.equal(ui.sftp.cache.size,0);
  assert.equal(ui.sftp.path,'');
});
