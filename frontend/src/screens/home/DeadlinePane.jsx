// ホームの「締め切り」の面（シートのやること。2026-12-07 依頼者の決定 2・8）
// - 左：締め切りが近いもの（シートの1段目）。右：今週（7日以内。2段目）
// - 今日やる分には「今日は ○分」、それ以外は「1日あたり ○分（残り ○分 ÷ ○日）」。目安(分)が空なら出せない理由（lib/sheet.js perDayView）
// - 先のもの（3段目）と締め切りなしは件数だけ（その他 › やること で見る）
// - 行の ▶ は小窓のタイマーで始めて記録をそのやることに結び付ける。✓ は完了のシート（SheetComplete）を開く（今までと同じ）。
//   ✓ が弾けるのは、完了を送れた（本体が受け付けた）とき（useSheet の popped）。開いただけ・「やめる」では弾けない
// - 解除の条件には入らない（第5段階で決める）
// - 面の中はスクロールしない。入らない行は「ほか ○件 ›」（その他 › やること へ）。締め切りの近い順・済んだ行は後ろ
import { useEffect, useRef, useState } from 'react'
import {
  REFUSED_TEXT, TIER_LABEL, canWrite, dueShort, dueTone, perDayView, showOnHome, stateText, todayTally,
} from '../../lib/sheet.js'
import HomeRow, { Dot, PerDayLine } from './HomeRow.jsx'
import DoneButton, { BurstAt } from './DoneButton.jsx'
import FitList from './FitList.jsx'

const BURST_MS = 800
import { IconPlay } from './icons.jsx'

// 締め切りの面に並べる行（画面の件数のバッジにも使う）
export function deadlineRows(view) {
  if (!showOnHome(view)) return { today: [], week: [], later: [], noDue: [], open: 0, hot: false }
  const today = (view.today_tasks ?? []).filter((r) => r.name)
  const week = view.tier2 ?? []
  const later = (view.tier3 ?? []).filter((t) => t.due)
  const noDue = (view.tier3 ?? []).filter((t) => !t.due)
  const openToday = today.filter((r) => !r.done)
  return { today, week, later, noDue, open: openToday.length, hot: openToday.some((r) => r.urgent) }
}

function reasonText(t, cap) {
  const r = t.reasons ?? []
  const out = []
  if (r.includes('やる日')) out.push('やる日が今日')
  if (r.includes('必要時間が上限超え')) out.push(`1日の上限 ${cap ?? 90}分を超え`)
  return out.join('・')
}

