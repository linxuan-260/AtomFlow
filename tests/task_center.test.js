const test = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')
let app
const ctx = {window:{},ElementPlus:{},Vue:{createApp(options){
  app=options
  return {use(){},component(){},mount(){}}
}}}
for(const file of ['studio','app']){
  vm.runInNewContext(fs.readFileSync(__dirname+'/../webui/frontend/'+file+'.js','utf8'),ctx)
}
test('one task center retains both routes',()=>{
  const nav=app.data().nav
  assert.equal(app.computed.sidebarItems.call({nav}).filter(n=>['tasks','studio'].includes(n.key)).length,1)
  for(const page of ['tasks','studio']){
    const inTaskCenter=app.computed.inTaskCenter.call({page})
    assert.equal(app.computed.pageInfo.call({nav,page,inTaskCenter}).title,'任务中心')
  }
})
test('shared search respects hidden records and plugin status',()=>{
  const row={name:'Demo',node:'cpu',state:'running'}
  const taskQuery=' CPU '
  const rows=[row,{...row,hidden:true,state:'failed'},{name:'other',node:'other',state:'running'}]
  assert.deepEqual(app.computed.visibleTasks.call({taskQuery,scopedTasks:rows,isHiddenRun:r=>r.hidden}),[row])
  assert.deepEqual(ctx.window.AtomStudio.computed.filtered.call({query:taskQuery,rows,filter:'running'}),[row])
})
