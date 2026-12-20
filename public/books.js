const $ = id => document.getElementById(id);
const previewMode = location.pathname === '/preview';
let wbState=null;
let state, active, dirty = false, saving = false, previousAuto = {};
function el(tag, text, cls) { const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n; }
const amount = (n, currency='UZS') => n==null ? '—' : new Intl.NumberFormat('uz-UZ').format(n)+' '+currency;
function validImage(url) { try {const u=new URL(url);return u.protocol==='https:' && !u.username && !u.password;}catch{return false;} }
function when(value) { return value?new Intl.DateTimeFormat('uz-UZ',{dateStyle:'short',timeStyle:'short',timeZone:'Asia/Tashkent'}).format(new Date(value)):'Hali saqlanmagan'; }
function current(){return state.books.find(b=>b.key===active);}
async function api(path, body) {
 const response=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Local-Request':'catalog'},body:JSON.stringify(body)}:{});
 const result=await response.json();if(!response.ok)throw new Error(result.error||'So‘rov bajarilmadi.');return result;
}
async function loadWb(){try{wbState=await api('/api/wb');}catch{wbState=null;}}
function wbBook(key=active){return wbState?.products?.find(p=>p.key===key);}
function wbChoice(){if(!$('sendToWb'))return;const b=wbBook();$('sendToWb').checked=Boolean(b?.linkedFromOzon&&b.fields?.skuId===$('skuId')?.value);$('sendToWb').disabled=!wbState?.configured;$('saveWb').hidden=!$('sendToWb').checked;$('wbDestinationStatus').textContent=!wbState?.configured?'WB ulanishi mavjud emas. Wildberries sahifasida tekshiring.':b?.linkedFromOzon?'WB ham tanlangan. '+b.status.label:'';}
function renderList(){
 $('bookList').replaceChildren();
 for(const book of state.books){const button=el('button',book.fields.title||book.source.title,'book-choice');button.type='button';if(book.key===active)button.setAttribute('aria-current','true');if(book.source.skuList.length>1)button.append(el('small',`${book.source.skuList.length} ta SKU · har biri alohida yuboriladi`));button.append(el('small',book.savedAt?'Saqlangan: '+when(book.savedAt):'Hali saqlanmagan'));button.addEventListener('click',()=>{
  if(saving)return;if(dirty&&!confirm('Saqlanmagan o‘zgarishlardan voz kechasizmi?'))return;openBook(book.key);
 });$('bookList').append(button);}
}
function renderIssues(book,target,links=false){
 target.replaceChildren();
 for(const issue of book.issues){const item=el('li');
  if(links&&$(issue.field)){const link=el('a',issue.message);link.href='#'+issue.field;link.addEventListener('click',()=>$(issue.field).focus());item.append(link);}else item.textContent=issue.message;
  target.append(item);
 }
}
function sourceHints(){
 return;
 for(const [name,value] of Object.entries(previousAuto)){
  const input=$(name);if(!input||['skuId','startingPrice'].includes(name))continue;
  let hint=document.getElementById('source-'+name);
  if(!hint){hint=el('small');hint.id='source-'+name;input.after(hint);input.setAttribute('aria-describedby',hint.id);}
  const dictionary=['category','brand','direction','language','binding','age','ikpu'].includes(name);
  hint.textContent=input.value&&input.value===value?(name==='offerId'?'SKU raqami va kitob nomidan avtomatik yaratildi.':'Uzumdan avtomatik olindi.'):
   input.value?'Saqlangan yoki qo‘lda kiritilgan qiymat.':dictionary?'Ozon qiymatiga moslash kerak.':'Uzum Seller API bu ma’lumotni qaytarmadi. Qo‘lda to‘ldiring.';
 }
}
function changeSku(){
 const book=current(),sid=$('skuId').value,next=book.skuDefaults[sid]||{};
 if(book.source.skuList.length>1){
  const draft=book.skuDrafts?.[sid]||next;
  for(const [name,value] of Object.entries(draft))if($(name))$(name).value=value;
  $('skuId').value=sid;previousAuto=next;dirty=true;sourceSku();sourceHints();isbnHint();wbChoice();renderBookPresence();
  $('saveStatus').textContent='Har bir SKU alohida saqlanadi va yuboriladi. Shu SKU maydonlarini tekshirib, saqlang.';
  return;
 }
 for(const name of ['offerId','width','height','depth','weight','ikpu']){
  if(name==='offerId'&&book.mapping?.mode==='update')continue;
  if(!$(name).value||$(name).value===previousAuto[name])$(name).value=next[name]||'';
 }
 previousAuto=next;dirty=true;sourceSku();sourceHints();
}
function sourceSku(){
 const book=current(),sku=book.source.skuList.find(s=>String(s.skuId)===$('skuId').value);
 $('skuSource').textContent=sku?`Uzum narxi: ${amount(sku.price)}. FBS qoldig‘i: ${sku.quantityFbs??'—'}. Shtrix-kod: ${sku.barcode??'—'}.`:'SKU tanlanmagan.';
}
function openBook(key){
 active=key;renderBookPresence();dirty=false;const book=current();if(!book)return;
 history.replaceState(null,'','#'+encodeURIComponent(key));renderList();
 $('bookTitle').textContent=book.fields.title||book.source.title;
 $('sourceLabel').textContent=`${book.source.shopName}. Uzum mahsulot ID: ${book.source.productId}.`;
 $('skuId').replaceChildren(el('option','SKU tanlang'));$('skuId').firstChild.value='';
 for(const sku of book.source.skuList){const opt=el('option',`${sku.skuTitle||sku.article||'SKU '+sku.skuId} — ${sku.barcode??'shtrix-kod yo‘q'} · FBS: ${sku.quantityFbs??'—'}`);opt.value=String(sku.skuId);$('skuId').append(opt);}
 for(const [name,value] of Object.entries(book.fields))if($(name)){$(name).value=value;$(name).removeAttribute('aria-invalid');}
 for(const issue of book.issues)if($(issue.field))$(issue.field).setAttribute('aria-invalid','true');
 $('saveStatus').textContent=book.savedAt?'Saqlangan: '+when(book.savedAt):'Qoralama hali saqlanmagan.';
 renderBookPresence();wbChoice();previousAuto=book.autoFields||{};renderIssues(book,$('issues'),true);sourceSku();sourceHints();isbnHint();
}
function isbnHint(){if(!$('isbn')||!$('isbnHint'))return;const raw=$('isbn').value,v=raw.replace(/[-\s]/g,'').toUpperCase(),h=$('isbnHint');let msg='',ok=false;
 if(!v)msg='ISBN: 13 raqam (978… yoki 979…) yoki eski 10 raqamli.';
 else if(/[^0-9X]/.test(v)||v.slice(0,-1).includes('X'))msg='Faqat raqamlar va chiziqcha.';
 else if(v.length===13){if(!/^97[89]/.test(v))msg='13 raqamli ISBN 978 yoki 979 bilan boshlanadi.';else if([...v].reduce((s,c,i)=>s+ +c*(i%2?3:1),0)%10)msg='13 ta raqam, lekin oxirgi (nazorat) raqami noto‘g‘ri. Muqovadagi ISBN bilan solishtiring.';else ok=true;}
 else if(v.length===10){if([...v].reduce((s,c,i)=>s+(10-i)*(c==='X'?10:+c),0)%11)msg='10 ta raqam, lekin oxirgi (nazorat) raqami noto‘g‘ri.';else ok=true;}
 else msg=`${v.length} ta raqam kiritildi. 13 ta bo‘lishi kerak (yoki eski ISBN uchun 10 ta).`;
 h.textContent=ok?`✓ ${v.length} raqamli ISBN to‘g‘ri.`:msg;h.classList.toggle('bad',!ok&&!!v);h.classList.toggle('good',ok);}
