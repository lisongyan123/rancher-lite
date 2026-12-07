import {parseSi} from './units.js';
const $ = id => document.getElementById(id);
const token = location.hash.slice(1) || sessionStorage.session;
sessionStorage.session = token;
history.replaceState(null,'','/');
const editor = CodeMirror.fromTextArea($('source'), {mode:'yaml',lineNumbers:true,indentUnit:2,extraKeys:{Tab:cm=>cm.replaceSelection('  ')}});
const kinds = {pods:'容器组',deployments:'部署',statefulsets:'有状态集',daemonsets:'守护进程集',replicasets:'副本集',jobs:'任务',cronjobs:'定时任务',services:'服务',ingresses:'入口',configmaps:'配置映射',persistentvolumeclaims:'存储卷声明',events:'事件',topology:'资源拓扑'};
let config={key:'default',contexts:[]}, resource='pods', rows=[], metrics={}, serial=0, selection, original, ticket, logText='', canUpdate=false;
function el(tag,text) {
  const item=document.createElement(tag);
  item.textContent=text??'';
  return item;
}
async function api(action,data={}) {
  const response=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json','X-Session':token},body:JSON.stringify({...data,action})});
  if(response.status===403) throw Error('会话已失效，请重新启动程序');
  const result=await response.json();
  if(!response.ok) throw Error(result.error || '请求失败');
  return result;
}
function scope(){return {key:config.key,ctx:$('ctx').value,ns:$('ns').value.trim(),resource};}
function notice(e){$('notice').textContent=e.message||e;}
function feedback(e){$('feedback').textContent=e.message||e;}
for(const [id,label] of Object.entries(kinds)){
  if(id==='services'||id==='events') $('nav').append(el('small',id==='services'?'网络与配置':'诊断'));
  const button=el('button',label);
  button.dataset.id=id;
  button.onclick=()=>{resource=id;$('search').value='';refresh();};
  $('nav').append(button);
}
async function loadConfig(action){
  try{
    const result=await api(action);
    if(!result)return;
    config=result;
    $('ctx').replaceChildren(new Option('选择上下文',''),...config.contexts.map(c=>new Option(c.name,c.name)));
    $('ctx').value=config.current||'';
    choose();
  }catch(e){notice(e);}
}
function choose(){
  const ctx=config.contexts.find(c=>c.name===$('ctx').value);
  $('ns').value=ctx?.ns||'default';
  $('names').replaceChildren();
  const target=scope();
  if(ctx) api('namespaces',target).then(names=>{
    if(target.ctx===$('ctx').value&&target.key===config.key)$('names').replaceChildren(...names.map(n=>new Option(n,n)));
  }).catch(()=>{});
  refresh();
}
async function refresh(){
  const id=++serial;
  const query=scope();
  $('title').textContent=kinds[resource];
  document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('active',b.dataset.id===resource));
  rows=[];metrics={};render();
  if(!query.ctx){notice('请选择上下文，或导入来自可信来源的 kubeconfig。');return;}
  notice('正在读取 '+query.ns+' …');
  try{
    if(resource==='topology'){
      const types=['pods','replicasets','deployments','services','jobs','statefulsets','daemonsets','cronjobs'];
      const result=await Promise.allSettled(types.map(resource=>api('list',{...query,resource})));
      if(id!==serial)return;
      const pods=result[0].value||[];
      rows=result.flatMap((r,i)=>(r.value||[]).map(o=>{
        const parents=o.owners.map(p=>p.kind+' / '+p.name);
        const children=types[i]==='services'&&Object.keys(o.selector||{}).length?pods.filter(p=>Object.entries(o.selector).every(([k,v])=>p.labels[k]===v)).map(p=>p.name):[];
        return {...o,resource:types[i],relation:children.length?'→ '+children.join('、'):parents.length?'← '+parents.join('、'):'—'};
      }));
      notice(result.some(r=>r.status==='rejected')?'部分资源不可读取，仅展示可见关系。':'');
    }else{
      const list=await api('list',query);
      if(id!==serial)return;
      rows=list;notice('');
    }
    render();
    if(resource==='pods'&&rows.length){
      try{
        const usage=await api('metrics',query);
        if(id!==serial)return;
        for(const item of usage){
          const sum=k=>item.containers.reduce((n,c)=>n+parseSi(c.usage[k]),0);
          metrics[item.metadata.name]=[Math.round(sum('cpu')*1000)+' m',Math.round(sum('memory')/1048576)+' MiB'];
        }
        render();
      }catch{if(id===serial)notice('指标不可用，请检查 Metrics API 和读取权限。');}
    }
  }catch(e){if(id===serial)notice(e);}
}
function render(){
  const filtered=rows.filter(r=>(r.name+' '+JSON.stringify(r.labels)).toLowerCase().includes($('search').value.toLowerCase()));
  $('count').textContent=filtered.length+' 项';
  $('stats').replaceChildren();
  if(resource==='pods'&&rows.length){
    const running=rows.filter(r=>r.status?.phase==='Running').length;
    const restarts=rows.reduce((sum,r)=>sum+(r.status?.containerStatuses||[]).reduce((n,c)=>n+c.restartCount,0),0);
    for(const [label,value] of [['容器组总数',rows.length],['运行中',running],['容器重启次数',restarts]]){
      const card=el('article',label);card.append(el('strong',value));$('stats').append(card);
    }
  }
  const table=el('table'),header=el('tr');
  const columns=resource==='pods'?['状态','CPU','内存']:resource==='events'?['原因','消息']:resource==='topology'?['类型','上级归属 / 服务目标']:['状态 / 就绪副本'];
  for(const name of ['名称',...columns,'创建时间'])header.append(el('th',name));
  table.append(header);
  for(const r of filtered){
    const tr=el('tr'),cell=el('td'),link=el('button',r.name);
    link.onclick=()=>openResource({...scope(),resource:r.resource||resource,name:r.name});
    cell.append(link);tr.append(cell);
    const status=r.status||{};
    const state=r.ip||status.phase||(r.replicas!=null?(status.readyReplicas||0)+' / '+r.replicas:status.numberReady!=null?status.numberReady+' / '+status.desiredNumberScheduled:'—');
    const values=resource==='pods'?[state,...(metrics[r.name]||['—','—'])]:resource==='events'?[r.reason,r.message]:resource==='topology'?[kinds[r.resource],r.relation]:[state];
    for(const value of [...values,r.created?new Date(r.created).toLocaleString('zh-CN'):'—'])tr.append(el('td',value));
    table.append(tr);
  }
  const empty=el('div','暂无匹配资源');empty.className='empty';
  $('content').replaceChildren(filtered.length?table:empty);
}
function mode(name){
  for(const id of ['editing','logging','review']) $(id).hidden=id!==name;
  $('preview').disabled=!canUpdate||name!=='editing';
  if(name==='editing')editor.refresh();
}
async function openResource(q){
  selection=q;original='';canUpdate=false;ticket=null;
  $('target').textContent=[q.ctx,q.ns,q.name].join(' / ');
  $('log').hidden=true;$('download').disabled=true;
  $('panel').showModal();mode('editing');editor.setValue('');editor.setOption('readOnly',true);
  feedback('正在加载…');
  try{
    const data=await api('open',q);
    if(q!==selection)return;
    original=data.text;editor.setValue(original);editor.clearHistory();editor.setOption('readOnly',false);
    $('download').disabled=false;
    $('log').hidden=q.resource!=='pods'||!data.containers.length;
    $('container').replaceChildren(...data.containers.map(c=>new Option(c,c)));
    feedback('正在检查更新权限…');
    const allowed=await api('permission',q);
    if(q!==selection)return;
    canUpdate=allowed;$('preview').disabled=!allowed||$('editing').hidden;
    feedback(allowed?'可更新 · 提交前将执行服务端预检':'无更新权限，可在本地编辑和导出');
  }catch(e){if(q===selection)feedback(e);}
}
$('preview').onclick=async()=>{
  const q=selection,text=editor.getValue();
  $('preview').disabled=true;feedback('预检中…');
  try{
    const result=await api('preview',{...q,text});
    if(selection!==q)return;
    if(editor.getValue()!==text)throw Error('内容已变化，请重新预检');
    ticket=result.ticket;
    $('diff').replaceChildren(...result.diff.split('\n').map(line=>{
      const div=el('div',line);div.className=line.startsWith('+')?'add':line.startsWith('-')?'del':'';return div;
    }));
    mode('review');feedback('预检通过，请核对目标和差异。确认后会修改集群。');
  }catch(e){if(selection===q){feedback(e);$('preview').disabled=!canUpdate;}}
};
$('save').onclick=async()=>{
  const q=selection;
  if(!confirm('确认更新 '+[q.ctx,q.ns,q.resource,q.name].join(' / ')+'？'))return;
  $('save').disabled=true;$('close').disabled=true;
  try{
    await api('save',{...q,text:editor.getValue(),ticket});
    selection=null;$('panel').close();await refresh();
    if(!$('notice').textContent)notice('已更新 '+q.name);
  }catch(e){feedback(e);mode('editing');}
  finally{$('save').disabled=false;$('close').disabled=false;}
};
$('download').onclick=()=>{
  const a=el('a');a.href=URL.createObjectURL(new Blob([editor.getValue()],{type:'application/yaml'}));
  a.download=selection.name+'.yaml';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
};
function filterLogs(){
  $('logs').textContent=logText.split('\n').filter(l=>l.includes($('filter').value)).join('\n');
  $('logs').scrollTop=$('logs').scrollHeight;
}
let logId=0;
async function logs(){
  const q=selection,id=++logId;
  try{
    const text=await api('logs',{...q,container:$('container').value});
    if(q!==selection||id!==logId||$('logging').hidden)return;
    logText=text;filterLogs();feedback('');
  }catch(e){if(q===selection&&id===logId)feedback(e);}
}
$('log').onclick=()=>{mode('logging');logText='';$('filter').value='';filterLogs();logs();};
$('container').onchange=()=>{logText='';filterLogs();logs();};
$('filter').oninput=filterLogs;
$('yaml').onclick=$('back').onclick=()=>{mode('editing');feedback(canUpdate?'可更新':'可编辑和导出');};
$('close').onclick=()=>{
  if(original&&editor.getValue()!==original&&!confirm('放弃未保存的修改？'))return;
  selection=null;$('panel').close();
};
$('panel').oncancel=e=>{e.preventDefault();if(!$('close').disabled)$('close').click();};
$('pick').onclick=()=>loadConfig('pick');
$('ctx').onchange=choose;
$('ns').onchange=refresh;
$('ns').oninput=()=>{serial++;rows=[];render();};
$('refresh').onclick=refresh;
$('search').oninput=render;
$('exit').onclick=async()=>{await api('exit');document.body.textContent='本地服务已退出，可以关闭此页。';};
setInterval(()=>{if(selection&&!$('logging').hidden&&$('follow').checked)logs();},3000);
setInterval(()=>{if(!selection&&$('auto').checked)refresh();},15000);
loadConfig('contexts');
