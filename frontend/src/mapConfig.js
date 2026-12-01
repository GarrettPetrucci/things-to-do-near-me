// Browser tile requests use ordinary HTTP caching and Referer headers; no proxy/prefetch/offline pack.
export function tileConfig(env=import.meta.env){
 const url=env.VITE_MAP_TILE_URL||'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
 const custom=Boolean(env.VITE_MAP_TILE_URL);
 if(!/^https:\/\//.test(url)||!['{z}','{x}','{y}'].every(k=>url.includes(k)))throw new Error('Map tiles require an HTTPS {z}/{x}/{y} URL.');
 if(custom&&!env.VITE_MAP_ATTRIBUTION)throw new Error('Supply attribution for the configured tile provider.');
 return {url,attribution:env.VITE_MAP_ATTRIBUTION||'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  enabled:env.VITE_MAP_TILES_ENABLED!=='false',maxZoom:19};
}
