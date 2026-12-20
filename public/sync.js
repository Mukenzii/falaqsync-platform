const $=id=>document.getElementById(id);let state,busy=false,dirty=false;
function node(tag,text){const e=document.createElement(tag);if(text!=null)e.textContent=text;return e;}
async function api(path,body){const r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Local-Request':'catalog'},body:JSON.stringify(body)}:{});const s=await r.json();if(!r.ok)throw Error(s.error||'So‘rov bajarilmadi.');return s;}
function say(s){$('syncMessage').textContent=s;}
const when=v=>v?new Date(v).toLocaleString('uz-UZ'):'—';
const statusNames={sent:'Yuborildi',unchanged:'O‘zgarish yo‘q',paused:'To‘xtatildi',sending:'Natija kutilmoqda',disabled:'Formula o‘chirilgan'};
const fields=['currency','rate','multiplier','addend','roundingStep','roundingMode'];
function show(v){if(v==null||v==='')return '—';return String(v);}
function render(){const s=state.settings;for(const f of fields)$(f).value=s[f];$('confirmed').checked=s.confirmed;$('enabled').checked=s.enabled;dirty=false;
const w=state.watch;$('watchState').textContent=`Oxirgi tekshiruv: ${when(w.lastCheck)}. Muvaffaqiyatli: ${when(w.lastOk)}.${w.lastError?' Xato: '+w.lastError:''} Moslangan juftliklar: ${state.pairs}.`;
const box=$('changes');box.replaceChildren();if(!state.changes.length)box.append(node('p','Hozircha o‘zgarish qayd etilmagan.'));
for(const c of [...state.changes].reverse()){const card=node('article');card.className='editor-panel';card.append(node('h3',`${c.title||c.skuId} · SKU ${c.skuId}`),node('p',`${when(c.at)} · ${c.label}: ${show(c.old)} → ${show(c.new)}`));
card.append(node('p',c.ozonOffer?`Ozon: ${c.ozonOffer}`:'Ozon’da moslanmagan'));box.append(card);}
const h=$('priceHistory');h.replaceChildren();for(const a of [...state.history].reverse())h.append(node('li',`${when(a.at)} · ${statusNames[a.status]||a.status} · ${a.items?.length||0} ta narx${a.message?' — '+a.message:''}`));}
function body(){return {revision:state.settings.revision,enabled:$('enabled').checked,confirmed:$('confirmed').checked,...Object.fromEntries(fields.map(f=>[f,$(f).value.trim()]))};}
function renderPreview(p){const box=$('previewRows');box.replaceChildren();if(p.message){box.append(node('p',p.message));return;}
const table=node('table'),head=node('tr');for(const t of ['Kitob','Ozon artikuli','Uzum narxi','Ozon hozir','Formula natijasi','Holat'])head.append(node('th',t));table.append(head);
for(const r of p.rows){const tr=node('tr');for(const v of [r.title||r.sku,r.offerId,show(r.uzumPrice),show(r.ozonPrice),show(r.target),r.problem||(r.change?'Yangilanadi':'Bir xil')])tr.append(node('td',v));table.append(tr);}box.append(table);}
async function action(fn){if(busy)return;busy=true;const buttons=[...document.querySelectorAll('button')];buttons.forEach(b=>b.disabled=true);try{await fn();}catch(e){say(e.message);}finally{busy=false;buttons.forEach(b=>b.disabled=false);}}
async function load(){state=await api('/api/sync');render();}
$('priceForm').addEventListener('input',()=>dirty=true);
$('priceForm').addEventListener('submit',e=>{e.preventDefault();action(async()=>{await api('/api/sync/settings',body());await load();say('Formula saqlandi.');});});
$('preview').addEventListener('click',()=>action(async()=>{if(dirty){say('Avval formulani saqlang.');return;}say('Ozon narxlari olinmoqda…');renderPreview(await api('/api/sync/preview',{}));say('Natija tayyor.');}));
$('pushNow').addEventListener('click',()=>action(async()=>{if(dirty){say('Avval formulani saqlang.');return;}const r=await api('/api/sync/prices',{});await load();say(r.message||statusNames[r.status]||'Natijani tarixdan tekshiring.');}));
$('checkNow').addEventListener('click',()=>action(async()=>{say('Uzum katalogi o‘qilmoqda…');const r=await api('/api/sync/uzum-check',{});await load();say(r.lastError?'Uzum tekshiruvi bajarilmadi: '+r.lastError:`Tekshirildi. Yangi o‘zgarishlar: ${r.lastChanges||0}.`);}));
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
action(load);
