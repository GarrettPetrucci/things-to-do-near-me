import assert from 'node:assert/strict';
import test from 'node:test';
import {PAGE_SIZE,retainVisible,unifiedFeed} from './src/unifiedFeed.js';

const all={mode:'all',sort:'date'};
function event(key,title,starts_at,options={}){
 return {key,title,venue:'Fixture hall',distance:7,performances:[{id:key,starts_at,eligible:true}],...options};
}
const keys=items=>items.map(item=>item.key);

test('mixed dates use chronological instants and source-neutral ties',()=>{
 const a=event('local-a','Alpha','2027-02-08T17:00:00-05:00');
 const b=event('ticketmaster:b','Bravo','2027-02-08T22:00:00Z',{temporary:true});
 const c=event('local-c','Charlie','2027-02-08T20:30:00Z');
 const d=event('ticketmaster:d','Delta','2027-02-08T19:00:00-05:00',{temporary:true});
 assert.deepEqual(keys(unifiedFeed([a,c],[b,d],all).items),[c.key,a.key,b.key,d.key]);
});

test('all-day events sort from the start of their published local day',()=>{
 const dateOnly=event('local-day','All Day',null,{performances:[{start_date:'2027-02-08',time_zone:'America/New_York'}]});
 const late=event('ticketmaster:evening','Late on Feb 7','2027-02-08T04:30:00Z',{temporary:true});
 assert.deepEqual(keys(unifiedFeed([dateOnly],[late],all).items),[late.key,dateOnly.key]);
});

test('exact duplicates attach to local dates even beyond page one; ambiguous matches stay separate',()=>{
 const local=Array.from({length:PAGE_SIZE+3},(_,i)=>event('local-'+i,'Local '+i,`2027-02-${String(i+1).padStart(2,'0')}T22:00:00Z`));
 const later=local.at(-1);
 const duplicate={...later,key:'ticketmaster:dupe',temporary:true};
 const other={...duplicate,key:'ticketmaster:other',performances:[{starts_at:'2027-02-15T23:00:00Z'}]};
 const merged=unifiedFeed(local,[duplicate,other],all);
 assert.deepEqual(merged.extras.get(later.key),[duplicate]);
 assert(!keys(merged.items).includes(duplicate.key));
 assert(keys(merged.items).includes(other.key));
 assert.equal(unifiedFeed([...local,{...later,key:'second-local'}],[duplicate],all).confirmed,0);
});

test('relevance interleaves both sources and equal scores fall back to date',()=>{
 const choices=[event('local-a','Low','2027-02-08T22:00:00Z',{recommendation:{score:1}}),
  event('local-b','High','2027-02-10T22:00:00Z',{recommendation:{score:8}})];
 const live=[event('ticketmaster:a','Medium','2027-02-08T22:00:00Z',{temporary:true,recommendation:{score:4}}),
  event('ticketmaster:b','Low','2027-02-09T22:00:00Z',{temporary:true,recommendation:{score:1}})];
 assert.deepEqual(keys(unifiedFeed(choices,live,{mode:'for_you'}).items),['local-b','ticketmaster:a','local-a','ticketmaster:b']);
});

test('combined pagination preserves already exposed local cards after late insertion',()=>{
 const local=Array.from({length:30},(_,i)=>event('local-'+i,'Local '+i,`2027-03-${String(i+1).padStart(2,'0')}T22:00:00Z`));
 const live=[event('ticketmaster:early','Early','2027-02-28T22:00:00Z',{temporary:true})];
 const {items}=unifiedFeed(local,live,all);
 assert.equal(items.slice(0,PAGE_SIZE).length,PAGE_SIZE);
 const limit=retainVisible(items,local,PAGE_SIZE*2);
 assert.equal(limit,PAGE_SIZE*2+1);
 assert.equal(items[limit-1].key,local[PAGE_SIZE*2-1].key);
 assert.equal(items[limit].key,local[PAGE_SIZE*2].key);
});
