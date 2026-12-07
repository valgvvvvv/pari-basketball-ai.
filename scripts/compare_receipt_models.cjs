const fs=require('fs'),core=require('../static/forecast-core.js');
const rows=JSON.parse(fs.readFileSync(process.argv[2],'utf8')).rows.sort((a,b)=>a.sent_at-b.sent_at);
const seen=new Set(),samples=[];
for(const r of rows){const p=r.payload,s=p.signal,e=p.entry_state,t=r.result;
 const key=[p.event,s.target,s.period].join(':');if(seen.has(key))continue;seen.add(key);
 if(!e||s.target!=='quarter'||!['won','lost'].includes(t?.state)||!Array.isArray(e.period_scores)||t.evidence?.basis==='primary_threshold_crossed')continue;
 const pair=e.period_scores[s.period-1];if(!pair||!e.period_scores.slice(0,s.period).every(q=>Array.isArray(q)&&q.length===2&&q.every(Number.isFinite)))continue;
 const posterior=core.quarterPosterior({current:pair[0]+pair[1],elapsedSeconds:e.period_elapsed_seconds,periodLengthSeconds:e.period_length_seconds,completedQuarterTotals:e.period_scores.slice(0,s.period-1).map(q=>q[0]+q[1])});
 if(!posterior.ready)continue;
 const probs=[1,2,3].map(unit=>core.simulateQuarter({...posterior,scoringUnit:unit},[{line:s.line}])?.probabilities[0]?.pOver);
 if(probs.some(v=>!Number.isFinite(v)))continue;
 samples.push({event:p.event,at:r.sent_at,y:Number(t.total>s.line),probs,actual:t.total,center:posterior.projection});
}
const events=[...new Set(samples.map(s=>s.event))],cut=Math.floor(events.length*.65),train=new Set(events.slice(0,cut));
function metrics(rows,i){return {n:rows.length,games:new Set(rows.map(s=>s.event)).size,brier:rows.reduce((v,s)=>v+(s.probs[i]-s.y)**2,0)/rows.length,logloss:rows.reduce((v,s)=>v-Math.log(Math.max(1e-12,s.y?s.probs[i]:1-s.probs[i])),0)/rows.length,accuracy:rows.filter(s=>(s.probs[i]>=.5)===!!s.y).length/rows.length};}
console.log(JSON.stringify({limitation:'Selected delivered receipts, not an independent population. Split whole events in chronological order; no fitting.',samples:samples.length,variants:[1,2,3].map((unit,i)=>({unit,development:metrics(samples.filter(s=>train.has(s.event)),i),holdout:metrics(samples.filter(s=>!train.has(s.event)),i)}))},null,2));
