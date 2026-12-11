<template>
  <section class="stop-page" data-testid="stop-proxy-page">
    <header class="page-head">
      <div>
        <h2>停灌代办交接台</h2>
        <p class="page-desc">
          主管为跨班接收的 8 号渠停灌变更签发临时代班生效联；系统按“渠号 + 本次事件 + 同一阀门”核验现场关闸，
          保证一次关闸只形成一笔有效停灌，并把实际经办人和关闸用水量固化到只读旧回执。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" type="button" data-testid="drill-main" :disabled="busyAction === 'drill'" @click="runMainDrill">
          {{ busyAction === 'drill' ? '演练中…' : '一键演练8号渠交接' }}
        </button>
        <button class="btn" type="button" data-testid="bootstrap-handover" @click="resetScenario('handover')">重置标准剧本</button>
        <button class="btn" type="button" data-testid="bootstrap-early" @click="resetScenario('early_closed')">载入授权前已关闸</button>
        <button class="btn ghost" type="button" data-testid="refresh-stop" @click="refresh">刷新</button>
      </div>
    </header>

    <div class="message-row" data-testid="stop-message">
      <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>
      <p v-else-if="successMessage" class="success-text" role="status">{{ successMessage }}</p>
      <p v-else class="hint-text">可直接使用标准剧本中的原联 CPN-ORIG-C08-001，或先授权新代班人取得 CPN-PROXY-C8-001。</p>
    </div>

    <div class="actor-bar">
      <label>
        <span>当前岗位人员</span>
        <input v-model="person" data-testid="current-person" placeholder="如：原管水员 / 新代班人 / 主管" />
      </label>
      <button class="btn primary" type="button" data-testid="query-my-context" @click="loadMyContext()">查询本人权限与旧回执</button>
      <div class="actor-summary">
        <span>本人权限 <strong>{{ myContext.permissions?.length ?? 0 }}</strong></span>
        <span>只读回执 <strong>{{ myContext.receipts?.length ?? 0 }}</strong></span>
        <span>本人待办 <strong>{{ myContext.todos?.length ?? 0 }}</strong></span>
      </div>
    </div>

    <div v-if="logs.length" class="drill-log" data-testid="drill-log">
      <h3>演练步骤</h3>
      <ol>
        <li v-for="(line, index) in logs" :key="index" :class="{ 'log-error': line.includes('拒绝') || line.includes('失败') }">{{ line }}</li>
      </ol>
    </div>

    <div class="case-grid">
      <article v-for="item in cases" :key="item.id" class="case-card" :data-testid="`case-${item.case_no}`">
        <div class="case-title">
          <h3>{{ item.case_title }}</h3>
          <span class="badge" :class="`phase-${item.status}`">{{ caseStatusText(item.status) }}</span>
        </div>
        <dl class="kv-grid">
          <dt>事件号</dt><dd>{{ item.event_id }}</dd>
          <dt>渠/阀</dt><dd>{{ item.canal_label }} · {{ item.valve_label }}</dd>
          <dt>变更单</dt><dd>#{{ item.change_id }} {{ changeNo(item.change_id) }}</dd>
          <dt>灌溉安排</dt><dd>#{{ item.irrigation_id }} {{ irrigationNo(item.irrigation_id) }}</dd>
          <dt>原经办</dt><dd>{{ item.original_operator || '—' }}（{{ item.original_coupon_no || '无原联' }}）</dd>
          <dt>代班人</dt><dd>{{ item.proxy_operator || '未授权' }}<template v-if="item.proxy_coupon_no"> / {{ item.proxy_coupon_no }}</template></dd>
          <dt>权威关闸</dt><dd>{{ item.gate_event_id ? `${item.gate_event_id} / ${item.actual_operator} / ${item.water_volume ?? '—'}${item.water_unit ?? ''}` : '尚未实际关闸' }}</dd>
          <dt>回执</dt><dd>{{ item.receipt_id || '尚未签收' }}</dd>
        </dl>
      </article>
    </div>

    <div class="work-grid">
      <section class="panel" data-testid="grant-panel">
        <h3>1. 主管授予临时代班签收权限</h3>
        <p class="panel-hint">授权同时签发“停灌代办生效联”，并生成新经办实际办理原关闸的待办。</p>
        <form class="stop-form" @submit.prevent="runGrant">
          <label><span>目标变更单</span>
            <select v-model.number="grantForm.changeId" data-testid="grant-change-id">
              <option v-for="item in cases" :key="item.change_id" :value="item.change_id">{{ item.change_id }} - {{ item.case_title }}</option>
            </select>
          </label>
          <label><span>授权主管</span><input v-model="grantForm.granter" data-testid="grant-granter" /></label>
          <label><span>新代班人</span><input v-model="grantForm.grantee" data-testid="grant-grantee" /></label>
          <label><span>代班岗位</span><input v-model="grantForm.post" data-testid="grant-post" /></label>
          <label class="wide"><span>授权原因/范围说明</span><input v-model="grantForm.reason" data-testid="grant-reason" /></label>
          <div class="form-actions">
            <button class="btn primary" type="submit" data-testid="grant-submit" :disabled="busyAction === 'grant'">签发代办生效联</button>
          </div>
        </form>
      </section>

      <section class="panel" data-testid="closure-panel">
        <h3>2. 凭联核验现场关闸（变更侧 / 灌溉侧）</h3>
        <p class="panel-hint">同一事件和阀门只接受第一笔权威关闸；第二边提交会关联主事件并进入等待回复。</p>
        <form class="stop-form" @submit.prevent="runClosure(false)">
          <label><span>提交侧</span>
            <select v-model="closureForm.side" data-testid="closure-side" @change="syncClosureTarget">
              <option value="change">变更签收侧（原联提交关闸）</option>
              <option value="irrigation">灌溉安排侧（提交同一阀门）</option>
            </select>
          </label>
          <label><span>目标单</span>
            <select v-model.number="closureForm.targetId" data-testid="closure-target" @change="syncClosureTarget">
              <option v-for="item in targetOptions" :key="`${closureForm.side}-${item.id}`" :value="item.id">{{ item.label }}</option>
            </select>
          </label>
          <label><span>渠号</span><input v-model="closureForm.canal" data-testid="closure-canal" /></label>
          <label><span>阀门</span><input v-model="closureForm.valve" data-testid="closure-valve" /></label>
          <label class="wide"><span>生效联/原联编号</span>
            <input v-model="closureForm.coupon" list="coupon-options" data-testid="closure-coupon" placeholder="CPN-..." />
            <datalist id="coupon-options">
              <option v-for="coupon in coupons" :key="coupon.coupon_no" :value="coupon.coupon_no">{{ coupon.holder_name }} · {{ coupon.canal_label }}</option>
            </datalist>
          </label>
          <label><span>实际经办人</span><input v-model="closureForm.operator" data-testid="closure-operator" /></label>
          <label><span>关闸时用水量</span><input v-model="closureForm.water" data-testid="closure-water" placeholder="如 96.2 立方米" /></label>
          <label><span>关闸时间</span><input v-model="closureForm.closedAt" type="datetime-local" data-testid="closure-time" /></label>
          <label><span>幂等键（可选）</span><input v-model="closureForm.idempotency" data-testid="closure-idem" placeholder="同一次提交复用" /></label>
          <div class="form-actions wrap">
            <button class="btn" type="button" data-testid="closure-prepare" :disabled="busyAction === 'closure'" @click="runClosure(true)">只提交关闸准备</button>
            <button class="btn primary" type="submit" data-testid="closure-submit" :disabled="busyAction === 'closure'">实际提交关闸</button>
            <button class="btn danger" type="button" data-testid="c9-deny-demo" @click="denyCanal9">用8号联试办9号渠</button>
          </div>
        </form>
      </section>

      <section class="panel" data-testid="sign-panel">
        <h3>3. 主经办人完成变更签收</h3>
        <p class="panel-hint">只有权威关闸的实际经办人或其原联/生效联可以继续签收；另一边会被拒绝并等待现场回复。</p>
        <form class="stop-form" @submit.prevent="runSign">
          <label><span>变更单</span>
            <select v-model.number="signForm.changeId" data-testid="sign-change-id">
              <option v-for="item in cases" :key="item.change_id" :value="item.change_id">{{ item.change_id }} - {{ item.case_title }}</option>
            </select>
          </label>
          <label><span>签收凭证联</span><input v-model="signForm.coupon" list="coupon-options" data-testid="sign-coupon" /></label>
          <label><span>签收人</span><input v-model="signForm.signer" data-testid="signer" /></label>
          <div class="form-actions">
            <button class="btn primary" type="submit" data-testid="sign-submit" :disabled="busyAction === 'sign'">凭联签收变更</button>
            <button class="btn" type="button" data-testid="quick-original-sign" @click="useOriginalSign">填入原人原联</button>
            <button class="btn" type="button" data-testid="quick-proxy-sign" @click="useProxySign">填入代班联</button>
          </div>
        </form>
      </section>

      <section class="panel" data-testid="reconcile-panel">
        <h3>4. 两边待办对账与原单恢复</h3>
        <div class="reconcile-bar">
          <select v-model="reconcileEvent" data-testid="reconcile-event">
            <option v-for="item in cases" :key="item.event_id" :value="item.event_id">{{ item.event_id }} · {{ item.canal_label }}</option>
          </select>
          <button class="btn primary" type="button" data-testid="reconcile-button" @click="runReconcile()">核对谁可继续/谁等回复</button>
          <button class="btn" type="button" data-testid="recover-button" @click="runRecover">从原单恢复未完成办理</button>
        </div>
        <div v-if="reconcileResult?.items?.length" class="decision-box" data-testid="decision-box">
          <h4>对账结论</h4>
          <p><strong>状态：</strong>{{ reconcileResult.items[0].decision.state }}</p>
          <p><strong>可继续办理：</strong>{{ reconcileResult.items[0].decision.continuable_person || '—' }}（{{ reconcileResult.items[0].decision.next_action }}）</p>
          <p><strong>等待现场回复：</strong>{{ (reconcileResult.items[0].decision.waiting_persons || []).join('、') || '无' }}</p>
          <p class="reason">{{ reconcileResult.items[0].decision.reason }}</p>
        </div>
        <pre v-if="recoverResult" class="json-box" data-testid="recover-json">{{ formatJson(recoverResult) }}</pre>
      </section>
    </div>

    <section class="panel table-panel">
      <h3>本人/全部临时代班权限</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>权限编号</th><th>类型</th><th>持有人/岗位</th><th>主管</th><th>渠/事件范围</th><th>生效联</th><th>状态</th></tr></thead>
          <tbody>
            <tr v-for="item in permissions" :key="item.permission_no" :data-testid="`permission-${item.permission_no}`">
              <td>{{ item.permission_no }}</td>
              <td>{{ item.title }}</td>
              <td>{{ item.holder_name }}<br /><small>{{ item.holder_post }}</small></td>
              <td>{{ item.granter }}</td>
              <td>{{ item.canal_label }}<br /><small>{{ item.event_id }}<br />{{ item.scope_limit }}</small></td>
              <td>{{ item.coupon_no }}</td>
              <td><span class="badge" :class="item.active ? 'badge-active' : 'badge-done'">{{ item.status }}</span></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel table-panel">
      <h3>两边待办</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>待办</th><th>侧/单</th><th>经办</th><th>凭据</th><th>状态</th><th>可否继续</th><th>下一步/等待</th></tr></thead>
          <tbody>
            <tr v-for="item in todos" :key="item.todo_id" :data-testid="`todo-${item.todo_id}`">
              <td>{{ item.title }}</td>
              <td>{{ item.side }}<br /><small>{{ item.change_id || item.irrigation_id }}</small></td>
              <td>{{ item.operator }}</td>
              <td>{{ item.coupon_no || '—' }}</td>
              <td>{{ item.status }}</td>
              <td><span :class="item.can_continue ? 'yes' : 'no'">{{ item.can_continue ? '可继续' : '等待/不可独立办理' }}</span></td>
              <td>{{ item.next_action }}<br /><small v-if="item.waiting_for">{{ item.waiting_for }}</small></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel table-panel">
      <h3>现场关闸事件与只读旧回执</h3>
      <div class="two-table-grid">
        <div class="table-scroll">
          <table class="data-table">
            <thead><tr><th>关闸事件</th><th>渠/阀</th><th>实际经办人</th><th>用水量</th><th>提交侧</th><th>状态</th></tr></thead>
            <tbody>
              <tr v-for="gate in gates" :key="gate.gate_no" :data-testid="`gate-${gate.gate_no}`">
                <td>{{ gate.gate_no }}<br /><small>{{ gate.closed_at }}</small></td>
                <td>{{ gate.canal_label }} / {{ gate.valve_label }}</td>
                <td>{{ gate.actual_operator }}</td>
                <td>{{ gate.water_volume }} {{ gate.water_unit }}</td>
                <td>{{ gate.source_side }}</td>
                <td>{{ gate.status }}{{ gate.signed ? ' / 已签收' : '' }}<br /><small v-if="gate.duplicate_count">重复关联 {{ gate.duplicate_count }} 笔</small></td>
              </tr>
              <tr v-if="!gates.length"><td colspan="6" class="empty-state">尚无实际关闸事件</td></tr>
            </tbody>
          </table>
        </div>
        <div class="table-scroll">
          <table class="data-table">
            <thead><tr><th>只读回执</th><th>原经办/签收人</th><th>同一水量</th><th>渠/事件</th></tr></thead>
            <tbody>
              <tr v-for="receipt in receipts" :key="receipt.receipt_no" :data-testid="`receipt-${receipt.receipt_no}`">
                <td><span class="readonly-tag">只读</span> {{ receipt.receipt_no }}<br /><small>{{ receipt.signed_at }}</small></td>
                <td>{{ receipt.operator }}<br /><small>签收：{{ receipt.signer }}</small></td>
                <td>{{ receipt.water_volume }} {{ receipt.water_unit }}</td>
                <td>{{ receipt.canal_label }}<br /><small>{{ receipt.event_id }}</small></td>
              </tr>
              <tr v-if="!receipts.length"><td colspan="4" class="empty-state">尚无已签收旧回执</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <details class="panel raw-panel">
      <summary>最近一次接口返回（结构化证据）</summary>
      <pre class="json-box" data-testid="last-result-json">{{ formatJson(lastResult) }}</pre>
    </details>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import { stopProxyApi, type ApiRecord } from '@/api/stop-proxy'

