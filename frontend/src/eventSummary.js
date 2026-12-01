// Complete source sentences only. Full source text remains in Event Details.
export function eventSummary(event){
 if(!event.temporary&&event.experience_summary)return event.experience_summary;
 const text=String(event.description||'').replace(/<[^>]*>/g,' ').replace(/&nbsp;/gi,' ').replace(/&amp;/gi,'&').replace(/&quot;/gi,'"').replace(/&#39;/g,"'").replace(/\s+/g,' ').trim();
 const useful=text.replace(/^(?:buy tickets|learn more|click here|read more)[.!:\s-]*/i,'').trim();
 if(!useful||/^(?:check|visit) (?:the )?(?:event |official )?website/i.test(useful))return '';
 const sentences=typeof Intl.Segmenter==='function'?[...new Intl.Segmenter('en',{granularity:'sentence'}).segment(useful)].map(s=>s.segment.trim()):useful.match(/[^.!?]+[.!?]+(?:\s|$)/g)||[useful];
 const selected=[];let size=0;
 for(const sentence of sentences){if(selected.length===2||size+sentence.length>300)break;selected.push(sentence);size+=sentence.length+1;}
 // Advisories/restrictions must not disappear behind the normal sentence budget.
 const advisory=/\b(?:mature content|adults? only|ages? \d|must be \d|(?:18|21)\+|not suitable|closed on|will be closed|no children|age restriction)\b/i;
 for(const sentence of sentences){if(advisory.test(sentence)&&!selected.includes(sentence))selected.push(sentence);}
 return selected.filter(sentence=>!/(?:\.\.\.|\u2026)\s*$/.test(sentence)).join(' ');
}
