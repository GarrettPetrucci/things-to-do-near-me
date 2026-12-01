import React,{useState} from 'react';

export default function SourceAdmin({api}){
 const [url,setUrl]=useState(''),[mode,setMode]=useState('source'),[preview,setPreview]=useState(null),[result,setResult]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 async function inspect(e){e.preventDefault();setBusy(true);setError('');setPreview(null);setResult(null);try{setPreview(await api('/admin/onboarding/preview',{method:'POST',body:JSON.stringify({url,mode})}));}catch(e){setError(e.message);}finally{setBusy(false);}}
 async function approve(){setBusy(true);setError('');try{setResult(await api('/admin/onboarding/'+preview.preview_id+'/approve',{method:'POST',body:JSON.stringify({approved:true})}));}catch(e){setError(e.message);}finally{setBusy(false);}}
 return <details className="panel" style={{marginTop:22}}><summary>Local administration: Add Source / Add Event</summary>
 <p className="note">Inspect a public calendar or individual event link. Nothing is imported until you review and approve it. Restricted sites stay blocked; missing locations stay out of nearby results.</p>
 <form onSubmit={inspect}><label>Action<select value={mode} onChange={e=>{setMode(e.target.value);setPreview(null);setResult(null);}}><option value="source">Add Event Source</option><option value="event">Add Event</option></select></label>
 <label>Public calendar or event URL<input required type="url" maxLength="2048" placeholder="https://publisher.example/events/" value={url} onChange={e=>{setUrl(e.target.value);setPreview(null);setResult(null);}}/></label>
 <button disabled={busy}>{busy?'Checking source…':'Preview public event information'}</button></form>
 {error&&<p className="error" role="alert">{error}</p>}
 {preview&&<section aria-label="Source preview"><p><strong>{preview.counts.upcoming||0} upcoming records</strong> · {preview.counts.review||0} awaiting location/schedule review · {preview.counts.confirmed_nearby||0} supported within {preview.origin?.radius??'the selected'} miles of {preview.origin?.location||'your selected origin'}.</p>
 <p className="note">Permission: {preview.permission.status}. Formats: {[...new Set(Object.values(preview.formats))].join(', ')||'unsupported'}. {preview.coverage}</p>
 {preview.records.slice(0,10).map((r,i)=><article key={i} style={{borderTop:'1px solid #ddd',paddingTop:10}}><strong>{r.title}</strong><p>{r.starts_at||r.start_date}{r.ends_at?' – '+r.ends_at:''}</p><p>{r.venue||'Venue unknown'} · {r.address||'Address unknown'}</p><p>{r.category||'Uncategorized'} · {r.description||'Description not supplied'}</p><p className="note">{r.location_review.length?r.location_review.join(', '):r.confirmed_nearby?'Supported nearby location':'Outside the selected area'}</p><a href={r.source_url} target="_blank" rel="noreferrer">Original source</a></article>)}
 {preview.records.length>10&&<p className="note">Showing 10 of {preview.records.length}. Approval includes every supported record in this preview, without an event quota.</p>}
 {(preview.issues||[]).length>0&&<details><summary>Source issues ({preview.issues.length})</summary><ul>{preview.issues.slice(0,20).map((issue,i)=><li key={i}>{typeof issue==='string'?issue:issue.reason||issue.error||JSON.stringify(issue)}</li>)}</ul></details>}
 {!result&&<button className="primary" disabled={busy||!preview.eligible} onClick={approve}>{preview.mode==='source'?'Approve source and import preview records':'Approve and add event record(s)'}</button>}
 {!preview.eligible&&<p className="note">Not eligible for activation: supported upcoming event evidence and permitted access are required.</p>}
 </section>}
 {result&&<p className="success-message" role="status">{result.source_activated?'Source activated for the existing refresh pipeline.':'Event record(s) added; this does not enable ongoing collection.'} New: {result.counts.new||0}; updated: {result.counts.updated||0}; unchanged: {result.counts.unchanged||0}; location review: {result.counts.location_review||0}. Refresh Discover to see qualifying results.</p>}
 </details>;
}
