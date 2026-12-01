import React,{useState} from 'react';
import CategoryArtwork from './CategoryArtwork.jsx';

function allowed(image){try{return image?.status==='verified'&&['http:','https:'].includes(new URL(image.url).protocol);}catch{return false;}}
export function venuePhotoKeys(events){const seen=new Set(),keys=new Set();for(const event of events){const im=event.image;if(allowed(im)&&im.type==='venue_photo'&&!seen.has(im.url)){seen.add(im.url);keys.add(event.key);}}return keys;}
export function imageFit(image,dimensions){
 if(['poster','portrait'].includes(image?.kind))return 'contain';
 if(['venue_photo','performer_photo','experience_photo'].includes(image?.type)||image?.display_mode==='cover')return 'cover';
 return dimensions?.width>dimensions?.height?'cover':'contain';
}
export default function EventMedia({event,compact=false,detail=false,onOpen,showVenuePhoto=true}){
 const image=event.image;const [failed,setFailed]=useState(null),[dimensions,setDimensions]=useState(null);
 const repeatedVenue=allowed(image)&&image.type==='venue_photo'&&!showVenuePhoto&&!detail;
 const show=allowed(image)&&!repeatedVenue&&failed!==image.url;
 const fit=imageFit(image,dimensions?.url===image?.url?dimensions:null);
 const classes='event-media '+(compact?'compact ':'')+(detail?'detail ':'')+(show?'with-image':'media-placeholder');
 const label=image?.type==='venue_photo'?'Venue photo · Not the performance':image?.type==='experience_photo'?'Experience photo':image?.type==='performer_photo'?'Performer photo - not this performance':'Event artwork';
 return <figure className={classes}><div className="media-visual">{show?<img src={image.url} alt={image.alt||event.title} loading="lazy" decoding="async" referrerPolicy="strict-origin-when-cross-origin" style={{objectFit:fit}} onLoad={e=>setDimensions({url:image.url,width:e.currentTarget.naturalWidth,height:e.currentTarget.naturalHeight})} onError={()=>setFailed(image.url)}/>:<CategoryArtwork category={event.category} repeatedVenue={repeatedVenue}/>}{onOpen&&<button className="media-open" aria-label={'View '+event.title} onClick={onOpen}/>}</div>{show&&<figcaption><strong>{label}</strong><details><summary>Image credit & license</summary>{image.title&&<span className="photo-title">{image.title}</span>}<span>{image.creator||image.attribution}{image.license_url&&/^https?:\/\//.test(image.license_url)&&<> · <a href={image.license_url} target="_blank" rel="noopener noreferrer">{image.license||'License'}</a></>}{image.changes&&<> · Source file: {image.changes}</>}{fit==='cover'&&<> · Display crop to fit</>}{image.source_url&&/^https?:\/\//.test(image.source_url)&&<> · <a href={image.source_url} target="_blank" rel="noopener noreferrer">Image source</a></>}</span></details></figcaption>}</figure>;
}
