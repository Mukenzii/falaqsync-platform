import React, { useEffect, useMemo, useRef, useState, memo } from 'react'
import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'
import { LayoutDashboard, BookOpen, BookMarked, Package, Layers, RefreshCw, Link2, Settings2, ClipboardCheck, Store, Users, LogOut, ChevronRight, ShoppingBag, TrendingUp, Wallet, CircleX, Undo2 } from 'lucide-react'
import { SidebarProvider, Sidebar, SidebarContent, SidebarHeader, SidebarFooter, SidebarGroup, SidebarGroupLabel, SidebarGroupContent, SidebarMenu, SidebarMenuItem, SidebarMenuButton, SidebarTrigger } from '@/components/ui/sidebar'
import { TooltipProvider } from '@/components/ui/tooltip'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle, CardDescription, CardContent, CardFooter, CardAction } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { NativeSelect } from '@/components/ui/native-select'
import { Label } from '@/components/ui/label'
import { Field, FieldSet, FieldLegend, FieldGroup } from '@/components/ui/field'
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '@/components/ui/table'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Checkbox } from '@/components/ui/checkbox'
import { Badge } from '@/components/ui/badge'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { ChartContainer, ChartTooltip, ChartTooltipContent, ChartLegend, ChartLegendContent } from '@/components/ui/chart'
import { Area, AreaChart, CartesianGrid, XAxis, YAxis } from 'recharts'
import { FbsResults } from '@/components/fbs-results'
import './index.css'

