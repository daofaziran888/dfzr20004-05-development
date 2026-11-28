<template>
  <section class="page" data-module="relock">
    <header class="page-head">
      <div>
        <h2>整组改闸</h2>
        <p class="page-desc">
          调度员圈定同一原船闸、同一方向的一组已确认过闸申请，整组提交改闸，办理后取得改闸结果单；
          再凭结果单编发船计划，新旧凭证分别放船。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-batch" type="button" @click="openBatch">
          圈选整组改闸
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">整组申请</span>
        <strong class="stat-value">{{ applications.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待办理</span>
        <strong class="stat-value">{{ applications.filter((item) => item.pending).length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已出具结果单</span>
        <strong class="stat-value">{{ applications.filter((item) => item.结果单号).length }}</strong>
      </article>
    </div>

    <table class="data-table">
      <thead>
        <tr>
          <th>申请编号</th><th>原船闸</th><th>目标船闸</th><th>航向</th>
          <th>改闸时段</th><th>船数</th><th>状态</th><th>结果单</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in applications" :key="item.id" :data-testid="`app-${item.id}`">
          <td>{{ item.申请编号 }}</td>
          <td>{{ item.原船闸 }}</td>
          <td>{{ item.目标船闸 }}</td>
          <td>{{ item.航向 }}</td>
          <td>{{ item.改闸时段 }}</td>
          <td>{{ item.请求书数 ?? item.requests.length }}</td>
          <td>{{ item.status }}{{ item.abnormal ? '（有异常）' : '' }}</td>
          <td>
            <button
              v-if="item.结果单号"
              class="link"
              type="button"
              :data-testid="`result-${item.id}`"
              @click="loadResult(Number(item.结果单号))"
            >
              查看结果单
            </button>
            <span v-else>—</span>
          </td>
          <td>
            <button
              class="link"
              type="button"
              :data-testid="`process-${item.id}`"
              @click="process(item)"
            >
              办理整组改闸
            </button>
          </td>
        </tr>
        <tr v-if="!applications.length">
          <td colspan="9" class="empty-state">暂无整组改闸申请，先圈选同向申请</td>
        </tr>
      </tbody>
    </table>

    <p v-if="message" class="page-foot" data-testid="relock-message">{{ message }}</p>
    <p v-if="errorMessage" class="error-text" data-testid="relock-error">{{ errorMessage }}</p>

    <section v-if="result" class="relock-result" data-testid="result-sheet">
      <header class="page-head">
        <div>
          <h3>改闸结果单 {{ result.结果单号 }}</h3>
          <p class="page-desc">
            申请 {{ result.申请编号 }} · {{ result.原船闸 }} → {{ result.目标船闸 }} ·
            {{ result.航向 }} · {{ result.改闸时段 }}
          </p>
        </div>
        <div class="page-actions">
          <span>容量 {{ result.容量 }} / 已用 {{ result.已用位 }}</span>
          <span>成功 {{ result.成功数 }}</span>
          <span>等候 {{ result.等候数 }}</span>
          <span>受阻 {{ result.受阻数 }}</span>
        </div>
      </header>

      <table class="data-table">
        <thead>
          <tr>
            <th>船号</th><th>航次</th><th>原回执</th><th>新回执</th>
            <th>改闸结果</th><th>可发船时刻</th><th>需回原闸候报</th><th>说明</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="line in result.lines"
            :key="line.请求id"
            :data-testid="`line-${line.vessel_id}`"
            :data-status="line.结果"
          >
            <td>{{ line.船号 }}</td>
            <td>{{ line.航次编号 }}</td>
            <td>{{ line.原回执编号 || '—' }}</td>
            <td>{{ line.新回执编号 || '—' }}</td>
            <td>{{ line.结果 }}</td>
            <td>{{ line.可发船时刻 || '—' }}</td>
            <td>{{ line.需回原闸候报 ? '是' : '否' }}</td>
            <td>{{ line.说明 }}</td>
          </tr>
        </tbody>
      </table>

      <section v-if="check" class="sailing-check" data-testid="sailing-check">
        <header class="page-head">
          <div>
            <h3>发船计划核对</h3>
            <p class="page-desc">
              按收到的新旧凭证分别编发船计划；同船同结果单只发一次。
            </p>
          </div>
          <div class="page-actions">
            <span data-testid="new-side">新证可发 {{ check.new_side.可发船数 }} 艘</span>
            <span data-testid="old-side">旧证可发 {{ check.old_side.可发船数 }} 艘</span>
            <span data-testid="report-side">需回原闸候报 {{ check.需回原闸候报.length }} 艘</span>
          </div>
        </header>

        <table class="data-table">
          <thead>
            <tr>
              <th>船号</th><th>凭证类型</th><th>凭证编号</th><th>通行时段</th>
              <th>可发船时刻</th><th>需回原闸候报</th><th>船计划</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="line in check.lines" :key="line.船号" :data-testid="`check-${line.船号}`">
              <td>{{ line.船号 }}</td>
              <td>{{ line.凭证类型 }}</td>
              <td>{{ line.凭证编号 || '—' }}</td>
              <td>{{ line.通行时段 || '—' }}</td>
              <td>{{ line.可发船时刻 || '—' }}</td>
              <td>{{ line.需回原闸候报 ? '是' : '否' }}</td>
              <td>{{ line.计划编号 || '—' }}</td>
              <td>
                <button
                  class="link"
                  type="button"
                  :disabled="!line.可发船"
                  :data-testid="`plan-${line.船号}`"
                  @click="issuePlan(line)"
                >
                  凭{{ line.凭证类型 }}编发船计划
                </button>
              </td>
            </tr>
          </tbody>
        </table>
        <p class="page-desc" data-testid="plan-count">
          已编发船计划：新证 {{ check.new_side.已编发计划数 }} 艘，旧证 {{ check.old_side.已编发计划数 }} 艘
        </p>
      </section>
    </section>

    <div v-if="showBatch" class="modal-backdrop" data-testid="batch-modal">
      <form class="modal" @submit.prevent="submitBatch">
        <h3>圈选整组改闸</h3>
        <label class="create-field">
          <span>原船闸</span>
          <input v-model="batchFields.originLock" data-testid="batch-origin" required />
        </label>
        <label class="create-field">
          <span>航向</span>
          <input v-model="batchFields.direction" data-testid="batch-direction" required />
        </label>
        <label class="create-field">
          <span>目标船闸</span>
          <input v-model="batchFields.targetLock" data-testid="batch-target" required />
        </label>
        <label class="create-field">
          <span>改闸时段（YYYY-MM-DD HH:MM-HH:MM）</span>
          <input v-model="batchFields.window" data-testid="batch-window" required />
        </label>
        <label class="create-field">
          <span>过闸申请编号（逗号分隔）</span>
          <input v-model="batchFields.bookingIds" data-testid="batch-bookings" required />
        </label>
        <label class="create-field">
          <span>容量提示</span>
          <input :value="capacityHint" readonly />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showBatch = false">取消</button>
          <button class="btn primary" data-testid="submit-batch" type="submit">提交整组改闸</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createApplication,
  getResult,
  issueSailingPlan,
  listApplications,
  listCapacities,
  processApplication,
  sailingCheck,
} from '@/api/relock-service'
import type {
  LockCapacity,
  RelockApplication,
  RelockResult,
  SailingCheck,
  SailingCheckLine,
} from '@/data/relock'

const applications = ref<(RelockApplication & { 请求书数?: number })[]>([])
const capacities = ref<LockCapacity[]>([])
const result = ref<RelockResult | null>(null)
const check = ref<SailingCheck | null>(null)
const message = ref('')
const errorMessage = ref('')
const showBatch = ref(false)
const batchFields = ref({
  originLock: '',
  direction: '下行',
  targetLock: '',
  window: '',
  bookingIds: '',
})

const capacityHint = computed(() => {
  const matched = capacities.value.find(
    (item) => item.船闸名称 === batchFields.value.targetLock.trim()
      && item.航向 === batchFields.value.direction.trim(),
  )
  return matched ? `${matched.船闸名称}${matched.航向}容量 ${matched.容量}` : '目标闸该方向未登记容量'
})

function openBatch() {
  message.value = ''
  errorMessage.value = ''
  showBatch.value = true
}

async function reload() {
  const payload = await listApplications()
  applications.value = payload.items
  capacities.value = (await listCapacities()).items
}

async function submitBatch() {
  errorMessage.value = ''
  message.value = ''
  try {
    const bookingIds = batchFields.value.bookingIds
      .split(/[,，\s]+/)
      .map((item) => Number(item.trim()))
      .filter((item) => Number.isInteger(item) && item > 0)
    const outcome = await createApplication({
      booking_ids: bookingIds,
      target_lock: batchFields.value.targetLock.trim(),
      relock_window: batchFields.value.window.trim(),
    })
    if (!outcome.ok) throw new Error(outcome.message)
    showBatch.value = false
    message.value = outcome.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '整组改闸申请提交失败'
  }
}

async function process(application: RelockApplication) {
  errorMessage.value = ''
  message.value = ''
  try {
    const outcome = await processApplication(application.id)
    if (!outcome.ok || !outcome.entry) throw new Error(outcome.message)
    message.value = outcome.message
    await reload()
    await loadResult(outcome.entry.id)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '整组改闸办理失败'
  }
}

async function loadResult(resultId: number) {
  errorMessage.value = ''
  try {
    result.value = await getResult(resultId)
    check.value = await sailingCheck(resultId)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '改闸结果单读取失败'
  }
}

async function issuePlan(line: SailingCheckLine) {
  if (!result.value) return
  errorMessage.value = ''
  message.value = ''
  try {
    const outcome = await issueSailingPlan(result.value.id, line.vessel_id, line.凭证类型)
    if (!outcome.ok) throw new Error(outcome.message)
    message.value = outcome.message
    await loadResult(result.value.id)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '船计划编发失败'
  }
}

onMounted(async () => {
  try {
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '整组改闸数据读取失败'
  }
})
</script>

<style scoped>
.relock-result { margin-top: 20px; }
.sailing-check { margin-top: 20px; }
button.link:disabled { color: var(--muted); cursor: not-allowed; }
</style>
