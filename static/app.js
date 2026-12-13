const $ = id => document.getElementById(id);

function pariHistoryMarkup(ev){
  const h=ev.team_history,d=ev.pari_ssis_diagnostics;
  if(!h&&!d)return '';
  const labels={points:'Очки',fouls:'Фолы',blocks:'Блоки',assists:'Передачи',biggest_lead:'Максимальный отрыв',defensive_rebounds:'Защитные подборы',offensive_rebounds:'Подборы в нападении',rebounds:'Подборы',free_throws_made:'Штрафные: попадания',free_throws_attempted:'Штрафные: попытки',three_pointers_made:'3 очка: попадания',three_pointers_attempted:'3 очка: попытки',two_pointers_made:'2 очка: попадания',two_pointers_attempted:'2 очка: попытки',turnovers:'Потери',steals:'Перехваты',result_code:'Код результата'};
  const names={'30':'Очки','14':'Фолы','76':'3 очка: попадания','81':'2 очка: попадания','62':'Штрафные: попадания','63':'Штрафные: попытки','70':'Подборы в нападении','80':'Потери','1':'Код результата'};
  const name=n=>typeof n==='object'?(n?.rus||n?.eng||'—'):(n||'—');
  const statText=stats=>(stats||[]).map(s=>(names[s.kind]||'Код '+s.kind)+(s.stage?' · период '+s.stage:'')+': '+s.value).join(' · ');
  const state={statistics_refreshing:'текущая статистика обновляется; история сохранена',score_reconciled:'счёт подтверждён; пригодность отдельных показателей проверяется перед расчётом',score_not_current:'текущий счёт статистики расходится с LIVE; совпадающие завершённые периоды сохраняются',score_unavailable:'сервис не передал текущий счёт; доступная история сохранена',review_unavailable:'PARI не вернул обзор этого события',statistics_unavailable:'PARI не вернул текущую статистику',identity_not_confirmed:'идентификаторы события не совпали',source_unavailable:'сервис временно недоступен'};
  const teams=h?.teams||[];
  let html='<details class="technical-details"><summary>Статистика PARI и прошлые игры · '+teams.reduce((n,t)=>n+(t.games||[]).length,0)+'</summary><p>'+escapeHtml(state[d?.state]||'История получена')+'</p>';
  if(d?.received?.length)html+='<h4>Все поля текущей статистики PARI</h4>'+d.received.map(r=>'<p>'+escapeHtml(labels[r.metric_key]||r.metric_key||'Код '+r.kind)+(r.stage?' · этап '+escapeHtml(r.stage):'')+': <b>'+escapeHtml(r.home)+' : '+escapeHtml(r.away)+'</b></p>').join('');
  const summaries=teams.map(t=>t.summary||{});
  if(summaries.length===2&&summaries.every(s=>s.sample_size>0)){
    const reference=summaries.reduce((v,s)=>v+s.points_for+s.points_against,0)/2;
    html+='<p><b>Исторический ориентир тотала: '+reference.toFixed(1)+'</b> · среднее набранных и пропущенных очков обеих команд. Справочный расчёт; сила соперников, составы и формат не скорректированы. Уверенность прогноза не повышает.</p>';
  }
  for(const t of teams){
    html+='<h4>'+escapeHtml(name(t.name))+'</h4>';
    const regulation=t.summary?.regulation;
    if(regulation)html+='<p>Основное время, '+regulation.sample_size+' матчей: набрано '+regulation.points_for.toFixed(1)+' · пропущено '+regulation.points_against.toFixed(1)+'.</p>';
    for(const [q,p] of Object.entries(t.summary?.period_profiles||{}))html+='<p>Исторический период '+escapeHtml(q)+' · '+p.sample_size+' наблюдений: набрано '+p.points_for.toFixed(1)+' · пропущено '+p.points_against.toFixed(1)+' · справочно, переносимость на текущий формат не подтверждена.</p>';
    for(const g of t.games||[]){
      const ps=g.participants||[];
      const score=ps.map(p=>(p.stats||[]).find(s=>s.kind==='30'&&!s.stage)?.value??'—').join(':');
      html+='<details><summary>'+escapeHtml(new Date(g.start_time*1000).toLocaleDateString('ru-RU')+' · '+ps.map(p=>name(p.name)).join(' — ')+' · '+score)+'</summary>';
      for(const p of ps)html+='<p>'+escapeHtml(name(p.name)+': '+statText(p.stats))+'</p>';
      if(g.participant_statistics?.length)html+='<p>'+escapeHtml('Дополнительно для '+name(t.name)+': '+statText(g.participant_statistics))+'</p>';
      if(g.opponent_statistics?.length)html+='<p>'+escapeHtml('Дополнительно для соперника: '+statText(g.opponent_statistics))+'</p>';
      html+='</details>';
    }
  }
  return html+'<p>Источник: PARI SSIS · '+escapeHtml(h?.observed_at_utc||'время недоступно')+'. Исторические показатели отделены от текущих владений и бросков.</p></details>';
}

function collectEventObjects(root){
  const out=[],seen=new Set();
  function walk(value,depth){
    if(!value||typeof value!=="object"||depth>6||seen.has(value))return;
    seen.add(value);
    if(!Array.isArray(value))out.push(value);
    if(Array.isArray(value)){for(const x of value)walk(x,depth+1);}
    else for(const x of Object.values(value))walk(x,depth+1);
  }
  walk(root,0);return out;
}
function parseScore(value){
  const count=x=>x!=null&&typeof x!=="boolean"&&String(x).trim()!==""&&Number.isInteger(Number(x))&&Number(x)>=0;
  if(value==null)return null;
  if(Array.isArray(value))return value.length===2&&value.every(count)?value.map(Number):null;
  if(typeof value==="object"){
    for(const [a,b] of [["team1","team2"],["home","away"],["score1","score2"],
      ["homeScore","awayScore"],["scoreHome","scoreAway"],["team1Score","team2Score"],
      ["team1_score","team2_score"],["home_score","away_score"],["homePoints","awayPoints"],
      ["participant1","participant2"]]){
      if(count(value[a])&&count(value[b]))return [Number(value[a]),Number(value[b])];
    }
    // A nested period or team-statistic result is not the root match score.
    for(const key of ["score","scoreInfo","currentScore","liveScore","matchScore","totalScore"]){
      if(value[key]&&value[key]!==value){const result=parseScore(value[key]);if(result)return result;}
    }
    return null;
  }
  const m=String(value).match(/^\s*(\d{1,3})\s*[:\-]\s*(\d{1,3})\s*$/);
  return m?[Number(m[1]),Number(m[2])]:null;
}
function findLiveScore(ev){
  const objects=collectEventObjects({root:{...(ev.raw||{}), external_live:ev.external_live||{}, live_score:ev.live_score, live_clock:ev.live_clock, live_period:ev.live_period},live:ev.live_fields||{}});
  const direct=parseScore(ev.score);if(direct)return direct;
  for(const obj of objects){
    for(const [key,value] of Object.entries(obj)){
      if(/^(score|scoreInfo|currentScore|result|liveScore|matchScore|totalScore)$/i.test(key)){
        const parsed=parseScore(value);if(parsed)return parsed;
      }
    }
    const home=Object.entries(obj).find(([k,v])=>/^(homeScore|scoreHome|team1Score|team1Points|home_points)$/i.test(k)&&v!=null);
    const away=Object.entries(obj).find(([k,v])=>/^(awayScore|scoreAway|team2Score|team2Points|away_points)$/i.test(k)&&v!=null);
    if(home&&away){const a=Number(home[1]),b=Number(away[1]);if(parseScore([home[1],away[1]]))return [a,b];}
  }
  return null;
}
function findLivePeriod(ev){
  const roots=[ev.raw||{},ev.live_fields||{}];
  const direct=ev.period??ev.external_live?.period??ev.live_period??(ev.raw||{}).period??(ev.raw||{}).periodName;
  const candidates=[direct];
  for(const root of roots)for(const obj of collectEventObjects(root))
    for(const [key,value] of Object.entries(obj))
      if(/^(period|periodNumber|quarter|quarterNumber|gamePart|stageNumber)$/i.test(key))candidates.push(value);
  for(const value of candidates){
    if(value==null)continue;
    if(typeof value==="number"&&Number.isInteger(value)&&value>=1&&value<=8)return value;
    const str=String(value).toLowerCase().trim();
    const m=str.match(/(?:q|quarter|period|период|четверт[а-яё]*)\s*([1-8])(?:\b|$)/i)||str.match(/^([1-8])$/);
    if(m)return Number(m[1]);
    if(/^(?:ot|overtime|extra time|овертайм|дополнительный период)$/i.test(str))return 5;
  }
  const status=String(ev.status||ev.live_fields?.status||ev.raw?.status||"").toLowerCase();
  if(/\b(?:ot|overtime|extra time)\b|овертайм|дополнительн[а-яё]* период/.test(status))return 5;
  return null;
}
function formatElapsedClock(seconds){const n=Math.max(0,Math.round(Number(seconds)||0));return String(Math.floor(n/60)).padStart(2,"0")+":"+String(n%60).padStart(2,"0");}
function humanClockSource(value){const s=String(value||"");return s==="PARI_timer_and_period_consistency"?"Таймер PARI, сверенный с периодом":s||"источник не указан";}
function findLiveClock(ev){
  if(ev?.clock_integrity?.valid===false)return null;
  // Use one source snapshot for score and clock. Wall time is not playing time.
  const period=findLivePeriod(ev);
  // Do not call inferPeriodLengthForForecast here: its provisional-format
  // branch reads findLiveClock. Only explicit/server-normalized duration is safe.
  const length=Number(ev?.period_length_seconds||ev?.external_live?.period_length_seconds||
    findPeriodLengthSeconds(ev)||0);
  const elapsedRaw=ev?.match_elapsed_seconds??ev?.external_live?.match_elapsed_seconds;
  const elapsedBase=elapsedRaw==null?NaN:Number(elapsedRaw);
  if((ev?.clock_source||ev?.live_fields?.clock_source)==="PARI_timer_and_period_consistency"&&
     Number.isFinite(elapsedBase)&&length>=300&&length<=1200&&period>=1&&period<=4){
    const elapsedPeriod=elapsedBase-(period-1)*length;
    if(elapsedPeriod>=0&&elapsedPeriod<=length+2){
      const remaining=Math.max(0,length-Math.min(length,elapsedPeriod));
      return String(Math.floor(remaining/60)).padStart(2,"0")+":"+String(Math.floor(remaining%60)).padStart(2,"0");
    }
  }
  // ev.clock and external_live.clock are normalized countdowns. Do not
  // interpret PARI live_fields.timer as a countdown: it is a match timer.
  const clockBlocked=ev?.clock_integrity?.valid===false;
  const candidates=clockBlocked?[]:[ev.clock,ev.external_live?.clock,ev.live_clock];
  const roots=clockBlocked?[]:[ev.raw||{},ev.live_fields||{}];
  const allowed=/^(clock|countdown|timeRemaining|remainingTime|periodClock|period_clock|time_remaining|remaining_time|remaining_seconds|clock_seconds|countdown_seconds|currentPeriodTime|periodTime|time_left|timeLeft)$/i;
  for(const root of roots){
    for(const obj of collectEventObjects(root)){
      for(const [key,value] of Object.entries(obj))if(allowed.test(key))candidates.push(value);
    }
  }
  for(const value of candidates){
    if(value==null)continue;
    let candidate=value;
    if(candidate&&typeof candidate==="object"){
      candidate=candidate.remaining??candidate.remainingTime??candidate.seconds??candidate.value??candidate.clock??candidate.time;
    }
    if(candidate==null)continue;
    const text=String(candidate).trim();
    if(/^\d{4}-\d{2}-\d{2}[T ]/.test(text))continue;
    const m=text.match(/^(\d{1,2}):([0-5]\d)$/);
    if(m){
      const seconds=Number(m[1])*60+Number(m[2]);
      if(seconds<=(length||1200))return m[1].padStart(2,"0")+":"+m[2];
      continue;
    }
    if(typeof candidate==="number"||/^\d{1,4}$/.test(text)){
      const seconds=Number(candidate);
      if(Number.isInteger(seconds)&&seconds>=0&&seconds<=(length||1200))
        return String(Math.floor(seconds/60)).padStart(2,"0")+":"+String(seconds%60).padStart(2,"0");
    }
  }
  // Fallback only for server-confirmed cumulative PARI timers.
  if(ev?.timer_semantics_verified===true&&Number.isFinite(elapsedBase)&&length>=300&&length<=1200&&period>=1&&period<=4){
    const elapsedPeriod=elapsedBase-(period-1)*length;
    if(elapsedPeriod>=0&&elapsedPeriod<=length+2){
      const remaining=Math.max(0,length-Math.min(length,elapsedPeriod));
      return String(Math.floor(remaining/60)).padStart(2,"0")+":"+String(Math.floor(remaining%60)).padStart(2,"0");
    }
  }
  return null;
}
function estimateLiveTotal(ev, score, period, clock){
  const live=ev.external_live||{};
  const length=Number(live.period_length_seconds||0);
  const periodCount=Number(live.period_count||inferPeriodLengthForForecast(ev)?.periods||4);
  if(!score||!period||!clock||!Number.isFinite(length)||length<300||length>1200||![2,4].includes(periodCount))return null;
  const match=String(clock).match(/^(\d{1,2}):([0-5]\d)$/);
  if(!match)return null;
  const remaining=Number(match[1])*60+Number(match[2]);
  if(remaining>length)return null;
  const elapsed=(Number(period)-1)*length+(length-remaining);
  if(elapsed<=0)return null;
  const total=score[0]+score[1];
  const projection=total/elapsed*(length*periodCount);
  if(!Number.isFinite(projection)||projection<=0)return null;
  const remainingExpected=Math.max(0,projection-total);
  const sigma=Math.max(6,Math.sqrt(Math.max(remainingExpected,1))*1.30+remainingExpected*0.08);
  const margin=1.2816*sigma;
  const elapsedMinutes=elapsed/60,remainingSeconds=length*periodCount-elapsed;
  return {current:total,projection:Math.round(projection*10)/10,
    low:Math.max(total,Math.round(projection-margin)),high:Math.round(projection+margin),
    sigma:Math.round(sigma*10)/10,elapsed:Math.round(elapsedMinutes*10)/10,
    elapsed_minutes:Math.round(elapsedMinutes*10)/10,
    remaining_minutes:Math.round(remainingSeconds/60*10)/10,
    pace_per_min:Math.round((total/elapsedMinutes)*100)/100,
    expected_remaining_points:Math.round(remainingExpected*10)/10,
    elapsed_seconds:elapsed,remaining_seconds:remainingSeconds,
    period_elapsed_seconds:length-remaining};
}

function recentTempoFromSnapshots(ev,period,clock,lengthSeconds=null){
  const length=Number(lengthSeconds||ev?.period_length_seconds||ev?.external_live?.period_length_seconds||0);
  const periodNumber=Number(period||findLivePeriod(ev)||0);
  if(!length||!periodNumber)return {applied:false,reason:"не подтверждён формат или период"};
  const formatInfo=inferPeriodLengthForForecast(ev||{});
  if(String(formatInfo?.method||"").includes("предварительно"))
    return {applied:false,reason:"длительность периода предварительная"};
  const parseClock=value=>{
    const m=String(value||"").match(/^(\d{1,2}):([0-5]\d)$/);
    return m?Number(m[1])*60+Number(m[2]):null;
  };
  const parseScore=value=>{
    if(Array.isArray(value)&&value.length>=2){
      const h=Number(value[0]),a=Number(value[1]);
      return Number.isFinite(h)&&Number.isFinite(a)?[h,a]:null;
    }
    if(typeof value==="string"){
      try{return parseScore(JSON.parse(value));}catch(_e){return null;}
    }
    return null;
  };
  const snapshots=(Array.isArray(ev?.recent_snapshots)?ev.recent_snapshots:[])
    .filter(x=>Number(x?.period)===periodNumber&&parseClock(x?.clock)!=null&&parseScore(x?.score))
    .map(x=>({capturedAt:Date.parse(x.captured_at||""),remaining:parseClock(x.clock),score:parseScore(x.score)}))
    .filter(x=>Number.isFinite(x.capturedAt));
  const currentScore=findLiveScore(ev),currentRemaining=parseClock(clock||findLiveClock(ev));
  const feedAt=Date.parse(ev?.feed_checked_at_utc||"");
  if(currentScore&&currentRemaining!=null){
    snapshots.push({capturedAt:Number.isFinite(feedAt)?feedAt:Date.now(),remaining:currentRemaining,score:[Number(currentScore[0]),Number(currentScore[1])]});
  }
  snapshots.sort((a,b)=>a.capturedAt-b.capturedAt);
  const latest=snapshots[snapshots.length-1];
  if(!latest||Date.now()-latest.capturedAt>120000)
    return {applied:false,reason:"последний снимок старше 2 минут"};
  let anchor=null,bestDistance=Infinity;
  for(const candidate of snapshots.slice(0,-1)){
    const wallSeconds=(latest.capturedAt-candidate.capturedAt)/1000;
    const gameSeconds=candidate.remaining-latest.remaining;
    if(wallSeconds<180||wallSeconds>600||gameSeconds<180||gameSeconds>300)continue;
    const distance=Math.abs(wallSeconds-300)+Math.abs(gameSeconds-300);
    if(distance<bestDistance){bestDistance=distance;anchor={...candidate,wallSeconds,gameSeconds};}
  }
  if(!anchor)return {applied:false,reason:"нужно не менее 3–5 минут согласованных снимков"};
  const homeDelta=latest.score[0]-anchor.score[0],awayDelta=latest.score[1]-anchor.score[1];
  const scoreDelta=homeDelta+awayDelta;
  if(homeDelta<0||awayDelta<0||scoreDelta<0)
    return {applied:false,reason:"обнаружена коррекция счёта в окне"};
  const recentRate=scoreDelta/(anchor.gameSeconds/60);
  const elapsedAtAnchor=(periodNumber-1)*(length/60)+(length-anchor.remaining)/60;
  const baselineRate=(anchor.score[0]+anchor.score[1])/Math.max(elapsedAtAnchor,0.1);
  if(!(baselineRate>0))return {applied:false,reason:"нет положительного базового темпа"};
  const rawChange=(recentRate/baselineRate-1)*100;
  return {applied:true,source:"rolling_3_5_min",window_game_seconds:anchor.gameSeconds,
    window_wall_seconds:anchor.wallSeconds,score_delta:scoreDelta,home_delta:homeDelta,away_delta:awayDelta,
    recent_rate:recentRate,baseline_rate:baselineRate,rawChange,
    home_rate:homeDelta/(anchor.gameSeconds/60),away_rate:awayDelta/(anchor.gameSeconds/60),
    confidence:anchor.gameSeconds>=240?"средняя":"ограниченная"};
}

