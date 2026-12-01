import React,{useEffect,useId,useRef,useState} from 'react';
import {Card} from './EventViews.jsx';
import {venuePhotoKeys} from './EventMedia.jsx';

export function findMoreAvailability(discovery,at=Date.now()){
 if(!discovery.scope)return {disabled:true,reason:'Choose valid dates and a distance.'};
 if(discovery.sending)return {disabled:true,reason:'Starting one discovery check…'};
 if(discovery.running)return {disabled:true,reason:'A discovery check is running. You can keep browsing.'};
 if(!discovery.state)return {disabled:true,reason:discovery.error?'Discovery status unavailable. Retry status.':'Checking availability…'};
 if(!discovery.state.manual_allowed){const until=new Date(discovery.state.manual_available_at);return {disabled:true,needsCheck:until.getTime()<=at,reason:until.getTime()>at?'Cooldown until '+until.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'})+'.':'Cooldown has elapsed; check availability.'};}
 return {disabled:false,reason:'Ready to check known event sources.'};
}
export function FindMoreButton({discovery,describedBy}){const availability=findMoreAvailability(discovery);return <button className="find-more-button" aria-describedby={describedBy} title={availability.reason} disabled={availability.disabled} onClick={discovery.findMore}>{discovery.sending?'Starting…':discovery.running?'Finding more…':'Find More'}</button>;}

function NewlyAvailable({job,scope,api,onClose,onDetails,onPlan,onAction,busy}){
 const ref=useRef(null),[data,setData]=useState({items:[],has_more:false}),[loading,setLoading]=useState(true),[error,setError]=useState('');
 const venuePhotos=venuePhotoKeys(data.items);
 async function load(offset=0){setLoading(true);setError('');try{const next=await api('/discovery/available',{method:'POST',body:JSON.stringify({job_id:job.id,scope,offset,limit:12})});setData(old=>({...next,items:offset?[...new Map([...old.items,...next.items].map(i=>[i.key,i])).values()]:next.items}));}catch(e){setError(e.message);}finally{setLoading(false);}}
 useEffect(()=>{ref.current.showModal();load();},[]);
 async function action(event,name,id){await onAction(event,name,id);if(name==='hide'){setData(d=>({...d,items:d.items.filter(i=>i.key!==event.key)}));return;}try{const updated=await api('/events/'+event.key);setData(d=>({...d,items:d.items.map(i=>i.key===event.key?updated:i)}));}catch(e){setError(e.message);}}
 return <dialog className="new-discoveries" ref={ref} onCancel={onClose} onClose={onClose} aria-labelledby="new-discoveries-title"><div className="detail-top"><h2 id="new-discoveries-title">Newly available experiences</h2><button className="close" onClick={onClose} aria-label="Close new discoveries">×</button></div><p className="note">Your browsing position is kept behind this window. Only results still matching your current search appear here.</p>{error&&<p className="error" role="alert">{error}</p>}<section className="grid" aria-label="Newly available events">{data.items.map(event=><Card key={event.key} event={event} showVenuePhoto={venuePhotos.has(event.key)} busy={busy===event.key} onDetails={key=>{onClose();onDetails(key);}} onPlan={event=>{onClose();onPlan(event);}} onAction={action}/>)}</section>{loading&&<p role="status">Loading available results…</p>}{!loading&&!data.items.length&&!error&&<p>No newly available experiences match these filters now.</p>}{data.has_more&&<button disabled={loading} onClick={()=>load(data.next_offset)}>Load more new experiences</button>}</dialog>;
}

export default function FindMore({discovery,api,onDetails,onPlan,onAction,busy}){
 const [show,setShow]=useState(false),reasonId=useId(),state=discovery.state,job=state?.job,availability=findMoreAvailability(discovery);
 const sameOrigin=!discovery.origin||(job?.origin_coordinates?.latitude===discovery.origin.latitude&&job?.origin_coordinates?.longitude===discovery.origin.longitude);
 const sameSearch=sameOrigin&&job?.scope&&discovery.scope&&Object.keys(discovery.scope).every(k=>String(job.scope[k]??'')===String(discovery.scope[k]??''));
 return <section className="find-more-panel discovery-status-bar" aria-label="Find more experiences"><FindMoreButton discovery={discovery} describedBy={reasonId}/><div className="discovery-status-copy"><p className="discovery-status-message" role="status" aria-live="polite">{discovery.running?(job?.progress||'Checking event sources…'):job?.status==='completed'?(sameSearch?(job.result?.newly_eligible_count?`${job.result?.newly_eligible_count} newly available experience${job.result?.newly_eligible_count===1?'':'s'} for this search.`:'No newly eligible experiences found for this search.'):'The check finished for an earlier search.'):job?.status==='failed'||job?.status==='canceled'?'Discovery stopped. '+(job.error||'You can refresh available results.'):'Find more experiences from known sources.'}{job?.result?.refresh_status==='partial_failure'&&' Some sources could not be checked.'}</p><p id={reasonId} className="discovery-availability">{availability.reason}</p></div>
  <div className="discovery-status-actions">{job?.status==='completed'&&job.result?.newly_eligible_count>0&&<button onClick={()=>setShow(true)}>View new experiences</button>}{(discovery.error||availability.needsCheck)&&<button onClick={discovery.refresh}>Retry status</button>}</div>
  {state?.source_coverage?.coverage_gap&&<p className="note" role="status">{state.source_coverage.message}</p>}
  {discovery.error&&<p className="error discovery-status-error" role="alert">{discovery.error}</p>}
  {show&&job&&discovery.scope&&<NewlyAvailable key={job.id+JSON.stringify(discovery.scope)} job={job} scope={discovery.scope} api={api} onClose={()=>setShow(false)} onDetails={onDetails} onPlan={onPlan} onAction={onAction} busy={busy}/>}
 </section>;
}
