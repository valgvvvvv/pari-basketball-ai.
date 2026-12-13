(function(root,factory){
  const api=factory();
  if(typeof module!=="undefined"&&module.exports)module.exports=api;
  if(root)root.PARIForecastCore=api;
})(typeof globalThis!=="undefined"?globalThis:null,function(){
  "use strict";
  function historicalPeriodContext(event,period){
    const no=reason=>({ready:false,reason,calibrated:false});
    const h=event?.team_history,count=event?.period_count,length=event?.period_length_seconds,start=event?.start_time;
    if(h?.source!=='PARI-SSIS'||!h.competition_id||!h.season_id||h.teams?.length!==2)return no('нет подтверждённой истории турнира и сезона');
    if(![2,4].includes(count)||!Number.isFinite(length)||length<=0||!Number.isFinite(start)||!Number.isInteger(period)||period<1||period>count)return no('не подтверждён формат или момент матча');
    const stages=count===4?['22','23','24','25']:['46','47'];
    const other=count===4?['46','47']:['22','23','24','25'];
    const samples=[];
    for(const team of h.teams){
      const selected=[],seen=new Set();
      for(const game of (team.games||[]).slice().sort((a,b)=>b.start_time-a.start_time)){
        if(selected.length>=10)break;
        if(!game.event_iid||seen.has(String(game.event_iid))||!Number.isFinite(game.start_time)||game.start_time>=start||
           game.competition_id!==h.competition_id||game.season_id!==h.season_id||game.participants?.length!==2||
           !game.participants.some(p=>String(p.id)===String(team.participant_id)))continue;
        const totals=[],codes=[];let valid=true;
        for(const participant of game.participants){
          const stats=new Map();
          for(const row of participant.stats||[]){const key=String(row.kind)+':'+String(row.stage||'');
            if(stats.has(key)&&stats.get(key)!==String(row.value)){valid=false;break;}
            stats.set(key,String(row.value));}
          if(!valid||other.some(s=>stats.has('30:'+s))){valid=false;break;}
          const number=key=>{const value=stats.get(key);return value!=null&&value.trim()!==''&&Number.isInteger(Number(value))&&Number(value)>=0?Number(value):null;};
          const points=stages.map(s=>number('30:'+s)),full=number('30:');
          if(points.some(v=>v==null)||full==null||points.reduce((a,b)=>a+b,0)>full){valid=false;break;}
          totals.push(points[period-1]);codes.push(stats.get('1:'));
        }
        if(!valid||!codes.every(v=>['1','2','3'].includes(v)))continue;
        selected.push({eventId:String(game.event_iid),total:totals[0]+totals[1]});seen.add(String(game.event_iid));
      }
      if(selected.length<3)return no('нужно минимум три совместимых прошлых матча каждой команды');
      samples.push(selected);
    }
    const weighted=new Map();
    for(const team of samples)for(const sample of team){
      const old=weighted.get(sample.eventId);
      if(old&&old.total!==sample.total)return no('противоречивый итог одной исторической игры');
      weighted.set(sample.eventId,{total:sample.total,weight:(old?.weight||0)+.5/team.length});
    }
    const observations=[...weighted.values()],mean=observations.reduce((s,r)=>s+r.weight*r.total,0);
    if(!(mean>0))return no('нет положительного исторического ориентира');
    const sumSquares=observations.reduce((s,r)=>s+r.weight*r.weight,0);
    const variance=observations.reduce((s,r)=>s+r.weight*(r.total-mean)**2,0)/Math.max(1e-9,1-sumSquares);
    // Moment-matched Gamma prior, capped at one observed period's exposure.
    // Sparse history cannot act like dozens of independent model votes.
    const alpha=Math.min(mean,mean*mean/Math.max(mean,variance-mean)),beta=alpha*(length/60)/mean;
    return {ready:true,policy:'pari-compatible-period-moments-v1',alpha,beta,mean,variance,
      samples:samples.map(s=>s.length),uniqueGames:weighted.size,competitionId:h.competition_id,seasonId:h.season_id,
      period,periodCount:count,periodLengthSeconds:length,calibrated:false,status:'shadow',
      limitation:'Historical scoring context; opponent strength and lineup transfer not validated'};
  }
  function quarterPosterior(input){
    const count=x=>x!=null&&typeof x!=="boolean"&&String(x).trim()!==""&&Number.isInteger(Number(x))&&Number(x)>=0;
    const seconds=x=>x!=null&&typeof x!=="boolean"&&String(x).trim()!==""&&Number.isFinite(Number(x));
    const priorRows=input.completedQuarterTotals??[];
    if(!count(input.current)||!seconds(input.elapsedSeconds)||!seconds(input.periodLengthSeconds)||
       !Array.isArray(priorRows)||!priorRows.every(count))return {ready:false,reason:"неполный или некорректный счёт/экспозиция"};
    const aggregateProvided=input.priorPoints!=null||input.priorExposureSeconds!=null;
    if(aggregateProvided&&(!count(input.priorPoints)||!seconds(input.priorExposureSeconds)||Number(input.priorExposureSeconds)<=0||priorRows.length))
      return {ready:false,reason:"некорректный исторический ориентир"};
    if(input.priorQuarterCount!=null&&(!count(input.priorQuarterCount)||Number(input.priorQuarterCount)<1))
      return {ready:false,reason:"некорректное число завершённых периодов"};
    const current=Number(input.current),elapsedSeconds=Number(input.elapsedSeconds),periodLengthSeconds=Number(input.periodLengthSeconds);
    const completed=priorRows.map(Number);
    const aggregatePriorPoints=Number(input.priorPoints),aggregatePriorExposureSeconds=Number(input.priorExposureSeconds);
    const hasAggregatePrior=aggregateProvided&&Number.isFinite(aggregatePriorPoints)&&aggregatePriorPoints>=0&&
      Number.isFinite(aggregatePriorExposureSeconds)&&aggregatePriorExposureSeconds>0;
    if(!Number.isFinite(current)||current<0||!Number.isFinite(elapsedSeconds)||!Number.isFinite(periodLengthSeconds)||
       periodLengthSeconds<300||periodLengthSeconds>1200||elapsedSeconds<0||elapsedSeconds>periodLengthSeconds)
      return {ready:false,reason:"некорректный счёт или таймер"};
    const history=input.historyPrior;
    const historyReady=history?.ready===true&&history.policy==='pari-compatible-period-moments-v1'&&
      Number.isFinite(history.alpha)&&history.alpha>0&&Number.isFinite(history.beta)&&history.beta>0&&history.periodLengthSeconds===periodLengthSeconds;
    if(history!=null&&!historyReady)return {ready:false,reason:'исторический prior не прошёл проверку'};
    if(elapsedSeconds<180&&completed.length===0&&!hasAggregatePrior&&!historyReady)
      return {ready:false,reason:"первые 3 минуты без исторического ориентира — недостаточно данных"};
    const periodMinutes=periodLengthSeconds/60,elapsedMinutes=elapsedSeconds/60,remainingMinutes=(periodLengthSeconds-elapsedSeconds)/60;
    // Jeffreys Gamma(1/2, 0) prior; completed quarters contribute observed points
    // and their exact playing-time exposure. Current-quarter points/time update it.
    const completedPoints=hasAggregatePrior?aggregatePriorPoints:completed.reduce((sum,x)=>sum+x,0);
    const priorAlpha=0.5+completedPoints+(historyReady?history.alpha:0);
    const priorExposure=(hasAggregatePrior?aggregatePriorExposureSeconds/60:completed.length*periodMinutes)+(historyReady?history.beta:0);
    const priorQuarterCount=Number.isInteger(Number(input.priorQuarterCount))?Number(input.priorQuarterCount):completed.length;
    const alpha=priorAlpha+current,beta=priorExposure+elapsedMinutes;
    if(!(alpha>0)||!(beta>0))return {ready:false,reason:"недостаточная экспозиция для оценки темпа"};
    const expectedRemaining=alpha/beta*remainingMinutes;
    const meanUncertaintyVariance=(expectedRemaining*expectedRemaining)/alpha;
    const meanUncertaintySd=Math.sqrt(meanUncertaintyVariance);
    const varianceRemaining=expectedRemaining+meanUncertaintyVariance;
    const priorMean=completed.length?completed.reduce((sum,x)=>sum+x,0)/completed.length:null;
    return {ready:true,current,elapsedSeconds,remainingSeconds:periodLengthSeconds-elapsedSeconds,
      alpha,beta,remainingMinutes,expectedRemaining,varianceRemaining,meanUncertaintyVariance,meanUncertaintySd,
      projection:current+expectedRemaining,priorQuarterCount,priorQuarterMean:priorMean,historyPrior:historyReady?history:null,
      priorAlpha,priorExposure,completedPoints,completedQuarterTotals:completed.slice(),priorIsAggregate:hasAggregatePrior,periodMinutes,
      quality:priorQuarterCount>=2&&elapsedSeconds>=180?"ограниченная · prior по сумме завершённых периодов":
        priorQuarterCount===1?"низкая · prior по одному периоду":"низкая · недостаточно истории",
      method:"Gamma-Poisson posterior predictive · Jeffreys prior"};
  }
  function scoringMarkContext(rows,current,period){
    const keys=['free_throws_made','two_pointers_made','three_pointers_made'],found={};
    for(const row of rows||[]){
      if(row.calculation_eligible!==true||Number(row.period)!==period||!keys.includes(row.metric_key))continue;
      const pair=[row.home,row.away];
      if(!pair.every(v=>v!=null&&v!==''&&typeof v!=='boolean'&&Number.isInteger(Number(v))&&Number(v)>=0))continue;
      const value=pair.map(Number).join(':');
      if(found[row.metric_key]!=null&&found[row.metric_key]!==value)return {ready:false,reason:'conflicting_scoring_marks'};
      found[row.metric_key]=value;
    }
    if(!keys.every(k=>found[k]!=null))return {ready:false,reason:'period_made_shots_missing'};
    const counts=keys.map(k=>found[k].split(':').reduce((s,v)=>s+Number(v),0));
    const points=counts.reduce((s,n,i)=>s+n*(i+1),0),events=counts.reduce((s,n)=>s+n,0);
    if(points!==current||!events)return {ready:false,reason:'scoring_marks_score_mismatch'};
    // Jeffreys categorical prior retains a possible future free throw even if
    // none has yet been made. Observations must reconcile the exact period.
    return {ready:true,counts,events,points,marks:counts.map(n=>(n+.5)/(events+1.5)),
      policy:'verified-period-scoring-marks-v1',calibrated:false};
  }
  function compoundPredictiveDistribution(posterior){
    const marks=posterior.scoringMarks;
    if(!Array.isArray(marks)||marks.length!==3||!marks.every(x=>Number.isFinite(x)&&x>=0)||
       Math.abs(marks.reduce((s,x)=>s+x,0)-1)>1e-10)return null;
    const meanMark=marks.reduce((s,p,i)=>s+p*(i+1),0),{alpha,beta,remainingMinutes:t}=posterior;
    const q=t/(beta*meanMark+t),pmf=[Math.exp(-alpha*Math.log1p(t/(beta*meanMark)))];
    let sum=pmf[0];const cdf=[sum];
    if(!(sum>0))return null;
    // Panjer recursion for a negative-binomial count with 1/2/3-point marks.
    for(let n=1;n<20000&&(sum<1-1e-13||n<=posterior.expectedRemaining);n++){
      let p=0;for(let j=1;j<=Math.min(3,n);j++)p+=q*(n+(alpha-1)*j)/n*marks[j-1]*pmf[n-j];
      pmf.push(p);sum+=p;cdf.push(Math.min(1,sum));
    }
    if(!Number.isFinite(sum)||Math.abs(sum-1)>1e-10)return null;
    return {pmf,at:k=>k<0?0:k>=cdf.length?1:cdf[Math.floor(k)],
      quantile:x=>posterior.current+cdf.findIndex(p=>p>=x),tailErrorBound:Math.max(0,1-sum)};
  }
  // Exact Gamma-Poisson predictive PMF. No normal approximation or random seed.
  // Tail truncation is checked rather than silently returning a partial distribution.
  function predictiveDistribution(posterior){
    if(!posterior?.ready||!Number.isInteger(posterior.current)||posterior.current<0||
       ![posterior.alpha,posterior.beta,posterior.remainingMinutes].every(Number.isFinite)||
       posterior.alpha<=0||posterior.beta<=0||posterior.remainingMinutes<0)return null;
    const {alpha,beta,remainingMinutes:t}=posterior,unit=posterior.scoringUnit??1;
    if(![1,2,3].includes(unit))return null;
    if(unit===1&&posterior.scoringMarks)return compoundPredictiveDistribution(posterior);
    const mu=alpha*t/beta,exposure=beta*unit;
    let mass=Math.exp(-alpha*Math.log1p(t/exposure)),sum=mass;
    if(!(mass>0))return null;
    const cdf=[sum],pmf=[mass],ratio=t/(exposure+t);
    for(let k=1;k<20000&&(sum<1-1e-13||k<=mu/unit);k++){
      mass*=((alpha+k-1)/k)*ratio;
      for(let j=1;j<unit;j++){pmf.push(0);cdf.push(Math.min(1,sum));}
      sum+=mass;pmf.push(mass);cdf.push(Math.min(1,sum));
    }
    if(!Number.isFinite(sum)||Math.abs(1-sum)>1e-10)return null;
    const at=k=>k<0?0:k>=cdf.length?1:cdf[Math.floor(k)];
    const quantile=q=>posterior.current+cdf.findIndex(x=>x>=q);
    return {at,pmf,quantile,tailErrorBound:Math.max(0,1-sum)};
  }
  function lineProbability(posterior,distribution,row){
    const line=Number(row.line),cut=line-posterior.current;
    const pUnder=distribution.at(Math.ceil(cut)-1);
    const pPush=Number.isInteger(cut)&&cut>=0?(distribution.pmf[cut]||0):0;
    const pOver=Math.max(0,1-pUnder-pPush),decisive=pOver+pUnder;
    const conditionalOver=decisive?pOver/decisive:.5;
    return {...row,pOver,pUnder,pPush,
      direction:conditionalOver>=.57?"ТБ":conditionalOver<=.43?"ТМ":"без выраженного преимущества",
      edge:Math.abs(conditionalOver-.5)};
  }
  // Keep the public entry point for archive replay compatibility; there are no simulations now.
  function simulateQuarter(posterior,lines,seedText,n){
    const distribution=predictiveDistribution(posterior);
    if(!distribution)return null;
    const marks=(posterior.scoringUnit??1)===1?posterior.scoringMarks:null;
    const dispersion=marks?marks.reduce((s,p,i)=>s+p*(i+1)**2,0)/marks.reduce((s,p,i)=>s+p*(i+1),0):(posterior.scoringUnit??1);
    return {simulations:0,calculation:marks?"analytic_compound_negative_binomial":"analytic_negative_binomial",mu:posterior.expectedRemaining,
      variance:dispersion*posterior.expectedRemaining+posterior.meanUncertaintyVariance,meanUncertaintyVariance:posterior.meanUncertaintyVariance,
      meanUncertaintySd:posterior.meanUncertaintySd,
      low80:distribution.quantile(.10),high80:distribution.quantile(.90),
      low95:distribution.quantile(.025),high95:distribution.quantile(.975),
      probabilities:(lines||[]).filter(x=>x.line!=null&&Number.isFinite(Number(x.line)))
        .map(x=>lineProbability(posterior,distribution,x)),tailErrorBound:distribution.tailErrorBound,
      scoringUnit:posterior.scoringUnit??1,scoringMarks:marks||null,stressOnly:(posterior.scoringUnit??1)>1,
      method:posterior.method+(marks?" · распределение 1/2/3 очков":" · точный расчёт"),distribution:marks?
        "compound negative-binomial with verified scoring marks":(posterior.scoringUnit??1)>1?
        "marked negative-binomial scoring stress":"negative-binomial predictive (Gamma-Poisson)"};
  }
  function combineQuarterDistributions(input){
    const base=input.posterior,reference=predictiveDistribution(base);
    if(!reference)return null;
    const families=[],excluded=[];
    const pool=arrays=>{
      const pmf=Array(Math.max(...arrays.map(a=>a.length))).fill(0);
      for(const a of arrays)for(let k=0;k<a.length;k++)pmf[k]+=a[k]/arrays.length;
      return pmf;
    };
    // Keep correlated trajectory scenarios inside one tempo family. They never
    // acquire extra family weight merely because more scenarios are available.
    const tempo=[reference.pmf],regime=input.regime;
    if(regime?.available&&regime.candidate&&base.remainingMinutes>0){
      for(const rate of [regime.recentRate,regime.previousRate]){
        if(!Number.isFinite(rate)||rate<0)continue;
        const d=predictiveDistribution({...base,alpha:.5+rate*1.5,beta:1.5,scoringUnit:3});
        if(d)tempo.push(d.pmf);
      }
    }
    families.push({family:'tempo',label:'Темп и ход матча',pmf:pool(tempo),scenarios:tempo.length});
    const history=input.historyPosterior;
    if(history===base){
      // The history posterior is already the fallback baseline. Counting it
      // again would give the same input two family weights.
      excluded.push('history_already_in_baseline');
    }else if(history&&history.current===base.current&&history.remainingMinutes===base.remainingMinutes&&
       history.elapsedSeconds===base.elapsedSeconds){
      const d=predictiveDistribution(history);
      if(d)families.push({family:'history',label:'История команд',pmf:d.pmf});
      else excluded.push('history_invalid_distribution');
    }else excluded.push(history?'history_horizon_mismatch':'history_unavailable');
    const center=input.possessionProjection,mu=center-base.current;
    if(Number.isFinite(center)&&mu>0&&base.remainingMinutes>0){
      // The possession engine supplies a separately computed numerical center. Its
      // dispersion has not been fitted: retain baseline Gamma shape explicitly.
      const d=predictiveDistribution({...base,beta:base.alpha*base.remainingMinutes/mu});
      if(d)families.push({family:'possessions',label:'Владения и реализация',pmf:d.pmf,
        dispersion:'shared_baseline_shape_not_fitted'});
      else excluded.push('possessions_invalid_distribution');
    }else excluded.push('possessions_unavailable');
    const learned=input.learned,s=learned?.state;
    if(learned?.status==='shadow'&&learned.quality_gate==='passed'&&Number.isFinite(learned.center)&&
       Number.isFinite(input.snapshotTimeMs)&&input.snapshotTimeMs===input.learnedSnapshotTimeMs&&
       s?.current===base.current&&s.period_elapsed===base.elapsedSeconds&&
       s.remaining===base.remainingMinutes*60&&Array.isArray(learned.residual_sample)&&learned.residual_sample.length&&
       learned.residual_sample.every(Number.isFinite)){
      const outcomes=learned.residual_sample.map(r=>Math.max(0,Math.round(learned.center+r)-base.current));
      if(Math.max(...outcomes)<20000){
        const empirical=Array(Math.max(...outcomes)+1).fill(0);
        for(const n of outcomes)empirical[n]+=1/outcomes.length;
        families.push({family:'learned',label:'Обученная модель',pmf:empirical,dispersion:'held_out_residuals'});
      }else excluded.push('learned_out_of_range');
    }else excluded.push('learned_unavailable_or_different_snapshot');
    const pmf=pool(families.map(f=>f.pmf)),mass=pmf.reduce((a,b)=>a+b,0);
    if(!Number.isFinite(mass)||Math.abs(mass-1)>1e-8)return null;
    let cumulative=0;const cdf=pmf.map(p=>(cumulative+=p));
    const distribution={pmf,at:k=>k<0?0:k>=cdf.length?1:cdf[Math.floor(k)],
      quantile:q=>base.current+cdf.findIndex(p=>p>=q),tailErrorBound:Math.max(0,1-mass)};
    const mean=pmf.reduce((s,p,k)=>s+k*p,0),variance=pmf.reduce((s,p,k)=>s+p*(k-mean)**2,0);
    const active=families.length>1||tempo.length>1;
    const ensemble={active,status:'shadow',calibrated:false,policy:'equal_family_linear_pool_v1',weightsFitted:false,
      independentModels:false,excluded,components:families.map(f=>({family:f.family,label:f.label,
        weight:1/families.length,scenarios:f.scenarios??1,dispersion:f.dispersion??'model_predictive',
        projection:base.current+f.pmf.reduce((s,p,k)=>s+k*p,0)}))};
    const baseline=simulateQuarter(base,input.lines||[]);
    return {...baseline,projection:base.current+mean,mu:mean,variance,
      low80:distribution.quantile(.1),high80:distribution.quantile(.9),
      low95:distribution.quantile(.025),high95:distribution.quantile(.975),
      probabilities:(input.lines||[]).filter(r=>r.line!=null&&Number.isFinite(Number(r.line))).map(r=>lineProbability(base,distribution,r)),
      meanUncertaintyVariance:Math.max(0,variance-mean),meanUncertaintySd:Math.sqrt(Math.max(0,variance-mean)),
      tailErrorBound:distribution.tailErrorBound,ensemble,
      calculation:active?'experimental_linear_distribution_pool':baseline.calculation,
      distribution:active?'experimental mixture of predictive distributions':baseline.distribution,
      method:active?'Экспериментальная смесь распределений · веса не обучены':baseline.method};
  }

  // Sensitivity, not independent model votes or calibration: the same observed game
  // with full history, the last completed period, and current-period-only exposure.
  function quarterSensitivity(posterior,lines){
    if(!posterior?.ready)return [];
    const base={current:posterior.current,elapsedSeconds:posterior.elapsedSeconds,
      periodLengthSeconds:posterior.periodMinutes*60};
    const variants=[{name:"Вся история матча",posterior}];
    const last=posterior.completedQuarterTotals?.slice(-1);
    if(last?.length)variants.push({name:"Последний завершённый период",
      posterior:quarterPosterior({...base,completedQuarterTotals:last})});
    variants.push({name:"Только текущий период",posterior:quarterPosterior({...base,completedQuarterTotals:[]})});
    // Marked scoring stress tests preserve the mean. They do not fit a multiplier
    // to losses: an event contributes 2 or 3 points, rather than one Poisson point.
    for(const scoringUnit of [2,3])variants.push({name:"Серии по "+scoringUnit+" очка",posterior:{...posterior,scoringUnit}});
    const history=posterior.completedQuarterTotals||[];
    if(history.length){
      // A low current segment need not persist. Test a return to the highest
      // already observed complete-period rate, without looking at any final.
      const alpha=.5+Math.max(...history),beta=posterior.periodMinutes;
      const expectedRemaining=alpha/beta*posterior.remainingMinutes;
      const meanUncertaintyVariance=expectedRemaining**2/alpha;
      variants.push({name:"Возврат к высокой наблюдавшейся результативности",posterior:{...posterior,alpha,beta,
        projection:posterior.current+expectedRemaining,expectedRemaining,meanUncertaintyVariance,meanUncertaintySd:Math.sqrt(meanUncertaintyVariance),
        varianceRemaining:3*expectedRemaining+meanUncertaintyVariance,scoringUnit:3}});
    }
    const signature=p=>[p.alpha,p.beta,p.scoringUnit??1].join(":");
    const seen=new Set([signature(posterior)]);
    return variants.filter(v=>{
      if(!v.posterior.ready||seen.has(signature(v.posterior)))return false;
      seen.add(signature(v.posterior));return true;
    }).map(v=>{
      const result=simulateQuarter(v.posterior,lines);
      return {name:v.name,projection:v.posterior.projection,interval80:[result.low80,result.high80],
        interval95:[result.low95,result.high95],probabilities:result.probabilities};
    });
  }
  function scoringMixtureShadow(posterior,lines){
    if(!posterior?.ready)return null;
    const variants=[1,2,3].map(scoringUnit=>simulateQuarter({...posterior,scoringUnit},lines));
    if(variants.some(v=>!v))return null;
    return {status:'shadow',modelVersion:'marked-mixture-research-v1',calibrated:false,
      projection:posterior.projection,independentModels:false,
      probabilities:variants[0].probabilities.map((row,i)=>{
        const pOver=variants.reduce((sum,v)=>sum+v.probabilities[i].pOver,0)/3;
        const pUnder=variants.reduce((sum,v)=>sum+v.probabilities[i].pUnder,0)/3;
        const pPush=variants.reduce((sum,v)=>sum+v.probabilities[i].pPush,0)/3;
        return {...row,pOver,pUnder,pPush,direction:pOver>=pUnder?'ТБ':'ТМ'};
      }),limitation:'Experimental dispersion mixture; no demonstrated direction accuracy gain'};
  }
  function assessSensitivity(rows,variants){
    return (rows||[]).map(row=>{
      const direction=row.pOver>=row.pUnder?"ТБ":"ТМ";
      const checks=[{name:"Основной расчёт",row},...(variants||[]).map(v=>({name:v.name,
        row:v.probabilities.find(x=>Number(x.line)===Number(row.line))})).filter(v=>v.row)];
      const probabilities=checks.map(v=>direction==="ТБ"?v.row.pOver:v.row.pUnder);
      return {...row,robustness:{variantCount:checks.length,available:checks.length>=3,
        independentModels:false,calibrated:false,policy:"observed-rate-marked-scoring-stress-v1",
        directionStable:checks.every(v=>(v.row.pOver>=v.row.pUnder?"ТБ":"ТМ")===direction),
        probabilityMin:Math.min(...probabilities),probabilityMax:Math.max(...probabilities),
        variants:checks.map((v,i)=>({name:v.name,probability:probabilities[i]}))}};
    });
  }
  // Diagnostic change detection on two disjoint 90-second playing-time windows.
  // A score rate is not possession pace. Thresholds are research policy, not win probabilities.
  function detectScoringRegime(input){
    const unavailable=reason=>({available:false,status:"unknown",reason,calibrated:false});
    if(input.timerVerified!==true)return unavailable("таймер не подтверждён");
    const length=input.periodLengthSeconds,period=input.period,now=input.nowMs;
    if(!Number.isFinite(now)||!Number.isFinite(length)||length<300||!Number.isInteger(period)||period<1)
      return unavailable("не подтверждён формат");
    const rows=[];
    for(const r of input.snapshots||[]){
      if(Number(r.period)!==period)continue;
      const m=/^(\d{1,2}):([0-5]\d)$/.exec(String(r.clock||""));
      const t=Date.parse(r.captured_at||"");
      let pair=r.score;if(typeof pair==="string"){try{pair=JSON.parse(pair);}catch(_){continue;}}
      if(!m||!Number.isFinite(t)||t>now||!Array.isArray(pair)||pair.length!==2||
         !pair.every(x=>typeof x==="number"&&Number.isInteger(x)&&x>=0))continue;
      const remaining=Number(m[1])*60+Number(m[2]);
      if(remaining>length)continue;
      rows.push({t,elapsed:length-remaining,pair,total:pair[0]+pair[1],possessions:r.possessions});
    }
    rows.sort((a,b)=>a.t-b.t);
    const latest=rows.at(-1);
    if(!latest||now-latest.t>90000)return unavailable("нет свежих снимков");
    // Retain a local segment only; never bridge periods, clock reversals or score corrections.
    const segment=[];
    for(const r of rows.filter(r=>latest.t-r.t<=900000)){
      const prev=segment.at(-1);
      if(prev&&(r.elapsed<prev.elapsed||r.pair.some((x,j)=>x<prev.pair[j])||
         r.t-prev.t>90000||r.elapsed-prev.elapsed>(r.t-prev.t)/1000+5))segment.length=0;
      const last=segment.at(-1);
      if(last&&r.elapsed===last.elapsed){
        if(r.total!==last.total)segment[segment.length-1]=r;
        continue;
      }
      segment.push(r);
    }
    const nearest=(elapsed,limit=15)=>segment.filter(r=>Math.abs(r.elapsed-elapsed)<=limit)
      .sort((a,b)=>Math.abs(a.elapsed-elapsed)-Math.abs(b.elapsed-elapsed))[0];
    // Use observed boundaries only. A 35–40 second sampling cadence must not
    // require fabricated scores at exact 90-second timestamps.
    const end=segment.at(-1),mid=end&&nearest(end.elapsed-90,30),
      start=mid&&nearest(mid.elapsed-90,30),split=mid&&end&&nearest((mid.elapsed+end.elapsed)/2,30);
    if(!end||now-end.t>90000)return unavailable("таймер приостановлен; нет нового игрового отрезка");
    if(segment.length<5||!start||!mid||!split||start.elapsed>=mid.elapsed||mid.elapsed>=split.elapsed||split.elapsed>=end.elapsed||
       mid.elapsed-start.elapsed<60||mid.elapsed-start.elapsed>120||end.elapsed-mid.elapsed<60||end.elapsed-mid.elapsed>120)
      return unavailable("нужны два окна около 90 игровых секунд");
    const rate=(a,b)=>(b.total-a.total)*60/(b.elapsed-a.elapsed);
    const previousRate=rate(start,mid),recentRate=rate(mid,end),halfA=rate(mid,split),halfB=rate(split,end);
    const change=recentRate-previousRate,ratio=previousRate>0?recentRate/previousRate:null;
    // Compound scoring noise: allow three points per scoring event. This is a warning statistic.
    const se=Math.sqrt(3*((mid.total-start.total)/(mid.elapsed-start.elapsed)**2+
      (end.total-mid.total)/(end.elapsed-mid.elapsed)**2))*60;
    const z=se>0?Math.abs(change)/se:0;
    const relative=previousRate>0?Math.abs(change)/previousRate:recentRate>0?1:0;
    const candidate=relative>=.3&&z>=1.96;
    const persistent=change>0?halfA>previousRate&&halfB>previousRate:halfA<previousRate&&halfB<previousRate;
    const status=candidate?(persistent?(change>0?"rising":"falling"):"burst"):"stable";
    let possessionChange=null;
    if([start,mid,end].every(r=>typeof r.possessions==="number"&&Number.isFinite(r.possessions))&&
       start.possessions<=mid.possessions&&mid.possessions<=end.possessions){
      possessionChange={previous:(mid.possessions-start.possessions)*60/(mid.elapsed-start.elapsed),
        recent:(end.possessions-mid.possessions)*60/(end.elapsed-mid.elapsed)};
    }
    return {available:true,status,previousRate,recentRate,ratio,z,persistent,candidate,
      previousPoints:mid.total-start.total,recentPoints:end.total-mid.total,
      windowSeconds:90,previousWindowSeconds:mid.elapsed-start.elapsed,recentWindowSeconds:end.elapsed-mid.elapsed,
      metric:possessionChange?"scoring_and_possessions":"scoring_only",possessionChange,
      calibrated:false,policy:"observed-disjoint-60-120s-marked-noise-v2"};
  }
  function scoringDrought(input){
    const unknown=reason=>({available:false,reason,probabilityAdjustment:0});
    if(input.timerVerified!==true)return unknown('таймер не подтверждён');
    const rows=[];
    for(const r of input.snapshots||[]){
      const m=/^(\d{1,2}):([0-5]\d)$/.exec(String(r.clock||'')),t=Date.parse(r.captured_at||'');
      if(Number(r.period)!==input.period||!m||!Number.isFinite(t)||t>input.nowMs||
         !Array.isArray(r.score)||r.score.length!==2||!r.score.every(x=>Number.isInteger(x)&&x>=0))continue;
      const left=Number(m[1])*60+Number(m[2]);if(left>input.periodLengthSeconds)continue;
      rows.push({t,left,score:r.score,total:r.score[0]+r.score[1]});
    }
    rows.sort((a,b)=>a.t-b.t);const end=rows.at(-1);
    if(!end||input.nowMs-end.t>90000)return unknown('нет свежей истории');
    let start=end;
    for(let i=rows.length-2;i>=0;i--){const a=rows[i],b=rows[i+1];
      if(b.t-a.t>90000||a.left<b.left||a.left-b.left>(b.t-a.t)/1000+5||a.score.some((v,j)=>v>b.score[j]))break;
      if(a.total!==end.total)break;start=a;
    }
    return {available:true,scorelessSecondsLowerBound:start.left-end.left,
      latePeriod:end.left>0&&end.left<=120,remainingSeconds:end.left,
      probabilityAdjustment:0,interpretation:'Observed lower bound; no automatic rebound in scoring probability'};
  }
  function regimeSensitivity(posterior,lines,regime){
    if(!posterior?.ready||!regime?.available||!regime.candidate||!Number.isFinite(posterior.remainingMinutes)||posterior.remainingMinutes<0)return [];
    return [["Недавняя результативность",regime.recentRate],["Возврат к предыдущему окну",regime.previousRate]].map(([name,rate])=>{
      const alpha=.5+rate*1.5,beta=1.5,expectedRemaining=alpha/beta*posterior.remainingMinutes;
      const variance=expectedRemaining**2/alpha;
      const result=simulateQuarter({...posterior,alpha,beta,expectedRemaining,
        meanUncertaintyVariance:variance,meanUncertaintySd:Math.sqrt(variance),scoringUnit:3},lines);
      return {name,projection:posterior.current+expectedRemaining,interval80:[result.low80,result.high80],
        interval95:[result.low95,result.high95],probabilities:result.probabilities};
    });
  }
  // Separate future shot volume from conversion. Completed periods are a disjoint
  // historical sample; cumulative totals are never counted twice.
  function possessionRemainder(input){
    const no=reason=>({ready:false,reason,calibrated:false});
    const keys=["twoMade","twoAtt","threeMade","threeAtt","ftm","fta","oreb","tov"];
    const valid=b=>b&&keys.every(k=>typeof b[k]==="number"&&Number.isInteger(b[k])&&b[k]>=0)&&
      b.twoMade<=b.twoAtt&&b.threeMade<=b.threeAtt&&b.ftm<=b.fta;
    const points=b=>2*b.twoMade+3*b.threeMade+b.ftm;
    const poss=b=>b.twoAtt+b.threeAtt+.44*b.fta-b.oreb+b.tov;
    if(!Array.isArray(input.score)||input.score.length!==2||!input.score.every(x=>Number.isInteger(x)&&x>=0)||
       !Number.isFinite(input.elapsedSeconds)||!Number.isFinite(input.totalSeconds)||
       input.elapsedSeconds<=0||input.elapsedSeconds>=input.totalSeconds)return no("неверный счёт или горизонт");
    if(!valid(input.home)||!valid(input.away)||points(input.home)!==input.score[0]||points(input.away)!==input.score[1])
      return no("бросковая статистика не согласована со счётом");
    const periods=input.completedPeriods;
    if(!Array.isArray(periods)||!periods.length)return no("нет полных бросковых данных завершённых периодов");
    const prior={home:Object.fromEntries(keys.map(k=>[k,0])),away:Object.fromEntries(keys.map(k=>[k,0]))};
    let priorSeconds=0;
    for(let i=0;i<periods.length;i++){
      const r=periods[i];
      if(r.period!==i+1||!Number.isFinite(r.durationSeconds)||r.durationSeconds<=0||
         !valid(r.home)||!valid(r.away)||!Array.isArray(r.score)||points(r.home)!==r.score[0]||points(r.away)!==r.score[1])
        return no("пробел или конфликт статистики завершённых периодов");
      priorSeconds+=r.durationSeconds;
      for(const side of ["home","away"])for(const k of keys)prior[side][k]+=r[side][k];
    }
    const segmentSeconds=input.elapsedSeconds-priorSeconds;
    if(segmentSeconds<180)return no("нужно не менее 3 минут текущего периода для отдельной оценки владений");
    const remainingMinutes=(input.totalSeconds-input.elapsedSeconds)/60,teams={};
    for(const side of ["home","away"]){
      const b=input[side],a=prior[side],segment=Object.fromEntries(keys.map(k=>[k,b[k]-a[k]]));
      if(!valid(segment))return no("накопительная статистика меньше завершённых периодов");
      const n=poss(segment),rate=n/(segmentSeconds/60);
      if(!(n>0)||rate<.15||rate>2.25)return no("некорректный темп отдельного периода");
      // Jeffreys beta posterior; prior + current disjoint sample equals cumulative
      // attempts once. Recent shot mix can change without assuming hot shooting persists.
      const probability=(made,attempts)=>(made+.5)/(attempts+1);
      const rates={two:probability(b.twoMade,b.twoAtt),three:probability(b.threeMade,b.threeAtt),free:probability(b.ftm,b.fta)};
      const ppp=(2*segment.twoAtt*rates.two+3*segment.threeAtt*rates.three+segment.fta*rates.free)/n;
      if(!Number.isFinite(ppp)||ppp<.2||ppp>2.5)return no("эффективность команды вне проверяемой области");
      teams[side]={rate,ppp,conversion:rates,segmentPossessions:n,segmentPoints:points(segment),
        priorPossessions:poss(a),priorPoints:points(a)};
    }
    const rate=(teams.home.rate+teams.away.rate)/2;
    if(Math.abs(teams.home.rate-teams.away.rate)/Math.max(teams.home.rate,teams.away.rate)>.3)
      return no("несогласованные владения команд в текущем периоде");
    const expectedRemainingPossessions=rate*remainingMinutes;
    const expectedRemaining=expectedRemainingPossessions*(teams.home.ppp+teams.away.ppp);
    return {ready:true,current:input.score[0]+input.score[1],projection:input.score[0]+input.score[1]+expectedRemaining,
      expectedRemaining,expectedRemainingPossessions,pointsPerPossession:teams.home.ppp+teams.away.ppp,
      possPerMinute:rate,teams,segmentSeconds,priorSeconds,calibrated:false,predictionIncludesOvertime:false,
      method:"recent-period shot volume × pooled beta shooting conversion",policy:"possession-shotmix-beta-v1"};
  }
  const MODEL_VERSION="regulation-research-v11-period-marks-shadow";
  const REASONS={context:"Не подтверждены дополнительные данные для уверенного допуска",regime:"Обнаружено изменение результативности; прежний темп нестабилен",data:"Не подтверждены свежесть, счёт или таймер",window:"Вне окна отбора",preliminary:"Предварительный расчёт",
    probabilities:"Некорректное распределение",rules:"Правила рынка не подтверждены",overtime:"Прогноз основного времени несовместим с рынком с ОТ",
    prices:"Не подтверждены обе цены ТБ/ТМ",suspended:"Рынок приостановлен PARI",quote:"Линия устарела или время котировки неизвестно",
    calibration:"Вероятности не калиброваны на независимых матчах",validation:"Преимущество не подтверждено независимой проверкой",
    edge:"Нет положительного преимущества с учётом погрешности",threshold:"Оценка модели ниже 65%"};
  // These are diagnostic prices, not calibrated probabilities or demonstrated edge.
  function marketComparison(row,market){
    if(!market||market.pricesVerified!==true||![market.overOdds,market.underOdds].every(x=>typeof x==="number"&&Number.isFinite(x)&&x>1))return null;
    const overImplied=1/market.overOdds,underImplied=1/market.underOdds,sum=overImplied+underImplied;
    const direction=row.pOver>=row.pUnder?"ТБ":"ТМ",pWin=Math.max(row.pOver,row.pUnder),pPush=row.pPush||0;
    const odds=direction==="ТБ"?market.overOdds:market.underOdds;
    return {direction,odds,pWin,pPush,overround:sum-1,noVigOver:overImplied/sum,noVigUnder:underImplied/sum,
      breakEvenConditional:1/odds,modelExpectedReturn:pWin*odds+pPush-1};
  }
  function evaluateSignals(input){
    const age=Number(input.ageSeconds),period=Number(input.period);
    const periodCount=Number(input.periodCount??4);
    // Telegram policy: quarter totals only in 4x10 competitions; no 2x20 half markets.
    const badData=input.ageSeconds==null||!Number.isFinite(age)||age<0||age>90||
       input.timerVerified!==true||input.scoreValid!==true||input.clockValid!==true||
       ![2,4].includes(periodCount)||period<1||period>periodCount||!Number.isInteger(period)||
       !Number.isFinite(input.periodLengthSeconds)||input.periodLengthSeconds<300||
       !Number.isFinite(input.elapsedSeconds)||input.elapsedSeconds<0||input.elapsedSeconds>=input.periodLengthSeconds;
    const result=[];
    for(const target of [periodCount===2?"half":"quarter","match"]){
      const f=input[target];
      if(!f?.ready)continue;
      const statisticsReady=f.statisticsReady??input.statisticsReady;
      const statisticsMissing=f.statisticsMissing??input.statisticsMissing??[];
      for(const x of f.probabilities||[]){
        const reasons=[];
        if(badData)reasons.push("data");
        const modelInputsReady=f.requiredStatisticsReady!==false;
        if(!modelInputsReady)reasons.push('data');
        // Match totals are eligible only in Q4; quarter totals use elapsed 4:30–7:20.
        if(target==="match"?(periodCount!==4||period!==4):
           (target==="half"?(input.elapsedSeconds<480||input.elapsedSeconds>960):
             (input.elapsedSeconds<270||input.elapsedSeconds>440)))reasons.push("window");
        if(f.preliminary)reasons.push("preliminary");
        if(statisticsReady!==true)reasons.push("context");
        if(input.regime?.candidate)reasons.push("regime");
        const values=[x.pOver,x.pUnder,x.pPush??0];
        const valid=x.line!=null&&Number.isFinite(Number(x.line))&&!x.stale&&
          (f.current==null||Number(x.line)>Number(f.current))&&
          values.every(v=>typeof v==="number"&&Number.isFinite(v)&&v>=0&&v<=1)&&
          Math.abs(values.reduce((a,b)=>a+b,0)-1)<0.002;
        if(!valid)continue;
        const market=x.market||{},quoteAge=(Number(input.nowMs)-Date.parse(market.quotedAtUtc||""))/1000;
        if(market.rulesConfirmed!==true||!market.ruleSource||typeof market.includesOvertime!=="boolean")reasons.push("rules");
        else if(market.includesOvertime!==false)reasons.push("overtime");
        // Both current models target regulation only. No unvalidated OT adjustment is invented.
        const priceComparison=marketComparison(x,market);
        if(!priceComparison)reasons.push("prices");
        const comparison=market.rulesConfirmed===true&&market.includesOvertime===false?priceComparison:null;
        if(!Number.isFinite(quoteAge)||quoteAge<0||quoteAge>90||market.suspended==null)reasons.push("quote");
        if(market.suspended===true)reasons.push("suspended");
        // Current model has no independently fitted calibrator. A feed-supplied flag cannot promote it.
        reasons.push("calibration","validation");
        const probability=Math.max(x.pOver,x.pUnder);
        const direction=x.pOver>=x.pUnder?'ТБ':'ТМ';
        const bias=value=>Number.isFinite(value)?value>x.line?'ТБ':value<x.line?'ТМ':'нет направления':null;
        const possessionDirection=bias(f.confirmationProjection);
        const historyDirection=bias(f.historicalProjection);
        const statisticsUsed=statisticsReady===true&&(f.model==='possession_shotmix'||possessionDirection!==null);
        const confirmations={possessions:{available:possessionDirection!==null,projection:f.confirmationProjection??null,direction:possessionDirection,
            agrees:possessionDirection!==null?possessionDirection===direction:null},
          history:{available:historyDirection!==null,projection:f.historicalProjection??null,direction:historyDirection,
            agrees:historyDirection!==null?historyDirection===direction:null},
          scenarios:{available:x.robustness?.available===true,stable:x.robustness?.directionStable===true},
          scoringRegime:{available:input.regime?.available===true,unstable:input.regime?.candidate===true},
          independent:false};
        const analysisConfirmed=statisticsUsed&&possessionDirection===direction&&statisticsReady===true&&
          x.robustness?.available===true&&x.robustness?.directionStable===true&&
          (historyDirection===null||historyDirection===direction)&&input.regime?.candidate!==true;
        if(probability<.65)reasons.push("threshold");
        if(comparison&&comparison.modelExpectedReturn<=0)reasons.push("edge");
        const critical=reasons.some(r=>!["calibration","validation","threshold","edge"].includes(r));
        result.push({target,period,elapsedSeconds:input.elapsedSeconds,periodLengthSeconds:input.periodLengthSeconds,line:Number(x.line),direction:x.pOver>=x.pUnder?"ТБ":"ТМ",probability,
          pOver:x.pOver,pUnder:x.pUnder,pPush:x.pPush||0,push:x.pPush||0,robustness:x.robustness||null,
          status:critical?"shadow":"research",priority:false,calibrated:false,modelVersion:MODEL_VERSION,
          confidenceProbability:null,confidenceStatus:'not_independently_validated',
          dataProfile:statisticsUsed?'boxscore_checked':f.ensemble?.components?.length>1?'forecast_pool_limited_boxscore':'score_time_model',
          statisticsUsed,scoringMarksUsed:f.scoringMarksUsed===true,analysisConfirmed,confirmations,ensemble:f.ensemble||null,
          evidence:{scoreTime:!badData,statisticsAvailable:statisticsReady===true,
            statisticsUsed,missingStatistics:statisticsMissing,
            scenarios:x.robustness?.available===true&&x.robustness?.directionStable===true,
            calibration:false,independentValidation:false},
          calculationAvailable:!badData&&modelInputsReady,calculationModel:f.model||'score_clock',
          calculationMissing:f.requiredStatisticsMissing||[],
          predictionIncludesOvertime:false,regime:input.regime||null,statisticsReady:statisticsReady===true,statisticsMissing,market,comparison,reasonCodes:reasons,reasons:reasons.map(r=>REASONS[r])});
      }
    }
    return result.sort((a,b)=>b.probability-a.probability||(a.target<b.target?-1:a.target>b.target?1:0)||a.line-b.line);
  }
  function rankLiveMatch(input){
    const id=String(input.eventId??'');
    const formatOrder=0;
    const fallback=tier=>({id,formatOrder,tier,probability:null,calibrated:false,priority:false});
    const left=input.remainingSeconds,length=input.periodLengthSeconds,period=input.period,count=input.periodCount;
    const fresh=Number.isFinite(input.ageSeconds)&&input.ageSeconds>=0&&input.ageSeconds<=90;
    const validFormat=Number.isFinite(length)&&length>0&&[2,4].includes(count)&&Number.isInteger(period)&&period>=1&&period<=count;
    const validClock=Number.isFinite(left)&&left>=0&&left<=length;
    if(!fresh||input.scoreValid!==true||!validFormat||!validClock||input.timerVerified!==true)return fallback(4);
    if(input.paused===true||left===0||left===length)return fallback(2);
    const openMarkets=(input.markets||[]).filter(m=>m.suspended!==true&&Number.isFinite(Number(m.line))&&Number(m.overOdds)>1&&Number(m.underOdds)>1);
    const elapsed=length-left;
    const periodMarket=openMarkets.some(m=>m.target==='quarter'&&Number(m.period)===period);
    const matchMarket=openMarkets.some(m=>m.target==='match');
    if((periodMarket&&elapsed>=270&&elapsed<=440)||
       (matchMarket&&count===4&&period===4&&elapsed>=120&&left>60))return fallback(0);
    if(left<=60)return fallback(3);
    if(periodMarket||matchMarket)return fallback(1);
    return fallback(3);
  }
  function compareLiveMatches(a,b){return (a.formatOrder??0)-(b.formatOrder??0)||a.tier-b.tier||(a.id<b.id?-1:a.id>b.id?1:0);}
  function stableLiveQueue(ranks,previous,nowMs){
    const old=previous||{ids:[],items:{},lastReorderAt:0},items={},byId=new Map(ranks.map(r=>[r.id,r]));
    const fresh=ranks.filter(r=>!old.items[r.id]).sort(compareLiveMatches).map(r=>r.id);
    for(const r of ranks){
      const before=old.items[r.id];let item=before?{...before}:{tier:r.tier,formatOrder:r.formatOrder??0,pendingTier:null,since:nowMs};
      item.formatOrder=r.formatOrder??0;
      if(r.tier>item.tier)item={tier:r.tier,formatOrder:r.formatOrder??0,pendingTier:null,since:nowMs};
      else if(r.tier<item.tier){
        if(item.pendingTier!==r.tier){item.pendingTier=r.tier;item.since=nowMs;}
        else if(nowMs-item.since>=20000)item={tier:r.tier,pendingTier:null,since:nowMs};
      }else item.pendingTier=null;
      items[r.id]=item;
    }
    let ids=old.ids.filter(id=>byId.has(id)).concat(fresh);
    const position=new Map(ids.map((id,i)=>[id,i]));
    ids.sort((a,b)=>(items[a].formatOrder??0)-(items[b].formatOrder??0)||items[a].tier-items[b].tier||position.get(a)-position.get(b));
    // Rank only by format and readiness tier. Keep previous order within
    // a tier; model probabilities are uncalibrated and must not reshuffle cards.
    return {ids,items,lastReorderAt:nowMs};
  }
  function selectPrioritySignals(input){return evaluateSignals(input).filter(x=>x.priority===true);}
  function selectCalculatedDirections(evaluations){
    const selected=[];
    for(const target of ['quarter','half','match']){
      const rows=(evaluations||[]).filter(x=>x.target===target&&x.calculationAvailable===true&&
        Number.isFinite(x.probability)&&!x.reasonCodes.some(r=>['data','probabilities','suspended','rules','overtime','prices','quote','preliminary'].includes(r)))
        .sort((a,b)=>a.line-b.line);
      if(rows.length)selected.push({...rows[Math.floor((rows.length-1)/2)],role:'model_calculation',priority:false,calibrated:false});
    }
    return selected;
  }
  // Watchlist only. Never feeds selectPrioritySignals or Telegram delivery.
  function selectResearchCandidates(evaluations){
    const eligible=(evaluations||[]).filter(x=>!x.reasonCodes.some(r=>["data","window","preliminary","probabilities","suspended"].includes(r)));
    const selected=[];
    for(const target of ["match","quarter","half"]){
      const rows=eligible.filter(x=>x.target===target).sort((a,b)=>a.line-b.line);
      if(!rows.length)continue;
      // Pick the central quoted line BEFORE inspecting probabilities. Alternative
      // lines far from the score must not win a ranking just because they pay less.
      const row=rows[Math.floor((rows.length-1)/2)],r=row.robustness;
      if(!r?.available||!r.directionStable||r.probabilityMin<.65)continue;
      if(row.comparison&&row.comparison.modelExpectedReturn<=0)continue;
      if(row.comparison&&r.probabilityMin*row.comparison.odds-1<=0)continue;
      selected.push({...row,watchlist:true,priority:false,calibrated:false,
        rankingProbability:r.probabilityMin,marketReady:!row.reasonCodes.some(x=>["rules","overtime","prices","quote","suspended","context","regime","edge"].includes(x))});
    }
    return selected.sort((a,b)=>b.rankingProbability-a.rankingProbability);
  }
  function summarizeSignals(evaluations){
    const reasons={};
    const missing={};
    for(const row of evaluations||[])for(const metric of new Set(row.statisticsMissing||[]))missing[metric]=(missing[metric]||0)+1;
    for(const row of evaluations||[])for(const reason of new Set(row.reasonCodes||[]))reasons[reason]=(reasons[reason]||0)+1;
    const inputCodes=["data","probabilities","prices","quote","rules"];
    const modelCodes=["calibration","validation","overtime","context","regime"];
    const selectionCodes=["window","preliminary","threshold","edge","suspended"];
    const counts=codes=>Object.entries(reasons).filter(([code])=>codes.includes(code))
      .map(([code,lines])=>({code,lines,label:REASONS[code]||code}));
    return {evaluatedLines:(evaluations||[]).length,
      calculationReadyLines:(evaluations||[]).filter(x=>x.calculationAvailable===true).length,
      comparableCalculationLines:(evaluations||[]).filter(x=>x.calculationAvailable===true&&!x.reasonCodes.some(r=>['data','rules','overtime','prices','quote','suspended'].includes(r))).length,
      missingStatistics:Object.entries(missing).map(([metric,lines])=>({metric,lines})),
      confidentSignals:(evaluations||[]).filter(x=>x.priority).length,
      inputReadyLines:(evaluations||[]).filter(x=>!x.reasonCodes.some(c=>inputCodes.includes(c))).length,
      blockerGroups:{inputs:counts(inputCodes),model:counts(modelCodes),selection:counts(selectionCodes)},
      automaticPriorityEnabled:false,calibrated:false,
      reasons:Object.entries(reasons).map(([code,lines])=>({code,lines,label:REASONS[code]||code})).sort((a,b)=>b.lines-a.lines||(a.code<b.code?-1:a.code>b.code?1:0))};
  }
  return {scoringMarkContext,combineQuarterDistributions,historicalPeriodContext,scoringDrought,scoringMixtureShadow,stableLiveQueue,rankLiveMatch,compareLiveMatches,selectCalculatedDirections,possessionRemainder,detectScoringRegime,regimeSensitivity,quarterPosterior,simulateQuarter,quarterSensitivity,assessSensitivity,selectResearchCandidates,
    summarizeSignals,selectPrioritySignals,evaluateSignals,marketComparison,MODEL_VERSION};
});
