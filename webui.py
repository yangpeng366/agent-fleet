# -*- coding: utf-8 -*-
"""webui.py —— fleetd 的手机端面板（单文件 HTML，无外部依赖）。"""

HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Agent 舰队</title>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:#0f1115;color:#e6e8ec;font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,"PingFang SC","Microsoft YaHei",sans-serif}
header{position:sticky;top:0;z-index:9;background:#0f1115f2;backdrop-filter:blur(8px);padding:14px 16px 10px;border-bottom:1px solid #232733}
h1{margin:0;font-size:17px;font-weight:600;letter-spacing:.2px}
#sub{margin-top:4px;font-size:12px;color:#8b93a3}
#wrap{padding:12px 12px 40px;max-width:820px;margin:0 auto}
.host{margin:0 0 18px}
.host h2{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:0 0 8px;padding:0 4px;font-size:13px;color:#aab2c1;font-weight:600}
.host h2 .cwd{font-weight:400;color:#6f7787;font-size:12px}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;vertical-align:middle}
.s{background:#161a22;border:1px solid #232733;border-radius:10px;padding:10px 12px;margin:0 0 8px}
.row{display:flex;align-items:center;justify-content:space-between;gap:8px}
.id{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px;color:#cfd5e0}
.chip{font-size:11px;padding:2px 8px;border-radius:999px;background:#1f2530;color:#9aa3b2;white-space:nowrap}
.chip.running{background:#12331f;color:#5fd08a}
.chip.done{background:#12303a;color:#63c7e0}
.chip.stalled{background:#3a2f12;color:#e3c063}
.chip.aborted{background:#3a1414;color:#e08585}
.cwd{margin-top:4px;font-size:12px;color:#7b8393;word-break:break-all}
.msg{margin-top:7px;font-size:13px;color:#c3cad6;white-space:pre-wrap;max-height:5.5em;overflow:hidden}
form{display:flex;gap:6px;margin-top:9px}
input{flex:1;min-width:0;background:#0f1218;border:1px solid #2a3040;color:#e6e8ec;border-radius:8px;padding:8px 10px;font-size:14px}
input:focus{outline:none;border-color:#3d6ea5}
button{background:#2b6cb0;border:0;color:#fff;border-radius:8px;padding:8px 14px;font-size:13px;font-weight:600}
button:disabled{opacity:.5}
.empty{text-align:center;color:#6f7787;padding:40px 0;font-size:13px}
#dispatch{background:#161a22;border:1px solid #2b3a4d;border-radius:10px;padding:10px 12px;margin:0 0 14px}
#dispatch h3{margin:0 0 8px;font-size:13px;color:#9fb3c8;font-weight:600}
#dispatch .row2{display:flex;gap:6px;margin-bottom:6px}
select{background:#0f1218;border:1px solid #2a3040;color:#e6e8ec;border-radius:8px;padding:8px 10px;font-size:14px}
a{color:#63c7e0}
</style>
</head>
<body>
<header>
  <h1>Agent 舰队 <button style="float:right;font-weight:400;font-size:12px;padding:5px 10px" onclick="notifyFeishu()">推飞书</button></h1>
  <div id="sub">载入中…</div>
</header>
<div id="dispatch">
  <h3>派新活</h3>
  <div class="row2"><select id="dhost"></select><input id="dcwd" placeholder="工作目录，如 D:\gitAll\mpd" autocomplete="off"></div>
  <div class="row2"><input id="dtext" placeholder="任务描述" autocomplete="off"><button onclick="run2()">派出</button></div>
</div>
<div id="wrap"></div>
<script>
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function chip(s){return {running:'运行中',done:'已完成',stalled:'疑似挂起',aborted:'已中止',idle:'空闲'}[s]||s}
function ago(sec){sec=Math.floor(sec||0);if(sec<60)return sec+' 秒前';if(sec<3600)return Math.floor(sec/60)+' 分钟前';if(sec<86400)return Math.floor(sec/3600)+' 小时前';return Math.floor(sec/86400)+' 天前'}
async function send(form,host,id){
  const box=form.querySelector('input'); const btn=form.querySelector('button'); const text=box.value.trim();
  if(!text) return false;
  box.value=''; box.disabled=true;
  // 投递要几秒（会话定位 + 拉起 codex exec resume），按钮要有状态，否则像「点不动」
  if(btn){ btn.disabled=true; btn.textContent='投递中…'; }
  try{
    const r=await fetch('/api/prompt',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({host:host,session_id:id,text:text})});
    const j=await r.json();
    alert(j.ok?('已投递，任务 '+(j.task&&j.task.id||'')):(j.error||'投递失败'));
  }catch(e){ alert('投递失败：'+e); }
  box.disabled=false; if(btn){ btn.disabled=false; btn.textContent='发送'; }
  load(); return false;
}
async function notifyFeishu(){
  try{ const r=await fetch('/api/notify'); const j=await r.json(); alert(j.ok?'已推送飞书':'推送失败'); }
  catch(e){ alert('推送失败：'+e); }
}
async function run2(){
  const host=document.getElementById('dhost').value;
  const cwd=document.getElementById('dcwd').value.trim();
  const text=document.getElementById('dtext').value.trim();
  if(!host||!cwd||!text){ alert('请填主机、目录、任务'); return; }
  try{ const r=await fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({host:host,cwd:cwd,text:text})}); const j=await r.json();
    alert(j.ok?('已派出，任务 '+(j.task&&j.task.id||'')):(j.error||'派活失败'));
    if(j.ok){ document.getElementById('dtext').value=''; } }
  catch(e){ alert('派活失败：'+e); }
}
async function load(){
  let st;
  try{ st=await (await fetch('/api/state',{cache:'no-store'})).json(); }
  catch(e){ document.getElementById('sub').textContent='后端不可达'; return; }
  const now=Date.now()/1000; let total=0,run=0,html='';
  const sel=document.getElementById('dhost');
  if(sel.options.length!==st.hosts.length){
    sel.innerHTML='';
    for(const h of st.hosts){ const o=document.createElement('option'); o.value=h.name; o.textContent=h.name; sel.appendChild(o); }
  }
  for(const h of st.hosts){
    const ss=(h.sessions||[]); total+=ss.length;
    const r=ss.filter(function(x){return x.status==='running'}).length; run+=r;
    html+='<div class="host"><h2><span><span class="dot" style="background:'+(h.ok?'#4ade80':'#f87171')+'"></span>'+esc(h.name)+'</span>'
      +'<span class="cwd">'+ss.length+' 会话 · '+r+' 运行</span></h2>';
    if(!ss.length) html+='<div class="s cwd">'+(h.ok?'暂无会话':('离线：'+esc(h.error||'')))+'</div>';
    for(const s of ss){
      html+='<div class="s"><div class="row"><span class="id">'+esc(s.id.slice(0,8))+'</span>'
        +'<span class="chip '+s.status+'">'+chip(s.status)+' · '+ago(now-s.last_activity)+'</span></div>'
        +'<div class="cwd">'+esc(s.cwd_short||'')+'</div>'
        +'<div class="msg">'+esc((s.last_message||'').slice(0,400))+'</div>'
        +'<form onsubmit="return send(this,'+JSON.stringify(s.host)+','+JSON.stringify(s.id)+')">'
        +'<input type="text" placeholder="给该会话回话…" autocomplete="off"><button>发送</button></form></div>';
    }
    html+='</div>';
  }
  if(!total) html='<div class="empty">当前没有会话</div>';
  document.getElementById('wrap').innerHTML=html;
  document.getElementById('sub').textContent=run+' 个运行中 / 共 '+total+' 会话 · '+new Date().toLocaleTimeString();
}
load(); setInterval(load,8000);
</script>
</body>
</html>
"""
