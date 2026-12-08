const assert=require('node:assert/strict');
const {localReviewHtml,cardSummary,combinedCardSummary}=require('../static/learning.js');
const ev={period:2,period_count:4,score:[30,35],local_ai_review:{period:2,score:[30,35],source_time:Date.now()/1000,
  outlook:'under',line:40.5,expected_total:38.2}};
assert.ok(cardSummary(ev).includes('ИИ: Q2 · ТМ 40.5'));
assert.ok(cardSummary(ev).includes('ориентир 38.2'));
assert.ok(!cardSummary(ev).includes('%'),'LLM badges must not invent probabilities');
assert.ok(cardSummary({...ev,score:[31,35]}).includes('оценка на счёт 30:35'));
assert.ok(cardSummary({...ev,period:3}).includes('оценка другой четверти'));
assert.ok(cardSummary({...ev,local_ai_review:{...ev.local_ai_review,source_time:Date.now()/1000-200}}).includes('ожидает пересчёта'));
assert.ok(cardSummary({local_ai_state:'pending'}).includes('ожидает анализа'));
assert.ok(localReviewHtml({status:'pending',service:{model:'qwen3:4b',error:'timeout'}}).includes('Основной расчёт работает'));
const html=localReviewHtml({model:'qwen3:4b',expected_total:42.1,outlook:'over',line:40.5,
  summary:'<script>bad()</script>',risks:['<img>'],stale:true,period:2,clock:'05:00',score:[30,35],age_seconds:12,duration_seconds:8});
assert.ok(html.includes('42.1')&&html.includes('ТБ')&&html.includes('Оценка по предыдущему снимку'));
assert.ok(!html.includes('<script>')&&!html.includes('<img>'));
assert.ok(html.includes('Не меняет основной процент'));
const combined={target:'quarter',period:2,line:40.5,direction:'ТМ',probability:.68,calculationAvailable:true,reasonCodes:[]};
for(const n of [1,2,3,4]){
 const text=combinedCardSummary([{...combined,ensemble:{components:Array.from({length:n},()=>({}))}}],ev);
 assert.ok(text.includes('Общая модель · Q2 · ТМ 40.5 · 68.0%'));
 assert.ok(text.includes('числовых моделей '+n));
}
assert.ok(combinedCardSummary([{...combined,reasonCodes:['rules']}],ev).includes('линия не подтверждена'));
assert.ok(combinedCardSummary([{...combined,reasonCodes:['suspended']}],ev).includes('рынок приостановлен'));
assert.ok(!combinedCardSummary([{...combined,reasonCodes:['data']}],ev).includes('%'));
assert.ok(!combinedCardSummary([{...combined,period:1}],ev).includes('%'));
assert.ok(!combinedCardSummary([],ev).includes('%'));
const withoutLine=combinedCardSummary([],ev,{quarter:{ready:true,projection:42.7}});
assert.ok(withoutLine.includes('ориентир 42.7 оч.'));
assert.ok(withoutLine.includes('нет совместимой линии'));
assert.ok(!withoutLine.includes('нет пригодного'));
assert.ok(!withoutLine.includes('%'));
assert.ok(combinedCardSummary([],ev,{quarter:{ready:false,reason:'Нет подтверждённого таймера'}}).includes('Нет подтверждённого таймера'));
console.log('Local AI UI escaping, stale state and disclosure: OK');
