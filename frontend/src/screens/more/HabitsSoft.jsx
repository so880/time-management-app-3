// 「その他 › 習慣」の見せ方。データと操作は HabitPanel.jsx の ctx をそのまま使う
// - 最初に見えるのは「名前・時間・曜日」と今日の完了だけ。行の右の「詳しく」で、その行の下に
//   最小単位・達成率・完了時刻の履歴・削除が開く（どのボタンが何を開くかが分かるように、開いた中身は行に付けて出す）
// - 追加はシート、通知の設定は下の小さなまとまり
import { useRef, useState } from 'react'
import { fmtMD } from '../../lib/format.js'
import { rateTone } from '../../lib/rate.js'
import { Capsule, Group, Note, Pill, Row, SoftSheet } from '../shared/parts.jsx'

// 達成率の色の名前（CSS の .hbs-rate.green など）。境目は lib/rate.js（ホームの消化率と同じ）
const TONE_CLASS = { ok: 'green', mid: 'orange', low: 'low', '': '' }
import { IconChevronDown, IconPlus, IconTrash } from '../shared/icons.jsx'

function daysText(wds, DAY_NAMES) {
  if (wds.length === 7) return '毎日'
  if (wds.length === 5 && [0, 1, 2, 3, 4].every((d) => wds.includes(d))) return '平日'
  if (wds.length === 2 && wds.includes(5) && wds.includes(6)) return '土日'
  return [...wds].sort((a, b) => a - b).map((w) => DAY_NAMES[w]).join('')
}
function timeText(h) {
  const ts = [...new Set(Object.values(h.times))].map((t) => (t === '〜' || !t ? '自由枠' : t.replace('〜', '–')))
  return ts.join(' / ')
}

function Rate({ label, rate }) {
  const r = rate?.rate
  const tone = TONE_CLASS[rateTone(r)]
  return (
    <div className={'hbs-rate ' + tone}>
      <span className="hbs-rate-l">{label}</span>
      <span className="hbs-rate-track"><span style={{ width: `${r ?? 0}%` }} /></span>
      <span className="hbs-rate-v sft-num">{r == null ? '—' : `${r}%`}<em>{r == null ? '' : `${rate.done}/${rate.expected}日`}</em></span>
    </div>
  )
}

