// 「今日」タブの「まとめ」：その日がどうだったかを数字と短い文で
// 上：その日の状況を 4 つの数字で（勉強した時間・残りの空き時間・次の予定・残りのやること）
// 下：何に時間を使ったか（タイマーで記録した時間／PC で使ったアプリ／カメラ／支出）と、使いすぎの上限
// - 空き時間は「予定」と同じ数え方（dayModel.js：起きている時間のうち予定も記録もない時間）。以前のサマリーは
//   1日24時間から睡眠と予定を引いた数（記録した時間も「自由時間」に入る）で、「予定」の空き時間と数字が合わなかった
// - 以前の「今日のコメント」（絵文字つきの文）・「記録済み／未記録」の棒・カテゴリ別の棒（予定と記録が混ざった合計）はやめた
import { useEffect, useState } from 'react'
import * as api from '../../api.js'
import { fmtHM, fmtMinJa, hmToMin } from '../../lib/format.js'
import { isPlan, isRecord, itemSpans } from '../../lib/schedule.js'
import { runAction } from '../../lib/useAsyncAction.js'
import { gateProgress } from '../home/unlockConds.js'
import { Capsule, Group, Note, Row } from '../shared/parts.jsx'

// マイルールの判定（カテゴリ / PCアプリ名の部分一致 / 1日の支出上限）
export function checkRules(rules, stats) {
  const results = []
  for (const r of rules ?? []) {
    const max = parseInt(r.max_minutes, 10) || 0
    if (max <= 0) continue
    let used = 0
    if (r.kind === 'money_day') {
      used = Math.round(stats.money?.total ?? 0)   // 円
    } else if (r.kind === 'pc_app') {
      if (!r.key) continue
      for (const a of stats.pc_apps ?? []) {
        if (a.app.toLowerCase().includes(String(r.key).toLowerCase())) used += a.minutes
      }
    } else {
      if (!r.key) continue
      used = stats.categories?.[r.key] ?? 0
    }
    results.push({ ...r, used, max, over: used > max, isMoney: r.kind === 'money_day' })
  }
  return results
}

// PC のアプリ名（exe の名前）を分かる名前に。載っていないものはそのまま
const APP_NAMES = {
  code: 'VS Code', brave: 'Brave', chrome: 'Chrome', msedge: 'Edge', firefox: 'Firefox', claude: 'Claude',
  shadowversewb: 'Shadowverse', steamwebhelper: 'Steam', steam: 'Steam', discord: 'Discord', notion: 'Notion',
  windowsterminal: 'ターミナル', explorer: 'エクスプローラー', pythonw: 'このアプリ（小窓）', googledrivefs: 'Google ドライブ',
  slack: 'Slack', zoom: 'Zoom', teams: 'Teams', 'ms-teams': 'Teams', winword: 'Word', excel: 'Excel', powerpnt: 'PowerPoint',
}
export const appName = (a) => APP_NAMES[a] || a

// 長さ（分）。日をまたぐものは両側を足す（schedule.itemSpans）
const durOf = (it) => it.minutes || itemSpans(it).reduce((a, [s, e]) => a + e - s, 0)
// いまの予定か。日をまたぐものは今日の側（開始〜24:00）だけを見る（翌朝の側はその日の予定ではない）
const isNowIn = (it, nowMin) => {
  const [first] = itemSpans(it)
  return !!first && first[0] <= nowMin && nowMin < first[1]
}

// 数字 1 つ（見出し・大きな値・補足）
function Stat({ k, v, s, tone = '' }) {
  return (
    <div className={'dsm-stat' + (tone ? ' ' + tone : '')}>
      <p className="dsm-k">{k}</p>
      <p className="dsm-v sft-num">{v}</p>
      {s && <p className="dsm-s">{s}</p>}
    </div>
  )
}

// 横の細い棒つきの行（一番長いものを 100%）
function BarRow({ title, minutes, max, color }) {
  return (
    <div className="dsm-bar">
      <span className="dsm-bar-t">{title}</span>
      <span className="dsm-bar-v sft-num">{fmtMinJa(minutes)}</span>
      <span className="dsm-bar-track" aria-hidden="true">
        <i style={{ width: `${Math.max(2, (minutes / Math.max(max, 1)) * 100)}%`, background: color }} />
      </span>
    </div>
  )
}

