const assert=require('node:assert/strict');
const core=require('../static/forecast-core.js');
const at=Date.parse('2026-11-21T10:00:00Z');
const market={rulesConfirmed:true,ruleSource:'captured-official-rule',includesOvertime:false,
  pricesVerified:true,overOdds:1.8,underOdds:2.05,quotedAtUtc:new Date(at).toISOString(),suspended:false};
const row={line:160.5,pOver:.75,pUnder:.25,pPush:0,market};
const input={nowMs:at,ageSeconds:0,period:4,elapsedSeconds:120,periodLengthSeconds:600,
  timerVerified:true,scoreValid:true,clockValid:true,statisticsReady:true,match:{ready:true,current:130,probabilities:[row]}};
const decision=(patch={})=>core.evaluateSignals({...input,match:{...input.match,probabilities:[{...row,market:{...market,...patch}}]}})[0];
assert.equal(decision().status,'research');
assert.equal(decision().priority,false);
assert.equal(decision().confidenceProbability,null,'uncalibrated probability is not confidence');
assert.equal(decision().statisticsUsed,false,'available boxscore is not proof of numeric use');
assert.equal(decision().evidence.statisticsAvailable,true);
const possessionDecision=core.evaluateSignals({...input,match:{...input.match,model:'possession_shotmix'}})[0];
assert.equal(possessionDecision.statisticsUsed,true);
assert.equal(possessionDecision.confidenceProbability,null,'possessions alone do not calibrate probability');
const confirmedInput={...input,period:3,elapsedSeconds:360,match:null,quarter:{ready:true,current:20,model:'gamma_poisson',
  confirmationProjection:170,historicalProjection:168,probabilities:[{...row,robustness:{available:true,directionStable:true}}]}};
const checked=core.evaluateSignals(confirmedInput)[0];
assert.equal(checked.analysisConfirmed,true);
assert.equal(checked.probability,.75,'agreement does not invent a probability uplift');
assert.equal(checked.confirmations.independent,false,'shared inputs are not independent models');
const contradicted=core.evaluateSignals({...confirmedInput,quarter:{...confirmedInput.quarter,confirmationProjection:150}})[0];
assert.equal(contradicted.analysisConfirmed,false);
assert.equal(contradicted.confirmations.possessions.agrees,false);
assert.equal(core.evaluateSignals({...confirmedInput,statisticsReady:false})[0].analysisConfirmed,false);
assert.deepEqual(decision().reasonCodes,['calibration','validation']);
assert.ok(Math.abs(decision().comparison.modelExpectedReturn-.35)<1e-12);
assert.ok(Math.abs(decision().comparison.noVigOver+decision().comparison.noVigUnder-1)<1e-12);
assert.ok(decision({includesOvertime:true}).reasonCodes.includes('overtime'));
assert.equal(decision({includesOvertime:true}).status,'shadow');
for(const patch of [{rulesConfirmed:false},{ruleSource:''},{includesOvertime:null}])assert.ok(decision(patch).reasonCodes.includes('rules'));
for(const patch of [{pricesVerified:false},{overOdds:1},{underOdds:null}])assert.ok(decision(patch).reasonCodes.includes('prices'));
for(const patch of [{quotedAtUtc:null},{quotedAtUtc:new Date(at-91000).toISOString()},{quotedAtUtc:new Date(at+1000).toISOString()}])assert.ok(decision(patch).reasonCodes.includes('quote'));
assert.ok(decision({overOdds:1.2}).reasonCodes.includes('edge'),'high probability with a bad price is not value');
assert.equal(core.marketComparison({pOver:.5,pUnder:.4,pPush:.1},{...market,overOdds:1.8}).modelExpectedReturn,0,'push is not a loss');
for(const patch of [{period:3}])assert.ok(core.evaluateSignals({...input,...patch})[0].reasonCodes.includes('window'));
assert.ok(!decision().reasonCodes.includes('window'),'match total is permitted in Q4');
const quarterInput={...input,match:null,quarter:{ready:true,current:20,probabilities:[row]}};
for(const elapsedSeconds of [239,481])assert.ok(core.evaluateSignals({...quarterInput,elapsedSeconds})[0].reasonCodes.includes('window'));
for(const elapsedSeconds of [240,480])assert.ok(!core.evaluateSignals({...quarterInput,elapsedSeconds})[0].reasonCodes.includes('window'));
assert.equal(core.evaluateSignals({...input,periodCount:2,periodLengthSeconds:1200,period:2,elapsedSeconds:800,match:null,half:{ready:true,current:30,probabilities:[row]}})[0].target,'half','half model remains available for analysis; Telegram policy blocks delivery');
const stableRobustness={available:true,variantCount:3,directionStable:true,probabilityMin:.68,probabilityMax:.77};
const evaluated=decision();
const watched={...evaluated,robustness:stableRobustness};
assert.equal(core.selectResearchCandidates([watched]).length,1);
assert.equal(core.selectResearchCandidates([watched])[0].priority,false);
assert.equal(core.selectResearchCandidates([{...watched,reasonCodes:[...watched.reasonCodes,'prices','rules']}])[0].marketReady,false);
for(const reason of ['data','window','preliminary'])assert.equal(core.selectResearchCandidates([{...watched,reasonCodes:[reason]}]).length,0);
for(const robustness of [null,{...stableRobustness,available:false},{...stableRobustness,directionStable:false},{...stableRobustness,probabilityMin:.649}])
  assert.equal(core.selectResearchCandidates([{...watched,robustness}]).length,0);
