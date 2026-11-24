// 🗓 カレンダータブ（タブバーの同列タブ。月の大事な予定だけに絞り、スクロールなしで全体が見える）
// データと操作は CalendarMonth.jsx、見せ方は CalSoft.jsx（見出しも CalSoft の中で描く）
import * as api from '../../api.js'
import { errorText } from '../../lib/useAsyncAction.js'
import CalendarMonth from './CalendarMonth.jsx'

export default function CalendarTab({ settings, onSettingsChange, showToast, onOpenDay }) {
  // 見出しの「…」› 週間コピー：今日から 7 日分の予定と期限つき項目を、貼り付けられる文字で
  const copyWeek = async () => {
    try {
      const r = await api.getWeekText()
      await navigator.clipboard.writeText(r.text)
      showToast('📋 週間予定と期限つき項目をコピーしました（そのまま貼り付けOK）')
    } catch (e) { showToast(errorText(e, 'コピーに失敗しました')) }
  }
  return (
    <CalendarMonth settings={settings} onSettingsChange={onSettingsChange} showToast={showToast}
                   onOpenDay={onOpenDay} onCopyWeek={copyWeek} />
  )
}