const loading = ref(false)
const busyAction = ref('')
const errorMessage = ref('')
const successMessage = ref('')
const person = ref('原管水员')
const snapshot = ref<ApiRecord>({})
const myContext = ref<ApiRecord>({})
const lastResult = ref<ApiRecord | null>(null)
const reconcileResult = ref<ApiRecord | null>(null)
const recoverResult = ref<ApiRecord | null>(null)
const reconcileEvent = ref('EVT-STOP-C08-20261211')
const logs = ref<string[]>([])

const grantForm = reactive({
  changeId: 801 as number,
  granter: '主管',
  grantee: '新代班人',
  post: '跨班接收代班',
  reason: '跨班接收8号渠本次停灌，实际负责关闸',
})

const closureForm = reactive({
  side: 'change' as 'change' | 'irrigation',
  targetId: 801 as number,
  canal: '8号渠',
  valve: '8号阀门',
  coupon: 'CPN-ORIG-C08-001',
  operator: '原管水员',
  water: '96.2立方米',
  closedAt: '2026-12-11T23:26',
  idempotency: '',
})

const signForm = reactive({
  changeId: 801 as number,
  coupon: 'CPN-ORIG-C08-001',
  signer: '原管水员',
})

const cases = computed<ApiRecord[]>(() => snapshot.value.cases ?? [])
const permissions = computed<ApiRecord[]>(() => snapshot.value.permissions ?? [])
const coupons = computed<ApiRecord[]>(() => snapshot.value.coupons ?? [])
const todos = computed<ApiRecord[]>(() => snapshot.value.todos ?? [])
const gates = computed<ApiRecord[]>(() => snapshot.value.gate_events ?? [])
const receipts = computed<ApiRecord[]>(() => snapshot.value.receipts ?? [])

