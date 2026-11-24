// 「カレンダー」タブ。データと操作は CalendarMonth.jsx の ctx をそのまま使い、見せ方をここで決める
// 大事な予定の月：左に小さな月（大事な予定の種類だけ色の点）、右に選んだ日の大事な予定。選んだ丸は日から日へばねで滑る
// 週間コピー・Google 連携は見出しの「…」
//   今日の細かい予定は「今日」タブにあるので出さない。習慣・朝夕の決まった予定・大学の授業は数えない
//   その日のすべての予定・追加・振替は「この日の詳細」を開いたときだけ
import { useEffect, useRef, useState } from 'react'
import { daysBetween, DAY_NAMES, fmtMD, fmtMDJa, relDayLabel } from '../../lib/format.js'
import { EVENT_CATEGORIES } from '../../lib/categories.js'
import { normalizeDayItems } from '../../lib/schedule.js'
import EventForm from '../shared/EventForm.jsx'
import GcalSection from './GcalSection.jsx'
import { Capsule, Group, LargeTitle, Menu, Note, Pill, RoundBtn, Row, SoftPage, SoftSheet, useMedia, WIDE } from '../shared/parts.jsx'
import { IMP, importantOf, pickDefault, useMeetPattern } from '../shared/important.js'
import { IconCalendar, IconChevronLeft, IconChevronRight, IconCloud, IconCopy, IconPlus, IconTimeline, IconTrash } from '../shared/icons.jsx'

// 期限と就活の行の印の色
const KIND = {
  asg: { label: '期限', color: 'var(--c-orange)' },
  job: { label: '就活', color: 'var(--tint)' },
}
// 選んだ日のすべての予定の行の補足に出す種類の名前（今日タブの名前と違うのは勉強アプリの記録だけ）
const agendaLabel = (it) => (it.kind === 'study' ? '勉強' : it.label)

function Check({ checked, onChange, label }) {
  return <input type="checkbox" className="sft-check" checked={!!checked} onChange={onChange} aria-label={label} />
}

// 選んだ日の予定（時間割・予定・Google・実績・勉強を時刻順に）＋期限・就活＋日程の振替（「この日の詳細」を開いたとき）
function DayAgenda({ ctx, addRef, onAdd }) {
  const { sel, selDay, selDetail, setOverride, toggleEventDone, deleteEvent, onOpenDay } = ctx
  if (!selDay) return <Note className="csf-hint">日付を押すと、その日の予定・期限・就活日程をここに表示します。</Note>
  const items = selDetail ? normalizeDayItems(selDetail) : []
  const ovValue = selDay.override ? (selDay.override.mode === 'holiday' ? 'holiday' : `wd${selDay.override.weekday}`) : 'normal'
  return (
    <div key={sel} className="csf-agenda embedded">
      <div className="csf-ag-acts">
        <Pill btnRef={addRef} tone="tint" icon={<IconPlus />} onClick={onAdd}>予定を追加</Pill>
        <Pill icon={<IconTimeline />} onClick={() => onOpenDay(sel)}>この日のタイムライン</Pill>
      </div>
      {!selDetail && <Note>読み込み中…</Note>}
      {selDetail && items.length === 0 && <Note className="csf-empty">この日の予定・記録はまだありません。</Note>}
      {items.length > 0 && (
        <Group>
          {items.map((it) => (
            <Row key={it.kind + it.id} className={'csf-item' + (it.cancelled ? ' is-cancel' : '') + ((it.kind === 'event' || it.kind === 'notion') && it.done ? ' is-done' : '')}
                 lead={<span className="csf-time">{it.start || '終日'}<span>{it.start ? it.end : ''}</span></span>}
                 title={it.title}
                 sub={[agendaLabel(it), it.kind === 'notion' ? it.notionKind : '', it.room,
                   it.kind === 'google' ? it.location : '', it.note, it.cancelled ? '休講' : ''].filter(Boolean).join('・')}
                 right={it.kind === 'event' && <>
                   <Check checked={it.done} label={`${it.title} を完了`} onChange={(e) => toggleEventDone(it, e.target.checked)} />
                   <RoundBtn size="sm" tone="ghost" icon={<IconTrash />} label={`「${it.title}」を削除`} onClick={() => deleteEvent(it)} />
                 </>} />
          ))}
        </Group>
      )}
      {(selDay.assignments.length > 0 || (selDay.jobs ?? []).length > 0) && (
        <Group title="期限と就活">
          {selDay.assignments.map((a) => (
            <Row key={a.id} lead={<span className="csf-dot" style={{ '--k': KIND.asg.color }} />} title={a.title}
                 sub={a.category} right={a.done ? <Capsule tone="green">完了</Capsule> : `進捗 ${a.progress}%`} />
          ))}
          {(selDay.jobs ?? []).map((j) => (
            <Row key={'j' + j.id} lead={<span className="csf-dot" style={{ '--k': KIND.job.color }} />} title={`${j.company} ${j.label}`}
                 right={`優先${j.priorityLabel}${j.start ? `・${j.start}〜${j.end}` : ''}`} />
          ))}
        </Group>
      )}
      <Group foot="祝日・臨時休講・振替授業の日に。Google カレンダーは「今すぐ同期」で反映されます。">
        <Row title="この日の日程" right={
          <select aria-label="この日の日程" value={ovValue}
                  onChange={(e) => {
                    const v = e.target.value
                    if (v === 'normal') setOverride('clear')
                    else if (v === 'holiday') setOverride('holiday')
                    else setOverride('weekday', parseInt(v.slice(2), 10))
                  }}>
            <option value="normal">カレンダーどおり{selDay.is_holiday ? '（祝日＝休み扱い）' : ''}</option>
            <option value="holiday">休み扱い（授業なし）</option>
            {DAY_NAMES.map((dn, i) => <option key={dn} value={`wd${i}`}>{dn}曜日の日程にする</option>)}
          </select>
        } />
      </Group>
    </div>
  )
}