$('isbn')?.addEventListener('input',isbnHint);
async function saveDraft(goPreview=false){
 if(saving||!current())return;const book=current();const fields=Object.fromEntries(new FormData($('bookForm')).entries());
 const wbEnabled=Boolean($('sendToWb')?.checked), wbPrevious=wbBook();
 saving=true;$('saveStatus').textContent='Saqlanmoqda…';$('bookForm').setAttribute('aria-busy','true');
 const controls=[...$('bookForm').querySelectorAll('input,textarea,select,button')];controls.forEach(c=>c.disabled=true);
 try{
  state=await api('/api/book-draft',{key:active,revision:book.revision,fields});dirty=false;
  if(wbEnabled||wbPrevious?.linkedFromOzon&&wbPrevious.fields?.skuId===fields.skuId){
   try{await api('/api/wb/from-ozon',{key:active,enabled:wbEnabled,revision:wbPrevious?.revision??0,sourceRevision:current().revision});await loadWb();}
   catch(error){await loadWb();openBook(active);$('saveStatus').textContent='Ozon qoralamasi saqlandi, lekin WB tanlovi saqlanmadi: '+error.message;return;}
  }
  openBook(active);$('saveStatus').textContent=wbEnabled?'Ozon qoralamasi saqlandi. Kitob WB uchun ham tayyorlandi.':'Qoralama saqlandi.';
  if(goPreview==='wb'){saving=false;location.assign('/wildberries#'+encodeURIComponent(active));return;}
  if(goPreview){saving=false;location.assign(window.nashrUrl('/preview'));}
 }catch(error){$('saveStatus').textContent=error.message;}
 finally{saving=false;controls.forEach(c=>c.disabled=false);$('bookForm').removeAttribute('aria-busy');if($('sendToWb'))$('sendToWb').disabled=!wbState?.configured;}
}
function addData(dl,label,value){dl.append(el('dt',label),el('dd',value||'Kiritilmagan'));}
function renderPreview(){
 const rule=state.pricing;
 $('pricingNote').textContent=`Valyuta: ${rule.currency}. `;
 $('previews').replaceChildren();
 for(const book of state.books){
  const f=book.fields,card=el('article',null,'preview-book'),top=el('div',null,'preview-top'),cover=el('div',null,'preview-cover');
  const urls=f.images.split('\n').map(u=>u.trim()).filter(validImage);
  if(urls.length){const img=el('img');img.src=urls[0];img.alt=f.title||book.source.title;img.addEventListener('error',()=>img.replaceWith(el('span','Rasm yuklanmadi')));cover.append(img);}else cover.append(el('span','Rasm kiritilmagan'));
  const intro=el('div');intro.append(el('h2',f.title||'Nom kiritilmagan'),el('p',f.author||'Muallif kiritilmagan'));
  intro.append(el('p',book.estimatedPrice?amount(book.estimatedPrice,rule.currency||''):'Ozon narxi hisoblanmagan','preview-price'));
  intro.append(el('p',book.selectedSku?`Uzum: ${amount(book.selectedSku.price)}. FBS: ${book.selectedSku.quantityFbs??'—'}.`:'Sinov SKU tanlanmagan.'));
  intro.append(el('p','Qoralama: '+when(book.savedAt)));
  const edit=el('a','Tahrirlash','secondary preview-link');edit.href='/books#'+encodeURIComponent(book.key);intro.append(edit);if(wbBook(book.key)?.linkedFromOzon){intro.append(el('p','Yuborish manzillari: Ozon + Wildberries'));const wbLink=el('a','WB maydonlari va yuborish','secondary preview-link');wbLink.href='/wildberries#'+encodeURIComponent(book.key);intro.append(wbLink);}top.append(cover,intro);card.append(top);
  if(urls.length>1){const gallery=el('div',null,'preview-gallery');for(const [i,url] of urls.slice(1,15).entries()){const img=el('img');img.src=url;img.alt=`Qo‘shimcha rasm ${i+1}`;img.loading='lazy';gallery.append(img);}card.append(gallery);}
  card.append(el('h3','Tavsif'),el('p',f.description||'Tavsif kiritilmagan.','preview-desc'));
  const dl=el('dl',null,'preview-data');
  for(const [label,value] of [['ISBN',f.isbn],['Nashriyot',f.publisher],['Til',f.language],['Nashr yili',f.year],['Sahifalar',f.pages],['Muqova',f.binding],['Yosh cheklovi',f.age],['Brend',f.brand],['IKPU',f.ikpu],['Yo‘nalish',f.direction],['Kategoriya',(state.categories||[state.category]).find(c=>c.value===f.category)?.label||''],['Ozon artikuli',f.offerId],['Uzum SKU',f.skuId],['Qadoq (mm)',[f.width||'—',f.height||'—',f.depth||'—'].join(' × ')],['Vazni (g)',f.weight]])addData(dl,label,value);
  card.append(dl);const checks=el('section',null,'review-checks');checks.append(el('h3','Yuborishdan oldin'));const list=el('ul');renderIssues(book,list);checks.append(list);card.append(checks);$('previews').append(card);
 }
}
function readyBar(){const total=state.books.length,ready=state.readyCount??state.books.filter(b=>!b.issues.length).length;$('readySummary').textContent=`${ready} / ${total} ta kitob yuborishga tayyor.`;$('keepReady').hidden=!(ready&&ready<total);$('keepReady').onclick=async()=>{if(!confirm(`${total-ready} ta tayyor bo‘lmagan kitob tanlovdan chiqariladi. Qoralamalari saqlanib qoladi. Davom etasizmi?`))return;$('keepReady').disabled=true;try{await api('/api/selection/ready-only',{});location.reload();}catch(e){$('pageMessage').textContent=e.message;$('keepReady').disabled=false;}};}
function bulkTools(){$('bulkPanel').hidden=false;const say=t=>$('bulkMessage').textContent=t;const after=r=>{state=r.state;renderList();openBook(state.books.some(b=>b.key===active)?active:state.books[0].key);};
 $('importCsv').addEventListener('click',async()=>{if(dirty){say('Avval ochiq qoralamani saqlang.');return;}const file=$('csvFile').files[0];if(!file){say('CSV faylni tanlang.');return;}if(file.size>3000000){say('Fayl juda katta (3 MB dan oshmasin).');return;}const b=$('importCsv');b.disabled=true;say('Import qilinmoqda…');try{const r=await api('/api/books/import',{csv:await file.text()});after(r);say(`${r.rows} ta qator o‘qildi, ${r.updated} ta kitob yangilandi.`);}catch(e){say(e.message);}finally{b.disabled=false;}});
 $('formulaPrices').addEventListener('click',async()=>{if(dirty){say('Avval ochiq qoralamani saqlang.');return;}const b=$('formulaPrices');b.disabled=true;try{const r=await api('/api/books/formula-prices',{overwrite:$('overwritePrices').checked});after(r);say(`${r.filled} ta kitob narxi to‘ldirildi.${r.skipped.length?' O‘tkazib yuborildi: '+r.skipped.join('; '):''}`);}catch(e){say(e.message);}finally{b.disabled=false;}});}
