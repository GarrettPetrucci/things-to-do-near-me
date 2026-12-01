import React from 'react';

// Capture the visible card before React moves keyed nodes into the combined order.
export default class DiscoverGrid extends React.Component {
 grid=React.createRef();

 getSnapshotBeforeUpdate(previous){
  const {feedKey,live,visibleKeys}=this.props;
  if(feedKey!==previous.feedKey||live===previous.live||!window.scrollY)return null;
  for(const card of this.grid.current.children){
   const key=card.dataset.eventKey||card.dataset.liveKey;
   if(!visibleKeys.has(key))continue;
   const {top,bottom}=card.getBoundingClientRect();
   if(bottom>0&&top<window.innerHeight)return {card,top};
  }
  return null;
 }

 componentDidUpdate(_previous,_state,anchor){
  if(anchor?.card.isConnected){
   const delta=anchor.card.getBoundingClientRect().top-anchor.top;
   if(delta)window.scrollBy({top:delta,behavior:'instant'});
  }
 }

 render(){
  const {screen,loading,children}=this.props;
  return <section ref={this.grid} className="grid" aria-label={screen+' events'} aria-busy={loading}>{children}</section>;
 }
}