// 月が変わったら、進んだ向きから表が滑って入る
function useSlideDir(key) {
  const [prev, setPrev] = useState(key)
  const [dir, setDir] = useState('')
  if (key !== prev) {
    setPrev(key)
    setDir(key > prev ? ' from-right' : ' from-left')
  }
  return dir
}

// 大事な予定の種類だけの色の点（カレンダータブの月の表）
function importantMarks(d, reMeet) {
  const imp = importantOf(d, reMeet)
  const types = Object.keys(IMP).filter((t) => imp.some((x) => x.type === t))
  return {
    label: imp.length ? `・${types.map((t) => IMP[t].label).join('・')}` : '',
    dots: types.map((t) => ({ key: t, color: IMP[t].color, faded: imp.filter((x) => x.type === t).every((x) => x.done) })),
  }
}

// 月の表（日ごとに色の点）。marks(d, reMeet) → { label（読み上げに足す文）, dots: [{ key, color, faded }] }
// カレンダータブ（大事な予定）と 就活 › カレンダー（就活の日程）で使う
export function MonthGrid({ days, lead, sel, onSelect, todayStr, month, marks = importantMarks }) {
  const dir = useSlideDir(month)
  const reMeet = useMeetPattern()
  const rows = Math.ceil((lead + days.length) / 7) || 5
  const selIdx = days.findIndex((d) => d.date === sel)
  const pos = selIdx >= 0 ? lead + selIdx : -1
  return (
    <div className="csf-month compact">
      <div className="csf-wk" aria-hidden="true">
        {DAY_NAMES.map((dn, i) => <span key={dn} className={i === 5 ? 'sat' : i === 6 ? 'sun' : ''}>{dn}</span>)}
      </div>
      <div key={month} className={'csf-grid' + dir} style={{ '--rows': rows }}>
        {pos >= 0 && (
          <span className="csf-sel" aria-hidden="true" style={{ '--c': pos % 7, '--r': Math.floor(pos / 7) }} />
        )}
        {Array.from({ length: lead }, (_, i) => <span key={'b' + i} className="csf-cell blank" />)}
        {days.map((d) => {
          const n = parseInt(d.date.slice(8), 10)
          const red = d.weekday === 6 || d.is_holiday
          const mk = marks(d, reMeet)
          return (
            <button key={d.date} type="button"
                    className={'csf-cell' + (d.date === todayStr ? ' today' : '') + (d.date === sel ? ' sel' : '')
                      + (red ? ' sun' : d.weekday === 5 ? ' sat' : '')}
                    aria-pressed={d.date === sel}
                    aria-label={`${n}日${d.holiday_name ? ' ' + d.holiday_name : ''}${mk.label}`}
                    onClick={() => onSelect(d.date)}>
              <span className="csf-in">
              <span className="csf-num">{n}</span>
              <span className="csf-dots" aria-hidden="true">
                {mk.dots.map((x) => <span key={x.key} className={'csf-dot' + (x.faded ? ' faded' : '')} style={{ '--k': x.color }} />)}
              </span>
              </span>
            </button>
          )
        })}
      </div>
    </div>
  )
}