function dynamicScenarioMonteCarlo(current,mu,lines=[],seedText="",ev=null,period=null,clock=null,kind="match",simulations=100000){
  const n=Math.max(1000,Math.min(100000,Math.floor(Number(simulations)||100000)));let seed=2166136261;
  for(const ch of String(seedText))seed=Math.imul(seed^ch.charCodeAt(0),16777619)>>>0;
  const random=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return (seed+1)/4294967297;};
  const poisson=lambda=>{
    if(lambda<=0)return 0;
    if(lambda>35){const u=Math.max(random(),1e-12),v=random(),z=Math.sqrt(-2*Math.log(u))*Math.cos(2*Math.PI*v);return Math.max(0,Math.round(lambda+Math.sqrt(lambda)*z));}
    const limit=Math.exp(-lambda);let product=1,k=0;do{k++;product*=random();}while(product>limit&&k<1000);return k-1;
  };
  const info=inferPeriodLengthForForecast(ev||{}),length=Number(ev?.period_length_seconds||ev?.external_live?.period_length_seconds||info?.seconds||0);
  const completed=[];
  if(kind==="match"&&length>0)for(let i=0;i<Math.max(0,Number(period||1)-1);i++){const q=readPeriodScore(ev,i);if(Number.isFinite(q)&&q>0)completed.push(q);}
  const score=findLiveScore(ev),pair=period?currentQuarterScore(ev,Number(period),score):null,qCurrent=pair?pair.pair[0]+pair.pair[1]:null;
  const cm=String(clock||"").match(/^([0-9]{1,2}):([0-5][0-9])$/),qElapsed=cm&&length?length-(Number(cm[1])*60+Number(cm[2])):0;
  const rates=[];
  if(completed.length&&length>0){
    const avg=completed.reduce((a,b)=>a+b,0)/completed.length,last=completed[completed.length-1];
    rates.push({value:clampForecast(last/Math.max(avg,1)-1,-0.35,0.35),weight:0.55});
    if(completed.length>=2){const prior=completed.slice(0,-1).reduce((a,b)=>a+b,0)/(completed.length-1);rates.push({value:clampForecast(last/Math.max(prior,1)-1,-0.35,0.35),weight:0.25});}
  }
  if(qCurrent!=null&&qElapsed>=180&&length>0){
    const baseline=completed.length?completed.reduce((a,b)=>a+b,0)/completed.length:(score&&period>1?((score[0]+score[1])/Math.max((Number(period)-1)*length/60,1))*(length/60):null);
    if(baseline>0)rates.push({value:clampForecast((qCurrent/(qElapsed/60))/ (baseline/(length/60))-1,-0.35,0.35),weight:0.20});
  }
  const trend=rates.length?rates.reduce((a,x)=>a+x.value*x.weight,0)/rates.reduce((a,x)=>a+x.weight,0):0;
  const recentTempo=recentTempoFromSnapshots(ev,period,clock,length);
  const momentum=recentTempo.applied?clampForecast(recentTempo.rawChange/100,-0.25,0.25):clampForecast(trend,-0.25,0.25);
  const pFast=clampForecast(0.25+momentum*0.55,0.12,0.40),pSlow=clampForecast(0.25-momentum*0.25,0.16,0.34),pBase=Math.max(0.20,1-pFast-pSlow);
  const norm=pSlow*0.78+pBase+pFast*1.22;
  const scenarios=[{name:"Замедление",factor:0.78,probability:pSlow},{name:"Базовый темп",factor:1,probability:pBase},{name:"Ускорение",factor:1.22,probability:pFast}];
  const outcomes=new Array(n),scenarioMeans=new Array(n);
  for(let i=0;i<n;i++){
    const u=random(),sc=u<pSlow?scenarios[0]:(u<pSlow+pBase?scenarios[1]:scenarios[2]);
    const lambda=Math.max(0,mu*sc.factor/norm);
    scenarioMeans[i]=current+lambda;
    outcomes[i]=Math.max(current,current+poisson(lambda));
  }
  // Preserve the identical seeded sample, but sort its distinct score values
  // rather than 100,000 repeated outcomes for every live event.
  const frequencies=new Map();
  for(const total of outcomes)frequencies.set(total,(frequencies.get(total)||0)+1);
  let cursor=0;
  for(const total of [...frequencies.keys()].sort((a,b)=>a-b)){
    const end=cursor+frequencies.get(total);outcomes.fill(total,cursor,end);cursor=end;
  }
  const bound=(value,inclusive)=>{
    let lo=0,hi=n;
    while(lo<hi){const mid=(lo+hi)>>>1;
      if(outcomes[mid]<value||(inclusive&&outcomes[mid]===value))lo=mid+1;else hi=mid;
    }
    return lo;
  };
  const quantile=q=>outcomes[Math.min(n-1,Math.max(0,Math.ceil(q*n)-1))];
  const probabilities=(lines||[]).filter(x=>Number.isFinite(Number(x.line))).map(x=>{
    const line=Number(x.line),under=bound(line,false),upper=bound(line,true);
    const over=n-upper,push=upper-under;
    const pOver=over/n,pUnder=under/n,pPush=push/n,decisive=over+under,conditionalOver=decisive?over/decisive:0.5;
    return {...x,pOver,pUnder,pPush,
      direction:conditionalOver>=0.57?"ТБ":conditionalOver<=0.43?"ТМ":"без выраженного преимущества",
      edge:Math.abs(conditionalOver-0.5)};
  });
  const sampleMean=outcomes.reduce((sum,x)=>sum+x,0)/n;
  const variance=outcomes.reduce((sum,x)=>sum+(x-sampleMean)**2,0)/n;
  const scenarioMean=scenarioMeans.reduce((sum,x)=>sum+x,0)/n;
  const meanUncertaintyVariance=scenarioMeans.reduce((sum,x)=>sum+(x-scenarioMean)**2,0)/n;
  return {simulations:n,mu:Math.round(mu*100)/100,mean:sampleMean,variance,meanUncertaintyVariance,meanUncertaintySd:Math.sqrt(meanUncertaintyVariance),low80:quantile(.10),high80:quantile(.90),low95:quantile(.025),high95:quantile(.975),probabilities,scenarios:scenarios.map(x=>({name:x.name,probability:x.probability*100,multiplier:x.factor/norm})),momentum:Math.round(momentum*1000)/10,momentum_source:recentTempo.applied?"rolling_3_5_min":"period_history_fallback",recent_tempo:recentTempo.applied?recentTempo:null,method:"Экспериментальная смесь сценариев · не калибрована",research_scheme:true,calibration_status:"not_calibrated",momentum_rule:recentTempo.applied?"actual score/clock delta over a 3–5 game-minute window vs pre-window match pace; no blended period weights":"fallback: 55% last-period-vs-prior-average + 25% last-period-vs-earlier-average + 20% current-period-vs-baseline; clamp ±25%; experimental weights",scenario_weight_rule:"pFast=clamp(0.25+0.55×momentum,0.12,0.40); pSlow=clamp(0.25−0.25×momentum,0.16,0.34); pBase=1−pFast−pSlow; normalize scenario multipliers to preserve mean"};
}
function poissonMonteCarlo(current, mu, lines=[], seedText="") {
  const n=100000;
  let seed=2166136261;
  for(const ch of String(seedText)) seed=Math.imul(seed^ch.charCodeAt(0),16777619)>>>0;
  const random=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return (seed+1)/4294967297;};
  const outcomes=[];
  for(let i=0;i<n;i++){
    const limit=Math.exp(-Math.max(0,mu));let product=1,k=0;
    do{k++;product*=random();}while(product>limit&&k<1000);
    outcomes.push(current+k-1);
  }
  outcomes.sort((a,b)=>a-b);
  const quantile=q=>outcomes[Math.min(n-1,Math.max(0,Math.ceil(q*n)-1))];
  const probs=(lines||[]).map(x=>{
    const line=Number(x.line),wins=outcomes.reduce((sum,total)=>sum+(total>line?1:0),0);
    const over=wins/n;
    return {...x,pOver:over,pUnder:1-over,
      direction:over>=0.57?"ТБ":(over<=0.43?"ТМ":"без выраженного преимущества"),
      edge:Math.max(over,1-over)-0.5};
  });
  return {simulations:n,mu:Math.round(mu*100)/100,low80:quantile(.10),high80:quantile(.90),
    low95:quantile(.025),high95:quantile(.975),probabilities:probs};
}
function clampForecast(value,min,max){return Math.max(min,Math.min(max,value));}
function readPeriodScorePair(ev,index){
  const parsePair=row=>{
    if(Array.isArray(row)&&row.length>=2){
      const a=Number(row[0]),b=Number(row[1]);
      if(Number.isFinite(a)&&Number.isFinite(b)&&a>=0&&b>=0)return [a,b];
    }
    if(row&&typeof row==="object"){
      const a=Number(row.home??row.homeScore??row.home_score??row.c1??row.team1??row.team1Score??row.team1_score);
      const b=Number(row.away??row.awayScore??row.away_score??row.c2??row.team2??row.team2Score??row.team2_score);
      if(Number.isFinite(a)&&Number.isFinite(b)&&a>=0&&b>=0)return [a,b];
    }
    return null;
  };
  const sources=[ev?.period_scores,ev?.external_live?.period_scores,ev?.live_fields?.period_scores,ev?.raw?.period_scores,ev?.raw?.live_fields?.period_scores];
  for(const scores of sources){
    const row=Array.isArray(scores)?scores[index]:(scores&&typeof scores==="object"?(scores[String(index+1)]??scores[index]):null);
    const pair=parsePair(row);
    if(pair)return pair;
  }
  // PARI's normalized timeline has an explicit period number; missing quarters
  // must not shift the following quarter into the wrong slot.
  const timelines=[ev?.match_timeline,ev?.external_live?.match_timeline,ev?.raw?.match_timeline];
  for(const timeline of timelines){
    if(!Array.isArray(timeline))continue;
    const row=timeline.find(item=>Number(item?.period??item?.quarter??item?.periodNumber)===index+1);
    const pair=parsePair(row);
    if(pair)return pair;
  }
  return null;
}
function readPeriodScore(ev,index){
  const pair=readPeriodScorePair(ev,index);
  return pair?pair[0]+pair[1]:null;
}
function validateScoreTimeline(ev,matchScore,period){
  if(!Array.isArray(matchScore)||!Number.isInteger(Number(period))||Number(period)<1)
    return {valid:false,checked:false,reason:"нет счёта или периода"};
  const currentPair=readPeriodScorePair(ev,Number(period)-1);
  if(!currentPair)return {valid:true,checked:false,reason:"счёт периода не передан отдельно"};
  let home=currentPair[0],away=currentPair[1];
  for(let i=0;i<Number(period)-1;i++){
    const pair=readPeriodScorePair(ev,i);
    if(!pair)return {valid:true,checked:false,reason:"не все завершённые периоды доступны для сверки"};
    home+=pair[0];away+=pair[1];
  }
  if(home!==Number(matchScore[0])||away!==Number(matchScore[1]))
    return {valid:false,checked:true,reason:"сумма очков по периодам "+home+":"+away+" не совпадает с общим счётом "+matchScore[0]+":"+matchScore[1]};
  return {valid:true,checked:true,reason:"сумма периодов совпадает с общим счётом"};
}
function currentQuarterScore(ev,period,matchScore){
  const direct=readPeriodScorePair(ev,period-1);
  if(direct)return {pair:direct,source:"PARI/внешний источник · счёт текущей четверти"};
  if(!Array.isArray(matchScore)||matchScore.length<2)return null;
  // In Q1 the match score is also the current-quarter score. This is exact,
  // not an estimate, provided the event is confirmed to be in period one.
  if(Number(period)===1){
    const home=Number(matchScore[0]),away=Number(matchScore[1]);
    if(Number.isFinite(home)&&Number.isFinite(away)&&home>=0&&away>=0)
      return {pair:[home,away],source:"общий счёт матча · первая четверть"};
    return null;
  }
  if(!Number.isInteger(Number(period))||period<2||period>4)return null;
  let previousHome=0,previousAway=0;
  for(let i=0;i<period-1;i++){
    const pair=readPeriodScorePair(ev,i);
    if(!pair)return null;
    previousHome+=pair[0];previousAway+=pair[1];
  }
  const home=Number(matchScore[0])-previousHome,away=Number(matchScore[1])-previousAway;
  if(!Number.isFinite(home)||!Number.isFinite(away)||home<0||away<0)return null;
  return {pair:[home,away],source:"расчёт из общего счёта минус завершённые четверти"};
}
function applyGameContext(estimate,ev,period,clock){
  const factors=[];
  if(!estimate||!Number.isFinite(estimate.projection)||!Number.isFinite(estimate.current))
    return {estimate,factors,adjustment:1};
  const length=Number(ev.period_length_seconds||ev.external_live?.period_length_seconds||inferPeriodLengthForForecast(ev)?.seconds||0);
  const count=Number(ev.external_live?.period_count||inferPeriodLengthForForecast(ev)?.periods||4);
  const totalSeconds=length*count;
  const elapsed=Number(estimate.elapsed_seconds||Number(estimate.elapsed||0)*60);
  const remaining=Math.max(0,totalSeconds-elapsed);
  const baseMu=Math.max(0,estimate.projection-estimate.current);
  let multiplier=1;
  // Quarter tempo/momentum is consumed once by dynamicScenarioMonteCarlo.
  // Do not also move the forecast mean here; that would double-count the same signal.
  const score=findLiveScore(ev);
  if(Number(period)===count&&score&&remaining>0){
    const margin=Math.abs(Number(score[0])-Number(score[1]));
    let delta=1;
    if(remaining<=180&&margin<=8)delta=1.08;
    else if(remaining<=360&&margin<=8)delta=1.04;
    else if(remaining<=180&&margin>=16)delta=0.94;
    else if(remaining<=360&&margin>=16)delta=0.96;
    if(delta!==1){
      multiplier*=delta; // Existing research heuristic retained pending a separately evaluated replacement.
      factors.push((margin<=8?"вероятность тактических фолов в близкой концовке":"риск замедления при крупном преимуществе")+" ("+Math.round((delta-1)*100)+"%; эвристика, не обученный коэффициент)");
    }
  }
  multiplier=clampForecast(multiplier,0.82,1.20);
  return {estimate:{...estimate,projection:Math.round((estimate.current+baseMu*multiplier)*10)/10},
    factors,adjustment:multiplier,remainingSeconds:remaining};
}
function parseStatCount(value){
  if(value==null)return null;
  if(typeof value==="object"){
    for(const key of ["current","value","total","count","displayValue","display_value","made","attempted","score"]){
      if(value[key]!=null){const parsed=parseStatCount(value[key]);if(parsed)return parsed;}
    }
    return null;
  }
  if(typeof value==="number"&&Number.isFinite(value))return {value,attempts:null};
  const text=String(value).trim().replace(/,/g,".");
  const pair=text.match(/^(\d+(?:\.\d+)?)\s*[-/：:]\s*(\d+(?:\.\d+)?)$/);
  if(pair)return {value:Number(pair[1]),attempts:Number(pair[2])};
  const single=text.match(/^\d+(?:\.\d+)?$/);
  return single?{value:Number(text),attempts:null}:null;
}
function calculationStatRows(ev,period=null){
  const rows=period==null?(ev?.external_statistics||[]):[
    ...(ev?.period_statistics||[]).filter(r=>Number(r.period)===Number(period)),
    // During Q1 the match and period horizons are identical. A verified
    // match-scoped boxscore is therefore usable even if no Q1 copy is sent.
    ...(Number(period)===1&&Number(ev?.period)===1?(ev?.external_statistics||[])
      .filter(r=>r.target!=='period'&&r.target_period==null&&r.period==null)
      .map(r=>({...r,period:1,target:'period',target_period:1,period_scope_derived:'first_period_equals_match'})):[])
  ];
  const sourceRank=r=>({'PARI':4,'PARI-PBP':4,'PARI-SSIS':4,'SofaScore':3,'SportScore':2,'derived':1}[r.source]||0);
  return rows.filter(r=>{
    if(!r||r.calculation_eligible===false)return false;
    if(period==null&&(r.target==='period'||r.target_period!=null))return false;
    if(r.completed_period_verified!==true&&['stale','timestamp_unparseable','source_timestamp_unavailable','future_timestamp'].includes(r.freshness_status))return false;
    if(r.match_status==='not_confirmed')return false;
    const observed=Date.parse(r.observed_at_utc||'');
    if(Number.isFinite(observed)&&r.completed_period_verified!==true&&(Date.now()-observed>60000||observed-Date.now()>5000))return false;
    return true;
  }).sort((a,b)=>sourceRank(b)-sourceRank(a)||(Date.parse(b.observed_at_utc)||0)-(Date.parse(a.observed_at_utc)||0));
}
function liveShootingContext(ev,estimate){
  const stats=calculationStatRows(ev).slice().reverse();
  if(!stats.length||!estimate?.elapsed_seconds)return {adjustment:1,factors:[],quality:"нет пригодных показателей бросков"};
  const sides={home:{},away:{}};
  const set=(side,key,value)=>{const parsed=parseStatCount(value);if(parsed)sides[side][key]=parsed;};
  for(const row of stats){
    if(!row||!row.metric_key)continue;
    const key=String(row.metric_key).toLowerCase();
    for(const side of ["home","away"]){
      const value=row[side];
      if(["field_goals","three_pointers","two_pointers","free_throws"].includes(key)){
        const parsed=parseStatCount(value);
        if(parsed){sides[side][key+"_made"]=parsed.value;if(parsed.attempts!=null)sides[side][key+"_attempted"]=parsed.attempts;}
      } else if(/^(field_goals|three_pointers|two_pointers|free_throws)_(made|attempted)$/.test(key)){
        set(side,key,value);
      }
    }
  }
  let weightedEfg=0,totalAttempts=0,pointsFromBox=0,completeTeams=0;
  for(const side of ["home","away"]){
    const x=sides[side];
    const fgm=x.field_goals_made??((x.two_pointers_made??0)+(x.three_pointers_made??0));
    const fga=x.field_goals_attempted??((x.two_pointers_attempted??0)+(x.three_pointers_attempted??0));
    const tpm=x.three_pointers_made??0;
    const ftm=x.free_throws_made??0;
    if(Number.isFinite(fgm)&&Number.isFinite(fga)&&fga>0&&
       (x.field_goals_attempted!=null||x.two_pointers_attempted!=null||x.three_pointers_attempted!=null)){
      weightedEfg+=(fgm+0.5*tpm)/fga*fga;
      totalAttempts+=fga;
      completeTeams++;
    }
    if(Number.isFinite(fgm))pointsFromBox+=2*fgm+tpm+ftm;
  }
  if(completeTeams<2||totalAttempts<=0)
    return {adjustment:1,factors:[],quality:"недостаточно парных бросковых показателей обеих команд"};
  // Reject a box score that contradicts the authoritative live score.
  const score=findLiveScore(ev),boxError=score?Math.abs(pointsFromBox-(Number(score[0])+Number(score[1]))):Infinity;
  if(!score||boxError>Math.max(6,(Number(score[0])+Number(score[1]))*0.08))
    return {adjustment:1,factors:["бросковая статистика не прошла сверку со счётом — не использована"],quality:"расхождение со счётом"};
  const efg=weightedEfg/totalAttempts;
  // Descriptive shooting context only. A league-neutral percentage is not a learned prior.
  const adjustment=1; // No universal 50% shooting baseline or untrained mean multiplier.
  return {
    adjustment,
    factors:["эффективность бросков eFG "+(efg*100).toFixed(1)+"% · диагностика; будущая реализация оценивается отдельно при полных данных"],
    quality:"сверено со счётом (ошибка "+boxError+" оч.)",
    efg:Math.round(efg*1000)/1000,
    boxScorePoints:pointsFromBox
  };
}
function liveStatisticsAnalysis(ev){
  const rows=Array.isArray(ev?.external_statistics)?ev.external_statistics:[];
  const result=[];
  const aliases={
    possessions:["possessions","possession"],fouls:["fouls","personal_fouls","team_fouls"],
    turnovers:["turnovers"],rebounds:["rebounds"],offensive_rebounds:["offensive_rebounds"],
    defensive_rebounds:["defensive_rebounds"],assists:["assists"],steals:["steals"],blocks:["blocks"],
    three_pointers:["three_pointers","three_pointers_made"],two_pointers:["two_pointers","two_pointers_made"],
    free_throws:["free_throws","free_throws_made"],field_goals:["field_goals","field_goals_made"]
  };
  const read=(keys)=>{
    const row=rows.find(x=>keys.includes(String(x?.metric_key||"").toLowerCase()));
    if(!row)return null;
    const h=parseStatCount(row.home),v=parseStatCount(row.away);
    if(!h||!v)return null;
    return {home:h,away:v,name:row.name||keys[0]};
  };
  for(const [key,labels] of Object.entries(aliases)){
    const x=read(labels);if(!x)continue;
    const h=x.home.value,a=x.away.value;
    if(!Number.isFinite(h)||!Number.isFinite(a))continue;
    const diff=h-a;
    let note="";
    if(key==="possessions")note=diff>2?"больше владений у первой команды":diff< -2?"больше владений у второй команды":"по владениям равенство";
    else if(key==="fouls")note=diff>2?"первая команда чаще фолит":diff< -2?"вторая команда чаще фолит":"по фолам близко";
    else if(key==="turnovers")note=diff>2?"у первой команды больше потерь":diff< -2?"у второй команды больше потерь":"по потерям близко";
    else if(key==="rebounds"||key==="offensive_rebounds")note=diff>2?"преимущество первой команды на щите":diff< -2?"преимущество второй команды на щите":"подборы близки";
    else if(key==="assists")note=diff>2?"у первой команды больше результативных передач":diff< -2?"у второй команды больше результативных передач":"по передачам близко";
    else if(key==="steals"||key==="blocks")note=diff>1?"выше у первой команды":diff< -1?"выше у второй команды":"показатели близки";
    else continue;
    result.push(x.name+": "+h+" : "+a+" — "+note);
  }
  const score=findLiveScore(ev);
  const shot=liveShootingContext(ev,{elapsed_seconds:1});
  if(shot.efg!=null)result.unshift("Эффективность бросков eFG: "+(shot.efg*100).toFixed(1)+"%; данные сверены с текущим счётом.");
  else if(shot.quality)result.push("Броски: "+shot.quality+".");
  return result;
}

function advancedMatchCalculations(ev,estimate,period,clock,possession,quarterForecast){
  const out=[],fmt=(x,d=1)=>Number.isFinite(Number(x))?Number(x).toFixed(d):"—";
  const length=Number(ev?.period_length_seconds||ev?.external_live?.period_length_seconds||inferPeriodLengthForForecast(ev)?.seconds||0);
  const completed=[];
  for(let i=0;i<Math.max(0,Number(period||1)-1);i++){
    const total=readPeriodScore(ev,i);
    if(Number.isFinite(total))completed.push(total);
  }
  if(completed.length>=2){
    const avg=completed.reduce((a,b)=>a+b,0)/completed.length;
    const variance=completed.reduce((a,b)=>a+(b-avg)**2,0)/completed.length;
    const sd=Math.sqrt(variance),cv=avg>0?sd/avg*100:null;
    const periodUnit=Number(ev?.external_live?.period_count||inferPeriodLengthForForecast(ev)?.periods||4)===2?"половины":"Q";
    out.push({name:periodUnit==="Q"?"Средний тотал Q":"Средний тотал половины",value:fmt(avg),detail:"σ "+fmt(sd)+" · разброс "+fmt(cv,1)+"%"});
    const prior=completed.slice(0,-1),priorAvg=prior.reduce((a,b)=>a+b,0)/prior.length,last=completed[completed.length-1];
    if(priorAvg>0)out.push({name:periodUnit==="Q"?"Динамика последней Q":"Динамика последней половины",value:(last>=priorAvg?"+":"")+fmt((last/priorAvg-1)*100,1)+"%",detail:fmt(last)+" оч. · до этого "+fmt(priorAvg)+" оч./"+periodUnit});
  }
  const matchElapsed=Number(estimate?.elapsed_seconds||0),matchCurrent=Number(estimate?.current||0);
  const matchRate=matchElapsed>0?matchCurrent/(matchElapsed/60):null;
  const qMatch=Number(period)>0?currentQuarterScore(ev,Number(period),findLiveScore(ev)):null;
  const dynamics=liveTempoDynamics(ev,estimate,period,clock,"match");
  if(dynamics.applied){
    out.push({name:"Коэффициент ускорения / спада",value:(dynamics.rawChange>=0?"+":"")+fmt(dynamics.rawChange,1)+"%",
      detail:(dynamics.rolling?"последние 3–5 мин · ":"текущий период · ")+"темп "+fmt(dynamics.currentRate,2)+" · база "+fmt(dynamics.baselineRate,2)+" оч./мин"+(dynamics.recent_tempo?" · команды "+fmt(dynamics.recent_tempo.home_rate,2)+":"+fmt(dynamics.recent_tempo.away_rate,2):"")});
    out.push({name:"Диагностический индекс темпа",value:"×"+fmt(dynamics.factor,3),
      detail:"Не сдвигает средний прогноз. Импульс MC "+(Number(estimate?.poisson?.momentum||0)>=0?"+":"")+fmt(estimate?.poisson?.momentum||0,1)+"% меняет веса сценариев · "+dynamics.confidence});
  }else out.push({name:"Ускорение / спад",value:"не рассчитано",detail:dynamics.reason});
  const qClock=String(clock||"").match(/^(\d{1,2}):([0-5]\d)$/);
  const qElapsed=length>0&&qClock?length-(Number(qClock[1])*60+Number(qClock[2])):null;
  const formatUnverified=String(inferPeriodLengthForForecast(ev)?.method||"").includes("предварительно");
  if(qMatch&&qElapsed>=120&&matchRate>0&&!formatUnverified){
    const qRate=(qMatch.pair[0]+qMatch.pair[1])/(qElapsed/60);
    out.push({name:"Ускорение / замедление",value:(qRate>=matchRate?"+":"")+fmt((qRate/matchRate-1)*100,1)+"%",detail:"Q "+fmt(qRate,2)+" · матч "+fmt(matchRate,2)+" оч./мин"});
  }
  if(possession?.applied&&Number.isFinite(Number(possession.projection))&&Number.isFinite(Number(estimate?.projection))){
    const delta=Number(possession.projection)-Number(estimate.projection);
    out.push({name:"Владения vs темп",value:(delta>=0?"+":"")+fmt(delta)+" оч.",detail:"Владения "+fmt(possession.projection)+" · темп "+fmt(estimate.projection)});
  }
  const hp=Number(possession?.homePointsPerPossession),ap=Number(possession?.awayPointsPerPossession);
  if(possession?.applied&&Number.isFinite(hp)&&Number.isFinite(ap))
    out.push({name:"Разница PPP",value:(hp>=ap?"+":"")+fmt(hp-ap,3),detail:"Команда 1 "+fmt(hp,3)+" · команда 2 "+fmt(ap,3)});
  if(quarterForecast?.ready&&Number.isFinite(Number(quarterForecast.projection))&&Number.isFinite(Number(quarterForecast.current)))
    out.push({name:isTwentyMinuteHalves(ev)?"Прогноз текущего тайма":"Прогноз текущей Q",value:fmt(quarterForecast.projection)+" оч.",detail:"Сейчас "+fmt(quarterForecast.current,0)+" · диапазон 80% "+fmt(quarterForecast.low80,0)+"–"+fmt(quarterForecast.high80,0)});
  const score=findLiveScore(ev);
  if(score)out.push({name:"Разница счёта",value:(score[0]>=score[1]?"+":"")+fmt(score[0]-score[1],0),detail:"Команда 1 "+fmt(score[0],0)+" · команда 2 "+fmt(score[1],0)});
  return out;
}

