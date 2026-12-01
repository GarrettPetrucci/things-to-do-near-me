// Focused local DOM contract; synthetic responses, no live API or visual-browser claim.
import assert from 'node:assert/strict';
import {JSDOM} from 'jsdom';
import {createServer} from 'vite';
import {fileURLToPath} from 'node:url';
const dom=new JSDOM('<div id="root"></div>',{url:'http://127.0.0.1:5173/',pretendToBeVisual:true});
Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
Object.defineProperty(globalThis,'navigator',{value:dom.window.navigator,configurable:true});
const React=await import('react'),{act}=React,{createRoot}=await import('react-dom/client');
const host=document.getElementById('root'),root=createRoot(host);
const initial={location:'Mendham, NJ',latitude:40.76729,longitude:-74.597766,radius:20,interests:[]};
const candidates=[{id:'fixture:borough',label:'Synthetic borough, NJ',latitude:40.7,longitude:-74.5},
 {id:'fixture:township',label:'Synthetic township, NJ',latitude:40.8,longitude:-74.6}];
let server,calls=0,saves=[];
const realSetTimeout=globalThis.setTimeout;
const api=async(path,options)=>{calls++;assert.equal(path,'/locations/resolve');assert.equal(JSON.parse(options.body).query,initial.location);
 return {candidates,total_matches:2,confirmation_required:true,attribution:'Synthetic Census response'};};
const button=text=>[...host.querySelectorAll('button')].find(b=>b.textContent===text);
try{
 server=await createServer({root:fileURLToPath(new URL('.',import.meta.url)),server:{middlewareMode:true,hmr:false},appType:'custom',logLevel:'error'});
 const Profile=(await server.ssrLoadModule('/src/Profile.jsx')).default;
 await act(async()=>root.render(React.createElement(Profile,{profile:{preferences:initial},api,onHidden:()=>{},onSave:async p=>{saves.push(p);return {preferences:p};}})));
 await act(async()=>button('Resolve location').click());
 assert.equal(calls,1);assert.equal(saves.length,0);
 const choices=host.querySelectorAll('input[name="resolved-location"]');assert.equal(choices.length,2);assert([...choices].every(c=>!c.checked));
 assert(button('Confirm location choice').disabled);
 await act(async()=>choices[1].click());assert.equal(saves.length,0);
 await act(async()=>button('Confirm location choice').click());
 assert(host.textContent.includes('Location choice confirmed. Save preferences to apply it.'));assert.equal(saves.length,0);
 await act(async()=>host.querySelector('form').dispatchEvent(new dom.window.Event('submit',{bubbles:true,cancelable:true})));
 assert.equal(saves.length,1);assert.equal(saves[0].location,candidates[1].label);
 assert.equal(saves[0].latitude,candidates[1].latitude);assert.equal(saves[0].longitude,candidates[1].longitude);
 assert.equal(saves[0].radius,20);assert.equal(saves[0].location_confirmed,true);assert.equal(saves[0].location_resolution_id,candidates[1].id);
 const FindMore=(await server.ssrLoadModule('/src/FindMore.jsx')).default;
 await act(async()=>root.render(React.createElement(FindMore,{api,discovery:{scope:{radius:20},state:{manual_allowed:true,source_coverage:{coverage_gap:true,message:'Independent source coverage is limited here; this does not mean there are no nearby events.'}},findMore:()=>{}}})));
 assert(host.textContent.includes('does not mean there are no nearby events'));assert.equal(calls,1);
 const {useTicketmasterPreview,LiveCard}=await server.ssrLoadModule('/src/TicketmasterLive.jsx');
 const {session}=await server.ssrLoadModule('/src/ticketmasterSession.js');
 let endCooldown,resolveInitial;
 const requests=[];
 globalThis.setTimeout=(fn,delay,...args)=>{
  if(delay===60000){endCooldown=fn;return 0;}
  return realSetTimeout(fn,delay,...args);
 };
 const filters={radius:20,start:'2099-01-01',end:'2099-02-01',q:'',category:''};
 const alt={...initial,location:'Philadelphia, PA',latitude:40.009376,longitude:-75.133346};
 const nextResult=body=>({
  origin_coordinates:{latitude:body.latitude,longitude:body.longitude},radius:body.radius,
  expires_at:new Date(Date.now()+300000).toISOString(),
  items:[{key:'ticketmaster:synthetic',title:'Synthetic '+body.latitude,category:'music',distance:2,performances:[
   {id:'ticketmaster:fixture',starts_at:'2099-01-10T20:00:00Z'}]}]
 });
 const liveApi=async(path,{body,signal}={})=>{
  if(path.endsWith('/status'))return {available:true,developer_preview:true,public_enabled:false};
  const params=JSON.parse(body);
  requests.push({params,signal});
  return requests.length===1?new Promise(resolve=>{resolveInitial=()=>resolve(nextResult(params));}):nextResult(params);
 };
 function Preview({preferences,active,search}) {
  const {data}=useTicketmasterPreview(liveApi,{preferences},search,active);
  return active&&data?React.createElement(LiveCard,{event:data.items[0]}):null;
 }
 const preview=(preferences,active=true,search=filters)=>act(async()=>root.render(React.createElement(Preview,{preferences,active,search})));
 await preview(initial);
 assert.equal(requests.length,1);
 await preview(alt,false); // A profile save changes scope with Discover closed.
 assert(requests[0].signal.aborted);
 await act(async()=>resolveInitial());
 await preview(alt);
 assert.equal(requests.length,1);
 assert(!host.querySelector('.ticketmaster-card'));
 await act(async()=>endCooldown());
 assert.equal(requests.length,2);
 assert.deepEqual(requests.map(({params})=>[params.latitude,params.longitude,params.radius]),
  [[initial.latitude,initial.longitude,20],[alt.latitude,alt.longitude,20]]);
 assert(host.textContent.includes('Synthetic '+alt.latitude));
 assert(host.textContent.includes('Event data from Ticketmaster Discovery API'));
 await preview(alt,true,{...filters,mode:'all',sort:'title'});
 assert.equal(requests.length,2);
 assert(host.querySelector('.ticketmaster-card'));
 await preview(alt,true,{...filters,q:'different',radius:10,near_lat:alt.latitude,near_lon:alt.longitude,near_radius:2});
 assert(!host.querySelector('.ticketmaster-card'));
 await act(async()=>endCooldown());
 assert.equal(requests.length,3);
 assert.equal(requests[2].params.q,'different');
 assert.equal(requests[2].params.radius,10);
 assert.equal(requests[2].params.near_radius,2);
 await act(async()=>session.reset());
 console.log(JSON.stringify({status:'passed',checks:['explicit location confirmation','coverage gap message','old request aborted on profile change','late old response ignored','new location starts after cooldown','radius, keyword and map scope invalidate results','browse mode and sort reuse current results','live attribution'],external_requests:0}));
}finally{globalThis.setTimeout=realSetTimeout;await act(async()=>root.unmount());if(server)await server.close();}