function useCalSheets(ctx) {
  const { sel, showToast, addEvent, settings, onSettingsChange, reload } = ctx
  const addRef = useRef(null)
  const menuRef = useRef(null)
  const [adding, setAdding] = useState(false)
  const [gcal, setGcal] = useState(false)
  const label = sel ? `${fmtMDJa(sel)}に予定を追加` : '予定を追加'
  const sheets = (
    <>
      <SoftSheet open={adding && !!sel} onClose={() => setAdding(false)} originRef={addRef} title={label}>
        <Note>カテゴリも選べます。削除は予定の行の右から。</Note>
        {sel && (
          <EventForm key={sel} date={sel} categories={EVENT_CATEGORIES} showToast={showToast}
                     titlePlaceholder="予定の名前（例：バイト・美容院）"
                     onSubmit={async (v) => { await addEvent(v); setAdding(false) }} />
        )}
      </SoftSheet>
      <SoftSheet open={gcal} onClose={() => setGcal(false)} originRef={menuRef} title="Google 連携" wide>
        <GcalSection settings={settings} onSettingsChange={onSettingsChange} showToast={showToast} onPulled={reload} />
      </SoftSheet>
    </>
  )
  return { addRef, menuRef, sheets, openAdd: () => setAdding(true), openGcal: () => setGcal(true) }
}

function head(ctx, menuRef, openGcal) {
  const { base, offset, setOffset, onCopyWeek } = ctx
  return (
    <LargeTitle title={`${base.getMonth() + 1}月`} sub={`${base.getFullYear()}年`}
                actions={<>
                  <RoundBtn icon={<IconChevronLeft />} label="前の月（←）" onClick={() => setOffset(offset - 1)} />
                  {offset !== 0 && <Pill tone="text" onClick={() => setOffset(0)}>今月へ</Pill>}
                  <RoundBtn icon={<IconChevronRight />} label="次の月（→）" onClick={() => setOffset(offset + 1)} />
                  <Menu btnRef={menuRef} items={[
                    { id: 'copy', label: '週間コピー', sub: '今日から7日分の予定と期限つき項目を貼れる文字で', icon: <IconCopy />, onClick: onCopyWeek },
                    { id: 'gcal', label: 'Google 連携の設定', sub: '同期・読み取り・iPhone の記録', icon: <IconCloud />, onClick: openGcal },
                    { divider: true },
                    { id: 'month', label: '今月へ', icon: <IconCalendar />, onClick: () => setOffset(0), disabled: offset === 0 },
                  ]} />
                </>} />
  )
}