function possessionModelContext(ev,estimate,period,clock){
  if((ev.statistics_quality?.conflicts||[]).length)return {applied:false,reason:"конфликт исходной статистики"};
  const rows=calculationStatRows(ev);
  const usedRows=new Set();
  const aliases={
    fga:["field_goals_attempted","field_goal_attempts","field_goals_attempts","field_goal_attempted","fga","fg_attempted","fg_attempts","field_goals"],
    fgm:["field_goals_made","fgm","field_goals"],
    oreb:["offensive_rebounds","offensive_rebound","offensive_rebound_count","oreb"],
    dreb:["defensive_rebounds","defensive_rebound","dreb"],rebounds:["rebounds","total_rebounds"],
    tov:["turnovers","turnover","lost_balls","turnover_count"],
    fta:["free_throws_attempted","free_throw_attempts","free_throw_attempts_total","free_throw_attempted","fta","free_throws"],
    ftm:["free_throws_made","ftm","free_throws"],
    poss:["possessions","possession","team_possessions","total_possessions","ball_possessions","possession_count","team_possession","possessions_total","total_possession"],
    twoMade:["two_pointers_made","2pt_made","two_pointers"],twoAtt:["two_pointers_attempted","2pt_attempted","two_point_attempts"],
    threeMade:["three_pointers_made","3pt_made","three_pointers"],threeAtt:["three_pointers_attempted","3pt_attempted","three_point_attempts"],
    assists:["assists","assist"],steals:["steals","steal"],blocks:["blocks","block"],fouls:["personal_fouls","team_fouls","fouls","foul"]
  };
  const normalizeKey=value=>String(value||"").toLowerCase().replace(/ё/g,"е").replace(/[^a-z0-9]+/g,"_").replace(/^_|_$/g,"").replace(/_+/g,"_");
  const rowFor=keys=>{
    const matches=rows.filter(x=>keys.includes(normalizeKey(x?.metric_key||x?.name)));
    const row=matches[0]||null;if(row)usedRows.add(row);return row;
  };
  const read=(side,keys,part="value")=>{
    const row=rowFor(keys);if(!row)return null;
    const key=normalizeKey(row.metric_key||row.name);
    const explicitAttempts=part==="attempts"&&/attempt|^(?:fga|fta)$/.test(key);
    const value=row[side];
    if(value&&typeof value==="object"){
      const attempt=value.attempts??value.attempted??value.attemptsCount??value.attempt_count;
      if(part==="attempts"&&attempt!=null&&Number.isFinite(Number(attempt)))return Number(attempt);
      const made=value.made??value.scored??value.current??value.value??value.total??value.count??value.displayValue??value.display_value;
      if(made!=null){
        const parsed=parseStatCount(made);
        if(parsed)return part==="attempts"?(parsed.attempts??(explicitAttempts?parsed.value:null)):parsed.value;
      }
    }
    const parsed=parseStatCount(value);if(!parsed)return null;
    if(part==="attempts")return parsed.attempts??(explicitAttempts?parsed.value:null);
    return Number.isFinite(parsed.value)?parsed.value:null;
  };
  const sides={home:{},away:{}};
  for(const side of ["home","away"]){
    for(const [key,names] of Object.entries(aliases)){
      const isAttempt=["fga","fta","twoAtt","threeAtt"].includes(key);
      const composite=["fga","fta","fgm","ftm","twoMade","twoAtt","threeMade","threeAtt"].includes(key);
      sides[side][key]=read(side,names,composite?(isAttempt?"attempts":"value"):"value");
    }
    if(sides[side].fga==null&&sides[side].twoAtt!=null&&sides[side].threeAtt!=null)sides[side].fga=sides[side].twoAtt+sides[side].threeAtt;
    if(sides[side].fgm==null&&sides[side].twoMade!=null&&sides[side].threeMade!=null)sides[side].fgm=sides[side].twoMade+sides[side].threeMade;
    if(sides[side].twoAtt==null&&sides[side].fga!=null&&sides[side].threeAtt!=null)sides[side].twoAtt=sides[side].fga-sides[side].threeAtt;
    if(sides[side].twoMade==null&&sides[side].fgm!=null&&sides[side].threeMade!=null)sides[side].twoMade=sides[side].fgm-sides[side].threeMade;
    if((sides[side].fga!=null&&sides[side].twoAtt!=null&&sides[side].threeAtt!=null&&sides[side].fga!==sides[side].twoAtt+sides[side].threeAtt)||
       (sides[side].fgm!=null&&sides[side].twoMade!=null&&sides[side].threeMade!=null&&sides[side].fgm!==sides[side].twoMade+sides[side].threeMade))
      return {applied:false,reason:"противоречивые суммы бросков: 2P + 3P не равны FG"};
  }
  const derivedAvailable=["home","away"].every(side=>["fga","oreb","tov","fta"].every(k=>Number.isFinite(sides[side][k])));
  const derived=derivedAvailable?{home:sides.home.fga-sides.home.oreb+sides.home.tov+0.44*sides.home.fta,away:sides.away.fga-sides.away.oreb+sides.away.tov+0.44*sides.away.fta}:null;
  const direct={home:sides.home.poss,away:sides.away.poss};
  let home=null,away=null,method="",qualityNotes=[];
  if(direct.home>0&&direct.away>0){
    home=direct.home;away=direct.away;method="фактические владения PARI/box-score";
    if(derived){
      const gap=Math.max(Math.abs(home-derived.home)/Math.max(derived.home,1),Math.abs(away-derived.away)/Math.max(derived.away,1));
      if(gap>0.30)return {applied:false,reason:"прямые владения расходятся с расчётом по броскам более чем на 30% — данные отправлены на проверку",conflict_percent:Math.round(gap*100)};
      if(gap>0.15)qualityNotes.push("есть расхождение прямых и расчётных владений "+Math.round(gap*100)+"%");
    }
  }else if(derived){
    home=derived.home;away=derived.away;method="расчёт: FGA − OREB + потери + 0,44×FTA";
    qualityNotes.push("прямой показатель владений не получен; использована формула по box-score");
  }else return {applied:false,reason:"не хватает парных данных: владения либо FGA, подборы в нападении, потери и FTA обеих команд"};
  if(!(Number.isFinite(home)&&Number.isFinite(away)&&home>0&&away>0))return {applied:false,reason:"некорректные значения владений"};
  const imbalance=Math.abs(home-away)/Math.max(home,away);
  if(imbalance>0.30)return {applied:false,reason:"разница владений команд выше 30% — проверка качества не пройдена"};
  const score=findLiveScore(ev);if(!score)return {applied:false,reason:"нет подтверждённого счёта"};
  const homePoints=Number(score[0]),awayPoints=Number(score[1]),current=homePoints+awayPoints,possessions=(home+away)/2;
  if(possessions<2||possessions>180)return {applied:false,reason:"значение владений вне допустимого диапазона"};
  const info=inferPeriodLengthForForecast(ev);
  const length=Number(ev?.period_length_seconds||ev?.external_live?.period_length_seconds||info?.seconds||0);
  const count=Number(ev?.external_live?.period_count||info?.periods||4);
  const totalSeconds=length*count,elapsed=Number(estimate?.elapsed_seconds||0);
  if(!length||!elapsed||elapsed>=totalSeconds)return {applied:false,reason:"не хватает подтверждённого времени матча"};
  const elapsedMinutes=elapsed/60,remaining=totalSeconds-elapsed,possPerMinute=possessions/elapsedMinutes,pointsPerPossession=current/possessions;
  if(possPerMinute<0.15||possPerMinute>2.25)return {applied:false,reason:"темп владений неправдоподобен для прошедшего времени"};
  if([homePoints/home,awayPoints/away].some(x=>x<0||x>2.5))return {applied:false,reason:"эффективность очков на владение не прошла проверку"};
  const linearBaseline=current+possPerMinute*(remaining/60)*pointsPerPossession;
  const teamPppHome=homePoints/home,teamPppAway=awayPoints/away;
  const efg=side=>{const x=sides[side],fga=x.fga,fgm=x.fgm??((x.twoMade??0)+(x.threeMade??0)),tpm=x.threeMade;return fga>0&&Number.isFinite(fgm)&&Number.isFinite(tpm)?(fgm+0.5*tpm)/fga:null;};
  const homeEfg=efg("home"),awayEfg=efg("away");
  const metricCoverage=["fga","fgm","oreb","dreb","rebounds","tov","fta","ftm","poss","twoMade","twoAtt","threeMade","threeAtt","assists","steals","blocks","fouls"].filter(k=>sides.home[k]!=null&&sides.away[k]!=null).length;
  const metrics={
    home_ppp:Math.round(teamPppHome*1000)/1000,away_ppp:Math.round(teamPppAway*1000)/1000,
    home_efg:homeEfg==null?null:Math.round(homeEfg*1000)/1000,away_efg:awayEfg==null?null:Math.round(awayEfg*1000)/1000,
    turnover_rate_home:sides.home.tov==null?null:Math.round(sides.home.tov/home*1000)/10,turnover_rate_away:sides.away.tov==null?null:Math.round(sides.away.tov/away*1000)/10,
    offensive_rebounds_home:sides.home.oreb,offensive_rebounds_away:sides.away.oreb,
    rebounds_home:sides.home.rebounds,rebounds_away:sides.away.rebounds,
    free_throw_rate_home:sides.home.fga>0&&sides.home.fta!=null?Math.round(sides.home.fta/sides.home.fga*1000)/10:null,
    free_throw_rate_away:sides.away.fga>0&&sides.away.fta!=null?Math.round(sides.away.fta/sides.away.fga*1000)/10:null,
    three_point_rate_home:sides.home.fga>0&&sides.home.threeAtt!=null?Math.round(sides.home.threeAtt/sides.home.fga*1000)/10:null,
    three_point_rate_away:sides.away.fga>0&&sides.away.threeAtt!=null?Math.round(sides.away.threeAtt/sides.away.fga*1000)/10:null,
    assists_home:sides.home.assists,assists_away:sides.away.assists,fouls_home:sides.home.fouls,fouls_away:sides.away.fouls,
    steals_home:sides.home.steals,steals_away:sides.away.steals,blocks_home:sides.home.blocks,blocks_away:sides.away.blocks
  };
  const priorKeys={twoMade:"two_pointers_made",twoAtt:"two_pointers_attempted",threeMade:"three_pointers_made",
    threeAtt:"three_pointers_attempted",ftm:"free_throws_made",fta:"free_throws_attempted",oreb:"offensive_rebounds",tov:"turnovers"};
  const completedPeriods=[];
  for(let q=1;q<Number(period);q++){
    const periodRows=calculationStatRows(ev,q);
    const box={home:{},away:{}};
    for(const [k,metric] of Object.entries(priorKeys))for(const side of ["home","away"]){
      const candidates=periodRows.filter(r=>r.metric_key===metric);
      const values=candidates.map(r=>{
        const value=r[side],attempt=["twoAtt","threeAtt","fta"].includes(k);
        if(attempt&&value&&typeof value==="object"){
          const n=value.attempts??value.attempted;
          if(n!=null)return Number(n);
        }
        const parsed=parseStatCount(value);return attempt?(parsed?.attempts??parsed?.value):parsed?.value;
      });
      box[side][k]=values.length&&values.every(v=>v===values[0])?values[0]:null;
    }
    for(const side of ['home','away']){
      const value=key=>{const r=periodRows.find(r=>r.metric_key===key);return r?parseStatCount(r[side])?.value:null;};
      if(box[side].twoMade==null&&value('field_goals_made')!=null&&box[side].threeMade!=null)box[side].twoMade=value('field_goals_made')-box[side].threeMade;
      if(box[side].twoAtt==null&&value('field_goals_attempted')!=null&&box[side].threeAtt!=null)box[side].twoAtt=value('field_goals_attempted')-box[side].threeAtt;
    }
    for(const r of periodRows)if(Object.values(priorKeys).includes(r.metric_key)||['field_goals_made','field_goals_attempted'].includes(r.metric_key))usedRows.add(r);
    completedPeriods.push({period:q,durationSeconds:length,score:readPeriodScorePair(ev,q-1),...box});
  }
  const future=window.PARIForecastCore.possessionRemainder({score:[homePoints,awayPoints],home:sides.home,away:sides.away,
    elapsedSeconds:elapsed,totalSeconds,completedPeriods});
  const projected=future.ready?future.projection:linearBaseline;
  const baseline=Math.max(1,Number(estimate?.projection)-current),confidence=qualityNotes.length?"средняя":(direct.home>0&&direct.away>0&&metricCoverage>=8?"высокая":metricCoverage>=5?"средняя":"ограниченная");
  return {applied:future.ready,available:true,reason:future.ready?null:future.reason,
    model:"Possession Engine v3 · экспериментальный",method:future.ready?method+" · "+future.method:method,confidence:"экспериментальная; не калибрована",qualityNotes,metrics,metric_coverage:metricCoverage,
    independentFutureEstimate:future.ready,future,linearBaseline,calibrated:false,
    input_lineage:future.ready?[...usedRows].filter(r=>/^(field_goals|two_pointers|three_pointers|free_throws)(_(made|attempted))?$|^(offensive_rebounds|turnovers)$/.test(r.metric_key)).map(r=>({metric:r.metric_key,period:r.period??null,source:r.source,observed_at_utc:r.observed_at_utc})):[],
    home:Math.round(home*10)/10,away:Math.round(away*10)/10,average:Math.round(possessions*10)/10,imbalance_percent:Math.round(imbalance*100),
     projectionExact:projected,expectedRemainingPossessionsExact:future.expectedRemainingPossessions??null,pointsPerPossessionExact:future.pointsPerPossession??null,
    observedCombinedPPP:pointsPerPossession,pointsPerPossession:Math.round((future.pointsPerPossession??pointsPerPossession)*1000)/1000,homePointsPerPossession:Math.round(teamPppHome*1000)/1000,awayPointsPerPossession:Math.round(teamPppAway*1000)/1000,
    possPerMinute:Math.round((future.possPerMinute??possPerMinute)*100)/100,expectedRemainingPossessions:future.ready?Math.round(future.expectedRemainingPossessions*10)/10:null,
    expectedRemainingPoints:Math.round((projected-current)*10)/10,projection:Math.round(projected*10)/10,remaining_minutes:Math.round(remaining/60*100)/100,
    adjustment:clampForecast((projected-current)/baseline,0.90,1.10)};
}
function liveTempoDynamics(ev,estimate,period,clock,kind="match"){
  const length=Number(ev?.period_length_seconds||ev?.external_live?.period_length_seconds||inferPeriodLengthForForecast(ev||{})?.seconds||0);
  const recent=recentTempoFromSnapshots(ev,period,clock,length);
  if(recent.applied){
    const change=Number(recent.rawChange||0);
    return {applied:true,rolling:true,source:"rolling_3_5_min",factor:Math.max(0.94,Math.min(1.06,1+change/100*0.12)),
      acceleration:Math.max(0,change),decline:Math.max(0,-change),rawChange:change,
      currentRate:recent.recent_rate,baselineRate:recent.baseline_rate,
      confidence:recent.confidence,recent_tempo:recent};
  }
  const p=Math.max(1,Number(period)||1),completed=[];
  if(length>0){
    for(let i=0;i<p-1;i++){const q=readPeriodScore(ev,i);if(Number.isFinite(q)&&q>0)completed.push(q);}
  }
  const cm=String(clock||"").match(/^([0-9]{1,2}):([0-5][0-9])$/);
  const elapsed=cm&&length?Math.max(0,length-(Number(cm[1])*60+Number(cm[2]))):0;
  const currentPair=currentQuarterScore(ev,p,findLiveScore(ev));
  const currentQ=currentPair?.pair?.reduce((a,b)=>a+b,0);
  if(!length||elapsed<180||!Number.isFinite(currentQ)||!completed.length)
    return {applied:false,factor:1,acceleration:0,decline:0,confidence:"недостаточно данных",reason:"нужны минимум 3 минуты текущей четверти и завершённая четверть"};
  const qMinutes=length/60;
  const baseline=completed.reduce((a,b)=>a+b,0)/completed.length/qMinutes;
  if(!(baseline>0))return {applied:false,factor:1,acceleration:0,decline:0,confidence:"недостаточно данных",reason:"нет базового темпа"};
  const currentRate=currentQ/(elapsed/60);
  const rawChange=currentRate/baseline-1;
  const acceleration=Math.max(0,rawChange*100);
  const decline=Math.max(0,-rawChange*100);
  const last=completed[completed.length-1];
  const earlier=completed.slice(0,-1);
  const earlierAvg=earlier.length?earlier.reduce((a,b)=>a+b,0)/earlier.length:last;
  const priorTrend=earlier.length?Math.max(-0.20,Math.min(0.20,last/Math.max(earlierAvg,1)-1)):0;
  const liveTrend=Math.max(-0.30,Math.min(0.30,rawChange));
  const combined=liveTrend*0.75+priorTrend*0.25;
  const factor=Math.max(0.94,Math.min(1.06,1+combined*0.12));
  return {applied:true,factor,acceleration,decline,currentRate,baselineRate:baseline,
    lastQuarter:last,priorTrend:priorTrend*100,rawChange:rawChange*100,
    confidence:elapsed>=300&&completed.length>=2?"средняя":"ограниченная",
    reason:"темп текущей Q сравнен со средним завершённых Q; тренд прошлой Q учтён с весом 25%"};
}
function applyPoissonModel(estimate,lines,seedText,ev=null,period=null,clock=null,simulationCount=100000){
  if(!estimate||!Number.isFinite(estimate.projection)||!Number.isFinite(estimate.current))return estimate;
  const context=estimate.source==="period_range"?{estimate,factors:[],adjustment:1}:applyGameContext(estimate,ev||{},period,clock);
  const adjusted=context.estimate||estimate;
  const formatInfo=inferPeriodLengthForForecast(ev||{});
  const formatUnverified=String(formatInfo?.method||"").includes("предварительно");
  const possession=estimate.source==="period_range"?{applied:false,reason:"нет точного таймера"}:
    (formatUnverified?{applied:false,reason:"длительность четверти не подтверждена"}:possessionModelContext(ev||{},adjusted,period,clock));
  const statsContext=liveShootingContext(ev||{},adjusted);
  // Possession pace × points per possession is the lead forecast.
  // Other signals are secondary and damped to avoid double-counting.
  const baseMu=Math.max(0,adjusted.projection-adjusted.current);
  const possMu=possession.applied?Math.max(0,(possession.projectionExact??possession.projection)-adjusted.current):baseMu;
  const secondaryAdjustment=1; // Shooting conversion is estimated once inside the possession model.
  const tempoDynamics=liveTempoDynamics(ev||{},adjusted,period,clock,"match");
  const tempoFactor=tempoDynamics.applied?tempoDynamics.factor:1;
  // The dynamic Monte Carlo already uses quarter momentum to weight its scenarios. Do not multiply the mean by the same signal again.
  const mu=possMu*secondaryAdjustment,mc=dynamicScenarioMonteCarlo(adjusted.current,mu,lines,seedText,ev,period,clock,"match",simulationCount);
  const factors=[...(context.factors||[]),...(statsContext.factors||[])];
  const available=Number(ev?.statistics_quality?.calculation_available_count??ev?.statistics_quality?.available_count??0);
  const expected=Number(ev?.statistics_quality?.expected_count||19);
  const apiAgeMs=Date.parse(ev?.feed_checked_at_utc||"");
  const playByPlay=ev?.play_by_play||ev?.external_live?.play_by_play;
  const playByPlayCount=Array.isArray(playByPlay)?playByPlay.length:0;
  const periodResultCount=Array.from({length:Math.max(0,Number(period||1)-1)},(_,i)=>readPeriodScore(ev,i)).filter(Number.isFinite).length;
  const mode=possession.applied?"score_clock_boxscore_possessions":
    available>0?"score_clock_partial_statistics":periodResultCount>0?"score_clock_period_results":"score_clock_only";
  const modeLabel={full_play_by_play:"полный play-by-play",score_clock_boxscore_possessions:"счёт, время и статистика владений",
    score_clock_partial_statistics:"счёт, время и частичная статистика",score_clock_period_results:"счёт, время и результаты периодов",
    score_clock_only:"только счёт и время"}[mode];
  const dataQuality={
    mode,modeLabel,statisticsAvailable:available,statisticsExpected:expected,
    rolling_snapshot_count:Array.isArray(ev?.recent_snapshots)?ev.recent_snapshots.length:0,
    rolling_tempo_available:!!tempoDynamics.rolling,
    rolling_tempo_source:tempoDynamics.source||"period_history_fallback",
    rolling_tempo_reason:tempoDynamics.rolling?null:(tempoDynamics.reason||"нет подтверждённого 3–5 минутного окна"),
    playByPlayEvents:playByPlayCount,periodResultsAvailable:periodResultCount,
    scoreSource:ev?.score_source||ev?.external_live?.score_source||"не указан",
    clockSource:ev?.clock_source||ev?.external_live?.clock_source||"не указан",
    statisticsSource:ev?.statistics_source||"не указан",
    apiResponseAgeSeconds:Number.isFinite(apiAgeMs)?Math.max(0,Math.round((Date.now()-apiAgeMs)/1000)):null,
    providerEventTimestampAvailable:!!(ev?.updated_at||ev?.raw?.updated_at||ev?.raw?.updatedAt),
    label:modeLabel+" · статистика "+available+"/"+expected
  };
  if(tempoDynamics.applied)factors.push("Динамика темпа: "+(tempoDynamics.rawChange>=0?"ускорение ":"спад ")+Math.abs(tempoDynamics.rawChange).toFixed(1)+"% · диагностический индекс ×"+tempoFactor.toFixed(3)+" · импульс MC "+Number(mc.momentum||0).toFixed(1)+"% · источник "+(mc.momentum_source||"period_history_fallback")+" (влияние только на распределение)");
  else factors.push("Динамика темпа: коэффициент не применён — "+tempoDynamics.reason);
  const scenarioText=(mc?.scenarios||[]).map(x=>x.name+" "+x.probability+"%").join(" · ");
  if(scenarioText)factors.push(String(Math.trunc(Number(mc.simulations||100000))).replace(/\B(?=(\d{3})+(?!\d))/g," ")+" динамических сценариев: "+scenarioText+" · импульс "+Number(mc.momentum||0).toFixed(1)+"%");
  if(possession.applied){
    factors.unshift("ведущая модель владений: "+possession.average+" владений на команду · "+possession.possPerMinute+" влад./мин · "+possession.pointsPerPossession+" очка/владение");
    factors.push("ожидаемые владения до конца: "+possession.expectedRemainingPossessions+" · очки до конца по модели владений: "+possession.expectedRemainingPoints);
    if(possession.qualityNotes?.length)factors.push(...possession.qualityNotes);
  }
  const regime=scoringRegime(ev||{});
  const regimeVariants=window.PARIForecastCore.regimeSensitivity({ready:true,current:adjusted.current,
    remainingMinutes:adjusted.remaining_seconds/60,method:"Наблюдаемые окна результативности"},[],regime);
  const scenarioRange=[Math.min(mc.low95,...regimeVariants.map(x=>x.interval95[0])),
    Math.max(mc.high95,...regimeVariants.map(x=>x.interval95[1]))];
  return {...adjusted,regime,scenarioRange,context_factors:factors,context_adjustment:context.adjustment,statistics_adjustment:secondaryAdjustment,
    calculation:{kind:possession.applied?"possession":"scenario_mixture",baseRemaining:baseMu,possessionRemaining:possMu,
      secondaryAdjustment,expectedRemaining:mu,expectedRemainingPossessions:possession.expectedRemainingPossessionsExact??possession.expectedRemainingPossessions??null,
      pointsPerPossession:possession.pointsPerPossessionExact??possession.pointsPerPossession??null,scenarios:mc.scenarios||[]},
    statistics_quality:statsContext.quality,data_quality:dataQuality,shooting_efg:statsContext.efg??null,possession_model:possession,
    poisson:mc,tempo_dynamics:tempoDynamics,overtime_policy:"not_included_market_rule_unverified",low:mc.low80,high:mc.high80,sigma:Math.sqrt(Math.max(mc.variance??mu,0)),projection:Math.round((adjusted.current+mu)*10)/10};
}
function normalCdf(z){
  const sign=z<0?-1:1,x=Math.abs(z),t=1/(1+0.2316419*x);
  const density=0.3989422804014327*Math.exp(-0.5*x*x);
  const tail=density*t*(0.319381530+t*(-0.356563782+t*(1.781477937+t*(-1.821255978+t*1.330274429))));
  return sign>0?1-tail:tail;
}
function probabilityOverLine(estimate,line){
  const boundary=Math.floor(Number(line))+0.5;
  const pOver=1-normalCdf((boundary-estimate.projection)/estimate.sigma);
  return Math.max(0,Math.min(1,pOver));
}
function calculationStepsHtml(options){
  const {kind="match",projection,current,calculation=null,posterior=null,preliminary=false,lines=[]}=options||{};
  if(!Number.isFinite(Number(current))||!Number.isFinite(Number(projection)))return "";
  const f=(x,d=2)=>Number.isFinite(Number(x))?Number(x).toFixed(d):"—",total=Number(projection),now=Number(current);
  const strongest=(lines||[]).filter(x=>Number.isFinite(Number(x.line))).slice().sort((a,b)=>Math.abs(Number(a.line)-total)-Math.abs(Number(b.line)-total))[0];
  let body="";
  if(kind==="quarter"&&posterior?.ready){
    const periods=posterior.completedQuarterTotals||[],nums=posterior.completedQuarterNumbers||periods.map((_,i)=>i+1);
    const unit=posterior.periodTarget==="half"?"Тайм ":"Q";
    const history=posterior.priorIsAggregate?unit+"1–"+unit+posterior.priorQuarterCount+" · суммарно "+f(posterior.completedPoints,0)+" оч.":periods.length?periods.map((v,i)=>unit+(nums[i]||i+1)+" "+v).join(" · "):"завершённые периоды не переданы";
    body='<p><b>Модель:</b> Gamma–Poisson, апостериорное предиктивное распределение.</p>'+
      '<p><b>История:</b> '+escapeHtml(history)+' · сумма '+f(posterior.completedPoints,0)+' оч. за '+f(posterior.priorExposure,1)+' мин.</p>'+
      '<p><b>Prior:</b> Jeffreys Gamma(0,5; 0). α₀ = '+f(posterior.priorAlpha,2)+', β₀ = '+f(posterior.priorExposure,3)+' мин.</p>'+
      '<p><b>Обновление:</b> α = '+f(posterior.priorAlpha,2)+' + '+f(now,0)+' = '+f(posterior.alpha,2)+'; β = '+f(posterior.priorExposure,2)+' + сыграно '+formatElapsedClock(posterior.elapsedSeconds)+' = '+f(posterior.beta,2)+' мин.</p>'+
      '<p><b>Остаток:</b> ('+f(posterior.alpha,2)+' / '+f(posterior.beta,4)+') × '+f(posterior.remainingMinutes,4)+' мин. = '+f(posterior.expectedRemaining,2)+' оч.</p>'+
      '<p><b>Итог:</b> '+f(now,0)+' + '+f(posterior.expectedRemaining,2)+' = '+f(total,1)+' оч. (округление до 0,1).</p>'+
      '<p class="muted">Распределение рассчитано аналитически; точность вероятностей отдельно не подтверждена.</p>';
  }else if(calculation?.kind==="possession"){
    body='<p><b>Модель:</b> владения × очки за владение (PPP).</p>'+
      '<p>Ожидаемые владения до конца: '+f(calculation.expectedRemainingPossessions,2)+' × PPP '+f(calculation.pointsPerPossession,6)+' = '+f(calculation.possessionRemaining,2)+' оч.</p>'+
      '<p>Поправка статистики: '+f(calculation.possessionRemaining,2)+' × '+f(calculation.secondaryAdjustment,6)+' = '+f(calculation.expectedRemaining,2)+' оч.</p>'+
      '<p>Итог: '+f(now,0)+' + '+f(calculation.expectedRemaining,2)+' = '+f(total,1)+' оч.</p>';
  }else if(calculation?.kind==="scenario_mixture"){
    const scenarios=calculation.scenarios||[];
    body='<p><b>Модель:</b> базовая оценка остатка с поправкой статистики; смесь сценариев формирует распределение Монте‑Карло.</p>'+
      '<p>Базовый остаток: '+f(calculation.baseRemaining,2)+' × поправка '+f(calculation.secondaryAdjustment,4)+' = '+f(calculation.expectedRemaining,2)+' оч.</p>'+
      (scenarios.length?'<p><b>Сценарии (100 000 симуляций):</b> '+scenarios.map(x=>escapeHtml(x.name)+' '+f(x.probability,1)+'% · λ × '+f(x.multiplier,6)).join(' · ')+'.</p>':'')+
      '<p>Каждая симуляция выбирает сценарий по весу и генерирует пуассоновский остаток. Множители нормированы для сохранения среднего.</p>'+
      '<p>Итоговый центр: '+f(now,0)+' + '+f(calculation.expectedRemaining,2)+' = '+f(total,1)+' оч.</p>'+
      '<p class="muted">Веса сценариев заданы эвристическим правилом, не обучены на независимой выборке и не являются вероятностями обученной модели. Смесь экспериментальная и не калибрована; Монте‑Карло — способ получить распределение, а не независимый голос.</p>';
  }else body='<p>Модель не передала достаточно параметров для воспроизводимого объяснения. Промежуточная формула не подставляется.</p>';
  const lineText=strongest?'<p><b>Общая линия:</b> '+f(strongest.line,1)+' · ТБ '+f(Number(strongest.pOver)*100,1)+'% / ТМ '+f(Number(strongest.pUnder)*100,1)+'% / возврат '+f(Number(strongest.pPush||0)*100,1)+'%.</p>':'';
  return '<details class="calculation-steps"><summary>Почему такой прогноз</summary><div class="calc-explanation">'+body+lineText+(preliminary?'<p class="warn">Предварительный расчёт: часть истории или параметров формата отсутствует.</p>':'')+'</div></details>';
}

