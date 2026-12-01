import React from 'react';
import Icon from './Icon.jsx';
import './categoryArtwork.css';

const themes = [
 {name:'music', icon:'music', categories:['concert', 'concerts', 'music']},
 {name:'comedy', icon:'comedy', categories:['comedy']},
 {name:'theater', icon:'stage', categories:['theater', 'theatre', 'musical', 'dance', 'performing arts']},
 {name:'exhibition', icon:'culture', categories:['exhibition', 'exhibit', 'museum', 'cultural', 'arts', 'art']},
 {name:'food', icon:'dining', categories:['food', 'drink', 'food and drink', 'dining', 'tasting', 'wine', 'beer']},
 {name:'festival', icon:'market', categories:['festival', 'market', 'fair']},
 {name:'seasonal', icon:'seasonal', categories:['family', 'seasonal', 'holiday']},
 {name:'workshop', icon:'workshop', categories:['class', 'classes', 'workshop', 'workshops', 'learning', 'education']},
 {name:'outdoor', icon:'nature', categories:['outdoor', 'outdoors', 'nature', 'hiking', 'parks']},
];

export default function CategoryArtwork({category, repeatedVenue}){
 const normalized = String(category ?? '').trim().toLowerCase().replace(/[_-]+/g, ' ').replace(/\s*&\s*/g, ' and ');
 const theme = themes.find(({categories}) => categories.includes(normalized));
 return <div className="category-artwork" data-theme={theme?.name ?? 'general'}>
  <span className="category-artwork-mark" aria-hidden="true">
   <Icon name={theme?.icon ?? 'discover'}/>
  </span>
  <span className="category-artwork-caption">
   <span>Category illustration</span>
   {repeatedVenue && <span>Venue photo in Details</span>}
  </span>
 </div>;
}
