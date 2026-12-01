import {useEffect,useRef} from 'react';

export default function useLoadMore(callback,enabled,revision,root=null){
 const sentinel=useRef(null),latest=useRef(callback);latest.current=callback;
 useEffect(()=>{
  if(!enabled||!sentinel.current||typeof IntersectionObserver==='undefined')return;
  let triggered=false;
  const observer=new IntersectionObserver(entries=>{if(!triggered&&entries.some(e=>e.isIntersecting)){triggered=true;latest.current();}},{root,rootMargin:'240px',threshold:0});
  observer.observe(sentinel.current);return()=>observer.disconnect();
 },[enabled,revision,root]);
 return sentinel;
}