const ANALYSIS_HISTORY_KEY = "pari-analysis-history-v1";
function readAnalysisHistory(){
  try { const value=JSON.parse(localStorage.getItem(ANALYSIS_HISTORY_KEY)||"[]"); return Array.isArray(value)?value.filter(x=>x&&typeof x==="object"):[]; }
  catch (_) { return []; }
}
function renderAnalysisHistory(){
  const rows=readAnalysisHistory(),count=$("historyCount"),list=$("historyList");
  if(count)count.textContent=String(rows.length);
  if(!list)return;
  if(!rows.length){list.innerHTML='<p class="muted">Пока нет сохранённых расчётов.</p>';return;}
  list.innerHTML=rows.slice().reverse().map(row=>{
    const when=row.savedAt?new Date(row.savedAt).toLocaleString("ru-RU"):"";
    const score=row.score?row.score.join(" : "):"счёт —";
    const periodLabel=(row.periodKind==="half"?"Тайм ":"Q")+row.period;
    const projection=row.matchProjection!=null?"Матч "+row.matchProjection:(row.quarterProjection!=null?periodLabel+" "+row.quarterProjection:"Прогноз —");
    const signal=row.direction?row.direction+(row.line!=null?" "+row.line:"")+(row.probability!=null?" · "+row.probability+"%":""):"без линии";
    const outcome=row.outcomeStatus==="settled"?(row.outcomeResult||"рассчитан"):"не подтверждён";
    return '<div class="history-row"><b>'+escapeHtml(row.teams||"Матч")+'</b><span>'+escapeHtml(when+" · "+score+" · "+periodLabel+" "+(row.clock||"—"))+'</span><span>'+escapeHtml(projection)+'</span><span>'+escapeHtml(signal)+'</span><span>Исход: '+escapeHtml(outcome)+'</span></div>';
  }).join("");
}
function saveAnalysisHistory(ev,score,period,clock,estimate,quarter){
  const probabilities=estimate?.poisson?.probabilities||[];
  const strongest=probabilities.filter(x=>x&&Number.isFinite(Number(x.pOver))).sort((a,b)=>Math.abs(Number(b.pOver)-0.5)-Math.abs(Number(a.pOver)-0.5))[0];
  const item={eventId:String(ev?.id||""),teams:String((ev?.team1||"Команда 1")+" — "+(ev?.team2||"Команда 2")),
    score:Array.isArray(score)?score.map(Number):null,period:period||null,clock:clock||null,
    periodKind:isTwentyMinuteHalves(ev)?"half":"quarter",
    matchProjection:estimate?.projection??null,quarterProjection:quarter?.ready?quarter.projection:null,
    line:strongest?.line??null,direction:strongest?.direction??null,
    probability:strongest?Math.round(Math.max(strongest.pOver,strongest.pUnder)*1000)/10:null,
    outcomeStatus:"unresolved",savedAt:Date.now(),
    forecastStatus:estimate||quarter?.ready?"calculated":"not_available",
    toolStatus:{match:estimate?"calculated":"not_available",quarter:quarter?.ready?"calculated":"not_available"}};
  item.snapshotId=String(ev?.snapshot_id||[item.eventId,ev?.feed_checked_at_utc||item.savedAt,String(item.score||"").replace(/,/g,":"),item.clock||""].join("|"));
  const history=readAnalysisHistory();
  if(history.some(row=>row.eventId===item.eventId&&row.snapshotId===item.snapshotId))return;
  // Append-only: a later refresh never overwrites an earlier forecast snapshot.
  history.push(item);
  try{localStorage.setItem(ANALYSIS_HISTORY_KEY,JSON.stringify(history.slice(-500)));}catch(_){}
  renderAnalysisHistory();
}
function clearAnalysisHistory(){
  try{localStorage.removeItem(ANALYSIS_HISTORY_KEY);}catch(_){}
  renderAnalysisHistory();
}
let selectedLiveEventId = null;
function showSelectedMatch(ev,options={}){
  const panel=$("selectedMatch");
  const previousPanelHeight=options.silent?panel.getBoundingClientRect().height:0;
  if(!options.silent){
    panel.style.minHeight="";
    const oldSpacer=document.getElementById("liveRefreshScrollSpacer");
    if(oldSpacer)oldSpacer.style.height="0px";
  }
  const openSummaries=options.silent?Array.from(panel.querySelectorAll("details[open]")).map(d=>d.querySelector("summary")?.textContent).filter(Boolean):[];
  selectedLiveEventId=String(ev?.id||"");
  ev.snapshot_id=String(ev.snapshot_id||[selectedLiveEventId,String(ev.feed_checked_at_utc||""),String(findLiveScore(ev)||""),String(findLivePeriod(ev)||""),String(findLiveClock(ev)||"")].join("|"));
  panel.hidden=false;
  $("selectedMatchTitle").textContent=(ev.team1||"Команда 1")+" — "+(ev.team2||"Команда 2");
  const score=findLiveScore(ev),period=findLivePeriod(ev),clock=findLiveClock(ev);
  const matchForecast=automaticForecast(ev);
  const estimate=matchForecast.ready&&matchForecast.kind!=="market_reference"?matchForecast.estimate:null;
  const lines=getMatchTotalLines(ev).filter(x=>!x.stale);
  const quarter=automaticQuarterForecast(ev,matchForecast);
  const aiAnalysis=aiModelAnalysis(ev,matchForecast,quarter);
  const classicMatchModels=classicBasketballModelAnalysis(ev,matchForecast,quarter,"match");
  const classicQuarterModels=classicBasketballModelAnalysis(ev,matchForecast,quarter,"quarter");
  const rows=Array.isArray(ev.external_statistics)?ev.external_statistics:[];
  const statsQuality=ev.statistics_quality||null;
  const possession=estimate?.possession_model||possessionModelContext(ev,estimate||{},period,clock);
  const shooting=liveShootingContext(ev,{elapsed_seconds:estimate?.elapsed_seconds||1});
  const modelBadge=$("possessionModelStatus");
  if(modelBadge){modelBadge.textContent=possession.applied?"АКТИВНА":"НЕТ ДАННЫХ";modelBadge.className=possession.applied?"model-active":"muted";}
  const norm=k=>String(k||"").toLowerCase().replace(/[^a-z0-9]+/g,"_").replace(/^_|_$/g,"");
  const stat=(keys)=>{
    const row=rows.find(x=>keys.map(norm).includes(norm(x?.metric_key||x?.name)));
    if(!row)return null;
    const read=v=>{if(v&&typeof v==="object")v=v.current??v.value??v.total??v.count??v.displayValue??v.display_value;const p=parseStatCount(v);return p?(p.attempts!=null?p.value+"/"+p.attempts:p.value):null;};
    const home=read(row.home),away=read(row.away);
    return home!=null&&away!=null?{home,away,name:row.name||keys[0]}:null;
  };
  const statGroups=[
    ["Владения",["possessions","possession","team_possessions","total_possessions","ball_possessions","possession_count"]],
    ["Броски",["field_goals","field_goals_made","fgm"]],["Попытки",["field_goals_attempted","field_goal_attempts","fga"]],
    ["2 очка",["two_pointers","two_pointers_made","2pt_made"]],["2 очка · попытки",["two_pointers_attempted","2pt_attempted"]],
    ["3 очка",["three_pointers","three_pointers_made","3pt_made"]],["3 очка · попытки",["three_pointers_attempted","3pt_attempted"]],
    ["Штрафные",["free_throws","free_throws_made","ftm"]],["Штрафные · попытки",["free_throws_attempted","free_throw_attempts","fta"]],
    ["Подборы",["rebounds","total_rebounds"]],["Подборы в нападении",["offensive_rebounds","oreb"]],
    ["Подборы в защите",["defensive_rebounds","dreb"]],["Потери",["turnovers","turnover","lost_balls"]],
    ["Фолы",["fouls","personal_fouls","team_fouls"]],["Передачи",["assists"]],["Перехваты",["steals"]],["Блоки",["blocks"]]
  ].map(([label,keys])=>({label,data:stat(keys)})).filter(x=>x.data);
  const timeline=Array.isArray(ev.period_scores)?ev.period_scores.map((p,i)=>livePeriodLabel(ev,i+1)+" "+(p?.[0]??"—")+":"+ (p?.[1]??"—")).join(" · "):"";
  const statHtml=statGroups.length?'<div class="calc-grid">'+statGroups.map(x=>'<div class="calc-card"><span>'+escapeHtml(x.label)+'</span><b>'+x.data.home+' : '+x.data.away+'</b></div>').join("")+'</div>':'<p class="muted">Нет подтверждённой статистики</p>';
  const periodStatRows=Array.isArray(ev.period_statistics)?ev.period_statistics:[];
  const periodStatHtml=periodStatRows.length?'<h4>Статистика по периодам</h4>'+periodStatRows.map(st=>'<p>'+escapeHtml(livePeriodLabel(ev,st.period))+' · '+escapeHtml(st.name||st.metric_key||"Показатель")+': <b>'+escapeHtml(st.home??"—")+' : '+escapeHtml(st.away??"—")+'</b></p>').join(""):'';
  $("selectedMatchMeta").textContent=[ev.league||ev.sport_name].filter(Boolean).join(" · ");
  const feedStamp=Date.parse(ev.feed_checked_at_utc||"");
  const feedAge=Number.isFinite(feedStamp)?Math.max(0,Math.round((Date.now()-feedStamp)/1000)):null;
  $("selectedMatchInfo").textContent=(score?"Счёт "+score.join(" : "):"Счёт —")+" · "+livePeriodLabel(ev,period)+" · "+(clock||"—")+(timeline?" · "+timeline:"")+" · данные: "+(feedAge==null?"время обновления неизвестно":feedAge+" сек. назад")+(feedAge!=null&&feedAge>120?" · УСТАРЕЛИ":"")+" · snapshot "+String(ev.snapshot_id||"").slice(0,24);
  const lineRows=lines.map(x=>{
    const p=(estimate?.poisson?.probabilities||[]).find(z=>Number(z.line)===Number(x.line));
    return '<tr><td>'+x.line+'</td><td>'+(p?(p.pOver*100).toFixed(1)+'%':'—')+'</td><td>'+(p?(p.pUnder*100).toFixed(1)+'%':'—')+'</td><td>'+(p?escapeHtml(p.direction):'—')+'</td><td>'+(p?(p.pPush*100).toFixed(1)+'%':'—')+'</td><td>'+(x.prices?.length?escapeHtml(x.prices.map(p=>'фактор '+p.factorId+' (принадлежность ТБ/ТМ неизвестна): '+p.odds).join(' / ')):(x.odds?escapeHtml(x.odds):'—'))+'</td></tr>';
  }).join("");
  const matchProb=estimate?.poisson?.probabilities||[];
  const nearestMarket=(rows,center)=>Array.isArray(rows)?rows.filter(x=>Number.isFinite(Number(x?.line))).slice().sort((a,b)=>Math.abs(Number(a.line)-Number(center))-Math.abs(Number(b.line)-Number(center)))[0]||null:null;
  const matchMarketLine=nearestMarket(lines,estimate?.projection);
  const matchLine=matchMarketLine?matchProb.find(x=>Number(x.line)===Number(matchMarketLine.line))||null:matchProb.slice().sort((a,b)=>Math.abs(Number(a.line)-Number(estimate?.projection||0))-Math.abs(Number(b.line)-Number(estimate?.projection||0)))[0]||null;
  const matchLineValue=matchMarketLine?.line??matchLine?.line??null;
  const qProb=quarter?.lines||[];
  const qMarketLine=nearestMarket(quarter?.market_lines,quarter?.projection);
  const qLine=qMarketLine?qProb.find(x=>Number(x.line)===Number(qMarketLine.line))||null:qProb.slice().sort((a,b)=>Math.abs(Number(a.line)-Number(quarter?.projection||0))-Math.abs(Number(b.line)-Number(quarter?.projection||0)))[0]||null;
  const qLineValue=qMarketLine?.line??qLine?.line??null;
  const numericBias=(center,line)=>line==null?"линия не получена":Math.abs(Number(center)-Number(line))<.05?"центр на линии":Number(center)>Number(line)?"центр выше линии на "+(Number(center)-Number(line)).toFixed(1)+" · числовой уклон, не вероятность":"центр ниже линии на "+(Number(line)-Number(center)).toFixed(1)+" · числовой уклон, не вероятность";
  const probText=p=>p?'модельные: ТБ '+(Number(p.pOver)*100).toFixed(1)+'% · ТМ '+(Number(p.pUnder)*100).toFixed(1)+'% · возврат '+(Number(p.pPush||0)*100).toFixed(1)+'% · не калиброваны':'вероятности не рассчитаны';
  $("matchForecast").innerHTML=estimate
    ? '<div class="forecast-main"><b>Ожидаемый тотал матча</b><div class="forecast-number">'+Number(estimate.projection).toFixed(1)+'</div>'+
      '<p>Сейчас '+estimate.current+' · ожидаемый остаток '+Number(estimate.poisson?.mu??estimate.calculation?.expectedRemaining??(estimate.projection-estimate.current)).toFixed(1)+' оч.</p>'+
      '<p>Линия: '+(matchLineValue??'не получена')+' · '+(matchLine?(matchLine.direction==="без выраженного преимущества"?"вероятности близки":escapeHtml(matchLine.direction))+' · '+escapeHtml(numericBias(estimate.projection,matchLineValue))+' · '+probText(matchLine):escapeHtml(numericBias(estimate.projection,matchLineValue)))+'</p>'+
      '<p>Диапазон 80%: '+(estimate.poisson?.low80??estimate.low)+'–'+(estimate.poisson?.high80??estimate.high)+' · качество данных: '+escapeHtml(estimate.data_quality?.label||'не оценено')+' · надёжность модели: не калибрована'+'</p>'+
      (estimate.overtime_policy==="not_included_market_rule_unverified"?'<p class="warn">ОТ не включён в модель; тотал матча PARI по правилу 8.1 включает ОТ.</p>':'')+'</div>'+
      calculationStepsHtml({kind:"match",projection:Number(estimate.projection),current:Number(estimate.current),calculation:estimate.calculation,lines:matchProb,preliminary:!!estimate.preliminary})+
      '<details class="technical-details"><summary>Технические подробности</summary><p>σ остатка: '+(estimate.sigma??'—')+' · диапазон 95%: '+(estimate.poisson?.low95??'—')+'–'+(estimate.poisson?.high95??'—')+' · симуляций: '+(estimate.poisson?.simulations??100000)+'</p><p>Исходный код таймера: '+escapeHtml(ev.clock_source||ev.external_live?.clock_source||"не указан")+'</p><p>'+escapeHtml((estimate.context_factors||[]).join(' · '))+'</p></details>'
    : '<p class="muted">'+escapeHtml(matchForecast.reason||"Недостаточно данных")+'</p>';
  $("quarterForecast").innerHTML=quarter.ready
    ? '<div class="forecast-main"><b>Ожидаемый тотал '+escapeHtml(livePeriodLabel(ev,quarter.period||period))+'</b><div class="forecast-number">'+Number(quarter.projection).toFixed(1)+'</div>'+
      '<p>Сейчас '+quarter.current+' оч. · ожидаемый остаток '+Number(quarter.posterior?.expectedRemaining??(quarter.projection-quarter.current)).toFixed(1)+' оч. · сыграно '+formatElapsedClock(quarter.posterior?.elapsedSeconds)+' · осталось '+(clock||'—')+'</p>'+
      '<p>Линия: '+(qLineValue??'не получена')+' · '+(qLine?(qLine.direction==="без выраженного преимущества"?"вероятности близки":escapeHtml(qLine.direction))+' · '+escapeHtml(numericBias(quarter.projection,qLineValue))+' · '+probText(qLine):escapeHtml(numericBias(quarter.projection,qLineValue)))+'</p>'+
      '<p>Диапазон 80%: '+quarter.low80+'–'+quarter.high80+' · качество данных: '+escapeHtml(quarter.data_quality?.label||'не оценено')+' · надёжность модели: '+(quarter.preliminary?'ограниченная на ранней стадии':'не калибрована')+(quarter.preliminary?' · предварительно':'')+'</p></div>'+
      calculationStepsHtml({kind:"quarter",projection:Number(quarter.projection),current:Number(quarter.current),posterior:quarter.posterior,lines:qProb,preliminary:!!quarter.preliminary})+
      '<details class="technical-details"><summary>Технические подробности</summary><p>σ остатка: '+(quarter.poisson?.variance!=null?Math.sqrt(quarter.poisson.variance).toFixed(2):'—')+' · диапазон 95%: '+quarter.low95+'–'+quarter.high95+' · метод: точное распределение без симуляций'+'</p><p>Исходный код таймера: '+escapeHtml(ev.clock_source||ev.external_live?.clock_source||"не указан")+'</p><p>'+escapeHtml((quarter.context_factors||[]).join(' · '))+'</p></details>'
    : '<p class="muted">'+escapeHtml(quarter.reason||"Недостаточно данных")+'</p>';
  if($("toolsRegistry"))$("toolsRegistry").innerHTML=combinedForecastReviewHtml(ev,matchForecast,quarter)+unifiedToolsPanelHtml(ev,classicMatchModels,classicQuarterModels,matchForecast,quarter,lines);
  if(window.PARILearning)window.PARILearning.render(ev,matchForecast,quarter);
  $("matchForecast").insertAdjacentHTML("beforeend",regimeMarkup(ev)+signalQualityMarkup(signalEvaluations(ev,matchForecast,quarter)));
  $("matchForecast").insertAdjacentHTML("beforeend",q4ModelComparisonMarkup(ev,matchForecast,quarter,matchLineValue));
  $("matchForecast").insertAdjacentHTML("beforeend",pariHistoryMarkup(ev));
  const usage=estimate?.possession_model;
  const usageMetrics=[...new Set((usage?.input_lineage||[]).map(r=>r.metric))];
  $("matchForecast").insertAdjacentHTML("beforeend",'<details class="technical-details"><summary>Как используются данные</summary><p>'+escapeHtml(usage?.applied?'Основной расчёт использует объём бросков, реализацию, подборы в нападении и потери текущего матча и завершённых периодов.':'Основной расчёт использует счёт, время и результаты периодов. Модель владений: '+(usage?.reason||'не хватает согласованных показателей'))+'</p>'+
    (usageMetrics.length?'<p>Входы модели: '+escapeHtml(usageMetrics.join(', '))+'</p>':'')+
    '<p>Для расчёта пригодно показателей: '+Number(ev.statistics_quality?.calculation_available_count??0)+'/'+Number(ev.statistics_quality?.expected_count??19)+'. История игр — справочный ориентир. Передачи, перехваты, блоки и фолы — диагностика; отдельных проверенных весов в прогнозе для них пока нет.</p></details>');
  const statsMeta=statsQuality?'<p>Покрытие: <b>'+Number(statsQuality.coverage_percent||0)+'%</b> · источники: '+escapeHtml(ev.statistics_source||"нет")+'</p>':'';
  const missingStats=statsQuality?.missing_metrics?.length?'<p class="muted">Нет данных: '+escapeHtml(statsQuality.missing_metrics.join(", "))+'</p>':'';
  const statsConflicts=statsQuality?.conflicts?.length?'<p class="warn">Расхождения источников: '+statsQuality.conflicts.length+' · значения не скрыты</p>':'';
  $("matchForecast").insertAdjacentHTML("beforeend",
    '<details class="technical-details"><summary>Статистика · '+rows.length+'/'+(statsQuality?.expected_count??"—")+'</summary>'+statHtml+
      (timeline?'<p><b>Четверти:</b> '+escapeHtml(timeline)+'</p>':'')+
      (rows.length?'<h4>Все показатели матча</h4>'+rows.map(st=>'<p>'+escapeHtml(st.name||st.metric_key||"Показатель")+': <b>'+escapeHtml(st.home??"—")+' : '+escapeHtml(st.away??"—")+'</b> · '+escapeHtml(st.source||"источник не указан")+'</p>').join(""):'')+periodStatHtml+'</details>'+
    '<details class="technical-details"><summary>Источники и качество данных</summary>'+statsMeta+missingStats+statsConflicts+
      '<p>Счёт: '+escapeHtml(ev.score_source||ev.external_live?.score_source||"не указан")+' · таймер: '+escapeHtml(humanClockSource(ev.clock_source||ev.external_live?.clock_source))+' · статистика: '+escapeHtml(ev.statistics_source||"не указан")+'</p>'+
      '<p>Снимок API: '+(Number.isFinite(Date.parse(ev.feed_checked_at_utc||""))?Math.round((Date.now()-Date.parse(ev.feed_checked_at_utc))/1000)+" сек. назад":"время обновления неизвестно")+'</p></details>');
  if(options.silent&&openSummaries.length){for(const d of panel.querySelectorAll("details"))if(openSummaries.includes(d.querySelector("summary")?.textContent))d.open=true;}
  saveAnalysisHistory(ev,score,period,clock,estimate,quarter);
  if(!options.silent)panel.scrollIntoView({behavior:"smooth",block:"start"});
  else{
    const currentFloor=Number.parseFloat(panel.style.minHeight)||0;
    panel.style.minHeight=Math.max(currentFloor,previousPanelHeight,panel.getBoundingClientRect().height)+"px";
  }
}

// Direct PARI event feed: refresh on page open and every 30 seconds.
const liveList = $("liveMatchList");
const liveMessage = $("liveFeedMessage");
const liveBadge = $("liveFeedBadge");
const liveUpdated = $("liveFeedUpdated");
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
}
function eventScore(ev) {
  const score=findLiveScore(ev);
  return score ? String(score[0])+":"+String(score[1]) : "";
}
function eventPeriod(ev) {
  const period=findLivePeriod(ev);
  return period ? livePeriodLabel(ev,period) : null;
}
function eventClock(ev) {
  const clock=findLiveClock(ev);
  if(clock)return clock;
  const raw=ev?.source_timer_seconds??ev?.live_fields?.source_timer_seconds??
    ev?.external_live?.source_timer_seconds??ev?.timer_seconds??
    ev?.match_elapsed_seconds??ev?.live_fields?.match_elapsed_seconds??
    ev?.external_live?.match_elapsed_seconds;
  if(raw!=null&&raw!==""){
    const value=Number(raw);
    const rawLabel=Number.isFinite(value)
      ? " · исходное значение "+String(Math.floor(Math.round(value)/60)).padStart(2,"0")+":"+
        String(Math.round(value)%60).padStart(2,"0")+" ("+Math.round(value)+" с)"
      : "";
    return (findPeriodLengthSeconds(ev)
      ? "Время получено, направление часов не подтверждено"
      : "Время получено, длительность периода не подтверждена")+rawLabel;
  }
  return null;
}

function findPeriodLengthSeconds(ev) {
  const raw=ev?.raw||{};
  const candidates=[ev?.period_length_seconds,ev?.live_fields?.period_length_seconds,
    ev?.external_live?.period_length_seconds,ev?.external_live?.live_fields?.period_length_seconds,
    raw.periodLength,raw.period_length,raw.periodDuration,raw.period_duration,
    ev?.live_fields?.periodLength,ev?.live_fields?.period_length];
  for(const value of candidates){
    if(value==null||value==="")continue;
    if(typeof value==="string"&&/^\d{1,2}:[0-5]\d$/.test(value.trim())){
      const [m,s]=value.trim().split(":").map(Number),seconds=m*60+s;
      if(seconds>=300&&seconds<=1200)return seconds;
    }
    const n=Number(value);
    if(Number.isFinite(n)&&n>0){
      const seconds=n>100000?Math.round(n/1000):Math.round(n);
      if(seconds>=300&&seconds<=1200)return seconds;
    }
  }
  // Competition names and timer magnitude are not format evidence.
  return null;
}

function getMatchTotalLines(ev) {
  // Only the server-classified root-match candidates are eligible here.
  // Never infer a full-game line from generic p, related events or child markets.
  const candidates = Array.isArray(ev?.match_total_candidates) ? ev.match_total_candidates : [];
  const byLine = new Map(), lines = [];
  for (const factor of candidates) {
    if (!factor || !(ev.total_factor_sides?.[String(factor.f)]||["930","931"].includes(String(factor.f)))) continue;
    // PARI's pt is the line; p is not substituted because it may be a price/parameter.
    if (factor.pt == null || String(factor.pt).trim() === "") continue;
    const line = Number(factor.pt);
    if (!Number.isFinite(line) || line < 40 || line > 400 ||
        Math.abs(line * 2 - Math.round(line * 2)) > 1e-8) continue;
    const odds = Number(factor.v);
    if (factor.v == null || !Number.isFinite(odds) || odds <= 1 || odds > 1000) continue;
    const key = line.toFixed(2);
    let row=byLine.get(key);
    if(!row){row={line,odds:null,factorId:null,prices:[],source:"PARI",market:"full_game_total"};byLine.set(key,row);lines.push(row);}
    row.prices.push({factorId:String(factor.f),odds:String(factor.v),
      label:factor.name||factor.shortName||factor.kindName||null});
    const mappedSide=ev.total_factor_sides?.[String(factor.f)];
    if(mappedSide)row.prices[row.prices.length-1].side=mappedSide;
    // The server mapping is backed by the PARI basketball LIVE catalogue.
    if(row.odds==null){row.odds=String(factor.v);row.factorId=String(factor.f);}
  }
  // Do not reuse cached lines: an old market association can survive a
  // changing live event and display a line that no longer belongs to it.
  const cacheKey = "pari-total-lines-v3:" + String(ev?.id || "");
  try {
    if (lines.length) localStorage.setItem(cacheKey, JSON.stringify({savedAt:Date.now(), lines}));
  } catch (_) {}
  return lines.sort((a,b)=>a.line-b.line);
}
function inferPeriodLengthForForecast(ev) {
  const explicit=findPeriodLengthSeconds(ev);
  const periodCount=Number(ev?.period_count||ev?.live_fields?.period_count||
    ev?.external_live?.period_count||ev?.external_live?.live_fields?.period_count||0);
  if(!explicit||![2,4].includes(periodCount))return null;
  return {seconds:explicit,periods:periodCount,
    method:ev?.period_format_source?.source||"подтверждённый формат по ID соревнования"};
}