// The React shell owns presentation. Existing controllers keep their API and
// submission contracts; their empty result containers are imperative islands.
window.nashrReactShell = true
const routes = [
 ['Ish maydoni', [['/sales/uzum','Dashboard',LayoutDashboard],['/','Kitoblar katalogi',BookOpen],['/books','Ozon kitoblari',BookMarked],['/wildberries','Wildberries',Package]]],
 ['Boshqaruv', [['/fbs','FBS qoldiqlari',Layers],['/linko','Linko ombori',Layers],['/sync','Sinxronlash',RefreshCw],['/matching','Ozon mosligi',Link2],['/settings','Yuborish sozlamalari',Settings2],['/preview','Ko‘rib chiqish',ClipboardCheck]]],
 ['Administrator', [['/stores','Do‘konlar',Store],['/users','Xodimlar',Users]]],
]
async function request(path, options) {
 const r = await fetch(path, options)
 if (r.status === 401) { location.replace('/login'); throw Error('Tizimga qayta kiring.') }
 const data = await r.json()
 if (!r.ok) throw Error(data.error || 'Server bilan bog‘lanib bo‘lmadi.')
 return data
}
function Shell({children}) {
 const [user,setUser] = useState(null), [stores,setStores] = useState([]), [error,setError] = useState(''), [busy,setBusy] = useState(false)
 useEffect(() => {
  request('/api/auth/state').then(s => { if (!s.user) location.replace('/login'); else setUser(s.user) }).catch(e=>setError(e.message))
  if (!['/wildberries','/sales/wb','/sales/uzum'].includes(location.pathname)) request('/api/stores').then(s=>setStores(s.stores||[])).catch(e=>setError(e.message))
 },[])
 const active = href => href === location.pathname || href === '/sales/uzum' && location.pathname.startsWith('/sales/')
 async function logout(){setBusy(true);try{await request('/api/auth/logout',{method:'POST',headers:{'Content-Type':'application/json','X-Local-Request':'catalog'},body:'{}'});location.replace('/login')}catch(e){setError(e.message);setBusy(false)}}
 return <TooltipProvider><SidebarProvider><a className="skip-link" href="#pageContent">Asosiy mazmunga o‘tish</a><Sidebar collapsible="offcanvas">
  <SidebarHeader className="sidebar-brand-header"><a href="/" className="brand-plaque" aria-label="Falaq Nashr — bosh sahifa"><img src="/brand/falaq-logo.png" alt="Falaq Nashr" width="194" height="60"/></a><p className="sidebar-caption">Marketplace boshqaruvi</p></SidebarHeader>
  <SidebarContent>{routes.filter((_,i)=>i<2||user?.role==='admin').map(([label,links])=><SidebarGroup key={label}><SidebarGroupLabel>{label}</SidebarGroupLabel><SidebarGroupContent><SidebarMenu>{links.map(([href,label,Icon])=><SidebarMenuItem key={href}><SidebarMenuButton asChild isActive={active(href)}><a href={href} aria-current={active(href)?'page':undefined}><Icon/><span>{label}</span></a></SidebarMenuButton></SidebarMenuItem>)}</SidebarMenu></SidebarGroupContent></SidebarGroup>)}</SidebarContent>
  <SidebarFooter className="p-4"><div className="sidebar-profile"><Avatar><AvatarFallback>{user?.name?.slice(0,1)||'N'}</AvatarFallback></Avatar><div><strong>{user?.name||'Falaq Nashr'}</strong><span>{user?.role==='admin'?'Administrator':'Ish maydoni'}</span></div></div><SidebarMenu><SidebarMenuItem><SidebarMenuButton onClick={logout} disabled={busy}><LogOut/><span>Chiqish</span></SidebarMenuButton></SidebarMenuItem></SidebarMenu></SidebarFooter>
 </Sidebar><div className="app-workspace" id="pageContent"><div className="mobile-menu"><SidebarTrigger aria-label="Menyuni ochish"/><span>Falaq Nashr</span></div>
 {error&&<Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
 {stores.length>0&&<div className="store-context"><Label htmlFor="activeOzonStore">Ozon do‘koni</Label><NativeSelect id="activeOzonStore" value={new URLSearchParams(location.search).get('store')||'default'} onChange={e=>{const url=new URL(location.href);url.searchParams.set('store',e.target.value);url.hash='';location.assign(url.href)}}>{stores.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}</NativeSelect></div>}
 {children}</div></SidebarProvider></TooltipProvider>
}

const attrs = {class:'className',for:'htmlFor',tabindex:'tabIndex',readonly:'readOnly',maxlength:'maxLength',minlength:'minLength',inputmode:'inputMode',autocomplete:'autoComplete',autocapitalize:'autoCapitalize',spellcheck:'spellCheck',colspan:'colSpan',rowspan:'rowSpan',formaction:'formAction'}
const bools = new Set(['hidden','disabled','required','readOnly','multiple','open','autoFocus'])
function properties(node) {
 const p = {}
 for(const a of node.attributes){let name=attrs[a.name]||a.name;if(name==='style'||name.startsWith('on')||name==='selected')continue;if(name==='checked'){p.defaultChecked=true;continue}if(name==='value'&&node.tagName==='INPUT')name='defaultValue';p[name]=bools.has(name)?true:a.value}
 if(node.tagName==='SELECT')p.defaultValue=node.querySelector('option[selected]')?.value||node.querySelector('option')?.value||''
 return p
}
function Segments({node}) {
 const options=[...node.children].filter(n=>n.tagName==='BUTTON'), ref=useRef(null)
 const initial=options.find(n=>n.getAttribute('aria-pressed')==='true')||options[0]
 const [value,setValue]=useState(initial?.id||initial?.dataset.period)
 useEffect(()=>{const o=new MutationObserver(()=>{const selected=ref.current?.querySelector('[aria-pressed="true"]');if(selected)setValue(selected.id||selected.dataset.period)});o.observe(ref.current,{subtree:true,attributes:true,attributeFilter:['aria-pressed']});return()=>o.disconnect()},[])
 return <ToggleGroup {...properties(node)} ref={ref} type="single" variant="outline" value={value} onValueChange={v=>v&&setValue(v)}>{options.map((n,i)=>{const p=properties(n);delete p['aria-pressed'];return <ToggleGroupItem {...p} key={i} value={n.id||n.dataset.period}>{n.textContent}</ToggleGroupItem>})}</ToggleGroup>
}
function MarketTabs(){return <Tabs value={location.pathname}><TabsList aria-label="Sotuv marketplace">{[['uzum','Uzum'],['ozon','Ozon'],['wb','Wildberries']].map(([key,title])=><TabsTrigger key={key} value={'/sales/'+key} asChild><a href={'/sales/'+key} aria-current={location.pathname==='/sales/'+key?'page':undefined}>{title}</a></TabsTrigger>)}</TabsList></Tabs>}
function convert(node,key=0){
 if(node.nodeType===Node.TEXT_NODE)return node.textContent
 if(node.nodeType!==Node.ELEMENT_NODE)return null
 const tag=node.tagName.toLowerCase(), p={...properties(node),key}, cls=node.classList
 if(tag==='header'||tag==='script'||cls.contains('wb-skip'))return null
 const children=[...node.childNodes].map((n,i)=>convert(n,i))
 if(tag==='nav'&&cls.contains('market-tabs'))return <MarketTabs key={key}/>
 if(cls.contains('segmented'))return <Segments node={node} key={key}/>
 if(tag==='button')return <Button {...p} variant={cls.contains('secondary')||cls.contains('close')?'outline':cls.contains('danger')?'destructive':'default'}>{children}</Button>
 if(tag==='input')return node.type==='checkbox'?<input {...p} className="native-checkbox"/>:<Input {...p}/>
 if(tag==='textarea')return <Textarea {...p} defaultValue={node.textContent}/>
 if(tag==='select')return <NativeSelect {...p}>{children}</NativeSelect>
 if(tag==='label')return <Label {...p}>{children}</Label>
 if(tag==='fieldset')return <FieldSet {...p}>{children}</FieldSet>
 if(tag==='legend')return <FieldLegend {...p}>{children}</FieldLegend>
 if(cls.contains('field'))return <Field {...p}>{children}</Field>
 if(cls.contains('form-grid'))return <FieldGroup {...p}>{children}</FieldGroup>
 if(tag==='table')return <Table {...p}>{children}</Table>
 if(tag==='thead')return <TableHeader {...p}>{children}</TableHeader>
 if(tag==='tbody')return <TableBody {...p}>{children}</TableBody>
 if(tag==='tr')return <TableRow {...p}>{children}</TableRow>
 if(tag==='th')return <TableHead {...p}>{children}</TableHead>
 if(tag==='td')return <TableCell {...p}>{children}</TableCell>
 if(['editor-panel','sales-panel','auth-card','empty-panel','catalog-workspace','review-panel'].some(c=>cls.contains(c))&&tag!=='form'){
  const first=node.firstElementChild,heading=first&&/^H[1-3]$/.test(first.tagName)?first:null
  return <Card {...p}>{heading&&<CardHeader><CardTitle>{convert(heading)}</CardTitle></CardHeader>}<CardContent>{[...node.childNodes].filter(n=>n!==heading).map((n,i)=>convert(n,i))}</CardContent></Card>
 }
 // Preserve forms, dialogs and dynamically filled containers as native roots.
 return React.createElement(tag,p,...children)
}
const Page=memo(function Page({template}){const content=useMemo(()=>[...template.content.childNodes].map((n,i)=>convert(n,i)),[template]);return <>{content}</>})

// Reusable React output roots for data-driven charts, cards and tables.
const roots=new WeakMap()
function paint(target,element){let entry=roots.get(target);if(!entry||entry.mount.parentNode!==target){if(entry)entry.root.unmount();const mount=document.createElement('div');mount.className='react-output';target.replaceChildren(mount);entry={mount,root:createRoot(mount)};roots.set(target,entry)}flushSync(()=>entry.root.render(element))}
const format=v=>v==null?'—':new Intl.NumberFormat('uz-UZ',{maximumFractionDigits:2}).format(v)
window.nashrRenderFbs=(root,mirror)=>paint(root,<FbsResults mirror={mirror}/>)
window.nashrRenderTable=(root,headers,rows)=>paint(root,<Table><TableHeader><TableRow>{headers.map((h,i)=><TableHead key={i}>{h}</TableHead>)}</TableRow></TableHeader><TableBody>{rows.map((r,i)=><TableRow key={i}>{r.map((cell,j)=><TableCell key={j}>{cell}</TableCell>)}</TableRow>)}</TableBody></Table>)
window.nashrRenderMetrics=(root,metrics)=>{const icons=[ShoppingBag,TrendingUp,Wallet,CircleX,Undo2,Layers];paint(root,<div className="metric-grid">{metrics.map(([label,value],i)=>{const Icon=icons[i];return <Card key={label}><CardHeader><CardDescription>{label}</CardDescription><CardAction><Icon className="metric-icon"/></CardAction><CardTitle><span className="metric-value">{typeof value==='string'?value:format(value)}</span></CardTitle></CardHeader><CardFooter><span>{i===5?'Oxirgi tekshirilgan qoldiq':i===2?'Komissiya va qaytarishlardan oldin':'Tanlangan davr bo‘yicha'}</span></CardFooter></Card>})}</div>)}
window.nashrRenderChart=(root,rows,allSeries,title)=>{
 const series=allSeries.filter(s=>s.values.every(v=>v!==null))
 if(!rows.length||!series.length)return paint(root,<p className="sales-empty">Bu davr uchun ma’lumot olinmadi.</p>)
 const config=Object.fromEntries(series.map((s,i)=>['s'+i,{label:s.label}]))
 const data=rows.map((r,i)=>({day:r.day,...Object.fromEntries(series.map((s,j)=>['s'+j,s.values[i]]))}))
 paint(root,<ChartContainer config={config} className="chart-canvas" aria-label={title}><AreaChart data={data} accessibilityLayer margin={{top:16,right:14,bottom:4,left:0}}><CartesianGrid vertical={false}/><XAxis dataKey="day" tickLine={false} axisLine={false} minTickGap={30} tickFormatter={s=>s.slice(8)+'.'+s.slice(5,7)}/><YAxis width={58} tickLine={false} axisLine={false} tickFormatter={v=>new Intl.NumberFormat('uz-UZ',{notation:'compact'}).format(v)}/><ChartTooltip content={<ChartTooltipContent/>}/><ChartLegend content={<ChartLegendContent/>}/>{series.map((s,i)=><Area key={s.label} type="linear" dataKey={'s'+i} name={s.label} stroke={`var(--chart-${i%5+1})`} fill={`var(--chart-${i%5+1})`} fillOpacity={i===0?.09:0} strokeWidth={2} isAnimationActive={false} connectNulls={false}/>)}</AreaChart></ChartContainer>)
}
function Status({status,market}){
 const label=status?.label||(market==='wb'?'WB':'Ozon')+': hali tekshirilmagan'
 const parts=label.match(/^(.*?)\s*·\s*(\d+\s*\/\s*\d+\s+SKU)$/u)
 return <Badge variant="outline" className={'status-badge '+(status?.exists===true?'status-success':status?.exists==null?'status-pending':'status-neutral')}><span>{parts?parts[1]:label}</span>{parts&&<span className="status-sku-count">· {parts[2]}</span>}</Badge>
}
function Cover({product}){const [failed,setFailed]=useState(false),url=product.image||product.previewImg;return !failed&&typeof url==='string'&&url.startsWith('https://')?<img className="catalog-thumb" src={url} alt="" loading="lazy" onError={()=>setFailed(true)}/>:<span className="catalog-thumb placeholder"><BookOpen/></span>}
window.nashrRenderCatalog=(root,products,selected,view,onSelect,onDetails)=>paint(root,view==='table'?<Table className="catalog-table"><TableHeader><TableRow>{['Tanlash','Kitob','Ozon','Wildberries','FBS','Amallar'].map(h=><TableHead key={h}>{h}</TableHead>)}</TableRow></TableHeader><TableBody>{products.map(p=><TableRow key={p.key} data-book-key={p.key} data-state={selected.has(p.key)?'selected':undefined}><TableCell><Checkbox checked={selected.has(p.key)} onCheckedChange={checked=>onSelect(p,checked===true)} aria-label={'Tanlash: '+p.title}/></TableCell><TableCell><div className="catalog-book"><Cover product={p}/><div><h2>{p.title}</h2><small>{p.shopName} · {p.skuList.length} SKU</small></div></div></TableCell><TableCell><Status status={p.ozonStatus} market="ozon"/></TableCell><TableCell><Status status={p.wbStatus} market="wb"/></TableCell><TableCell className="catalog-stock">{format(p.quantityFbs)}<small> dona</small></TableCell><TableCell><div className="catalog-row-actions"><Button variant="outline" onClick={()=>onDetails(p)} aria-label={p.title+' — batafsil'}>Batafsil</Button><Button variant="ghost" asChild><a href={'/sales/uzum?period=weekly&book='+encodeURIComponent(p.key)} aria-label={p.title+' — sotuv grafigi'}><TrendingUp data-icon="inline-start"/>Grafik</a></Button></div></TableCell></TableRow>)}</TableBody></Table>:<div className="catalog-grid">{products.map(p=><Card key={p.key} data-book-key={p.key} className={selected.has(p.key)?'catalog-card selected-card':'catalog-card'}><div className="cover"><Cover product={p}/><label className="choose"><Checkbox checked={selected.has(p.key)} onCheckedChange={c=>onSelect(p,c===true)} aria-label={'Tanlash: '+p.title}/><span>Tanlash</span></label></div><CardHeader><CardDescription>{p.shopName}</CardDescription><CardTitle>{p.title}</CardTitle></CardHeader><CardContent><div className="catalog-statuses"><Status status={p.ozonStatus} market="ozon"/><Status status={p.wbStatus} market="wb"/></div><p className="stock-label">FBS: {format(p.quantityFbs)} dona</p></CardContent><CardFooter><Button variant="ghost" onClick={()=>onDetails(p)}>Batafsil</Button><Button variant="ghost" asChild><a href={'/sales/uzum?period=weekly&book='+encodeURIComponent(p.key)}>Sotuv grafigi <ChevronRight data-icon="inline-end"/></a></Button></CardFooter></Card>)}</div>)

const template=document.getElementById('page-template')
if(template){const page=<Page template={template}/>;flushSync(()=>createRoot(document.getElementById('root')).render(location.pathname==='/login'?page:<Shell>{page}</Shell>));
 // Scripts run only after React has created every required form/control ID.
 const scripts=document.querySelector('meta[name="nashr-controllers"]')?.content.split(',').filter(Boolean)||[]
 ;(async()=>{for(const src of scripts){await new Promise((resolve,reject)=>{const script=document.createElement('script');script.src=src+'?ui=20261204-react';script.onload=resolve;script.onerror=reject;document.body.append(script)})}})().catch(()=>{const alert=document.createElement('p');alert.setAttribute('role','alert');alert.className='boot-error';alert.textContent='Sahifani yuklab bo‘lmadi. Qayta yuklang yoki administratorga murojaat qiling.';document.querySelector('main')?.prepend(alert)})
}
