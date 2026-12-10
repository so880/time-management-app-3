// その他 › やること：シート（Google スプレッドシート）のやることを全部見る画面（2026-12-03 依頼者の決定 2 の案B）
// - 上から：シートの状態（最後に読んだ時刻・読み直す・送信待ち）→ 問い → 答えが要るもの → スマホで完了にしたもの →
//   締め切りが近いもの（1段目・今日やる分）→ 今週（2段目）→ 先のもの（3段目・たたむ）→ やることに付いていない記録 → 思考メモ
// - シートのやることは並べて出すだけで、解除の条件には入らない（制限・数え方の判定には使わない）
// - 書く操作（完了・まだ・メモ・付ける・答え）は PC の中からだけ（スマホのホームからは本体が 403）
import { useState } from 'react'
import * as api from '../../api.js'
import {
  REFUSED_TEXT, TIER_LABEL, canWrite, fetchedText, needChoices, needKey, needKind, needText, rowSub, stateText, stateTone, todayTally,
} from '../../lib/sheet.js'
import { useSheet } from '../../lib/useSheet.js'
import { useAsyncAction } from '../../lib/useAsyncAction.js'
import { usePolling } from '../../lib/usePolling.js'
import { fmtMD } from '../../lib/format.js'
import { Capsule, Group, Note, Pill, Row } from '../shared/parts.jsx'
import SheetAsks from '../shared/SheetAsks.jsx'
import SheetComplete from '../shared/SheetComplete.jsx'

const MEMO_MAX = 2000   // 本体の sheet_sync.MEMO_MAX と同じ

const STATE_LABEL = { ok: 'つながっています', stale: '古い内容', error: '読めません', not_set: '未設定', old_gas: '古い版',
                      token: '合言葉が違います', off: 'オフ', loading: '読み込み中' }

// やることにかけた時間（日ごと・合計）。押したときだけ読む
function TimeHistory({ id }) {
  const [h, setH] = useState(null)
  usePolling((isAlive) => {
    api.getSheetTaskTime(id).then((x) => { if (isAlive()) setH(x) }).catch(() => { if (isAlive()) setH({ failed: true }) })
  }, 60000, [id], { refreshOn: ['fc-sheet-changed'] })
  if (!h) return <Note>読み込み中…</Note>
  if (h.failed) return <Note>時間を読めませんでした</Note>
  if (!h.days?.length) return <Note>アプリで計測した時間はまだありません</Note>
  return (
    <Note className="sht-hist">
      アプリで計測：数えた 計 {h.credited}分（計測 {h.measured}分）／
      {h.days.map((d) => `${fmtMD(d.date)} ${d.credited}分`).join('・')}
    </Note>
  )
}

