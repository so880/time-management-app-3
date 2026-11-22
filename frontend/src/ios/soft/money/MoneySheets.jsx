// マネータブのシート：記録の追加・道具（「…」から開く）・毎月の仕送り・道具の並び替え
// 道具の部品は money/ の各ファイル。シートの中では開いた状態で出す（money/parts.jsx の ToolPanel）
import { useRef, useState } from 'react'
import * as api from '../../../api.js'
import AddForm from '../../../money/AddForm.jsx'
import AmazonMatch from '../../../money/AmazonMatch.jsx'
import CsvImport from '../../../money/CsvImport.jsx'
import MailImportSection from '../../../money/MailImportSection.jsx'
import { AiSettings, BackupSection, CategoryEditor } from '../../../money/MoneyTools.jsx'
import SortUncategorized from '../../../money/SortUncategorized.jsx'
import { runAction } from '../../../lib/useAsyncAction.js'
import { Group, Note, Pill, RoundBtn, Row, SoftSheet } from '../parts.jsx'
import { IconArrowDown, IconArrowUp, IconBox, IconDoc, IconDownload, IconMail, IconSparkles, IconTag, IconTray } from '../icons.jsx'
import { useMoney } from './MoneyContext.js'

// 見出しの名前（シート・セクション）
export const TITLE = {
  usage: '月ごとの使用率', insights: '見直しポイント',
  add: '記録の追加', sort: '未分類の仕分け', amazon: 'Amazon 突き合わせ', csv: 'CSV 取り込み',
  cats: 'カテゴリの編集', mail: 'メール自動取り込み', ai: 'AI 判定の設定', backup: 'バックアップ',
}
// 「…」の道具（並び順は設定 money_order_input。MoneyIos.jsx の TOOL_IDS）
const TOOLS = {
  sort: { icon: <IconTray />, sub: 'カテゴリが決まっていない記録' },
  amazon: { icon: <IconBox />, sub: '注文履歴とカードの明細を合わせる' },
  csv: { icon: <IconDoc />, sub: 'カードの利用明細を読み込む' },
  mail: { icon: <IconMail />, sub: '利用通知メールから自動で' },
  cats: { icon: <IconTag />, sub: '名前の変更・追加・外す' },
  ai: { icon: <IconSparkles />, sub: 'Gemini の API キー・接続テスト' },
  backup: { icon: <IconDownload />, sub: '書き出し・旧アプリから読み込み' },
}

// 記録の追加・道具の中身
function Tool({ id }) {
  const { entries, cats, shopMap, settings, onSettingsChange, saveSettings, reload, showToast, aiOn } = useMoney()
  // 取り込みのあとは記録と設定（店名の学習）を読み直す。失敗は知らせる
  const reloadAll = () => runAction(showToast, async () => { reload(); onSettingsChange(await api.getSettings()) })
  switch (id) {
    case 'add': return <AddForm cats={cats} onAdded={reload} showToast={showToast} aiOn={aiOn} />
    case 'sort': return <SortUncategorized entries={entries} cats={cats} onChanged={reload} showToast={showToast} />
    case 'amazon': return <AmazonMatch entries={entries} cats={cats} onChanged={reload} showToast={showToast} />
    case 'csv': return <CsvImport entries={entries} cats={cats} shopMap={shopMap} onImported={reloadAll} showToast={showToast} />
    case 'mail': return <MailImportSection settings={settings} onSettingsChange={onSettingsChange} onImported={reload} showToast={showToast} />
    case 'cats': return <CategoryEditor cats={cats} saveSettings={saveSettings} onSettingsChange={onSettingsChange} onChanged={reload} showToast={showToast} />
    case 'ai': return <AiSettings settings={settings} saveSettings={saveSettings} />
    case 'backup': return <BackupSection onSettingsChange={onSettingsChange} onChanged={reload} showToast={showToast} />
    default: return null
  }
}

// シートの開閉と中身。戻り値：開くための関数・ボタンの ref・「…」の道具の一覧・シート（overlay に置く）
export function useMoneySheets() {
  const { allowanceIn, setAllowanceIn, saveAllowance, toolOrder, moveTool } = useMoney()
  const menuRef = useRef(null)
  const addRef = useRef(null)
  const allowRef = useRef(null)
  const [tool, setTool] = useState(null)
  const [adding, setAdding] = useState(false)
  const [allow, setAllow] = useState(false)
  const [order, setOrder] = useState(false)
  const sheets = (
    <>
      <SoftSheet open={adding} onClose={() => setAdding(false)} originRef={addRef} title="記録の追加" wide>
        <div className="msf-tool"><Tool id="add" /></div>
      </SoftSheet>
      <SoftSheet open={!!tool} onClose={() => setTool(null)} originRef={menuRef} title={tool ? TITLE[tool] : ''} wide>
        {tool && <div key={tool} className="msf-tool"><Tool id={tool} /></div>}
      </SoftSheet>
      <SoftSheet open={allow} onClose={() => setAllow(false)} originRef={allowRef} title="毎月の仕送り">
        <Note>収支と「あと使える目安」、月ごとの使用率の基準になります。</Note>
        <div className="msf-allow">
          <input type="number" min="0" inputMode="numeric" placeholder="毎月の仕送り（円）" aria-label="毎月の仕送り（円）"
                 value={allowanceIn} onChange={(e) => setAllowanceIn(e.target.value)} />
          <Pill tone="solid" onClick={async () => { if ((await saveAllowance()).ok) setAllow(false) }}>保存</Pill>
        </div>
      </SoftSheet>
      <SoftSheet open={order} onClose={() => setOrder(false)} originRef={menuRef} title="道具の並び替え">
        <Note>「…」の一覧に出す順番です。</Note>
        <Group>
          {toolOrder.map((id, i) => (
            <Row key={id} title={TITLE[id]} right={<>
              <RoundBtn size="sm" icon={<IconArrowUp />} label={`${TITLE[id]} を上へ`} disabled={i === 0} onClick={() => moveTool(id, -1)} />
              <RoundBtn size="sm" icon={<IconArrowDown />} label={`${TITLE[id]} を下へ`} disabled={i === toolOrder.length - 1} onClick={() => moveTool(id, 1)} />
            </>} />
          ))}
        </Group>
      </SoftSheet>
    </>
  )
  const toolItems = toolOrder.filter((id) => TOOLS[id]).map((id) => ({
    id, label: TITLE[id], sub: TOOLS[id].sub, icon: TOOLS[id].icon, onClick: () => setTool(id),
  }))
  return {
    menuRef, addRef, allowRef, sheets, toolItems,
    openAdd: () => setAdding(true), openAllow: () => setAllow(true), openOrder: () => setOrder(true),
  }
}
