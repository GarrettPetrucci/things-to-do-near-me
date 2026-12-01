// One short-lived batch per browser tab; no persistence or automatic polling.
let state={key:null,result:null,error:'',busy:false,cooldown:false};
const listeners=new Set();let expiry,cooldown,timeout,controller,attempted=false;
function publish(patch){state={...state,...patch};for(const fn of listeners)fn(state);}
export const session={
 snapshot:()=>state,
 subscribe(fn){listeners.add(fn);return()=>listeners.delete(fn);},
 select(key){
  if(key===state.key)return;
  const previous=controller;controller=null;previous?.abort();
  clearTimeout(timeout);clearTimeout(expiry);attempted=false;
  publish({key,result:null,busy:false,error:''});
 },
 load(key,api,body,force=false){
  if(!key||state.key!==key||state.busy||state.cooldown||(!force&&attempted))return;
  attempted=true;
  controller=new AbortController();
  const active=controller;publish({key,error:'',busy:true,cooldown:true});
  clearTimeout(cooldown);cooldown=setTimeout(()=>publish({cooldown:false}),60000);
  timeout=setTimeout(()=>active.abort(),110000);
  return api('/ticketmaster/search',{method:'POST',body:JSON.stringify(body),signal:active.signal}).then(result=>{
   if(active!==controller)return;
   const remaining=Math.min(300000,new Date(result.expires_at).getTime()-Date.now());
   if(!(remaining>0)){publish({error:'Live results expired. Refresh available.'});return;}
   clearTimeout(expiry);
   publish({result});expiry=setTimeout(()=>publish({result:null,error:'Live results expired. Refresh available.'}),remaining);
  }).catch(e=>{if(active===controller)publish({error:e.name==='AbortError'?'Live request timed out. Local events remain available.':/wait|rate|quota|429/i.test(e.message)?'Live source rate limited. Please wait before refreshing.': 'Live experiences temporarily unavailable. Local events remain available.'});})
   .finally(()=>{if(active===controller){clearTimeout(timeout);publish({busy:false});}});
 },
 clear(){this.select(null);},
 reset(){this.clear();clearTimeout(cooldown);publish({cooldown:false});}
};
if(typeof window!=='undefined')window.addEventListener('pagehide',()=>session.clear());
