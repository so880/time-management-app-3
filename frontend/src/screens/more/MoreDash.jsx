// 「その他」タブ：アプリのウィジェットのように丸い面を並べる
// - 種類がひと目で分かるように、4 つのまとまり（勉強／制限／予定・就活／アプリ）に分け、
//   まとまりごとに色を揃える（見出しの色の印・面の上のふちの色・名前の色）。よく使う順に左から
//   依頼者の希望で面にはアイコンを付けない
// - 1 つの面には大きな値と短い名前だけ。押すとその画面が開く
// - 面の中に意味のない空白を作らない：
//   面は中身の高さだけ（上から 名前 → 値 → 補足）。まとまりも中身の大きさだけで、横に並べ、入らなければ折り返す。
//   余りは面の中ではなくページの右・下に出る。1720×640 ではスクロールなし。スマホ幅はまとまりごとに 2 列
// - 読むだけ（GET）。就活アプリに今後の日程が無いときは、カレンダーの予定から「人と会う」（面接・面談・説明会など）の次の 1 件を出す
import { useState } from 'react'
import * as api from '../../api.js'
import { activeAssignments } from '../../lib/assignments.js'
import { usePolling } from '../../lib/usePolling.js'
import { useAssignments } from '../../lib/sharedPoll.js'
import { useToday } from '../../lib/useToday.js'
import { daysBetween, DAY_NAMES, fmtMD, parseYmd, relDayLabel, weekdayIdx, ym } from '../../lib/format.js'
import { gateProgress } from '../home/unlockConds.js'
import { isHabitFull, isHabitStarted } from '../../lib/habitLevel.js'
import { importantOf, useMeetPattern } from '../shared/important.js'
import { IconChevronRight } from '../shared/icons.jsx'
// まとまりの色とアイコンの形（勉強＝緑の丸、制限＝オレンジの盾、予定・就活＝紫の四角、アプリ＝灰色）
const GROUPS = {
  study: { label: '勉強', color: 'var(--c-green)', shape: 'round' },
  lock: { label: '制限', color: 'var(--c-orange)', shape: 'shield' },
  plan: { label: '予定・就活', color: 'var(--c-purple)', shape: 'square' },
  app: { label: 'アプリ', color: 'var(--c-gray)', shape: 'square' },
}

function Widget({ id, g, w = 1, h = 1, title, value, sub, tone = '', children, onOpen, label }) {
  return (
    <button type="button" data-ux={`more.${id}`} className={'odw' + (tone ? ' ' + tone : '') + (h > 1 ? ' tall' : '') + (w > 1 ? ' wide' : '')}
            style={{ '--ic': GROUPS[g].color, '--w': w, '--h': h }} data-shape={GROUPS[g].shape}
            onClick={() => onOpen(id)} aria-label={label || `${title}：${typeof value === 'string' ? value : ''}${sub ? '・' + sub : ''}`}>
      <span className="odw-top">
        <span className="odw-title">{title}</span>
        <IconChevronRight className="odw-chev" />
      </span>
      {value != null && <span className="odw-value">{value}</span>}
      {children}
      {sub && <span className="odw-sub">{sub}</span>}
    </button>
  )
}

function Sec({ g, cols, children }) {
  return (
    <section className="odash-sec" style={{ '--cols': cols, '--gc': GROUPS[g].color }} aria-label={GROUPS[g].label}>
      <h2 className="odash-sh"><i data-shape={GROUPS[g].shape} />{GROUPS[g].label}</h2>
      <div className="odash-sg">{children}</div>
    </section>
  )
}

