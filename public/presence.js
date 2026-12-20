/* Read-only listing presence; keep editor values and selections untouched. */
(() => {
  let running=false, result=null, last=0;
  const listeners=new Set();
  const box=document.createElement('section');box.className='notice';box.setAttribute('aria-label','Marketplace tekshiruvi');
  const summary=document.createElement('p');summary.setAttribute('role','status');
  const details=document.createElement('p');
  const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent='Hozir tekshirish';
  box.append(summary,details,button);const main=document.querySelector('main'),heading=main.querySelector(':scope > .heading,:scope > .sales-overview-heading,:scope > h1');if(heading)heading.after(box);else main.prepend(box);
  function show(){
    if(!result){summary.textContent='Ozon va Wildberries tekshirilmoqda…';return;}
    const parts=result.checks.map(c=>`${c.name}: ${c.ok?'tekshirildi':'tekshiruv bajarilmadi'}${c.checkedAt?' · '+new Date(c.checkedAt).toLocaleString('en-GB',{timeZone:'Asia/Tashkent'})+' (Toshkent)':''}`);
    const count=field=>result.products.filter(p=>p[field]?.exists===true).length;
    summary.textContent=parts.join(' | ')+` · Katalogdan: Ozon’da ${count('ozonStatus')}, WB’da ${count('wbStatus')} ta mavjud.`;
    details.textContent='Sahifa ochilganda va har 60 soniyada yangilanadi. Bu kartochka mavjudligini bildiradi; sotuvdagi qoldiqni emas.'+(result.checks.some(c=>!c.ok)?' Tasdiqlanmagan holat “yuborilmagan” deb hisoblanmaydi.':'');
  }
  async function check(){
    if(running||document.hidden)return;
    running=true;button.disabled=true;summary.textContent='Ozon va Wildberries tekshirilmoqda…';
    try{
      const response=await fetch('/api/marketplaces/check',{method:'POST',headers:{'Content-Type':'application/json','X-Local-Request':'catalog'},body:'{}'});
      if(response.status===401){location.replace('/login');return;}
      if(!response.ok)throw Error('Tekshiruv bajarilmadi. Avtomatik qayta uriniladi.');
      result=await response.json();last=Date.now();show();for(const fn of listeners)fn(result);
    }catch(e){summary.textContent=e.message;for(const fn of listeners)fn({products:[],checks:[],failed:true});}
    finally{running=false;button.disabled=false;}
  }
  window.nashrPresence={subscribe(fn){listeners.add(fn);if(result)fn(result);else fn({products:[],checks:[],failed:true});},check};
  button.addEventListener('click',check);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden&&Date.now()-last>15000)check();});
  setInterval(check,60000);check();
})();
