import React,{useState,useEffect,useRef} from 'react';
import {createRoot} from 'react-dom/client';
import './style.css';
import AppLayout from './AppLayout.jsx';
import useLoadMore from './useLoadMore';
import useDiscovery from './useDiscovery';

async function api(path,options={}){const response=await fetch('/api'+path,{...options,headers:{'Content-Type':'application/json',...options.headers}});if(!response.ok){let message;try{message=(await response.json()).detail;}catch{message='The local server did not respond.';}throw new Error(typeof message==='string'?message:JSON.stringify(message));}return response.json();}
const today=()=>new Date().toLocaleDateString('en-CA',{timeZone:'America/New_York'});
const future=()=>{const d=new Date();d.setFullYear(d.getFullYear()+1);return d.toLocaleDateString('en-CA',{timeZone:'America/New_York'});};
function App(){const [screen,setScreen]=useState('discover');const [view,setView]=useState('list');const [mapData,setMapData]=useState(null);const [profile,setProfile]=useState(null);const [filters,setFilters]=useState({q:'',category:'',start:today(),end:future(),radius:20,mode:'for_you',sort:'date'});const [data,setData]=useState({items:[],total:0,categories:[]});const [loading,setLoading]=useState(true);const [error,setError]=useState('');const [detail,setDetail]=useState(null);const [planEvent,setPlanEvent]=useState(null);const [busy,setBusy]=useState('');const [toast,setToast]=useState(null);const [revision,setRevision]=useState(0);const loadMoreLock=useRef(false);const queryKey=useRef('');queryKey.current=JSON.stringify([screen,view,filters,revision,profile?.preferences.latitude,profile?.preferences.longitude]);
 useEffect(()=>{api('/profile').then(p=>{setProfile(p);setFilters(f=>({...f,radius:p.preferences.radius}));}).catch(e=>{setError(e.message);setLoading(false);});},[]);
 const geographyKey=JSON.stringify([profile?.preferences.latitude,profile?.preferences.longitude,Number(filters.radius),filters.near_lat,filters.near_lon,filters.near_radius]);
 useEffect(()=>{
  if(!profile||screen==='profile'||screen==='plans')return;
  const controller=new AbortController(),token=queryKey.current;
  const current=()=>token===queryKey.current&&!controller.signal.aborted;
  setLoading(true);setError('');
  const timer=setTimeout(()=>{
   const params=new URLSearchParams({...filters,screen,limit:12,offset:0});
   const map=screen==='discover'&&view==='map';
   if(screen==='discover'&&!map)params.set('unified','true');
   api((map?'/map-events?':'/events?')+params,{signal:controller.signal}).then(result=>{
    if(!current())return;
    if(map)setMapData({...result,filterKey:JSON.stringify(filters),geographyKey});
    setData({...result,items:result.items||[],query_key:token,geographyKey});
   }).catch(e=>{if(current())setError(e.message);}).finally(()=>{if(current())setLoading(false);});
  },filters.q?180:0);
  return()=>{clearTimeout(timer);controller.abort();};
 },[profile,screen,view,filters,revision,geographyKey]);
 async function more(){if(loadMoreLock.current===queryKey.current||loading||!data.has_more||data.query_key!==queryKey.current)return;const token=queryKey.current;loadMoreLock.current=token;setLoading(true);setError('');try{const next=await api('/events?'+new URLSearchParams({...filters,screen,limit:12,offset:data.next_offset??data.items.length}));if(token===queryKey.current)setData(d=>({...next,query_key:token,geographyKey,items:[...new Map([...d.items,...next.items].map(item=>[item.key,item])).values()]}));}catch(e){if(token===queryKey.current)setError(e.message);}finally{if(loadMoreLock.current===token)loadMoreLock.current=false;if(token===queryKey.current)setLoading(false);}}
 const listView=screen!=='discover'||view==='list';
 const scrollSentinel=useLoadMore(more,listView&&screen!=='discover'&&screen!=='profile'&&screen!=='plans'&&data.has_more&&!loading&&!error&&data.query_key===queryKey.current,data.next_offset);
 async function open(key){try{setDetail(await api('/events/'+key));}catch(e){setToast({text:e.message});}}
 async function action(event,action,event_id){setBusy(event.key);try{await api('/events/'+event.key+'/actions',{method:'POST',body:JSON.stringify({action,event_id:event_id||null})});if(detail?.key===event.key){if(action==='hide')setDetail(null);else setDetail(await api('/events/'+event.key));}if(action==='hide'&&screen==='discover')setData(d=>({...d,items:d.items.filter(e=>e.key!==event.key),total:Math.max(0,d.total-1)}));setRevision(x=>x+1);if(action==='hide'){setToast({text:'Hidden from Discover.',undo:event});}else if(action==='restore'){setToast({text:'Event restored.'});}else setToast({text:action==='save'?'Saved to your list.':'Removed from Saved.'});}catch(e){setToast({text:e.message});}finally{setBusy('');}}
 function clearNearby(){setFilters(f=>{const next={...f};delete next.near_lat;delete next.near_lon;delete next.near_radius;return next;});}
 function addToPlan(event){setDetail(null);setPlanEvent(event);}
 function navigate(next){setScreen(next);setError('');if(next!=='profile')setData({items:[],total:0,categories:[]});window.scrollTo({top:0});}
 async function savePreferences(p){const updated=await api('/profile',{method:'PUT',body:JSON.stringify(p)});const moved=updated.preferences.latitude!==profile.preferences.latitude||updated.preferences.longitude!==profile.preferences.longitude;setProfile(updated);setFilters(f=>{const next={...f,radius:updated.preferences.radius};if(moved){delete next.near_lat;delete next.near_lon;delete next.near_radius;}return next;});if(moved){setData({items:[],total:0,categories:[]});setMapData(null);setLoading(true);setRevision(n=>n+1);}return updated;}
 const discovery=useDiscovery(api,filters,screen==='discover'&&Boolean(profile),profile?.preferences);
 const currentData=screen!=='discover'||data.geographyKey===geographyKey;
 return <AppLayout {...{screen,view,mapData:mapData?.geographyKey===geographyKey?mapData:null,profile,filters,feedKey:queryKey.current,data:currentData?data:{items:[],total:0,categories:[]},loading:loading||(!currentData&&!error),error,detail,planEvent,busy,toast,listView,scrollSentinel,api,today,future,setFilters,setLoading,setView,setRevision,setToast,setPlanEvent,setDetail,navigate,savePreferences,clearNearby,addToPlan,open,action,more,discovery}}/>;
}

export const appRoot=createRoot(document.getElementById('root'));
appRoot.render(<App/>);
