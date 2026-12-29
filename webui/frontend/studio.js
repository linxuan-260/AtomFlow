/* Declarative recipes and M5 journals in the desktop shell. */
window.AtomStudio = {
  props:['profile','mock'], emits:['open-page'],
  data(){return {
    rows:[], scope:'', workspace:'', nodes:[], recipes:[], custom:null, busy:'', error:'',
    selected:null, filter:'', query:'', log:'', progress:'', items:[], follow:false,
    tab:'log', planning:false, files:[], name:'', node:'', command:'', cpu:1, gpu:0,
    recipe:'manual', approval:null, timer:null, alive:true, gpuInfo:null, destination:''
  }},
  computed:{
    filtered(){return this.rows.filter(r=>(!this.filter||r.state===this.filter)&&
      [r.name,r.node,r.id].join(' ').toLowerCase().includes(this.query.toLowerCase()))},
    current(){return this.rows.find(r=>r.key===this.selected)},
    preset(){return this.recipes.find(r=>r.id===this.recipe)},
    statuses(){return {running:'运行中',completed:'已完成',failed:'失败',unconfirmed:'待核实',rejected:'未启动'}},
    counts(){return Object.entries(this.statuses).map(([key,label])=>({key,label,count:this.rows.filter(r=>r.state===key).length}))}
  },
  mounted(){this.reload()},
  beforeUnmount(){this.alive=false;clearTimeout(this.timer)},
  methods:{
    async call(action,body={}){
      const res=await fetch('/api/studio/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-AtomFlow-Studio':'1'},
        body:JSON.stringify({profile:this.profile,scope:this.scope,...body})})
      const result=await res.json()
      if(!res.ok)throw Error(result.detail||'查询失败')
      if(!this.alive)throw Error('已离开任务中心')
      return result
    },
    async perform(label,fn){
      if(this.busy)return
      this.busy=label;this.error=''
      try{await fn()}catch(e){this.error=e.message;this.follow=false}
      finally{this.busy='';this.arm()}
    },
    arm(){
      clearTimeout(this.timer)
      if(this.follow&&this.alive&&this.current&&!this.planning)
        this.timer=setTimeout(()=>document.hidden?this.arm():this.details(),15000)
    },
    reload(){return this.perform('更新任务',async()=>{
      const d=await this.call('home')
      if(this.scope&&this.scope!==d.scope){this.clear();this.planning=false;this.files=[];this.approval=null}
      Object.assign(this,d)
      if(this.custom)this.recipes.push(this.custom)
    })},
    clear(){this.selected=null;this.log='';this.items=[];this.progress='';this.follow=false;this.gpuInfo=null;this.destination='';clearTimeout(this.timer)},
    pick(r){if(this.busy)return;this.clear();this.selected=r.key;this.tab='log';this.details()},
    details(){return this.perform('读取日志',async()=>{
      const d=await this.call('details',{key:this.selected})
      this.rows=d.rows;this.log=d.log||'日志暂为空';this.progress=d.progress
      if(!['running','unconfirmed'].includes(this.current?.state))this.follow=false
      this.$nextTick(()=>{const el=this.$refs.log;if(el)el.scrollTop=el.scrollHeight})
    })},
    listing(){return this.perform('读取文件',async()=>{this.items=(await this.call('files',{key:this.selected})).items})},
    gpuCheck(){return this.perform('检查 GPU',async()=>{this.gpuInfo=await this.call('gpu',{key:this.selected})})},
    save(choice){
      const expected=this.items.filter(([n,t])=>t!=='skip'&&(!choice||n===choice||n.startsWith(choice+'/')))
      if(!expected.length||!window.confirm('下载 '+(choice||'整个任务（含原始输入）')+'，共 '+expected.length+' 项到本机下载目录？'))return
      return this.perform('下载中',async()=>{this.destination=(await this.call('download',{key:this.selected,choice,expected})).path})
    },
    useRecipe(){
      const r=this.preset
      this.command=r?r.command:'python main.py';this.cpu=r?r.cpu:1;this.gpu=r?r.gpu:0
    },
    choose(e){
      this.files=Array.from(e.target.files);e.target.value=''
      if(!this.files.length)return
      this.name=this.files[0].webkitRelativePath.split('/')[0]
      const names=this.files.map(f=>this.relative(f))
      const matches=this.recipes.filter(r=>r.required.every(x=>names.includes(x)))
      this.recipe=matches.length===1?matches[0].id:'manual'
      this.useRecipe()
      this.error=matches.length>1?'匹配多种插件，请手动选择。':''
    },
    relative(f){return f.webkitRelativePath.split('/').slice(1).join('/')},
    async importRecipe(e){
      const file=e.target.files[0];e.target.value='';if(!file)return
      await this.perform('读取插件',async()=>{
        if(file.size>16384)throw Error('插件超过 16 KiB')
        const raw=await file.text()
        const r=await this.call('recipe',{custom:raw})
        if(this.recipes.some(x=>x.id===r.id)||r.id==='manual')throw Error('插件名重复')
        this.custom={...r,raw};this.recipes=this.recipes.filter(x=>!x.raw).concat(this.custom)
        this.recipe=r.id;this.useRecipe()
      })
    },
    async contents(){
      if(!this.files.length||this.files.length>1000||this.files.reduce((a,f)=>a+f.size,0)>16777216)
        throw Error('请选择不超过 1000 个文件、16 MiB 的任务文件夹')
      return Promise.all(this.files.map(f=>new Promise((resolve,reject)=>{
        const reader=new FileReader()
        reader.onerror=()=>reject(Error('无法读取文件，请重新选择文件夹'))
        reader.onload=()=>resolve({name:this.relative(f),data:reader.result.split(',')[1]})
        reader.readAsDataURL(f)
      })))
    },
    review(){return this.perform('核对输入',async()=>{
      if(!this.node||!this.name||!this.command)throw Error('请补全任务名、命令和节点')
      this.approval=await this.call('preview',{files:await this.contents(),name:this.name,node:this.node,
        cpu:this.cpu,gpu:this.gpu,recipe:this.recipe,custom:this.preset?.raw,command:this.command})
    })},
    submit(){return this.perform('正在提交',async()=>{
      const token=this.approval.token
      try{
        const d=await this.call('submit',{token,confirm:true,files:await this.contents()})
        this.rows=d.rows;this.planning=false;this.name='';this.node='';this.files=[];this.clear();this.filter='';this.query=''
        if(d.state==='unconfirmed'||d.state==='rejected')this.error=this.statuses[d.state]+'，请核对记录，勿直接重提'
        else ElementPlus.ElMessage.success('提交返回 · '+this.statuses[d.state])
      }catch(e){throw Error('请先核对任务记录，勿重复提交。'+e.message)}finally{this.approval=null}
    })}
  },
  template:`
<section class="af-studio">
  <div class="af-summary">
    <button v-for="s in counts" :class="[s.key,{chosen:filter===s.key}]" @click="filter=filter===s.key?'':s.key">
      <span><i></i>{{s.label}}</span><b>{{s.count}}</b>
    </button>
  </div>
  <div class="card">
    <div class="card-head"><span class="title">{{workspace||'个人工作空间'}}</span>
      <span class="hint">本机插件任务</span><span class="spacer"></span>
      <el-button size="small" @click="$emit('open-page','packages')">GitHub 计算包</el-button>
      <el-button size="small" type="primary" :disabled="!!busy||!scope||mock" @click="planning=true;follow=false;arm()">＋ 新建插件任务</el-button>
    </div>
    <el-alert v-if="error&&!planning" :title="error" type="warning" :closable="false"/>
    <div class="af-tools">
      <el-input v-model="query" size="small" placeholder="搜索任务名、节点或 ID" clearable style="width:260px"/>
      <el-button v-if="filter" size="small" @click="filter=''">全部状态 ×</el-button>
      <span class="muted">{{busy||('共 '+filtered.length+' 条')}}</span>
    </div>
    <el-table :data="filtered" row-key="key" highlight-current-row @row-click="pick" max-height="325" empty-text="暂无匹配任务 · 原版任务请查看「工作空间任务」">
      <el-table-column prop="name" label="任务名称" min-width="160" show-overflow-tooltip/>
      <el-table-column prop="node" label="节点" width="105"/>
      <el-table-column label="状态" width="112"><template #default="{row:r}"><span :class="['af-state',r.state]">{{statuses[r.state]}}</span></template></el-table-column>
      <el-table-column label="CPU / GPU" width="110"><template #default="{row:r}">{{r.cpu}} / {{r.gpu}}</template></el-table-column>
      <el-table-column prop="code" label="退出码" width="90"/>
      <el-table-column prop="id" label="任务 ID" min-width="135" show-overflow-tooltip/>
    </el-table>
  </div>
  <div v-if="current" class="card">
    <div class="card-head"><span class="title">{{current.name}}</span><span class="hint">{{current.node}} · {{progress}}</span><span class="spacer"></span>
      <el-switch v-model="follow" active-text="跟踪 15s" @change="arm"/>
      <el-button size="small" :loading="!!busy" @click="details">刷新日志</el-button>
    </div>
    <el-tabs v-model="tab" @tab-change="t=>{if(t==='files'&&!items.length)listing()}">
      <el-tab-pane label="运行日志" name="log"><pre ref="log" class="af-terminal">{{log||busy}}</pre>
        <small class="muted">output.log 末尾 32 KiB · 前台退出码不代表科学计算成功</small>
      </el-tab-pane>
      <el-tab-pane label="结果文件" name="files">
        <el-button size="small" :disabled="!!busy" @click="listing">刷新清单</el-button>
        <el-button size="small" :disabled="!!busy||!items.length" @click="save('')">下载整个任务</el-button>
        <p v-if="destination">已下载至 {{destination}}</p>
        <div class="af-list"><div v-for="f in items" :key="f[0]"><span>{{f[1]==='D'?'▣ ':''}}{{f[0]}}</span>
          <small>{{f[2]}} B</small><el-button link type="primary" :disabled="!!busy||f[1]==='skip'" @click="save(f[0])">下载</el-button></div></div>
      </el-tab-pane>
      <el-tab-pane label="GPU 环境" name="gpu"><el-button size="small" :disabled="!!busy" @click="gpuCheck">只读检查 {{current.node}}</el-button>
        <pre v-if="gpuInfo" class="af-terminal">{{gpuInfo.cards||'未获取设备信息'}}{{'\\n'}}{{gpuInfo.libs.join('\\n')||'未发现 libcusolver.so.10'}}{{'\\n'}}{{gpuInfo.programs}}</pre>
      </el-tab-pane>
    </el-tabs>
  </div>
  <el-dialog v-model="planning" width="665px" :close-on-click-modal="false" :show-close="!busy" :close-on-press-escape="!busy" @closed="approval=null" :title="approval?'确认真实 SSH 提交':'新建插件任务'">
    <el-alert v-if="error" type="warning" :title="error" :closable="false"/>
    <div v-if="!approval">
      <div class="af-tools"><el-button :disabled="!!busy" @click="$refs.folder.click()">选择计算文件夹</el-button><el-button :disabled="!!busy" @click="$refs.importer.click()">导入 JSON 插件</el-button><small>{{files.length}} 个文件</small></div>
      <input ref="folder" type="file" webkitdirectory multiple hidden @change="choose"/>
      <input ref="importer" type="file" accept=".json" hidden @change="importRecipe"/>
      <el-form label-position="top" :disabled="!!busy">
        <div class="af-grid">
          <el-form-item label="任务名"><el-input v-model="name"/></el-form-item>
          <el-form-item label="计算插件"><el-select v-model="recipe" @change="useRecipe"><el-option value="manual" label="自定义"/><el-option v-for="r in recipes" :key="r.id" :label="r.id" :value="r.id"/></el-select></el-form-item>
        </div>
        <el-form-item label="启动命令"><el-input v-model="command" placeholder="python main.py"/></el-form-item>
        <p v-if="preset" class="muted">{{preset.note}}</p>
        <div class="af-grid three">
          <el-form-item label="计算节点"><el-select v-model="node"><el-option v-for="n in nodes" :key="n" :value="n"/></el-select></el-form-item>
          <el-form-item label="CPU 核数"><el-input-number v-model="cpu" :min="1" :precision="0"/></el-form-item>
          <el-form-item label="GPU 数量"><el-input-number v-model="gpu" :min="0" :precision="0"/></el-form-item>
        </div>
      </el-form>
      <small>仅限允许直连的 SSH 节点 · 最多 1000 个文件、16 MiB · 请勿选择含凭据的目录</small>
    </div>
    <div v-else>
      <el-alert type="warning" title="将上传全部列出的文件并实际运行命令，请核对权限和输入。" :closable="false"/>
      <p>{{workspace}} / {{node}} · {{name}} · CPU {{cpu}} 核 / GPU {{gpu}} 张</p>
      <pre class="af-terminal">{{approval.command}}</pre>
      <div class="af-list"><div v-for="f in files"><span>{{relative(f)}}</span><small>{{f.size}} B</small></div></div>
      <small>SHA-256 · {{approval.digest.slice(0,16)}}…</small>
    </div>
    <template #footer><el-button :disabled="!!busy" @click="approval?approval=null:planning=false">{{approval?'返回修改':'取消'}}</el-button>
      <el-button v-if="!approval" type="primary" :loading="!!busy" @click="review">检查并预览</el-button>
      <el-button v-else type="danger" :loading="!!busy" @click="submit">确认真实提交</el-button>
    </template>
  </el-dialog>
</section>`
}
