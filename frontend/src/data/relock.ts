/** 整组改闸数据层类型：与后端 /api/relock 返回结构一致。 */

export type RelockRequest = {
  id: number
  application_id: number
  booking_id?: number
  voyage_id?: number
  vessel_id: number
  船号: string
  航次编号?: string
  原船闸: string
  目标船闸: string
  航向: string
  原回执编号?: string
  原通行时段?: string
  改闸时段: string
  新回执编号?: string
  结果单号?: number
  结果说明?: string
  最近办理时间?: string
}

export type RelockApplication = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  申请编号: string
  原船闸: string
  目标船闸: string
  航向: string
  改闸时段: string
  申请船数: number
  结果单号?: number | null
  负责人: string
  备注说明?: string
  requests: RelockRequest[]
}

export type RelockLine = {
  序号: number
  请求id: number
  船号: string
  vessel_id: number
  voyage_id?: number
  航次编号: string
  原船闸: string
  原回执编号?: string
  原通行时段?: string
  目标船闸: string
  改闸时段: string
  新回执编号?: string
  结果: string
  说明: string
  可发船时刻: string
  需回原闸候报: boolean
  结果单号?: string
  最近办理时间?: string
}

export type RelockResult = {
  id: number
  status: string
  结果单号: string
  application_id: number
  申请编号: string
  原船闸: string
  目标船闸: string
  航向: string
  改闸时段: string
  容量: number
  已用位: number
  成功数: number
  等候数: number
  受阻数: number
  办理次数: number
  出具时间: string
  application_status: string
  lines: RelockLine[]
}

export type SailingSide = {
  凭证类型: string
  可发船数: number
  已编发计划数: number
  船只: string[]
}

export type SailingCheckLine = {
  船号: string
  vessel_id: number
  结果: string
  凭证类型: string
  凭证编号: string
  通行时段: string
  可发船时刻: string
  可发船: boolean
  需回原闸候报: boolean
  计划编号?: string
}

export type SailingCheck = {
  found: boolean
  结果单号: string
  application_id: number
  申请编号: string
  原船闸: string
  目标船闸: string
  航向: string
  改闸时段: string
  容量: number
  已用位: number
  new_side: SailingSide
  old_side: SailingSide
  需回原闸候报: string[]
  lines: SailingCheckLine[]
}

export type SailingPlan = {
  id: number
  计划编号: string
  船号: string
  结果单号: string
  凭证类型: string
  凭证编号: string
  通行时段: string
  可发船时刻: string
  需回原闸候报: boolean
}

export type PassageReceipt = {
  id: number
  status: string
  回执编号: string
  vessel_id: number
  船号: string
  船闸名称: string
  航向: string
  通行时段: string
  锁定状态: string
  原回执编号?: string
  结果单号?: string
}

export type LockCapacity = {
  id: number
  船闸名称: string
  航向: string
  容量: number
}
