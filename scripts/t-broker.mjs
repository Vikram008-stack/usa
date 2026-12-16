import fs from "fs";
for (const l of fs.readFileSync(".env.local","utf8").split("\n")) { const i=l.indexOf("="); if(i>0) process.env[l.slice(0,i)]=l.slice(i+1).trim(); }
const H={"APCA-API-KEY-ID":process.env.ALPACA_API_KEY,"APCA-API-SECRET-KEY":process.env.ALPACA_SECRET_KEY};
const g=async u=>(await fetch(u,{headers:H})).json();
console.log(await g("https://paper-api.alpaca.markets/v2/calendar?start=2026-12-14&end=2026-12-18").then(x=>x.map(d=>d.date)));
const q=await g("https://data.alpaca.markets/v2/stocks/AAPL/quotes/latest?feed=iex");console.log("AAPL quote",q.quote.bp,q.quote.ap,q.quote.t);
const n=await g("https://data.alpaca.markets/v1beta1/news?limit=3&sort=desc");console.log(n.news.map(x=>[x.source,x.url.slice(0,60),x.symbols]));
