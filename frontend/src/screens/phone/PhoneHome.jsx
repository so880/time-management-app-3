// スマホのホーム（iPhone から Tailscale 経由で開いたとき。docs/PHONE.md・BACKLOG G）
// 1画面で：タイマー（PC の小窓を開始・停止）／ルーレット／起きた・寝た／今日の予定／急ぎのやること
// - 読むのは GET /api/remote/summary（30秒ごと＋画面に戻ったとき）と小窓の状態（lib/widgetStatus.js：1秒ごと）
// - 書き込みは本体が遠くから許す操作だけ（backend/app/remote_access.py の REMOTE_WRITE_PATHS）
// - 習慣のタイマーはスマホからは始められない（本体が 423。PC の前で始める決まり）
// - 見た目は screens/shared/parts.jsx の部品（styles/soft-parts.css）と styles/phone.css
import { useState } from 'react'
import * as api from '../../api.js'
import { usePolling } from '../../lib/usePolling.js'
import { clockText, dueLabel, remainingCount, scheduleState, urgentItems } from '../../lib/phoneView.js'
import { isFromPhone, stripPhone, useLiveSeconds, useStopNotice, useWidgetStatus } from '../../lib/widgetStatus.js'
import { base, IconDice, IconLock, IconLockOpen, IconPlay, IconStop } from '../home/icons.jsx'
import { Capsule, Group, LargeTitle, Note, Pill, Row, SoftPage } from '../shared/parts.jsx'

const IconSun = (p) => (
  <svg {...base} {...p}><circle cx="12" cy="12" r="4" /><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4" /></svg>
)
const IconMoon = (p) => (
  <svg {...base} {...p}><path d="M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10z" /></svg>
)

const WEEK = ['日', '月', '火', '水', '木', '金', '土']
function dateTitle(day) {
  const d = new Date(`${day}T00:00:00`)
  if (Number.isNaN(d.getTime())) return '今日'
  return `${d.getMonth() + 1}月${d.getDate()}日（${WEEK[d.getDay()]}）`
}

function TimerGroup({ wst, quick, busy, run, onRoll }) {
  const sec = useLiveSeconds(wst)
  // 止めた直後（3秒）と、PC の小窓で何をやったか選んでいる間は「始める」を押せない（続けての押しで始まらないように）
  const stopped = useStopNotice(3000)
  const running = !!wst?.running
  const fromPhone = running && (wst.source === 'phone' || isFromPhone(wst.task))
  if (running) {
    return (
      <Group title="タイマー" foot={fromPhone ? 'iPhone のタイマー（Apps Script）で計測中です。止めるのはスマホのページから。' : 'PC の小窓で計測中です。'}>
        <Row title={stripPhone(wst.task) || '（タスク未選択）'} sub={<span className="ph-clock">{clockText(sec)}</span>}
             right={!fromPhone && (
               <Pill tone="danger" icon={<IconStop />} disabled={busy} onClick={() => run(() => api.stopWidgetTimer(), '止めて記録しました')}>止める</Pill>
             )} />
      </Group>
    )
  }
  return (
    <Group title="タイマー" foot={stopped?.awaiting ? '止めました。PC の小窓で「何をやった？」を選ぶと記録されます。'
      : wst && !wst.alive ? 'PC の小窓は閉じています。始めると PC で小窓が開きます。' : '始めると PC の小窓で計測します。習慣は PC の前で始めてください。'}>
      <div className="ph-quick">
        {quick.map((t) => (
          <Pill key={t} tone="tint" icon={<IconPlay />} disabled={busy || !!stopped}
                onClick={() => run(() => api.remoteStartTimer(t), `「${t}」を始めました`)}>{t}</Pill>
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
                          onClick={() => run(() => api.remoteStartTimer(study), `「${study}」を始めました`).then((ok) => ok && onClose())}>始める</Pill>} />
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
        <TimerGroup wst={wst} quick={summary?.quick || []} busy={busy} run={run} onRoll={roll} />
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
