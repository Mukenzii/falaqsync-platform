import { useEffect, useState } from 'react'
import { Card, CardHeader, CardDescription, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '@/components/ui/table'
import { Alert, AlertDescription } from '@/components/ui/alert'

const number=v=>v==null?'—':new Intl.NumberFormat('uz-UZ').format(v)
const date=v=>v&&!Number.isNaN(Date.parse(v))?new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Tashkent',day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(v)).replaceAll('/','.').replace(',',' ·'):'Hali tekshirilmagan'
const statusLabels={confirmed:'Tasdiqlangan',unconfirmed:'Tasdiq kutilmoqda',skipped:'O‘tkazib yuborilgan',ready:'Yuborishga tayyor'}
const normalized=v=>String(v||'').toLocaleLowerCase().replace(/[ʻ‘’`ʼ]/g,"'")
const PAGE_SIZE=15
export function FbsResults({mirror}){
 const [provider,setProvider]=useState('all'),[status,setStatus]=useState('all'),[query,setQuery]=useState(''),[page,setPage]=useState(0),[names,setNames]=useState({})
 useEffect(()=>{let alive=true;fetch('/api/stores').then(r=>r.ok?r.json():null).then(d=>{if(alive&&d?.stores)setNames(Object.fromEntries(d.stores.map(s=>['ozon:'+s.id,s.name])))}).catch(()=>{});return()=>{alive=false}},[])
 const rows=Array.isArray(mirror.rows)?mirror.rows:[], providers=[...new Set(rows.map(r=>r.provider))]
 const label=p=>p==='wb'?'Wildberries':names[p]?'Ozon · '+names[p]:p==='ozon:default'||p==='ozon'?'Ozon':'Ozon · '+(providers.indexOf(p)+1)+'-do‘kon'
 const current=providers.includes(provider)?provider:'all'
 const scoped=rows.filter(r=>current==='all'||r.provider===current), confirmed=scoped.filter(r=>r.status==='confirmed').length
 const filtered=scoped.filter(r=>(status==='all'||status==='attention'&&r.status!=='confirmed'||status==='zero'&&r.quantity===0||r.status===status)&&(!query||normalized(r.title+' '+r.sku+' '+r.reason).includes(normalized(query))))
 const pages=Math.max(1,Math.ceil(filtered.length/PAGE_SIZE)),currentPage=Math.min(page,pages-1),visible=filtered.slice(currentPage*PAGE_SIZE,(currentPage+1)*PAGE_SIZE)
 function filter(set,value){set(value);setPage(0)}
 return <div className="fbs-results">
  <div className="fbs-schedule"><Badge variant="outline" className={mirror.enabled?'status-success':'status-neutral'}>{mirror.enabled?'Avtomatik sinxronlash yoqilgan':'Avtomatik sinxronlash o‘chirilgan'}</Badge><span>Har {mirror.intervalHours||2} soatda · Toshkent vaqti</span></div>
  <div className="fbs-summary-grid">
   <Card><CardHeader><CardDescription>Oxirgi tekshiruv</CardDescription><CardTitle>{date(mirror.lastRun)}</CardTitle></CardHeader></Card>
   <Card><CardHeader><CardDescription>Keyingi tekshiruv</CardDescription><CardTitle>{mirror.enabled?date(mirror.nextRun):'Rejalashtirilmagan'}</CardTitle></CardHeader></Card>
   <Card><CardHeader><CardDescription>Tasdiqlangan SKU</CardDescription><CardTitle>{number(confirmed)} <span className="fbs-total">/ {number(scoped.length)}</span></CardTitle></CardHeader></Card>
   <Card><CardHeader><CardDescription>E’tibor talab qiladi</CardDescription><CardTitle>{number(scoped.length-confirmed)}</CardTitle></CardHeader></Card>
  </div>
  {(mirror.errors||[]).length>0&&<Alert variant="destructive"><AlertDescription><ul>{mirror.errors.map((e,i)=><li key={i}>{e}</li>)}</ul></AlertDescription></Alert>}
  <div className="fbs-table-heading"><div><h3>Kitoblar bo‘yicha sinxronlash</h3><p>Miqdor — Uzumdagi FBS qoldig‘i. Natija har bir marketplace uchun alohida.</p></div></div>
  <Tabs value={current} onValueChange={v=>filter(setProvider,v)}><TabsList aria-label="Qoldiq marketplace"><TabsTrigger value="all">Barchasi <span className="fbs-tab-count">{rows.length}</span></TabsTrigger>{providers.map(p=><TabsTrigger key={p} value={p}>{label(p)} <span className="fbs-tab-count">{rows.filter(r=>r.provider===p).length}</span></TabsTrigger>)}</TabsList></Tabs>
  <div className="fbs-table-filters"><div><Label htmlFor="mirrorSearch">Kitob yoki SKU qidirish</Label><Input id="mirrorSearch" type="search" placeholder="Kitob nomi, SKU yoki izoh…" value={query} onChange={e=>filter(setQuery,e.target.value)}/></div><div><Label htmlFor="mirrorStatus">Sinxronlash holati</Label><NativeSelect id="mirrorStatus" value={status} onChange={e=>filter(setStatus,e.target.value)}><option value="all">Barcha holatlar</option><option value="attention">E’tibor talab qiladi</option><option value="confirmed">Tasdiqlangan</option><option value="unconfirmed">Tasdiq kutilmoqda</option><option value="skipped">O‘tkazib yuborilgan</option><option value="zero">Nol qoldiq</option></NativeSelect></div></div>
  <div className="fbs-data-table"><Table><TableHeader><TableRow><TableHead>Kitob / SKU</TableHead><TableHead>Marketplace</TableHead><TableHead className="fbs-quantity">Uzum FBS</TableHead><TableHead>Holat</TableHead><TableHead>Izoh</TableHead></TableRow></TableHeader><TableBody>{visible.map((r,i)=><TableRow key={r.provider+':'+r.sku+':'+r.key+':'+i}><TableCell><div className="fbs-book-title">{r.title||'Nomsiz kitob'}</div><div className="fbs-sku">SKU {r.sku||'—'}</div></TableCell><TableCell>{label(r.provider)}</TableCell><TableCell className="fbs-quantity"><strong>{number(r.quantity)}</strong><span className="fbs-unit"> dona</span></TableCell><TableCell><Badge variant="outline" className={'fbs-state '+(r.status==='confirmed'?'status-success':r.status==='unconfirmed'||r.status==='ready'?'status-pending':'status-neutral')}>{statusLabels[r.status]||'Holat noma’lum'}</Badge></TableCell><TableCell className="fbs-reason">{r.reason||'—'}</TableCell></TableRow>)}{!visible.length&&<TableRow><TableCell colSpan={5}><div className="fbs-empty">{rows.length?'Bu filtrga mos kitob topilmadi.':'Sinxronlash natijalari hali yo‘q.'}</div></TableCell></TableRow>}</TableBody></Table></div>
  <div className="fbs-pagination"><span role="status">{filtered.length?currentPage*PAGE_SIZE+1:0}–{Math.min((currentPage+1)*PAGE_SIZE,filtered.length)} / {number(filtered.length)} ta SKU</span><div><Button variant="outline" disabled={currentPage===0} onClick={()=>setPage(currentPage-1)}>Oldingi</Button><span>{currentPage+1} / {pages}</span><Button variant="outline" disabled={currentPage+1>=pages} onClick={()=>setPage(currentPage+1)}>Keyingi</Button></div></div>
  <details className="fbs-explanation"><summary>Sinxronlash qanday ishlaydi?</summary><p>Uzumdagi haqiqiy FBS qoldig‘i mos Ozon va Wildberries kartochkalariga yoziladi. Nol qoldiq ham yuboriladi. Bu rejim Ozon va WB buyurtmalarini Uzumga qaytarmaydi. Har bir qator alohida SKU — bir xil kitob nomi turli SKUlarda takrorlanishi mumkin.</p></details>
 </div>
}
