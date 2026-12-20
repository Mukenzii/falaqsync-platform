// Execute the real catalog client with synthetic API responses; no browser account or API keys.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
class Element {
  constructor() { this.textContent=''; this.value=''; this.checked=false; this.hidden=false; this.disabled=false; this.children=[]; this.events={}; this.classList={toggle(){}}; this.dataset={}; }
  showModal() { this.open=true; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children=items; }
  addEventListener(name,fn) { this.events[name]=fn; }
  setAttribute() {}
}
async function page(payload,ok=true) {
  const elements=new Map();
  const document={getElementById(id){ if(!elements.has(id))elements.set(id,new Element()); return elements.get(id); },createElement(){return new Element();},createDocumentFragment(){return new Element();},querySelector(){return new Element();},querySelectorAll(){return [];}};
  document.getElementById('marketFilter').value='all';
  const window={location:{assign(){}},nashrPresence:{subscribe(fn){document.getElementById('catalogTable').notify=fn;}},nashrRenderCatalog(root,products,selected,view,onSelect,details){root.details=details;root.products=products;root.selected=Array.from(selected);root.onSelect=onSelect;}};
  vm.runInNewContext(fs.readFileSync(__dirname+'/public/app.js','utf8'),{document,Intl,fetch:async()=>({ok,json:async()=>typeof payload==="function"?payload():payload}),window});
  await new Promise(resolve=>setImmediate(resolve));
  return id=>document.getElementById(id);
}
test('fresh VPS catalog without marketplace metadata renders the setup state',async()=>{
  const $=await page({products:[],shops:[],unavailableShops:[],totalProducts:0,totalSkus:0,importedAt:null,selection:{keys:[]}});
  assert.equal($('message').textContent,'');
  assert.equal($('count').textContent,'0 ta kitob');
  assert.match($('empty').textContent,/Avval Uzum ulanishini sozlang/);
  assert.equal($('empty').hidden,false);
  assert.equal($('date').textContent,'Hali import qilinmagan');
  assert.equal($('save').disabled,true);
  assert.equal($('selectVisible').disabled,true);
  assert.deepEqual($('connections').children.map(x=>x.textContent),['Uzum: hali tekshirilmagan','Ozon: hali tekshirilmagan']);
});
test('minimal empty catalog and malformed date do not crash',async()=>{
  const $=await page({products:[],importedAt:'not-a-date'});
  assert.equal($('message').textContent,'');
  assert.equal($('date').textContent,'Hali import qilinmagan');
});
test('imported catalog still displays statuses and supports selecting a book',async()=>{
  const $=await page({products:[{key:'test:1',title:'Test book',shopName:'Test shop',shopId:1,skuList:[]}],shops:[{id:1,name:'Test shop',count:1}],selection:{keys:[]},uzum:{ok:true},ozon:{ok:false},importedAt:'2026-11-27T00:00:00Z'});
  assert.equal($('message').textContent,'');
  assert.equal($('empty').hidden,true);
  assert.match($('connections').children[1].textContent,/tekshiruvda xatolik/);
  $('selectVisible').events.click();
  assert.equal($('selectedCount').textContent,'1 / 100 ta kitob tanlandi');
  assert.equal($('save').disabled,false);
  $('search').value='no match';$('search').events.input();
  assert.match($('empty').textContent,/Qidiruv yoki do‘kon filtrini/);
});
test('API failure is shown and saving stays blocked',async()=>{
  const $=await page({error:'Katalogni yuklab bo‘lmadi.'},false);
  assert.equal($('message').textContent,'Katalogni yuklab bo‘lmadi.');
  assert.doesNotThrow(()=>$('search').events.input());
  assert.equal($('save').disabled,true);
});
test('published books stay in catalog with an Ozon badge and are not automatically selected',async()=>{
  const $=await page({products:[{key:'test:1',title:'Imported book',shopName:'Test shop',shopId:1,skuList:[],ozonStatus:{state:'exists',label:'Ozon’da mavjud',exists:true}}],selection:{keys:[]}});
  assert.equal($('catalogTable').products[0].ozonStatus.label,'Ozon’da mavjud');
  assert.equal($('catalogTable').selected.length,0);
  assert.equal($('count').textContent,'1 ta kitob');
  assert.equal($('selectedCount').textContent,'0 / 100 ta kitob tanlandi');
});

test('React catalog selection callback respects selection and status filters',async()=>{
  const p={key:'one',title:'Book',shopId:1,skuList:[],wbStatus:{exists:null,state:'unverified'}};
  const $=await page({products:[p],selection:{keys:[]}});
  $('catalogTable').onSelect(p,true);
  assert.equal($('selectedCount').textContent,'1 / 100 ta kitob tanlandi');
  $('marketFilter').value='wb-new';$('marketFilter').events.change();
  assert.equal($('count').textContent,'0 ta kitob');
  $('marketFilter').value='unverified';$('marketFilter').events.change();
  assert.equal($('count').textContent,'1 ta kitob');
});

test('live import replaces variants and keeps unsaved selection and shop filter',async()=>{
  const book={key:'1:2',shopId:1,title:'Lama'};
  const fixture=(at,ids)=>({importedAt:at,shops:[{id:1,name:'Lama',count:1}],
    products:[{...book,skuList:ids.map(skuId=>({skuId}))}]});
  let payload=fixture('2026-12-04',[1,2,3,4]);
  const $=await page(()=>payload);
  const table=$('catalogTable');
  table.onSelect(book,true);
  table.details(table.products[0]);
  $('shop').value='1';
  payload=fixture('2026-12-14',[99]);
  await table.notify({catalogImportedAt:payload.importedAt,products:[{key:book.key,ozonStatus:{label:'new'}}]});
  assert.equal($('detailContent').children.length,4);
  assert.equal($('detailContent').children[3].children[0].textContent,'SKU 99');
  assert.equal(table.products[0].skuList.length,1);
  assert.equal(table.products[0].skuList[0].skuId,99);
  assert.equal(table.products[0].ozonStatus.label,'new');
  assert.equal(table.selected[0],book.key);
  assert.equal($('shop').value,'1');
  assert.equal($('stats').children.length,4);
  assert.equal($('shop').children.length,2);
});
