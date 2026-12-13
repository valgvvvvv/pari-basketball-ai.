"""Run the deployed frontend's exact pure forecast functions without a browser."""
import json
import hashlib
from functools import lru_cache
from pathlib import Path
import threading

ROOT = Path(__file__).resolve().parent
BOUNDARY = 'let userScrollIntentVersion = 0;'
BOOTSTRAP = """
globalThis.window=globalThis;
globalThis.document={getElementById:()=>null,addEventListener:()=>{}};
globalThis.localStorage={getItem:()=>null,setItem:()=>{},removeItem:()=>{}};
globalThis.setInterval=()=>0;
"""
CALCULATE = """
function serverPriorityCards(data){
 const cards=[],errors=[],evaluations=[],researchCandidates=[],modelBlockers=[],periodPreviews=[];
 const inputEvents=Array.isArray(data.events)?data.events:[];
 const seenEventIds=new Set();
 const coverage={eventsReceived:inputEvents.length,eventsProcessed:0,duplicateEvents:0,
  eventsWithMatchForecast:0,eventsWithoutMatchForecast:0,
  eventsWithPeriodForecast:0,eventsWithoutPeriodForecast:0,
  eventsWithMatchMarkets:0,eventsWithoutMatchMarkets:0,matchMarketLines:0,
  eventsWithPeriodMarkets:0,eventsWithoutPeriodMarkets:0,periodMarketLines:0,
  eventsWithVerifiedPeriodMarkets:0,eventsWithoutVerifiedPeriodMarkets:0,verifiedPeriodMarkets:0,
  eventsWithPeriodProbabilityLines:0,eventsWithoutPeriodProbabilityLines:0,
  missingPeriodMarketSamples:[],
  unconfirmedFormats:0,unverifiedClocks:0,calculationErrors:0,blockersByReason:{}};
 for(const original of inputEvents){
  const ev={...original,feed_checked_at_utc:data.checked_at_utc};
  const eventId=String(ev.id??'');
  if(eventId&&seenEventIds.has(eventId))coverage.duplicateEvents++;
  if(eventId)seenEventIds.add(eventId);
  try {
  const info=inferPeriodLengthForForecast(ev),period=findLivePeriod(ev);
  const clock=/^(\\d{1,2}):([0-5]\\d)$/.exec(String(findLiveClock(ev)||""));
  const elapsed=info&&clock?info.seconds-Number(clock[1])*60-Number(clock[2]):null;
  const halves=info?.periods===2&&info.seconds===1200;
  const valid=info&&[2,4].includes(info.periods)&&Number.isInteger(period)&&period>=1&&period<=info.periods&&
    Number.isFinite(elapsed)&&elapsed>=0&&elapsed<info.seconds;
  let matchMarketCount=0;
  try { matchMarketCount=typeof getMatchTotalLines==='function'?(getMatchTotalLines(ev)||[]).length:0; } catch (_) {}
  coverage.eventsProcessed++;
  if(!info||![2,4].includes(info.periods))coverage.unconfirmedFormats++;
  if(!clock||!Number.isFinite(elapsed)||ev.timer_semantics_verified!==true)coverage.unverifiedClocks++;
  const matchWindow=valid&&info.periods===4&&period===4&&elapsed>=120&&matchMarketCount>0;
  // Use a small seeded preview outside the actionable Q4 window and retain
  // 25,000 deterministic draws only when a compatible match market can actually
  // be evaluated. Early forecasts remain calculation-only; quarter probability
  // calculation is analytic and does not inherit this preview sample size.
  const match=valid?automaticForecast(ev,{simulations:matchWindow?25000:1000}):
    {ready:false,reason:'Не подтверждён формат или таймер'};
  const quarter=automaticQuarterForecast(ev,match); // Cheap analytic calculation also retains rejected period checkpoints.
  if(match.ready)coverage.eventsWithMatchForecast++;else coverage.eventsWithoutMatchForecast++;
  if(quarter.ready)coverage.eventsWithPeriodForecast++;else coverage.eventsWithoutPeriodForecast++;
  const periodMarketCount=Array.isArray(quarter.market_lines)?quarter.market_lines.length:0;
  const periodProbabilityCount=Array.isArray(quarter.lines)?quarter.lines.length:0;
  const verifiedPeriodMarketCount=(Array.isArray(ev.verified_total_markets)?ev.verified_total_markets:[])
   .filter(m=>String(m?.target||'')===(isTwentyMinuteHalves(ev)?'half':'quarter')&&Number(m?.period)===period).length;
  const relatedGroups=Array.isArray(ev.related_factor_groups)?ev.related_factor_groups:[];
  const relatedKinds=[...new Set(relatedGroups.map(g=>String(g?.kind??g?.kindId??g?.kind_id??'')).filter(Boolean))].slice(0,12);
  const relatedSamples=relatedGroups.slice(0,6).map(g=>({
   kind:String(g?.kind??g?.kindId??g?.kind_id??''),
   event_id:String(g?.event_id??g?.eventId??''),
   factor_count:Array.isArray(g?.factors)?g.factors.length:0,
   factor_ids:[...new Set((Array.isArray(g?.factors)?g.factors:[]).map(x=>String(x?.f??x?.factorId??x?.factor_id??'')).filter(Boolean))].slice(0,12)
  }));
  coverage.verifiedPeriodMarkets+=verifiedPeriodMarketCount;
  if(verifiedPeriodMarketCount)coverage.eventsWithVerifiedPeriodMarkets++;else coverage.eventsWithoutVerifiedPeriodMarkets++;
  coverage.matchMarketLines+=matchMarketCount;
  if(matchMarketCount)coverage.eventsWithMatchMarkets++;else coverage.eventsWithoutMatchMarkets++;
  coverage.periodMarketLines+=periodMarketCount;
  if(periodMarketCount)coverage.eventsWithPeriodMarkets++;else coverage.eventsWithoutPeriodMarkets++;
  if(periodProbabilityCount)coverage.eventsWithPeriodProbabilityLines++;else coverage.eventsWithoutPeriodProbabilityLines++;
  if(!periodMarketCount&&coverage.missingPeriodMarketSamples.length<12)
   coverage.missingPeriodMarketSamples.push({event:eventId,teams:String(ev.team1||'')+' — '+String(ev.team2||''),period,periodLengthSeconds:quarter.periodLengthSeconds||info?.seconds||null,periodCount:quarter.periodCount||info?.periods||null,verifiedPeriodMarketCount,relatedFactorGroupCount:relatedGroups.length,relatedFactorKinds:relatedKinds,relatedFactorSamples:relatedSamples});
  const decisions=signalEvaluations(ev,match,quarter);
  for(const decision of decisions)for(const reason of decision.reasonCodes||[])
   coverage.blockersByReason[reason]=(coverage.blockersByReason[reason]||0)+1;
  for(const [target,f] of [['match',match],[isTwentyMinuteHalves(ev)?'half':'quarter',quarter]]){
   if(!f.ready||f.kind==='market_reference')modelBlockers.push({event:String(ev.id),target,reason:f.reason||'No game forecast'});
  }
  for(const decision of PARIForecastCore.selectResearchCandidates(decisions)){
   researchCandidates.push({event:String(ev.id),teams:ev.team1+' — '+ev.team2,
    signal:decision,expires:Date.parse(data.checked_at_utc)+90000,
    context:[ev.league||'',(findLiveScore(ev)||[]).join(':'),livePeriodLabel(ev),findLiveClock(ev)].join(' · ')});
  }
  if(quarter.ready)periodPreviews.push({event_id:String(ev.id),
    decision:{target:isTwentyMinuteHalves(ev)?'half':'quarter',period},
    prediction:{current:quarter.current,center:quarter.projection,interval80:[quarter.low80,quarter.high80],
      historyModel:quarter.history_model||null,ensemble:quarter.ensemble||null}});
  for(const decision of decisions){
   const forecast=decision.target==='match'?match.estimate:quarter;
   evaluations.push({event_id:String(ev.id),snapshot_id:ev.snapshot_id||data.checked_at_utc+':'+String(ev.id),
    captured_at_utc:data.checked_at_utc,decision,source_event_snapshot:ev,
    prediction:{center:forecast?.projection,interval80:[forecast?.poisson?.low80??forecast?.low80,forecast?.poisson?.high80??forecast?.high80],
     current:forecast?.current,scenarioRange:forecast?.scenarioRange,
     historyModel:decision.target==='match'?null:(quarter.history_model||null),
     confirmations:decision.confirmations||null,
     ensemble:forecast?.ensemble||null,
     baselineCenter:forecast?.base_model?.projection??null,
     probabilityDistribution:forecast?.poisson?.probabilities||[],
     score:findLiveScore(ev),clock:findLiveClock(ev),period:findLivePeriod(ev),
     periodLengthSeconds:inferPeriodLengthForForecast(ev)?.seconds,
     periodCount:inferPeriodLengthForForecast(ev)?.periods}});
  }
  for(const signal of decisions.filter(x=>x.priority===true)){
   cards.push({event:String(ev.id),teams:ev.team1+' — '+ev.team2,
    label:priorityLabel(signal),signal,expires:Date.parse(data.checked_at_utc)+90000,
    context:[ev.league||'',(findLiveScore(ev)||[]).join(':'),livePeriodLabel(ev),findLiveClock(ev)].join(' · ')});
  }
  } catch(error){coverage.calculationErrors++;errors.push({event:String(ev.id),error:String(error.message||error).slice(0,160)});}
 }
 return {cards:cards.sort((a,b)=>b.signal.probability-a.signal.probability||(a.event<b.event?-1:a.event>b.event?1:0)).slice(0,3),
  researchCandidates:researchCandidates.sort((a,b)=>b.signal.rankingProbability-a.signal.rankingProbability||(a.event<b.event?-1:a.event>b.event?1:0)),
  coverage,periodPreviews,
  diagnostics:{...PARIForecastCore.summarizeSignals(evaluations.map(x=>x.decision)),modelBlockers},evaluations,errors};
}
"""


