// その他 › 疲れた：計測中に「疲れた」を押した記録の一覧とまとめ（2026-12-03 依頼者の決定 5）
// - 何分くらいで疲れるか（始めてからの分の中央値・平均）・やることごと・時刻ごと・記録の一覧（押しまちがいは消せる）
// - 記録だけで、制限・数え方・解放の判定には使わない
import { useState } from 'react'
import * as api from '../../api.js'
import { fmtMD } from '../../lib/format.js'
import { usePolling } from '../../lib/usePolling.js'
import { useAsyncAction } from '../../lib/useAsyncAction.js'
import { confirmDialog } from '../../lib/confirm.js'
import { Group, Note, Pill, Row, Segmented } from '../shared/parts.jsx'

const RANGES = [{ id: 7, label: '7日' }, { id: 30, label: '30日' }, { id: 90, label: '90日' }]
const SOURCE = { widget: '小窓', app: '集中モード' }

export default function FatiguePage({ showToast }) {
  const [days, setDays] = useState(30)
  const [data, setData] = useState(null)
  const [tick, setTick] = useState(0)
  const [run, busy] = useAsyncAction(showToast)
  usePolling((isAlive) => {
    api.getFatigue(days).then((d) => { if (isAlive()) setData(d) }).catch(() => { if (isAlive()) setData({ failed: true }) })
  }, 60000, [days, tick])

  const remove = async (m) => {
    if (!(await confirmDialog(`${fmtMD(m.date)} ${m.at} の「疲れた」を消しますか？`, { ok: '消す' }))) return
    const r = await run(() => api.deleteFatigue(m.id), '消しました')
    if (r.ok) setTick((x) => x + 1)
  }
  const maxHour = Math.max(1, ...(data?.by_hour ?? [0]))
  return (
    <div className="fatigue-page">
      <Segmented items={RANGES.map((r) => ({ id: r.id, label: r.label }))} value={days} onChange={setDays} label="期間" />
      {!data && <Note>読み込み中…</Note>}
      {data?.failed && <Note>読み込めませんでした</Note>}
      {data && !data.failed && (
        <>
          <Group title="まとめ" foot="小窓・集中モードで計測中に「疲れた」を押した記録です。記録だけで、制限や数え方には使いません。">
            <Row title="押した回数" right={`${data.count} 回`} />
            <Row title="始めてから疲れるまで（中央値）" right={data.median_elapsed != null ? `${data.median_elapsed}分` : '—'}
                 sub={data.avg_elapsed != null ? `平均 ${data.avg_elapsed}分` : null} />
          </Group>
          {data.by_task.length > 0 && (
            <Group title="やることごと">
              {data.by_task.slice(0, 12).map((x) => (
                <Row key={x.task} title={x.task} right={`${x.count} 回`}
                     sub={x.median_elapsed != null ? `始めてから 中央値 ${x.median_elapsed}分` : null} />
              ))}
            </Group>
          )}
          {data.count > 0 && (
            <Group title="時刻ごと">
              <div className="fatigue-hours" role="img" aria-label="時刻ごとの回数">
                {data.by_hour.map((c, h) => (
                  <span key={h} className="fatigue-hour" title={`${h}時台 ${c} 回`}>
                    <i style={{ height: `${Math.round((c / maxHour) * 100)}%` }} />
                    {h % 3 === 0 && <em>{h}</em>}
                  </span>
                ))}
              </div>
            </Group>
          )}
          <Group title="記録" aside={data.marks.length}>
            {data.marks.length === 0 ? <Row title="この期間の記録はありません" /> : data.marks.map((m) => (
              <Row key={m.id} title={`${fmtMD(m.date)} ${m.at}　${m.task || '（項目なし）'}`}
                   sub={[SOURCE[m.source] || '', `始めてから ${m.elapsed_min}分`, m.credited_min != null ? `数えた ${m.credited_min}分` : '',
                         m.sheet_task_id ? `シート ${m.sheet_task_id}` : ''].filter(Boolean).join('・')}
                   right={<Pill className="sm" tone="text" data-ux="fatigue.delete" disabled={busy} onClick={() => remove(m)}>消す</Pill>} />
            ))}
          </Group>
        </>
      )}
    </div>
  )
}
