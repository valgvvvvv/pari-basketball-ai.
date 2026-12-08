const assert=require('node:assert/strict');
const core=require('../static/forecast-core.js');
const base={ready:true,current:10,elapsedSeconds:300,remainingMinutes:5,alpha:5,beta:5,
  expectedRemaining:5,meanUncertaintyVariance:5,meanUncertaintySd:Math.sqrt(5),method:'fixture'};
const history={...base,alpha:90,beta:5,expectedRemaining:90};
const lines=[{line:20.5},{line:20},{line:100}];
const original=core.simulateQuarter(base,lines);
const mixed=core.combineQuarterDistributions({posterior:base,historyPosterior:history,possessionProjection:100,lines});
assert.equal(mixed.ensemble.active,true);
assert.equal(mixed.ensemble.weightsFitted,false);
assert.equal(mixed.ensemble.independentModels,false);
assert.ok(Math.abs(mixed.projection-(15+100+100)/3)<1e-8,'exact mixture mean');
assert.ok(original.probabilities[0].pUnder>original.probabilities[0].pOver);
assert.ok(mixed.probabilities[0].pOver>mixed.probabilities[0].pUnder,'available components can reverse the final direction');
assert.ok(Math.abs(mixed.probabilities[0].pOver-original.probabilities[0].pOver)>.2,'headline probability must actually change');
for(const r of mixed.probabilities){
 assert.ok(Math.abs(r.pOver+r.pUnder+r.pPush-1)<1e-10);
 assert.ok([r.pOver,r.pUnder,r.pPush].every(p=>p>=0&&p<=1));
}
assert.ok(mixed.probabilities[1].pPush>0,'integer totals retain push probability');
assert.ok(mixed.low95<=mixed.low80&&mixed.high80<=mixed.high95);
assert.ok(mixed.variance>original.variance,'disagreement adds between-component variance');
const fallback=core.combineQuarterDistributions({posterior:base,lines});
assert.equal(fallback.ensemble.active,false);
assert.ok(Math.abs(fallback.projection-15)<1e-8);
assert.ok(Math.abs(fallback.probabilities[0].pOver-original.probabilities[0].pOver)<1e-10);
const wrongScope=core.combineQuarterDistributions({posterior:base,historyPosterior:{...history,current:11},lines});
assert.equal(wrongScope.ensemble.components.length,1);
assert.ok(wrongScope.ensemble.excluded.includes('history_horizon_mismatch'));
const two=core.combineQuarterDistributions({posterior:base,possessionProjection:100,lines});
assert.equal(two.ensemble.components.length,2);
assert.ok(two.ensemble.components.every(c=>c.weight===.5),'missing history redistributes weight across remaining models');
assert.ok(Math.abs(two.projection-(15+100)/2)<1e-8);
const learned={status:'shadow',quality_gate:'passed',center:30,residual_sample:[-1,0,1],
 state:{current:10,period_elapsed:300,remaining:300}};
const four=core.combineQuarterDistributions({posterior:base,historyPosterior:history,possessionProjection:100,
 learned,snapshotTimeMs:1000,learnedSnapshotTimeMs:1000,lines});
assert.equal(four.ensemble.components.length,4);
assert.ok(four.ensemble.components.every(c=>c.weight===.25));
assert.ok(Math.abs(four.projection-(15+100+100+30)/4)<1e-8);
const staleLearned=core.combineQuarterDistributions({posterior:base,learned,snapshotTimeMs:1000,learnedSnapshotTimeMs:999,lines});
assert.equal(staleLearned.ensemble.components.length,1);
const regime=core.combineQuarterDistributions({posterior:base,historyPosterior:history,lines,
 regime:{available:true,candidate:true,recentRate:3,previousRate:1}});
assert.equal(regime.ensemble.components.find(c=>c.family==='tempo').weight,.5,'trajectory scenarios cannot outvote another family');
assert.equal(regime.ensemble.components.find(c=>c.family==='tempo').scenarios,3);
assert.equal(core.combineQuarterDistributions({posterior:{...base,alpha:NaN},lines}),null);
console.log('Distribution pool: changed direction/probability, arithmetic, horizon, pushes, missing families, disagreement and scenario weights OK');
