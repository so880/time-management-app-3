// スマホのホーム（iPhone から Tailscale 経由で開いたとき。docs/PHONE.md・BACKLOG G）
// 1画面で：タイマー（PC の小窓を開始・停止）／ルーレット／起きた・寝た／今日の予定／急ぎのやること
// - 読むのは GET /api/remote/summary（30秒ごと＋画面に戻ったとき）と小窓の状態（lib/widgetStatus.js：1秒ごと）
// - 書き込みは本体が遠くから許す操作だけ（backend/app/remote_access.py の REMOTE_WRITE_PATHS）
// - 習慣のタイマーはスマホからは始められない（本体が 423。PC の前で始める決まり）
// - 本体と通信できていないときは古い「計測中」を出さず「通信できていません。最後に確かめたのは ○時○分」と出す。
//   開始の指示が小窓に届かず失効したら「始まりませんでした」、止めたあとは最後の記録（計測した分・数えた分）と、
//   PC で答えるまで数えない自動の計測の数を出す（答えるのは PC の中からだけ。2026-12-01）
// - 見た目は screens/shared/parts.jsx の部品（styles/soft-parts.css）と styles/phone.css
import { useState } from 'react'
import * as api from '../../api.js'
import { usePolling } from '../../lib/usePolling.js'
import { fmtClockShort, parseYmd, weekdayJa } from '../../lib/format.js'
import { afterStopText, dueLabel, remainingCount, scheduleState, startRefusedText, urgentItems } from '../../lib/phoneView.js'
import { lastStopView, liveCounts, useTimerLive } from '../../lib/timerLive.js'
import CountedLive from '../../components/CountedLive.jsx'
import {
  connectionState, isFromPhone, startFailedNotice, stripPhone, useLiveSeconds, useNowMs, useStopNotice, useWidgetStatus,
} from '../../lib/widgetStatus.js'
import { base, IconDice, IconLock, IconLockOpen, IconPlay, IconStop } from '../home/icons.jsx'
import { Capsule, Group, LargeTitle, Note, Pill, Row, SoftPage } from '../shared/parts.jsx'

const IconSun = (p) => (
  <svg {...base} {...p}><circle cx="12" cy="12" r="4" /><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4" /></svg>
)
const IconMoon = (p) => (
  <svg {...base} {...p}><path d="M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10z" /></svg>
)

function dateTitle(day) {
  const d = parseYmd(day)
  if (Number.isNaN(d.getTime())) return '今日'
  return `${d.getMonth() + 1}月${d.getDate()}日（${weekdayJa(d)}）`
}

// 「12時05分」の形（端末の時計）
const hmJa = (ms) => {
  const d = new Date(ms)
  return `${d.getHours()}時${String(d.getMinutes()).padStart(2, '0')}分`
}