function RulesGroup({ rules, stats, onSave, showToast }) {
  // 行の番号は rules の番号（削除に使う）。集計は 1 件ずつ（上限 0 の行も消せるように）
  const results = rules.map((r) => checkRules([r], stats ?? {})[0] ?? { ...r, used: 0, max: 0, over: false, isMoney: r.kind === 'money_day' })
  const [open, setOpen] = useState(false)
  const [kind, setKind] = useState('category')
  const [key, setKey] = useState('娯楽')
  const [max, setMax] = useState(120)
  const add = async () => {
    if (kind !== 'money_day' && !key) return
    await runAction(showToast, async () => {
      await onSave([...rules, { kind, key: kind === 'money_day' ? '支出' : key, max_minutes: max }])
      setOpen(false)
    }, '上限を追加しました')
  }
  const remove = async (i) => {
    await runAction(showToast, () => onSave(rules.filter((_, j) => j !== i)))
  }
  // 行の key：中身から作る（同じ中身が 2 つあれば 2 つ目に番号）。削除で行がずれても別の行と取り違えない
  const seen = {}
  const keyOf = (r) => {
    const k = `${r.kind}|${r.key}|${r.max_minutes}`
    seen[k] = (seen[k] ?? 0) + 1
    return seen[k] > 1 ? `${k}|${seen[k]}` : k
  }
  return (
    <Group title="使いすぎの上限" aside={rules.length ? `${rules.length}件` : null}
           foot="決めた上限を超えると、この画面の上に赤い知らせが出ます（制限はかかりません）。">
      {results.map((r, i) => (
        <Row key={keyOf(r)} title={r.isMoney ? '1日の支出' : `${r.kind === 'pc_app' ? 'PC：' : ''}${r.label || r.key}`}
             sub={r.isMoney ? `上限 ¥${r.max.toLocaleString()}・使った額 ¥${r.used.toLocaleString()}` : `上限 ${fmtMinJa(r.max)}・使った時間 ${fmtMinJa(r.used)}`}
             right={<>
               {r.over && <Capsule tone="red">超えています</Capsule>}
               <button type="button" className="dsm-link" onClick={() => remove(i)}>削除</button>
             </>} />
      ))}
      {!open ? (
        <Row title={<span className="dsm-linkt">上限を追加</span>} sub={rules.length ? null : '例：娯楽は1日2時間まで・Steam は1日1時間まで'} onClick={() => setOpen(true)} />
      ) : (
        <div className="dsm-form">
          <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="何の上限か">
            <option value="category">カテゴリ</option>
            <option value="pc_app">PCアプリ名</option>
            <option value="money_day">1日の支出（円）</option>
          </select>
          {kind === 'category' && (
            <select value={key} onChange={(e) => setKey(e.target.value)} aria-label="カテゴリ">
              {['娯楽', '気分転換', '生活', '移動', 'その他'].map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          )}
          {kind === 'pc_app' && <input type="text" value={key} onChange={(e) => setKey(e.target.value)} placeholder="例：steam" aria-label="アプリ名の一部" />}
          <input type="number" min="10" step="10" value={max} onChange={(e) => setMax(parseInt(e.target.value || 0, 10))} aria-label="上限" />
          <span className="dsm-unit">{kind === 'money_day' ? '円/日まで' : '分/日まで'}</span>
          <button type="button" className="dsm-link" onClick={add}>追加</button>
          <button type="button" className="dsm-link plain" onClick={() => setOpen(false)}>やめる</button>
        </div>
      )}
    </Group>
  )
}

export default function DaySummary({ ctx, wide }) {
  const { date, items, presence, settings, onSettingsChange, showToast, isToday, nowMin, model: m } = ctx
  const [sum, setSum] = useState(null)
  const [todo, setTodo] = useState(null)
  useEffect(() => {
    let alive = true
    api.getLifeSummary(date).then((d) => { if (alive) setSum(d) }).catch(() => {})
    return () => { alive = false }
  }, [date, items.length])
  useEffect(() => {
    if (!isToday) return undefined
    let alive = true
    api.getTodoToday().then((d) => { if (alive) setTodo(d) }).catch(() => {})
    return () => { alive = false }
  }, [isToday, date])

  const t = sum?.today
  const y = sum?.yesterday
  const rules = settings?.life_rules ?? []
  const results = t ? checkRules(rules, t) : []
  const saveRules = async (next) => onSettingsChange(await api.updateSettings({ life_rules: next }))

  // 1) 勉強した時間（前の日と比べる）。数える分（席にいた時間。ホームの「今日」と同じ）。計測した分は副に添える
  const study = t?.study_minutes ?? 0
  const studyMeasured = t?.study_measured_minutes ?? study
  const diff = study - (y?.study_minutes ?? 0)
  const studyS = !t ? '' : [diff === 0 ? '前の日と同じ' : `前の日より ${fmtMinJa(Math.abs(diff))} ${diff > 0 ? '多い' : '少ない'}`,
    studyMeasured !== study ? `計測 ${fmtMinJa(studyMeasured)}` : ''].filter(Boolean).join('・')

  // 2) 空き時間（今日はこのあと残っている分）
  const leftFree = m.gaps.reduce((a, g) => a + Math.max(0, g.e - Math.max(g.s, nowMin)), 0)

  // 3) 次の予定（今日）／その日の予定の数
  const plans = items.filter(isPlan)
  const cur = isToday ? plans.find((it) => isNowIn(it, nowMin)) : null
  const next = isToday ? plans.filter((it) => (hmToMin(it.start) ?? -1) > nowMin).sort((a, b) => a.start.localeCompare(b.start))[0] : null
  let nextStat
  if (!isToday) nextStat = { k: 'この日の予定', v: `${plans.length}件`, s: plans.length ? `${plans[0].start}〜${plans[plans.length - 1].end}` : '時刻のある予定はありません' }
  else if (cur) nextStat = { k: 'いまの予定', v: cur.title, s: `${cur.end} まで・あと ${fmtMinJa(Math.max(0, (hmToMin(cur.end) ?? nowMin) - nowMin))}` }
  else if (next) nextStat = { k: '次の予定', v: `${next.start} ${next.title}`, s: `あと ${fmtMinJa(hmToMin(next.start) - nowMin)}` }
  else nextStat = { k: '次の予定', v: 'ありません', s: `今日の予定はもう終わりです（寝る時刻 ${fmtHM(m.bed % 1440)}）` }

  // 4) 残りのやること（今日だけ。解除の条件と同じ：必須と、記録だけでない習慣）
  let todoStat = null
  const p = isToday ? gateProgress(todo) : null
  if (p) {
    todoStat = {
      k: '残りのやること',
      // 着手（min）は完了にも解除の条件にも数えない（本体の remaining に入る）
      v: p.left ? `${p.left}件` : 'ぜんぶ完了',
      // 0 件のまとまりは書かない（「必須 0/0」は壊れて見えるため）
      s: [p.must.total ? `必須 ${p.must.done}/${p.must.total}` : '',
          p.habits.total ? `習慣 ${p.habits.done}/${p.habits.total}${p.habits.started ? `（着手 ${p.habits.started}）` : ''}` : '']
        .filter(Boolean).join('・') || '今日の必須・習慣はありません',
      tone: p.left ? '' : 'done',
    }
  }

  // 下：タイマーで記録した時間（名前ごと）
  const recMap = new Map()
  for (const it of items) {
    if (!isRecord(it)) continue
    const k = it.title || it.category || '記録'
    recMap.set(k, (recMap.get(k) || 0) + durOf(it))
  }
  const recs = [...recMap.entries()].sort((a, b) => b[1] - a[1])
  const recTotal = recs.reduce((a, [, v]) => a + v, 0)
  const apps = (t?.pc_apps ?? []).filter((a) => a.minutes >= 3).slice(0, 5)
  const money = t?.money

  const stats = [
    { k: isToday ? '今日の勉強（席にいた時間）' : '勉強した時間（席にいた時間）', v: fmtMinJa(study), s: studyS },
    isToday
      ? { k: 'このあとの空き時間', v: fmtMinJa(leftFree), s: `今日の空き 合計 ${fmtMinJa(m.freeTotal)}` }
      : { k: '空き時間', v: fmtMinJa(m.freeTotal), s: `${m.gaps.length}つ・${fmtHM(m.wake)}〜${fmtHM(m.bed % 1440)} のうち` },
    nextStat,
    todoStat,
  ].filter(Boolean)

  return (
    <div className={'dsm' + (wide ? ' wide' : '')}>
      {results.filter((r) => r.over).map((r) => (
        <p key={r.key} className="dsm-alert">
          {r.isMoney ? `今日の支出が上限 ¥${r.max.toLocaleString()} を超えています（¥${r.used.toLocaleString()}）`
            : `「${r.label || r.key}」が上限 ${fmtMinJa(r.max)} を超えています（${fmtMinJa(r.used)}）`}
        </p>
      ))}
      <div className="dsm-stats" style={{ '--n': stats.length }}>
        {stats.map((s) => <Stat key={s.k} {...s} />)}
      </div>

      <div className="dsm-cols">
        <div className="dsm-stack">
          <Group title="記録した時間（タイマー・手入力）" aside={recTotal ? `合計 ${fmtMinJa(recTotal)}` : null}>
            {recs.length === 0
              ? <Note className="dsm-empty">まだありません。小窓のタイマーや「記録」から入ります。</Note>
              : recs.slice(0, 6).map(([k, v]) => <BarRow key={k} title={k} minutes={v} max={recs[0][1]} color="var(--label-2)" />)}
          </Group>
          {(presence?.enabled || (money?.count ?? 0) > 0) && (
            <Group>
              {presence?.enabled && (
                <Row title="カメラで席にいた時間" sub={presence.monitored_min ? `カメラが見ていた ${fmtMinJa(presence.monitored_min)} のうち ${presence.rate ?? 0}%` : 'まだ記録がありません'}
                     right={<span className="sft-num dsm-rv">{fmtMinJa(presence.present_min ?? 0)}</span>} />
              )}
              {(money?.count ?? 0) > 0 && (
                <Row title="支出" sub={`${money.count}件・${money.items.slice(0, 2).map((x) => x.detail).join('、')}`}
                     right={<span className="sft-num dsm-rv">¥{Math.round(money.total).toLocaleString()}</span>} />
              )}
            </Group>
          )}
        </div>
        <Group title="PC で使ったアプリ" aside={t?.pc_total_minutes ? `合計 ${fmtMinJa(t.pc_total_minutes)}` : null}>
          {apps.length === 0
            ? <Note className="dsm-empty">記録がありません（PC の記録は start_all で自動で動きます）。</Note>
            : apps.map((x) => <BarRow key={x.app} title={appName(x.app)} minutes={x.minutes} max={apps[0].minutes} color="var(--c-teal)" />)}
        </Group>
      </div>
      <RulesGroup rules={rules} stats={t} onSave={saveRules} showToast={showToast} />
    </div>
  )
}
