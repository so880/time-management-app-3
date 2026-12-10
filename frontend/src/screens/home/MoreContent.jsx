// 「ほかの情報」シートの中身（目標・まとめ・期限・週単位・目標まで・今週の勉強・推移）
// データと操作は home（HomeIos.jsx。study・day・todo のまとまり）から受け取る
import { useState } from 'react'
import * as api from '../../api.js'
import { daysBetween, fmtMD } from '../../lib/format.js'
import { runAction, useAsyncAction } from '../../lib/useAsyncAction.js'
import { useToday } from '../../lib/useToday.js'
import { confirmCheck } from './model.js'
import { RECENT_DAYS } from '../../lib/studyDays.js'
import RemainTime from './RemainTime.jsx'
import Stepper from './Stepper.jsx'
import HBar from './HBar.jsx'
import TrendChart from './TrendChart.jsx'
import { HmGroup, HmRow, Check } from './parts.jsx'
import { IconChevronDown, IconChevronRight, IconSparkles } from './icons.jsx'

export default function MoreContent({ home, onClose }) {
  const { state, settings, showToast, onOpenPage, cam, study, day, todo } = home
  const { brief, setBrief, dueSoon } = day
  const { check, periodic, periodicDue } = todo
  const {
    todayMin, todayMeasuredMin, target, streak, recentDays, presence, goals, h, m, setH, setM, lockTarget,
    weekDays, weekMax, weekTotal, bars, dayRates, recent,
  } = study
  const today = useToday()
  const [trendOpen, setTrendOpen] = useState(false)
  const [runPlan, planBusy] = useAsyncAction(showToast)

  const dueGroup = dueSoon.length > 0 && (
    <HmGroup title="期限が近い項目">
      {dueSoon.map((a) => (
        <HmRow key={a.id} title={a.title}
             sub={<span className={a.daysLeft <= 0 ? 'hm-red' : ''}>{a.daysLeft <= 0 ? '今日締切' : `あと${a.daysLeft}日`}</span>}
             trail={(
               <select className="hm-select" value={String(a.progress)} aria-label={`${a.title} の進み具合`}
                       onChange={(e) => runAction(showToast, async () => {
                         await api.updateAssignmentFields(a, { progress: parseInt(e.target.value, 10) })
                         setBrief(await api.getBriefing())
                       })}>
                 {[0, 25, 50, 75, 100].map((p) => <option key={p} value={p}>{p === 100 ? '完了' : `${p}%`}</option>)}
               </select>
             )} />
      ))}
    </HmGroup>
  )
  const periodicGroup = periodic.length > 0 && (
    <HmGroup title={<>週単位・不定期{periodicDue > 0 && <span className="hm-cap orange">そろそろ {periodicDue}</span>}</>} label="週単位・不定期">
      {periodic.map((p) => (
        <HmRow key={p.id} as="label" className={p.checkedToday ? 'is-done' : ''}
             lead={<Check checked={p.checkedToday} label={p.title}
                          onChange={p.checkedToday ? (e) => check(p.id, e.target.checked) : confirmCheck(p.title, (on) => check(p.id, on))} />}
             title={<>{p.title}{p.due && !p.checkedToday && <span className="hm-cap orange">そろそろ</span>}</>}
             sub={`${p.everyDays > 0 ? `${p.everyDays}日ごと` : '不定期'}${p.lastDone ? `・前回 ${p.daysSince}日前` : '・未実施'}`} />
      ))}
    </HmGroup>
  )

  // 今日の目標（未確定ならステッパー、確定後は値だけ）
  const targetGroup = !state.target_locked && (
    <HmGroup title="今日の目標" footer="確定すると今日は変えられません。ゲームの解除には目標の達成が必要です">
      <div className="hm-row hm-target">
        <Stepper label="時間" value={h} onChange={setH} min={0} max={16} step={1} />
        <Stepper label="分" value={m} onChange={setM} min={0} max={45} step={15} />
        <button type="button" className="hm-text hm-strong" onClick={lockTarget}>{h}時間{m}分で確定</button>
      </div>
    </HmGroup>
  )
  const studyGroup = (
    <HmGroup title="今日の勉強">
      <HmRow className="hm-kv" title="目標" trail={`${target}分${state.target_locked ? '' : '（仮）'}`} />
      <HmRow className="hm-kv" title="今日（席にいた時間）"
             sub={[todayMeasuredMin !== todayMin ? `計測 ${todayMeasuredMin}分` : '', brief ? `昨日 ${brief.study.yesterday_min}分` : ''].filter(Boolean).join('・') || null}
             trail={`${todayMin}分`} />
      <HmRow className="hm-kv" title="まだ勉強できる時間" trail={<RemainTime settings={settings} />} />
      <HmRow className="hm-kv" title={`直近${RECENT_DAYS}日で勉強した日`} sub={streak > 0 ? `いま ${streak}日続いています` : null}
             trail={`${recentDays}日`} />
      <HmRow className="hm-kv" title="気分転換" trail={`${study.refreshMin}分`} />
      {cam?.enabled && (
        <button type="button" className="hm-row hm-row-btn hm-disclosure hm-kv" onClick={() => { onClose(); onOpenPage('presence') }}>
          <span className="hm-row-body"><span className="hm-row-title">在席{cam.monitor ? '（判定中）' : ''}</span></span>
          <span className="hm-row-trail">{presence?.rate != null ? `${presence.rate}%` : '–'}<IconChevronRight className="hm-ic-s" /></span>
        </button>
      )}
    </HmGroup>
  )

  // 作っている間は押しても 2 回目は動かない。まとめは関数で更新する（作っている間に読み直されたまとめを消さない）
  const makePlan = () => runPlan(async () => {
    const x = await api.makeAiDayPlan()
    setBrief((b) => (b ? { ...b, ai_plan: x.text } : b))
  }, '', 'AIプランの生成に失敗しました')
  const summarySection = (
    <div className="hm-sec" aria-label="まとめ">
      {brief && (brief.holiday_name || brief.overridden || brief.job_conflicts > 0) && (
        <div className="hm-caps">
          {brief.holiday_name && <span className="hm-cap">{brief.holiday_name}</span>}
          {brief.overridden && <span className="hm-cap">振替日程</span>}
          {brief.job_conflicts > 0 && <span className="hm-cap orange">就活日程の被り {brief.job_conflicts}件</span>}
        </div>
      )}
      {!brief ? <HmGroup title="まとめ" label="今日のまとめ"><HmRow className="is-empty" title="読み込み中…" /></HmGroup> : (
        <HmGroup title="まとめ" label="今日のまとめ">
          <HmRow className="hm-kv" title="授業" trail={brief.classes.length === 0 ? 'なし' : brief.classes.map((c) => `${c.start} ${c.title}`).join(' / ')} />
          {brief.jobs.length > 0 && (
            <HmRow className="hm-kv" title="就活" trail={brief.jobs.map((j) => `${fmtMD(j.date, true)} ${j.company ?? ''} ${j.label}`.trim()).join(' / ')} />
          )}
          {presence?.enabled && presence.monitored_min > 0 && (
            <HmRow className="hm-kv" title="在席" sub={`在席 ${presence.present_min}分／監視 ${presence.monitored_min}分`} trail={`${presence.rate}%`} />
          )}
          <button type="button" className="hm-row hm-row-btn" onClick={makePlan} disabled={planBusy}>
            <span className="hm-row-lead"><IconSparkles className="hm-ic-s" /></span>
            <span className="hm-row-body"><span className="hm-row-title">
              {planBusy ? 'プランを考え中…' : brief.ai_plan ? 'プランを作り直す' : '今日のプランを AI に作らせる'}
            </span></span>
          </button>
          {brief.ai_plan && <div className="hm-row hm-plan">{brief.ai_plan}</div>}
        </HmGroup>
      )}
      {brief?.ai_plan && <p className="hm-gf">Google カレンダーの「やること」にも載ります</p>}
    </div>
  )
  const goalsGroup = goals.length > 0 && (
    <HmGroup title="目標まで">
      {goals.map((g, i) => {
        const n = daysBetween(today, g.date)
        const days = Number.isNaN(n) ? 0 : Math.max(n, 0)
        const hours = parseInt(g.hours ?? 2, 10)
        return (
          <HmRow key={`${i}:${g.name}`} title={g.name} sub={`${g.date}・残り作業 ${days * hours}時間`}
               trail={<span className="hm-goal">あと <b>{days}</b> 日</span>} />
        )
      })}
    </HmGroup>
  )
  const weekGroup = (
    <HmGroup title="今週の勉強（席にいた時間）" footer={`合計 ${weekTotal}分（計測 ${weekDays.reduce((a, x) => a + x.measured, 0)}分）`}>
      <div className="hm-week" role="img" aria-label={weekDays.map((x) => `${x.label} ${x.min}分（計測 ${x.measured}分）`).join('、')}>
        {weekDays.map((x) => (
          <div key={x.key} className={'hm-wcol' + (x.isToday ? ' today' : '')}>
            <span className="hm-wval">{x.min > 0 ? x.min : ''}</span>
            <span className="hm-wbar" style={{ height: `${Math.max(4, (x.min / weekMax) * 48)}px` }} />
            <span className="hm-wday">{x.label}</span>
          </div>
        ))}
      </div>
    </HmGroup>
  )
  const trendGroup = (
    <HmGroup label="消化率と最近14日">
      <button type="button" className="hm-row hm-row-btn hm-disclosure" aria-expanded={trendOpen} onClick={() => setTrendOpen(!trendOpen)}>
        <span className="hm-row-body"><span className="hm-row-title">消化率と最近14日</span></span>
        <span className="hm-row-trail">{trendOpen ? <IconChevronDown className="hm-ic-s" /> : <IconChevronRight className="hm-ic-s" />}</span>
      </button>
      {trendOpen && (
        <div className="hm-row hm-trend">
          {bars.map((b) => <HBar key={b.label} {...b} />)}
          {dayRates.some((x) => x.rate != null) && (
            <>
              <p className="hm-gh">習慣の達成率（直近7日）</p>
              {dayRates.map((x) => <HBar key={x.date} label={x.label} pct={x.rate} />)}
            </>
          )}
          {recent.length > 0 && (
            <>
              <p className="hm-gh">勉強分（緑）・習慣の達成率（青）・✓ ノルマ達成</p>
              <TrendChart data={recent} />
            </>
          )}
        </div>
      )}
    </HmGroup>
  )

  return (
    <>
      {targetGroup}
      {studyGroup}
      {summarySection}
      {dueGroup}
      {periodicGroup}
      {goalsGroup}
      {weekGroup}
      {trendGroup}
    </>
  )
}