export default function SheetPage({ showToast }) {
  const sheet = useSheet(showToast)
  const { view, setView, reload, start, openComplete } = sheet
  const [run, busy] = useAsyncAction(showToast)
  const [memo, setMemo] = useState('')
  const [open3, setOpen3] = useState(false)
  const [timeOf, setTimeOf] = useState('')
  const [linkable, setLinkable] = useState([])
  const [linkTo, setLinkTo] = useState({})
  usePolling((isAlive) => {
    api.getSheetLinkable().then((r) => { if (isAlive()) setLinkable(r.logs ?? []) }).catch(() => {})
  }, 60000, [], { refreshOn: ['fc-sheet-changed', 'fc-widget-changed'] })

  if (!view) return <div className="sheet-page"><Note>読み込み中…</Note></div>
  const writable = canWrite(view)
  const tally = todayTally(view)
  const msg = stateText(view)
  const choosable = [...(view.today_tasks ?? []).filter((t) => !t.done && t.name), ...(view.tier2 ?? []), ...(view.tier3 ?? [])]

  const taskRow = (t, { today = false } = {}) => (
    <div key={t.id} className={'sht-item' + (t.done ? ' is-done' : '') + (t.urgent ? ' is-urgent' : '')}>
      <Row title={<>{t.name || t.id}{t.done && <Capsule tone="green">{t.sending ? '送っています' : '済み'}</Capsule>}</>}
           sub={t.done ? null : t.complete_refused ? REFUSED_TEXT : rowSub(t, view.today) || null}
           right={!t.done && !t.complete_refused && (
             <span className="sht-row-acts">
               <Pill className="sm" tone="text" data-ux="sheet.time" onClick={() => setTimeOf((x) => (x === t.id ? '' : t.id))}
                     aria-expanded={timeOf === t.id}>時間</Pill>
               <Pill className="sm" tone="tint" data-ux="sheet.start" onClick={() => start(t)}>開始</Pill>
               {writable && <Pill className="sm" tone="green" data-ux="sheet.complete" onClick={() => openComplete(t)}>完了</Pill>}
             </span>
           )} />
      {timeOf === t.id && <TimeHistory id={t.id} />}
      {today && t.dup && <Note>シートで同じ ID の行が2つあります。写しが次の回に下の行の番号を振り直すまで、時間は送らずに待ちます</Note>}
    </div>
  )

  const resolve = (n, answer) => run(() => api.resolveSheet(needKind(n), needKey(n), answer), '答えを受け付けました')
  const clearPending = (p) => run(() => api.clearSheetPending(p.id), (r) => (r.sent ? 'シートの保留を外しました' : 'シートの保留を外します（裏で送ります）'))
  const sendMemo = async () => {
    const r = await run(() => api.addSheetMemo(memo.trim()), (x) => (x.sent ? '思考メモをシートに足しました' : '思考メモを受け付けました（シートへは裏で送ります）'))
    if (r.ok) setMemo('')
  }
  const link = (lg) => run(() => api.linkSheetLog(lg.log_id, linkTo[lg.log_id]), 'やることに付けました。数えた分をシートに足します')

  return (
    <div className="sheet-page">
      <Group title="シート" aside={<Capsule tone={stateTone(view)}>{STATE_LABEL[view.state] || view.state}</Capsule>}
             foot="シートのやることは並べて出すだけで、解除の条件には入りません。">
        <Row title={fetchedText(view)} sub={msg || null}
             right={<Pill className="sm" tone="text" data-ux="sheet.reload" onClick={reload} disabled={busy}>読み直す</Pill>} />
        {view.day_stale && <Row title="今日のシートをまだ読めていません" sub="前の日の締め切りが近いものを出しています" />}
        {view.outbox_count > 0 && <Row title={`送信待ち ${view.outbox_count} 件`} sub="つながりしだい順に送ります（送るまで消えません）" />}
        {view.events_error && <Row title="予定のタブを読めません" sub={view.events_error} />}
      </Group>

      <SheetAsks view={view} setView={setView} showToast={showToast} onOpenComplete={openComplete} />

      {(view.need_answer ?? []).length > 0 && (
        <Group title="答えが要るもの" foot="送ったか分からないもの・シートの名前が変わっていたもの・断られたものです。答えるまで送りません。">
          {view.need_answer.map((n) => {
            const t = needText(n)
            return (
              <Row key={`${needKind(n)}-${needKey(n)}`} title={t.title} sub={[t.what, t.error].filter(Boolean).join('・')}
                   right={<span className="sht-row-acts">{needChoices(n).map((c) => (
                     <Pill key={c.answer} className="sm" tone={c.answer === 'drop' ? 'text' : 'tint'} disabled={busy}
                           data-ux={`sheet.resolve-${c.answer}`}
                           onClick={() => resolve(n, c.answer)}>{c.label}</Pill>
                   ))}</span>} />
            )
          })}
        </Group>
      )}

      {(view.pending ?? []).length > 0 && (
        <Group title="スマホで完了にしたもの" foot="PC で確かめてから完了にします。「まだ」でシートの保留を外します。">
          {view.pending.map((p) => (
            <Row key={p.id} title={p.name || p.id}
                 sub={[p.at ? `${String(p.at).slice(5, 16).replace('-', '/')} に完了` : '', p.exists ? '' : 'シートで見つかりません'].filter(Boolean).join('・') || null}
                 right={writable && (
                   <span className="sht-row-acts">
                     {p.exists && <Pill className="sm" tone="green" data-ux="sheet.pending-done" onClick={() => openComplete({ id: p.id, name: p.name })}>完了にする</Pill>}
                     <Pill className="sm" tone="text" data-ux="sheet.pending-clear" disabled={busy} onClick={() => clearPending(p)}>まだ</Pill>
                   </span>
                 )} />
          ))}
        </Group>
      )}

      <Group title={`${TIER_LABEL[1]}（1段目）`} aside={`${tally.done}/${tally.total}`}
             foot={`やる日が今日・締切が今日か過ぎている・1日あたりの必要時間が上限${view.cap_min ? `（${view.cap_min}分）` : ''}を超えるもの。その日の朝に読めたものに、あとから入ったものを足します。`}>
        {tally.total === 0 ? <Row title="締め切りが近いものはありません" /> : view.today_tasks.filter((t) => t.name).map((t) => taskRow(t, { today: true }))}
      </Group>

      <Group title={`${TIER_LABEL[2]}（2段目）`} aside={(view.tier2 ?? []).length}>
        {(view.tier2 ?? []).length === 0 ? <Row title="ありません" /> : view.tier2.map((t) => taskRow(t))}
      </Group>

      <Group title={TIER_LABEL[3]} aside={(view.tier3 ?? []).length}>
        {open3 ? (view.tier3 ?? []).map((t) => taskRow(t))
          : <Row title={`${(view.tier3 ?? []).length} 件を表示`} onClick={() => setOpen3(true)} chevron />}
      </Group>

      {linkable.length > 0 && choosable.length > 0 && (
        <Group title="やることに付いていない勉強の記録" foot="今日と昨日の PC の記録（自動のタイマーなど）を、あとからやることに付けられます。付けると数えた分をシートに足します。">
          {linkable.slice(0, 10).map((lg) => (
            <Row key={lg.log_id} title={`${fmtMD(lg.date)} ${lg.at} ${lg.content}`} sub={`数えた ${lg.credited}分（計測 ${lg.minutes}分）`}
                 right={writable && (
                   <span className="sht-row-acts">
                     <select className="sht-select" value={linkTo[lg.log_id] ?? ''} aria-label="付けるやること"
                             onChange={(e) => setLinkTo((m) => ({ ...m, [lg.log_id]: e.target.value }))}>
                       <option value="">やることを選ぶ</option>
                       {choosable.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
                     </select>
                     <Pill className="sm" tone="tint" data-ux="sheet.link" disabled={busy || !linkTo[lg.log_id]} onClick={() => link(lg)}>付ける</Pill>
                   </span>
                 )} />
          ))}
        </Group>
      )}

      <Group title="思考メモ" foot={`シートの「思考メモ」のタブに足します（振り分けは後の段階）。${view.memo_new != null ? `いま未処理 ${view.memo_new} 件。` : ''}送れなくても書いた文は送信待ちに残ります。`}>
        <div className="sht-memo">
          <textarea rows={3} maxLength={MEMO_MAX} value={memo} onChange={(e) => setMemo(e.target.value)}
                    placeholder="思いついたこと・あとで考えること" aria-label="思考メモ" disabled={!writable} />
          <Pill tone="solid" data-ux="sheet.memo-send" onClick={sendMemo} disabled={busy || !writable || !memo.trim()}>送る</Pill>
        </div>
      </Group>

      <SheetComplete target={sheet.completing} onClose={sheet.closeComplete} onSubmit={sheet.complete} />
    </div>
  )
}
