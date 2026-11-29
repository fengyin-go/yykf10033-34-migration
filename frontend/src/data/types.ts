/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  /** 登记表单字段；缺省时沿用 fields，用于迁移后只读列不进入登记表单。 */
  createFields?: string[]
  /** 列表筛选字段；缺省取 fields 前三个。迁移场景下需要能按原关联合同回查。 */
  filterFields?: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type ContractReceipt = {
  id: number
  收据号: string
  来源还款ID: number
  合同ID: number | null
  合同编号: string
  金额: number
  归属状态: string
  是否入账: boolean
  原关联合同: string
  待核原因: string
}

export type ContractIdentity = {
  id: number
  合同ID: number | null
  引用值: string
  引用类型: string
  状态: string
  来源: string
  待核原因: string
}

export type ContractDetail = {
  contract: EntryRow
  contract_id: number
  contract_number: string
  identities: ContractIdentity[]
  receipts: ContractReceipt[]
  installments: EntryRow[]
  booked_amount: number
  booked_receipt_count: number
  pending_receipts: ContractReceipt[]
  pending_receipt_count: number
  global_pending_receipt_count: number
  number_history: Record<string, string | number>[]
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