function estimateLiveTotalFromPeriod(ev,score,period,lengthInfo) {
  if(!score||!period||period<2||!lengthInfo)return null;
  const total=Number(score[0])+Number(score[1]), length=lengthInfo.seconds, periods=Number(lengthInfo.periods||4);
  if(!Number.isFinite(total)||total<=0||!Number.isFinite(length)||length<300)return null;
  if(![2,4].includes(periods)||period>periods)return null;
  const elapsedMin=(period-1)*length, elapsedMax=period*length;
  if(elapsedMin<12*60)return null;
  const gameSeconds=length*periods;
  const low=Math.round(total/elapsedMax*gameSeconds);
  const high=Math.round(total/elapsedMin*gameSeconds);
  if(!Number.isFinite(low)||!Number.isFinite(high)||low<=0||high<low||high>500)return null;
  const projection=Math.round((low+high)/2*10)/10;
  return {current:total,projection,low,high,sigma:Math.max(8,(high-low)/2.563),
    elapsed_seconds_min:elapsedMin,elapsed_seconds_max:elapsedMax,
    elapsed:Math.round((elapsedMin+elapsedMax)/12)/10,
    source:"period_range",period_length_seconds:length,period_count:periods,period_length_method:lengthInfo.method};
}
function marketReferenceForecast(lines) {
  const valid=(lines||[]).filter(x=>Number.isFinite(Number(x.line))&&!x.stale);
  if(!valid.length)return null;
  const sorted=valid.map(x=>Number(x.line)).sort((a,b)=>a-b);
  const projection=Math.round(sorted.reduce((sum,value)=>sum+value,0)/sorted.length*10)/10;
  return {ready:true,kind:"market_reference",estimate:{projection,low:sorted[0],high:sorted[sorted.length-1]},
    lines,message:"Рыночный ориентир PARI, не самостоятельная игровая модель"};
}
function automaticForecast(ev, options={}) {
  const feedChecked=Date.parse(ev?.feed_checked_at_utc||"");
  if(Number.isFinite(feedChecked)&&feedChecked-Date.now()>5000)
    return {ready:false,reason:"Время снимка находится в будущем: проверьте часы и синхронизацию"};
  if(Number.isFinite(feedChecked)&&Date.now()-feedChecked>120000)
    return {ready:false,reason:"Снимок LIVE устарел: ответ API получен более 2 минут назад"};
  if(ev?.clock_integrity?.valid===false)
    return {ready:false,reason:"Источник пометил таймер как противоречивый"};
  const initialScore=findLiveScore(ev),initialPeriod=findLivePeriod(ev);
  const scoreCheck=validateScoreTimeline(ev,initialScore,initialPeriod);
  if(!scoreCheck.valid)return {ready:false,reason:"Конфликт счёта: "+scoreCheck.reason};
  const lines=getMatchTotalLines(ev);
  const score=findLiveScore(ev), period=findLivePeriod(ev), clock=findLiveClock(ev);
  const lengthInfo=inferPeriodLengthForForecast(ev);
  const periodLength=lengthInfo?.seconds;
  const regularPeriods=Number(ev?.external_live?.period_count||lengthInfo?.periods||4);
  if(period&&period>regularPeriods)return {ready:false,reason:"Овертайм: нет подтверждённой модели дополнительного периода и правил рынка по ОТ"};
  if(score&&period&&clock&&periodLength){
    const estimate=estimateLiveTotal({...ev,external_live:{...(ev.external_live||{}),period_length_seconds:periodLength,period_count:ev.external_live?.period_count||lengthInfo.periods}},score,period,clock);
    if(estimate&&estimate.elapsed_seconds>0){
      if(period===1&&estimate.elapsed_seconds<180){
        const reference=marketReferenceForecast(lines);
        return reference?{...reference,reason:'Первые три минуты: линейное продолжение раннего всплеска или провала не используется как прогноз'}:
          {ready:false,lines,reason:'Первые три минуты: недостаточно текущей игры для устойчивого числового прогноза'};
      }
      const early=period<(Number(ev.external_live?.period_count||lengthInfo?.periods||4)===2?2:3)||estimate.elapsed_seconds<12*60;
      const formatUnverified=String(lengthInfo?.method||"").includes("предварительно");
      const preliminary=early||formatUnverified;
      const simulationCount=Number.isFinite(Number(options?.simulations))?Math.max(1000,Math.min(100000,Math.floor(Number(options.simulations)))):100000;
      const modeled=applyPoissonModel(estimate,lines,String(ev.id||"")+"|"+score.join(":")+"|"+clock,ev,period,clock,simulationCount);
      return {ready:true,kind:"live_tempo",estimate:{...modeled,confidence:preliminary?"низкая · предварительный формат/ранняя стадия":modeled.data_quality?.label||"ограниченная",preliminary},lines,
        message:preliminary?"Предварительная оценка: формат или стадия матча не подтверждены":"Единый основной прогноз · Монте-Карло — способ построения распределения, не отдельная модель"};
    }
  }
  // A period-only extrapolation is not a LIVE forecast: every model below
  // must consume a verified normalized timer or an explicit trusted countdown.
  // Missing optional box-score statistics do not affect this base calculation.

  const market=marketReferenceForecast(lines);
  if(market){
    const missing=[];
    if(!score)missing.push("счёт");
    if(!period)missing.push("период");
    if(!clock)missing.push("таймер");
    if(!periodLength)missing.push("длительность");
    const detail=ev.timer_block_reason||ev.live_fields?.timer_block_reason;
    return {...market,reason:"Расчёт по игре недоступен: отсутствуют "+missing.join(", ")+
      (detail?". Причина: "+detail:"")+". Показана линия букмекера."};
  }
  const missing=[];
  if(!score)missing.push("счёт");
  if(!period)missing.push("период");
  if(!clock)missing.push("таймер");
  if(!periodLength)missing.push("длительность периода");
  return {ready:false,reason:"Нельзя достоверно спрогнозировать без: "+missing.join(", "),lines};
}

function quarterHighlightInfo(ev){
  const period=findLivePeriod(ev),clock=findLiveClock(ev);
  if(Number(ev?.period_count||ev?.external_live?.period_count||inferPeriodLengthForForecast(ev)?.periods||4)!==4)return null;
  const length=Number(ev?.period_length_seconds||ev?.external_live?.period_length_seconds||inferPeriodLengthForForecast(ev)?.seconds||0);
  const match=String(clock||"").match(/^(\d{1,2}):([0-5]\d)$/);
  if(!period||!match||!Number.isFinite(length)||length<300||length>1200)return null;
  const remaining=Number(match[1])*60+Number(match[2]);
  if(remaining>length)return null;
  const elapsed=length-remaining;
  if(period>4||elapsed<270||elapsed>440)return null;
  return {period,elapsed,minute:Math.floor(elapsed/60),second:elapsed%60};
}
function periodHighlightInfo(ev){
  if(!isTwentyMinuteHalves(ev))return quarterHighlightInfo(ev);
  const period=findLivePeriod(ev),clock=findLiveClock(ev),m=/^(\d{1,2}):([0-5]\d)$/.exec(String(clock||""));
  if(![1,2].includes(period)||!m||ev?.clock_integrity?.valid===false||ev?.timer_semantics_verified!==true)return null;
  const elapsed=1200-Number(m[1])*60-Number(m[2]);
  return elapsed>=480&&elapsed<=960?{period,elapsed,minute:Math.floor(elapsed/60),second:elapsed%60,half:true}:null;
}

function scoringRegime(ev){
  const period=findLivePeriod(ev),info=inferPeriodLengthForForecast(ev);
  return window.PARIForecastCore.detectScoringRegime({nowMs:Date.now(),period,periodLengthSeconds:info?.seconds,
    timerVerified:ev?.timer_semantics_verified===true,
    snapshots:[...(ev.recent_snapshots||[]),{period,clock:findLiveClock(ev),score:findLiveScore(ev),captured_at:ev.feed_checked_at_utc}]});
}
function regimeMarkup(ev){
  const r=scoringRegime(ev);
  const labels={rising:"Резкий рост результативности",falling:"Резкое снижение результативности",burst:"Короткий всплеск / провал",stable:"Резкого изменения не обнаружено"};
  return '<p class="muted"><b>Динамика:</b> '+escapeHtml(r.available?labels[r.status]:r.reason)+
    (r.available?' · '+r.previousRate.toFixed(1)+' → '+r.recentRate.toFixed(1)+' очка/мин · окна '+r.previousWindowSeconds+'/'+r.recentWindowSeconds+' с':'')+
    '. Владения по этим снимкам не подтверждены; это изменение набора очков, а не доказанное изменение темпа атак.</p>';
}
function forecastSensitivity(ev,forecast,quarter){
  const core=window.PARIForecastCore,quarterRows=quarter?.lines||[];
  const regime=scoringRegime(ev);
  const quarterVariants=[...core.quarterSensitivity(quarter?.posterior,quarterRows),...core.regimeSensitivity(quarter?.posterior,quarterRows,regime)]
    .filter(v=>v.name!=="Вся история матча");
  if(quarter?.history_model?.ready)quarterVariants.push({name:'История команд · тот же турнир и сезон',projection:quarter.history_model.projection,
    probabilities:quarter.history_model.probabilities});
  const qRows=core.assessSensitivity(quarterRows,quarterVariants);
  let mRows=forecast?.estimate?.poisson?.probabilities||[];
  // At Q4 the entire regulation remainder is the remainder of Q4. Compare the
  // match model with separately specified rate priors on exactly that horizon.
  if(findLivePeriod(ev)===Number(inferPeriodLengthForForecast(ev)?.periods||4)&&quarter?.ready&&quarter.posterior?.ready){
    const offset=forecast.estimate?.current-quarter.current;
    if(Number.isFinite(offset)){
      const shifted=mRows.map(x=>({...x,line:x.line-offset}));
      const variants=[...core.quarterSensitivity(quarter.posterior,shifted),...core.regimeSensitivity(quarter.posterior,shifted,regime)].map(v=>({...v,
        probabilities:v.probabilities.map(x=>({...x,line:x.line+offset}))}));
      mRows=core.assessSensitivity(mRows,variants);
    }
  }
  return {quarter:qRows,match:mRows};
}
function calculationDataStatus(forecast,target){
  // A match-level possession diagnostic is not used by the quarter posterior.
  const possession=target==='match'?forecast?.estimate?.possession_model:null;
  const ready=forecast?.ready===true&&forecast?.kind!=='market_reference';
  return {model:(forecast?.ensemble||forecast?.estimate?.ensemble)?.active?'distribution_pool_shadow':possession?.applied?'possession_shotmix':target==='match'?'score_clock':'gamma_poisson',
    requiredStatisticsReady:ready,
    requiredStatisticsMissing:ready?[]:[forecast?.reason||'нет пригодного расчёта']};
}
function confirmationSummary(signal){
  const c=signal?.confirmations||{};
  const describe=(label,x)=>label+': '+(!x?.available?'нет данных':Number.isFinite(x.projection)?
    x.projection.toFixed(1)+' оч. · '+(x.agrees?'совпадает':'расходится'):'получено');
  const mixture=signal?.ensemble?.active?'Общая смесь: '+signal.ensemble.components.map(x=>x.label+' '+Math.round(x.weight*100)+'%').join(', ')+
    ' · веса экспериментальные. ':'Одна доступная модель; объединение не выполнено. ';
  return mixture+describe('Владения и броски',c.possessions)+' · '+describe('История команд',c.history)+
    ' · сценарии: '+(c.scenarios?.available?(c.scenarios.stable?'устойчивы':'расходятся'):'не проверены')+
    ' · фолы: '+(signal?.statisticsReady?'получены; бонус отдельно не подтверждён':'нет полного подтверждения');
}
function signalEvaluations(ev,forecast,quarterForecast){
  const at=Date.parse(ev?.feed_checked_at_utc||"");
  const clock=findLiveClock(ev),length=inferPeriodLengthForForecast(ev)?.seconds;
  const timer=String(clock||"").match(/^(\d{1,2}):([0-5]\d)$/);
  const elapsed=timer&&Number.isFinite(length)?length-(Number(timer[1])*60+Number(timer[2])):null;
  const withMarkets=(rows,target)=>(rows||[]).map(row=>({...row,market:(ev.verified_total_markets||[]).find(m=>
    String(m.eventId)===String(ev.id)&&m.target===target&&m.line===row.line&&
    (target==="match"||m.period===findLivePeriod(ev)))||null}));
  const sensitivity=forecastSensitivity(ev,forecast,quarterForecast);
  const periodTarget=isTwentyMinuteHalves(ev)?"half":"quarter";
  const required=["field_goals_attempted","free_throws_attempted","offensive_rebounds","turnovers","team_fouls"];
  const periodMetrics=new Set(calculationStatRows(ev,findLivePeriod(ev)).filter(r=>{
    const home=parseStatCount(r.home),away=parseStatCount(r.away);
    return home&&away&&Number.isInteger(home.value)&&home.value>=0&&Number.isInteger(away.value)&&away.value>=0;
  }).map(r=>r.metric_key));
  if(periodMetrics.has('two_pointers_attempted')&&periodMetrics.has('three_pointers_attempted'))periodMetrics.add('field_goals_attempted');
  return window.PARIForecastCore.evaluateSignals({
    nowMs:Date.now(),regime:scoringRegime(ev),
    statisticsReady:["field_goals_attempted","free_throws_attempted","offensive_rebounds","turnovers","team_fouls"]
      .every(k=>(ev.statistics_quality?.calculation_metrics??ev.statistics_quality?.available_metrics??[]).includes(k))&&!(ev.statistics_quality?.conflicts||[]).length,
    statisticsMissing:["field_goals_attempted","free_throws_attempted","offensive_rebounds","turnovers","team_fouls"]
      .filter(k=>!(ev.statistics_quality?.calculation_metrics??ev.statistics_quality?.available_metrics??[]).includes(k)),
    ageSeconds:Number.isFinite(at)?(Date.now()-at)/1000:null,
    period:findLivePeriod(ev),periodCount:inferPeriodLengthForForecast(ev)?.periods,elapsedSeconds:elapsed,periodLengthSeconds:length,
    timerVerified:ev?.timer_semantics_verified===true,
    clockValid:ev?.clock_integrity?.valid!==false&&!!findLiveClock(ev),
    scoreValid:validateScoreTimeline(ev,findLiveScore(ev),findLivePeriod(ev)).valid,
    [periodTarget]:{...calculationDataStatus(quarterForecast,periodTarget),ensemble:quarterForecast.ensemble,
      scoringMarksUsed:quarterForecast.scoring_marks?.ready===true,
      confirmationProjection:quarterForecast.possession_projection,
      historicalProjection:quarterForecast.history_model?.ready?quarterForecast.history_model.projection:null,
      statisticsReady:required.every(k=>periodMetrics.has(k))&&!(ev.statistics_quality?.conflicts||[]).length,
      statisticsMissing:required.filter(k=>!periodMetrics.has(k)),ready:quarterForecast.ready,current:quarterForecast.current,preliminary:quarterForecast.preliminary,probabilities:withMarkets(sensitivity.quarter,periodTarget)},
    match:{...calculationDataStatus(forecast,'match'),ensemble:forecast.estimate?.ensemble,
      confirmationProjection:forecast.estimate?.possession_model?.projectionExact,
      ready:forecast.ready&&forecast.kind==="live_tempo",current:forecast.estimate?.current,preliminary:forecast.estimate?.preliminary,
      probabilities:withMarkets(sensitivity.match,"match")}
  });
}
function prioritySignals(ev,forecast,quarterForecast){
  return signalEvaluations(ev,forecast,quarterForecast).filter(x=>x.priority===true);
}
function q4ModelComparisonMarkup(ev,forecast,quarter,line){
  const estimate=forecast?.estimate;
  if(forecast?.kind!=="live_tempo"||findLivePeriod(ev)!==4||
     ev?.timer_semantics_verified!==true||!estimate||estimate.preliminary||
     !Number.isFinite(estimate.period_elapsed_seconds)||estimate.period_elapsed_seconds<120||
     !Number.isFinite(estimate.elapsed_seconds)||estimate.elapsed_seconds<=0||
     !Number.isFinite(estimate.remaining_seconds)||estimate.remaining_seconds<=0||
     !Number.isFinite(estimate.current)||!Number.isFinite(estimate.projection)||
     !validateScoreTimeline(ev,findLiveScore(ev),4).valid)return "";
  const tempo=estimate.current*(1+estimate.remaining_seconds/estimate.elapsed_seconds);
  const predictions=[["Простой темп матча",tempo],["Основная модель",estimate.projection]];
  const remaining=quarter?.posterior?.expectedRemaining;
  if(quarter?.ready&&quarter.period===4&&!quarter.preliminary&&Number.isFinite(remaining))
    predictions.push(["По модели остатка Q4",estimate.current+remaining]);
  const marketLine=line==null?NaN:Number(line);
  const sides=new Set(predictions.map(([,value])=>Math.sign(value-marketLine)));
  const interval=estimate.poisson;
  const inside=Number.isFinite(interval?.low80)&&Number.isFinite(interval?.high80)&&
    marketLine>=interval.low80&&marketLine<=interval.high80;
  const comparison=!Number.isFinite(marketLine)?"Линия недоступна.":
    sides.size>1||sides.has(0)?"Оценки расходятся или совпадают с линией.":
    "Все оценки "+(sides.has(1)?"выше":"ниже")+" линии "+marketLine+".";
  return '<details class="technical-details"><summary>Сравнение расчётов Q4</summary>'+
    '<p>Основное время · '+predictions.map(([name,value])=>name+" "+value.toFixed(1)).join(" · ")+'</p>'+
    '<p>'+comparison+(inside?' Линия внутри 80% диапазона основной модели.':'')+
    ' Расчёты используют общий счёт и таймер, поэтому их согласие само по себе не подтверждает сигнал.</p></details>';
}
function signalQualityMarkup(evaluations){
  const rows=["match","quarter","half"].map(target=>evaluations.find(x=>x.target===target)).filter(Boolean);
  if(!rows.length)return '<p class="muted">Сигнала нет: нет пригодного расчёта и линии.</p>';
  return '<details class="technical-details"><summary>Почему нет уверенного сигнала</summary>'+rows.map(x=>
    '<p><b>'+(x.target==="match"?'Матч':x.target==="half"?'Тайм':'Четверть')+' · '+escapeHtml(x.status)+'</b>: '+escapeHtml(x.reasons.join('; '))+'.</p>'+
    (x.market?.pricesVerified?'<p>Данные PARI получены: ТБ '+escapeHtml(x.market.overOdds)+' · ТМ '+escapeHtml(x.market.underOdds)+
      ' · линия '+escapeHtml(x.line)+' · '+(x.market.includesOvertime?'рынок с ОТ':'тотал конкретной четверти')+
      '. Свежесть — по времени ответа; время изменения котировки провайдером неизвестно.</p>':'')+
    (x.comparison?'<p>Коэффициент '+x.comparison.odds+' · безубыточность без возвратов '+(100*x.comparison.breakEvenConditional).toFixed(1)+
      '% · модельная доходность '+(100*x.comparison.modelExpectedReturn).toFixed(1)+'% (не подтверждённое преимущество).</p>':'' )).join('')+'</details>';
}
function priorityLabel(signal){
  const probability=signal.probability>=0.999?"≥99.9":(signal.probability*100).toFixed(1);
  return (signal.target==="quarter"?"Четверть Q"+signal.period:signal.target==="half"?"Тайм "+signal.period:"Матч · основное время")+
    " · "+signal.direction+" "+signal.line+(signal.calibrated?" · "+probability+"%":" · экспериментальная оценка");
}
let prioritySignalsExpiresAt=0;
function expirePrioritySignals(){
  if(!prioritySignalsExpiresAt||Date.now()<prioritySignalsExpiresAt)return;
  prioritySignalsExpiresAt=0;
  if($("priorityForecasts"))$("priorityForecasts").textContent="Направления скрыты: ответ API старше 90 секунд. Ожидаем свежие данные.";
  document.querySelectorAll(".priority-signal,.research-signal").forEach(el=>el.remove());
  document.querySelectorAll(".live-match-priority,.live-match-research").forEach(el=>el.classList.remove("live-match-priority","live-match-research"));
}
setInterval(expirePrioritySignals,5000);
document.addEventListener("visibilitychange",expirePrioritySignals);

function aiModelAnalysis(ev,matchForecast,quarterForecast){
  // The AI-labelled panel is a view of the canonical forecast, not a second estimator.
  const makePrimary=(forecast,isQuarter)=>{
    if(!forecast?.ready||(!isQuarter&&forecast.kind==="market_reference"))return null;
    const estimate=isQuarter?forecast:forecast.estimate;
    if(!estimate||!Number.isFinite(Number(estimate.projection))||!Number.isFinite(Number(estimate.current)))return null;
    const distribution=estimate.poisson||forecast.poisson;
    const probabilities=Array.isArray(distribution?.probabilities)?distribution.probabilities:[];
    const strongest=probabilities.slice().sort((a,b)=>Math.abs(Number(b.pOver)-Number(b.pUnder))-Math.abs(Number(a.pOver)-Number(a.pUnder)))[0]||null;
    const drivers=isQuarter?(forecast.context_factors||[]):(estimate.context_factors||[]);
    return {kind:isQuarter?(forecast.target||"quarter"):"match",projection:Number(estimate.projection),current:Number(estimate.current),
      probabilities,strongest,confidence:forecast.preliminary||estimate.preliminary?"низкая · предварительный ориентир":
        (estimate.data_quality?.label||"ограниченная · единый основной расчёт"),
      drivers:drivers.slice(0,5),distribution:distribution?.distribution||"основное прогнозное распределение"};
  };
  return {match:makePrimary(matchForecast,false),quarter:makePrimary(quarterForecast,true)};
}

