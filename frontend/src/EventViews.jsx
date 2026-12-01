import React,{useEffect,useRef,useState} from 'react';
import EventMedia from './EventMedia.jsx';
import Icon from './Icon.jsx';
import {eventSummary} from './eventSummary.js';

export function dateLabel(p){
 if(!p)return 'Date not supplied';
 if(!p.starts_at)return (p.start_date||'Availability not supplied')+(p.end_date?' through '+p.end_date:'')+(p.all_day?' · All day':'');
 return new Date(p.starts_at).toLocaleString('en-US',{timeZone:p.time_zone||'America/New_York',weekday:'short',month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit'})+' ET';
}
export function safeLink(url){try{const u=new URL(url);return ['https:','http:'].includes(u.protocol)?u.href:null;}catch{return null;}}
export function SourceLink({sources,label='Event website ↗',className}){const s=sources?.find(s=>s.enabled&&safeLink(s.url))||sources?.find(s=>safeLink(s.url));return s?<a className={className} href={safeLink(s.url)} target="_blank" rel="noopener noreferrer">{label}</a>:<span className="note">Source link unavailable</span>;}
export function directions(event){return event.location_resolved&&Number.isFinite(event.latitude)&&Number.isFinite(event.longitude)?'https://www.google.com/maps/dir/?api=1&destination='+encodeURIComponent(event.latitude+','+event.longitude):null;}

export function Card({event,onDetails,onAction,onPlan,busy,hiddenScreen,showVenuePhoto=true,liveExtras=[]}){
 const available=event.performances.filter(p=>p.eligible),p=available[0]||event.performances[0],saved=Boolean(event.saved_event_id);
 return <article className="card" data-event-key={event.key}>
  <div className="card-media"><EventMedia event={event} showVenuePhoto={showVenuePhoto} onOpen={()=>onDetails(event.key)}/></div>
  <div className="card-body"><div className="card-meta"><span className="category-tag">{event.category||'Experience'}</span>{event.experience_type==='ongoing'&&<span className="availability-tag">Ongoing</span>}</div>
   <h2><button className="title-button" onClick={()=>onDetails(event.key)}>{event.title}</button></h2>
   <p className="date event-fact"><Icon name="calendar" size={17}/><span>{dateLabel(p)}</span></p>
   <p className="venue event-fact"><Icon name="pin" size={17}/><span>{event.venue||'Venue not supplied'}{event.city?' · '+event.city:''}</span></p>
   <p className="distance">{event.distance==null?'Location unverified':event.distance.toFixed(1)+' miles away'}</p>
   {event.performances.length>1&&<button className="text-button dates-link" onClick={()=>onDetails(event.key)}>View {available.length||event.performances.length} dates →</button>}
   {event.summary_review?.length>0&&<p className="note">Venue or date evidence needs review. Confirm details with the official publisher before making plans.</p>}
   {eventSummary(event)&&<p className="summary">{eventSummary(event)}</p>}
   {event.summary_advisories?.length>0&&<p className="note summary-advisories"><strong>Important:</strong> {event.summary_advisories.join(' ')}</p>}
   {saved&&<p className="saved-date"><Icon name="bookmark" size={14}/> Saved: {dateLabel(event.performances.find(p=>p.id===event.saved_event_id))}</p>}
   {liveExtras.length>0&&<details className="ticketmaster-dates"><summary>Also on Ticketmaster ? temporary source dates</summary><p className="note">Catalog actions use local dates only. Event data from Ticketmaster Discovery API.</p><ul>{[...new Map(liveExtras.flatMap(e=>e.performances).map(p=>[p.id,p])).values()].map(p=><li key={p.id}>{dateLabel(p)} <SourceLink sources={p.sources} label="Official Ticketmaster page"/></li>)}</ul></details>}
   <div className="card-footer"><div className="actions"><button onClick={()=>onDetails(event.key)}>Event Details</button><button disabled={busy} className={saved?'saved':'save-button'} onClick={()=>onAction(event,saved?'unsave':'save',p?.id)} aria-pressed={saved}><Icon name="bookmark" size={17}/>{saved?'Saved':'Save'}</button><button disabled={busy||!available.length} onClick={()=>onPlan({...event,selected_plan_event_id:event.saved_event_id||p?.id})}>Add to Plan</button><button className="quiet-button" disabled={busy} onClick={()=>onAction(event,hiddenScreen?'restore':'hide')}>{hiddenScreen?'Restore':'Hide'}</button></div>
    <div className="card-source"><span>Source: {event.sources?.find(s=>s.enabled)?.publisher||event.sources?.[0]?.publisher||'Local publisher'}</span><SourceLink sources={event.sources}/>{event.recommendation&&<details className="recommendation-why"><summary>Why for you?</summary><p>{event.recommendation.why.join('. ')}.</p></details>}</div>
   </div>
  </div>
 </article>;
}

export function Details({event,onClose,onAction,onPlan,busy}){
 const ref=useRef(null),dates=event.performances.filter(p=>p.eligible||p.id===event.saved_event_id);
 const [selected,setSelected]=useState(event.saved_event_id||dates[0]?.id||'');
 useEffect(()=>{ref.current.showModal();},[]);
 const p=event.performances.find(p=>p.id===selected),route=directions(event);
 return <dialog className="event-detail" ref={ref} onCancel={onClose} onClose={onClose} aria-labelledby="detail-title">
  <div className="detail-top"><span className="category-tag">{event.category||'Experience'}</span><button onClick={onClose} className="close" aria-label="Close details"><Icon name="close"/></button></div>
  <header className="detail-heading"><h2 id="detail-title">{event.title}</h2><p className="venue">{event.venue||'Venue not provided'}{event.city?' · '+event.city:''}{event.distance!=null?' · '+event.distance.toFixed(1)+' mi away':''}</p></header>
  <EventMedia event={event} detail/>
  <div className="detail-layout"><div className="detail-story"><section aria-labelledby="about-event"><h3 id="about-event">About this experience</h3>{event.experience_summary&&<><h4>What to Expect {event.summary_status==='accepted'?'(AI-assisted)':'(source-based)'}</h4><p className="experience-summary">{event.experience_summary}</p></>}<>{event.summary_review?.length>0&&<p className="note">Venue or date evidence needs review. Confirm details with the official publisher before making plans.</p>}</>{event.summary_advisories?.length>0&&<p className="note summary-advisories"><strong>Important:</strong> {event.summary_advisories.join(' ')}</p>}<h4>Original publisher description</h4><p className="detail-description">{event.description||'A description has not been supplied. Visit the original event website for details.'}</p></section>
   <section className="detail-location" aria-labelledby="event-location"><h3 id="event-location"><Icon name="pin" size={18}/> Where to go</h3><p><strong>{event.venue||'Venue not provided'}</strong><br/>{event.address||'Address not provided'}{event.city&&!event.address&&<><br/>{event.city}</>}</p>{route?<a href={route} target="_blank" rel="noopener noreferrer">Directions in Google Maps ↗</a>:<p className="note">A verified map location is not available.</p>}</section>
  </div>
  <aside className="date-panel"><h3><Icon name="calendar" size={18}/>{event.experience_type==='scheduled'?'Choose your performance':event.experience_type==='ongoing'?'Plan a visit':'Dates & availability'}</h3>
   {dates.length?<label>Choose a date<select value={selected} onChange={e=>setSelected(e.target.value)}>{dates.map(p=><option key={p.id} value={p.id}>{dateLabel(p)}{!p.eligible?' · outside upcoming feed':''}</option>)}</select></label>:<p>No dates currently qualify for the upcoming feed.</p>}
   {p&&<p className="selected-date">{dateLabel(p)}{p.ends_at&&<span>Ends {dateLabel({...p,starts_at:p.ends_at})}</span>}</p>}
   {event.experience_type!=='scheduled'&&<p className="note">Published availability is a window for a possible visit. Confirm opening hours and admission with the publisher.</p>}
   <div className="detail-actions"><button className="primary" disabled={busy||!selected} onClick={()=>onAction(event,'save',selected)}><Icon name="bookmark" size={17}/>{event.saved_event_id===selected?'Saved for this date':'Save this date'}</button><button disabled={busy||!p?.eligible} onClick={()=>onPlan({...event,selected_plan_event_id:selected})}>Add to Plan</button></div>
   <SourceLink sources={p?.sources||event.sources} label="Visit event website ↗" className="booking-link"/><p className="note">Check the publisher for ticket prices, registration, and availability.</p>
  </aside></div>
  <details className="verification"><summary>Source & verification</summary>{p?<><p>Published status: <strong>{p.status}</strong>{p.requires_review?' · Needs review':''}</p><p>Last source verification: {p.last_verified_at?new Date(p.last_verified_at).toLocaleString():'Not supplied'}. This does not guarantee availability.</p><p>Location evidence: {p.verification?.replaceAll('_',' ')||'Not supplied'}</p><SourceLink sources={p.sources}/></>:<SourceLink sources={event.sources}/>}</details>
  <div className="detail-secondary">{event.saved_event_id&&<button disabled={busy} onClick={()=>onAction(event,'unsave')}>Unsave</button>}<button disabled={busy} onClick={()=>onAction(event,event.hidden?'restore':'hide')}>{event.hidden?'Restore event':'Hide event'}</button><p className="note">Hidden events stay in your catalog, Saved, and Plans.</p></div>
 </dialog>;
}
