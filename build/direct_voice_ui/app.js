const token=location.hash.slice(1),$=id=>document.getElementById(id);let last=0,busy=false,recording=false,live=false;
async function api(path,body){const r=await fetch(path,{method:body?'POST':'GET',headers:{'X-Control-Token':token,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});const d=await r.json();if(!r.ok)throw Error(d.error||'Local server error');return d;}
async function action(path,body){$('error').textContent='';try{await api(path,body||{});await poll();}catch(e){$('error').textContent=e.message;}}
$('preview').onclick=()=>action('/api/command',{text:$('command').value,execute:false});
$('execute').onclick=()=>action('/api/command',{text:$('command').value,execute:true});
$('read').onclick=()=>action('/api/read',{});$('release').onclick=()=>action('/api/release',{});
$('record').onclick=()=>action(recording?'/api/finish':'/api/record',{execute:$('voice-execute').checked});
$('command').onkeydown=e=>{if(e.key==='Enter')$('preview').click();};
function controls(){$('preview').disabled=busy;$('execute').disabled=busy||!live;$('read').disabled=busy;$('release').disabled=busy||!live;$('record').disabled=busy&&!recording;$('record').textContent=recording?'■ Finish recording':'● Record voice';}
async function poll(){try{const d=await api('/api/state');busy=d.busy;recording=d.recording;live=d.live;$('mode').textContent=live?'LIVE · guarded writes enabled':'PREVIEW · motors locked';$('mode').className='badge '+(live?'live':'');for(const e of d.events.filter(e=>e.id>last)){const row=document.createElement('pre');row.className=e.kind;row.textContent=e.text;$('log').append(row);last=e.id;}while($('log').children.length>100)$('log').firstChild.remove();$('log').scrollTop=$('log').scrollHeight;controls();}catch(e){$('mode').textContent='Disconnected';$('error').textContent=e.message;}}
async function loop(){await poll();setTimeout(loop,500)}loop();