function classicBasketballModelAnalysis(ev,matchForecast,quarterForecast,kind="match"){
  const isQuarter=kind==="quarter";
  const forecast=isQuarter?quarterForecast:matchForecast;
  if(!forecast?.ready||(!isQuarter&&forecast.kind==="market_reference"))return {models:[],consensus:null,groups:[],anomaly:null,mlStatus:"ожидают подтверждённой игровой выборки"};
  const estimate=isQuarter?forecast:forecast.estimate;
  const current=Number(estimate?.current);
  const projection=Number(estimate?.projection);
  if(!Number.isFinite(current)||!Number.isFinite(projection))return {models:[],consensus:null,groups:[],anomaly:null,mlStatus:"ожидают подтверждённой игровой выборки"};
  const lines=(Array.isArray(forecast.lines)?forecast.lines:[]).filter(x=>Number.isFinite(Number(x.line)));
  const period=findLivePeriod(ev),clock=findLiveClock(ev);
  const info=inferPeriodLengthForForecast(ev);
  const length=Number(ev?.period_length_seconds||ev?.external_live?.period_length_seconds||info?.seconds||0);
  const elapsed=isQuarter?Number(forecast.elapsed)*60:Number(estimate.elapsed_seconds||0);
  const remaining=isQuarter
    ?(clock&&length?Math.max(0,(Number(clock.split(":")[0])*60+Number(clock.split(":")[1]))):null)
    :Number(estimate.remaining_seconds??(Number(estimate.remaining_minutes)*60));
  const safeSigma=Math.max(2,Number(isQuarter?Math.sqrt(Math.max(1,projection-current))*1.2:estimate.sigma||0),Math.sqrt(Math.max(1,projection-current))*1.15);
  const models=[];
  const add=(name,pred,sigma,detail,weight=1)=>{
    if(!Number.isFinite(pred)||pred<current-0.01||pred>400)return;
    const role=name==="Модель владений"?"модель среднего · владения":
      name==="Модель концовки"?"эвристика концовки":
      name==="Динамика четверти"?"модель среднего · темп периода":"модель среднего · темп";
    models.push({name,role,projection:Math.round(pred*10)/10,sigma:Math.max(1,Number(sigma)||safeSigma),detail,weight});
  };
  const linear=elapsed>0&&length>0
    ?current/elapsed*(isQuarter?length:length*Number(ev?.external_live?.period_count||info?.periods||4))
    :projection;
  add("Линейный темп",linear,Math.max(2,Math.sqrt(Math.max(1,linear-current))*1.3),"Текущие очки ÷ прошедшее время × полная длительность",1);
  // The primary distribution is shown separately; do not count it as another model.
  // Monte Carlo is a numerical sampler of the primary distribution, not an independent model.
  const completed=[];
  if(!isQuarter){
    for(let i=0;i<Math.max(0,Number(period||1)-1);i++){
      const v=readPeriodScore(ev,i);if(Number.isFinite(v)&&v>0)completed.push(v);
    }
  }
  const recent=completed.length?completed[completed.length-1]:null;
  let dynamic=linear;
  if(recent!=null&&length>0&&elapsed>0){
    const rate=recent/(length/60),global=current/(elapsed/60);
    dynamic=linear*0.72+(current+rate*(remaining/60))*0.28;
    add("Динамический темп",dynamic,safeSigma*1.05,"72% общий темп + 28% темп последнего завершённого периода",1.05);
  }
  const possession=isQuarter?forecast.possession_model:estimate.possession_model;
  if(possession?.applied&&Number.isFinite(Number(isQuarter?forecast.possession_projection:possession.projection))){
    add("Модель владений",Number(isQuarter?forecast.possession_projection:possession.projection),safeSigma*0.95,
      "Владения × очки за владение (PPP)",1.2);
  }
  // Legacy Bayesian blend mixed a full-game projection with a one-quarter average; excluded pending validation.
  // The former regression averaged correlated pace estimates without trained coefficients; excluded.
  if(!isQuarter&&Number(period)===(Number(ev?.external_live?.period_count||info?.periods||4))&&Number.isFinite(remaining)){
    const score=findLiveScore(ev),margin=score?Math.abs(score[0]-score[1]):null;
    let endgame=projection,detail="Базовый прогноз без неподтверждённых поправок";
    if(margin!=null&&remaining<=360){
      if(margin<=8){endgame=projection+(360-remaining)/360*2.5;detail="Близкая концовка: возможные тактические фолы";}
      else if(margin>=16){endgame=projection-(360-remaining)/360*1.5;detail="Большая разница: риск замедления концовки";}
    }
    add("Модель концовки",endgame,safeSigma*1.1,detail,0.9);
  }
  const smoothValues=isQuarter?[]:completed;
  let anomaly=null;
  if(smoothValues.length>=2){
    const avg=smoothValues.reduce((x,y)=>x+y,0)/smoothValues.length;
    const sd=Math.sqrt(smoothValues.reduce((x,y)=>x+(y-avg)**2,0)/smoothValues.length);
    const cv=avg>0?sd/avg:1;
    const isSmooth=cv<=0.18;
    const adjusted=isSmooth?projection*0.98+avg*(Number(ev?.external_live?.period_count||4)-Number(period||1))*0.02:projection;
    // Smooth Game is a trajectory diagnostic, not a separately calibrated forecast.
    anomaly={smooth:isSmooth,cv:Math.round(cv*1000)/10,average:Math.round(avg*10)/10,sd:Math.round(sd*10)/10};
  }
  // Дополнительные модели с прозрачными требованиями к данным.
  const remainingMinutes=Number.isFinite(remaining)?Math.max(0,remaining/60):null;
  const elapsedMinutes=elapsed/60;
  const priorRate=completed.length&&length>0?(completed.reduce((a,b)=>a+b,0)/completed.length)/(length/60):(elapsedMinutes>0?current/elapsedMinutes:NaN);
  const tools=[];
  tools.push({name:"Марковская модель владений",status:"не активна",detail:"Нет проверенной матрицы переходов владений; текущая модель владений не выдаётся за Марковскую цепь"});
  tools.push({name:"Gamma-Poisson / Калман",status:"Gamma-Poisson: основной прогноз Q · Kalman: не активен",detail:"Gamma-Poisson формирует распределение текущего периода; Kalman исключён, независимым подтверждением не считается"});
  tools.push({name:"CatBoost / LightGBM",status:"ожидают обучения",detail:"Нужны размеченные завершённые матчи; прогноз не подменяется эвристикой"});
  tools.push({name:"Калибровка вероятностей",status:"ожидает выборку",detail:"Нужны прогнозы и финальные исходы для Brier score и reliability calibration"});
  if(!models.length)return {models:[],consensus:null,groups:[],anomaly,mlStatus:"недостаточно данных для расчёта"};
  // One canonical forecast drives every headline block. Alternative methods remain diagnostics only.
  const primaryDistribution=estimate.poisson||forecast.poisson||null;
  const lineResults=Array.isArray(primaryDistribution?.probabilities)?primaryDistribution.probabilities:[];
  const strongest=lineResults.slice().sort((a,b)=>Math.abs(Number(b.pOver)-Number(b.pUnder))-Math.abs(Number(a.pOver)-Number(a.pUnder)))[0]||null;
  const confidence=forecast.preliminary||estimate.preliminary?"не подтверждена · ранняя стадия/формат":"не калибрована · нет независимой размеченной выборки";
  const consensus={projection:Math.round(projection*10)/10,
    sigma:primaryDistribution?.variance!=null?Math.sqrt(primaryDistribution.variance):Number(estimate.sigma||safeSigma),
    strongest,probabilities:lineResults,confidence};
  for(const model of models){model.direction="альтернативная оценка";model.line=null;model.probability=null;}
  const groups=[];
  return {models,consensus,groups,anomaly,tools,
    mlStatus:"Основной прогноз единственный. Вероятности не калиброваны: нет независимой размеченной выборки."};
}
function classicModelPanelHtml(){return "";}
function combinedForecastReviewHtml(ev,matchForecast,quarterForecast){
  const sections=[];
  const historical=quarterForecast?.history_model;
  if(historical?.ready)sections.push('<p><b>Числовая проверка по прошлым играм:</b> ориентир текущего периода '+historical.projection.toFixed(1)+
    ' · '+historical.context.samples.join(' / ')+' игр команд, '+historical.context.uniqueGames+' уникальных матчей того же турнира и сезона. История используется в отдельном расчёте и проверке чувствительности; независимая точность этого варианта пока не подтверждена.</p>');
  else sections.push('<p><b>История в числовом расчёте:</b> '+escapeHtml(historical?.reason||'нет пригодного исторического ориентира')+'. Отсутствующие прошлые игры не заменяются вымышленными средними.</p>');
  const drought=window.PARIForecastCore.scoringDrought({snapshots:ev.recent_snapshots||[],period:Number(ev.period),
    periodLengthSeconds:Number(ev.period_length_seconds),timerVerified:ev.timer_semantics_verified===true,nowMs:Date.now()});
  if(drought.available)sections.push('<p><b>Ход результативности:</b> наблюдаемый отрезок без очков — не менее '+
    formatElapsedClock(drought.scorelessSecondsLowerBound)+(drought.latePeriod?' · последние две минуты периода':'')+
    '. После засухи вероятность попадания автоматически не повышается. Для объяснения нужны владения, броски и штрафные; концовка может как ускориться, так и замедлиться.</p>');
  for(const [target,forecast] of [['match',matchForecast?.estimate],['period',quarterForecast]]){
    const markets=(ev.verified_total_markets||[]).filter(m=>m.suspended!==true&&
      (target==='match'?m.target==='match':m.target==='quarter'&&Number(m.period)===Number(ev.period)));
    markets.sort((a,b)=>a.line-b.line);
    const market=markets[Math.floor((markets.length-1)/2)];
    if(!market)continue;
    const primary=forecast?.poisson?.probabilities?.find(p=>Number(p.line)===Number(market.line));
    const learned=ev.learning?.[target],council=ev.agent_council?.[target];
    const alternative=learned?.status==='shadow'&&window.PARILearning?window.PARILearning.empirical(learned,market.line):null;
    const side=p=>p&&Number.isFinite(p.pOver)&&Number.isFinite(p.pUnder)?(p.pOver>=p.pUnder?'ТБ':'ТМ'):null;
    const a=side(primary),b=side(alternative);
    const disagreement=a&&b&&a!==b;
    const text=disagreement?'Модели расходятся: направление не подтверждено':a&&b?'Оба расчёта дают '+a+'; это согласие расчётов, не проверенный шанс':a?'Основной расчёт: '+a+'; второй расчёт недоступен':'Недостаточно сопоставимых расчётов';
    const votes=council?.votes;
    const agents=votes?'Проверки агентов: поддержка '+votes.support+', возражения '+votes.challenge+', нет данных '+votes.abstain+'. Голоса не прибавляются к вероятности.':'Проверки агентов пока недоступны.';
    sections.push('<p><b>'+escapeHtml(target==='match'?'Матч':'Текущая четверть')+' · линия '+escapeHtml(market.line)+'</b>: '+escapeHtml(text)+'. '+escapeHtml(agents)+
      (forecast?.posterior?.priorQuarterCount===0?' Первая четверть: отдельного ориентира прошлых периодов нет; ранний всплеск или провал может искажать прогноз.':'')+
      (market.includesOvertime===true?' Модель без ОТ несовместима с этой линией с ОТ.':'')+'</p>');
  }
  return '<div class="forecast-main"><b>Совместная проверка общего анализа</b>'+sections.join('')+'<p>Общий процент рассчитывается из смеси доступных распределений. Голоса агентов и количество зависимых инструментов его не повышают; веса экспериментальные.</p></div>';
}
function unifiedToolsPanelHtml(ev,matchData,quarterData,matchForecast,quarterForecast,matchMarketLines=[]){
  const m=matchForecast?.ready&&matchForecast.kind!=="market_reference"?matchForecast.estimate:null,q=quarterForecast?.ready?quarterForecast:null;
  const md=m?.poisson||null,qd=q?.poisson||null;
  const nearest=(rows,c)=>Array.isArray(rows)?rows.filter(x=>Number.isFinite(Number(x?.line))).slice().sort((a,b)=>Math.abs(Number(a.line)-Number(c))-Math.abs(Number(b.line)-Number(c)))[0]||null:null;
  const marketM=nearest(matchMarketLines,m?.projection),marketQ=nearest(q?.market_lines,q?.projection);
  const pick=(d,market,c)=>Array.isArray(d?.probabilities)?(market?d.probabilities.find(x=>Number(x.line)===Number(market.line))||null:d.probabilities.slice().sort((a,b)=>Math.abs(Number(a.line)-Number(c))-Math.abs(Number(b.line)-Number(c)))[0]||null):null;
  const ml=pick(md,marketM,m?.projection),ql=pick(qd,marketQ,q?.projection),mln=marketM?.line??ml?.line??null,qln=marketQ?.line??ql?.line??null;
  const numeric=(v,l)=>{if(v==null||!Number.isFinite(Number(v)))return "—";if(l==null||!Number.isFinite(Number(l)))return Number(v).toFixed(1)+" · линия отсутствует";const d=Number(v)-Number(l);return Number(v).toFixed(1)+" · "+(Math.abs(d)<.05?"числовой центр совпадает с линией":d>0?"числовой центр выше на "+d.toFixed(1):"числовой центр ниже на "+Math.abs(d).toFixed(1))+" · не вероятность";};
  const prob=(d,l,c,line)=>!d?"—":!l?numeric(c,line):"ТБ "+(l.pOver*100).toFixed(1)+"% / ТМ "+(l.pUnder*100).toFixed(1)+"% / возврат "+((l.pPush||0)*100).toFixed(1)+"%"+(l.direction==="без выраженного преимущества"?" · вероятности близки":"");
  const find=(d,n)=>d?.models?.find(x=>x.name===n)||null;
  const reg=[
    {id:"primary",name:"Единый основной прогноз",role:"единственный основной расчёт",mv:m?{distribution:true}:null,qv:q?{distribution:true}:null,status:"активен"},
    {id:"linear-pace",name:"Линейный темп",role:"числовой центр по очкам и времени",mv:find(matchData,"Линейный темп"),qv:find(quarterData,"Линейный темп"),status:"числовой центр"},
    {id:"poisson",name:"Пуассон",role:"механизм генерации распределения; не отдельный голос",mv:md?{distribution:true}:null,qv:qd?{distribution:true}:null,status:"часть распределения"},
    {id:"monte-carlo",name:"Монте‑Карло",role:"способ симуляции распределения",mv:md?{distribution:true}:null,qv:qd?.simulations>0?{distribution:true}:null,status:"симулятор, не отдельная модель"},
    {id:"scenario-ensemble",name:"Ансамбль сценариев",role:"взвешенная смесь сценариев; не независимый голос",mv:md?.scenarios?.length?{distribution:true}:null,qv:null,status:"экспериментальный · не калиброван"},
    {id:"dynamic-tempo",name:"Динамика темпа / концовки",role:"зависимая эвристическая оценка",mv:find(matchData,"Динамический темп")||find(matchData,"Модель концовки"),qv:find(quarterData,"Динамика четверти"),status:"эвристика"},
    {id:"possessions",name:"Модель владений",role:"будущий объём бросков × сглаженная реализация; компонент смеси",mv:find(matchData,"Модель владений"),qv:Number.isFinite(q?.possession_projection)?{projection:q.possession_projection}:null,status:Number.isFinite(q?.possession_projection)?"рассчитан остаток четверти":m?.possession_model?.reason||"нет полных попыток, потерь и подборов в нападении"},
    {id:"gamma-poisson",name:"Gamma‑Poisson",role:"базовое распределение темпа; компонент, не второй голос",mv:null,qv:q?.posterior?.ready?{distribution:true,sourceDistribution:q.base_model}:null,status:q?.posterior?.ready?"активна для Qn":"нет данных для распределения Qn"},
    {id:"team-history",name:"История команд",role:"совместимые прошлые игры; числовой компонент смеси",mv:null,qv:q?.history_model?.ready?{distribution:true,sourceDistribution:q.history_model,projection:q.history_model.projection}:null,status:q?.history_model?.reason||"рассчитано"},
    {id:"trained",name:"Обученная модель",role:"проверенный по времени числовой кандидат; компонент смеси",mv:ev.learning?.match?.status==='shadow'?{projection:ev.learning.match.center}:null,qv:ev.learning?.period?.status==='shadow'?{projection:ev.learning.period.center}:null,status:ev.learning?.period?.reason||"ожидает совместимого входа"},
    {id:"kalman",name:"Фильтр Калмана",role:"сглаживание скрытого темпа",mv:null,qv:null,status:"отключён · нет проверенной реализации"},
    {id:"smooth-game",name:"Smooth Game",role:"диагностика траектории, не прогноз",mv:matchData?.anomaly||null,qv:null,status:matchData?.anomaly?"диагностика":"нет истории завершённых четвертей"},
    {id:"bayesian-legacy",name:"Прежняя Байесовская",role:"исключена после проверки",mv:null,qv:null,status:"исключена · смешивала несовместимые цели"},
    {id:"dynamic-regression",name:"Динамическая регрессия",role:"требует обученных коэффициентов",mv:null,qv:null,status:"не обучена"},
    {id:"markov",name:"Марковская модель владений",role:"переходы состояний владений",mv:null,qv:null,status:"отключена · нет play-by-play и матрицы переходов"},
    {id:"catboost",name:"CatBoost / LightGBM",role:"обучаемые ML-модели",mv:null,qv:null,status:"не обучены · нет размеченной выборки"},
    {id:"calibration",name:"Калибровка вероятностей",role:"Brier score / reliability",mv:null,qv:null,status:"не активна · мало независимых исходов"}
  ];
  const active=[],inactive=[];
  for(const t of reg){
    const mv=t.mv,qv=t.qv;
    t.match=t.id==="smooth-game"?(matchData?.anomaly?"диагностика; прогноза нет":"недостаточно истории"):mv?(mv.distribution?prob(md,ml,m?.projection,mln):numeric(mv.projection,mln)):(t.id==="gamma-poisson"?"не поддерживает цель матча":"не выдаёт отдельный прогноз");
    t.quarter=t.id==="smooth-game"?"не поддерживает цель четверти":qv?(qv.distribution?prob(qv.sourceDistribution||qd,pick(qv.sourceDistribution||qd,marketQ,qv.projection??q?.projection),qv.projection??q?.projection,qln):numeric(qv.projection,qln)):"не выдаёт отдельный прогноз";
    if(t.id==="smooth-game"&&matchData?.anomaly)t.status=(matchData.anomaly.smooth?"ровная траектория":"неровная траектория")+" · CV "+matchData.anomaly.cv+"%";
    (mv||qv?active:inactive).push(t);
  }
  const critical=[];
  if(m?.overtime_policy==="not_included_market_rule_unverified")critical.push("Модель считает основное время; тотал матча PARI включает ОТ (правило 8.1).");
  if(ev?.clock_integrity?.valid===false)critical.push("Таймер источника противоречив — прогноз четверти заблокирован.");
  const formatInfo=inferPeriodLengthForForecast(ev||{});
  if(!formatInfo||String(formatInfo.method||"").includes("предварительно"))critical.push("Формат / длительность периода не подтверждены.");
  const feedAt=Date.parse(ev?.feed_checked_at_utc||"");
  if(Number.isFinite(feedAt)&&Date.now()-feedAt>120000)critical.push("Снимок LIVE устарел более чем на 2 минуты.");
  if(ev?.model_scope_note)critical.push(ev.model_scope_note);
  const centre=ev?.pari_match_centre;
  if(centre&&centre.state!=="score_reconciled"){
    const states={not_available:"поток статистики не подключён для этого события",no_events:"источник не передал события",request_failed:"запрос не выполнен",identity_mismatch:"не совпала идентичность матча",score_not_synchronized:"счёт источника отличается от линии",period_score_conflict:"не совпали очки периодов",source_score_conflict:"в потоке противоречит счёт",period_not_synchronized:"не совпал период",clock_not_synchronized:"игровые часы отличаются более чем на 90 секунд"};
    critical.push("Матч-центр PARI: "+(states[centre.state]||"ответ не прошёл проверку согласованности")+". Эти данные не добавлены в расчёт.");
  }
  const possessionMissing=ev?.statistics_quality?.possession_model_missing||[];
  if(possessionMissing.length){
    const labels={field_goals_attempted:"попытки с игры",free_throws_attempted:"попытки штрафных",offensive_rebounds:"подборы в нападении",turnovers:"потери"};
    critical.push("Для модели владений ещё нужны: "+possessionMissing.map(k=>labels[k]||k).join(", ")+". Общий счёт не заменяет эти показатели.");
  }
  const learningInputs=ev?.statistics_quality?.learning_model_inputs;
  if(learningInputs){
    const names={field_goals_attempted:"попытки с игры",free_throws_attempted:"попытки штрафных",offensive_rebounds:"подборы в нападении",turnovers:"потери",team_fouls:"командные фолы"};
    const missing=(learningInputs.missing_inputs||[]).map(k=>names[k]||k);
    critical.push("Обучаемая модель: подтверждено "+(learningInputs.eligible_inputs||[]).length+"/"+(learningInputs.required||[]).length+" входных показателей"+(missing.length?"; не хватает: "+missing.join(", "):"; все пять входов пригодны")+". Это готовность данных, не гарантия выбора полного профиля.");
  }
  if(ev?.statistics_quality?.conflicts?.length)critical.push("Обнаружены расхождения статистических источников: "+ev.statistics_quality.conflicts.length+".");
  const warningsHtml=critical.length?'<div class="live-critical-warnings"><b>Ограничения</b><ul>'+critical.map(x=>'<li>'+escapeHtml(x)+'</li>').join("")+'</ul></div>':"";
  const row=t=>'<tr><td data-label="Инструмент"><b>'+escapeHtml(t.name)+'</b><small>'+escapeHtml(t.id)+'</small></td><td data-label="Статус / роль">'+escapeHtml(t.status)+'<small>'+escapeHtml(t.role)+'</small></td><td data-label="Матч">'+escapeHtml(t.match)+'</td><td data-label="Период">'+escapeHtml(t.quarter)+'</td></tr>';
  const applicable=reg.filter(t=>!["smooth-game","bayesian-legacy","kalman","dynamic-regression","markov","catboost","calibration"].includes(t.id)).length;
  const calculated=reg.filter(t=>t.mv||t.qv).length;
  const unavailable=reg.length-calculated;
  return '<section class="classic-model-panel unified-tools-panel"><div class="calc-section-head"><div><span class="eyebrow">MODEL REGISTRY</span><h3>Все инструменты · общий реестр</h3><p>Применимо: '+applicable+' · рассчитано сейчас: '+calculated+' · недоступно: '+unavailable+'</p></div></div>'+warningsHtml+
    '<table class="calc-table unified-tools-table"><thead><tr><th>Инструмент</th><th>Статус / роль</th><th>Матч: тотал, уклон</th><th>'+escapeHtml(livePeriodLabel(ev,q?.period||findLivePeriod(ev)))+': тотал, уклон</th></tr></thead><tbody>'+active.map(row).join("")+'</tbody></table>'+
    '<details><summary>Недоступны / отключены: '+inactive.length+' — раскрыть</summary><table class="calc-table unified-tools-table"><tbody>'+inactive.map(row).join("")+'</tbody></table></details>'+
    '<p class="muted">Вероятности показаны только из собственного распределения. Числовой уклон не является вероятностью или доказанным преимуществом; зависимые методы не считаются независимыми голосами.</p></section>';
}

