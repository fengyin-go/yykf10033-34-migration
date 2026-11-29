<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="row in rows" :key="String(row.id)">
          <tr :data-testid="`row-${row.id}`" :data-status="String(row.status)">
            <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
            <td>{{ row.status }}</td>
            <td class="row-actions">
              <button
                v-for="action in availableActions(row)"
                :key="action"
                class="link"
                type="button"
                :data-testid="`action-${row.id}-${action}`"
                @click="runAction(action, row)"
              >
                {{ action }}
              </button>
              <button
                v-if="meta.key === 'contract'"
                class="link"
                type="button"
                :data-testid="`detail-${row.id}`"
                @click="openContractDetail(Number(row.id))"
              >
                合同详情
              </button>
              <button
                v-if="meta.key === 'contract'"
                class="link"
                type="button"
                :data-testid="`rename-${row.id}`"
                @click="openRename(row)"
              >
                更正编号
              </button>
            </td>
          </tr>
          <tr v-if="row.待核原因" :data-testid="`reason-${row.id}`" class="reason-row">
            <td :colspan="meta.fields.length + 2" class="error-text">
              待核原因：{{ row.待核原因 }}
            </td>
          </tr>
        </template>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in createFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="isRequired(field)" />
        </label>
        <p v-if="meta.key === 'repayment'" class="page-desc">
          旧记录可直接填写原关联合同（如“合同#12”或“CONT-0012”），登记后由迁移统一核实归属。
        </p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 未知关联合同的人工核实：允许填一个明确合同编号，仍不能猜 -->
    <div v-if="verifyRow" class="modal-backdrop" data-testid="verify-modal">
      <form class="modal" @submit.prevent="submitVerify">
        <h3>核实关联合同</h3>
        <p class="page-desc">
          原关联合同：<strong>{{ verifyRow.原关联合同 || verifyRow.关联合同 }}</strong>
        </p>
        <label class="create-field">
          <span>归属合同编号（留空则仅按原值精确匹配）</span>
          <input v-model="verifyNumber" data-testid="verify-number" placeholder="例如 CONT-0012" />
        </label>
        <p v-if="verifyMessage" class="error-text" data-testid="verify-message">{{ verifyMessage }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="verifyRow = null">取消</button>
          <button class="btn primary" data-testid="submit-verify" type="submit">确认核实</button>
        </div>
      </form>
    </div>

    <!-- 合同编号更正：旧编号保留为历史别名，已入账收款不动 -->
    <div v-if="renameRow" class="modal-backdrop" data-testid="rename-modal">
      <form class="modal" @submit.prevent="submitRename">
        <h3>更正合同编号</h3>
        <p class="page-desc">
          合同#{{ renameRow.id }} 当前编号：<strong>{{ renameRow.合同编号 }}</strong>。
          更正后旧编号仍可回查原期次与原收据，已确认的实收归属不变。
        </p>
        <label class="create-field">
          <span>新合同编号</span>
          <input v-model="renameNumber" data-testid="rename-number" required />
        </label>
        <p v-if="renameMessage" class="error-text" data-testid="rename-message">{{ renameMessage }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="renameRow = null">取消</button>
          <button class="btn primary" data-testid="submit-rename" type="submit">确认更正</button>
        </div>
      </form>
    </div>

    <!-- 合同详情：迁移后的合同身份、原收据与待核原因 -->
    <div v-if="contractDetail" class="modal-backdrop" data-testid="contract-detail">
      <section class="modal">
        <h3>合同详情 · {{ contractDetail.contract_number }}（合同#{{ contractDetail.contract_id }}）</h3>
        <dl class="dag-detail" data-testid="contract-detail-summary">
          <div>
            <dt>已入账实收</dt>
            <dd data-testid="detail-booked">{{ contractDetail.booked_amount }}（{{ contractDetail.booked_receipt_count }} 笔）</dd>
          </div>
          <div>
            <dt>待核收据</dt>
            <dd data-testid="detail-pending">{{ contractDetail.pending_receipt_count }} 笔（全库 {{ contractDetail.global_pending_receipt_count }} 笔待核）</dd>
          </div>
        </dl>
        <h4>合同身份</h4>
        <table class="data-table">
          <thead><tr><th>引用值</th><th>引用类型</th><th>状态</th><th>来源</th></tr></thead>
          <tbody>
            <tr v-for="item in contractDetail.identities" :key="item.id" :data-testid="`identity-${item.id}`">
              <td>{{ item.引用值 }}</td>
              <td>{{ item.引用类型 }}</td>
              <td>{{ item.状态 }}</td>
              <td>{{ item.来源 }}</td>
            </tr>
          </tbody>
        </table>
        <h4>原收款（收据）</h4>
        <table class="data-table">
          <thead><tr><th>收据号</th><th>原关联合同</th><th>金额</th><th>归属状态</th><th>是否入账</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="receipt in contractDetail.receipts" :key="receipt.id" :data-testid="`receipt-${receipt.收据号}`">
              <td>{{ receipt.收据号 }}</td>
              <td>{{ receipt.原关联合同 }}</td>
              <td>{{ receipt.金额 }}</td>
              <td>{{ receipt.归属状态 }}</td>
              <td>{{ receipt.是否入账 ? '已入账' : '未入账' }}</td>
              <td>
                <button
                  class="link"
                  type="button"
                  :data-testid="`verify-receipt-${receipt.收据号}`"
                  @click="verifyReceipt(Number(receipt.id))"
                >{{ receipt.是否入账 ? '核对收款' : '核对入账' }}</button>
              </td>
            </tr>
            <tr v-if="!contractDetail.receipts.length">
              <td colspan="6" class="empty-state">暂无收款</td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions">
          <button class="btn" type="button" data-testid="close-detail" @click="contractDetail = null">关闭</button>
        </div>
      </section>
    </div>

    <!-- 跨模块联动展示 -->
    <section v-if="crossFlowData.tips.length" class="cross-module-section">
      <h3>跨模块联动</h3>
      <div class="cross-module-hint">
        <p v-for="tip in crossFlowData.tips" :key="tip.id" class="flow-tip">
          <span class="flow-arrow">{{ crossFlowData.fromLabel }}</span>
          <span class="flow-label">{{ tip.label }}</span>
          <span class="flow-count">已触发{{ tip.count }}条关联数据</span>
        </p>
      </div>
      <div class="cross-module-grid">
        <article
          v-for="target in crossFlowData.targets"
          :key="target.key"
          class="cross-card"
          :class="{ active: target.count > 0 }"
        >
          <span class="cross-name">{{ target.name }}</span>
          <strong class="cross-value">{{ target.count }}条</strong>
          <small class="cross-desc">{{ target.desc }}</small>
        </article>
      </div>
    </section>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  loadContractDetail,
  moduleMeta,
  runAction as applyAction,
  renameContract,
  verifyContractReceipt,
} from '@/api/backend-service'
import type { ContractDetail, EntryRow } from '@/data/types'

// 跨模块联动关系映射
const CROSS_FLOW_MAP: Record<string, { label: string; targets: Array<{ key: string; name: string; desc: string }> }> = {
  application: {
    label: '受理申请后自动创建风评草稿',
    targets: [{ key: 'risk_assess', name: '风险评估', desc: '受理后自动生成风险评估草稿' }],
  },
  risk_assess: {
    label: '复核通过后自动创建审批流程',
    targets: [{ key: 'approval', name: '审批流程', desc: '风评通过后创建审批流程' }],
  },
  approval: {
    label: '审批通过后触发合同和抵押物关联',
    targets: [
      { key: 'contract', name: '合同签订', desc: '审批通过后自动创建合同' },
      { key: 'collateral', name: '抵押物管理', desc: '审批通过后关联抵押物' },
    ],
  },
  contract: {
    label: '合同生效后生成还款计划',
    targets: [{ key: 'repayment', name: '还款记录', desc: '合同生效后生成12期还款计划' }],
  },
  repayment: {
    label: '逾期后触发催收管理',
    targets: [{ key: 'collection', name: '催收管理', desc: '还款逾期自动创建催收单' }],
  },
  review_report: {
    label: '审核通过后联动报表逾期率',
    targets: [{ key: 'report', name: '报表统计', desc: '贷后检查联动逾期率更新' }],
  },
}

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.filterFields ?? meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const createFields = computed(() => meta.createFields ?? meta.fields)
const verifyRow = ref<EntryRow | null>(null)
const verifyNumber = ref('')
const verifyMessage = ref('')
const renameRow = ref<EntryRow | null>(null)
const renameNumber = ref('')
const renameMessage = ref('')
const contractDetail = ref<ContractDetail | null>(null)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

// 跨模块联动数据
const crossFlowData = computed(() => {
  const flow = CROSS_FLOW_MAP[props.moduleKey]
  if (!flow) return { tips: [], targets: [], fromLabel: '' }
  const fromLabel = `${meta.name} → ${flow.label}`
  return {
    fromLabel,
    tips: [
      {
        id: 1,
        label: flow.label,
        count: rows.value.filter((row) => {
          const triggers: Record<string, string> = {
            application: '受理中',
            risk_assess: '已复核',
            approval: '已通过',
            contract: '已生效',
            repayment: '逾期中',
            review_report: '已审核',
          }
          return row.status === (triggers[props.moduleKey] || '')
        }).length,
      },
    ],
    targets: flow.targets.map((t) => ({
      ...t,
      count: 0, // 实际数量需通过API查询
    })),
  }
})

function resetFilters() {
  filters.value = {}
  void reload()
}

// 还款记录里“核实归属”只对待核记录开放，已归属的记录不重复改动已确认收款。
function availableActions(row: EntryRow): string[] {
  if (meta.key !== 'repayment') return meta.actions
  if (String(row.归属状态 ?? '') === '待核实') return meta.actions
  return meta.actions.filter((action) => action !== '核实归属')
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

const REQUIRED_CREATE_FIELDS: Record<string, string[]> = {
  repayment: ["关联合同", "应还日期", "应还金额"],
  contract: ["关联申请", "合同编号", "借款金额"],
  disburse: ["关联合同", "放款金额", "收款账户"],
}

function isRequired(field: string): boolean {
  const required = REQUIRED_CREATE_FIELDS[meta.key]
  return required ? required.includes(field) : true
}

function openCreate() {
  createValues.value = Object.fromEntries(createFields.value.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const values = Object.fromEntries(
      Object.entries(createValues.value).filter(([, value]) => String(value ?? '').trim() !== ''),
    )
    const result = await createEntry(meta.key, values)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function openVerify(row: EntryRow) {
  verifyRow.value = row
  verifyNumber.value = ''
  verifyMessage.value = ''
}

async function submitVerify() {
  if (!verifyRow.value) return
  verifyMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(verifyRow.value.id), '核实归属', {
      合同编号: verifyNumber.value.trim(),
    })
    // 仍无法识别时后端会回写待核原因，这里展示原因并保持窗口，便于继续核对。
    verifyMessage.value = result.message
    if (result.ok) verifyRow.value = null
    await reload()
  } catch (error) {
    verifyMessage.value = error instanceof Error ? error.message : '核实失败'
  }
}

function openRename(row: EntryRow) {
  renameRow.value = row
  renameNumber.value = String(row.合同编号 ?? '')
  renameMessage.value = ''
}

async function submitRename() {
  if (!renameRow.value) return
  renameMessage.value = ''
  try {
    const result = await renameContract(Number(renameRow.value.id), renameNumber.value.trim())
    renameMessage.value = result.message
    if (result.ok) {
      renameRow.value = null
      await reload()
    }
  } catch (error) {
    renameMessage.value = error instanceof Error ? error.message : '合同编号更正失败'
  }
}

async function openContractDetail(contractId: number) {
  errorMessage.value = ''
  try {
    contractDetail.value = await loadContractDetail(contractId)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '合同详情读取失败'
  }
}

async function verifyReceipt(receiptId: number) {
  if (!contractDetail.value) return
  errorMessage.value = ''
  try {
    const result = await verifyContractReceipt(contractDetail.value.contract_id, receiptId)
    if (!result.ok) throw new Error(result.message)
    contractDetail.value = await loadContractDetail(contractDetail.value.contract_id)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '收款核对失败'
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  if (action === '核实归属') {
    openVerify(row)
    return
  }
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