const targetOptions = computed(() =>
  cases.value.map((item) => ({
    id: closureForm.side === 'change' ? Number(item.change_id) : Number(item.irrigation_id),
    label: `${item.case_no} · ${item.canal_label} · ${item.valve_label}`,
  })),
)

function formatJson(value: unknown): string {
  if (!value) return '// 暂无数据'
  return JSON.stringify(value, null, 2)
}

function caseStatusText(status: string): string {
  const map: Record<string, string> = {
    handover_window: '交接窗口',
    gate_closed_pending_signoff: '关闸待签收',
    completed: '已完成签收',
    pending_original: '原任务待办',
  }
  return map[status] ?? status
}

function changeNo(id: number): string {
  return cases.value.find((item) => Number(item.change_id) === Number(id))?.change_no ?? `CHG-${id}`
}

function irrigationNo(id: number): string {
  const item = cases.value.find((row) => Number(row.irrigation_id) === Number(id))
  return item?.irrigation_no ?? `IRRI-${id}`
}

function addLog(line: string) {
  const time = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  logs.value.push(`[${time}] ${line}`)
}

function showResult(result: ApiRecord, successPrefix = '操作完成') {
  lastResult.value = result
  if (result?.ok === false) {
    errorMessage.value = String(result.message || '操作被拒绝')
    successMessage.value = ''
    addLog(`拒绝：${errorMessage.value}`)
  } else {
    errorMessage.value = ''
    successMessage.value = String(result.message || successPrefix)
    addLog(successMessage.value)
  }
}