function aiSignalHtml(signal,title){
  if(!signal)return '<p class="muted">Основной расчёт: недостаточно подтверждённых данных</p>';
  const best=signal.strongest;
  const direction=best
    ?(best.direction==="без преимущества"?"Нет перевеса":best.direction)+" относительно линии "+best.line
    :"Линия PARI не получена — направление не определяется";
  return '<div class="ai-model-panel"><b>'+escapeHtml(title)+'</b><div class="ai-model-number">'+signal.projection+'</div>'+
    '<p><b>Направление: '+escapeHtml(direction)+'</b>'+(best?' · ТБ '+(best.pOver*100).toFixed(1)+'% / ТМ '+(best.pUnder*100).toFixed(1)+'%':'')+
    ' · уверенность: '+escapeHtml(signal.confidence)+'</p>'+
    '<small>'+escapeHtml(signal.drivers.join(" · "))+'</small><small>Это тот же основной прогноз, а не независимая ИИ-модель.</small></div>';
}
function findQuarterClockFromElapsed(ev,period,length){
  if(ev?.clock_integrity?.valid===false)return null;
  const verified=ev?.timer_semantics_verified===true||ev?.live_fields?.timer_semantics_verified===true;
  if(!verified)return null;
  if(!Number.isInteger(Number(period))||!Number.isFinite(Number(length))||Number(length)<300)return null;
  const periodRaw=ev?.period_elapsed_seconds??ev?.live_fields?.period_elapsed_seconds;
  const matchRaw=ev?.match_elapsed_seconds??ev?.live_fields?.match_elapsed_seconds;
  const periodElapsed=periodRaw==null?NaN:Number(periodRaw);
  const matchElapsed=matchRaw==null?NaN:Number(matchRaw);
  const elapsedInQuarter=Number.isFinite(periodElapsed)?periodElapsed:
    Number.isFinite(matchElapsed)?matchElapsed-(Number(period)-1)*Number(length):NaN;
  if(!Number.isFinite(elapsedInQuarter)||elapsedInQuarter<0||elapsedInQuarter>Number(length))return null;
  const remaining=Math.max(0,Math.round(Number(length)-elapsedInQuarter));
  return String(Math.floor(remaining/60)).padStart(2,"0")+":"+String(remaining%60).padStart(2,"0");
}
function isTwentyMinuteHalves(ev){
  const info=inferPeriodLengthForForecast(ev);
  return Number(ev?.period_count||ev?.external_live?.period_count||info?.periods)===2&&info?.seconds===1200;
}
function livePeriodLabel(ev,period=findLivePeriod(ev)){
  return isTwentyMinuteHalves(ev)?"Тайм "+(period||"?"):"Q"+(period||"?");
}
// Historical entry point retained for archive replay. The returned target
// distinguishes an actual 20-minute half from a 10/12-minute quarter.
function automaticQuarterForecast(ev,matchForecast=null) {
  const feedChecked=Date.parse(ev?.feed_checked_at_utc||"");
  if(Number.isFinite(feedChecked)&&feedChecked-Date.now()>5000)
    return {ready:false,reason:"Время снимка находится в будущем: проверьте часы и синхронизацию"};
  if(Number.isFinite(feedChecked)&&Date.now()-feedChecked>120000)
    return {ready:false,reason:"Снимок LIVE устарел: ответ API получен более 2 минут назад"};
  if(ev?.clock_integrity?.valid===false)
    return {ready:false,reason:"Источник пометил таймер как противоречивый"};
  const period=findLivePeriod(ev),timelineScore=findLiveScore(ev);
  const scoreCheck=validateScoreTimeline(ev,timelineScore,period);
  if(!scoreCheck.valid)return {ready:false,reason:"Конфликт счёта: "+scoreCheck.reason};
  const info=inferPeriodLengthForForecast(ev);
  const length=findPeriodLengthSeconds(ev)||info?.seconds;
  const directClock=findLiveClock(ev);
  const clock=directClock||(period&&length?findQuarterClockFromElapsed(ev,period,length):null);
  const recoveredClock=!directClock&&!!clock;
  const periods=Number(ev.external_live?.period_count||info?.periods||4);
  const overtime=ev?.timer_scope==="overtime"||ev?.live_fields?.timer_scope==="overtime";
  if(period&&period>periods)return {ready:false,reason:overtime
    ?"ОТ: таймер подтверждён, отдельный прогноз тотала ОТ пока не строится"
    :"Овертайм: длительность дополнительного периода не подтверждена"};
  const matchScore=findLiveScore(ev);
  const isHalf=periods===2&&length===1200,target=isHalf?"half":"quarter";
  if(periods===2&&!isHalf)return {ready:false,reason:"Не подтверждён формат двух таймов по 20 минут"};
  if(![2,4].includes(periods))return {ready:false,reason:"Не подтверждено число периодов"};
  const m=String(clock||"").match(/^(\d{1,2}):([0-5]\d)$/);
  const remaining=m?Number(m[1])*60+Number(m[2]):null;
  const elapsed=m&&length?length-remaining:null;
  const currentQuarter=period?currentQuarterScore(ev,period,matchScore):null;
  const current=currentQuarter?currentQuarter.pair[0]+currentQuarter.pair[1]:null;
  const previousQuarterEntries=Array.from({length:Math.max(0,Number(period||1)-1)},(_,i)=>({period:i+1,total:readPeriodScore(ev,i)})).filter(x=>Number.isFinite(x.total));
  const previousQuarterTotals=previousQuarterEntries.map(x=>x.total);
  const quarterLines=isHalf?(ev.verified_total_markets||[]).filter(row=>
    row.target==="half"&&row.period===period&&String(row.eventId)===String(ev.id)).map(row=>({
      line:row.line,source:"PARI",prices:[{factorId:row.overFactorId,odds:row.overOdds,side:"over"},
        {factorId:row.underFactorId,odds:row.underOdds,side:"under"}]})):[];
  // Quarter markets are not always located in related_factor_groups: PARI
  // responses can nest them under factors, related_factors or related_events.
  // Walk all known market containers while retaining the parent market label
  // and explicit period metadata; never mistake the full-game total for Qn.
  const quarterPatterns=[
    new RegExp("\\bq\\s*"+period+"\\b","i"),
    new RegExp("\\bquarter\\s*"+period+"\\b","i"),
    new RegExp("\\bperiod\\s*"+period+"\\b","i"),
    new RegExp("\\b"+period+"\\s*[-–.]?\\s*(?:я|й|ая|ый)?\\s*четверт\\w*","i"),
    new RegExp("четверт\\w*\\s*"+period+"\\b","i")
  ];
  const halfPatterns=[
    new RegExp("\\bhalf\\s*"+period+"\\b","i"),
    new RegExp("\\b"+period+"\\s*(?:st|nd)?\\s*half\\b","i"),
    new RegExp("\\b"+period+"\\s*[-–.]?\\s*(?:й|я|ый|ая)?\\s*тайм\\w*","i"),
    new RegExp("тайм\\w*\\s*"+period+"\\b","i")
  ];
  const targetPatterns=isHalf?halfPatterns:quarterPatterns;
  const maxPeriod=isHalf?2:4;
  const seenMarketObjects=new Set();
  const walkQuarterMarkets=(node,contextLabel="",contextPeriod=null,depth=0)=>{
    if(!node||typeof node!=="object"||depth>8||seenMarketObjects.has(node))return;
    seenMarketObjects.add(node);
    if(Array.isArray(node)){for(const child of node)walkQuarterMarkets(child,contextLabel,contextPeriod,depth+1);return;}
    const ownLabel=String(node.name||node.kindName||node.marketName||node.market_name||node.typeName||node.description||"");
    const label=ownLabel||contextLabel;
    const rawPeriod=node.period??node.periodNumber??node.period_number??node.quarter??node.quarterNumber??node.quarter_number;
    const rawKind=String(node.kind??node.kindId??node.kind_id??"");
    const kindPeriod=isHalf
      ? (/^10030[12]$/.test(rawKind)?Number(rawKind.slice(-1)):null)
      : (/^10040[1-4]$/.test(rawKind)?Number(rawKind.slice(-1)):null);
    const explicit=rawPeriod==null?(contextPeriod??kindPeriod):Number(rawPeriod);
    const isTargetPeriod=Number.isInteger(period)&&period>=1&&period<=maxPeriod&&
      (explicit===period||(!Number.isInteger(explicit)&&targetPatterns.some(rx=>rx.test(label))));
    if((ev.quarter_total_factor_sides?.[String(node.f)]||["930","931"].includes(String(node.f)))&&isTargetPeriod){
      const line=node.pt!=null?Number(node.pt):NaN;
      if(Number.isFinite(line)&&line>=20&&line<100&&Math.abs(line*2-Math.round(line*2))<=1e-8){
        let market=quarterLines.find(x=>x.line===line);
        if(!market){market={line,odds:null,factorId:null,prices:[],source:"PARI"};quarterLines.push(market);}
        if(node.v!=null){
          market.prices.push({factorId:String(node.f),odds:String(node.v),
            label:node.name||node.kindName||node.marketName||null});
          if(market.odds==null){market.odds=String(node.v);market.factorId=String(node.f);}
        }
      }
      return;
    }
    for(const [key,child] of Object.entries(node)){
      if(child&&typeof child==="object")
        walkQuarterMarkets(child,label,explicit,depth+1);
    }
  };
  const marketRoots=isHalf
    ? [ev.related_factor_groups,ev.related_factors,ev.related_events]
    : [ev.related_factor_groups,ev.related_factors,ev.factors,ev.related_events,ev.match_total_candidates];
  for(const root of marketRoots)walkQuarterMarkets(root);
  // The server's exact-identity PARI catalogue is authoritative when the raw
  // child group omits human-readable period labels or the frontend walker
  // cannot infer its kind. Never synthesize a market line.
  for(const market of (Array.isArray(ev.verified_total_markets)?ev.verified_total_markets:[])){
    if(String(market?.target||"")!==target||Number(market?.period)!==Number(period))continue;
    const line=Number(market?.line);
    if(!Number.isFinite(line)||line<20||line>=100||Math.abs(line*2-Math.round(line*2))>1e-8)continue;
    if(!quarterLines.some(row=>row.line===line))
      quarterLines.push({line,odds:null,factorId:null,prices:[],source:"PARI verified total market"});
  }
  let projection=null,source="",elapsedMinutes=null,observed=current,posterior=null,poisson=null;
  if(!Number.isFinite(current))
    return {ready:false,target,reason:isHalf?"нет подтверждённого счёта текущего тайма":"нет подтверждённого счёта текущей четверти"};
  if(!Number.isFinite(elapsed)||!Number.isFinite(length)||elapsed<0||elapsed>length)
    return {ready:false,target,reason:isHalf?"нет подтверждённого таймера тайма":"нет подтверждённого таймера четверти"};
  const aggregatePriorPoints=period&&period>1&&Array.isArray(matchScore)?Math.max(0,Number(matchScore[0])+Number(matchScore[1])-current):null;
  const aggregatePriorExposureSeconds=period&&period>1?(Number(period)-1)*length:null;
  const canUseAggregatePrior=previousQuarterTotals.length===0&&Number.isFinite(aggregatePriorPoints)&&aggregatePriorExposureSeconds>0;
  posterior=window.PARIForecastCore?.quarterPosterior({
    current,elapsedSeconds:elapsed,periodLengthSeconds:length,completedQuarterTotals:previousQuarterTotals,
    ...(canUseAggregatePrior?{priorPoints:aggregatePriorPoints,priorExposureSeconds:aggregatePriorExposureSeconds,priorQuarterCount:Number(period)-1}:{})
  });
  if(posterior?.ready){posterior.periodTarget=target;posterior.completedQuarterNumbers=previousQuarterEntries.map(x=>x.period);posterior.completedQuarterTotals=previousQuarterTotals;posterior.priorIsAggregate=!!canUseAggregatePrior;}
  const historyContext=window.PARIForecastCore.historicalPeriodContext(ev,period);
  let historyModel={ready:false,reason:historyContext.reason};
  if(historyContext.ready){
    const historyPosterior=window.PARIForecastCore.quarterPosterior({current,elapsedSeconds:elapsed,periodLengthSeconds:length,
      completedQuarterTotals:previousQuarterTotals,historyPrior:historyContext,
      ...(canUseAggregatePrior?{priorPoints:aggregatePriorPoints,priorExposureSeconds:aggregatePriorExposureSeconds,priorQuarterCount:Number(period)-1}:{})});
    const distribution=window.PARIForecastCore.simulateQuarter(historyPosterior,quarterLines);
    if(distribution)historyModel={...distribution,posterior:historyPosterior,ready:true,projection:historyPosterior.projection,context:historyContext,
      status:'shadow',calibrated:false,policy:'pari-history-gamma-context-v1'};
  }
  // A verified historical prior can support the opening minutes even when
  // score/clock alone cannot. Do not return before evaluating that input.
  if(!posterior?.ready&&historyModel.ready){
    posterior=historyModel.posterior;
    posterior.periodTarget=target;
    posterior.completedQuarterNumbers=previousQuarterEntries.map(x=>x.period);
    posterior.completedQuarterTotals=previousQuarterTotals;
    posterior.priorIsAggregate=!!canUseAggregatePrior;
  }
  if(!posterior?.ready)
    return {ready:false,reason:posterior?.reason||"недостаточно данных для оценки четверти"};
  const scoringMarks=window.PARIForecastCore.scoringMarkContext(calculationStatRows(ev,period),current,period);
  if(scoringMarks.ready){
    posterior.scoringMarks=scoringMarks.marks;
    if(historyModel.ready){
      historyModel.posterior.scoringMarks=scoringMarks.marks;
      const marked=window.PARIForecastCore.simulateQuarter(historyModel.posterior,quarterLines);
      if(marked)Object.assign(historyModel,marked);
    }
  }
  projection=posterior.projection;
  source=posterior.method+" · "+posterior.quality;
  elapsedMinutes=elapsed/60;
  // Whole-game possession and shooting rates are not silently substituted for period-level evidence.
  const possessionModel=matchForecast?.ready&&matchForecast.estimate?.possession_model?.applied?matchForecast.estimate.possession_model:null;
  // The engine estimates the CURRENT period's possession rate from disjoint
  // period boxscores. Reuse that rate on this quarter's remaining horizon,
  // rather than dividing a whole-game total by four.
  const possessionQuarterProjection=possessionModel?.future?.ready&&
    Number.isFinite(possessionModel.future.possPerMinute)&&Number.isFinite(possessionModel.future.pointsPerPossession)
    ?current+possessionModel.future.possPerMinute*((length-elapsed)/60)*possessionModel.future.pointsPerPossession:null;
  const shootingContext=liveShootingContext(ev,{elapsed_seconds:1});
  const quarterStatsAdjustment=1;
  const quarterDynamics=liveTempoDynamics(ev,{current:observed},period,clock,"quarter");
  const quarterTempoFactor=quarterDynamics.applied?quarterDynamics.factor:1;
  poisson=window.PARIForecastCore.simulateQuarter(posterior,quarterLines,
    String(ev.id||"")+"|Q"+(period||"?")+"|"+String(clock||"no-clock"),100000);
  if(!poisson)return {ready:false,reason:"Не удалось вычислить полное распределение четверти"};
  const baselineModel={...poisson,projection};
  const combined=window.PARIForecastCore.combineQuarterDistributions({posterior,lines:quarterLines,
    historyPosterior:historyModel.ready?historyModel.posterior:null,possessionProjection:possessionQuarterProjection,
    learned:ev.learning?.period,snapshotTimeMs:Date.parse(ev.feed_checked_at_utc||''),learnedSnapshotTimeMs:Date.parse(ev.learning_snapshot_at_utc||''),
    regime:scoringRegime(ev)});
  if(combined?.ensemble.active){poisson=combined;projection=combined.projection;source=combined.method;}
  // In Q4, the regulation match and current quarter have exactly the same
  // future horizon. Shift the same mixture by completed-period points.
  const matchEstimate=matchForecast?.estimate;
  if(combined?.ensemble.active&&periods===4&&period===4&&matchForecast?.ready&&
     matchForecast.kind==='live_tempo'&&Number.isFinite(matchEstimate?.current)){
    const offset=matchEstimate.current-current;
    if(offset>=0){
      const matchLines=(matchEstimate.poisson?.probabilities||[]).map(r=>({...r,line:r.line-offset}));
      const matchCombined=window.PARIForecastCore.combineQuarterDistributions({posterior,lines:matchLines,
        historyPosterior:historyModel.ready?historyModel.posterior:null,possessionProjection:possessionQuarterProjection,
        learned:ev.learning?.period,snapshotTimeMs:Date.parse(ev.feed_checked_at_utc||''),learnedSnapshotTimeMs:Date.parse(ev.learning_snapshot_at_utc||''),
        regime:scoringRegime(ev)});
      if(matchCombined){
        if(!matchEstimate.base_model)matchEstimate.base_model={projection:matchEstimate.projection,poisson:matchEstimate.poisson};
        matchEstimate.projection=Math.round((offset+projection)*10)/10;matchEstimate.ensemble=combined.ensemble;
        matchEstimate.sigma=Math.sqrt(matchCombined.variance);
        matchEstimate.poisson={...matchCombined,low80:matchCombined.low80+offset,high80:matchCombined.high80+offset,
          low95:matchCombined.low95+offset,high95:matchCombined.high95+offset,
          probabilities:matchCombined.probabilities.map(r=>({...r,line:r.line+offset}))};
      }
    }
  }
  if(!Number.isFinite(projection)||projection<0){
    return {ready:false,reason:!period?"не определён номер четверти":!length?"не определена длительность четверти":!matchScore?"нет подтверждённого счёта":"нет данных для оценки темпа"};
  }
  const preliminary=(isHalf?elapsed<360:elapsed<180||(!previousQuarterTotals.length&&!canUseAggregatePrior))||String(info?.method||"").includes("предварительно")||recoveredClock;
  const qAvailable=new Set((ev?.period_statistics||[]).filter(r=>Number(r.period)===Number(period)).map(r=>r.metric_key).filter(Boolean)).size,qExpected=Number(ev?.statistics_quality?.expected_count||19);
  const quarterFeedAt=Date.parse(ev?.feed_checked_at_utc||"");
  const quarterPbp=ev?.play_by_play||ev?.external_live?.play_by_play;
  const quarterPbpCount=Array.isArray(quarterPbp)?quarterPbp.length:0;
  const quarterPriorCount=previousQuarterTotals.length;
  const quarterMode=quarterPriorCount>0||canUseAggregatePrior?"score_clock_period_results":historyModel.ready?"score_clock_team_history":"score_clock_only";
  const quarterModeLabel=(quarterMode==="score_clock_period_results"?"счёт, время и результаты периодов":quarterMode==="score_clock_team_history"?"счёт, время и история команд":"только счёт и время")+
    (historyModel.ready&&quarterMode!=="score_clock_team_history"?" · история команд":"");
  const quarterQuality={mode:quarterMode,modeLabel:quarterModeLabel,
    statisticsAvailable:qAvailable,statisticsExpected:qExpected,playByPlayEvents:quarterPbpCount,
    scoreSource:ev?.score_source||ev?.external_live?.score_source||"не указан",
    clockSource:ev?.clock_source||ev?.external_live?.clock_source||"не указан",
    statisticsSource:ev?.statistics_source||"не указан",
    apiResponseAgeSeconds:Number.isFinite(quarterFeedAt)?Math.max(0,Math.round((Date.now()-quarterFeedAt)/1000)):null,
    providerEventTimestampAvailable:!!(ev?.updated_at||ev?.raw?.updated_at||ev?.raw?.updatedAt),
    label:quarterModeLabel+" · дополнительные показатели для просмотра "+qAvailable+"/"+qExpected};
  const riskVariants=[...window.PARIForecastCore.quarterSensitivity(posterior,[]),
    ...window.PARIForecastCore.regimeSensitivity(posterior,[],scoringRegime(ev))];
  const scenarioRange=[Math.min(poisson.low95,...riskVariants.map(v=>v.interval95[0])),Math.max(poisson.high95,...riskVariants.map(v=>v.interval95[1]))];
  return {ready:true,target,period,periodCount:periods,periodLengthSeconds:length,current:observed??null,projection:Math.round(projection*10)/10,data_quality:quarterQuality,scenarioRange,market_lines:quarterLines,
    home:currentQuarter?.pair?.[0]??null,away:currentQuarter?.pair?.[1]??null,
    score_source:source,elapsed:elapsedMinutes,low80:poisson.low80,high80:poisson.high80,
    low95:poisson.low95,high95:poisson.high95,poisson,lines:poisson.probabilities,
    preliminary,context_factors:[source,combined?.ensemble.active?"Процент получен из общей смеси; калибровка и веса не проверены":"Доступна только исходная модель Gamma-Poisson",...(quarterDynamics.applied?["диагностика темпа "+(quarterDynamics.rolling?"по окну 3–5 мин":"по периодам")+" · изменение "+quarterDynamics.rawChange.toFixed(1)+"%"]:["динамика не получена: "+quarterDynamics.reason]),...(Number.isFinite(possessionQuarterProjection)?["числовой прогноз владений включён в смесь распределений"]:[])],
    possession_model:possessionModel, possession_projection:possessionQuarterProjection,
    base_model:baselineModel,ensemble:combined?.ensemble||null,
    scoring_marks:scoringMarks,statistics_adjustment:quarterStatsAdjustment,tempo_dynamics:quarterDynamics,posterior,history_model:historyModel,distribution:poisson.distribution};
}
let userScrollIntentVersion = 0;
for (const eventName of ["wheel","touchstart","touchmove"]) {
  window.addEventListener(eventName,()=>{userScrollIntentVersion++;},{passive:true});
}
window.addEventListener("keydown",event=>{
  if(["ArrowUp","ArrowDown","PageUp","PageDown","Home","End"," "].includes(event.key))userScrollIntentVersion++;
});
let liveRefreshInFlight = false;
const LIVE_REFRESH_INTERVAL_MS = 5000;
let lastLiveRefreshStartedAt = 0;
let lastRenderedLiveStamp=null,liveQueueState=null;
const liveCardMarkup=new Map();
function patchLiveMatchCards(cards){
  const present=new Map(Array.from(liveList.querySelectorAll('button[data-event-id]')).map(el=>[el.dataset.eventId,el]));
  const wanted=new Set(cards.map(x=>x.rank.id));
  for(const [id,node] of present)if(!wanted.has(id)){node.remove();liveCardMarkup.delete(id);}
  for(const child of Array.from(liveList.children))if(!child.matches('button[data-event-id]'))child.remove();
  let cursor=liveList.firstElementChild;
  for(const card of cards){
    const id=card.rank.id;let node=present.get(id);
    if(!node||liveCardMarkup.get(id)!==card.html){
      const template=document.createElement('template');template.innerHTML=card.html;
      const next=template.content.firstElementChild;
      if(node){node.className=next.className;node.innerHTML=next.innerHTML;}else node=next;
      liveCardMarkup.set(id,card.html);
    }
    if(node===cursor)cursor=cursor.nextElementSibling;
    else liveList.insertBefore(node,cursor);
  }
}
let nextLiveRefreshDelay = LIVE_REFRESH_INTERVAL_MS;
let liveRefreshTimer = null;
function quarterForecastMarkup(quarterForecast, ev) {
  if (!quarterForecast?.ready) {
    return '<span class="live-match-meta forecast-pending">Прогноз '+(isTwentyMinuteHalves(ev)?'тайма':'четверти')+': '+escapeHtml(quarterForecast?.reason||"расчёт недоступен")+'</span>';
  }
  const qLines=(quarterForecast.lines?.length
    ? quarterForecast.lines.map(x => x.direction+" "+x.line+" · ТБ "+(x.pOver*100).toFixed(1)+"% / ТМ "+(x.pUnder*100).toFixed(1)+"%").join(" | ")
    : "линия четверти пока не найдена")+" · модельная вероятность не калибрована";
  return '<span class="live-match-meta forecast-live">Прогноз '+escapeHtml(livePeriodLabel(ev,quarterForecast.period))+': '+escapeHtml(quarterForecast.projection)+' очков за '+(isTwentyMinuteHalves(ev)?'тайм':'четверть')+' · '+escapeHtml(qLines)+(quarterForecast.preliminary?' · предварительно':'')+'</span>';
}
function liveMatchRenderFallback(ev) {
  const safe = value => escapeHtml(String(value ?? ""));
  const safePart = (fn, fallback) => { try { return fn() || fallback; } catch (error) {
    console.error("LIVE_MATCH_FIELD_RENDER_ERROR", ev?.id, error); return fallback;
  }};
  const title = [ev?.team1 || "Команда 1", ev?.team2 || "Команда 2"].map(safe).join(" — ");
  const scoreText = safePart(() => eventScore(ev), "Счёт пока не подтверждён");
  const periodText = safePart(() => eventPeriod(ev), "Период не определён");
  const clockText = safePart(() => eventClock(ev), (ev?.source_timer_seconds??ev?.timer_seconds??ev?.match_elapsed_seconds) != null
    ? "Время получено, длительность периода не подтверждена" : "Таймер пока не получен");
  const stats = Array.isArray(ev?.external_statistics) ? ev.external_statistics : [];
  const periodStats = Array.isArray(ev?.period_statistics) ? ev.period_statistics : [];
  const statLines = stats.slice(0,6).map(row =>
    (row?.name||row?.metric_key||"Показатель")+" "+(row?.home??"—")+":"+(row?.away??"—"));
  const periodStatLines = periodStats.slice(0,4).map(row =>
    "Q"+(row?.period??"?")+" "+(row?.name||row?.metric_key||"Показатель")+" "+
    (row?.home??"—")+":"+(row?.away??"—"));
  const coverage = ev?.statistics_quality
    ? " · покрытие "+ev.statistics_quality.available_count+"/"+ev.statistics_quality.expected_count : "";
  const statsText = stats.length || periodStats.length
    ? "Статистика: "+[...statLines,...periodStatLines].join(" · ")+
      ((stats.length+periodStats.length)>10?" · ещё "+((stats.length+periodStats.length)-10):"")+coverage
    : "Статистика: подтверждённых значений пока нет";
  const markets = (ev?.match_total_candidates || []).map(f =>
    f?.pt ? "Тотал "+f.pt+" · "+(f.v ?? "коэффициент не указан") : null).filter(Boolean);
  const details = [scoreText,periodText,clockText,statsText,...markets].filter(Boolean).map(safe).join(" · ");
  return '<button type="button" class="live-match" data-event-id="' + safe(ev?.id) + '"><span class="live-match-title">' + title + '</span><span class="live-match-meta">' + details + '</span><span class="live-match-meta forecast-pending">Прогноз недоступен: ошибка одного из расчётных блоков. Подробности — в диагностике.</span></button>';
}
async function refreshLiveMatches() {
  if (liveRefreshInFlight) return;
  clearTimeout(liveRefreshTimer);
  liveRefreshTimer = null;
  nextLiveRefreshDelay = LIVE_REFRESH_INTERVAL_MS;
  const refreshStartedAt = Date.now();
  lastLiveRefreshStartedAt = refreshStartedAt;
  liveRefreshInFlight = true;
  const refreshScrollY = window.scrollY;
  const scrollIntentAtStart = userScrollIntentVersion;
  const button = $("refreshLiveMatches");
  if (button) button.disabled = true;
  if (liveMessage && !liveList.children.length) liveMessage.textContent = "Запрашиваем events/list у серверов PARI…";
  let pariFeedFailure = null;
  try {
    const controller = new AbortController();
    const requestTimeout = setTimeout(() => controller.abort(), 12000);
    let response;
    try {
      response = await fetch("/api/pari/live", {cache:"no-store", signal:controller.signal});
      response.parsedBody = await response.json();
    } catch (error) {
      if (controller.signal.aborted) throw new Error("PARI API не ответил за 50 секунд");
      throw error;
    } finally {
      clearTimeout(requestTimeout);
    }
    const data = response.parsedBody;
    if (!response.ok || !data.ok) {
      pariFeedFailure = data;
      throw new Error(data.error || "Источник PARI недоступен");
    }
    if (data.loading) {
      nextLiveRefreshDelay = 5000;
      if (liveBadge) { liveBadge.textContent = "Загружаем матчи PARI…"; liveBadge.className = "pill warn"; }
      if (liveMessage) liveMessage.textContent = "Сервер получает свежий список матчей PARI и проверяет дополнительный LIVE-счёт.";
      if ($("liveSourceStatus")) { $("liveSourceStatus").textContent = "Загрузка…"; $("liveSourceStatus").className = "amber"; }
      $("feedStatus").textContent = "PARI LIVE: получаем список матчей…";
      return;
    }
    const count = (data.events || []).length;
    const stampAge=(Date.now()-Date.parse(data.checked_at_utc||''))/1000;
    if(data.checked_at_utc&&data.checked_at_utc===lastRenderedLiveStamp&&stampAge<20)return;
    const recentSnapshotsByEvent=data.recent_snapshots_by_event||{};
    window.pariLiveEvents = (data.events || []).map(ev=>({...ev,
      feed_checked_at_utc:data.checked_at_utc||null,
      snapshot_id:[String(ev.id||""),String(data.checked_at_utc||""),String(ev.score||""),String(ev.period||""),String(ev.clock||"")].join("|"),
      recent_snapshots:recentSnapshotsByEvent[String(ev.id)]||[]}));
    if(selectedLiveEventId){
      const refreshedSelection=window.pariLiveEvents.find(x=>String(x.id)===selectedLiveEventId);
      if(refreshedSelection)showSelectedMatch(refreshedSelection,{silent:true});
    }
    const sourceStatus = $("liveSourceStatus");
    const sourceDetail = $("liveSourceDetail");
    if (sourceStatus) { sourceStatus.textContent = "Подключён"; sourceStatus.className = "success"; }
    if (sourceDetail) sourceDetail.textContent = "PARI API отвечает · проверка новых данных каждые 5 секунд";
    if (liveBadge) {
      liveBadge.textContent = count ? "LIVE-источник отвечает" : "API отвечает, матчей не найдено";
      liveBadge.className = "pill " + (count ? "success" : "warn");
    }
    const liveScoreSource = data.live_score_source || {};
    const enrichmentStatus = liveScoreSource.status || "not_started";
    const enrichmentText = enrichmentStatus === "cached" && Number(liveScoreSource.statistics_matches || 0) > 0
      ? "внешняя статистика обновлена из кэша (" + liveScoreSource.statistics_matches + " матчей)"
      : enrichmentStatus === "cached" && liveScoreSource.background_status?.status === "no_live_events"
        ? "внешний источник ответил, но точные LIVE-совпадения не найдены"
      : enrichmentStatus === "cached" ? "кэш источников обновлён; новых внешних показателей нет"
      : enrichmentStatus === "background_queued" || enrichmentStatus === "background_running" ? "обогащение статистики выполняется отдельно, список не ожидает его завершения"
      : enrichmentStatus === "no_confident_match" ? "точное соответствие матча не найдено"
      : enrichmentStatus === "no_live_events" ? "внешний LIVE-список не содержит подходящих матчей"
      : enrichmentStatus === "timeout" ? "источник превысил свой тайм-аут"
      : enrichmentStatus === "error" ? "ошибка внешнего источника"
      : "статус дополнительного источника: " + enrichmentStatus;
    if (liveMessage) liveMessage.textContent = count
      ? "PARI: " + data.total_events + " событий, LIVE-матчей: " + count + ". " + enrichmentText + ". PARI остаётся основным источником счёта и линий."
      : "API PARI отвечает (" + data.total_events + " событий), но сейчас не найдено LIVE-событий мужского баскетбола после фильтрации лиг.";
    if (liveUpdated) liveUpdated.textContent = "Обновлено: " + new Date(data.checked_at_utc).toLocaleTimeString("ru-RU") + " · источник: " + (data.successful_source || data.source_url || "PARI");
    if (liveList) {
      const priorityCards=[],researchCards=[],allEvaluations=[],modelBlockers={};
      const renderedMatchCards = count ? window.pariLiveEvents.map(ev => {
        try {
          const teams = escapeHtml(ev.team1 || "Команда 1") + " — " + escapeHtml(ev.team2 || "Команда 2");
          const score = eventScore(ev);
          const totalMarkets = (ev.match_total_candidates || []).map(f => f.pt ? ("Тотал " + f.pt + " · фактор " + f.f + " (ТБ/ТМ неизвестно) · " + f.v) : ("Коэф. " + f.v));
          const statCount = (ev.external_statistics || []).length;
          const quality = ev.statistics_quality || {};
          const coverage = quality.expected_count ? (" · покрытие " + quality.available_count + "/" + quality.expected_count) : "";
          const statusLabels = {field_absent_from_returned_sources:"поле отсутствует в полученных данных",format_unrecognized:"формат ответа не определён",unknown_metric_code:"неизвестен код показателя",no_exact_match:"не найдено точное соответствие матча",source_unavailable:"источник недоступен",source_no_live_events:"у внешнего источника нет LIVE-событий",timeout:"превышен тайм-аут источника",stale:"данные устарели",parse_error:"ошибка разбора",conflict:"данные противоречивы"};
          const missingStatuses = Object.values(quality.missing_status || {});
          const missingReason = missingStatuses.length ? (statusLabels[missingStatuses[0]] || missingStatuses[0]) : "показатели пока не получены";
          const conflictText = quality.conflicts?.length ? " · противоречивые значения: " + quality.conflicts.length : "";
          const statsLabel = statCount ? ("Статистика: " + statCount + " показателей" + coverage + conflictText + " · " + (ev.statistics_source || "источник не указан")) : "Статистика: " + missingReason;
          const timerRaw=ev?.source_timer_seconds;
          const timerNorm=ev?.timer_semantics_verified===true
            ?("нормализовано: матч "+(ev.match_elapsed_seconds??"—")+" с · период "+(ev.period_elapsed_seconds??"—")+" с прошло / "+(ev.period_remaining_seconds??"—")+" с осталось")
            :(timerRaw!=null?("таймер не используется: "+(ev.timer_block_reason||"семантика не подтверждена")):"таймер не получен");
          const timerDebug=timerRaw!=null
            ?("PARI timerSeconds: "+timerRaw+" с · timerDirection: "+(ev.timer_direction??"—")+" · "+timerNorm)
            :timerNorm;
          const snapshotAt=Date.parse(ev.feed_checked_at_utc||"");
          const snapshotAge=Number.isFinite(snapshotAt)?Math.max(0,Math.floor((Date.now()-snapshotAt)/1000)):null;
          const snapshotAgeLabel=snapshotAge==null?"свежесть снимка неизвестна":
            ("снимок PARI: "+(snapshotAge<60?snapshotAge+" с":Math.floor(snapshotAge/60)+" мин "+(snapshotAge%60)+" с")+" назад");
          const details = [ev.gender==="women"?"Женский матч":null, ev.league || ev.sport_name, score, eventPeriod(ev), eventClock(ev), snapshotAgeLabel, statsLabel].filter(Boolean).map(escapeHtml).join(" · ");
          const forecast = automaticForecast(ev);
          const quarterForecast = automaticQuarterForecast(ev,forecast);
          let forecastHtml = "";
          if (forecast.ready) {
            const estimate = forecast.estimate;
            let lineText;
            if(forecast.kind==="market_reference") {
              lineText="рыночный ориентир PARI "+estimate.projection+" · игровое направление пока не подтверждено";
            } else {
              lineText = forecast.lines.length
                ? forecast.lines.map(x => {
                    const mc=(estimate.poisson?.probabilities||[]).find(p=>Number(p.line)===Number(x.line));
                    const direction=mc?mc.direction:(estimate.low>x.line?"ТБ":(estimate.high<x.line?"ТМ":"без преимущества"));
                    return direction+" "+x.line+(mc?" · ТБ "+(mc.pOver*100).toFixed(1)+"% / ТМ "+(mc.pUnder*100).toFixed(1)+"%":"")+" · диапазон "+estimate.low+"–"+estimate.high;
                  }).join(" | ")
                : "ориентир "+estimate.projection+" · диапазон "+estimate.low+"–"+estimate.high;
              if(forecast.kind==="period_range")lineText+=" · без точного таймера, предварительно";
              if(forecast.kind==="live_tempo"&&ev?.timer_semantics_verified===true&&
                 Number.isFinite(Number(ev?.match_elapsed_seconds))&&
                 Math.abs(Number(estimate.elapsed_seconds)-Number(ev.match_elapsed_seconds))<=2)
                lineText+=" · таймер PARI использован: "+Math.round(Number(ev.match_elapsed_seconds))+" с от начала матча";
              else if(ev?.source_timer_seconds!=null)
                lineText+=" · таймер PARI не использован: "+String(ev?.timer_block_reason||"семантика не подтверждена");
              if(estimate.preliminary)lineText+=" · ранняя оценка, низкая уверенность";
              lineText+=" · модельная вероятность не калибрована · Модель без ОТ; тотал матча PARI с ОТ (правило 8.1)";
            }
            forecastHtml = '<span class="live-match-meta forecast-live">Прогноз матча: ' + escapeHtml(lineText) + '</span>';
          } else {
            forecastHtml = '<span class="live-match-meta forecast-pending">Прогноз матча ожидает данные: ' + escapeHtml(forecast.reason) + '</span>';
          }
          // The list is for navigation; full probabilities, models and inputs remain in the selected analysis.
          if(forecast.ready&&forecast.kind!=="market_reference"){
            const e=forecast.estimate,probabilities=e.poisson?.probabilities||[];
            const near=probabilities.slice().sort((a,b)=>Math.abs(a.line-e.projection)-Math.abs(b.line-e.projection))[0];
            forecastHtml='<span class="live-match-meta forecast-live">Матч без ОТ: '+Number(e.projection).toFixed(1)+
              ' · условный диапазон модели '+(e.poisson?.low80??e.low)+'–'+(e.poisson?.high80??e.high)+
              (near?' · линия '+near.line:' · нет линии')+
              (e.regime?.candidate?' · изменение результативности · сценарии '+e.scenarioRange.join('–'):'')+' · оценка не калибрована</span>';
          }
          forecastHtml += quarterForecast.ready
            ?'<span class="live-match-meta forecast-live">'+escapeHtml(livePeriodLabel(ev,quarterForecast.period))+': '+Number(quarterForecast.projection).toFixed(1)+
              ' · коридор сценариев '+quarterForecast.scenarioRange[0]+'–'+quarterForecast.scenarioRange[1]+' · покрытие не проверено</span>'
            :quarterForecastMarkup(quarterForecast,ev);
          const quarterHighlight=periodHighlightInfo(ev);
      if(window.PARILearning)forecastHtml+=window.PARILearning.summary(ev);
          const evaluations=signalEvaluations(ev,forecast,quarterForecast);
          const fmt=inferPeriodLengthForForecast(ev),clockMatch=/^(\d{1,2}):([0-5]\d)$/.exec(String(findLiveClock(ev)||''));
          const left=clockMatch?Number(clockMatch[1])*60+Number(clockMatch[2]):null;
          const nowMs=Date.now(),checkedAt=Date.parse(ev.feed_checked_at_utc||'');
          const learningEstimates=(ev.verified_total_markets||[]).flatMap(m=>{
            const p=ev.learning?.[m.target==='match'?'match':'period'];
            const q=p?.status==='shadow'&&window.PARILearning?window.PARILearning.empirical(p,m.line):null;
            return q?[{...q,target:m.target,line:m.line,source:'learning',calculationAvailable:true,reasonCodes:[]}]:[];
          });
          const sortRank=window.PARIForecastCore.rankLiveMatch({eventId:ev.id,nowMs,
            ageSeconds:Number.isFinite(checkedAt)?(nowMs-checkedAt)/1000:null,timerVerified:ev.timer_semantics_verified===true,
            scoreValid:validateScoreTimeline(ev,findLiveScore(ev),findLivePeriod(ev)).valid&&ev.clock_integrity?.valid!==false,
            paused:ev.timer_paused===true,period:findLivePeriod(ev),periodCount:fmt?.periods,periodLengthSeconds:fmt?.seconds,
            currentMatch:findLiveScore(ev)?.reduce((a,b)=>a+b,0),currentPeriod:quarterForecast.current??ev.learning?.period?.state?.current??null,
            remainingSeconds:left,
            matchForecastReady:forecast.ready===true&&forecast.kind!=="market_reference",
            periodForecastReady:quarterForecast.ready===true&&quarterForecast.kind!=="market_reference",
            markets:ev.verified_total_markets||[]});
          allEvaluations.push(...evaluations);
          for(const [target,f] of [["Матч",forecast],[isTwentyMinuteHalves(ev)?"Тайм":"Четверть",quarterForecast]]){
            if(!f.ready||f.kind==="market_reference"){
              const reason=target+": "+(f.reason||"нет игрового расчёта");
              modelBlockers[reason]=(modelBlockers[reason]||0)+1;
            }
          }
          const research=window.PARIForecastCore.selectResearchCandidates(evaluations);
          for(const s of research)researchCards.push({ev,signal:s,teams});
          const first=evaluations[0];
          const calculated=window.PARIForecastCore.selectCalculatedDirections(evaluations);
          const preview=calculated[0];
          forecastHtml+='<span class="live-match-meta forecast-pending">'+(preview?
            'Расчётное направление: '+escapeHtml((preview.target==='match'?'Матч без ОТ':livePeriodLabel(ev,preview.period))+' · '+preview.direction+' '+preview.line)+' · '+
            (preview.statisticsUsed?'есть проверка по статистике':preview.ensemble?.components?.length>1?'объединены числовые модели; полная статистика владений не получена':'только счёт и время; недостаточно для сигнала'):
            ((calculationDataStatus(forecast,'match').requiredStatisticsReady||calculationDataStatus(quarterForecast,'period').requiredStatisticsReady)?'Расчёт готов; доступность линии указана в общей оценке выше':'Расчёт ожидает входные данные'))+
            ' · уверенный допуск: '+escapeHtml(first?.reasons?.[0]||'нет пригодной линии')+' · открыть разбор →</span>'+
            (preview?'<span class="live-match-meta">'+escapeHtml(confirmationSummary(preview))+'</span>':'');
          // Re-evaluate locally too: an older server response must not bypass current quality gates.
          const signals=evaluations.filter(x=>x.priority===true);
          const signalTag=signals.map(s=>'<span class="priority-signal">★ '+escapeHtml(priorityLabel(s))+'</span>').join("");
          for(const s of signals)priorityCards.push({ev,signal:s,teams});
          const researchTag=research.length?'<span class="research-signal">◉ Направление прошло сценарии риска · точность не проверена</span>':"";
          const highlightTag=signalTag+researchTag+(quarterHighlight?'<span class="quarter-window-note">Окно '+(quarterHighlight.half?'8–16 минут · тайм ':'4:30–7:20 Q')+quarterHighlight.period+' · прошло '+quarterHighlight.minute+':'+String(quarterHighlight.second).padStart(2,"0")+'</span>':"");
          const aiTag=window.PARILearning?.cardSummary?window.PARILearning.cardSummary(ev):'';
          const combinedTag=window.PARILearning?.combinedCardSummary?window.PARILearning.combinedCardSummary(evaluations,ev,{quarter:quarterForecast,match:forecast}):'';
          return {rank:sortRank,html:'<button type="button" class="live-match'+(signals.length?' live-match-priority':research.length?' live-match-research':'')+'" data-event-id="' + escapeHtml(ev.id) + '">' +
            combinedTag+aiTag+highlightTag + '<span class="live-match-title">' + teams + '</span><span class="live-match-meta">' + (details || "Событие получено из LIVE API PARI") + '</span>' + forecastHtml + '</button>'};
  
        } catch (renderError) {
          // A failed forecast/AI submodel must not hide source facts from the card.
          // Keep the full exception in the browser diagnostic console.
          console.error("LIVE_MATCH_RENDER_ERROR", ev?.id, renderError);
          return {rank:{id:String(ev.id),tier:2,probability:null},html:liveMatchRenderFallback(ev)};
        }
      }) : [];
      liveQueueState=window.PARIForecastCore.stableLiveQueue(renderedMatchCards.map(x=>x.rank),liveQueueState,Date.now());
      const cardsById=new Map(renderedMatchCards.map(x=>[x.rank.id,x]));
      if(renderedMatchCards.length)patchLiveMatchCards(liveQueueState.ids.map(id=>cardsById.get(id)));
      else{liveCardMarkup.clear();liveList.innerHTML='<p class="muted">В текущем ответе нет подтверждённых баскетбольных LIVE-матчей.</p>';}
      const priorityPanel=$("priorityForecasts");
      if(priorityPanel){
        priorityCards.sort((a,b)=>b.signal.probability-a.signal.probability||String(a.ev.id).localeCompare(String(b.ev.id)));
        researchCards.sort((a,b)=>b.signal.rankingProbability-a.signal.rankingProbability||String(a.ev.id).localeCompare(String(b.ev.id)));
        const displayedResearch=researchCards.filter((x,i,rows)=>rows.findIndex(y=>String(y.ev.id)===String(x.ev.id))===i).slice(0,3);
        const visibleCards=[...priorityCards,...displayedResearch];
        prioritySignalsExpiresAt=visibleCards.length?Math.min(...visibleCards.map(x=>Date.parse(x.ev.feed_checked_at_utc)+90000)):0;
        const summary=window.PARIForecastCore.summarizeSignals(allEvaluations);
        priorityPanel.innerHTML='<h3>Сигналы и кандидаты для наблюдения</h3><p class="muted">Уверенных: '+priorityCards.length+
          ' · исследовательских ориентиров: '+researchCards.length+'. Матч: Q4 после 2:00; четверть: 4:30–7:20 сыгранного времени. Порог 65% сохранён.</p>'+
          '<p class="muted">Уверенные сигналы отключены: вероятности и преимущество ещё не проверены на независимых исходах. Ниже — сценарная проверка риска, а не подтверждённый шанс выигрыша. Изменения линии — обновления, а не новые рекомендации.</p>'+
          priorityCards.slice(0,3).map(x=>'<button type="button" class="priority-card" data-event-id="'+escapeHtml(x.ev.id)+'"><b>'+x.teams+'</b><span>'+escapeHtml(priorityLabel(x.signal))+'</span><small>Открыть разбор →</small></button>').join("")+
          displayedResearch.map(x=>{
            const r=x.signal.robustness;
            return '<button type="button" class="priority-card research-card" data-event-id="'+escapeHtml(x.ev.id)+'"><b>'+x.teams+'</b><span>'+
              escapeHtml((x.signal.target==="match"?'Матч без ОТ':'Q'+x.signal.period)+' · '+x.signal.direction+' '+x.signal.line)+
              '</span><small>Направление сохранилось во всех '+Number(r.variantCount||0)+
              ' сценариях темпа и реализации. Вероятность выигрыша не проверена.</small><small>'+
              escapeHtml(x.signal.marketReady?'Рынок совместим; преимущество не проверено.':x.signal.reasonCodes.includes('overtime')?'Цены получены. Рынок с ОТ; модель без ОТ — выгодность не рассчитана.':'Нет полного подтверждения рынка — выгодность не рассчитана.')+
              ' Открыть разбор →</small></button>';
          }).join("")+
          (!visibleCards.length?'<p>Подходящих кандидатов сейчас нет. Направление должно сохраняться при изменении оценки темпа; отбирается центральная линия, а не самая удобная альтернатива.</p>':'')+
          '<p class="muted">Основной расчёт готов для '+summary.calculationReadyLines+' из '+summary.evaluatedLines+' линий; совместимый рынок подтверждён для '+summary.comparableCalculationLines+'. Полнота расширенной статистики проверяется отдельно.</p>'+
          '<details class="technical-details"><summary>Что блокирует сигналы · оценено линий: '+summary.evaluatedLines+'</summary><p>Счётчики относятся к линиям текущего снимка, не к уникальным матчам за день.</p>'+
          (summary.missingStatistics?.length?'<h4>Дополнительные данные для владений и уверенного допуска</h4><p>Эти пропуски не запрещают уже готовый расчёт по счёту и времени.</p>'+summary.missingStatistics.map(x=>'<p>'+escapeHtml(({field_goals_attempted:'Попытки бросков с игры',free_throws_attempted:'Попытки штрафных',offensive_rebounds:'Подборы в нападении',turnovers:'Потери',team_fouls:'Подтверждённые командные фолы'}[x.metric]||x.metric))+': '+x.lines+' линий</p>').join(''):'')+
          '<p>Калибровка и независимая проверка преимущества относятся к проверке модели на исходах. Дополнительная статистика сама по себе эти ограничения не снимает.</p>'+
          Object.entries({inputs:'Получение данных',model:'Готовность модели',selection:'Условия отбора и состояние рынка'}).map(([key,title])=>
            '<h4>'+title+'</h4>'+(summary.blockerGroups[key].length?summary.blockerGroups[key].map(x=>'<p>'+escapeHtml(x.label)+': '+x.lines+'</p>').join(""):'<p>Отказов по оценённым линиям нет.</p>')).join("")+

          Object.entries(modelBlockers).map(([reason,n])=>'<p>'+escapeHtml(reason)+': '+n+'</p>').join("")+'</details>';
        priorityPanel.querySelectorAll("[data-event-id]").forEach(el=>el.addEventListener("click",()=>{
          const ev=window.pariLiveEvents.find(x=>String(x.id)===el.dataset.eventId);
          if(ev)showSelectedMatch(ev);
        }));
      }
      liveList.querySelectorAll(".live-match").forEach(el => {el.onclick=() => {
        const ev = (window.pariLiveEvents || []).find(x => String(x.id) === el.dataset.eventId);
        if (ev) showSelectedMatch(ev);
      };});
    }
    $("feedStatus").textContent = count ? "PARI LIVE: найдено " + count + " матчей" : "PARI API отвечает; матчи не распознаны";
    if(data.snapshot_stale){
      if(liveBadge){liveBadge.textContent='Снимок устарел · обновляем';liveBadge.className='pill warn';}
      if(liveMessage)liveMessage.textContent='Последний снимок устарел. Источник обновляется в фоне; время получения данных не подменяется.';
    }
    lastRenderedLiveStamp=data.checked_at_utc||null;
    if (userScrollIntentVersion === scrollIntentAtStart) {
      requestAnimationFrame(() => requestAnimationFrame(() => {
        if (userScrollIntentVersion !== scrollIntentAtStart) return;
        const root=document.documentElement,previousBehavior=root.style.scrollBehavior;
        root.style.scrollBehavior="auto";
        window.scrollTo({top:refreshScrollY,behavior:"instant"});
        root.style.scrollBehavior=previousBehavior;
      }));
    }
  } catch (error) {
    const sourceStatus = $("liveSourceStatus");
    const sourceDetail = $("liveSourceDetail");
    if (sourceStatus) { sourceStatus.textContent = "Нет соединения"; sourceStatus.className = "amber"; }
    if (sourceDetail) {
      const attempts = (pariFeedFailure && pariFeedFailure.attempts) || [];
      const details = attempts.map(x => {
        const host = String(x.host || "PARI");
        const status = x.status == null ? "" : " · HTTP " + x.status;
        const type = x.content_type ? " · " + x.content_type : "";
        const reason = x.error || "ошибка";
        const preview = x.body_preview ? " · " + String(x.body_preview).slice(0, 150) : "";
        return host + status + type + " · " + reason + preview;
      });
      sourceDetail.textContent = details.length ? details.join(" | ") : "Не удалось получить ответ PARI API";
    }
    if (liveBadge) { liveBadge.textContent = "Нет подтверждения LIVE"; liveBadge.className = "pill warn"; }
    if($("priorityForecasts"))$("priorityForecasts").textContent="Отбор прогнозов приостановлен: нет свежего ответа LIVE. Предыдущие направления не актуальны.";
    if(liveList)liveList.querySelectorAll(".priority-signal").forEach(el=>el.remove());
    if(liveList)liveList.querySelectorAll(".live-match-priority").forEach(el=>el.classList.remove("live-match-priority"));
    if (liveMessage) liveMessage.textContent = "Не удалось получить список матчей: " + (error.message || "ошибка запроса");
    if (liveUpdated) liveUpdated.textContent = "Ошибка первого ответа: " + (error.message || "сбой запроса");
    $("feedStatus").textContent = "PARI LIVE: подключение не подтверждено";
  } finally {
    liveRefreshInFlight = false;
    if (button) button.disabled = false;
    // Keep a ten-second start-to-start cadence when the request fits. Slow
    // requests never overlap; a manual refresh replaces the pending timer.
    const elapsed = Math.max(0, Date.now() - refreshStartedAt);
    liveRefreshTimer = setTimeout(refreshLiveMatches, Math.max(1000, nextLiveRefreshDelay - elapsed));
  }
}
if ($("refreshLiveMatches")) $("refreshLiveMatches").addEventListener("click", refreshLiveMatches);
// Recover if a browser throttles or loses the chained timer while backgrounded.
setInterval(()=>{
  if(document.visibilityState==='visible'&&!liveRefreshInFlight&&
     Date.now()-lastLiveRefreshStartedAt>=LIVE_REFRESH_INTERVAL_MS)refreshLiveMatches();
},1000);
document.addEventListener('visibilitychange',()=>{
  if(document.visibilityState==='visible'&&Date.now()-lastLiveRefreshStartedAt>=LIVE_REFRESH_INTERVAL_MS)refreshLiveMatches();
});
window.addEventListener('online',()=>refreshLiveMatches());
refreshLiveMatches();
renderAnalysisHistory();
if ($("clearHistory")) $("clearHistory").addEventListener("click", clearAnalysisHistory);


