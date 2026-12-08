const assert=require('node:assert/strict'),core=require('../static/forecast-core.js');
const now=Date.parse('2026-11-27T12:00:00Z');
const input={eventId:'a',nowMs:now,ageSeconds:10,timerVerified:true,scoreValid:true,paused:false,period:3,periodCount:4,
  periodLengthSeconds:600,remainingSeconds:240,matchForecastReady:true,periodForecastReady:true,
  markets:[{target:'quarter',period:3,line:40.5,overOdds:1.9,underOdds:1.9,suspended:false}]};
const rank=patch=>core.rankLiveMatch({...input,...patch});
assert.equal(rank({}).tier,0,'both forecast blocks with verified fresh data are top-ranked');
assert.equal(rank({}).priority,false);
assert.equal(rank({paused:true}).tier,2,'pause follows open markets');
assert.equal(rank({remainingSeconds:0}).tier,2,'period end follows open markets');
assert.equal(rank({remainingSeconds:600}).tier,2,'period start is paused readiness');
assert.equal(rank({timerVerified:false}).tier,4,'unconfirmed timer is bottom tier');
assert.equal(rank({matchForecastReady:true,periodForecastReady:false}).tier,0,'open quarter market controls readiness');
assert.equal(rank({matchForecastReady:false,periodForecastReady:true}).tier,0,'open quarter market controls readiness');
assert.equal(rank({matchForecastReady:false,periodForecastReady:false}).tier,0,'sorting does not promote model confidence');
assert.equal(rank({remainingSeconds:420}).tier,1,'open market outside the time window');
assert.equal(rank({remainingSeconds:30}).tier,3,'last minute follows pauses');
assert.equal(rank({ageSeconds:91}).tier,4,'stale source is bottom tier');
assert.equal(rank({timerVerified:false,remainingSeconds:null}).tier,4,'missing clock value is bottom tier');
assert.equal(rank({scoreValid:false}).tier,4,'invalid score is bottom tier');
assert.equal(rank({periodCount:null}).tier,4,'unknown competition format is bottom tier');
assert.equal(rank({period:5}).tier,4,'period outside format is bottom tier');
assert.equal(rank({markets:[],estimates:[]}).tier,3,'missing market follows pauses');
assert.equal(rank({markets:[],estimates:[]}).probability,null,'unvalidated probabilities are not used for sorting');
const rows=[{id:'closed',tier:2,probability:.99},{id:'weak',tier:0,probability:.65},{id:'strong',tier:0,probability:.85},{id:'unknown',tier:1,probability:null}];
assert.deepEqual(rows.sort(core.compareLiveMatches).map(x=>x.id),['strong','weak','unknown','closed'],
  'readiness tier sorts first; probability does not reorder matches');
assert.equal(core.compareLiveMatches({id:'a',tier:0},{id:'b',tier:0}),-1,'stable ID tie prevents random order');
console.log('match order: open market windows / pauses / closing markets / missing-data tiers OK');
let probabilityState=core.stableLiveQueue([
  {id:'a',tier:0,probability:.60},{id:'b',tier:0,probability:.90}
],null,0);
assert.deepEqual(probabilityState.ids,['a','b'],'initial same-tier order is stable by ID, not probability');
probabilityState=core.stableLiveQueue([
  {id:'a',tier:0,probability:.40},{id:'b',tier:0,probability:.99}
],probabilityState,30000);
assert.deepEqual(probabilityState.ids,['a','b'],'probability changes never reshuffle matches');

const ranks=(ta,tb)=>[{id:'a',tier:ta,formatOrder:0},{id:'b',tier:tb,formatOrder:0}];
let state=core.stableLiveQueue(ranks(0,1),null,0);
assert.deepEqual(state.ids,['a','b']);
state=core.stableLiveQueue(ranks(0,0),state,10000);
assert.deepEqual(state.ids,['a','b'],'promotion is debounced');
assert.equal(state.items.b.tier,1);
state=core.stableLiveQueue(ranks(0,0),state,29999);
assert.equal(state.items.b.tier,1,'promotion waits for 20 continuous seconds');
state=core.stableLiveQueue(ranks(0,0),state,30000);
assert.equal(state.items.b.tier,0,'continuous readiness promotes after 20 seconds');
state=core.stableLiveQueue(ranks(0,2),state,31000);
assert.equal(state.items.b.tier,2,'loss of readiness demotes immediately');
state=core.stableLiveQueue(ranks(0,0),state,32000);
assert.equal(state.items.b.tier,2,'reopening is debounced');
state=core.stableLiveQueue(ranks(0,0),state,52000);
assert.equal(state.items.b.tier,0,'readiness must remain continuous before promotion');
state=core.stableLiveQueue([{id:'a',tier:0,formatOrder:0}],state,60000);
assert.deepEqual(state.ids,['a']);assert.equal(state.items.b,undefined,'removed events leave queue state');

// 2x20-minute games remain below four-quarter games, even when their readiness is better.
const formatRanks=[
 {id:'four-quarter',tier:2,formatOrder:0},
 {id:'two-halves',tier:0,formatOrder:1}
];
let formatState=core.stableLiveQueue(formatRanks,null,0);
assert.deepEqual(formatState.ids,['four-quarter','two-halves'],'format order overrides readiness tier');
formatState=core.stableLiveQueue([
 {id:'four-quarter',tier:0,formatOrder:0},
 {id:'two-halves',tier:2,formatOrder:1}
],formatState,50000);
assert.deepEqual(formatState.ids,['four-quarter','two-halves'],'format order persists when halves game demotes');
assert.equal(formatState.items['two-halves'].formatOrder,1);
formatState=core.stableLiveQueue([
 {id:'four-quarter',tier:2,formatOrder:0},
 {id:'two-halves',tier:0,formatOrder:1}
],formatState,100000);
assert.deepEqual(formatState.ids,['four-quarter','two-halves'],'halves game cannot jump to top when it reopens');
console.log('stable queue: debounced promotions, immediate demotions, removed IDs and 2x20 ordering OK');