function normalizeTime(value: string): string {
  if (!value) return new Date().toISOString()
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return `${value}:00+08:00`
  return value
}

async function refresh() {
  loading.value = true
  errorMessage.value = ''
  try {
    snapshot.value = await stopProxyApi.snapshot()
    await loadMyContext(false)
    await runReconcile(false)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '数据刷新失败'
  } finally {
    loading.value = false
  }
}

async function loadMyContext(showError = true) {
  try {
    myContext.value = await stopProxyApi.myContext(person.value.trim() || '匿名岗位')
  } catch (error) {
    if (showError) errorMessage.value = error instanceof Error ? error.message : '权限查询失败'
  }
}

function syncClosureTarget() {
  const options = targetOptions.value
  const targetExists = options.some((option) => option.id === Number(closureForm.targetId))
  if (!targetExists && options.length > 0) {
    closureForm.targetId = options[0].id
  }
  const selected = cases.value.find((item) => {
    const id = closureForm.side === 'change' ? Number(item.change_id) : Number(item.irrigation_id)
    return id === Number(closureForm.targetId)
  })
  if (!selected) return
  closureForm.canal = selected.canal_label || String(selected.canal_no || '')
  closureForm.valve = selected.valve_label || String(selected.valve_no || '')
  if (closureForm.side === 'change' && closureForm.targetId === 801) {
    closureForm.coupon = selected.original_coupon_no || closureForm.coupon
    closureForm.operator = selected.original_operator || closureForm.operator
  }
  if (closureForm.side === 'irrigation' && closureForm.targetId === 811) {
    closureForm.coupon = selected.original_coupon_no || closureForm.coupon
    closureForm.operator = selected.original_operator || closureForm.operator
  }
}