function TimerGroup({ wst, summary, quick, busy, run, onRoll }) {
  const sec = useLiveSeconds(wst)
  const nowMs = useNowMs(1000)
  // 止めた直後（3秒）と、PC の小窓で何をやったか選んでいる間は「始める」を押せない（続けての押しで始まらないように）
  const stopped = useStopNotice(3000)
  const conn = connectionState(wst, nowMs)
  const running = !!wst?.running
  const fromPhone = running && (wst.source === 'phone' || isFromPhone(wst.task))
  // PC の計測の「計測 ○分／数えた ○分」と、数えていない理由（本体の /api/timer/live。読むだけ。2026-12-01 統合）
  const live = useTimerLive(running && !fromPhone && (!wst || conn.ok))
  const counts = liveCounts(live, sec, nowMs)
  // 本体の 409（小窓・集中モードで計測中など）は「始まりませんでした：理由」で知らせる
  const startTimer = (t) => run(() => api.remoteStartTimer(t).catch((e) => { throw new Error(startRefusedText(t, e)) }),
    `「${t}」を始めました`)
  if (wst && !conn.ok) {
    return (
      <Group title="タイマー" foot="計測中かどうか確かめられません。Wi-Fi・Tailscale と PC の電源を確かめてください。">
        <Row title="通信できていません" className="ph-empty"
             sub={conn.lastOkAt ? `最後に確かめたのは ${hmJa(conn.lastOkAt)}` : 'まだ一度も確かめていません'} />
      </Group>
    )
  }
  if (running) {
    return (
      <Group title="タイマー" foot={fromPhone ? 'iPhone のタイマー（Apps Script）で計測中です。止めるのはスマホのページから。' : 'PC の小窓で計測中です。'}>
        <Row title={stripPhone(wst.task) || '（タスク未選択）'} sub={<span className="ph-clock">{fmtClockShort(sec)}</span>}
             right={!fromPhone && (
               <Pill tone="danger" icon={<IconStop />} disabled={busy} onClick={() => run(() => api.stopWidgetTimer(), '止めて記録しました')}>止める</Pill>
             )} />
        {!fromPhone && <CountedLive counts={counts} className="ph-counted" />}
      </Group>
    )
  }
  const failed = startFailedNotice(wst, nowMs)
  const after = afterStopText(summary)
  // 本体が手のタイマーを止めた（席を離れた等）：「席を離れたので 10:05 で止めました（「数学」）。計測 5分・数えたのは 5分」
  const away = lastStopView(wst?.last_stop)
  const foot = [
    away ? [away.title, away.counted].filter(Boolean).join('。') + '。' : null,
    stopped?.awaiting ? 'PC の小窓で項目を選ぶまで記録されません。PC で選んでください。' : '',
    failed ? `「${failed.task}」は始まりませんでした（PC の小窓が指示を受け取りませんでした）。PC が動いているか確かめてください。` : '',
    after,
    wst && !wst.alive ? 'PC の小窓は閉じています。始めると PC で小窓が開きます。' : '始めると PC の小窓で計測します。習慣は PC の前で始めてください。',
  ].filter(Boolean).join(' ')
  return (
    <Group title="タイマー" foot={foot}>
      <div className="ph-quick">
        {quick.map((t) => (
          <Pill key={t} tone="tint" icon={<IconPlay />} disabled={busy || !!stopped}
                onClick={() => startTimer(t)}>{t}</Pill>
        ))}
        <Pill tone="solid" icon={<IconDice />} disabled={busy} onClick={onRoll}>ルーレット</Pill>
      </div>
    </Group>
  )
}

function RouletteGroup({ rolled, busy, run, onClose }) {
  if (!rolled) return null
  const study = rolled.options?.['勉強']
  const refresh = rolled.options?.['気分転換']
  return (
    <Group title="ルーレットの結果" aside={<button type="button" className="ph-link" onClick={onClose}>閉じる</button>}
           foot="気分転換は PC の画面から始めてください。">
      {study && (
        <Row title={study} sub="勉強"
             right={<Pill tone="solid" icon={<IconPlay />} disabled={busy}
                          onClick={() => run(() => api.remoteStartTimer(study).catch((e) => { throw new Error(startRefusedText(study, e)) }),
                            `「${study}」を始めました`).then((ok) => ok && onClose())}>始める</Pill>} />
      )}
      {refresh && <Row title={refresh} sub="気分転換" />}
    </Group>
  )
}

function SleepGroup({ sleep, busy, run }) {
  return (
    <Group title="起床・就寝">
      <Row icon={<IconSun />} iconColor="var(--c-orange)" title="起きた"
           sub={sleep?.wake ? `今日 ${sleep.wake}` : (sleep?.last_sleep ? `昨夜 ${sleep.last_sleep} に寝た` : 'まだ記録していません')}
           right={<Pill tone="tint" disabled={busy} onClick={() => run(() => api.recordWake(), '起きた時刻を記録しました')}>記録</Pill>} />
      <Row icon={<IconMoon />} iconColor="var(--c-indigo)" title="寝る"
           sub={sleep?.sleep ? `今日 ${sleep.sleep}` : 'まだ記録していません'}
           right={<Pill tone="tint" disabled={busy} onClick={() => run(() => api.recordSleep(), '寝た時刻を記録しました')}>記録</Pill>} />
    </Group>
  )
}

