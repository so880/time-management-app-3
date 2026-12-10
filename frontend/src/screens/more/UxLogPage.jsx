// その他 › 操作の記録（UX ログの分析。2026-12-03）
// 記録（lib/uxlog.js が取り、本体が backend/data/uxlog に置いたもの）から、使いにくい所を数字で見る。
// 中身は tools/uxlog_report.py と同じ（本体の services/uxlog_analysis.py）。読むだけ（GET /api/ux/report。PC の中からだけ）
import { useState } from 'react'
import * as api from '../../api.js'
import { usePolling } from '../../lib/usePolling.js'
import { Group, Note, Row, Segmented } from '../shared/parts.jsx'

const PERIODS = [{ id: 1, label: '今日' }, { id: 7, label: '7日' }, { id: 30, label: '30日' }]
const PAD = { padding: 12 }   // 丸い面（Group）の中の余白。暗いテーマで背景の写真の上に文字を直接置かない
const LAYERS = [{ id: 'clicks', label: '押した位置' }, { id: 'moves', label: 'カーソル' }]

// 熱の図：升目ごとの数を濃さで（いちばん多い升目を 1 として割合に。画面の大きさの違いは本体で割合にそろえてある）
// 形は記録した画面の縦横の比（aspect）。高さは 360px まで
function Heat({ grid, cols, rows, aspect }) {
  const mx = Math.max(0, ...grid.flat())
  const ratio = aspect > 0 ? aspect : cols / rows
  return (
    <svg viewBox={`0 0 ${cols} ${rows}`} preserveAspectRatio="none" role="img" aria-label="熱の図"
         style={{ display: 'block', width: '100%', maxWidth: Math.round(360 * ratio), aspectRatio: String(ratio),
           border: '1px solid var(--separator)', borderRadius: 8 }}>
      {grid.flatMap((row, y) => row.map((v, x) => (v > 0 && (
        <rect key={`${x}-${y}`} x={x} y={y} width="1" height="1" fill="var(--c-orange)"
              opacity={Math.max(0.08, v / mx)}><title>{v}</title></rect>
      ))))}
    </svg>
  )
}

function Hours({ hours }) {
  const mx = Math.max(1, ...hours)
  return (
    <div style={{ display: 'flex', alignItems: 'flex-end', gap: 2, height: 64 }} aria-label="時間帯ごとの押した回数">
      {hours.map((n, h) => (
        <div key={h} title={`${h}時：${n} 回`} style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', height: '100%', justifyContent: 'flex-end' }}>
          <div style={{ width: '100%', height: `${(n / mx) * 100}%`, minHeight: n ? 2 : 0, background: 'var(--c-indigo)', borderRadius: 2 }} />
          <span className="caption" style={{ fontSize: 9 }}>{h % 6 === 0 ? h : ''}</span>
        </div>
      ))}
    </div>
  )
}

