(() => {
  const storeId=new URL(location.href).searchParams.get('store')||'default';
  window.nashrStoreId=storeId;
  window.nashrUrl=path=>{const url=new URL(path,location.href);url.searchParams.set('store',storeId);return url.href;};
  const originalFetch=window.fetch.bind(window);
  window.fetch=(input,options={})=>{
    const url=new URL(typeof input==='string'?input:input.url,location.href);
    if(url.origin===location.origin&&url.pathname.startsWith('/api/')){
      const headers=new Headers(options.headers||(typeof input==='object'?input.headers:undefined));
      headers.set('X-Ozon-Store',storeId);
      return originalFetch(input,{...options,headers});
    }
    return originalFetch(input,options);
  };
  document.addEventListener('click',event=>{
    const link=event.target.closest('a[href]');
    if(!link)return;
    const url=new URL(link.href,location.href);
    if(url.origin===location.origin&&url.protocol.startsWith('http')&&url.pathname!=='/login'){
      if(!url.searchParams.has('store'))url.searchParams.set('store',storeId);
      link.href=url.href;
    }
  });
})();
