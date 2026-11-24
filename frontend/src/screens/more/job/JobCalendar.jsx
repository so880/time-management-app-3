// 💼 就活カレンダー（月の表：就活の日程だけを色の点で。日付を押すと詳細）。月の表はカレンダータブと同じ部品（CalSoft の MonthGrid）
import { useEffect, useState } from 'react'
import * as api from '../../../api.js'
import { DAY_NAMES, fmtMDJa, parseYmd, ym } from '../../../lib/format.js'
import { useToday } from '../../../lib/useToday.js'
import { MonthGrid } from '../../calendar/CalSoft.jsx'
import { ChoiceBadge, fmtSpan } from './jobParts.jsx'

// 就活の日程の色の点（決定＝緑・それ以外の選考中＝青。3 件まで）
const jobMarks = (d) => {
  const jobs = d.jobs ?? []
  return {
    label: jobs.length ? `・就活 ${jobs.length}件` : '',
    dots: jobs.slice(0, 3).map((j) => ({ key: 'j' + j.id, color: j.status === '内定' ? 'var(--c-green)' : 'var(--tint)', faded: false })),
  }
}

export default function JobCalendar() {
  const todayStr = useToday()
  const [offset, setOffset] = useState(0)
  const [data, setData] = useState(null)
  const [sel, setSel] = useState(null)

  const base = parseYmd(todayStr)
  base.setDate(1)
  base.setMonth(base.getMonth() + offset)
  const month = ym(base)

  // 月を変えたら読み直す（裏の読み込みなので失敗は知らせない。前の月の返事があとから来ても使わない）
  useEffect(() => {
    let alive = true
    api.getLifeCalendar(month).then((d) => { if (alive) setData(d) }).catch(() => {})
    setSel(null)
    return () => { alive = false }
  }, [month])

  const days = data?.days ?? []
  const lead = days.length ? days[0].weekday : 0
  const selDay = days.find((d) => d.date === sel)

  return (
    <div>
      <div className="life-datenav">
        <button type="button" className="small" onClick={() => setOffset(offset - 1)}>‹ 前月</button>
        <div className="life-date">{base.getFullYear()}年{base.getMonth() + 1}月{offset === 0 ? '・今月' : ''}</div>
        <button type="button" className="small" onClick={() => setOffset(offset + 1)}>翌月 ›</button>
        {offset !== 0 && <button type="button" className="small" onClick={() => setOffset(0)}>今月へ</button>}
      </div>
      <MonthGrid days={days} lead={lead} sel={sel} onSelect={(d) => setSel(d === sel ? null : d)}
                 todayStr={todayStr} month={month} marks={jobMarks} />
      <div className="caption u-mt6">
        緑の点＝決定（内定した会社の日程）／ 青の点＝予定（それ以外の選考中）
      </div>
      {selDay && (
        <div className="job-card u-mt12">
          <div className="caption">
            {fmtMDJa(sel)}（{DAY_NAMES[selDay.weekday]}）の就活日程
          </div>
          {(selDay.jobs ?? []).length === 0 && <div className="caption">この日の就活日程はありません。</div>}
          {(selDay.jobs ?? []).map((j) => (
            <div key={'j' + j.id} className="job-event-row">
              <span>
                {j.company || '（就活予定）'} {j.label}｜{fmtSpan(j)} <ChoiceBadge choice={j.choice} />
              </span>
              <span className={'job-pri p' + (j.priority ?? 2)}>優先{j.priorityLabel}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