assert.equal(core.selectResearchCandidates([{...watched,line:140.5}, {...watched,line:160.5,robustness:{...stableRobustness,probabilityMin:.51}}, {...watched,line:180.5}]).length,0,'no cherry-picking an easier alternative line');
assert.equal(core.selectResearchCandidates([{...watched,comparison:{...watched.comparison,odds:1.4}}]).length,0,'all sensitivity cases must have positive modeled return when prices are known');
const prior=core.quarterPosterior({current:10,elapsedSeconds:300,periodLengthSeconds:600,completedQuarterTotals:[50,50]});
const base=core.simulateQuarter(prior,[{line:30.5}]);
const variants=core.quarterSensitivity(prior,[{line:30.5}]).filter(x=>x.name!=='Вся история матча');
const sensitivity=core.assessSensitivity(base.probabilities,variants)[0].robustness;
assert.equal(sensitivity.available,true);
assert.equal(sensitivity.directionStable,false,'current low tempo can disagree with the full historical prior');
assert.equal(core.selectResearchCandidates([{...watched,robustness:sensitivity}]).length,0);
assert.equal(core.summarizeSignals([watched]).reasons.find(x=>x.code==='calibration').lines,1);
console.log('research sensitivity regressions: OK');
assert.equal(decision({includesOvertime:true}).comparison,null,'regulation probabilities must not imply EV against an overtime market');
assert.ok(!decision({includesOvertime:true}).reasonCodes.includes('prices'),'a target mismatch is not missing prices');

assert.ok(decision({suspended:true}).reasonCodes.includes("suspended"));
assert.ok(!decision({suspended:true}).reasonCodes.includes("quote"));
assert.equal(core.selectResearchCandidates([{...watched,reasonCodes:["suspended"]}]).length,0);
const auditCases=require('./audited-quarter-signals.json');
for(const scoringUnit of [1,2,3]){
  const p=core.quarterPosterior({current:17,elapsedSeconds:433,periodLengthSeconds:600,completedQuarterTotals:[31]});
  const tested={...p,scoringUnit};
  const sim=core.simulateQuarter(tested,Array.from({length:400},(_,k)=>({line:p.current+k+.5})));
  let previous=0,mean=0,square=0;
  sim.probabilities.forEach((r,k)=>{const mass=r.pUnder-previous;previous=r.pUnder;mean+=k*mass;square+=k*k*mass;});
  assert.ok(Math.abs(mean-p.expectedRemaining)<1e-7,'marked scoring preserves the expected points');
  assert.ok(Math.abs(square-mean*mean-sim.variance)<1e-6,'predictive PMF and reported variance agree');
  assert.ok(Math.abs(sim.variance-(scoringUnit*p.expectedRemaining+p.meanUncertaintyVariance))<1e-10);
}
assert.equal(core.simulateQuarter({...prior,scoringUnit:4},[]),null);
for(const fixture of auditCases){
 const p=core.quarterPosterior(fixture.input),lines=[{line:fixture.line}],sim=core.simulateQuarter(p,lines);
 const variants=core.quarterSensitivity(p,lines),r=core.assessSensitivity(sim.probabilities,variants)[0].robustness;
 assert.equal(r.calibrated,false);assert.equal(r.independentModels,false);
 assert.ok(r.probabilityMin<=fixture.oldScenarioMinimum+.00051,'risk scenarios must not silently reproduce the audited extreme confidence');
 assert.ok(variants.some(v=>v.name==='Серии по 3 очка'));
 assert.ok(variants.every(v=>v.interval95[0]<=v.interval95[1]));
 assert.ok(!variants.some(v=>v.name==='Вся история матча'),'the base calculation is not an additional model vote');
 // actual_total is retained for evaluation only; never passed to any forecast.
}
console.log('marked scoring distribution and 14 audited snapshot regressions: OK');

const missingSummary=core.summarizeSignals([{reasonCodes:['context'],statisticsMissing:['turnovers','turnovers']},{reasonCodes:['context'],statisticsMissing:['team_fouls']}]);
assert.deepEqual(missingSummary.missingStatistics,[{metric:'turnovers',lines:1},{metric:'team_fouls',lines:1}]);

// Missing auxiliary box score does not erase a valid score/clock calculation.
const scored=core.evaluateSignals({...input,statisticsReady:false,statisticsMissing:['field_goals_attempted','team_fouls']});
assert.ok(scored.length>0);assert.ok(scored.every(r=>r.calculationAvailable===true));
assert.ok(scored.every(r=>r.priority===false&&r.calibrated===false));
assert.ok(scored.every(r=>r.reasonCodes.includes('context')&&r.reasonCodes.includes('calibration')));
const previews=core.selectCalculatedDirections(scored);
assert.ok(previews.length>0);assert.ok(previews.every(r=>r.role==='model_calculation'&&!r.priority));
assert.equal(core.summarizeSignals(scored).calculationReadyLines,scored.length);
for(const code of ['data','rules','overtime','prices','quote','suspended','preliminary']){
 assert.equal(core.selectCalculatedDirections([{...scored[0],reasonCodes:[code]}]).length,0,code);
}
assert.equal(core.selectCalculatedDirections([{...scored[0],calculationAvailable:false}]).length,0);
const central=[20.5,30.5,40.5].map((line,i)=>({...scored[0],line,reasonCodes:['context'],probability:[.99,.7,.98][i]}));
assert.equal(core.selectCalculatedDirections(central)[0].line,30.5,'central line chosen before model probability');
console.log('actual calculation readiness stays separate from confidence admission: OK');
