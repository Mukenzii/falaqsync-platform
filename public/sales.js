(()=>{
'use strict';
const $=id=>document.getElementById(id), market=location.pathname.split('/').pop(), names={uzum:'Uzum',ozon:'Ozon',wb:'Wildberries'};
let state=null,poll=null,requestId=0,controller=null,refreshTimer=null;
const count=n=>n==null?'—':new Intl.NumberFormat('uz-UZ',{maximumFractionDigits:2}).format(n);
const date=v=>v?new Date(v).toLocaleString('uz-UZ',{timeZone:'Asia/Tashkent'}):'Hali yangilanmagan';
const shortDay=v=>v.slice(8)+'.'+v.slice(5,7);
const rowLabel=r=>r.day===r.to||!r.to?r.day:`${r.day} — ${r.to}`;
const revenueText=(value,currency)=>value===null?'—':Object.keys(value||{}).length?Object.entries(value).map(([k,v])=>`${count(Number(v))} ${k}`).join(' / '):`0 ${currency}`;
function el(tag,text){const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;}
function empty(root,text){root.replaceChildren(el('p',text));root.firstChild.className='sales-empty';}
function table(root,headers,rows){window.nashrRenderTable(root,headers,rows);}
function svg(tag,attrs,text){const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v]of Object.entries(attrs||{}))n.setAttribute(k,String(v));if(text!=null)n.textContent=text;return n;}
function chart(root,rows,series,title){window.nashrRenderChart(root,rows,series,title);}
function charts(){
  if(!state?.view)return;
  const rows=SalesData.groupRows(state.view.daily,$('salesGrouping').value),metric=$('salesMeasure').value;
  const titles={sold:'Sotilgan, dona',ordered:'Buyurtma qilingan, dona',cancelled:'Bekor qilingan, dona',returned:'Qaytarilgan, dona'};
  const keys=metric==='activity'?['sold','ordered']:[metric];
  chart($('salesChart'),rows,keys.map(key=>({label:titles[key],values:rows.map(r=>r[key])})),'Tanlangan davr bo‘yicha mahsulotlar harakati');
  const currencies=[...new Set(rows.flatMap(r=>Object.keys(r.revenue||{})))];
  if(!currencies.length)currencies.push(state.currency);
  chart($('salesRevenueChart'),rows,currencies.map(currency=>({label:currency,values:rows.map(r=>r.revenue===null?null:Number(r.revenue[currency]||0))})),'Savdo tushumi — valyutalar alohida');
  table($('salesDaily'),['Davr','Buyurtma, dona','Sotilgan','Bekor qilingan','Qaytarilgan','Tushum'],rows.map(r=>[rowLabel(r),count(r.ordered),count(r.sold),count(r.cancelled),count(r.returned),revenueText(r.revenue,state.currency)+(r.revenueMissingUnits?' (to‘liq emas)':'')]));
}
let selectedBook=new URLSearchParams(location.search).get('book'),bookController=null,bookGeneration=0,bookView=null,bookPage=0;
function trendText(w){if(w.trend==='unavailable')return 'Ma’lumot yetarli emas';if(w.trend==='new')return 'Yangi sotuvlar';if(w.trend==='flat')return '0% · O‘zgarish yo‘q';return `${w.delta>0?'↑ +':'↓ '}${count(w.percent)}%`;}
function sparkline(week){const s=svg('svg',{viewBox:'0 0 112 32',role:'img','aria-label':'Shu haftaning kunlik sotuvlari'});const values=week.daily.map(r=>r.sold);if(values.some(v=>v===null)){s.append(svg('text',{x:4,y:22,fill:'currentColor'},'—'));return s;}const max=Math.max(1,...values);values.forEach((v,i)=>{const bar=svg('rect',{x:i*15+2,y:28-v/max*24,width:9,height:Math.max(1,v/max*24),rx:2,fill:'currentColor'});bar.append(svg('title',{},`${week.daily[i].day}: ${count(v)} dona`));s.append(bar);});return s;}
function bookList(){
 const root=$('salesBooks'),query=$('bookSalesSearch').value.trim().toLocaleLowerCase(),all=state?.bookAnalytics||[],rows=all.filter(b=>(b.title+' '+b.key).toLocaleLowerCase().includes(query));
 $('bookSalesCount').textContent=`${rows.length} ta kitob · Shu hafta bo‘yicha`;
 if(!rows.length)return empty(root,all.length?'Mos kitob topilmadi.':'Kitoblar hisoboti hali tayyor emas.');
 root.replaceChildren();const t=el('table'),head=el('thead'),hr=el('tr');for(const name of ['Kitob','Shu hafta','O‘tgan hafta¹','O‘zgarish','Kunlik sotuv','']){const th=el('th',name);th.scope='col';hr.append(th);}head.append(hr);t.append(head);const body=el('tbody');
 bookPage=Math.min(bookPage,Math.max(0,Math.ceil(rows.length/10)-1));
 for(const b of rows.slice(bookPage*10,bookPage*10+10)){const tr=el('tr');tr.dataset.selected=String(b.key===selectedBook);const title=el('td'),name=el('button',b.title);name.type='button';name.className='book-title-button';name.addEventListener('click',()=>chooseBook(b.key,true));title.append(name);tr.append(title,el('td',count(b.week.current)),el('td',count(b.week.previous)));const change=el('td'),badge=el('span',trendText(b.week));badge.className='sales-trend trend-'+b.week.trend;change.append(badge);const spark=el('td');spark.className='book-spark';spark.append(sparkline(b.week));const action=el('td'),button=el('button','Grafik ↗');button.type='button';button.className='secondary';button.setAttribute('aria-pressed',String(b.key===selectedBook));button.setAttribute('aria-label',b.title+' — sotuv grafigi');button.addEventListener('click',()=>chooseBook(b.key,true));action.append(button);tr.append(change,spark,action);body.append(tr);}t.append(body);root.append(t);if(rows.length>10){const pages=el('div');pages.className='book-pagination';const previous=el('button','← Oldingi'),next=el('button','Keyingi →');for(const b of [previous,next]){b.type='button';b.className='secondary';}previous.disabled=bookPage===0;next.disabled=(bookPage+1)*10>=rows.length;previous.addEventListener('click',()=>{bookPage--;bookList();});next.addEventListener('click',()=>{bookPage++;bookList();});pages.append(previous,el('span',`${bookPage*10+1}–${Math.min(rows.length,bookPage*10+10)} / ${rows.length}`),next);root.append(pages);}
}
function weeklyBars(root,w){root.replaceChildren();const max=Math.max(1,w.current||0,w.previous||0);for(const [label,value,cls] of [['Shu hafta',w.current,'current'],['O‘tgan hafta — shu kunlar',w.previous,'previous']]){const row=el('div');row.className='week-bar '+cls;const heading=el('div');heading.append(el('span',label),el('strong',count(value)+' dona'));const track=el('div');track.className='week-bar-track';const fill=el('div');fill.className='week-bar-fill';fill.style.width=(value==null?0:value/max*100)+'%';track.append(fill);row.append(heading,track);root.append(row);}}
function costText(c){if(!c)return '';if(!c.currencyConfirmed)return 'Linko tannarxi bilan hisoblash uchun Linko ombori sahifasida asosiy valyuta UZS ekanini tasdiqlang. Boshqa valyuta avtomatik aylantirilmaydi.';return `Linko bugungi tannarxi bo‘yicha taxmin: ${count(c.estimatedCost)} UZS · Qamrov: ${c.coveredUnits} dona · Tannarxsiz: ${c.missingUnits} dona${c.stale?' · Linko ma’lumoti eskirgan':''}. Tarixiy tannarx emas. Komissiya, logistika, soliq va qaytarishlar ayirilmagan.`;}
function renderBook(data){
 bookView=data;const b=data.book,w=b.week,v=b.view;
 $('bookDetailTitle').textContent=b.title;$('bookDetailTitle').tabIndex=-1;$('bookDetailStatus').textContent=`Hisobot: ${date(data.updatedAt)} · Toshkent`;
 $('bookWeekNote').textContent=`Shu hafta: ${w.from} — ${w.to}. Taqqoslash: ${w.previousFrom} — ${w.previousTo}. Bugungi kun hali tugamagan; foiz o‘zgarishi dastlabki.`;
 const cards=[['Shu hafta sotilgan',count(w.current)+' dona'],['O‘tgan hafta — shu kunlar',count(w.previous)+' dona'],['O‘zgarish',trendText(w)],['O‘tgan to‘liq hafta',count(w.previousFull)+' dona']];
 $('bookWeekMetrics').replaceChildren(...cards.map(([label,value])=>{const card=el('div');card.append(el('p',label),el('strong',value));return card;}));
 weeklyBars($('bookWeekChart'),w);renderBookCharts();
 $('bookPeriodSummary').textContent=`Tanlangan davr: ${v.from} — ${v.to} · Sotilgan: ${count(v.metrics.sold)} dona · Buyurtma qilingan: ${count(v.metrics.ordered)} dona · Qaytarilgan: ${count(v.metrics.returned)} dona. ${costText(v.costEstimate)}`;
}
function renderBookCharts(){if(!bookView)return;const v=bookView.book.view,rows=SalesData.groupRows(v.daily,$('salesGrouping').value);chart($('bookSalesChart'),rows,[{label:'Sotilgan, dona',values:rows.map(r=>r.sold)},{label:'Buyurtma qilingan, dona',values:rows.map(r=>r.ordered)}],'Kitobning tanlangan davrdagi sotuv grafigi');table($('bookDaily'),['Sana / davr','Sotilgan','Buyurtma qilingan','Qaytarilgan','Tushum'],rows.map(r=>[rowLabel(r),count(r.sold),count(r.ordered),count(r.returned),revenueText(r.revenue,state.currency)+(r.revenueMissingUnits?' (to‘liq emas)':'')]));}
async function chooseBook(key,focus=false){
 selectedBook=key;const version=++bookGeneration;bookController?.abort();bookController=new AbortController();bookView=null;$('bookDetail').hidden=false;const found=state?.bookAnalytics?.find(b=>b.key===key);$('bookDetailTitle').textContent=found?.title||'Kitob sotuvlari';$('bookDetailStatus').textContent='Kitob grafigi yuklanmoqda…';for(const id of ['bookWeekMetrics','bookWeekChart','bookSalesChart','bookDaily'])$(id).replaceChildren();$('bookWeekNote').textContent='';$('bookPeriodSummary').textContent='';bookList();
 const url=new URL(location.href);url.searchParams.set('book',key);history.replaceState(null,'',url);if(focus){$('bookDetail').scrollIntoView({block:'start'});$('bookDetailTitle').tabIndex=-1;$('bookDetailTitle').focus({preventScroll:true});}
 const selection=state.selection,input={market,book:key,period:'custom',dateFrom:selection.from,dateTo:selection.to};
 try{const r=await fetch('/api/sales/book?'+new URLSearchParams(input),{signal:bookController.signal});const result=await r.json();if(version!==bookGeneration)return;if(!r.ok)throw Error(result.error||'Kitob hisoboti olinmadi.');renderBook(result);}catch(e){if(e.name!=='AbortError'&&version===bookGeneration)$('bookDetailStatus').textContent=e.message;}
}

