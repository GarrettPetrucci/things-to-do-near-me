import React,{useState} from 'react';

export default function LocationPicker({form,update,api}){
 const [query,setQuery]=useState(form.location),[matches,setMatches]=useState(null),[choice,setChoice]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 async function resolve(){setBusy(true);setError('');setChoice('');setMatches(null);try{setMatches(await api('/locations/resolve',{method:'POST',body:JSON.stringify({query})}));}catch(e){setError(e.message);}finally{setBusy(false);}}
 function confirm(){const selected=matches?.candidates.find(c=>c.id===choice);if(selected)update({location:selected.label,latitude:selected.latitude,longitude:selected.longitude,location_resolution_id:selected.id,location_confirmed:true,manual_location_confirmed:false});}
 return <fieldset><legend>Search location</legend><p className="note">Current origin: {form.location} · {Number(form.latitude).toFixed(6)}, {Number(form.longitude).toFixed(6)}</p>
 <label>US city/town and state, or ZIP<input value={query} maxLength="120" onChange={e=>{setQuery(e.target.value);setMatches(null);setChoice('');}}/></label>
 <button type="button" disabled={busy||query.trim().length<2} onClick={resolve}>{busy?'Looking up location…':'Resolve location'}</button>
 {error&&<p role="alert" className="error">{error}</p>}
 {matches&&<div><p className="note">{matches.attribution} Choose explicitly; a search result is not saved automatically.</p>
 {matches.candidates.map(c=><label key={c.id}><input type="radio" name="resolved-location" value={c.id} checked={choice===c.id} onChange={()=>setChoice(c.id)}/>{c.label} · {c.latitude.toFixed(6)}, {c.longitude.toFixed(6)}</label>)}
 {matches.diagnostic&&<p className="note">{matches.diagnostic}</p>}
 {matches.total_matches>25&&<p className="note">More matches exist. Add the state to narrow your search.</p>}
 <button type="button" disabled={!choice} onClick={confirm}>Confirm location choice</button></div>}
 {form.location_confirmed&&<p role="status" className="note">Location choice confirmed. Save preferences to apply it.</p>}
 </fieldset>;
}