export default function UxLogPage({ showToast }) {
  const [days, setDays] = useState(7)
  const [rep, setRep] = useState(null)
  const [cfg, setCfg] = useState(null)
  const [err, setErr] = useState('')
  const [screen, setScreen] = useState('')
  const [layer, setLayer] = useState('clicks')

  usePolling((alive) => {
    api.getUxConfig().then((c) => { if (alive()) setCfg(c) }).catch(() => {})
    api.getUxReport(days).then((r) => { if (alive()) { setRep(r); setErr('') } })
      .catch((e) => { if (alive()) setErr(e.message) })
  }, 60000, [days])

  const copy = (text, what) => {
    navigator.clipboard?.writeText(text).then(() => showToast(`${what}をコピーしました`), () => showToast('コピーできませんでした'))
  }

  if (err) return <Note>{err}</Note>
  if (!rep) return <div className="caption">読み込み中…</div>
  const heatKeys = Object.keys(rep.heat).sort((a, b) => rep.heat[b].clicks.flat().reduce((s, v) => s + v, 0) - rep.heat[a].clicks.flat().reduce((s, v) => s + v, 0))
  const hs = rep.heat[screen] ? screen : heatKeys[0]
  const heat = hs ? rep.heat[hs] : null
  const t = rep.totals

  return (
    <div className="page-anim">
      <Group>
        <div style={PAD}>
          {cfg && !cfg.enabled && <Note>記録はオフです。その他 › 設定 › 操作の記録 でオンにすると、ここに集まります。</Note>}
          <Segmented items={PERIODS} value={days} onChange={setDays} label="期間" />
          <p className="caption u-mt6">
            {rep.period.from}〜{rep.period.to}：押した {t.clicks} 回・記録 {t.events} 件・画面を開いた回数 {t.sessions}・エラー {t.errors} 件
          </p>
        </div>
      </Group>

      <Group title="直すとよさそうな所" foot="点数＝連打・反応の遅さ・押しても何も起きない・エラー・手順の多さ・すぐ戻る往復から計算（高いほど先に直す）">
        {rep.suggestions.length === 0 && <Row title="目立つ困りごとはまだありません" sub="しばらく使ってから見てください" />}
        {rep.suggestions.map((s, i) => (
          <Row key={i} lead={<span className="sft-num">{s.score}</span>} title={s.text} sub={`試す直し方：${s.hint}`} />
        ))}
      </Group>

      {heat && (
        <Group title="熱の図" aside={heat.screen_ja}
               foot={`画面全体を横 ${heat.cols}×縦 ${heat.rows} に分け、濃いほど多い（画面の大きさが違っても割合で重ねています）`}>
          <div style={PAD}>
            <div className="edit-row">
              <select value={hs} onChange={(e) => setScreen(e.target.value)} aria-label="画面">
                {heatKeys.map((k) => <option key={k} value={k}>{rep.heat[k].screen_ja}</option>)}
              </select>
              <Segmented items={LAYERS} value={layer} onChange={setLayer} label="重ねるもの" />
            </div>
            <Heat grid={heat[layer]} cols={heat.cols} rows={heat.rows} aspect={heat.aspect} />
          </div>
        </Group>
      )}

      <Group title="画面ごとの押した回数の多い部品">
        {rep.screens.map((sc) => (
          <Row key={sc.screen} title={`${sc.screen_ja}（${sc.clicks} 回）`}
               sub={sc.top.map((x) => `${x.el} ${x.clicks}${x.avg_react_ms != null ? `・${(x.avg_react_ms / 1000).toFixed(1)}秒` : ''}${x.rage_bursts ? `・連打${x.rage_bursts}` : ''}${x.dead ? `・空振り${x.dead}` : ''}`).join(' ／ ')} />
        ))}
      </Group>

      <Group title="よくある操作の流れ" foot="前の操作の完了（または2分以上の間）から、その操作が終わるまでに押した回数と時間">
        {rep.flows.length === 0 && <Row title="まだありません" />}
        {rep.flows.map((f) => (
          <Row key={f.goal} title={f.label} right={`${f.count} 回`}
               sub={`平均 ${f.avg_clicks} 回押し（最大 ${f.max_clicks}）・中央値 ${f.median_sec} 秒`} />
        ))}
      </Group>

      <Group title="困りごとの合図">
        {rep.problems.rage.slice(0, 5).map((x) => <Row key={'r' + x.screen + x.el} title={`連打：${x.screen_ja}「${x.el}」`} right={`${x.bursts} 回`} />)}
        {rep.problems.dead.slice(0, 5).map((x) => <Row key={'d' + x.screen + x.el} title={`押しても何も起きない：${x.screen_ja}「${x.el}」`} right={`${x.count} 回`} />)}
        {rep.problems.errors.slice(0, 5).map((x, i) => <Row key={'e' + i} title={`エラー：${x.screen_ja} ${x.kind} ${x.method ?? ''} ${x.path ?? ''} ${x.status ?? ''}`} right={`${x.count} 回`} />)}
        {rep.back_forth.slice(0, 5).map((x) => <Row key={'b' + x.visited + x.back_to} title={`すぐ戻る：${x.visited_ja} → ${x.back_to_ja}`} right={`${x.count} 回`} />)}
        {!rep.problems.rage.length && !rep.problems.dead.length && !rep.problems.errors.length && !rep.back_forth.length && <Row title="まだありません" />}
      </Group>

      <Group title="時間帯ごとの使い方" aside="押した回数">
        <div style={PAD}><Hours hours={rep.hours} /></div>
      </Group>

      <Group foot="同じ分析は PC で backend\venv\Scripts\python.exe tools\uxlog_report.py --days 7 でも出せます（--json で JSON）。">
        <div style={PAD} className="edit-row">
          <button type="button" className="small" data-ux="uxlog.copy-text" onClick={() => copy(rep.text, '分析の文章')}>文章をコピー</button>
          <button type="button" className="small" data-ux="uxlog.copy-json" onClick={() => { const { text: _t, ...j } = rep; copy(JSON.stringify(j), 'JSON') }}>JSON をコピー</button>
        </div>
      </Group>
    </div>
  )
}
