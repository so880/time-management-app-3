// マネータブの図：今月の予算のドーナツ・通常支出の内訳のドーナツ・月ごとの使用率・集計と推移
// 色は意味だけ（styles/tokens.css の変数）：残り＝緑、使った分＝落ち着いた灰と青、仕送りを超えたらオレンジ
import { useEffect, useRef } from 'react'
import { periodTotal, seriesForPeriod, yen } from '../../../money/logic.js'
import { LineChart } from '../../../money/charts.jsx'
import { Note, Pill, Segmented } from '../parts.jsx'
import { IconYen } from '../icons.jsx'
import { useMoney } from './MoneyContext.js'

const hasAllowance = (allowance) => allowance != null && allowance !== ''
const allowText = (allowance) => (hasAllowance(allowance) ? `仕送り ${yen(Number(allowance))}` : '仕送りを入力')

// 月ごとの使用率。超えた月だけ落ち着いた警告色、ほかは静かに
export function UsageBars() {
  const { usage, ym } = useMoney()
  // 右端（今月）が見えるように、最初は右へ寄せておく
  const ref = useRef(null)
  const n = usage.months?.length ?? 0
  useEffect(() => { if (ref.current) ref.current.scrollLeft = ref.current.scrollWidth }, [n])
  if (usage.allowance == null) return <Note>仕送りを保存すると、月ごとの使用率が出ます。</Note>
  return (
    <div ref={ref} className="msf-usage muted" role="list">
      {usage.months.map((o, i) => {
        const pct = o.pct || 0
        const tone = pct > 100 ? 'over' : 'ok'
        return (
          <div key={o.ym} role="listitem" className={'msf-ub ' + tone + (o.ym === ym ? ' now' : '')} style={{ '--h': Math.min(pct, 150) / 150, '--i': i }}
               title={`${o.label} ${yen(o.total)}・${pct <= 100 ? `残り ${yen(usage.allowance - o.total)}` : `超過 ${yen(o.total - usage.allowance)}`}`}>
            <span className="msf-ub-pct sft-num">{Math.round(pct)}%</span>
            <span className="msf-ub-track"><span className="msf-ub-fill" /><span className="msf-ub-100" /></span>
            {/* 1 月と左端だけ年を付ける（ほかは月だけ） */}
            <span className="msf-ub-l">{i === 0 || /年1月$/.test(o.label) ? o.label.replace('年', '年\n') : o.label.replace(/^\d+年/, '')}</span>
          </div>
        )
      })}
    </div>
  )
}

// 集計と推移（期間の切り替え・通常支出の線・カテゴリの棒）
export function Trend() {
  const { entries, period, setPeriod, bd, bdMax } = useMoney()
  return (
    <>
      <div className="msf-trend-top">
        <Segmented label="期間" value={period} onChange={setPeriod}
                   items={[{ id: 'month', label: '今月' }, { id: 'year', label: '今年' }, { id: 'all', label: '全期間' }]} />
        <p className="msf-trend-total"><span>通常支出の合計</span><strong className="sft-num">{yen(periodTotal(entries, period))}</strong></p>
      </div>
      <div className="msf-chart"><LineChart series={seriesForPeriod(entries, period)} /></div>
      {bd.length > 0 && (
        <div className="msf-bd">
          {bd.map((b) => (
            <div key={b.category} className="msf-bd-row">
              <span className="msf-bd-l">{b.category}</span>
              <span className="msf-bd-track"><span style={{ width: `${Math.max(2, (b.amount / bdMax) * 100)}%` }} /></span>
              <span className="msf-bd-v sft-num">{yen(b.amount)}<span>{Math.round(b.pct)}%</span></span>
            </div>
          ))}
        </div>
      )}
    </>
  )
}

