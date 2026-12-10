// 「やることを決める」の中身（並べ方は Layout.jsx）。m は DaySetup.jsx の useDaySetup の戻り値
import { dueText, stateText, todayMinText } from '../../lib/sheet.js'
import { AddControls, DoneList, RowList, SetupRow } from './parts.jsx'

// 見出しと説明
export const TEXT = {
  agenda: { title: '今日の予定', desc: '時間割・Google・シートの予定です。空いている時間を見て、今日の必須を決めます' },
  forced: { title: '締切が近いもの（自動で必須）', desc: '期限切れ・今日・明日が締切のものは、自動で今日の必須になります（外せません）' },
  sheet: { title: '締め切りが近いもの（シート・自動）', desc: 'シートの「やる日が今日」「締切が今日か過ぎている」「1日あたりの必要時間が上限を超える」ものです。ここでは選びません。解除の条件には入りません' },
  must: { title: 'ほかに今日の必須にするもの', desc: '昨日までの残りと、自分で足すものです。スイッチを切ると必須から外れます' },
  rest: { title: '必須にしないもの', desc: '締切がまだ先のものです。ルーレット項目として残ります' },
  habit: { title: '習慣（タイマーで自動完了）', desc: '時間帯に PC のタイマーで計測すると完了になります' },
  periodic: { title: '週単位・不定期', desc: '「そろそろ」が付いたものは、今日やるとちょうどよいものです' },
}

const rowEl = (m, r) => (
  <SetupRow key={r.key} row={r} tags={m.tags} today={m.today} tomorrow={m.tomorrow}
            onChange={(next) => m.update(r.key, next)} onRemove={() => m.remove(r.key)}
            onDone={m.isCarried(r) ? () => m.markDone(r) : null} />
)

export function ForcedBody({ m }) {
  return (
    <RowList count={m.groups.forced.length} empty="締切が近いものはありません">
      {m.groups.forced.map((r) => rowEl(m, r))}
    </RowList>
  )
}

// シートの締め切りが近いもの（今日やる分。読むだけ。本体がその日に最初に読めた1段目を固定し、あとから入ったものを足す）
export function SheetBody({ m }) {
  const v = m.sheet
  const rows = (v?.today_tasks ?? []).filter((t) => t.name && !t.done)
  if (!v) return <p className="dsx-empty">読み込み中…</p>
  if (['off', 'not_set', 'old_gas', 'token'].includes(v.state)) return <p className="dsx-empty">{stateText(v)}</p>
  return (
    <>
      {stateText(v) && <p className="dsx-empty">{stateText(v)}</p>}
      <RowList count={rows.length} empty="締め切りが近いものはありません">
        {rows.map((t) => (
          <li key={t.id} className="dsx-row dsx-sheet">
            <span className="dsx-fixed is-sheet" title="シートで決まるもの（ここでは選びません）">シート</span>
            <div className="dsx-row-main">
              <span className="dsx-row-name">{t.name}</span>
              <div className="dsx-row-meta">
                {t.category && <span className="dsx-meta-text">{t.category}</span>}
                {dueText(t, m.today) && <span className="dsx-meta-text">{dueText(t, m.today)}</span>}
                {todayMinText(t) && <span className="dsx-meta-text">今日の分 {t.today_min}分</span>}
                {!t.due && (t.reasons ?? []).includes('やる日') && <span className="dsx-meta-text">やる日が今日</span>}
              </div>
            </div>
          </li>
        ))}
      </RowList>
    </>
  )
}

export function MustBody({ m }) {
  return (
    <>
      <RowList count={m.groups.must.length} empty="まだありません。下の「1件追加」で足せます">
        {m.groups.must.map((r) => rowEl(m, r))}
      </RowList>
      <AddControls onAdd={m.addRow} onPaste={m.addPasted} />
      <DoneList rows={m.doneRows} onUndo={m.undoDone} />
    </>
  )
}

export function RestBody({ m }) {
  return (
    <RowList count={m.groups.rest.length} empty="ありません">
      {m.groups.rest.map((r) => rowEl(m, r))}
    </RowList>
  )
}

