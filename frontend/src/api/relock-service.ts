/** 整组改闸接口：圈定同向申请、办理改闸、查询结果单、编发船计划。 */
import { request } from './client'
import type {
  LockCapacity,
  PassageReceipt,
  RelockApplication,
  RelockResult,
  SailingCheck,
  SailingPlan,
} from '@/data/relock'

async function read<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  if (!response.ok) {
    let detail = `接口返回 ${response.status}`
    try {
      const body = await response.json()
      if (body?.detail) detail = String(body.detail)
      else if (body?.message) detail = String(body.message)
    } catch {
      /* 响应不是 JSON 时保留状态码说明 */
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

function post<T>(path: string, body: unknown): Promise<T> {
  return read<T>(path, { method: 'POST', body: JSON.stringify(body) })
}

export function listApplications(): Promise<{ items: RelockApplication[]; total: number }> {
  return read('/api/relock/applications')
}

export function createApplication(values: {
  booking_ids: number[]
  target_lock: string
  relock_window: string
}): Promise<{ ok: boolean; message: string; entry?: RelockApplication }> {
  return post('/api/relock/applications', values)
}

export function processApplication(
  applicationId: number,
): Promise<{ ok: boolean; message: string; entry?: RelockResult }> {
  return post(`/api/relock/applications/${applicationId}/process`, {})
}

export function getResult(resultId: number): Promise<RelockResult> {
  return read(`/api/relock/results/${resultId}`)
}

export function sailingCheck(resultId: number): Promise<SailingCheck> {
  return read(`/api/relock/results/${resultId}/sailing-check`)
}

export function issueSailingPlan(
  resultId: number,
  vesselId: number,
  credential: string,
): Promise<{ ok: boolean; message: string; entry?: SailingPlan }> {
  return post(`/api/relock/results/${resultId}/sailing-plans`, {
    vessel_id: vesselId,
    credential,
  })
}

export function listCapacities(): Promise<{ items: LockCapacity[] }> {
  return read('/api/relock/capacities')
}

export function listReceipts(): Promise<{ items: PassageReceipt[]; total: number }> {
  return read('/api/relock/receipts')
}

export function listSailingPlans(
  resultId?: number,
): Promise<{ items: SailingPlan[]; total: number }> {
  const query = resultId ? `?result_id=${resultId}` : ''
  return read(`/api/relock/sailing-plans${query}`)
}
