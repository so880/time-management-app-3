// 「今日」タブ。データと操作は LifeIos.jsx の ctx をそのまま使い、見せ方をここで決める
// - 1 週間の帯で日を選び（選んだ丸がばねで滑る）、予定／記録／まとめは枠の中の切り替えで、中身は横に滑って入れ替わる
// - 最初は「予定」（依頼者の決定）。空いている時間を数字の見比べなしで分かるように（FreeDay.jsx）
// - その日の実績は縦の「記録」（RecordDay.jsx）、数字のまとめは「まとめ」（DaySummary.jsx）
import { useRef, useState } from 'react'
import FreeDay from './FreeDay.jsx'
import DaySummary from './DaySummary.jsx'
import RecordDay from './RecordDay.jsx'
import EventForm from '../shared/EventForm.jsx'
import { addDays, DAY_NAMES, relDayLabel, weekdayIdx, weekdayJa, ymd } from '../../lib/format.js'
import { LIFE_CATEGORIES } from '../../lib/categories.js'
import { Capsule, Group, LargeTitle, Menu, Note, Pill, RoundBtn, Row, Segmented, SoftPage, SoftSheet, useMedia, WIDE } from '../shared/parts.jsx'
import {
  IconChevronDown, IconChart, IconChevronLeft, IconChevronRight, IconInfo, IconList, IconPlus, IconTimeline, IconTrash,
} from '../shared/icons.jsx'

const VIEWS = [
  { id: 'list', label: '予定', icon: <IconList /> },
  { id: 'record', label: '記録', icon: <IconTimeline /> },
  { id: 'summary', label: 'まとめ', icon: <IconChart /> },
]

const NOTE_INPUT = { label: 'メモ', placeholder: 'メモ（場所など・Googleカレンダーにも出ます）' }

// 一覧（予定＋実績を時刻順に）。休講・削除は行の右に
function DayList({ ctx }) {
  const { items, filterCat, setFilterCat, toggleCancel, deleteItem } = ctx
  const cats = [...new Set(items.map((it) => it.category).filter(Boolean))]
  const shown = items.filter((it) => filterCat === 'all' || it.category === filterCat)
  return (
    <div className="lsf-list">
      {cats.length >= 2 && (
        <div className="lsf-chips" role="group" aria-label="カテゴリで絞り込む">
          {['all', ...cats].map((c) => (
            <Pill key={c} className={'sm' + (filterCat === c ? ' tint' : '')}
                  aria-pressed={filterCat === c}
                  onClick={() => setFilterCat(c === 'all' || filterCat === c ? 'all' : c)}>{c === 'all' ? '全部' : c}</Pill>
          ))}
        </div>
      )}
      {items.length === 0 ? (
        <Note className="lsf-empty">まだ記録がありません。「記録」から今日やったことを追加できます。勉強アプリでの記録は自動でここに表示されます。</Note>
      ) : (
        <Group>
          {shown.map((it, i) => (
            <Row key={`${it.kind}-${it.id ?? i}`} className={'lsf-row' + (it.cancelled ? ' is-cancel' : '')}
                 lead={<span className="lsf-time">{it.start || '終日'}<span>{it.start ? it.end : ''}</span></span>}
                 title={it.title}
                 sub={[it.category, it.label].filter(Boolean).join('・')}
                 right={<>
                   {it.cancelled && <Capsule tone="red">休講</Capsule>}
                   {it.kind === 'schedule' && it.category === '大学' && (
                     <Pill className="sm" onClick={() => toggleCancel(it)} title="この日だけ休講にする/戻す">{it.cancelled ? '戻す' : '休講にする'}</Pill>
                   )}
                   {(it.kind === 'event' || it.kind === 'entry') && (
                     <RoundBtn size="sm" tone="ghost" icon={<IconTrash />} label={`「${it.title}」を削除`} onClick={() => deleteItem(it)} />
                   )}
                 </>} />
          ))}
        </Group>
      )}
    </div>
  )
}

