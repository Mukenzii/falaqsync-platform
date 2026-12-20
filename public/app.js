const $ = id => document.getElementById(id);
const MAX = 100;
let data, selected = new Set(), visible = [], catalogPage = 0, catalogView = 'table';
const CATALOG_PAGE_SIZE = 20;
try{if(localStorage.getItem('nashr.catalogView')==='grid')catalogView='grid';}catch{}
function matchesMarketplace(p,filter){
 if(filter==='all')return true;
 if(filter==='unverified')return [p.ozonStatus,p.wbStatus].some(s=>!s||s.exists==null||s.state==='unverified');
 const [market,mode]=filter.split('-'),status=market==='ozon'?p.ozonStatus:p.wbStatus;
 if(mode==='exists')return status?.exists===true;
 return status?.exists===false&&!['pending','submitting','created'].includes(status?.state);
}
function changeView(view){catalogView=view;try{localStorage.setItem('nashr.catalogView',view);}catch{}if(data)render();}
function node(tag, text, className) { const el = document.createElement(tag); if(text != null) el.textContent = text; if(className) el.className = className; return el; }
function summary() {
  $('selectedCount').textContent = `${selected.size} / ${MAX} ta kitob tanlandi`;
  $('save').disabled = selected.size === 0;
  document.querySelector('.selection-bar').hidden=selected.size===0;
  const names = data.products.filter(p => selected.has(p.key)).map(p => p.title);
  $('selectionSummary').textContent = names.length ? (names.length > 5 ? names.slice(0,5).join(' · ') + ` va yana ${names.length-5} ta` : names.join(' · ')) : 'Kamida 1 ta kitob tanlang.';
}
function details(p) {
  const root = $('detailContent'); root.replaceChildren(node('h2', p.title));
  const dl = node('dl');
  for (const [label, value] of [['Do‘kon',p.shopName],['Uzum mahsulot ID',p.productId],['Kategoriya',p.category],['Uzum holati',p.status?.title ?? p.status?.value ?? '—'],['Ozon holati',p.ozonStatus?.label ?? 'Ozon’ga yuborilmagan'],['Wildberries holati',p.wbStatus ? (p.wbStatus.state==='draft'?'Wildberries’ga yuborilmagan':p.wbStatus.label) : 'Hali tekshirilmagan']]) {
    dl.append(node('dt',label),node('dd',value ?? '—'));
  }
  root.append(dl,node('h3','SKU va qoldiqlar'));
  for(const s of p.skuList) {
    const box = node('div',null,'sku');
    box.append(node('strong',s.skuTitle || 'SKU '+s.skuId),node('div',`Artikul: ${s.article ?? '—'} · Shtrix-kod: ${s.barcode ?? '—'}`),node('div',`FBS: ${s.quantityFbs ?? '—'} · Uzum ombori: ${s.quantityActive ?? '—'}`)); const cost=s.linkoCost;box.append(node('div',cost?.unitCost!=null?`Linko tannarxi: ${new Intl.NumberFormat('uz-UZ',{maximumFractionDigits:2}).format(Number(cost.unitCost))} ${cost.currency||'Linko valyutasi'}${cost.stale?' · eskirgan':''}`:'Linko tannarxi: aniqlanmagan — Linko omborida moslang'));if(cost?.linkoTitle)box.append(node('div',`Manba: ${cost.linkoTitle}`)); root.append(box);
  }
  $('details').dataset.bookKey=p.key;
  if(!$('details').open)$('details').showModal();
}
function render() {
  const focus=document.activeElement,focusKey=focus?.closest('[data-book-key]')?.dataset.bookKey,focusType=focus?.tagName;
  const term = $('search').value.trim().toLocaleLowerCase();
  let list = data.products.filter(p => matchesMarketplace(p,$('marketFilter').value) && (!$('shop').value || String(p.shopId)===$('shop').value) && (!$('selectedOnly').checked || selected.has(p.key)) && (!term || [p.title,...p.skuList.flatMap(s=>[s.article,s.barcode,s.skuTitle])].join(' ').toLocaleLowerCase().includes(term)));
  if($('catalogSort').value==='title')list.sort((a,b)=>a.title.localeCompare(b.title,'uz'));
  if($('catalogSort').value==='stock')list.sort((a,b)=>(b.quantityFbs??-1)-(a.quantityFbs??-1));
  catalogPage=Math.min(catalogPage,Math.max(0,Math.ceil(list.length/CATALOG_PAGE_SIZE)-1));
  visible = list.slice(catalogPage*CATALOG_PAGE_SIZE,(catalogPage+1)*CATALOG_PAGE_SIZE);
  $('catalogTable').hidden=catalogView!=='table';$('grid').hidden=catalogView!=='grid';
  $('viewTable').setAttribute('aria-pressed',String(catalogView==='table'));$('viewGrid').setAttribute('aria-pressed',String(catalogView==='grid'));
  $('catalogPagination').hidden=!list.length;$('catalogPrevious').disabled=catalogPage===0;$('catalogNext').disabled=(catalogPage+1)*CATALOG_PAGE_SIZE>=list.length;
  $('catalogPageCount').textContent=`${list.length?catalogPage*CATALOG_PAGE_SIZE+1:0}–${Math.min(list.length,(catalogPage+1)*CATALOG_PAGE_SIZE)} / ${list.length} ta kitob`;
  $('count').textContent = `${list.length} ta kitob`;
  $('empty').hidden = list.length > 0;
  $('empty').textContent = data.products.length ? 'Kitob topilmadi. Qidiruv yoki do‘kon filtrini o‘zgartiring.' : data.sourceTotalProducts > 0 ? 'Bu Ozon do‘koniga kitob biriktirilmagan. Administrator «Do‘konlar» sahifasida kitoblarni biriktirishi mumkin.' : 'Katalog hali yuklanmagan. Avval Uzum ulanishini sozlang va katalogni import qiling.';
  $('selectVisible').disabled = list.length === 0;
  window.nashrRenderCatalog($(catalogView==='table'?'catalogTable':'grid'),visible,selected,catalogView,(p,checked)=>{
    if(checked&&selected.size>=MAX){$('message').textContent=`Bir guruhda ko‘pi bilan ${MAX} ta kitob.`;return;}
    if(checked)selected.add(p.key);else selected.delete(p.key);
    $('message').textContent='Tanlov o‘zgardi. Saqlashni unutmang.';render();
  },details);
  summary();
  if(focusKey){const row=[...document.querySelectorAll('[data-book-key]')].find(c=>c.dataset.bookKey===focusKey);row?.querySelector(focusType==='INPUT'?'input':focusType==='A'?'a':'button')?.focus({preventScroll:true});}
}
async function loadCatalog() {
  const response=await fetch('/api/catalog');
  const next=await response.json();
  if(!response.ok || !Array.isArray(next?.products)) throw new Error(next?.error || 'Katalogni yuklab bo‘lmadi.');
  const keys=data ? [...selected] : (Array.isArray(next.selection?.keys) ? next.selection.keys : []);
  const valid=new Set(next.products.map(p=>p.key));
  selected=new Set(keys.filter(k=>valid.has(k)));
  data=next;
  data.shops=Array.isArray(next.shops) ? next.shops : [];
  const shopId=$('shop').value;
  const all=node('option','Barcha do‘konlar');
  all.value='';
  $('shop').replaceChildren(all);
  $('stats').replaceChildren();
  $('importWarning').hidden=true;
  for(const shop of data.shops){const option=node('option',`${shop.name} (${shop.count})`);option.value=shop.id;$('shop').append(option);}
  $('connections').replaceChildren();
  for(const [name,status] of [['Uzum',data.uzum],['Ozon',data.ozon]]){const item=node('span');item.textContent=`${name}: ${status?.ok === true ? 'importda tekshirildi' : status?.ok === false ? 'tekshiruvda xatolik' : 'hali tekshirilmagan'}`;$('connections').append(item);}
  for(const [label,value] of [['Uzum mahsulotlari',data.totalProducts ?? data.products.length],['Do‘konlar',data.shops.length],['Jami SKU',data.totalSkus ?? data.products.reduce((total,p)=>total+(p.skuList?.length ?? 0),0)],['Ozon mahsulotlari',data.ozon?.total ?? '—']]){const item=node('div',null,'stat');item.append(node('span',label),node('strong',value));$('stats').append(item);}
  const importedAt = data.importedAt ? new Date(data.importedAt) : null;
  $('date').textContent = importedAt && Number.isFinite(importedAt.getTime()) ? 'Import: '+new Intl.DateTimeFormat('uz-UZ',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Tashkent'}).format(importedAt) : 'Hali import qilinmagan';
  if(data.unavailableShops?.length){$('importWarning').hidden=false;$('importWarning').textContent='Qisman import: '+data.unavailableShops.map(s=>s.name).join(', ')+' do‘konlari katalogiga ruxsat berilmadi (HTTP 403).';}
  if(data.shops.some(shop=>String(shop.id)===shopId))$('shop').value=shopId;
}
let presenceVersion=0;
async function applyPresence(result) {
  const version=++presenceVersion;
  if(result.catalogImportedAt && result.catalogImportedAt!==data.importedAt){
    if(Date.parse(result.catalogImportedAt)<Date.parse(data.importedAt))return;
    try { await loadCatalog(); }
    catch {
      $('importWarning').hidden=false;
      $('importWarning').textContent='Katalog yangilanmadi. Oxirgi ma’lumotlar ko‘rsatilmoqda. Avtomatik qayta uriniladi.';
      return;
    }
    if(version!==presenceVersion)return;
    if(result.catalogImportedAt!==data.importedAt)result={products:[]};
  }
  const byKey=new Map(result.products.map(p=>[p.key,p]));
  for(const p of data.products){
    const found=byKey.get(p.key);
    p.ozonStatus=found?.ozonStatus||{state:'unverified',label:'Ozon: holat tasdiqlanmagan'};
    p.wbStatus=found?.wbStatus||{state:'unverified',label:'WB: holat tasdiqlanmagan'};
  }
  if($('details').open){
    const book=data.products.find(p=>p.key===$('details').dataset.bookKey);
    if(book)details(book);else $('details').close();
  }
  render();
}
async function init() {
  try {
    await loadCatalog();
    window.nashrPresence.subscribe(applyPresence);
    render();
  } catch(error) {data=null;$('message').textContent=error.message || 'Katalogni yuklab bo‘lmadi.';$('count').textContent='Katalog mavjud emas';$('connections').textContent='Ulanish holati noma’lum';$('save').disabled=true;}
}
$('selectVisible').addEventListener('click',()=>{if(!data)return;let skipped=0;for(const p of visible){if(selected.has(p.key))continue;if(selected.size>=MAX){skipped++;continue;}selected.add(p.key);}$('message').textContent=skipped?`${MAX} tadan ortig‘i tanlanmadi (${skipped} ta).`:'Tanlov o‘zgardi. Saqlashni unutmang.';render();});
$('clearSelection').addEventListener('click',()=>{if(!data)return;selected.clear();$('message').textContent='Tanlov tozalandi. Saqlashni unutmang.';render();});
for(const [id,event]of [['search','input'],['shop','change'],['selectedOnly','change'],['marketFilter','change'],['catalogSort','change']])$(id).addEventListener(event,()=>{catalogPage=0;if(data)render();});
$('viewTable').addEventListener('click',()=>changeView('table'));$('viewGrid').addEventListener('click',()=>changeView('grid'));
$('catalogPrevious').addEventListener('click',()=>{catalogPage=Math.max(0,catalogPage-1);if(data)render();});$('catalogNext').addEventListener('click',()=>{catalogPage++;if(data)render();});
$('save').addEventListener('click',async()=>{
  if(selected.size<1||selected.size>MAX){$('message').textContent=`1 dan ${MAX} tagacha kitob tanlang.`;return;}
  const button=$('save');button.disabled=true;
  try {const response=await fetch('/api/selection',{method:'POST',headers:{'Content-Type':'application/json','X-Local-Request':'catalog'},body:JSON.stringify({keys:[...selected]})});const result=await response.json();if(!response.ok)throw new Error(result.error);window.location.assign(window.nashrUrl?.('/books')||'/books');}
  catch(error){$('message').textContent=error.message || 'Saqlashda xatolik. Qayta urinib ko‘ring.';}
  finally{button.disabled=false;}
});
init();
