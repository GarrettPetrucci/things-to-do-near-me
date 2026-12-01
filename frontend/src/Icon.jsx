import React from 'react';

const paths={
 discover:'m12 3 3 6 6 3-6 3-3 6-3-6-6-3 6-3Z',
 bookmark:'M6 4h12v17l-6-4-6 4V4Z',
 calendar:'M5 5h14v15H5V5ZM8 3v4m8-4v4M5 10h14',
 pin:'M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 1 1 14 0ZM15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
 user:'M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21v-2a8 8 0 0 1 16 0v2',
 search:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 6 6',
 filters:'M4 7h16M4 17h16M8 4v6m8 4v6',
 map:'m3 5 6-2 6 2 6-2v16l-6 2-6-2-6 2V5Zm6-2v16m6-14v16',
 list:'M9 5h12M9 12h12M9 19h12M3 5h1m-1 7h1m-1 7h1',
 close:'m6 6 12 12M6 18 18 6',
 arrow:'M5 12h14m-6-6 6 6-6 6',
 music:'M9 18V5l11-2v13M9 8l11-2M9 18c0 4-6 4-6 1s6-4 6-1Zm11-2c0 4-6 4-6 1s6-4 6-1Z',
 workshop:'m15 4 5 5M4 20l4-1L21 6l-3-3L5 16l-1 4Z',
 culture:'m3 8 9-5 9 5H3Zm2 3v7m7-7v7m7-7v7M3 21h18',
 seasonal:'M12 3v18M3 12h18M5 5l14 14M5 19 19 5',
 comedy:'M4 4c5 3 11 3 16 0v9c0 5-8 9-8 9s-8-4-8-9V4Zm4 6h1m6 0h1m-8 4c2 3 6 3 8 0',
 stage:'M3 4h18M4 4v15m16-15v15M3 20h18M5 5c0 6 2 9 5 10H5m14-10c0 6-2 9-5 10h5',
 dining:'M5 3v6a3 3 0 0 0 6 0V3M8 3v18M19 3c-2 2-4 5-4 9h4m0-9v18',
 market:'M3 9l2-5h14l2 5M3 9v2a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0V9H3Zm2 5v6h14v-6M10 20v-4h4v4',
 nature:'m2 19 7-11 5 8 3-5 5 8H2ZM17 7a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z'
};

export default function Icon({name,size=20,...props}){return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false" {...props}><path d={paths[name]||paths.discover}/></svg>;}