async function refreshResearchStatus(){
  try{
    const response=await fetch('/api/research/status',{cache:'no-store'});
    if(!response.ok)throw Error('HTTP '+response.status);
    const data=await response.json();
    if($("confirmedIndependentMatches"))$("confirmedIndependentMatches").textContent=String(data.confirmed_games??0);
    if($("researchJournalStatus"))$("researchJournalStatus").textContent='Журнал: '+data.games+' матчей · '+data.forecasts+
      ' оценок линий · '+data.confirmed+' подтверждённых расчётных исходов. Хранилище: '+(data.persistent?'постоянный диск':'временное; история может потеряться после перезапуска')+'.';
  }catch(error){
    if($("confirmedIndependentMatches"))$("confirmedIndependentMatches").textContent='—';
    if($("researchJournalStatus"))$("researchJournalStatus").textContent='Журнал недоступен; результаты не подтверждены этим запросом.';
  }
}
async function refreshResearchMetrics(){
  try{
    const response=await fetch('/api/research/metrics',{cache:'no-store'});
    if(!response.ok)throw Error('HTTP '+response.status);
    const data=await response.json();
    const fmt=v=>v==null||!Number.isFinite(Number(v))?'н/д':Number(v).toFixed(4);
    const bins=(data.calibration?.bins||[]).filter(x=>x.count>0);
    const curve=bins.length?bins.map(x=>Math.round(x.mean_predicted*100)+'%→'+Math.round(x.observed_frequency*100)+'% (n='+x.count+')').join('; '):'недостаточно данных для калибровочной кривой';
    const calibration=data.calibration||{};
    const calibrator=data.calibrator||{},split=calibrator.split||{},test=calibrator.test_metrics||{},rawTest=calibrator.raw_test_metrics||{};
    const splitText=' · хронологические матчи train/cal/test: '+Number(split.train_games||0)+'/'+Number(split.calibration_games||0)+'/'+Number(split.test_games||0);
    const testText=test.games?' · нетронутый test: Brier '+fmt(rawTest.brier)+' → '+fmt(test.brier)+'; Log loss '+fmt(rawTest.log_loss)+' → '+fmt(test.log_loss)+'; ECE '+fmt(rawTest.ece)+' → '+fmt(test.ece)+'; MCE '+fmt(rawTest.mce)+' → '+fmt(test.mce):'';
    if($("researchMetricsStatus"))$("researchMetricsStatus").textContent='Метрики по независимо подтверждённым исходам: Brier '+fmt(data.brier_score_multiclass)+' · Log loss '+fmt(data.log_loss_multiclass)+' · ECE '+fmt(calibration.ece)+' · MCE '+fmt(calibration.mce)+' · проверено '+data.scored_forecasts+'/'+data.labeled_forecasts+'. Калибровка выбранного направления: '+curve+'. Калибратор: '+(calibrator.method||'неизвестен')+' ('+(calibrator.status||'не подтверждён')+')'+splitText+testText+'. Калибратор остаётся Shadow и не меняет live-прогнозы.';
  }catch(error){
    if($("researchMetricsStatus"))$("researchMetricsStatus").textContent='Метрики пока недоступны: '+error.message;
  }
}
async function refreshHistoricalSignalQuality(){
  const el=$("historicalSignalQuality");
  if(!el)return;
  try{
    const response=await fetch('/api/signals/quality',{cache:'no-store'});
    if(!response.ok)throw Error('HTTP '+response.status);
    const data=await response.json(),first=data.first_opportunities||{},states=first.states||{};
    const resolved=Number(first.resolved||0),won=Number(states.won||0),lost=Number(states.lost||0);
    const observed=Number(first.win_rate),modeled=Number(first.mean_model_probability);
    const targetRows=Object.entries(data.by_target||{}).map(([target,row])=>{
      const label={match:'матч',quarter:'четверть',half:'тайм'}[target]||target;
      return label+': '+Number(row.resolved||0)+' завершено, '+(Number.isFinite(Number(row.win_rate))?(Number(row.win_rate)*100).toFixed(1)+'%':'н/д')+' успешных';
    }).join(' · ');
    el.innerHTML='<b>Историческая проверка прежних ориентиров:</b> первые решения по '+resolved+' завершённым случаям — '+won+' успешных, '+lost+' неуспешных'+
      (Number.isFinite(observed)?' ('+(observed*100).toFixed(1)+'%)':'')+'. Средняя показанная модельная оценка была '+
      (Number.isFinite(modeled)?(modeled*100).toFixed(1)+'%':'не определена')+', поэтому эти проценты не считаются калиброванной вероятностью. '+
      escapeHtml(targetRows)+'. Это описательный разбор старой выборки, не гарантия и не независимая оценка текущей модели.';
  }catch(error){
    el.textContent='Историческая проверка сигналов временно недоступна; проценты модели по-прежнему не считаются подтверждённой вероятностью.';
  }
}
refreshHistoricalSignalQuality();
setInterval(refreshHistoricalSignalQuality,60000);
async function refreshBuildVersion(){
  const el=$("buildVersion");
  if(!el)return;
  try{
    const response=await fetch('/api/version',{cache:'no-store'});
    if(!response.ok)throw Error('version unavailable');
    const data=await response.json();
    el.textContent='Сборка '+String(data.release||'не определена')+(data.commit?' · '+data.commit.slice(0,7):'');
  }catch(_){el.textContent='Сборка не определена';}
}
refreshBuildVersion();
async function refreshServerArchiveStatus(){
  const set=(id,value)=>{const el=$(id);if(el)el.textContent=value;};
  try{
    const response=await fetch("/api/archive/status",{cache:"no-store"});
    if(!response.ok)throw new Error("HTTP "+response.status);
    const data=await response.json();
    set("archiveMatches",String(data.matches??"—"));
    set("archiveSnapshots",String(data.snapshots??"—"));
    set("archiveSize",((Number(data.database_bytes||0)/1024/1024).toFixed(2))+" МБ");
    set("archiveLastRun",data.collector?.checked_at?new Date(data.collector.checked_at).toLocaleTimeString("ru-RU"):"ожидание");
    const persistent=!!data.persistent;
    const badge=$("archiveStorageMode");
    if(badge){badge.textContent=persistent?"ПОСТОЯННЫЙ ДИСК":"ВРЕМЕННОЕ ХРАНИЛИЩЕ";badge.className=persistent?"pill success":"pill warn";}
    const errors=data.collector?.error?(" · ошибка: "+data.collector.error):"";
    set("archiveStatusText",(persistent?"Данные записываются на постоянный диск Render.":"ВНИМАНИЕ: сейчас база на временном диске и может исчезнуть при перезапуске Render.")+
      " Сборщик работает каждые "+data.interval_seconds+" сек., пока сервер активен. Последняя проверка: "+
      (data.collector?.checked_at||"ещё не было")+". Сохранено новых снимков в последнем цикле: "+(data.collector?.saved??0)+errors+
      ". "+data.prediction_capture+" Публичные ZIP-архивы GitHub доступны по ссылке выше; очистка этой кнопкой затрагивает только локальную базу Render и не удаляет опубликованные ZIP.");
  }catch(error){set("archiveStatusText","Не удалось получить статус архива: "+error.message);}
}
if($("clearServerArchive"))$("clearServerArchive").addEventListener("click",async()=>{
  if(!window.confirm("Сначала скачай ZIP и сохрани его. Очистить серверную базу матчей?"))return;
  try{
    const response=await fetch("/api/archive/clear?confirm=true",{method:"POST"});
    const data=await response.json();
    if(!response.ok||!data.ok)throw new Error(data.error||"Ошибка очистки");
    await refreshServerArchiveStatus();
    window.alert("База очищена. Скачанный ZIP-архив не затронут.");
  }catch(error){window.alert("Не удалось очистить базу: "+error.message);}
});

