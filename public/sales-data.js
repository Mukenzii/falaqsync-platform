/* Calendar grouping uses date-only UTC arithmetic; API dates are already Tashkent dates. */
(function(root){
'use strict';
function groupRows(rows,unit='day'){
  const groups=new Map();
  for(const row of rows){
    const date=new Date(row.day+'T00:00:00Z');
    if(unit==='week')date.setUTCDate(date.getUTCDate()-(date.getUTCDay()+6)%7);
    if(unit==='month')date.setUTCDate(1);
    const key=date.toISOString().slice(0,10);
    if(!groups.has(key))groups.set(key,{day:row.day,to:row.day,ordered:0,sold:0,cancelled:0,returned:0,revenue:{},revenueMissingUnits:0});
    const item=groups.get(key);item.to=row.day;
    for(const field of ['ordered','sold','cancelled','returned'])item[field]=item[field]===null||row[field]==null?null:item[field]+row[field];
    if(row.revenue===null)item.revenue=null;
    else if(item.revenue!==null)for(const [currency,value] of Object.entries(row.revenue||{}))item.revenue[currency]=(item.revenue[currency]||0)+Number(value);
    item.revenueMissingUnits+=row.revenueMissingUnits||0;
  }
  return [...groups.values()];
}
const api={groupRows};
if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.SalesData=api;
})(globalThis);