// 記録の追加（実績／予定）と使い方のシート
function useLifeSheets(ctx) {
  const { adding, setAdding, date, addRecord, showToast } = ctx
  const addRef = useRef(null)
  const menuRef = useRef(null)
  const [help, setHelp] = useState(false)
  const sheets = (
    <>
      <SoftSheet open={!!adding} onClose={() => setAdding(null)} originRef={addRef} title="記録する">
        <Segmented label="記録の種類" value={adding || 'entry'} onChange={setAdding}
                   items={[{ id: 'entry', label: '実績を記録' }, { id: 'event', label: '単発の予定を追加' }]} />
        <Note>{adding === 'event'
          ? '日付を変えれば、先の日の予定も入れられます。Google カレンダーにも出ます。'
          : '過去の日の実績も、日付を変えて入れられます。勉強アプリの記録は自動で入ります。'}</Note>
        {adding && (
          <EventForm key={adding} showDate date={date} category={adding === 'event' ? '予定' : '生活'} categories={LIFE_CATEGORIES}
                     autoFocus showToast={showToast} extra={adding === 'event' ? NOTE_INPUT : null}
                     titlePlaceholder={adding === 'event' ? '予定の名前（例：バイト）' : '何をした？（例：夕食・風呂）'}
                     onSubmit={(v) => addRecord(adding, v)} onCancel={() => setAdding(null)} />
        )}
      </SoftSheet>
      <SoftSheet open={help} onClose={() => setHelp(false)} originRef={menuRef} title="使い方">
        <Note>休講・削除は「一覧」の行の右から。月の予定は「カレンダー」タブ、ルーレット項目と時間割は「その他」にあります。</Note>
        <Note>「記録」は、予定と、実際に記録された時間（タイマー・手入力・PC・カメラ）を同じ時刻の高さに並べた画面です。「まとめ」は、その日の状況と何に時間を使ったかです。</Note>
        <Note>PC の自動記録は pc_tracker（start_all.bat で自動起動）が動いている間だけ記録されます。</Note>
        <Note>キーボード：← → で前日・翌日、T で今日へ。</Note>
      </SoftSheet>
    </>
  )
  return { addRef, menuRef, sheets, openHelp: () => setHelp(true) }
}

function dayCaps(day) {
  return (
    <>
      {day?.holiday_name && <Capsule tone="red">{day.holiday_name}</Capsule>}
      {day && day.effective_weekday !== day.weekday && <Capsule tone="orange">{DAY_NAMES[day.effective_weekday]}曜日程</Capsule>}
    </>
  )
}

// ---- 週の帯 ----
function WeekStrip({ ctx }) {
  const { d, offset, setOffset } = ctx
  const selIdx = weekdayIdx(d)
  const mon = addDays(d, -selIdx)
  const monKey = ymd(mon)
  // 週が変わったら、進んだ向きから帯が滑って入る（React 公式の「前回の値から state を合わせる」書き方）
  const [prevMon, setPrevMon] = useState(monKey)
  const [dir, setDir] = useState('')
  if (monKey !== prevMon) {
    setPrevMon(monKey)
    setDir(monKey > prevMon ? ' from-right' : ' from-left')
  }
  const todayStr = ymd()
  return (
    <div className="lsb-strip">
      <RoundBtn size="sm" tone="ghost" icon={<IconChevronLeft />} label="前の週" onClick={() => setOffset(offset - 7)} />
      <div key={monKey} className={'lsb-days' + dir} role="group" aria-label="日付を選ぶ" style={{ '--sel': selIdx }}>
        <span className="lsb-sel" aria-hidden="true" />
        {DAY_NAMES.map((dn, i) => {
          const x = addDays(mon, i)
          const isToday = ymd(x) === todayStr
          return (
            <button key={dn} type="button" className={'lsb-day' + (i === selIdx ? ' on' : '') + (isToday ? ' today' : '') + (i >= 5 ? ' wkend' : '')}
                    aria-pressed={i === selIdx} aria-label={`${x.getMonth() + 1}月${x.getDate()}日（${dn}）`}
                    onClick={() => setOffset(offset + (i - selIdx))}>
              <span className="lsb-dn">{dn}</span>
              <span className="lsb-num">{x.getDate()}</span>
            </button>
          )
        })}
      </div>
      <RoundBtn size="sm" tone="ghost" icon={<IconChevronRight />} label="次の週" onClick={() => setOffset(offset + 7)} />
    </div>
  )
}

