const assert=require('node:assert/strict');
const {localReviewHtml}=require('../static/learning.js');
assert.ok(localReviewHtml({status:'pending',service:{model:'qwen3:4b',error:'timeout'}}).includes('Основной расчёт работает'));
const html=localReviewHtml({model:'qwen3:4b',expected_total:42.1,outlook:'over',line:40.5,
  summary:'<script>bad()</script>',risks:['<img>'],stale:true,period:2,clock:'05:00',score:[30,35],age_seconds:12,duration_seconds:8});
assert.ok(html.includes('42.1')&&html.includes('ТБ')&&html.includes('Устаревший снимок'));
assert.ok(!html.includes('<script>')&&!html.includes('<img>'));
assert.ok(html.includes('Не меняет основной процент'));
console.log('Local AI UI escaping, stale state and disclosure: OK');