async function runGrant() {
  busyAction.value = 'grant'
  try {
    const result = await stopProxyApi.grant({
      change_id: Number(grantForm.changeId),
      granter: grantForm.granter,
      grantee: grantForm.grantee,
      grantee_post: grantForm.post,
      reason: grantForm.reason,
      canal_no: '8号渠',
      valve_no: '8号阀门',
    })
    showResult(result, '授权完成')
    if (result.ok && result.coupon?.coupon_no) {
      closureForm.coupon = result.coupon.coupon_no
      closureForm.operator = grantForm.grantee
      signForm.coupon = result.coupon.coupon_no
      signForm.signer = grantForm.grantee
    }
    await refresh()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '授权失败'
  } finally {
    busyAction.value = ''
  }
}

function buildClosurePayload(): ApiRecord {
  const payload: ApiRecord = {
    canal_no: closureForm.canal,
    valve_no: closureForm.valve,
    coupon_no: closureForm.coupon,
    operator: closureForm.operator,
    water_volume: closureForm.water,
    closed_at: normalizeTime(closureForm.closedAt),
    side: closureForm.side,
  }
  if (closureForm.idempotency.trim()) payload.idempotency_key = closureForm.idempotency.trim()
  if (closureForm.side === 'change') payload.change_id = Number(closureForm.targetId)
  else payload.irrigation_id = Number(closureForm.targetId)
  return payload
}