function stock(){if(!state)return;const query=$('stockSearch').value.toLocaleLowerCase();if(state.stock==null)return empty($('salesStock'),'Qoldiq ma’lumoti olinmadi.');const rows=state.stock.filter(r=>(r.title+' '+r.key).toLocaleLowerCase().includes(query)).sort((a,b)=>(b.quantity??-1)-(a.quantity??-1));if(!rows.length)return empty($('salesStock'),'Mos mahsulot topilmadi.');table($('salesStock'),['Kitob / artikul','FBS, dona'],rows.map(r=>[r.title,count(r.quantity)]));}
function render(){
  const v=state.view,range=state.selection;
  $('salesMetrics').setAttribute('aria-busy',String(state.running));
  $('salesPeriod').textContent=`${range.from} — ${range.to} · Toshkent vaqti`;
  for(const id of ['salesFrom','salesTo']){$(id).min=range.min;$(id).max=range.max;}
  if($('salesPreset').value!=='custom'){$('salesFrom').value=range.from;$('salesTo').value=range.to;}
  $('salesRangeHelp').textContent=`Mavjud davr: ${range.min} — ${range.max}. Haftalar dushanbadan boshlanadi.`;
  const p=state.progress||{},failed=state.error||state.errors?.length;
  let status=state.running?(p.stage==='stock'?'Qoldiqlar tekshirilmoqda…':p.total!=null?`Uzum hisoboti: ${count(p.received)} / ${count(p.total)} yozuv yuklandi${p.groups>1?` · ${p.group}/${p.groups} hisob`:''}.`:'Marketplace bilan bog‘lanmoqda…'):(failed?'Hisobotni yangilab bo‘lmadi. Xato tafsilotlari quyida.':`Yangilangan: ${date(state.updatedAt)} (Toshkent).`);
  if(state.running)status+=` ${count(state.elapsedSeconds||0)} soniya. Natijalar shu sahifada avtomatik yangilanadi.`;
  if(state.running&&state.elapsedSeconds>=60)status+=' Marketplace javobi kutilmoqda; ma’lumotlar hali to‘liq emas.';
  if(state.partial&&v)status+=` Hozir ${v.from} — ${v.to} natijalari ko‘rsatilmoqda. Qolgan kunlar hali olinmagan.`;
  else if(!v)status+=state.running?' Tanlangan davr ma’lumotlari yuklanmoqda.':' Tanlangan davr uchun ma’lumot yo‘q. Qayta yangilang.';
  $('salesStatus').textContent=status;
  $('salesErrors').replaceChildren(...[state.error,...state.errors].filter(Boolean).map(x=>el('li',x)));
  $('salesNote').textContent=state.note;clearTimeout(refreshTimer);
  const wait=Math.max(0,new Date(state.refreshAfter).getTime()-Date.now());
  $('salesRefresh').disabled=state.running||wait>0;$('salesRefresh').textContent=state.running?'Yuklanmoqda…':'Yangilash';
  if(!state.running&&wait>0){$('salesStatus').textContent+=` Qayta so‘rash: ${date(state.refreshAfter)}.`;refreshTimer=setTimeout(()=>{$('salesRefresh').disabled=false;},Math.min(wait+100,2147483647));}
  stock();bookList();if(selectedBook&&state.bookAnalytics?.some(b=>b.key===selectedBook))chooseBook(selectedBook);else {$('bookDetail').hidden=true;bookView=null;}
  if(!v){$('salesMetrics').replaceChildren();for(const id of ['salesChart','salesRevenueChart','salesDaily'])empty($(id),state.running?'Ma’lumotlar yuklanmoqda. Grafik tayyor bo‘lgach shu yerda ko‘rinadi.':'Hisobot olinmadi. Yuqoridagi xatoni tekshiring va Yangilash tugmasini bosing.');return;}
  const known=(state.stock||[]).filter(r=>r.quantity!=null),stockTotal=state.stock==null?null:known.reduce((n,r)=>n+r.quantity,0);
  const metrics=[['Buyurtmalar',v.metrics.orders],['Sotilgan, dona',v.metrics.sold],['Savdo tushumi',revenueText(v.revenue,state.currency)],['Bekor qilingan, dona',v.metrics.cancelled],['Qaytarishlar, dona',v.metrics.returned],['Hozirgi FBS, dona',stockTotal]];
  if(v.costEstimate){const c=v.costEstimate;metrics.push(['Linko tannarxi · taxmin',`${count(c.estimatedCost)} ${c.currency||'Linko valyutasi'}`],['Tannarx qamrovi',`${c.coveredUnits} / ${c.coveredUnits+c.missingUnits} dona`],['Xarajatlardan oldingi farq · mos sotuvlar',`${count(c.beforeFeesAndReturns)} UZS`]);}
  window.nashrRenderMetrics($('salesMetrics'),metrics);
  if(v.costEstimate)$('salesNote').textContent+=' '+costText(v.costEstimate);
  if(v.revenueMissingUnits)$('salesErrors').append(el('li',`${v.revenueMissingUnits} dona sotuv uchun summa hali kelmagan. Tushum to‘liq emas.`));
  if(state.stock?.some(r=>r.quantity==null))$('salesErrors').append(el('li','Ayrim mahsulotlar qoldig‘i hali tasdiqlanmagan; jami faqat ma’lum qoldiqni ko‘rsatadi.'));
  charts();
}
function params(){return {market,period:$('salesPreset').value,...($('salesPreset').value==='custom'?{dateFrom:$('salesFrom').value,dateTo:$('salesTo').value}:{})};}
function remember(input){const url=new URL(location.href);for(const key of ['period','dateFrom','dateTo'])url.searchParams.delete(key);for(const [key,value]of Object.entries(input))if(key!=='market')url.searchParams.set(key,value);history.replaceState(null,'',url);}
async function load(refresh=false){
  clearTimeout(poll);bookController?.abort();bookGeneration++;controller?.abort();controller=new AbortController();const id=++requestId,input=params();
  $('salesRefresh').disabled=true;$('salesStatus').textContent='Tanlangan davr yuklanmoqda…';$('salesMetrics').setAttribute('aria-busy','true');
  try{
    const response=await fetch(refresh?'/api/sales/refresh':'/api/sales?'+new URLSearchParams(input),{signal:controller.signal,...(refresh?{method:'POST',headers:{'Content-Type':'application/json','X-Local-Request':'catalog'},body:JSON.stringify(input)}:{})});
    const data=await response.json();if(id!==requestId)return;if(!response.ok)throw Error(data.error||'Hisobot olinmadi.');state=data;remember(input);render();
    if(state.running)poll=setTimeout(()=>load(),3000);
  }catch(e){if(id!==requestId||e.name==='AbortError')return;$('salesStatus').textContent=e.message+(state?.view?' Avvalgi natijalar ko‘rsatilmoqda.':' Yangilash tugmasi orqali qayta urinib ko‘ring.');$('salesMetrics').setAttribute('aria-busy','false');$('salesRefresh').disabled=false;$('salesRefresh').textContent='Qayta urinish';}
}
function syncPeriodButtons(){for(const button of document.querySelectorAll('[data-period]'))button.setAttribute('aria-pressed',String(button.dataset.period===$('salesPreset').value));}
for(const button of document.querySelectorAll('[data-period]'))button.addEventListener('click',()=>{$('salesPreset').value=button.dataset.period;presetChanged();if(button.dataset.period==='custom')$('salesFrom').focus();});
function presetChanged(){syncPeriodButtons();clearTimeout(poll);const custom=$('salesPreset').value==='custom';$('salesCustom').hidden=!custom;$('salesFrom').required=$('salesTo').required=custom;$('salesFrom').setCustomValidity('');if(!custom)load();}
$('salesTitle').textContent=names[market]+' sotuvlari';document.title=names[market]+' sotuvlari · Falaq Nashr';for(const link of document.querySelectorAll('.market-tabs a'))if(link.pathname===location.pathname)link.setAttribute('aria-current','page');
$('salesRefresh').addEventListener('click',()=>{if($('salesFilters').reportValidity())load(true);});$('salesPreset').addEventListener('change',presetChanged);
$('salesFilters').addEventListener('submit',e=>{e.preventDefault();$('salesFrom').setCustomValidity($('salesFrom').value>$('salesTo').value?'Boshlanish sanasi tugash sanasidan keyin bo‘lishi mumkin emas.':'');if($('salesFilters').reportValidity())load();});
for(const id of ['salesFrom','salesTo'])$(id).addEventListener('input',()=>{clearTimeout(poll);$('salesFrom').setCustomValidity('');});
for(const id of ['salesGrouping','salesMeasure'])$(id).addEventListener('change',()=>{charts();renderBookCharts();});
$('bookSalesSearch').addEventListener('input',()=>{bookPage=0;bookList();});
$('stockSearch').addEventListener('input',stock);
const initial=new URLSearchParams(location.search);if(['daily','weekly','monthly','custom'].includes(initial.get('period')))$('salesPreset').value=initial.get('period');
if($('salesPreset').value==='custom'&&/^\d{4}-\d{2}-\d{2}$/.test(initial.get('dateFrom')||'')&&/^\d{4}-\d{2}-\d{2}$/.test(initial.get('dateTo')||'')){$('salesFrom').value=initial.get('dateFrom');$('salesTo').value=initial.get('dateTo');}else if($('salesPreset').value==='custom')$('salesPreset').value='monthly';
syncPeriodButtons();$('salesCustom').hidden=$('salesPreset').value!=='custom';load();
})();
