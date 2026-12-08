(function(root){
  'use strict';
  const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const finite=n=>typeof n==='number'&&Number.isFinite(n);
  function combinedCardSummary(evaluations,event,forecasts={}){
    const candidates=(evaluations||[]).filter(s=>s.calculationAvailable===true&&finite(s.line)&&finite(s.probability)&&
      s.probability>=0&&s.probability<=1&&['ТБ','ТМ'].includes(s.direction)&&
      !(s.reasonCodes||[]).some(c=>['data','probabilities','overtime'].includes(c))&&
      (s.target==='match'||Number(s.period)===Number(event.period)));
    const periodRows=candidates.filter(s=>['quarter','half'].includes(s.target));
    const rows=(periodRows.length?periodRows:candidates.filter(s=>s.target==='match')).sort((a,b)=>a.line-b.line);
    if(!rows.length){
      const quarter=forecasts.quarter,match=forecasts.match;
      const periodReady=quarter?.ready===true&&finite(quarter.projection);
      const f=periodReady?quarter:match?.ready===true&&match.kind!=='market_reference'?match.estimate:null;
      if(f&&finite(f.projection)){
        const label=periodReady?(Number(event.period_count)===2?'Тайм ':'Q')+event.period:'Матч без ОТ';
        const n=f.ensemble?.components?.length||1;
        return '<span class="live-match-meta combined-card-direction">Общая модель · '+esc(label)+' · ориентир '+
          f.projection.toFixed(1)+' оч. · числовых моделей '+n+' · нет совместимой линии для процента ТБ/ТМ · эксперимент</span>';
      }
      return '<span class="live-match-meta forecast-pending combined-card-direction">Общая модель: '+
        esc(quarter?.reason||match?.reason||'ожидает числового расчёта')+'</span>';
    }
    const s=rows[Math.floor((rows.length-1)/2)],parts=s.ensemble?.components||[];
    const count=parts.length||1,target=s.target==='match'?'Матч без ОТ':(s.target==='half'?'Тайм ':'Q')+s.period;
    const caveat=(s.reasonCodes||[]).includes('suspended')?' · рынок приостановлен':
      (s.reasonCodes||[]).some(c=>['rules','prices','quote'].includes(c))?' · линия не подтверждена':'';
    return '<span class="research-signal combined-card-direction">Общая модель · '+esc(target+' · '+s.direction+' '+s.line)+
      ' · '+(s.probability*100).toFixed(1)+'% · числовых моделей '+count+
      (count===1?' · одна доступная модель':'')+esc(caveat)+' · эксперимент</span>';
  }
  const aiReasons={format_unconfirmed_or_overtime:'не подтверждён формат или идёт овертайм',timer_unverified:'не подтверждён смысл таймера',
    timer_missing:'нет точных часов',timer_conflict:'часы источников расходятся',score_missing:'нет корректного счёта',
    source_conflict:'противоречие источников',source_timestamp_missing:'нет времени снимка',source_stale:'исходный снимок устарел',
    period_score_conflict:'расходятся общий счёт и периоды',period_score_missing:'не подтверждён счёт текущего периода'};
  function cardSummary(ev){
    const r=ev.local_ai_review;
    if(!r){
      const q=ev.local_ai_queue||{};
      const label=q.state==='analyzing'?'рассчитывает · '+Math.round(q.processing_seconds||0)+' с':
        q.state==='queued'?'очередь №'+q.position+' · ожидание '+Math.round(q.waiting_seconds||0)+' с':'ожидает анализа';
      return ev.local_ai_state==='disabled'?'':'<span class="live-match-meta forecast-pending ai-card-direction">ИИ: '+
        (ev.local_ai_state==='pending'?esc(label):esc(aiReasons[ev.local_ai_reason]||'недостаточно подтверждённых данных'))+'</span>';
    }
    const age=Date.now()/1000-r.source_time;
    const stale=r.stale===true||!finite(r.source_time)||age<0||age>90||Number(r.period)!==Number(ev.period)||
      !Array.isArray(r.score)||!Array.isArray(ev.score)||r.score.length!==2||ev.score.length!==2||r.score.some((v,i)=>Number(v)!==Number(ev.score[i]));
    const side={over:'ТБ',under:'ТМ'}[r.outlook];
    const target=(Number(ev.period_count)===2?'Тайм ':'Q')+r.period;
    const direction=!finite(r.line)?'без линии':side?side+' '+r.line:'нет определённого направления';
    return '<span class="'+(stale?'live-match-meta forecast-pending':'research-signal')+' ai-card-direction">ИИ'+
      (stale?' · '+(Number(r.period)!==Number(ev.period)?'оценка другой четверти':age>180?'ожидает пересчёта':'оценка на счёт '+(r.score||[]).join(':')):'')+': '+esc(target+' · '+direction)+
      ' · '+esc(Math.max(0,Math.round(age)))+' с назад'+
      (finite(r.expected_total)?' · ориентир '+r.expected_total.toFixed(1)+' оч.':'')+' · не вероятность</span>';
  }
  function localReviewHtml(d){
    if(d.status==='insufficient_data')return '<p>ИИ: '+esc(aiReasons[d.reason]||'ожидает подтверждённых часов, формата и счёта периода')+'. Отсутствие линии само по себе анализ не блокирует.</p>';
    if(d.status==='pending')return '<p>Ожидает фонового анализа · '+esc(d.service?.model||'локальная модель')+'. '+
      (d.queue?.state==='analyzing'?'Расчёт идёт '+Math.round(d.queue.processing_seconds||0)+' с. ':
       d.queue?.position?'Очередь №'+d.queue.position+', ожидание '+Math.round(d.queue.waiting_seconds||0)+' с. ':'')+
      'Матчи и Telegram обновляются независимо.</p>'+
      (d.service?.error?'<p>Модель временно недоступна: '+esc(d.service.error)+'. Основной расчёт работает.</p>':'');
    const side={over:'ТБ',under:'ТМ',unclear:'нет определённого направления'}[d.outlook]||'нет направления';
    return '<div class="forecast-main"><b>'+esc(d.model)+' · исследовательский вывод</b>'+
      '<p><b>'+(finite(d.expected_total)?'Ориентир периода: '+d.expected_total.toFixed(1)+' оч.':'Числовой ориентир не определён')+'</b> · линия '+esc(d.line??'—')+' · '+esc(side)+'</p>'+
      '<p>'+esc(d.summary)+'</p>'+(d.risks?.length?'<ul>'+d.risks.map(r=>'<li>'+esc(r)+'</li>').join('')+'</ul>':'')+
      '<p class="'+(d.stale?'warn':'muted')+'">'+(d.stale?(Number(d.age_seconds)>180?'Оценка старше 3 минут; ожидаем новый расчёт. ':'Оценка по предыдущему снимку; направление относится к указанным счёту, часам и линии. '):'')+
      'Снимок: период '+esc(d.period)+' · '+esc((d.score||[]).join(':'))+' · часы '+esc(d.clock)+
      ' · возраст '+esc(d.age_seconds)+' с · расчёт '+esc(d.duration_seconds)+' с.</p>'+
      '<p>Память исходов: '+Number(d.outcome_memory?.reviewed_periods||0)+' подтверждённых периодов. Учтено в этом расчёте похожих ситуаций: '+Number(d.experience_cases_used||0)+'. Это память ошибок, не переобучение весов.</p>'+
      (d.outcome_memory?.last_review?'<details><summary>Последняя работа над ошибками</summary><p>'+esc(d.outcome_memory.last_review.league)+
        ' · период '+esc(d.outcome_memory.last_review.period)+' · прогноз '+esc(d.outcome_memory.last_review.expected)+
        ' → итог '+esc(d.outcome_memory.last_review.actual)+' · отклонение факта '+esc(d.outcome_memory.last_review.error)+
        ' оч. Причина владениями или фолами без протокола не устанавливается.</p></details>':'')+
      '<p class="muted">Это мнение языковой модели, не проверенная вероятность. Не меняет основной процент и не разрешает Telegram-сигнал.</p></div>';
  }
  let localRequest=0,localBusy=false,localLast=0,localEvent='';
  async function renderLocalAI(ev){
    const panel=root.document?.getElementById('localAiForecast');if(!panel)return;
    const id=String(ev.id);if(localEvent!==id){localEvent=id;localRequest++;panel.textContent='Загружаем локальный разбор…';}
    if(localBusy||Date.now()-localLast<2000)return;
    const requestId=localRequest;localBusy=true;localLast=Date.now();
    try{
      const response=await root.fetch('/api/local-ai/review?event_id='+encodeURIComponent(id),{cache:'no-store'});
      if(!response.ok)throw new Error('unavailable');
      const d=await response.json();if(requestId===localRequest)panel.innerHTML=localReviewHtml(d);
    }catch(_e){if(requestId===localRequest)panel.textContent='Локальный разбор временно недоступен. Основной прогноз продолжает работать.';}
    finally{localBusy=false;}
  }
  function empirical(p,line){
    if(!finite(p?.center)||!finite(line)||!finite(p?.state?.current)||!Array.isArray(p?.residual_sample)||!p.residual_sample.length||p.residual_sample.some(x=>!finite(x)))return null;
    const totals=p.residual_sample.map(x=>Math.max(p.state.current,Math.round(p.center+x)));
    const over=totals.filter(x=>x>line).length/totals.length,under=totals.filter(x=>x<line).length/totals.length;
    return {pOver:over,pUnder:under,pPush:totals.filter(x=>x===line).length/totals.length,direction:over===under?'нет выраженного направления':over>under?'ТБ':'ТМ',calibrated:false};
  }
  function comparable(rows,target,center){
    const blocked=new Set(['data','rules','overtime','prices','quote','suspended']);
    return rows.filter(x=>(target==='match'?x.target==='match':x.target!=='match')&&finite(x.line)&&!(x.reasonCodes||[]).some(c=>blocked.has(c)))
      .sort((a,b)=>Math.abs(a.line-center)-Math.abs(b.line-center))[0]||null;
  }
  function summary(ev){
    const available=Object.entries(ev.learning||{}).filter(([,p])=>p.status==='shadow');
    if(!available.length)return '';
    return '<span class="live-match-meta">Обучаемая модель · '+available.map(([t,p])=>(t==='match'?'Матч без ОТ':'Период')+': '+Number(p.center).toFixed(1)+(p.model_scope==='universal_transfer'?' (общая)':'')).join(' · ')+' · эксперимент</span>';
  }
  function renderCouncil(c,target){
    if(!c)return '';
    const opinion={support:'за',challenge:'против',abstain:'воздержался',coordinator:'координатор'};
    const votes=c.votes||{};
    const dq=c.data_quality||{},admission=c.admission_status||{};
    const qualityLabel={adequate_for_shadow_review:'достаточно для теневого разбора',limited:'ограниченное',insufficient:'недостаточное'}[dq.status]||'не определено';
    const targetLabel=target==='match'?'Матч':'Период';
    const agents=(c.agents||[]).map(a=>'<tr><td>'+esc(a.name)+'</td><td>'+esc(opinion[a.initial_opinion]||a.initial_opinion)+'</td><td>'+esc(opinion[a.revised_opinion]||a.revised_opinion)+'</td><td>'+esc(a.reason||'')+'</td></tr>').join('');
    const rounds=(c.rounds||[]).map(r=>{
      const items=(r.items||[]).map(x=>{
        const name=esc(x.agent_id||'координатор');
        if(Array.isArray(x.counterarguments))return '<li><b>'+name+'</b>: встречных доводов '+Number(x.counterargument_count||0)+(x.counterarguments.length?' · '+x.counterarguments.map(y=>esc(y.agent_id)+': '+esc(y.reason)).join('; '):'')+'</li>';
        if(x.revised!==undefined)return '<li><b>'+name+'</b>: '+esc(opinion[x.initial]||x.initial)+' → '+esc(opinion[x.revised]||x.revised)+' · '+esc(x.revision_reason||'')+'</li>';
        if(x.opinion!==undefined)return '<li><b>'+name+'</b>: '+esc(opinion[x.opinion]||x.opinion)+' · '+esc(x.reason||'')+'</li>';
        return '<li><b>'+name+'</b>: '+esc(x.label||x.decision||'')+' · '+esc(x.reason||'')+'</li>';
      }).join('');
      return '<details><summary>Раунд '+Number(r.number)+'. '+esc(r.name)+' — '+esc(r.summary||'')+'</summary><ul>'+items+'</ul></details>';
    }).join('');
    const history=(c.history||[]).slice(-12).map(h=>'<li>'+esc(h.at||'')+' · '+esc(h.decision||'')+' · '+esc(h.reason||'')+(h.score?' · счёт '+h.score.join(':'):'')+(h.clock?' · '+esc(h.clock):'')+'</li>').join('');
    return '<section class="agent-council"><h3>Совет агентов · '+targetLabel+'</h3>'+
      '<p><b>'+esc(c.decision_label||'Ожидаем анализ')+'</b> · 19 специалистов + главный координатор</p>'+
      '<p>За: '+Number(votes.support||0)+' · против: '+Number(votes.challenge||0)+' · воздержались: '+Number(votes.abstain||0)+
      ' · пересчётов по изменившимся входам: '+Number(c.recalculation_count||0)+'</p>'+
      '<p>Качество данных: '+esc(qualityLabel)+' · таймер: '+(dq.timer_verified?'подтверждён':'не подтверждён')+
      ' · статистика: '+Number(dq.statistics_available||0)+'/'+Number(dq.statistics_required||5)+
      ' · конфликтов: '+Number(dq.source_conflicts||0)+'</p>'+
      '<p>Допуск: '+esc(admission.status||'shadow_only')+' — '+esc(admission.reason||'не допускается к основным сигналам')+'</p>'+
      '<p class="muted">Последний пересчёт: '+esc(c.recalculation_reason||'нет данных')+' · '+esc(c.recalculated_at_utc||'')+'</p>'+
      '<details class="agent-council-details"><summary>Показать все 20 мнений и четыре раунда обсуждения</summary>'+
      '<div class="table-wrap"><table><thead><tr><th>Агент</th><th>Первичное мнение</th><th>После обсуждения</th><th>Основание</th></tr></thead><tbody>'+agents+'</tbody></table></div>'+
      rounds+'</details>'+
      (history?'<details><summary>История пересчётов</summary><ol>'+history+'</ol></details>':'')+
      '<p class="muted">'+esc(c.engine_disclosure||'Алгоритмический теневой анализ.')+
      ' Совет работает в Shadow: не меняет дополнительный прогноз, основной прогноз, вероятность, допуск или Telegram-сигналы.</p></section>';
  }
  function render(ev,match,period){
    renderLocalAI(ev);
    const panel=root.document?.getElementById('learningForecast');if(!panel)return;
    let evaluations=[];
    try{evaluations=root.signalEvaluations?root.signalEvaluations(ev,match,period):[];}catch(_e){}
    panel.innerHTML='<div class="two-panels">'+['match','period'].map(t=>{
      const p=ev.learning?.[t],title=t==='match'?'Матч · основное время':'Текущий период';
      if(p?.status==='complete')return '<div class="panel"><h3>'+title+'</h3><div class="forecast-number">'+Number(p.center).toFixed(1)+'</div><p>'+esc(p.reason)+'</p></div>';
      if(p?.status!=='shadow')return '<div class="panel"><h3>'+title+'</h3><p>'+esc(p?.reason||'Ожидаем ответ обучаемой модели')+'</p></div>';
      const row=comparable(evaluations,t,p.center),prob=row?empirical(p,row.line):null;
      const baseline=finite(p.baseline_center)?'<p>Текущие формулы: '+p.baseline_center.toFixed(1)+' · разница '+(p.center-p.baseline_center).toFixed(1)+' оч.</p>':'';
      return '<div class="panel"><h3>'+title+'</h3><div class="forecast-number">'+Number(p.center).toFixed(1)+'</div><p>Осталось '+Number(p.expected_remaining).toFixed(1)+' оч. · диапазон '+p.interval80.map(x=>Number(x).toFixed(1)).join('–')+'</p>'+
        (prob?'<p>Линия '+row.line+' · '+esc(prob.direction)+' · оценки: ТБ '+(prob.pOver*100).toFixed(1)+'%, ТМ '+(prob.pUnder*100).toFixed(1)+'%, возврат '+(prob.pPush*100).toFixed(1)+'%. Не калиброваны.</p>':'<p>Нет подтверждённой совместимой линии. Числовой прогноз сохраняется.</p>')+
        baseline+'<p><b>'+(p.model_scope==='universal_transfer'?'Общая модель · прогноз для любой лиги':'Отдельная модель лиги')+'</b>. '+esc(p.reason)+'</p>'+
        '<p class="muted">Обучение: '+p.train_games+' матчей · историческая проверка: '+p.report.games+' · средняя ошибка '+p.report.mae.toFixed(1)+' оч.'+(finite(p.report.tempo_mae)?' · на одинаковых снимках: модель '+Number(p.report.tempo_comparable_mae??p.report.mae).toFixed(1)+' / простой темп '+p.report.tempo_mae.toFixed(1)+' оч.':'')+(p.model_scope==='universal_transfer'?' Это результаты исходной истории, не подтверждённая точность текущей лиги.':'')+'</p>'+
        '<p class="muted">'+(p.profile==='full'?'Применён профиль со статистикой бросков, потерь, подборов и командных фолов.':p.profile==='universal'?'Учитываются счёт, часы, формат, стадия игры, разница счёта и доступная динамика результативности. В начале игры прогноз предварительный.':'Применён профиль счёта, времени, прошлых периодов и недавней результативности. Расширенная статистика пока не имеет обученных весов.')+'</p>'+
        '<details><summary>Границы проверки</summary><p>Историческое воспроизведение протоколов; это не подтверждённый результат в реальном лайве. Номинальный диапазон 80%, наблюдаемое покрытие на проверке '+(p.report.interval80_coverage*100).toFixed(1)+'%. Модель '+esc(p.model_version)+'. Диапазон не является гарантией. Все прогнозы сохраняются до исходов.</p></details></div>';
    }).join('')+'</div>'+['match','period'].map(t=>renderCouncil(ev.agent_council?.[t],t)).join('')+'<p class="warn">Экспериментальная модель. Она не повышает уверенность основного сигнала автоматически.</p>';
  }
  async function status(){
    const panel=root.document?.getElementById('learningStatus');if(!panel)return;
    try{
      const r=await root.fetch('/api/learning/status',{cache:'no-store'});if(!r.ok)throw new Error();const d=await r.json();
      const labels={ncaa_m:'NCAA мужчины · 2×20',ncaa_w:'NCAA женщины · 4×10',nba:'NBA · 4×12',universal:'Все лиги · прочие форматы',universal_4x10:'Все лиги · 4×10',universal_4x12:'Все лиги · 4×12',universal_2x20:'Все лиги · 2×20'};
      panel.innerHTML='<p>Версия '+esc(d.version)+' · '+esc(d.method)+'. Все новые версии работают в экспериментальном режиме.</p><div class="table-wrap"><table><thead><tr><th>Лига / цель</th><th>Обучение</th><th>Калибровочная выборка</th><th>Поздняя проверка</th><th>Ошибка / простой темп</th></tr></thead><tbody>'+Object.entries(d.cohorts||{}).map(([k,m])=>'<tr><td>'+esc(labels[k.split(':')[0]]||k)+' · '+(k.split(':')[1]==='match'?'матч':'период')+' · '+esc(m.profile)+'</td><td>'+m.train_games+'</td><td>'+m.calibration_games+'</td><td>'+m.report.games+'</td><td>'+Number(m.report.tempo_comparable_mae??m.report.mae).toFixed(1)+' / '+m.report.tempo_mae.toFixed(1)+' оч.</td></tr>').join('')+'</tbody></table></div><p>'+esc(d.learning)+'</p><p class="muted">'+esc(d.limitation)+' '+esc(d.update_error||'')+'</p>';
      const council=d.agent_council||{};
      panel.innerHTML+='<p>Теневой совет: '+Number(council.specialists||19)+' специалистов + координатор · '+Number(council.rounds||4)+' раунда · пересчёт каждые '+Number(council.recalculation_seconds||30)+' секунд и при изменении входов. Влияние на прогнозы и Telegram: выключено.</p>'+
        '<p class="muted">'+esc(council.disclosure||'Алгоритмический совет; отдельные LLM/API-вызовы не подключены.')+'</p>';
      const c=d.collection||{};
      panel.innerHTML+='<p>Новые наблюдения: '+Number(c.frozen_observations||0)+' · матчей с независимо проверенным исходом: '+Number(c.independent_games||0)+'. Неподтверждённые исходы не участвуют в обучении.</p>';
      if(d.prospective_report?.length)panel.innerHTML+='<details><summary>Ошибки замороженных прогнозов в реальном лайве</summary>'+d.prospective_report.map(x=>'<p>'+esc(labels[x.cohort]||x.cohort)+' · '+esc(x.target)+' · версия '+esc(x.version)+' · матчей '+x.games+' · ошибка '+Number(x.mae).toFixed(1)+' оч.'+(finite(x.incumbent_mae)?' · на одинаковых '+x.comparable_incumbent_games+' матчах: обучаемая '+Number(x.comparable_challenger_mae).toFixed(1)+' / существующая '+Number(x.incumbent_mae).toFixed(1)+' оч.':' · сопоставимого расчёта основной модели пока нет')+(x.market?' · Brier '+(finite(x.market.brier)?Number(x.market.brier).toFixed(4):'н/д')+' · log loss '+(finite(x.market.log_loss)?Number(x.market.log_loss).toFixed(4):'н/д')+' · вероятностных оценок '+Number(x.market.games||0):'')+'</p>').join('')+'</details>';
      let accuracy=d.agent_accuracy||{};
      if(!Array.isArray(accuracy.per_agent)||!accuracy.per_agent.length){
        try{
          const accuracyResponse=await root.fetch('/api/learning/agent-accuracy',{cache:'no-store'});
          if(accuracyResponse.ok)accuracy=await accuracyResponse.json();
        }catch(_accuracyError){}
      }
      if(accuracy&&accuracy.status){
        const percent=value=>finite(value)?(Number(value)*100).toFixed(1)+'%':'н/д';
        const accuracyRows=(accuracy.per_agent||[]).map(a=>'<tr><td>'+esc(a.name)+'</td><td>'+Number(a.decisions||0)+'</td><td>'+Number(a.support||0)+'</td><td>'+percent(a.support_interval_coverage)+'</td><td>'+Number(a.challenge||0)+'</td><td>'+percent(a.challenge_interval_miss_rate)+'</td><td>'+percent(a.diagnostic_accuracy)+'</td></tr>').join('');
        panel.innerHTML+='<details><summary>Историческая проверка каждого агента · завершённых матч-периодов: '+Number(accuracy.evaluated_game_periods||0)+'</summary>'+
          '<p>'+esc(accuracy.metric||'Проверка по завершённым периодам PARI.')+'</p>'+
          '<p>Статус: '+esc(accuracy.status||'недостаточно данных')+' · минимум для общей оценки: '+Number(accuracy.minimum_game_periods||10)+'. Это диагностическая статистика, не допуск в сигналы.</p>'+
          '<div class="table-wrap"><table><thead><tr><th>Агент</th><th>Решений</th><th>Поддержал</th><th>Покрытие 80%</th><th>Оспорил</th><th>Промах диапазона</th><th>Диагн. точность</th></tr></thead><tbody>'+accuracyRows+'</tbody></table></div>'+
          '<p class="muted">'+esc(accuracy.note||'Не влияет на production.')+'</p></details>';
      }
    }catch(_e){panel.textContent='Не удалось получить статус обучаемой модели. Основные расчёты продолжают работать.';}
  }
  const api={empirical,comparable,summary,render,status,localReviewHtml,cardSummary,combinedCardSummary};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  root.PARILearning=api;
  if(root.document){status();root.setInterval(status,60000);}
})(typeof window!=='undefined'?window:globalThis);
