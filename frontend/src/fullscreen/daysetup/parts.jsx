// 「やることを決める」画面の部品。見た目は styles/day-setup.css（.dsx の下）
import { useEffect, useState } from 'react'
import * as api from '../../api.js'
import { fmtMD, hmOf, parseYmd, weekdayJa } from '../../lib/format.js'
import { dueLabel, isForced, workState, workWhen } from '../../lib/daySetup.js'
import { isPlan, normalizeDayItems } from '../../lib/schedule.js'
import { IconCheck, IconChevronDown, IconPlus, IconXmark } from '../../screens/home/icons.jsx'

const NEW_TAG = '__new__'

// 'YYYY-MM-DD' → 「11月9日（月）」
export const fmtDayJa = (s) => {
  const d = parseYmd(s)
  return `${d.getMonth() + 1}月${d.getDate()}日（${weekdayJa(d)}）`
}

/* 見出し（画面の目的を1行で） */
export function SetupHead({ today }) {
  return (
    <header className="dsx-head">
      <div className="dsx-head-t">
        <h1 className="dsx-title">やることを決める</h1>
        <span className="dsx-date">{fmtDayJa(today)}</span>
      </div>
      <p className="dsx-lead">今日の必須を決めて始めます。決めた必須と今日の習慣が、制限を解除する条件になります。</p>
    </header>
  )
}

/* まとまり（カード）：見出し＋1行の説明 */
export function Card({ id, title, desc, count, tone = '', actions, children, className = '' }) {
  const hid = `dsx-h-${id}`
  return (
    <section className={`dsx-card ${tone ? 'tone-' + tone : ''} ${className}`} aria-labelledby={hid}>
      <header className="dsx-card-h">
        <div className="dsx-card-ht">
          <h2 id={hid} className="dsx-card-title">
            {title}
            {count != null && <span className="dsx-count">{count}</span>}
          </h2>
          {desc && <p className="dsx-desc">{desc}</p>}
        </div>
        {actions && <div className="dsx-card-acts">{actions}</div>}
      </header>
      {children}
    </section>
  )
}

/* オン・オフのスイッチ（チェックボックスに role=switch） */
export function Switch({ checked, onChange, disabled, label }) {
  return (
    <label className={'dsx-switch' + (disabled ? ' is-disabled' : '')}>
      <input type="checkbox" role="switch" checked={checked} disabled={disabled} aria-label={label}
             onChange={(e) => onChange(e.target.checked)} />
      <span className="dsx-switch-track" aria-hidden="true"><span className="dsx-switch-knob" /></span>
    </label>
  )
}

function DueChip({ due, today, hot }) {
  if (!due) return null
  return <span className={'dsx-chip' + (hot ? ' is-hot' : '')}>{dueLabel(due, today)}</span>
}

const srcText = (row) => (row.source === 'past_must' ? `${fmtMD(row.from_date)} の残り`
  : row.source === 'today' ? '登録済み'
  : row.source === 'new' ? '新規'
  : '')

