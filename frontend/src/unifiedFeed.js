// Request-local read model only: never pass temporary performances to catalog actions.
const norm=v=>(v||'').normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();
const stamp=p=>p.starts_at?Date.parse(p.starts_at):NaN;
const dayClocks=new Map();
export const PAGE_SIZE=12;

function chronologicalStamp(performance){
 if(performance.starts_at)return stamp(performance);
 const midnight=Date.parse(performance.start_date);
 if(!Number.isFinite(midnight))return NaN;
 const zone=performance.time_zone||'America/New_York';
 if(!dayClocks.has(zone))dayClocks.set(zone,new Intl.DateTimeFormat('en-US',{timeZone:zone,timeZoneName:'longOffset'}));
 const offset=dayClocks.get(zone).formatToParts(midnight).find(part=>part.type==='timeZoneName').value;
 return Date.parse(performance.start_date+'T00:00:00'+(offset.slice(3)||'Z'));
}

export function retainVisible(items,previous,limit){
 const localKeys=new Set(previous.slice(0,limit).filter(item=>!item.temporary).map(item=>item.key));
 return Math.max(limit,items.findLastIndex(item=>localKeys.has(item.key))+1);
}

export function unifiedFeed(local,live,filters){
 const extras=new Map(),standalone=[];let confirmed=0,possible=0;
 for(const event of live||[]){
  const matches=local.filter(l=>norm(l.title)===norm(event.title)&&norm(l.venue)&&norm(l.venue)===norm(event.venue)&&l.performances.some(p=>event.performances.some(t=>Number.isFinite(stamp(p))&&stamp(p)===stamp(t))));
  if(matches.length===1){const key=matches[0].key;extras.set(key,[...(extras.get(key)||[]),event]);confirmed++;}
  else {standalone.push(event);if(event.catalog_overlap!=='unmatched'||matches.length>1)possible++;}
 }
 const items=[...local,...standalone];
 const dates=new Map(items.map(item=>[item.key,Math.min(...item.performances.filter(p=>p.eligible!==false)
  .map(chronologicalStamp).filter(Number.isFinite))]));
 items.sort((a,b)=>{
  if(filters.mode==='for_you'){const score=(b.recommendation?.score||0)-(a.recommendation?.score||0);if(score)return score;}
  else if(filters.sort==='distance'){const d=(a.distance??Infinity)-(b.distance??Infinity);if(d)return d;}
  else if(filters.sort==='title'){const d=a.title.localeCompare(b.title);if(d)return d;}
  return dates.get(a.key)-dates.get(b.key)||a.title.localeCompare(b.title)||a.key.localeCompare(b.key);
 });
 return {items,extras,confirmed,possible,temporary:standalone.length};
}
