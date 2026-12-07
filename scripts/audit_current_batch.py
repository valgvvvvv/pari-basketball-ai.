"""Read-only detailed audit of the bounded current batch; no automatic clearing."""
import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import signal_audit_buffer as buffer
import signal_review

checkpoint=Path(sys.argv[1]);out=Path(sys.argv[2]);out.mkdir(parents=True,exist_ok=True)
with gzip.open(checkpoint,'rt',encoding='utf-8') as f:state=json.load(f)
batch=state.get('audit_batch')or{}
if len(batch.get('events',{}))!=10:raise SystemExit('Ten-event batch not selected')
buffer.import_state(batch)
rows=[r for r in state['rows'] if r['payload']['event'] in batch['events']]
if any(signal_review.verified_state(r) not in ('won','lost','push') for r in rows):raise SystemExit('Unconfirmed outcomes: keep batch')
rows.sort(key=lambda r:(r['sent_at'],r['id']))
first={}
for row in rows:first.setdefault(signal_review.opportunity(row),row)
summary=signal_review.summarize(rows)
lines=['# Аудит текущей десятки', '',f'Партия: {batch["generation"]}. Событий: 10. Записей сигналов: {len(rows)}. Первых решений по цели: {len(first)}.',
    'Исходы относятся к сохранённым линиям и целям. Подтверждённая четверть не означает подтверждённый финал всего матча.',
    'Обновления одного события зависимы; проходимость не является прибылью или независимой калибровкой.',
    '', '| Матч | Первые решения: выигрыш / проигрыш / возврат | Снимки | Охват |', '|---|---:|---:|---|']
trajectory=[]
for identity,item in batch['events'].items():
    event_rows=[r for r in rows if r['payload']['event']==identity]
    initials=[r for r in first.values() if r['payload']['event']==identity]
    counts=Counter(signal_review.verified_state(r) for r in initials)
    snapshots=list(buffer.iter_snapshots(identity))
    lines.append(f'| {event_rows[0]["payload"]["teams"]} | {counts["won"]} / {counts["lost"]} / {counts["push"]} | {len(snapshots)} | '+('Неполный: достигнут лимит' if item.get('capture_limited') else 'Сохранённые полученные снимки')+' |')
    for snapshot in snapshots:
        e=snapshot['event'];quality=e.get('statistics_quality')or{}
        trajectory.append({'event':identity,'received_at':snapshot['received_at'],'period':e.get('period'),'clock':e.get('clock'),'score':json.dumps(e.get('score')),
            'period_scores':json.dumps(e.get('period_scores')),'available_metrics':','.join(quality.get('calculation_metrics')or[]),
            'history_teams':len((e.get('team_history')or{}).get('teams')or[])})
lines+=['','## Каждая исходная линия','','| Матч | Цель | Направление | Линия | Оценка модели | Итог цели | Исход | Запас | Основание |','|---|---|---|---:|---:|---:|---|---:|---|']
for row in rows:
    p=row['payload'];s=p['signal'];r=row['result'];margin=(r['total']-s['line'])*(1 if s['direction']=='ТБ' else -1)
    lines.append(f'| {p["teams"]} | {s["target"]} {s.get("period","")} | {s["direction"]} | {s["line"]} | {100*s.get("probability",0):.1f}% | {r["total"]} | {signal_review.verified_state(row)} | {margin:+g} | {r.get("evidence",{}).get("basis")} |')
lines+=['','## Подтверждённые ограничения и работа над ошибками','',
    '1. Общий анализ ранее не использовал прошлые игры в числовом расчёте; исторический вариант теперь получает проверяемые турнир/сезон/формат и отдельную запись прогноза. Его преимущество не доказано.',
    '2. Готовность четвертной статистики ошибочно определялась по матчевым полям; области разделены.',
    '3. В первые три минуты основная экстраполяция полного матча слишком чувствительна к старту; она не выдаётся как устойчивый игровой прогноз.',
    '4. Завершение прогнозных целей смешивалось с финалом всего матча; теперь это разные счётчики.',
    '5. Официальный финал PARI SSIS не использовался при исчезновении события из LIVE. Добавлена проверка по сохранённому eventIid, участникам, времени старта, кодам результата и арифметике периодов.',
    f"6. Лимит снимков достигнут у {sum(bool(x.get('capture_limited')) for x in batch['events'].values())} из 10 событий. Дельта-формат хранит изменения без повторения постоянного контекста. Отсутствие ограничения буфера не подтверждает полноту данных самого источника.",
    'Причинные объяснения каждого исхода владениями, фолами или реализацией допустимы только при наличии соответствующего подтверждённого протокола. В этой партии такие данные неполны; финальный счёт сам по себе механизм не доказывает.',
    '', '## Сводка первых решений', '',json.dumps(summary['first_opportunities'],ensure_ascii=False),
    '', 'Рост точности после исправлений на новых независимых матчах ещё не установлен.']
report=out/'report.md';report.write_text('\n'.join(lines)+'\n',encoding='utf-8')
with (out/'trajectory.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.DictWriter(f,fieldnames=trajectory[0].keys());w.writeheader();w.writerows(trajectory)
(out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'generation':batch['generation'],'events':10,'receipts':len(rows),'first':summary['first_opportunities'],'report':str(report),'sha256':hashlib.sha256(report.read_bytes()).hexdigest()},ensure_ascii=True))