/* 1件（必須・締切が近いもの・必須にしないもの） */
export function SetupRow({ row, tags, today, tomorrow, onChange, onRemove, onDone }) {
  const [typing, setTyping] = useState(false)   // 新しいタグを記入中
  const [draft, setDraft] = useState('')
  const forced = isForced(row, tomorrow)
  const isMust = forced || !!row.must
  const tagKnown = tags.some((t) => t.name === row.tag)
  const name = row.title || '新しい行'

  const commitTag = () => {
    const v = draft.trim()
    if (v) onChange({ ...row, tag: v })
    setTyping(false)
    setDraft('')
  }

  return (
    <li className={'dsx-row' + (isMust ? ' is-must' : '') + (forced ? ' is-forced' : '')}>
      {forced
        ? <span className="dsx-fixed" title="締切が近いため必須（外せません）">必須</span>
        : <Switch checked={isMust} label={`「${name}」を今日の必須にする`}
                  onChange={(v) => onChange({ ...row, must: v })} />}
      <div className="dsx-row-main">
        {row.notion ? (
          <span className="dsx-row-name">{row.title}</span>
        ) : (
          <input type="text" className="dsx-name-input" value={row.title} aria-label="やることの名前"
                 placeholder="やること（例：ESを提出する）"
                 onChange={(e) => onChange({ ...row, title: e.target.value })} />
        )}
        <div className="dsx-row-meta">
          {row.notion && <span className="dsx-chip is-notion" title="Notion の項目（名前・締切・タグは Notion で変えます）">Notion</span>}
          {srcText(row) && <span className="dsx-meta-text">{srcText(row)}</span>}
          {row.notion ? (
            row.tag && <span className="dsx-meta-text">{row.tag}</span>
          ) : typing ? (
            <input type="text" className="dsx-tag-input" value={draft} autoFocus aria-label="新しいタグ名"
                   placeholder="新しいタグ名" onChange={(e) => setDraft(e.target.value)} onBlur={commitTag}
                   onKeyDown={(e) => {
                     if (e.key === 'Enter') { e.preventDefault(); commitTag() }
                     if (e.key === 'Escape') { setTyping(false); setDraft('') }
                   }} />
          ) : (
            <select className="dsx-tag" value={row.tag || ''} aria-label="タグ"
                    onChange={(e) => {
                      if (e.target.value === NEW_TAG) { setTyping(true); return }
                      onChange({ ...row, tag: e.target.value })
                    }}>
              <option value="">タグなし</option>
              {tags.map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
              {row.tag && !tagKnown && <option value={row.tag}>{row.tag}</option>}
              <option value={NEW_TAG}>新しいタグを記入…</option>
            </select>
          )}
          {!row.notion && (
            <input type="date" className="dsx-due" value={row.due || ''} aria-label="締切（任意）"
                   onChange={(e) => onChange({ ...row, due: e.target.value })} />
          )}
          <DueChip due={row.due} today={today} hot={forced} />
          {!forced && row.due && !row.must && <span className="dsx-meta-text">ルーレット項目として残す</span>}
        </div>
      </div>
      <div className="dsx-row-acts">
        {onDone && (
          <button type="button" className="dsx-btn-text" onClick={onDone}
                  title="もう終わっている（完了として記録し、明日からは出さない）">
            <IconCheck />終わった
          </button>
        )}
        <button type="button" className="dsx-btn-icon" onClick={onRemove}
                aria-label={onDone ? `「${name}」を今日はやらない` : `「${name}」の行を外す`}
                title={onDone ? '今日はやらない（未完了のままなので、明日また表示されます）' : 'この行を外す'}>
          <IconXmark />
        </button>
      </div>
    </li>
  )
}

/* Notion の作業予定の1件（スイッチで必須に入れる） */
export function WorkRow({ w, rows, today, tomorrow, onToggle }) {
  const { on, forced } = workState(rows, w, tomorrow)
  return (
    <li className={'dsx-row dsx-work' + (on ? ' is-must' : '')}>
      {forced
        ? <span className="dsx-fixed" title="締切が近いため必須（外せません）">必須</span>
        : <Switch checked={on} label={`「${w.title}」を今日の必須にする`} onChange={(v) => onToggle(w, v)} />}
      <div className="dsx-row-main">
        <span className="dsx-row-name">{w.title}</span>
        <div className="dsx-row-meta">
          <span className="dsx-chip is-notion">作業予定 {workWhen(w, fmtMD)}</span>
          {w.tag && <span className="dsx-meta-text">{w.tag}</span>}
          <DueChip due={w.due} today={today} hot={forced} />
        </div>
      </div>
    </li>
  )
}

/* 一覧（行が無いときの文） */
export function RowList({ count, empty, children }) {
  return count > 0 ? <ul className="dsx-list">{children}</ul> : <p className="dsx-empty">{empty}</p>
}

/* 行を足す・まとめて貼り付け */
export function AddControls({ onAdd, onPaste }) {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const add = () => {
    const lines = text.split('\n').map((s) => s.trim()).filter(Boolean)
    if (lines.length === 0) return
    onPaste(lines)
    setText('')
    setOpen(false)
  }
  return (
    <div className="dsx-add">
      <div className="dsx-add-btns">
        <button type="button" className="dsx-btn-text" onClick={onAdd}><IconPlus />1件追加</button>
        <button type="button" className="dsx-btn-text" aria-expanded={open} onClick={() => setOpen(!open)}>
          まとめて貼り付け（1行1件）
        </button>
      </div>
      {open && (
        <div className="dsx-paste">
          <textarea value={text} aria-label="まとめて貼り付け（1行1件）" spellCheck={false}
                    placeholder={'例）\nESを提出する\n履修登録を済ませる'} onChange={(e) => setText(e.target.value)} />
          <div className="dsx-add-btns">
            <button type="button" className="dsx-btn-tinted" onClick={add}>行に追加する</button>
            <span className="dsx-meta-text">追加したあと、タグ・締切を1件ずつ付けられます</span>
          </div>
        </div>
      )}
    </div>
  )
}

/* 「終わった」にしたもの（確定で完了として記録） */
export function DoneList({ rows, onUndo }) {
  if (rows.length === 0) return null
  return (
    <div className="dsx-done">
      <p className="dsx-desc">終わったことにするもの（「今日を始める」で完了として記録し、明日からは出しません）</p>
      <ul className="dsx-list">
        {rows.map((r) => (
          <li key={r.key} className="dsx-row is-done">
            <span className="dsx-done-mark" aria-hidden="true"><IconCheck /></span>
            <div className="dsx-row-main"><span className="dsx-row-name">{r.title}</span></div>
            <button type="button" className="dsx-btn-text" onClick={() => onUndo(r)}>元に戻す</button>
          </li>
        ))}
      </ul>
    </div>
  )
}

/* 開閉できるまとまり（必須にしないもの・習慣など） */
export function Disclosure({ id, title, summary, defaultOpen = false, children }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className={'dsx-disc' + (open ? ' is-open' : '')}>
      <button type="button" className="dsx-disc-h" aria-expanded={open} aria-controls={`dsx-disc-${id}`}
              onClick={() => setOpen(!open)}>
        <span className="dsx-disc-title">{title}</span>
        {summary && <span className="dsx-meta-text">{summary}</span>}
        <IconChevronDown className="dsx-disc-chev" />
      </button>
      {open && <div id={`dsx-disc-${id}`} className="dsx-disc-body">{children}</div>}
    </div>
  )
}