function ScheduleGroup({ items, now }) {
  return (
    <Group title="今日の予定" aside={items.length ? `${items.length}件` : null}>
      {items.length === 0 && <Row title="予定はありません" className="ph-empty" />}
      {items.map((it, i) => {
        const st = scheduleState(it, now)
        return (
          <Row key={`${it.kind}-${it.start}-${it.title}-${i}`} className={'ph-sched is-' + st}
               lead={<span className="ph-time">{st === 'allday' ? '終日' : <>{it.start}<br />{it.end}</>}</span>}
               title={it.title} sub={it.note || undefined}
               right={st === 'now' ? <Capsule tone="tint">いま</Capsule> : <Capsule>{it.kind}</Capsule>} />
        )
      })}
    </Group>
  )
}

function UrgentGroup({ summary }) {
  const u = urgentItems(summary)
  const empty = !u.must.length && !u.habits.length && !u.due.length
  return (
    <Group title="急ぎのやること">
      {empty && <Row title="急ぎのものはありません" className="ph-empty" />}
      {u.must.map((m) => <Row key={'m' + m.title} title={m.title} right={<Capsule tone="orange">必須</Capsule>} />)}
      {u.habits.map((h) => (
        <Row key={'h' + h.title} title={h.title}
             sub={[h.start && h.end ? `${h.start}〜${h.end}` : '時間帯なし', `${h.done_minutes || 0}/${h.need_minutes}分`].join('・')}
             right={<Capsule tone="orange">習慣</Capsule>} />
      ))}
      {u.due.map((d) => (
        <Row key={'d' + d.title + d.due} title={d.title} sub={d.due_time ? `${d.due} ${d.due_time}` : d.due}
             right={<Capsule tone={d.days_left != null && d.days_left <= 0 ? 'red' : ''}>{dueLabel(d.days_left)}</Capsule>} />
      ))}
    </Group>
  )
}

export default function PhoneHome({ showToast, onFullView }) {
  const [summary, setSummary] = useState(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [rolled, setRolled] = useState(null)
  const wst = useWidgetStatus()

  const load = (isAlive = () => true) => api.getRemoteSummary()
    .then((s) => { if (isAlive()) { setSummary(s); setErr('') } })
    .catch((e) => { if (isAlive()) setErr(e.message) })
  usePolling(load, 30000, [], { refreshOn: ['focus', 'fc-widget-stopped'], onVisible: true })

  // 操作の共通の形：押している間はほかのボタンを止め、結果をトーストで知らせ、読み直す。できたら true
  const run = async (fn, okMsg) => {
    setBusy(true)
    try {
      await fn()
      showToast?.(okMsg)
      load()
      return true
    } catch (e) {
      showToast?.(e.message)
      return false
    } finally {
      setBusy(false)
    }
  }
  const roll = () => run(async () => setRolled(await api.rollRoulette()), 'ルーレットを回しました')

  const left = remainingCount(summary)
  const unlocked = !!summary?.gate?.site_unlocked
  return (
    <div className="phone-home">
      <SoftPage
        head={(
          <LargeTitle title={summary ? dateTitle(summary.date) : '今日'}
                      after={summary && (unlocked
                        ? <Capsule tone="green"><IconLockOpen className="ph-cap-ic" />解除中</Capsule>
                        : <Capsule tone="orange"><IconLock className="ph-cap-ic" />あと{left}件</Capsule>)} />
        )}>
        {err && <Note className="ph-err">{err}</Note>}
        <TimerGroup wst={wst} summary={summary} quick={summary?.quick || []} busy={busy} run={run} onRoll={roll} />
        <RouletteGroup rolled={rolled} busy={busy} run={run} onClose={() => setRolled(null)} />
        <UrgentGroup summary={summary} />
        <ScheduleGroup items={summary?.schedule || []} now={summary?.now || ''} />
        <SleepGroup sleep={summary?.sleep} busy={busy} run={run} />
        <div className="ph-foot">
          {summary?.gate && (
            <p className="ph-note">今日の勉強 {summary.gate.study_minutes}分 ／ 目標 {summary.gate.target_value}分</p>
          )}
          <p className="ph-note">PC の電源が切れているときは、Apps Script のスマホのページを使ってください。</p>
          {onFullView && <Pill tone="text" onClick={onFullView}>PC と同じ画面を開く</Pill>}
        </div>
      </SoftPage>
    </div>
  )
}
