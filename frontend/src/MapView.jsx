import React,{useEffect,useRef,useState} from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import {tileConfig} from './mapConfig';
import EventMedia,{venuePhotoKeys} from './EventMedia.jsx';
import useLoadMore from './useLoadMore';
import Icon from './Icon.jsx';

function dateLabel(p){if(!p?.starts_at)return (p?.start_date||'Availability not supplied')+(p?.end_date?' through '+p.end_date:'');return new Date(p.starts_at).toLocaleString('en-US',{timeZone:p.time_zone,month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit'})+' ('+p.time_zone+')';}

export default function MapView({data,origin,radius,nearby,loading,onExplore,onClear,onDetails,onAction,onPlan,busy}){
 const container=useRef(null),map=useRef(null),pins=useRef(null),boundary=useRef(null),area=useRef(null),home=useRef(null),tiles=useRef(null);
 const [draft,setDraft]=useState(nearby?{latitude:nearby.latitude,longitude:nearby.longitude}:null),[miles,setMiles]=useState(nearby?.radius_miles||3),[selected,setSelected]=useState(null),[tileError,setTileError]=useState('');
 const latitude=origin.latitude,longitude=origin.longitude;
 function addTiles(){
  if(!map.current)return;
  if(tiles.current){tiles.current.remove();tiles.current=null;}
  try{
   const cfg=tileConfig();
   if(!cfg.enabled){setTileError('Basemap disabled by configuration. Verified markers and area search remain available.');return;}
   setTileError('');
   const layer=L.tileLayer(cfg.url,{attribution:cfg.attribution,maxZoom:cfg.maxZoom,updateWhenIdle:true,keepBuffer:1,referrerPolicy:'strict-origin-when-cross-origin'});
   layer.once('tileerror',()=>{setTileError('Basemap tiles are unavailable. Markers and area search still work, or switch to List.');layer.remove();});
   tiles.current=layer;layer.addTo(map.current);
  }catch(e){setTileError(e.message+' Markers remain available.');}
 }
 function fitGlobal(){
  // Circle bounds depend on projection state populated only after the layer is attached.
  const circle=boundary.current?.getLayers()[0];
  if(map.current&&circle&&map.current.hasLayer(circle))map.current.fitBounds(circle.getBounds(),{padding:[16,16],maxZoom:15});
 }
 useEffect(()=>{
  const instance=L.map(container.current,{scrollWheelZoom:false,zoomControl:true}).setView([latitude,longitude],11);map.current=instance;
  pins.current=L.layerGroup().addTo(instance);boundary.current=L.layerGroup().addTo(instance);area.current=L.layerGroup().addTo(instance);home.current=L.layerGroup().addTo(instance);
  instance.on('click',e=>{const point=e.latlng.wrap();setDraft({latitude:point.lat,longitude:point.lng});});
  addTiles();
  const resize=new ResizeObserver(()=>instance.invalidateSize());resize.observe(container.current);
  return()=>{resize.disconnect();instance.remove();map.current=null;};
 },[]);
 useEffect(()=>{
  if(!map.current)return;
  home.current.clearLayers();boundary.current.clearLayers();
  L.circleMarker([latitude,longitude],{radius:7,color:'#173b33',fillColor:'#fff',fillOpacity:1,weight:3,interactive:false}).addTo(home.current);
  L.circle([latitude,longitude],{radius:radius*1609.344,color:'#356f52',weight:2,fillOpacity:.035,interactive:false}).addTo(boundary.current);
  fitGlobal();
 },[latitude,longitude,radius]);
 useEffect(()=>{setDraft(nearby?{latitude:nearby.latitude,longitude:nearby.longitude}:null);if(nearby)setMiles(nearby.radius_miles);},[nearby?.latitude,nearby?.longitude,nearby?.radius_miles]);
 useEffect(()=>{
  if(!area.current)return;area.current.clearLayers();
  if(draft){L.circleMarker([draft.latitude,draft.longitude],{radius:5,color:'#a75a17',fillOpacity:1,interactive:false}).addTo(area.current);L.circle([draft.latitude,draft.longitude],{radius:miles*1609.344,color:'#a75a17',weight:2,dashArray:'5 5',fillOpacity:.05,interactive:false}).addTo(area.current);}
 },[draft,miles]);
 useEffect(()=>{
  if(!pins.current)return;pins.current.clearLayers();if(loading)return;
  for(const point of data?.markers||[]){
   const count=point.experiences.length;
   const icon=L.divIcon({className:'event-map-marker',html:'<span>'+count+'</span>',iconSize:[34,34],iconAnchor:[17,17]});
   const marker=L.marker([point.latitude,point.longitude],{icon,bubblingMouseEvents:false,title:count+' experience'+(count===1?'':'s')+' at '+(point.experiences[0].venue||'this location'),keyboard:true});
   marker.on('click',()=>setSelected(point.key));marker.addTo(pins.current);
  }
 },[data,loading]);
 const point=!loading&&data?.markers?.find(p=>p.key===selected);
 const [visible,setVisible]=useState(12),[scrollRoot,setScrollRoot]=useState(null);
 const experiences=point?point.experiences:[...new Map((data?.markers||[]).flatMap(p=>p.experiences).map(i=>[i.key,i])).values()].sort((a,b)=>(a.browse_order||0)-(b.browse_order||0));
 useEffect(()=>setVisible(12),[selected,data]);
 const mapSentinel=useLoadMore(()=>setVisible(n=>n+12),!loading&&visible<experiences.length,visible,scrollRoot);
 const venuePhotos=venuePhotoKeys(experiences);
 return <section className="map-view" aria-label="Map of discovered experiences">
  <div className="map-tools"><p>Click or tap any map point, then explore known experiences around it. Panning does not change your search.</p><div className="plan-actions"><button onClick={fitGlobal}>Show global area</button><button onClick={()=>{const c=map.current.getCenter().wrap();setDraft({latitude:c.lat,longitude:c.lng});}}>Use map center</button></div>
  <div className="explore-controls"><span>{draft?`Selected point: ${draft.latitude.toFixed(5)}, ${draft.longitude.toFixed(5)}`:'No temporary point selected'}</span><label>Nearby distance<select value={miles} onChange={e=>setMiles(Number(e.target.value))}>{[1,3,5,10].map(n=><option key={n} value={n}>{n} miles</option>)}</select></label><button className="primary" disabled={!draft||loading} onClick={()=>onExplore(draft,miles)}>Explore around here</button>{nearby&&<button onClick={onClear}>Return to normal discovery</button>}</div></div>
  {tileError&&<div role="status" className="map-warning">{tileError} <button onClick={addTiles}>Retry basemap</button></div>}
  <div className="map-workspace"><div className="map-canvas"><div ref={container} className="leaflet-map" aria-label="Interactive event map; use the location list as an alternative"/>
  <p className="note map-legend">Green boundary: {radius}-mile global area from your configured origin. Orange: temporary area; results must fall inside both. Marker numbers count experiences, not performances. Event points use supplied coordinates, not surveyed entrances. <a href="https://www.openstreetmap.org/fixthemap" target="_blank" rel="noopener noreferrer">Report a map issue</a></p>
  </div><aside className="map-results" aria-label="Map event list">{loading?<p role="status">Updating map results…</p>:<><p role="status">{data?.mapped_experience_count||0} experiences · {data?.marker_count||0} mapped locations · {data?.occurrences||0} available dates</p>
  {!!data?.excluded_map_group_keys?.length&&<p className="note">{data.excluded_map_group_keys.length} additional groups lack sufficient coordinate evidence for a map pin.</p>}
  {!data?.markers?.length&&<p>No known eligible experiences match this area and these filters. Your radius has not been expanded.</p>}
  <label className="map-location-picker">Inspect a location<select value={point?.key||''} onChange={e=>setSelected(e.target.value||null)}><option value="">Choose a marker or location</option>{(data?.markers||[]).map(p=><option key={p.key} value={p.key}>{p.experiences[0].venue||p.key} · {p.experiences.length} experiences</option>)}</select></label>
  {!loading&&experiences.length>0&&<section className="map-previews" aria-label="Experiences at selected marker"><div className="plan-day-heading"><h2>{experiences.length} experience{experiences.length===1?'':'s'} {point?'here':'in this area'}</h2>{point&&<button onClick={()=>setSelected(null)}>Show all map experiences</button>}</div><div className="map-preview-grid" ref={setScrollRoot}>{experiences.slice(0,visible).map(event=>{
   const p=event.performances.find(p=>p.id===event.saved_event_id)||event.performances[0];
   return <article key={event.key} className="map-preview" data-event-key={event.key}><EventMedia event={event} compact showVenuePhoto={venuePhotos.has(event.key)}/><span className="eyebrow">{event.category||'Experience'}</span><h3><button className="title-button" onClick={()=>onDetails(event.key)}>{event.title}</button></h3><p>{dateLabel(p)}</p><p>{event.venue||'Venue not supplied'}{event.city?' · '+event.city:''}</p><p className="summary">{event.description||'No description supplied; check the source.'}</p><button className="text-button" onClick={()=>onDetails(event.key)}>View {event.performances.length} available date{event.performances.length===1?'':'s'} / Details</button>{event.recommendation&&<p className="note">{event.recommendation.why.join('. ')}.</p>}
   <div className="plan-actions"><button disabled={busy===event.key} aria-pressed={Boolean(event.saved_event_id)} onClick={()=>onAction(event,event.saved_event_id?'unsave':'save',p.id)}><Icon name="bookmark" size={16}/>{event.saved_event_id?'Unsave':'Save'}</button><button disabled={busy===event.key} onClick={()=>onPlan({...event,selected_plan_event_id:p.id})}>Add to Plan</button><button disabled={busy===event.key} onClick={()=>onAction(event,'hide')}>Hide</button></div><a href={event.directions_url} target="_blank" rel="noopener noreferrer">Open in Google Maps ↗</a></article>;
  })}<div ref={mapSentinel} className="scroll-sentinel" aria-hidden="true"/>{visible<experiences.length?<button onClick={()=>setVisible(n=>n+12)}>Show more in this area</button>:<p className="note">All matching experiences shown.</p>}</div></section>}</>}
 </aside></div></section>;
}