/* ---- 今日の予定（時間割・単発の予定・Google・Notion。読むだけ） ---- */
const AGENDA_KIND = {
  schedule: { cls: 'k-fixed', label: '時間割' },
  habit: { cls: 'k-habit', label: '習慣' },
  event: { cls: 'k-event', label: '予定' },
  google: { cls: 'k-event', label: 'Google' },
  notion: { cls: 'k-notion', label: 'Notion' },
  work: { cls: 'k-notion', label: '作業予定' },
}

export function agendaItems(day) {
  return normalizeDayItems(day)
    .filter((it) => !it.cancelled && it.category !== '睡眠'
      && (isPlan(it) || ((it.kind === 'google' || it.kind === 'notion') && it.end === '終日')))
    .map((it) => {
      const k = it.kind === 'schedule' && it.category === '習慣' ? 'habit'
        : it.kind === 'notion' && it.origin === 'work' ? 'work' : it.kind
      return { ...it, k: AGENDA_KIND[k] ? k : 'event' }
    })
}

// 今日の予定を読む（/api/life/day。読めなくても画面は使える）
export function useTodayAgenda(today) {
  const [state, setState] = useState({ items: null, error: false })
  useEffect(() => {
    let alive = true
    api.getLifeDay(today)
      .then((d) => { if (alive) setState({ items: agendaItems(d), error: false }) })
      .catch(() => { if (alive) setState({ items: [], error: true }) })
    return () => { alive = false }
  }, [today])
  return state
}

export function Agenda({ agenda }) {
  const now = hmOf()
  if (agenda.items === null) return <p className="dsx-empty">読み込み中…</p>
  if (agenda.error) return <p className="dsx-empty">予定を読み込めませんでした</p>
  if (agenda.items.length === 0) return <p className="dsx-empty">今日の予定はありません</p>
  return (
    <ol className="dsx-agenda">
      {agenda.items.map((it, i) => {
        const allday = it.end === '終日'
        const past = !allday && it.end && it.start <= it.end && it.end <= now
        const current = !allday && it.start && it.start <= now && now < it.end
        const kind = AGENDA_KIND[it.k]
        return (
          <li key={`${it.kind}-${it.id ?? i}`}
              className={`dsx-ag ${kind.cls}` + (past ? ' is-past' : '') + (current ? ' is-now' : '')}>
            <span className="dsx-ag-time">{allday ? '終日' : `${it.start}〜${it.end}`}</span>
            <span className="dsx-ag-title">{it.title}</span>
            <span className="dsx-ag-kind">{current ? 'いま' : kind.label}</span>
          </li>
        )
      })}
    </ol>
  )
}

/* 習慣（タイマーで自動完了）・週単位：見るだけの短い一覧 */
export function HabitList({ habits }) {
  if (habits.length === 0) return <p className="dsx-empty">今日の習慣はありません</p>
  return (
    <ul className="dsx-mini">
      {habits.map((h) => (
        <li key={h.id}>
          <span className="dsx-mini-t">{h.title}</span>
          <span className="dsx-mini-s">{h.start ? `${h.start}${h.end ? `〜${h.end}` : ''}` : '時間帯なし'}</span>
        </li>
      ))}
    </ul>
  )
}

export function PeriodicList({ periodic }) {
  if (periodic.length === 0) return <p className="dsx-empty">ありません</p>
  return (
    <ul className="dsx-mini">
      {periodic.map((p) => (
        <li key={p.id}>
          <span className="dsx-mini-t">{p.title}</span>
          {p.due && <span className="dsx-chip is-soon">そろそろ</span>}
          <span className="dsx-mini-s">{p.everyDays > 0 ? `${p.everyDays}日ごと` : '不定期'}</span>
        </li>
      ))}
    </ul>
  )
}

/* 下に固定する「今日を始める」 */
export function StartBar({ nMust, nRoulette, nDone, busy, onSubmit }) {
  return (
    <footer className="dsx-foot">
      <div className="dsx-foot-in">
        <p className="dsx-foot-sum">
          <span>必須 <strong>{nMust}</strong> 件</span>
          <span>ルーレット項目 <strong>{nRoulette}</strong> 件</span>
          {nDone > 0 && <span>完了にする <strong>{nDone}</strong> 件</span>}
          <span className="dsx-foot-note">空のままでも始められます。あとから「その他 › 制限の設定」「その他 › ルーレット項目」で変えられます</span>
        </p>
        <button type="button" className="dsx-go" onClick={onSubmit} disabled={busy}>
          今日を始める（必須 {nMust} 件）
        </button>
      </div>
    </footer>
  )
}