async function runClosure(prepare: boolean) {
  busyAction.value = 'closure'
  try {
    const payload = buildClosurePayload()
    const result = prepare ? await stopProxyApi.prepare(payload) : await stopProxyApi.submitGate(payload)
    showResult(result, prepare ? '关闸准备已提交' : '关闸提交已处理')
    await refresh()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '关闸提交失败'
  } finally {
    busyAction.value = ''
  }
}

async function denyCanal9() {
  closureForm.side = 'change'
  closureForm.targetId = 802
  closureForm.canal = '9号渠'
  closureForm.valve = '9号阀门'
  closureForm.coupon = permissions.value.find((item) => item.permission_type === 'temporary_proxy' && item.canal_no === '8')?.coupon_no || 'CPN-PROXY-C8-001'
  closureForm.operator = '新代班人'
  closureForm.water = '12.3立方米'
  busyAction.value = 'closure'
  try {
    const result = await stopProxyApi.submitGate(buildClosurePayload())
    showResult(result, '越渠尝试已被拒绝')
    await refresh()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '越渠验证失败'
  } finally {
    busyAction.value = ''
  }
}

function useOriginalSign() {
  signForm.changeId = 801
  signForm.coupon = 'CPN-ORIG-C08-001'
  signForm.signer = '原管水员'
}

function useProxySign() {
  signForm.changeId = 801
  signForm.coupon = permissions.value.find((item) => item.permission_type === 'temporary_proxy' && item.canal_no === '8')?.coupon_no || 'CPN-PROXY-C8-001'
  signForm.signer = '新代班人'
}

async function runSign() {
  busyAction.value = 'sign'
  try {
    const result = await stopProxyApi.sign({
      change_id: Number(signForm.changeId),
      coupon_no: signForm.coupon,
      signer: signForm.signer,
    })
    showResult(result, '签收完成')
    await refresh()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '签收失败'
  } finally {
    busyAction.value = ''
  }
}

async function runReconcile(showError = true) {
  try {
    reconcileResult.value = await stopProxyApi.reconcile({ event_id: reconcileEvent.value })
  } catch (error) {
    if (showError) errorMessage.value = error instanceof Error ? error.message : '对账失败'
  }
}

async function runRecover() {
  try {
    recoverResult.value = await stopProxyApi.recover({ event_id: reconcileEvent.value })
    lastResult.value = recoverResult.value
    successMessage.value = recoverResult.value.message || '已恢复原单办理上下文'
    errorMessage.value = ''
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '恢复失败'
  }
}

async function resetScenario(scenario: 'handover' | 'early_closed') {
  busyAction.value = 'drill'
  logs.value = []
  try {
    addLog(`重置剧本：${scenario}`)
    snapshot.value = await stopProxyApi.bootstrap(scenario, true)
    reconcileEvent.value = scenario === 'early_closed' ? 'EVT-STOP-C08-20261211' : 'EVT-STOP-C08-20261211'
    recoverResult.value = null
    lastResult.value = null
    await loadMyContext(false)
    await runReconcile()
    successMessage.value = scenario === 'early_closed' ? '已载入授权前实际关闸且已有旧回执的剧本。' : '已恢复到两人交接窗口初始状态。'
    errorMessage.value = ''
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '剧本重置失败'
  } finally {
    busyAction.value = ''
  }
}