// 今月の予算（仕送り）を 1 つの大きなドーナツで。固定費・サブスク／通常支出／残り。真ん中に「あと ¥…」
export function BudgetDonut({ allowRef, onAllow }) {
  const { st, ss, allowance } = useMoney()
  const has = hasAllowance(allowance)
  const A = has ? Number(allowance) : 0
  const used = st.total + ss.monthly
  const over = has && used > A
  const rest = has ? Math.max(0, A - used) : 0
  const scale = has ? Math.max(A, used) || 1 : used || 1
  const parts = [
    { key: 'fix', label: '固定費・サブスク', amount: ss.monthly, color: 'color-mix(in srgb, var(--label) 42%, transparent)', sub: `${ss.count}件・月あたり` },
    { key: 'use', label: '通常支出', amount: st.total, color: over ? 'var(--c-orange)' : 'var(--tint)', sub: `${st.count}件` },
    ...(has && !over ? [{ key: 'rest', label: '残り', amount: rest, color: 'var(--c-green)', sub: 'あと使える目安' }] : []),
  ]
  const R = 112
  const C = 2 * Math.PI * R
  let acc = 0
  return (
    <section className={'msf-budget' + (over ? ' over' : '')} aria-label="今月の予算">
      <svg viewBox="0 0 280 280" className="msf-budget-svg" role="img"
           aria-label={has ? `仕送り ${yen(A)} のうち ${yen(used)} を使用、${over ? `超過 ${yen(used - A)}` : `残り ${yen(rest)}`}` : '仕送りが未設定'}>
        <circle cx="140" cy="140" r={R} fill="none" stroke="var(--fill-2)" strokeWidth="30" />
        {parts.map((p, i) => {
          const len = (p.amount / scale) * C
          if (len <= 0) return null
          const el = (
            <circle key={p.key} cx="140" cy="140" r={R} fill="none" stroke={p.color} strokeWidth="30"
                    strokeDasharray={`${Math.max(0.5, len - 3)} ${C}`} strokeDashoffset={-acc} transform="rotate(-90 140 140)"
                    className="msf-donut-seg" style={{ '--i': i }}>
              <title>{p.label} {yen(p.amount)}</title>
            </circle>
          )
          acc += len
          return el
        })}
        <text x="140" y="118" textAnchor="middle" className="msf-bd-k">{!has ? '仕送り未設定' : over ? '仕送りを超えています' : '今月あと使える'}</text>
        <text x="140" y="160" textAnchor="middle" className={'msf-bd-big' + (over ? ' over' : '')}>{has ? yen(over ? used - A : rest) : yen(used)}</text>
        <text x="140" y="188" textAnchor="middle" className="msf-bd-s">{has ? `仕送り ${yen(A)}` : '今月の支出'}</text>
      </svg>
      <div className="msf-budget-side">
        <ul className="msf-budget-legend">
          {parts.map((p) => (
            <li key={p.key}>
              <i style={{ background: p.color }} />
              <span className="msf-bl-l">{p.label}<em>{p.sub}</em></span>
              <span className="msf-bl-v sft-num">{yen(p.amount)}</span>
              <span className="msf-bl-p sft-num">{has ? `${Math.round((p.amount / (A || 1)) * 100)}%` : ''}</span>
            </li>
          ))}
          {over && (
            <li className="over"><i className="msf-bl-over" /><span className="msf-bl-l">超過<em>仕送りを超えた分</em></span>
              <span className="msf-bl-v sft-num">{yen(used - A)}</span><span className="msf-bl-p" /></li>
          )}
        </ul>
        <Pill btnRef={allowRef} tone="text" className="sm msf-allow-btn2" icon={<IconYen />} onClick={onAllow}>{allowText(allowance)}を変更</Pill>
      </div>
    </section>
  )
}

// カテゴリの割合（ドーナツ）。上位 6 つ＋ほか
const DONUT_COLORS = ['var(--tint)', 'var(--c-green)', 'var(--c-orange)', 'var(--c-purple)', 'var(--c-teal)', 'var(--c-pink)', 'var(--c-gray)']
export function Donut({ small = false }) {
  const { bd, period } = useMoney()
  const total = bd.reduce((a, b) => a + b.amount, 0)
  const top = bd.slice(0, 6)
  const restAmt = bd.slice(6).reduce((a, b) => a + b.amount, 0)
  const parts = restAmt > 0 ? [...top, { category: 'ほか', amount: restAmt, pct: (restAmt / (total || 1)) * 100 }] : top
  const R = 70
  const C = 2 * Math.PI * R
  let acc = 0
  const gap = parts.length > 1 ? 3 : 0
  const pLabel = period === 'year' ? '今年' : period === 'all' ? '全期間' : '今月'
  if (total <= 0) return <Note>{pLabel}の通常支出はまだありません。</Note>
  return (
    <div className={'msf-donut' + (small ? ' small' : '')}>
      <svg viewBox="0 0 180 180" className="msf-donut-svg" role="img" aria-label={`${pLabel}のカテゴリの割合`}>
        <circle cx="90" cy="90" r={R} fill="none" stroke="var(--fill-2)" strokeWidth="22" />
        {parts.map((p, i) => {
          const len = (p.amount / total) * C
          const seg = (
            <circle key={p.category} cx="90" cy="90" r={R} fill="none" stroke={DONUT_COLORS[i % DONUT_COLORS.length]} strokeWidth="22"
                    strokeDasharray={`${Math.max(0.5, len - gap)} ${C}`} strokeDashoffset={-acc} transform="rotate(-90 90 90)"
                    className="msf-donut-seg" style={{ '--i': i }}>
              <title>{p.category} {yen(p.amount)}（{Math.round(p.pct)}%）</title>
            </circle>
          )
          acc += len
          return seg
        })}
        <text x="90" y="84" textAnchor="middle" className="msf-donut-l">{pLabel}</text>
        <text x="90" y="108" textAnchor="middle" className="msf-donut-v">{yen(total)}</text>
      </svg>
      <ul className="msf-donut-legend">
        {parts.map((p, i) => (
          <li key={p.category}>
            <i style={{ background: DONUT_COLORS[i % DONUT_COLORS.length] }} />
            <span className="msf-dl-c">{p.category}</span>
            <span className="msf-dl-p sft-num">{Math.round(p.pct)}%</span>
            <span className="msf-dl-v sft-num">{yen(p.amount)}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}