// 選んだ日の大事な予定（この日のすべての予定・追加・振替は「詳細」を開いたときだけ）
function ImportantDay({ ctx, addRef, onAdd }) {
  const { sel, selDay, days, setSel, todayStr } = ctx
  const [more, setMore] = useState(false)
  const reMeet = useMeetPattern()
  const [prevSel, setPrevSel] = useState(sel)
  if (sel !== prevSel) { setPrevSel(sel); setMore(false) }
  if (!selDay) return <Note className="csf-hint">日付を押すと、その日の大事な予定をここに表示します。</Note>
  const m = parseInt(sel.slice(5, 7), 10)
  const dd = parseInt(sel.slice(8), 10)
  const imp = importantOf(selDay, reMeet)
  const relText = relDayLabel(daysBetween(todayStr, sel))
  // 選んだ日より後の大事な予定（押すとその日へ）
  const later = days.filter((d) => d.date > sel && d.date >= todayStr)
    .flatMap((d) => importantOf(d, reMeet).filter((x) => !x.done).map((x) => ({ ...x, date: d.date }))).slice(0, 4)
  return (
    <div key={sel} className="csf-agenda big csf-imp">
      <header className="csf-ag-head">
        <h2 className="csf-ag-title"><span className="csf-ag-d">{dd}</span><span className="csf-ag-w">{m}月・{DAY_NAMES[selDay.weekday]}曜日・{relText}</span></h2>
        <div className="csf-ag-caps">
          {selDay.holiday_name && <Capsule tone="red">{selDay.holiday_name}</Capsule>}
          {selDay.effective_weekday !== selDay.weekday && <Capsule tone="orange">{DAY_NAMES[selDay.effective_weekday]}曜日程</Capsule>}
        </div>
      </header>
      {imp.length === 0 ? (
        <Note className="csf-empty">この日は、締切・人と会う予定・予約はありません。</Note>
      ) : (
        <Group>
          {imp.map((x) => (
            <Row key={x.key} className={'csf-imp-row' + (x.done ? ' is-done' : '')}
                 lead={<span className="csf-imp-type" style={{ '--k': IMP[x.type].color }}><i />{IMP[x.type].label}</span>}
                 title={x.title} sub={[x.time, x.tag, x.src === 'notion' ? 'Notion' : ''].filter(Boolean).join('・') || null}
                 right={x.done ? <Capsule tone="green">済</Capsule> : null} />
          ))}
        </Group>
      )}
      <div className="csf-disc">
        <button type="button" className="csf-disc-btn" aria-expanded={more} onClick={() => setMore(!more)}>
          この日の詳細・追加・振替<IconChevronRight className="csf-disc-chev" />
        </button>
        {more && <DayAgenda ctx={ctx} addRef={addRef} onAdd={onAdd} />}
      </div>
      {!more && later.length > 0 && (
        <section className="csf-later" aria-label="このあとの大事な予定">
          <h3 className="sft-gt"><span>このあとの大事な予定</span></h3>
          {later.map((x) => (
            <button key={x.date + x.key} type="button" className="csf-later-row" onClick={() => setSel(x.date)}>
              <span className="csf-later-d sft-num">{fmtMD(x.date)}</span>
              <span className="csf-dot" style={{ '--k': IMP[x.type].color }} />
              <span className="csf-later-t">{x.title}</span>
              <span className="csf-later-k">{IMP[x.type].label}</span>
            </button>
          ))}
        </section>
      )}
    </div>
  )
}

export default function CalSoft({ ctx }) {
  const { addRef, menuRef, sheets, openAdd, openGcal } = useCalSheets(ctx)
  const wide = useMedia(WIDE)
  const { days, month, todayStr, setSel } = ctx
  const reMeet = useMeetPattern()
  // 月を開いたら、今日以降で最初に大事な予定がある日（今日にあれば今日）を選ぶ
  const autoRef = useRef('')
  useEffect(() => {
    if (!days.length || !days[0].date.startsWith(month) || autoRef.current === month) return
    autoRef.current = month
    const t = pickDefault(days, todayStr, reMeet)
    if (t) setSel(t)
  }, [days, month, todayStr, setSel, reMeet])
  return (
    <SoftPage className="csf csf-b" head={head(ctx, menuRef, openGcal)} overlay={sheets} bodyClassName={wide ? 'csf-fill' : ''}>
      <div className="csf-split">
        <div className="csf-left">
          <MonthGrid days={days} lead={ctx.lead} sel={ctx.sel} onSelect={setSel} todayStr={todayStr} month={month} />
          <div className="csf-legend" aria-label="点の色">
            {Object.entries(IMP).map(([k, v]) => <span key={k}><span className="csf-dot" style={{ '--k': v.color }} />{v.label}</span>)}
          </div>
        </div>
        <section className="csf-right"><ImportantDay ctx={ctx} addRef={addRef} onAdd={openAdd} /></section>
      </div>
    </SoftPage>
  )
}