@lru_cache(maxsize=1)
def source_bundle():
    source = (ROOT / 'static' / 'app.js').read_text(encoding='utf-8')
    if source.count(BOUNDARY) != 1:
        raise RuntimeError('Frontend calculation boundary changed; detector requires review')
    return BOOTSTRAP + (ROOT / 'static' / 'forecast-core.js').read_text(encoding='utf-8') + '\n' + source.split(BOUNDARY)[0] + '\n' + CALCULATE


_ENGINE_LOCK = threading.Lock()
_ENGINE_CONTEXT = None
_ENGINE = None
_ENGINE_SOURCE_SHA256 = None


def _close_engine():
    global _ENGINE_CONTEXT, _ENGINE, _ENGINE_SOURCE_SHA256
    if _ENGINE_CONTEXT is not None:
        try:
            _ENGINE_CONTEXT.__exit__(None, None, None)
        except Exception:
            pass
    _ENGINE_CONTEXT = None
    _ENGINE = None
    _ENGINE_SOURCE_SHA256 = None


def calculate(data):
    from py_mini_racer import mini_racer
    global _ENGINE_CONTEXT, _ENGINE, _ENGINE_SOURCE_SHA256
    bundle = source_bundle()
    source_hash = hashlib.sha256(bundle.encode()).hexdigest()
    # V8 compilation is expensive on Render Free. The detector is already
    # serialized by the refresh lock, and this lock also makes direct callers
    # safe, so one isolate can serve every immutable snapshot in the process.
    with _ENGINE_LOCK:
        if _ENGINE is None or _ENGINE_SOURCE_SHA256 != source_hash:
            _close_engine()
            _ENGINE_CONTEXT = mini_racer()
            _ENGINE = _ENGINE_CONTEXT.__enter__()
            _ENGINE.eval(bundle, timeout_sec=10)
            _ENGINE_SOURCE_SHA256 = source_hash
        try:
            payload = 'JSON.stringify(serverPriorityCards(' + json.dumps(data, ensure_ascii=False) + '))'
            result = json.loads(_ENGINE.eval(payload, timeout_sec=30))
        except Exception:
            # A poisoned isolate must not break later LIVE cycles. Recreate it
            # once on the next snapshot; the current error remains visible.
            _close_engine()
            raise
        result['model_source_sha256'] = source_hash
        return result
