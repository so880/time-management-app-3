// その他 › 時間割（曜日別の繰り返し予定）の編集
// まず曜日を選び、その曜日だけを編集する 2 段階式（戻るは IosShell の見出し）
import { useCallback, useEffect, useState } from 'react'
import * as api from '../../api.js'
import { DAY_NAMES } from '../../lib/format.js'
import { LIFE_CATEGORIES } from '../../lib/categories.js'
import { errorText } from '../../lib/useAsyncAction.js'
import EventForm from '../shared/EventForm.jsx'

const ROOM_INPUT = { label: '教室', placeholder: '教室（例：W2-301）', style: { width: 150 } }

// カテゴリの印（その他の画面の中では落ち着いた灰色の下地：.sft .life-chip）
function CategoryChip({ category }) {
  return <span className="life-chip">{category}</span>
}

export default function ScheduleEditor({ showToast }) {
  const [blocks, setBlocks] = useState([])
  const [adding, setAdding] = useState(null) // 追加中の曜日
  const [selDay, setSelDay] = useState(null) // 選択中の曜日（null=曜日選択画面）

  const reload = useCallback(() => {
    api.getSchedule().then(setBlocks).catch(() => {})
  }, [])
  useEffect(() => { reload() }, [reload])
  // 1 行ぶんの変更・削除（失敗は理由を知らせる）
  const change = (p) => p.then(reload).catch((err) => showToast(errorText(err)))

  // ---- 1段階目：曜日を選ぶ ----
  if (selDay === null) {
    return (
      <div className="page-anim">
        <h2 className="ios-section-title">
          <span className="r-icon">🗓</span>
          時間割（毎週の繰り返し予定）
        </h2>
        <div className="caption u-mb10">
          編集したい曜日を選んでください。大学の授業・バイトなど「毎週決まっている予定」を
          曜日ごとに登録でき、該当する曜日のスケジュールに自動で表示されます。
        </div>
        <div className="day-grid">
          {DAY_NAMES.map((dn, wd) => {
            const n = blocks.filter((b) => b.weekday === wd).length
            return (
              <button key={dn} type="button" className="day-card"
                      onClick={() => { setSelDay(wd); setAdding(null) }}>
                <span className="d-name">{dn}</span>
                <span className="d-count">{n > 0 ? `${n}件の予定` : '予定なし'}</span>
              </button>
            )
          })}
        </div>
      </div>
    )
  }

  // ---- 2段階目：選んだ曜日だけを編集 ----
  const dn = DAY_NAMES[selDay]
  const dayBlocks = blocks.filter((b) => b.weekday === selDay)
  return (
    <div className="page-anim" key={selDay}>
      <button type="button" className="ios-back" onClick={() => setSelDay(null)}>‹ 曜日選択</button>
      <h2 className="ios-section-title">
        <span className="r-icon">🗓</span>
        {dn}曜日の時間割
      </h2>
      <div className="ios-section-body">
        {dayBlocks.length === 0 && <div className="caption">まだ予定がありません。下から追加できます。</div>}
        {dayBlocks.map((b) => (
          <div className="edit-row" key={b.id}>
            <span className="life-time">{b.start}〜{b.end}</span>
            <span className="u-flex1">{b.title}</span>
            <input type="text" defaultValue={b.room || ''} placeholder="教室" aria-label={`${b.title} の教室`}
                   style={{ width: 110 }} title="教室などのメモ（Googleカレンダーにも出ます）"
                   onBlur={(e) => {
                     if (e.target.value !== (b.room || '')) change(api.updateScheduleBlock(b.id, { ...b, room: e.target.value.trim() }))
                   }} />
            <CategoryChip category={b.category} />
            <input type="checkbox" title="有効/無効" aria-label={`${b.title} を有効にする`} checked={b.enabled}
                   onChange={(e) => change(api.updateScheduleBlock(b.id, { ...b, enabled: e.target.checked }))} />
            <button type="button" className="icon" aria-label={`${b.title} を削除`}
                    onClick={() => change(api.deleteScheduleBlock(b.id))}>🗑</button>
          </div>
        ))}
        {adding === selDay ? (
          <EventForm start="09:00" end="10:30" category="大学" categories={LIFE_CATEGORIES} autoFocus showToast={showToast}
                     titlePlaceholder="予定の名前（例：応用プログラミング言語）" extra={ROOM_INPUT}
                     onCancel={() => setAdding(null)}
                     onSubmit={async (v) => {
                       await api.addScheduleBlock({ weekday: selDay, start: v.start, end: v.end, title: v.title,
                                                    category: v.category, room: v.extra })
                       setAdding(null)
                       reload()
                       showToast('時間割に追加しました ✅')
                     }} />
        ) : <button type="button" className="small" onClick={() => setAdding(selDay)}>➕ {dn}曜に追加</button>}
      </div>
      <div className="caption u-mt8">
        スイッチをオフにすると、その予定を消さずに一時的に無効化できます。
      </div>
    </div>
  )
}
