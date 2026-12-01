import React,{useState} from 'react';

export const cleanInterest=value=>value.normalize('NFKC').trim().replace(/\s+/g,' ');
const suggestions=['concert','comedy','musical','workshop','festival','exhibition','seasonal','gaming'];

export default function InterestInput({interests,onChange}){
 const [draft,setDraft]=useState(''),[error,setError]=useState('');
 function add(value){
  const interest=cleanInterest(value);
  if(!interest){setError('Enter an interest first.');return;}
  if([...interest].length>120){setError('Use 120 characters or fewer per interest.');return;}
  if(interests.some(i=>cleanInterest(i).toLocaleLowerCase()===interest.toLocaleLowerCase())){setError('That interest is already added.');return;}
  onChange([...interests,interest]);setDraft('');setError('');
 }
 return <fieldset className="custom-interests"><legend>Interests</legend><label htmlFor="interest-entry">What are you interested in?</label><div className="interest-entry"><input id="interest-entry" value={draft} maxLength="240" placeholder="Genshin Impact, NFL, wine tasting…" onChange={e=>{setDraft(e.target.value);setError('');}} onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing){e.preventDefault();add(draft);}}}/><button type="button" onClick={()=>add(draft)}>Add</button></div>
 {error&&<p role="alert" className="interest-error">{error}</p>}
 <div className="interest-bubbles" aria-label="Selected interests">{interests.map((interest,index)=><span className="interest-bubble" key={interest}><span>{interest}</span><button type="button" aria-label={'Remove '+interest} onClick={()=>{onChange(interests.filter((_,n)=>n!==index));setError('');}}>×</button></span>)}</div>
 <p className="note">Press Enter or Add for each interest. No limit on the number of interests; up to 120 characters each. Save preferences below to keep changes.</p>
 <details><summary>Optional suggestions</summary><div className="interest-suggestions">{suggestions.map(s=><button type="button" key={s} onClick={()=>add(s)} disabled={interests.some(i=>cleanInterest(i).toLocaleLowerCase()===s)}>{s}</button>)}</div></details>
 </fieldset>;
}