async function init(){
 try{
  state=await api('/api/books');await loadWb();
  if(state.missingSelected)$('pageMessage').textContent='Tanlangan kitoblardan ayrimlari katalogda topilmadi. Katalogdagi tanlovni yangilang.';
  if(state.books.length<1){$('emptyState').hidden=false;return;}
  if(previewMode){$('previewWorkspace').hidden=false;renderPreview();readyBar();return;}
  bulkTools();
  $('workspace').hidden=false;for(const category of (state.categories||[state.category])){const option=el('option',category.label);option.value=category.value;$('category').append(option);}
  let desired='';try{desired=decodeURIComponent(location.hash.slice(1));}catch{}
  openBook(state.books.some(b=>b.key===desired)?desired:state.books[0].key);
  $('bookForm').addEventListener('input',()=>{dirty=true;$('saveStatus').textContent='Saqlanmagan o‘zgarishlar bor.';});
  $('skuId').addEventListener('change',changeSku);
  $('bookForm').addEventListener('submit',event=>{event.preventDefault();saveDraft();});
  $('savePreview').addEventListener('click',()=>saveDraft(true));
  $('sendToWb').addEventListener('change',()=>{dirty=true;$('saveWb').hidden=!$('sendToWb').checked;$('saveStatus').textContent='Yuborish manzili o‘zgardi. Saqlang.';});
  $('saveWb').addEventListener('click',()=>saveDraft('wb'));
  window.addEventListener('beforeunload',event=>{if(dirty||saving){event.preventDefault();event.returnValue='';}});
 }catch(error){$('pageMessage').textContent=error.message;}
}
init();

let bookPresenceResult=null;
function renderBookPresence(){
  if(!$('sourceLabel'))return;
  let box=$('bookPresence');if(!box){box=el('p',null,'notice');box.id='bookPresence';$('sourceLabel').after(box);}
  const p=bookPresenceResult?.products.find(p=>p.key===active);
  box.textContent=p?`${p.ozonStatus.label} · ${p.wbStatus.label}`:'Ozon va WB: holat tekshirilmoqda…';
  const sid=$('skuId')?.value;
  if(p&&sid&&p.ozonStatus.skus){box.textContent+=` — SKU ${sid}: ${p.ozonStatus.skus[sid]?.label||'—'} · ${p.wbStatus.skus?.[sid]?.label||'—'}`;}

}
window.nashrPresence?.subscribe(result=>{bookPresenceResult=result;renderBookPresence();});