export default function HabitsSoft({ ctx }) {
  const { habits, history, todays, form, setForm, toggleWd, add, notifyOn, silent, toggleNotify, saveSetting,
    removeHabit, saveMinAction, fmtDiff, DAY_NAMES } = ctx
  const [openId, setOpenId] = useState(null)
  const [adding, setAdding] = useState(false)
  const addRef = useRef(null)
  // 完了＝タイマーで規定時間以上（level full）。着手（min）は完了に数えない
  const isFull = (h) => h.checkedToday && h.level !== 'min'
  const isStarted = (h) => h.checkedToday && h.level === 'min'
  const done = todays.filter(isFull).length
  const started = todays.filter(isStarted).length

  return (
    <div className="hbs">
      <div className="hbs-main">
      <div className="hbs-top">
        <p className="hbs-today">今日 <b className="sft-num">{done}</b><span>/{todays.length} 完了{started > 0 ? `・着手 ${started}` : ''}</span></p>
        <Pill btnRef={addRef} tone="tint" icon={<IconPlus />} onClick={() => setAdding(true)}>習慣を追加</Pill>
      </div>

      <Group title={`習慣（${habits.length}件）`}>
        {habits.length === 0 && <Row title="まだ習慣がありません" sub="「習慣を追加」から登録すると、時間割・カレンダー・ホーム・通知の対象になります" />}
        {habits.map((h) => {
          const key = h.id ?? h.title
          const open = openId === key
          const hist = history[h.title] ?? []
          return (
            <div key={key} className={'hbs-item' + (open ? ' open' : '')}>
              <Row className="hbs-row"
                   lead={<span className={'hbs-dot' + (isFull(h) ? ' done' : isStarted(h) ? ' started' : h.dueToday ? ' due' : '')}
                               title={isFull(h) ? '今日は完了' : isStarted(h) ? '今日は着手（今日の計測の合計が規定時間に達すると完了）' : h.dueToday ? '今日やる' : '今日はなし'} />}
                   title={<>{h.title}{h.record_only && <Capsule>記録のみ</Capsule>}</>}
                   sub={`${daysText(h.weekdays, DAY_NAMES)}・${timeText(h)}`}
                   right={
                     <button type="button" className="hbs-more" aria-expanded={open} aria-controls={`hbs-${key}`}
                             onClick={() => setOpenId(open ? null : key)}>
                       <span className="sft-num">7日 {h.rate7?.rate ?? '—'}%</span>詳しく<IconChevronDown />
                     </button>
                   } />
              {open && (
                <div id={`hbs-${key}`} className="hbs-detail">
                  <label className="hbs-field">
                    <span>最小単位</span>
                    <input type="text" defaultValue={h.minAction || ''} placeholder="例：問題を1問だけ解く（5分）"
                           onBlur={(e) => saveMinAction(h, e.target.value)} />
                  </label>
                  <div className="hbs-rates">
                    <Rate label="7日" rate={h.rate7} />
                    <Rate label="30日" rate={h.rate30} />
                  </div>
                  {hist.length > 0 && (
                    <details className="hbs-hist">
                      <summary>完了時刻の履歴（直近14日）</summary>
                      <ul>
                        {hist.slice(0, 14).map((r) => (
                          <li key={r.date}>
                            <span className="sft-num">{fmtMD(r.date, true)}</span>
                            {r.at ? `${r.at} に完了` : '完了（時刻の記録なし）'}
                            {r.planned && <em>予定 {r.planned}{r.diffMin != null ? `・${fmtDiff(r.diffMin)}` : ''}</em>}
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
                  <Pill tone="danger" className="sm" icon={<IconTrash />} onClick={() => removeHabit(h)}>この習慣を削除</Pill>
                </div>
              )}
            </div>
          )
        })}
      </Group>
      </div>

      <aside className="hbs-side">
      <Note className="hbs-rule">完了は自己申告ではなく、タイマーで計測した時間のうちカメラで席にいた時間（在席判定がオンのとき。画角外の習慣はタイマーの時間）が、時間帯の長さに達したときだけです。</Note>
      <Group title="通知" foot={silent ? 'マナーモード中：通知は出ません' : null}>
        <Row title="開始5分前と開始時刻に通知" right={<input type="checkbox" aria-label="通知" checked={notifyOn} onChange={(e) => toggleNotify(e.target.checked)} />} />
        <Row title="マナーモード" sub="オンの間は通知を出しません（設定は消えません）"
             right={<input type="checkbox" aria-label="マナーモード" checked={silent} onChange={(e) => saveSetting({ habit_silent: e.target.checked })} />} />
      </Group>
      </aside>

      <SoftSheet open={adding} onClose={() => setAdding(false)} originRef={addRef} title="習慣を追加">
        <Note>時間割（習慣）として登録され、タイムライン・カレンダー・ホームに出ます。</Note>
        <form className="hbs-form" onSubmit={(e) => { add(e); setAdding(false) }}>
          <input type="text" value={form.title} placeholder="習慣の名前（例：筋トレ）" aria-label="習慣の名前"
                 onChange={(e) => setForm({ ...form, title: e.target.value })} />
          <div className="hbs-times">
            <input type="time" value={form.start} aria-label="開始" onChange={(e) => setForm({ ...form, start: e.target.value })} />
            <span>〜</span>
            <input type="time" value={form.end} aria-label="終了" onChange={(e) => setForm({ ...form, end: e.target.value })} />
          </div>
          <div className="hbs-wds" role="group" aria-label="曜日">
            {DAY_NAMES.map((dn, wd) => (
              <button key={dn} type="button" className={'hbs-wd' + (form.weekdays.includes(wd) ? ' on' : '')}
                      aria-pressed={form.weekdays.includes(wd)} onClick={() => toggleWd(wd)}>{dn}</button>
            ))}
          </div>
          <button type="submit" className="sft-pill solid">登録</button>
        </form>
      </SoftSheet>
    </div>
  )
}