async function runMainDrill() {
  busyAction.value = 'drill'
  logs.value = []
  errorMessage.value = ''
  try {
    addLog('重置标准交接剧本')
    await stopProxyApi.bootstrap('handover', true)

    addLog('主管向新代班人授予 8 号渠临时代办权限并签发生效联')
    const grant = await stopProxyApi.grant({
      change_id: 801,
      irrigation_id: 811,
      canal_no: '8号渠',
      valve_no: '8号阀门',
      granter: '主管',
      grantee: '新代班人',
      grantee_post: '跨班接收代班',
    })
    if (!grant.ok) throw new Error(grant.message)
    const proxyCoupon = grant.coupon.coupon_no

    addLog('原管水员凭原联从变更侧提交实际关闸，水量 96.2 立方米')
    const originalClose = await stopProxyApi.submitGate({
      change_id: 801,
      event_id: 'EVT-STOP-C08-20261211',
      canal_no: '8号渠',
      valve_no: '8号阀门',
      coupon_no: 'CPN-ORIG-C08-001',
      operator: '原管水员',
      water_volume: '96.2立方米',
      closed_at: '2026-12-11T23:26:00+08:00',
      side: 'change',
      idempotency_key: 'UI-DRILL-ORIG-CLOSE',
    })
    addLog(originalClose.message)
    if (!originalClose.valid_stop) throw new Error('原人关闸未成为权威事件')

    addLog('新代班人在灌溉安排提交同一号阀门和 120 立方米读数')
    const duplicate = await stopProxyApi.submitGate({
      irrigation_id: 811,
      change_id: 801,
      event_id: 'EVT-STOP-C08-20261211',
      canal_no: '8号渠',
      valve_no: 'V08',
      coupon_no: proxyCoupon,
      operator: '新代班人',
      water_volume: 120,
      closed_at: '2026-12-11T23:28:00+08:00',
      side: 'irrigation',
      idempotency_key: 'UI-DRILL-PROXY-DUP',
    })
    addLog(duplicate.message)
    if (duplicate.outcome !== 'duplicate_waiting') throw new Error('同阀重复提交未进入对账等待')

    addLog('从两边待办对账：原人可继续签收，代班等待现场回复')
    reconcileResult.value = await stopProxyApi.reconcile({ event_id: 'EVT-STOP-C08-20261211' })
    addLog(`对账结论：${reconcileResult.value.items[0].decision.reason}`)

    addLog('验证 8 号渠代办联不能办 9 号渠')
    const c9 = await stopProxyApi.submitGate({
      change_id: 802,
      canal_no: '9号渠',
      valve_no: '9号阀门',
      coupon_no: proxyCoupon,
      operator: '新代班人',
      water_volume: 12.3,
      side: 'change',
    })
    addLog(c9.ok ? '异常：C9 未被拒绝' : `C9 已拒绝：${c9.message}`)

    addLog('验证代班不能绕过主关闸独立签收')
    const proxySign = await stopProxyApi.sign({ change_id: 801, coupon_no: proxyCoupon, signer: '新代班人' })
    addLog(proxySign.ok ? '异常：代班抢签成功' : `抢签已拒绝：${proxySign.message}`)

    addLog('原管水员凭原联完成变更签收，生成只读旧回执')
    const signed = await stopProxyApi.sign({
      change_id: 801,
      coupon_no: 'CPN-ORIG-C08-001',
      signer: '原管水员',
    })
    showResult(signed, '8号渠交接演练完成')
    addLog(signed.message)

    reconcileEvent.value = 'EVT-STOP-C08-20261211'
    await refresh()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '演练失败'
    addLog(`演练失败：${errorMessage.value}`)
  } finally {
    busyAction.value = ''
  }
}

