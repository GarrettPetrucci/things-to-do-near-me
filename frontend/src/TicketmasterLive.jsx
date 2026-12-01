import React,{useEffect,useState,useSyncExternalStore} from 'react';
import EventMedia from './EventMedia.jsx';
import {discoveryScope} from './useDiscovery.js';
import {session} from './ticketmasterSession.js';

const dateText=p=>new Date(p.starts_at).toLocaleString('en-US',{timeZone:p.time_zone||'UTC',weekday:'short',month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit',timeZoneName:'short'});
export function liveLink(value){try{const u=new URL(value);const host=u.hostname.toLowerCase();if(!['https:','http:'].includes(u.protocol)||u.username||u.password||host==='app.ticketmaster.com'||!['ticketmaster.com','ticketweb.com','universe.com','frontgatetickets.com','livenation.com'].some(h=>host===h||host.endsWith('.'+h)))return null;u.search='';u.hash='';return u.href;}catch{return null;}}

export function LiveCard({event}){
 const first=event.performances[0];
 return <article className="card ticketmaster-card" data-live-key={event.key}>
  <div className="card-media"><EventMedia event={{...event,image:null}}/></div>
  <div className="card-body"><div className="card-meta"><span className="category-tag">{event.category||'Experience'}</span></div>
   <h2>{event.title}</h2><p className="date">{dateText(first)}</p><p className="venue">{event.venue}{event.city?' · '+event.city:''}</p>
   <p className="distance">{event.distance.toFixed(1)} miles away</p><p className="note">Live preview. Save, Hide and Plans are unavailable.</p>
   <details className="ticketmaster-dates"><summary>{event.performances.length} available {event.performances.length===1?'date':'dates'}</summary><ul>{event.performances.map(p=><li key={p.id}><span>{dateText(p)}</span>{liveLink(p.sources?.[0]?.url)&&<a href={liveLink(p.sources[0].url)} target="_blank" rel="noopener noreferrer">Official event page ↗</a>}</li>)}</ul></details>
   <p className="card-source">Source: Ticketmaster ? Event data from Ticketmaster Discovery API</p>
   {liveLink(event.sources?.[0]?.url)&&<a className="booking-link" href={liveLink(event.sources[0].url)} target="_blank" rel="noopener noreferrer">Official event page ↗</a>}
  </div>
 </article>;
}

export function useTicketmasterPreview(api,profile,filters,enabled){
 const [status,setStatus]=useState(null);
 const snapshot=useSyncExternalStore(session.subscribe,session.snapshot);
 const scope=discoveryScope(filters);
 const origin=profile?.preferences;
 const key=scope&&origin?JSON.stringify({latitude:origin.latitude,longitude:origin.longitude,...scope}):null;
 const active=snapshot.key===key;
 const result=active?snapshot.result:null;
 const data=result?.origin_coordinates?.latitude===origin?.latitude&&result?.origin_coordinates?.longitude===origin?.longitude&&result?.radius===scope?.radius?result:null;
 useEffect(()=>{
  session.select(key);
  const restore=event=>{if(event.persisted)session.select(key);};
  window.addEventListener('pageshow',restore);
  return()=>window.removeEventListener('pageshow',restore);
 },[key]);
 useEffect(()=>{
  if(!enabled||status)return;
  let active=true;
  api('/ticketmaster/status').then(s=>{
   if(active)setStatus({...s,available:s.available&&s.developer_preview&&!s.public_enabled});
  }).catch(()=>{
   if(active)setStatus({available:false,reason:'Live experiences temporarily unavailable. Local events remain available.'});
  });
  return()=>{active=false;};
 },[api,enabled,status]);
 useEffect(()=>{
  if(enabled&&status?.available&&key&&active&&!snapshot.cooldown)session.load(key,api,JSON.parse(key));
 },[api,enabled,status,key,active,snapshot.cooldown]);
 return {status,data,error:active?snapshot.error:'',busy:active&&snapshot.busy,
  canRefresh:Boolean(key&&active&&!snapshot.busy&&!snapshot.cooldown),
  refresh:()=>key&&session.load(key,api,JSON.parse(key),true)};
}

export default function TicketmasterLive({preview}){
 const {status,data,error,busy,canRefresh,refresh}=preview;
 return <aside className="ticketmaster-source" aria-label="Live Ticketmaster developer preview">
  <div className="ticketmaster-status"><p role="status">{!status?'Checking live listings…':!status.available?(status.reason||'Developer preview is disabled.'):busy?(data?'Refreshing live listings…':'Loading live listings…'):error|| (data?(data.complete?'Live listings up to date.':'Partial live results.'):'Live listings pending.')}</p>
  {status?.available&&<button disabled={!canRefresh} onClick={refresh}>Refresh Live Events</button>}</div>
  <details><summary>Ticketmaster local developer preview</summary><p>Live listings join Discover automatically once per search configuration when request limits permit. Source: Ticketmaster Discovery API. Public integration is disabled. Listings remain temporary and cannot be saved, hidden or added to plans. Live map markers are deferred.</p><p>Opening Discover shares search coordinates, dates, keywords and category with Ticketmaster. Saved events and plans stay local. Results stay only in this tab's memory for at most five minutes, including navigation away, and are cleared on page exit. No provider images or browser storage. Official links open the publisher's site under its privacy policy.</p></details>
 </aside>;
}
