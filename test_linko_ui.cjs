const {test}=require('node:test');const assert=require('node:assert/strict');const vm=require('node:vm');const fs=require('node:fs');
test('inventory renders without SKU mappings, keeps missing costs distinct and filters books',async()=>{
 class Element{constructor(){this.children=[];this.value='';this.textContent='';this.events={};this.style={};}append(...items){this.children.push(...items)}replaceChildren(...items){this.children=items}addEventListener(name,fn){this.events[name]=fn}setAttribute(){}}
 const ids=Object.fromEntries(['linkoSearch','linkoInventorySummary','linkoProducts','linkoStatus','linkoError','linkoEnabled','linkoCount','linkoMappings','linkoMessage','linkoRefresh','linkoSync','linkoForm','costForm','costCurrency','costSearch','costRows','costSummary'].map(id=>[id,new Element()]));
 const data={costs:{revision:1,rows:[],matched:0,total:0,currency:'UZS'},configured:true,enabled:true,products:[{id:1,title:'Book A',vendor_code:'AA',barcode:'9781',unitCost:'14858',availableCost:'104006',balance:10,reserved:3,available:7,defects:0,given:2},{id:2,title:'Book B',unitCost:null,availableCost:null,balance:0,reserved:0,available:0}],mappings:[],skus:[],unmappedCount:0};
 vm.runInNewContext(fs.readFileSync('public/linko.js','utf8'),{document:{getElementById:id=>ids[id],createElement:()=>new Element(),querySelectorAll:()=>[]},window:{addEventListener(){}},fetch:async()=>({ok:true,json:async()=>data}),Intl,Date});
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(ids.linkoMessage.textContent,'');assert.equal(ids.linkoProducts.children.length,2);
 assert.equal(ids.linkoProducts.children[0].children[4].textContent,'7');
 assert.equal(ids.linkoProducts.children[1].children[1].textContent,'Ko‘rsatilmagan');
 ids.linkoSearch.value='9781';ids.linkoSearch.events.input();assert.equal(ids.linkoProducts.children.length,1);
 ids.linkoSearch.value='not found';ids.linkoSearch.events.input();assert.equal(ids.linkoProducts.children[0].children[0].colSpan,8);
});
test('cost mappings save separately from stock and retain per-SKU values',async()=>{
 class Element{constructor(){this.children=[];this.value='';this.textContent='';this.events={};this.style={};}append(...items){this.children.push(...items)}replaceChildren(...items){this.children=items}addEventListener(name,fn){this.events[name]=fn}setAttribute(){}}
 const ids=new Map(),get=id=>{if(!ids.has(id))ids.set(id,new Element());return ids.get(id)};
 const data={configured:true,products:[{id:4,title:'Book A',eligible:true,unitCost:'0',available:9}],mappings:[],skus:[],rows:[],costs:{revision:7,matched:1,total:1,currency:'UZS',rows:[{key:'1:3',skuId:3,title:'Book A',shop:'Shop',variant:'Volume 1',barcode:'100',unitCost:'0',status:'matched',linkoTitle:'Book A',override:'auto'}]}};
 const calls=[];
 vm.runInNewContext(fs.readFileSync('public/linko.js','utf8'),{document:{getElementById:get,createElement:()=>new Element(),querySelectorAll:()=>[]},window:{addEventListener(){}},Option:function(text,value){this.textContent=text;this.value=value},fetch:async(path,options)=>{calls.push({path,body:options?.body?JSON.parse(options.body):null});return {ok:true,json:async()=>data}},Intl,Date});
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(get('linkoMessage').textContent,'');
 assert.equal(get('costRows').children[0].children[3].textContent,'0');
 const select=get('costRows').children[0].children[1].children[0];select.value='4';select.events.change();
 get('costForm').onsubmit({preventDefault(){}});await new Promise(resolve=>setImmediate(resolve));
 assert.equal(calls.at(-1).path,'/api/linko/costs');assert.deepEqual(calls.at(-1).body,{revision:7,mappings:[{key:'1:3',linkoId:4}],currency:'UZS'});
 assert.equal(data.mappings.length,0);assert.equal(get('linkoMessage').textContent,'Tannarx mosliklari saqlandi. Sotuv tahlili yangilandi.');
});