export default function DeadlinePane({ home }) {
  const { view, start, openComplete, popped } = home.sheet
  // ✓ を押した行と丸の場所。完了を送れたら（popped）その場所で弾けさせる
  const pressed = useRef(null)
  const [burst, setBurst] = useState(null)
  useEffect(() => {
    const p = pressed.current
    if (!popped || !p || p.id !== popped.id || !p.rect) return undefined
    pressed.current = null
    setBurst({ rect: p.rect, key: popped.key })
    const id = setTimeout(() => setBurst(null), BURST_MS)
    return () => clearTimeout(id)
  }, [popped])
  if (!showOnHome(view)) {
    return (
      <div className="h2-col h2-state">
        <p className="h2-empty">{view ? stateText(view) || 'シートとつながっていません' : '読み込み中…'}</p>
        <p className="h2-empty">シートの設定は 設定 › Google 連携 にあります。締め切りのあるルーレット項目は「次の1つ」に出ます。</p>
      </div>
    )
  }
  const today = view.today
  const g = deadlineRows(view)
  const tally = todayTally(view)
  const writable = canWrite(view)
  const live = home.timer.live
  const msg = stateText(view)
  const need = (view.need_answer ?? []).length + (view.pending ?? []).length
  let n = 0
  const row = (t, isToday) => {
    const refused = !!t.complete_refused
    const started = !t.done && ((t.credited_today ?? 0) > 0 || (t.measured_today ?? 0) > 0)
    const due = dueShort(t, today)
    const tone = dueTone(t, today, isToday)
    const sub = t.sending ? '済み・シートへ送っています' : t.done ? '済み' : refused ? REFUSED_TEXT : (
      <>
        {[t.category].filter(Boolean).join('')}
        {due && <>{t.category ? '・' : ''}<span className={tone === 'red' || tone === 'orange' ? tone : ''}>{due}</span></>}
        {isToday && reasonText(t, view.cap_min) ? `・${reasonText(t, view.cap_min)}` : ''}
        {t.unsent_min > 0 ? `・シートへ送る途中 ${t.unsent_min}分` : ''}
        {t.pending_done ? '・スマホで完了済み' : ''}
        {t.dup ? '・ID が重なっています' : ''}
        {t.missing ? '・シートで見つかりません' : ''}
      </>
    )
    const acts = !t.done && !refused && (
      <>
        {!live && (
          <button type="button" className="h2-rb play hd-press" data-ux="sheet.start" onClick={() => start(t)}
                  aria-label={`${t.name} を開始`} title="小窓のタイマーで始める。数えた分はシートのやった時間に足します"><IconPlay /></button>
        )}
        {writable && <DoneButton ux="sheet.complete" label={`${t.name} を完了にする`} title="シートのやることを完了にする"
                                 onPress={(el) => {
                                   pressed.current = { id: t.id, rect: el?.getBoundingClientRect() }
                                   openComplete(t)
                                   return false
                                 }} />}
      </>
    )
    return (
      <HomeRow key={t.id} i={n++} tone={t.done ? '' : tone} done={t.done}
               lead={<Dot kind={t.done ? 'ok' : started ? 'half' : 'open'} label={t.done ? '済み' : started ? '着手' : undefined} />}
               title={t.name} sub={sub} pd={!t.done && !refused && <PerDayLine v={perDayView(t, today, { isToday })} />}
               acts={acts || null} />
    )
  }
  const toSheet = () => home.onOpenPage('sheet')
  const byDue = (a, b) => (a.due || '9999').localeCompare(b.due || '9999') || (a.due_time || '99:99').localeCompare(b.due_time || '99:99')
  const openToday = g.today.filter((r) => !r.done).sort(byDue)
  const week = [...g.week.filter((r) => !r.done).sort(byDue), ...g.week.filter((r) => r.done)]
  return (
    <>
      {(msg || view.day_stale) && (
        <p className="h2-empty h2-state">{[msg, view.day_stale ? '今日のシートをまだ読めていません（前の日の内容です）' : ''].filter(Boolean).join('・')}</p>
      )}
      <div className="h2-cols">
        <div className="h2-col">
          <div className="h2-gh">{TIER_LABEL[1]} <span className="h2-gh-c">{tally.done}/{tally.total}</span>
            <span className="h2-gh-note">今日締め切り・過ぎた・やる日・1日 {view.cap_min ?? 90}分超え</span></div>
          <FitList ux="home.due-more" onMore={toSheet}>
            {tally.total === 0 && view.state !== 'loading' && <p key="e" className="h2-empty">締め切りが近いものはありません</p>}
            {tally.total > 0 && openToday.length === 0 && <p key="d" className="h2-empty">締め切りが近いものはすべて済みました</p>}
            {openToday.map((t) => row(t, true))}
          </FitList>
        </div>
        <div className="h2-col">
          <div className="h2-gh">{TIER_LABEL[2]} <span className="h2-gh-c">{g.week.length}</span>
            <span className="h2-gh-note">1日あたり＝残りの目安 ÷ 締め切りまでの日数</span></div>
          <FitList ux="home.due-more" onMore={toSheet}>
            {g.week.length === 0 && <p key="e" className="h2-empty">今週締め切りのものはありません</p>}
            {week.map((t) => row(t, false))}
          </FitList>
        </div>
      </div>
      <div className="h2-foot">
        <button type="button" className="h2-foot-link hd-press" data-ux="home.due-later" onClick={() => home.onOpenPage('sheet')}>
          {TIER_LABEL[3]}（8日以上先）{g.later.length}件 ›</button>
        <button type="button" className="h2-foot-link hd-press" data-ux="home.due-none" onClick={() => home.onOpenPage('sheet')}>
          締め切りなし {g.noDue.length}件 ›</button>
        {need > 0 && (
          <button type="button" className="h2-foot-link hd-press" data-ux="sheet.need-open" onClick={() => home.onOpenPage('sheet')}>
            答えが要るもの {need}件 ›</button>
        )}
        <span>締め切りなしは「次の1つ」で最後だけ出します・解除の条件には入りません（第5段階で決めます）</span>
      </div>
      {burst && <BurstAt key={burst.key} rect={burst.rect} />}
    </>
  )
}
