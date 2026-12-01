import {useEffect,useRef,useState} from 'react';

export function discoveryScope(filters){
 const radius=Number(filters.radius);
 if(filters.radius===''||!Number.isFinite(radius)||radius<0||radius>1000||!filters.start||!filters.end||filters.end<filters.start)return null;
 return {q:filters.q||'',category:filters.category||null,start:filters.start,end:filters.end,radius,
  near_lat:filters.near_lat??null,near_lon:filters.near_lon??null,near_radius:filters.near_radius??null};
}

export default function useDiscovery(api,filters,enabled,origin){
 const scope=discoveryScope(filters),key=JSON.stringify([scope,origin?.latitude,origin?.longitude]),current=useRef('');current.current=key;
 const [response,setResponse]=useState(null),[failure,setFailure]=useState(null),[sendingKey,setSendingKey]=useState(null);
 const state=response?.key===key?response.result:null,error=failure?.key===key?failure.message:'',sending=sendingKey===key;
 const encountered=useRef(new Set());
 async function call(path,payload){
  try{
   const result=await api(path,{method:'POST',body:JSON.stringify(payload)});
   if(current.current===key){setResponse({key,result});setFailure(null);}
  }catch(e){if(current.current===key)setFailure({key,message:e.message});}
 }
 async function refresh(){if(scope)await call('/discovery/status',scope);}
 async function findMore(){
  if(!scope||sending)return;
  setSendingKey(key);
  try{await call('/discovery/jobs',{scope,trigger:'manual'});}
  finally{setSendingKey(active=>active===key?null:active);}
 }
 useEffect(()=>{
  if(!enabled||!scope)return;
  let canceled=false,flushTimer;const visibleTimers=new Map(),observed=new WeakSet(),pending=new Set();
  const flush=async()=>{const keys=[...pending].slice(0,50);keys.forEach(k=>pending.delete(k));if(canceled)return;
   await call('/discovery/encounters',{scope,keys});
   if(pending.size)flushTimer=setTimeout(flush,600);
  };
  // One inventory consideration per search change, not per scroll notification.
  const initial=setTimeout(flush,450);
  const observer=typeof IntersectionObserver==='undefined'?null:new IntersectionObserver(entries=>{
   for(const entry of entries){const node=entry.target,k=node.dataset.eventKey;if(!k||encountered.current.has(k))continue;
    if(entry.isIntersecting&&entry.intersectionRatio>=.6){if(!visibleTimers.has(node))visibleTimers.set(node,setTimeout(()=>{visibleTimers.delete(node);if(canceled)return;encountered.current.add(k);pending.add(k);observer.unobserve(node);clearTimeout(flushTimer);flushTimer=setTimeout(flush,600);},750));}
    else{clearTimeout(visibleTimers.get(node));visibleTimers.delete(node);}
   }
  },{threshold:.6,root:null});
  const scan=()=>document.querySelectorAll('.grid .card,.map-preview').forEach(node=>{if(!observed.has(node)){observed.add(node);observer?.observe(node);}});
  scan();const mutations=new MutationObserver(scan);mutations.observe(document.getElementById('main-content'),{childList:true,subtree:true});
  return()=>{canceled=true;clearTimeout(initial);clearTimeout(flushTimer);visibleTimers.forEach(clearTimeout);observer?.disconnect();mutations.disconnect();};
 },[key,enabled]);
 useEffect(()=>{
  if(!enabled||!scope)return;
  const running=['queued','running'].includes(state?.job?.status);
  let timer;
  if(running)timer=setTimeout(refresh,1500);
  else if(state&&!state.manual_allowed){const delay=new Date(state.manual_available_at).getTime()-Date.now();if(delay>=0&&delay<2147480000)timer=setTimeout(refresh,delay+1000);}
  return()=>clearTimeout(timer);
 },[key,enabled,state]);
 return {state,error,sending,scope,origin,findMore,refresh,running:['queued','running'].includes(state?.job?.status)};
}
