(() => {
const $=id=>document.getElementById(id);let data,busy=false,dirty=false;let choices=[],costChoices=[],costDirty=false;
function el(tag,text){const x=document.createElement(tag);if(text!=null)x.textContent=text;return x;}
const formatNumber=value=>value==null?'Ko‘rsatilmagan':new Intl.NumberFormat('uz-UZ',{maximumFractionDigits:2}).format(Number(value));
function renderProducts(){
 const query=$('linkoSearch').value.trim().toLocaleLowerCase();
 const products=data.products.filter(p=>[p.title,p.vendor_code,p.barcode].some(v=>String(v||'').toLocaleLowerCase().includes(query)));
 $('linkoInventorySummary').textContent=`${products.length} / ${data.products.length} mahsulot · Tannarx: ${data.products.filter(p=>p.unitCost!=null).length} mahsulotda ko‘rsatilgan`;
 $('linkoProducts').replaceChildren();
 for(const p of products){
  const tr=el('tr'),title=el('td');title.append(el('strong',p.title),el('p',`${p.vendor_code||'—'} · ${p.barcode||'—'}`));tr.append(title);
  for(const v of [p.unitCost,p.balance,p.reserved,p.available,p.defects,p.given,p.availableCost])tr.append(el('td',formatNumber(v)));
  $('linkoProducts').append(tr);
 }
 if(!products.length){const tr=el('tr'),cell=el('td',data.products.length?'Mahsulot topilmadi.':'Linko ma’lumotlari hali olinmagan. Yangilash tugmasini bosing.');cell.colSpan=8;tr.append(cell);$('linkoProducts').append(tr);}
}
async function api(path,body){const r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Local-Request':'catalog'},body:JSON.stringify(body)}:{});const d=await r.json();if(!r.ok)throw Error(d.error||'Ulanish xatosi');return d;}
const costLabels={matched:'Tannarx topildi',unmatched:'Moslik topilmadi',ambiguous:'Bir nechta nashr — tanlang',variant_review:'Variantni tanlang',cost_missing:'Linkoda tannarx yo‘q',source_missing:'Linko mahsuloti yo‘q',excluded:'Avtomatik moslik o‘chirilgan',identity_changed:'SKU o‘zgargan — qayta tanlang'};
function filterCosts(){const q=$('costSearch').value.trim().toLocaleLowerCase();for(const x of costChoices)x.tr.hidden=!x.search.includes(q);}
function renderCosts(){
 const c=data.costs;$('costCurrency').value=c.currency||'';$('costRows').replaceChildren();costChoices=[];
 $('costSummary').textContent=`${c.matched} / ${c.total} SKU tannarxi topildi · ${c.currency||'Linko valyutasi tasdiqlanmagan'} · Har 2 soatda${c.sourceAt?' · '+new Date(c.sourceAt).toLocaleString('uz-UZ',{timeZone:'Asia/Tashkent'}):''}${c.stale?' · Ma’lumot eskirgan: yangilang':''}`;
 for(const r of c.rows){const tr=el('tr'),title=el('td'),choice=el('td'),source=el('td',r.linkoTitle||'—'),amount=el('td',formatNumber(r.unitCost)),status=el('td',costLabels[r.status]||r.status),select=el('select');
 title.append(el('strong',r.title),el('p',`${r.shop} · SKU ${r.skuId} · ${r.variant} · ${r.barcode}`));
 select.setAttribute('aria-label',`${r.title} · SKU ${r.skuId}: tannarx manbasi`);
 select.append(new Option('Avtomatik moslash','auto'),new Option('Moslamaslik','none'));
 for(const p of data.products.filter(p=>p.eligible))select.append(new Option(`${p.title} · ${p.vendor_code||p.id}`,p.id));
 select.value=r.override===null?'none':String(r.override);choice.append(select);tr.append(title,choice,source,amount,status);$('costRows').append(tr);
 const item={key:r.key,select,tr,changed:false,search:[r.title,r.variant,r.barcode,r.skuId,r.shop].join(' ').toLocaleLowerCase()};costChoices.push(item);
 select.addEventListener('change',()=>{costDirty=true;item.changed=true;const p=data.products.find(p=>String(p.id)===select.value);source.textContent=p?.title||'Saqlangach aniqlanadi';amount.textContent=formatNumber(p?.unitCost);status.textContent='Saqlanmagan';});
 }filterCosts();
}
$('costSearch').addEventListener('input',filterCosts);
$('costCurrency').addEventListener('change',()=>{costDirty=true;});
$('costForm').onsubmit=e=>{e.preventDefault();action(async()=>{if(dirty)throw Error('Avval qoldiq mosliklarini saqlang.');const mappings=costChoices.filter(x=>x.changed).map(x=>({key:x.key,linkoId:x.select.value==='auto'?'auto':x.select.value==='none'?null:Number(x.select.value)}));data=await api('/api/linko/costs',{revision:data.costs.revision,mappings,currency:$('costCurrency').value||null});costDirty=false;render();$('linkoMessage').textContent='Tannarx mosliklari saqlandi. Sotuv tahlili yangilandi.';});};
function render(){
 $('linkoStatus').textContent=`${data.configured?'Token sozlangan':'Token sozlanmagan'} · ${data.sourceAt?'Oxirgi tekshiruv: '+new Date(data.sourceAt).toLocaleString('uz-UZ',{timeZone:'Asia/Tashkent'}):'Hali tekshirilmagan'}${data.nextEpoch?' · Keyingi: '+new Date(data.nextEpoch*1000).toLocaleString('uz-UZ',{timeZone:'Asia/Tashkent'}):''}`;
 $('linkoError').textContent=data.error||'';$('linkoEnabled').checked=!!data.enabled;
 $('linkoCount').textContent=`${data.mappings.length} SKU bog‘langan · ${data.unmappedCount} moslanmagan`;
 $('linkoMappings').replaceChildren();choices=[];
 const mapped=new Map(data.mappings.map(m=>[m.skuId,m.linkoId]));const results=new Map((data.rows||[]).map(r=>[r.skuId,r]));
 for(const s of data.skus){const tr=el('tr'),title=el('td'),cell=el('td'),qty=el('td'),cost=el('td'),status=el('td'),select=el('select');
  title.append(el('strong',s.title),el('p',`${s.shop} · SKU ${s.skuId} · ${s.barcode}`));select.setAttribute('aria-label',`${s.title} · SKU ${s.skuId}: Linko mahsuloti`);select.style.maxWidth='100%';
  select.append(new Option('Moslanmagan — qoldiq o‘zgarmaydi',''));
  for(const p of data.products.filter(p=>p.eligible))select.append(new Option(`${p.title} · ${p.vendor_code||p.id}`,p.id));
  select.value=mapped.get(s.skuId)||'';const update=()=>{const p=data.products.find(p=>String(p.id)===select.value);qty.textContent=p?`${p.available} dona`:'—';cost.textContent=formatNumber(p?.unitCost);};update();select.addEventListener('change',()=>{dirty=true;update();});
  const result=results.get(s.skuId);status.textContent=result?.reason||'Hali yuborilmagan';cell.append(select);tr.append(title,cell,qty,cost,status);$('linkoMappings').append(tr);choices.push({skuId:s.skuId,select});
 }
 renderProducts();renderCosts();
}
async function action(fn){if(busy)return;busy=true;const buttons=[...document.querySelectorAll('main button')];buttons.forEach(b=>b.disabled=true);try{await fn();}catch(e){$('linkoMessage').textContent=e.message;}finally{busy=false;buttons.forEach(b=>b.disabled=false);}}
$('linkoSearch').addEventListener('input',()=>{if(data)renderProducts();});
$('linkoRefresh').onclick=()=>action(async()=>{if(dirty||costDirty)throw Error('Avval mosliklarni saqlang.');$('linkoMessage').textContent='Linko tannarxi va qoldig‘i olinmoqda…';data=await api('/api/linko/refresh',{});render();$('linkoMessage').textContent='Linko tannarxi va qoldig‘i yangilandi. Uzum qoldig‘i o‘zgarmadi.';});
$('linkoSync').onclick=()=>action(async()=>{if(dirty||costDirty)throw Error('Avval mosliklarni saqlang.');if(!data.enabled)throw Error('Avval sinxronlashni yoqing va saqlang.');$('linkoMessage').textContent='Uzum qoldig‘i tekshirilmoqda…';data=await api('/api/linko/sync',{});render();$('linkoMessage').textContent=data.error||'Tekshiruv tugadi. Har bir SKU natijasini jadvaldan ko‘ring.';});
$('linkoForm').onchange=()=>dirty=true;
$('linkoForm').onsubmit=e=>{e.preventDefault();action(async()=>{if(costDirty)throw Error('Avval tannarx mosliklarini saqlang.');const mappings=choices.filter(x=>x.select.value).map(x=>({skuId:x.skuId,linkoId:Number(x.select.value)}));data=await api('/api/linko/settings',{revision:data.revision,enabled:$('linkoEnabled').checked,mappings});dirty=false;render();$('linkoMessage').textContent='Mosliklar saqlandi.';});};
window.addEventListener('beforeunload',e=>{if(dirty||costDirty){e.preventDefault();e.returnValue='';}});
action(async()=>{data=await api('/api/linko');render();$('linkoMessage').textContent='';});
})();

