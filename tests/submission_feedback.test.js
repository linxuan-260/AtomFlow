// Run with node --test tests/submission_feedback.test.js. No server or SSH needed.
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../webui/frontend/app.js'), 'utf8');

function fixture(fetch) {
  let methods;
  const messages = [];
  const notify = message => messages.push(message);
  vm.runInNewContext(source, {
    fetch, window: {},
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
