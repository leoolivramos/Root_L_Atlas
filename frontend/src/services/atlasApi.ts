// frontend/src/services/atlasApi.ts
// Cliente tipado para a API v1 do RootL Atlas v2.0 (ADR-006)

import axios from 'axios'

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'

export const apiClient = axios.create({
  baseURL: `${API_BASE_URL}/api/v1`,
  timeout: 45_000,
  headers: {
    'Content-Type': 'application/json',
  },
})

export interface SystemInfo {
  product: string
  version: string
  api_prefix: string
  initial_territory: {
    state: string
    ibge_code: string
    architecture_scope: string
  }
  mvt_layers: string[]
  contracts_loaded: {
    datasets: number
    indicators: number
    ai_tools: number
  }
}

export interface DatasetItem {
  id?: string
  dataset_id?: string
  source_id: string
  name: string
  domain: string
  schema_version?: string
  version?: string
  license?: string
  operational_status?: string
  limitations?: string[]
}

export interface IndicatorItem {
  id?: string
  indicator_id?: string
  name: string
  description?: string
  domain: string
  unit: string
  formula: string
  sources: string[]
  methodology_version: string
  limitations?: string[]
}

export interface TerritoryItem {
  territory_id: string
  ibge_code: string
  name: string
  type: string
  state_abbr?: string
  area_km2?: number
}

export interface AiStructuredResponse {
  answer: string
  result?: Record<string, unknown> | null
  territories: string[]
  reference_period?: string | null
  methodology?: { id?: string; description?: string }
  sources: string[]
  limitations: string[]
  visualization?: {
    type: 'chart' | 'map'
    specification: Record<string, unknown>
  } | null
  evidence_verified: boolean
  tools_executed: string[]
}

export interface AiMessageResponse {
  conversation_id: string
  message_id: string
  status: string
  response: AiStructuredResponse
  tool_calls: Array<{ tool: string; status: string; cached?: boolean }>
  usage: {
    model: string
    input_tokens: number
    output_tokens: number
    total_tokens: number
    estimated_cost_usd: number
    latency_ms: number
  }
}

export const atlasApi = {
  async getSystemInfo(): Promise<SystemInfo> {
    const { data } = await apiClient.get<SystemInfo>('/system/info')
    return data
  },
  async getSystemHealth(): Promise<Record<string, unknown>> {
    const { data } = await apiClient.get('/system/health')
    return data
  },
  async listSources(): Promise<{ count: number; sources: Record<string, unknown>[] }> {
    const { data } = await apiClient.get('/sources')
    return data
  },
  async listDatasets(domain?: string): Promise<{ count: number; datasets: DatasetItem[] }> {
    const { data } = await apiClient.get('/datasets', { params: domain ? { domain } : undefined })
    return data
  },
  async getDatasetMetadata(datasetId: string): Promise<Record<string, unknown>> {
    const { data } = await apiClient.get(`/datasets/${encodeURIComponent(datasetId)}/metadata`)
    return data
  },
  async getDatasetLineage(datasetId: string): Promise<Record<string, unknown>> {
    const { data } = await apiClient.get(`/lineage/datasets/${encodeURIComponent(datasetId)}`)
    return data
  },
  async listIndicators(domain?: string): Promise<{ count: number; indicators: IndicatorItem[] }> {
    const { data } = await apiClient.get('/indicators', { params: domain ? { domain } : undefined })
    return data
  },
  async getIndicatorValues(indicatorId: string, limit = 30): Promise<{ values: Record<string, unknown>[] }> {
    const { data } = await apiClient.get(`/indicators/${encodeURIComponent(indicatorId)}/values`, {
      params: { limit },
    })
    return data
  },
  async getIndicatorSeries(indicatorId: string, territoryId: string): Promise<Record<string, unknown>> {
    const { data } = await apiClient.get(`/indicators/${encodeURIComponent(indicatorId)}/series`, {
      params: { territory_id: territoryId },
    })
    return data
  },
  async compareIndicators(
    territoryCodes: string[],
    indicatorIds: string[]
  ): Promise<Record<string, unknown>> {
    const { data } = await apiClient.post('/indicators/compare', {
      territory_codes: territoryCodes,
      indicator_ids: indicatorIds,
    })
    return data
  },
  async listTerritories(params?: {
    type?: string
    q?: string
    limit?: number
  }): Promise<{ count: number; territories: TerritoryItem[] }> {
    const { data } = await apiClient.get('/territories', { params })
    return data
  },
  async runCrossAnalysis(
    analysisType: 'population_vs_schools' | 'population_vs_health' | 'roads_vs_schools',
    limit = 15
  ): Promise<Record<string, unknown>> {
    const { data } = await apiClient.post('/analytics/cross-analysis', {
      analysis_type: analysisType,
      limit,
    })
    return data
  },
  async listIngestionRuns(limit = 30): Promise<{ count: number; runs: Record<string, unknown>[] }> {
    const { data } = await apiClient.get('/ingestion/runs', { params: { limit } })
    return data
  },
  async createAiConversation(
    title?: string,
    territoryContext?: Record<string, unknown>
  ): Promise<{ conversation_id: string }> {
    const { data } = await apiClient.post('/ai/conversations', {
      title: title || 'Investigação Territorial',
      territory_context: territoryContext || { state: 'MT', ibge_code: '51' },
    })
    return data
  },
  async sendAiMessage(
    conversationId: string,
    message: string,
    territoryContext?: Record<string, unknown>
  ): Promise<AiMessageResponse> {
    const { data } = await apiClient.post<AiMessageResponse>(
      `/ai/conversations/${encodeURIComponent(conversationId)}/messages`,
      { message, territory_context: territoryContext }
    )
    return data
  },
  async sendAiFeedback(
    conversationId: string,
    messageId: string,
    rating: -1 | 1,
    comment?: string
  ): Promise<void> {
    await apiClient.post(
      `/ai/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}/feedback`,
      { rating, comment }
    )
  },
  async getAiUsage(days = 30): Promise<Record<string, unknown>> {
    const { data } = await apiClient.get('/ai/usage', { params: { days } })
    return data
  },
  getIndicatorCsvUrl(indicatorId: string): string {
    return `${API_BASE_URL}/api/v1/indicators/${encodeURIComponent(indicatorId)}/values?format=csv`
  },
  getMunicipalityReportUrl(ibgeCode: string, format: 'json' | 'csv' | 'markdown' = 'markdown'): string {
    return `${API_BASE_URL}/api/v1/reports/municipality/${encodeURIComponent(ibgeCode)}?format=${format}`
  },
}
