function addPasswordToggle(id, label){
 const input=document.getElementById(id),wrap=document.createElement('div'),button=document.createElement('button');
 wrap.className='password-control';input.before(wrap);wrap.append(input);
 button.type='button';button.className='password-toggle';button.textContent='Ko‘rsatish';
 button.setAttribute('aria-controls',id);button.setAttribute('aria-label',label+' ko‘rsatish');
 button.addEventListener('click',()=>{
  const show=input.type==='password';input.type=show?'text':'password';
  button.textContent=show?'Yashirish':'Ko‘rsatish';
  button.setAttribute('aria-label',label+(show?' yashirish':' ko‘rsatish'));
 });
 wrap.append(button);
}
addPasswordToggle('password','Parolni');
const $=id=>document.getElementById(id);let busy=false;
async function init(){try{const r=await fetch('/api/auth/state');if(!r.ok)throw Error();const s=await r.json();if(s.user){location.replace('/');return;}if(s.setup)$('authStatus').textContent='Administrator hisobi yo‘q.';}catch{$('authStatus').textContent='Server bilan bog‘lanib bo‘lmadi. Qayta urinib ko‘ring.';}}
$('authForm').addEventListener('submit',async e=>{e.preventDefault();if(busy)return;busy=true;$('authSubmit').disabled=true;$('authStatus').textContent='Tekshirilmoqda…';try{const r=await fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json','X-Local-Request':'catalog'},body:JSON.stringify({username:$('username').value.trim(),password:$('password').value})});const s=await r.json();if(!r.ok)throw Error(s.error||'So‘rov bajarilmadi.');$('password').value='';location.replace('/');}catch(err){$('authStatus').textContent=err.message;}finally{busy=false;$('authSubmit').disabled=false;}});init();
