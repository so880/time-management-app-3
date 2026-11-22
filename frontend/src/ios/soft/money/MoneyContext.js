// マネータブのデータと操作（money/MoneyIos.jsx が作り、見せる部品が useMoney() で読む）。
// 値は MoneyIos が useMemo でまとめているので、中身が変わったときだけ部品が描き直される
import { createContext, useContext } from 'react'

export const MoneyContext = createContext(null)
export const useMoney = () => useContext(MoneyContext)