export default function LifeSoft({ ctx }) {
  const { d, offset, setOffset, view, setView, day, setAdding, setPage } = ctx
  const { addRef, menuRef, sheets, openHelp } = useLifeSheets(ctx)
  const wide = useMedia(WIDE)
  const idx = Math.max(0, VIEWS.findIndex((v) => v.id === view))
  // 「予定」の右の「すべて・休講・削除」：その日のすべての予定（従来の一覧）をシートで
  const allRef = useRef(null)
  const [all, setAll] = useState(false)
  // 依頼者の決定「収納して残す」：ふだんは今日だけ。日付のボタンで週の帯を出し入れする
  const [strip, setStrip] = useState(false)
  const head = (
    <>
      <LargeTitle title={
                    <button type="button" className="lsb-datebtn" aria-expanded={strip} onClick={() => setStrip(!strip)} title="ほかの日を見る">
                      {d.getMonth() + 1}月{d.getDate()}日<IconChevronDown className="lsb-datechev" />
                    </button>
                  } sub={`${weekdayJa(d)}曜日・${relDayLabel(offset)}`}
                  after={<span className="lsf-caps">{dayCaps(day)}</span>}
                  actions={<>
                    {offset !== 0 && <Pill tone="tint" className="lsb-back" onClick={() => setOffset(0)}>今日に戻る</Pill>}
                    <Pill btnRef={addRef} tone="tint" icon={<IconPlus />} onClick={() => setAdding('entry')}>記録</Pill>
                    <Menu btnRef={menuRef} items={[
                      { id: 'week', label: '週次レポート', sub: '1週間の勉強・過ごし方・支出', icon: <IconChart />, onClick: () => setPage('week') },
                      { divider: true },
                      { id: 'help', label: '使い方', icon: <IconInfo />, onClick: openHelp },
                    ]} />
                  </>} />
      <div className={'lsb-stripwrap' + (strip ? ' open' : '')} inert={!strip} aria-hidden={!strip || undefined}>
        <div className="lsb-stripin"><WeekStrip ctx={ctx} /></div>
      </div>
      {/* 表示の切り替え：枠の中に 3 つとも見せ、選んだものに下地がばねで滑る（Safari の切り替えと同じ形） */}
      <div className="lsb-segwrap">
        <Segmented className="lsb-seg" label="表示の切り替え" items={VIEWS} value={view} onChange={setView} />
      </div>
    </>
  )
  return (
    <SoftPage className="lsf lsf-b" head={head} bodyClassName={'lsb-body' + (wide && view !== 'summary' ? ' lsb-fill' : '')} overlay={<>
      {sheets}
      <SoftSheet open={all} onClose={() => setAll(false)} originRef={allRef} title="この日の予定" wide>
        <DayList ctx={ctx} />
      </SoftSheet>
    </>}>
      <div className="lsb-pages">
        <div className="lsb-track" style={{ width: `${VIEWS.length * 100}%`, transform: `translateX(${-idx * 100 / VIEWS.length}%)` }}>
          {VIEWS.map((v) => (
            <div key={v.id} className="lsb-page" style={{ width: `${100 / VIEWS.length}%` }} inert={v.id !== view} aria-hidden={v.id !== view || undefined}>
              {v.id === 'list' ? <FreeDay ctx={ctx} wide={wide} allRef={allRef} onAll={() => setAll(true)} />
                : v.id === 'record' ? <RecordDay ctx={ctx} wide={wide} />
                  : <DaySummary ctx={ctx} wide={wide} />}
            </div>
          ))}
        </div>
      </div>
    </SoftPage>
  )
}