onMounted(refresh)
</script>

<style scoped>
.stop-page { display: flex; flex-direction: column; gap: 16px; }
.message-row { min-height: 24px; }
.success-text { color: #166534; background: #dcfce7; border: 1px solid #86efac; padding: 8px 12px; border-radius: 8px; margin: 0; }
.hint-text { color: var(--muted); margin: 0; font-size: 13px; }
.actor-bar { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 14px; }
.actor-bar label { display: flex; flex-direction: column; gap: 5px; font-size: 12px; color: var(--muted); min-width: 260px; }
.actor-bar input, .stop-form input, .stop-form select, .reconcile-bar select { border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; background: #fff; }
.actor-summary { display: flex; gap: 14px; font-size: 13px; color: var(--muted); margin-left: auto; }
.actor-summary strong { color: #192e27; font-size: 18px; margin-left: 4px; }
.drill-log { background: #173c32; color: #d5e4db; border-radius: 12px; padding: 12px 16px; }
.drill-log h3 { margin: 0 0 8px; font-size: 15px; color: #fff; }
.drill-log ol { margin: 0; padding-left: 22px; display: grid; gap: 4px; font-size: 13px; }
.log-error { color: #fecaca; }
.case-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 14px; }
.case-card, .panel { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 16px; }
.case-title { display: flex; justify-content: space-between; gap: 10px; align-items: flex-start; }
.case-title h3, .panel h3 { margin: 0 0 8px; font-size: 17px; }
.badge { display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 12px; background: #e6ede7; color: #344e40; white-space: nowrap; }
.badge-active { background: #dcfce7; color: #166534; }
.badge-done { background: #e0e7ff; color: #3730a3; }
.phase-completed { background: #dcfce7; color: #166534; }
.phase-gate_closed_pending_signoff { background: #fef3c7; color: #92400e; }
.phase-handover_window { background: #e0f2fe; color: #075985; }
.kv-grid { display: grid; grid-template-columns: 92px 1fr; gap: 6px 10px; margin: 10px 0 0; font-size: 13px; }
.kv-grid dt { color: var(--muted); }
.kv-grid dd { margin: 0; word-break: break-all; }
.work-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 14px; }
.panel-hint { color: var(--muted); font-size: 12px; margin: 0 0 12px; line-height: 1.6; }
.stop-form { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.stop-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.stop-form .wide { grid-column: 1 / -1; }
.form-actions { grid-column: 1 / -1; display: flex; gap: 8px; flex-wrap: wrap; }
.btn.danger { background: #fff; border-color: #fca5a5; color: #b42318; }
.reconcile-bar { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.reconcile-bar select { flex: 1; min-width: 260px; }
.decision-box { margin-top: 12px; padding: 12px; border-radius: 8px; background: #f6f8fb; border: 1px solid var(--border); font-size: 13px; }
.decision-box h4 { margin: 0 0 8px; }
.decision-box p { margin: 4px 0; }
.decision-box .reason { color: var(--muted); line-height: 1.6; }
.table-panel h3 { margin-bottom: 12px; }
.two-table-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 14px; }
.yes { color: #166534; font-weight: 700; }
.no { color: #b42318; font-weight: 700; }
.readonly-tag { display: inline-block; background: #f1f5f9; border: 1px solid #cbd5e1; color: #334155; border-radius: 4px; padding: 0 5px; font-size: 11px; }
.json-box { background: #101828; color: #d1fae5; border-radius: 8px; padding: 12px; max-height: 360px; overflow: auto; font-size: 12px; line-height: 1.5; margin: 10px 0 0; white-space: pre-wrap; word-break: break-all; }
.raw-panel summary { cursor: pointer; font-weight: 700; }
small { color: var(--muted); }
@media (max-width: 720px) {
  .stop-form { grid-template-columns: 1fr; }
  .actor-summary { margin-left: 0; width: 100%; flex-wrap: wrap; }
  .work-grid, .case-grid, .two-table-grid { grid-template-columns: 1fr; }
}
</style>