export default function MoreDash({ gate, cam, settings, onOpen, onKbHelp }) {
  const today = useToday()
  const [jobs, setJobs] = useState(null)
  const [sched, setSched] = useState(null)
  const [cal, setCal] = useState(null)
  const [sheet, setSheet] = useState(null)   // シートの写し（読むだけ。Apps Script は呼ばない）
  // ルーレット項目はアプリ全体で 1 つの読み込み（lib/sharedPoll.js。ホームのリールと同じ）
  const asg = useAssignments()
  const reMeet = useMeetPattern()
  usePolling((alive) => {
    api.getJobs().then((j) => { if (alive()) setJobs(j) }).catch(() => {})
    api.getSchedule().then((s) => { if (alive()) setSched(s) }).catch(() => {})
    api.getSheetView().then((v) => { if (alive()) setSheet(v) }).catch(() => {})
    // 今月と来月のカレンダー（就活アプリに日程が無いときの「次に人と会う予定」用）
    const first = parseYmd(today); first.setDate(1)
    const next = new Date(first); next.setMonth(next.getMonth() + 1)
    Promise.all([api.getLifeCalendar(ym(first)), api.getLifeCalendar(ym(next))])
      .then(([a, b]) => { if (alive()) setCal([...(a.days ?? []), ...(b.days ?? [])]) }).catch(() => {})
  }, 60000, [today])

  const wd = weekdayIdx(parseYmd(today))
  const relDay = (s) => relDayLabel(daysBetween(today, s))

  // 制限（解除まであと何件・今日の習慣。記録のみは数えない：gateProgress）
  const unlocked = gate ? gate.site_unlocked && gate.game_unlocked : false
  const p = gateProgress(gate)
  const left = p?.left ?? null
  const hs = p?.habits.items ?? []
  const hDone = p?.habits.done ?? 0          // 完了（full）だけ。着手は hStarted
  const hStarted = p?.habits.started ?? 0

  // 就活：アプリの今後の日程 → 無ければカレンダーの「人と会う」
  const apps = jobs?.applications ?? []
  const upcoming = apps.flatMap((a) => (a.events ?? []).map((e) => ({ date: e.date, endDate: e.endDate, time: e.start, title: `${a.company}${e.label ? ' ' + e.label : ''}` })))
    .filter((e) => (e.endDate || e.date) >= today).sort((a, b) => (a.date + (a.time || '')).localeCompare(b.date + (b.time || '')))
  const meet = (cal ?? []).filter((d) => d.date >= today)
    .flatMap((d) => importantOf(d, reMeet).filter((x) => x.type === 'meet' && !x.done).map((x) => ({ date: d.date, time: x.time, title: x.title })))[0]
  const nextJob = upcoming[0] || meet || null
  const active = apps.filter((a) => !['内定', 'お見送り'].includes(a.status)).length

  // 勉強・予定
  const asgOpen = activeAssignments(asg)
  const soon = asgOpen.filter((a) => a.days_left != null && a.days_left >= 0).sort((a, b) => a.days_left - b.days_left)[0]
  const todayBlocks = (sched ?? []).filter((b) => b.weekday === wd && b.enabled && b.category !== '習慣')
  const goal = (settings?.goals ?? []).filter((g) => g.date >= today).sort((a, b) => a.date.localeCompare(b.date))[0]
  const daysTo = (d) => daysBetween(today, d)
  const refreshN = (settings?.refresh_list ?? []).length
  // シートのやること：締め切りが近いもの（今日やる分）の残り（つながっていないときは状態）
  const sheetOpen = (sheet?.today_tasks ?? []).filter((t) => !t.done).length
  const sheetValue = !sheet ? '…' : sheet.state === 'off' ? 'オフ' : sheet.state === 'not_set' ? '未設定'
    : sheet.state === 'old_gas' ? '古い版' : `${sheetOpen}件`
  const sheetSub = !sheet ? null : ['off', 'not_set', 'old_gas'].includes(sheet.state) ? 'シート' : `締め切りが近いものの残り・ほか ${(sheet.tier2?.length ?? 0) + (sheet.tier3?.length ?? 0)}件`

  return (
    <div className="sft odash">
      <h1 className="sft-lt-title odash-title">その他</h1>
      <div className="odash-grid">
        <Sec g="study" cols={3}>
          {/* 1720×640 でスクロールを出さないよう、習慣は2列ぶんにして、やること（シート）を横に置く（3段のまま） */}
          <Widget id="habits" g="study" w={2} title="習慣" onOpen={onOpen}
                  label={`習慣：今日 ${hDone}/${hs.length} 完了${hStarted ? `・着手 ${hStarted}` : ''}`}>
            <span className="odw-big sft-num">{gate ? <>{hDone}<span>/{hs.length}</span></> : '…'}<small>{hStarted ? `今日の完了・着手 ${hStarted}` : '今日の完了'}</small></span>
            {hs.length > 0 && (
              <span className="odw-list">
                {hs.slice(0, 4).map((h) => (
                  <span key={h.id} className={'odw-li' + (isHabitFull(h) ? ' done' : isHabitStarted(h) ? ' started' : '')}>
                    <i aria-hidden="true" />{h.title}<em>{isHabitStarted(h) ? '着手' : h.start && h.end ? `${h.start}–${h.end}` : '自由枠'}</em>
                  </span>
                ))}
              </span>
            )}
          </Widget>
          <Widget id="sheet" g="study" title="やること" value={sheetValue} sub={sheetSub}
                  tone={(sheet?.need_answer ?? []).length + (sheet?.pending ?? []).length > 0 ? 'warn' : ''} onOpen={onOpen} />
          <Widget id="roulette" g="study" title="ルーレット項目" value={asg ? `${asgOpen.length}件` : '…'}
                  sub={soon ? `${soon.title.slice(0, 8)} あと${soon.days_left}日` : '期限の近いものなし'} onOpen={onOpen} />
          <Widget id="goals" g="study" title="目標" value={goal ? `あと${daysTo(goal.date)}日` : 'なし'}
                  sub={goal ? goal.name : null} onOpen={onOpen} />
          <Widget id="routine" g="study" title="時間帯" value={`${(settings?.daily_routine?.[wd] ?? []).length}枠`}
                  sub={`今日（${DAY_NAMES[wd]}）`} onOpen={onOpen} />
          <Widget id="duration" g="study" title="1回の長さ"
                  value={`${settings?.study_dur_min ?? '—'}–${settings?.study_dur_max ?? '—'}分`} onOpen={onOpen} />
          <Widget id="refresh" g="study" title="気分転換" value={`${refreshN}件`} sub="休憩の候補" onOpen={onOpen} />
          <Widget id="fatigue" g="study" title="疲れた" value="記録" sub="何分くらいで疲れるか" onOpen={onOpen} />
        </Sec>

        <Sec g="lock" cols={2}>
          <Widget id="lock" g="lock" w={2} title="制限"
                  value={!gate ? '…' : unlocked ? '解除中' : gate.site_unlocked ? 'サイト解除中' : 'ロック中'}
                  tone={unlocked ? 'ok' : 'warn'} sub={!gate ? null : gate.tasks_done ? 'ノルマ完了' : `解除まであと ${left} 件`} onOpen={onOpen}>
            {gate && !gate.tasks_done && (
              <span className="odw-seg" aria-hidden="true">
                {[...hs.map((h) => h.done), ...p.must.items.map((r) => !!r.checked)].map((d, i) => <span key={i} className={d ? 'on' : ''} />)}
              </span>
            )}
          </Widget>
          <Widget id="gameblock" g="lock" title="ゲーム" value={settings?.block_enabled ? 'オン' : 'オフ'}
                  tone={settings?.block_enabled ? 'on' : ''} sub={`登録 ${(settings?.block_process_list ?? []).length}本＋自動検知`} onOpen={onOpen} />
          <Widget id="gate" g="lock" title="サイト" value={gate ? `${gate.keywords?.length ?? 0}語` : '…'}
                  sub="制限のキーワード" onOpen={onOpen} />
          <Widget id="presence" g="lock" w={2} title="在席判定"
                  value={cam ? (cam.enabled ? 'オン' : 'オフ') : '…'} tone={cam?.enabled ? 'on' : ''} sub="タイマーのうち席にいた時間だけ数える" onOpen={onOpen} />
        </Sec>

        <Sec g="plan" cols={1}>
          <Widget id="job" g="plan" title="就活" onOpen={onOpen}
                  label={nextJob ? `就活：次は ${fmtMD(nextJob.date)} ${nextJob.title}` : '就活'}>
            {nextJob ? (
              <span className="odw-next">
                <span className="odw-next-d sft-num">{fmtMD(nextJob.date)}<small>{relDay(nextJob.date)}{nextJob.time ? `・${nextJob.time}` : ''}</small></span>
                <span className="odw-next-t">{nextJob.title}</span>
                {!upcoming[0] && <span className="odw-next-s">カレンダーの予定から</span>}
              </span>
            ) : <span className="odw-value">{jobs ? '予定なし' : '…'}</span>}
            <span className="odw-sub">{jobs ? `進行中 ${active} 社` : ''}</span>
          </Widget>
          <Widget id="timetable" g="plan" title="時間割" value={sched ? `${todayBlocks.length}件` : '…'}
                  sub={todayBlocks[0] ? `${DAY_NAMES[wd]}曜 ${todayBlocks[0].start}〜` : `${DAY_NAMES[wd]}曜`} onOpen={onOpen} />
        </Sec>

        <Sec g="app" cols={1}>
          <Widget id="settings" g="app" title="設定" value={settings?.ui_theme === 'light' ? '白' : '黒'} sub="環境音・背景・見た目" onOpen={onOpen} />
          <Widget id="bgurl" g="app" title="背景画像" value={settings?.bg_url ? '設定済み' : '未設定'} onOpen={onOpen} />
          <Widget id="kb" g="app" title="キーボード" value="1〜5・Esc" onOpen={() => onKbHelp()} />
          <Widget id="uxlog" g="app" title="操作の記録" value={settings?.uxlog_enabled === true ? 'オン' : 'オフ'} sub="使いにくい所を数字で" onOpen={onOpen} />
        </Sec>
      </div>
    </div>
  )
}
