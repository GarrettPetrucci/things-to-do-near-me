import React from 'react';

export default class MapBoundary extends React.Component{
 state={error:null,attempt:0};
 static getDerivedStateFromError(error){return {error:error.message||'The map could not initialize.'};}
 componentDidCatch(error){console.error('Discover map failed:',error);}
 render(){
  if(this.state.error)return <section className="map-warning" role="alert"><h2>Map unavailable</h2><p>The map could not start. Your filters, saved events and plans are still available.</p><p className="note">{this.state.error}</p><div className="plan-actions"><button onClick={()=>this.setState(s=>({error:null,attempt:s.attempt+1}))}>Try map again</button><button onClick={this.props.onList}>Switch to List</button></div></section>;
  return <React.Fragment key={this.state.attempt}>{this.props.children}</React.Fragment>;
 }
}
