<template>
  <section class="explorer-page">
    <header class="section-header">
      <div>
        <h1>Governança & Observabilidade</h1>
        <p>Monitoramento de execuções de ingestão, saúde do banco, métricas Prometheus e consumo do Atlas Intelligence.</p>
      </div>
      <button class="btn-secondary" @click="refreshAll">Atualizar</button>
    </header>

    <div class="kpi-grid">
      <article class="kpi-card">
        <span class="kpi-label">Status API / Banco</span>
        <strong class="kpi-value">{{ health?.status || '—' }}</strong>
        <span class="kpi-meta">atlas_meta pronto: {{ health?.atlas_meta_ready ? 'Sim' : 'Não' }}</span>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Requisições IA (30d)</span>
        <strong class="kpi-value">{{ aiSummary?.total_requests ?? 0 }}</strong>
        <span class="kpi-meta">Bloqueadas por segurança: {{ aiSummary?.blocked_requests ?? 0 }}</span>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Tokens OpenAI (30d)</span>
        <strong class="kpi-value">{{ Number(aiSummary?.total_tokens ?? 0).toLocaleString('pt-BR') }}</strong>
        <span class="kpi-meta">Latência média: {{ aiSummary?.avg_latency_ms ?? 0 }} ms</span>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Custo Estimado IA (30d)</span>
        <strong class="kpi-value">US$ {{ Number(aiSummary?.estimated_cost_usd ?? 0).toFixed(4) }}</strong>
        <span class="kpi-meta">Modelo padrão: {{ aiUsage?.default_model || '—' }}</span>
      </article>
    </div>

    <section class="panel">
      <h2>Histórico de Execuções de Ingestão (<code>atlas_meta.ingestion_runs</code>)</h2>
      <div class="table-wrap" v-if="runs.length">
        <table>
          <thead>
            <tr>
              <th>Run ID</th>
              <th>Dataset</th>
              <th>Tipo</th>
              <th>Status</th>
              <th>Válidos</th>
              <th>Rejeitados</th>
              <th>SHA-256</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="run in runs" :key="String(run.run_id)">
              <td><code>{{ String(run.run_id).slice(0, 8) }}</code></td>
              <td><code>{{ run.dataset_id }}</code></td>
              <td>{{ run.run_type }}</td>
              <td><span class="status-pill">{{ run.status }}</span></td>
              <td>{{ run.records_valid ?? '—' }}</td>
              <td>{{ run.records_rejected ?? '—' }}</td>
              <td><code>{{ run.sha256 ? String(run.sha256).slice(0, 12) : '—' }}</code></td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="empty-note">Nenhuma execução registrada ainda em <code>atlas_meta.ingestion_runs</code>.</p>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { atlasApi } from '@/services/atlasApi'

const health = ref<Record<string, unknown> | null>(null)
const aiUsage = ref<Record<string, unknown> | null>(null)
const runs = ref<Record<string, unknown>[]>([])

const aiSummary = computed(() => (aiUsage.value?.summary as Record<string, unknown> | undefined) || null)

async function refreshAll() {
  const [h, u, r] = await Promise.all([
    atlasApi.getSystemHealth().catch(() => null),
    atlasApi.getAiUsage(30).catch(() => null),
    atlasApi.listIngestionRuns(30).catch(() => ({ count: 0, runs: [] })),
  ])
  health.value = h
  aiUsage.value = u
  runs.value = r.runs
}

onMounted(refreshAll)
</script>

<style scoped>
.explorer-page {
  height: 100%; overflow-y: auto; padding: 5.25rem 2rem 2.5rem;
  max-width: 1240px; margin: 0 auto; display: flex; flex-direction: column; gap: 1.25rem;
}
.section-header { display: flex; justify-content: space-between; align-items: flex-end; gap: 1rem; flex-wrap: wrap; }
.section-header h1 { font-size: 1.45rem; }
.section-header p { font-size: 0.88rem; color: #475569; margin-top: 0.2rem; }
.btn-secondary { background: #fff; border: 1px solid #cbd5e1; border-radius: 10px; padding: 0.5rem 0.9rem; font-weight: 600; cursor: pointer; font-size: 0.82rem; }
.kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 1rem; }
.kpi-card { background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 1.1rem; display: flex; flex-direction: column; gap: 0.3rem; }
.kpi-label { font-size: 0.73rem; font-weight: 600; color: #64748b; text-transform: uppercase; }
.kpi-value { font-size: 1.55rem; color: #0f172a; }
.kpi-meta { font-size: 0.76rem; color: #475569; }
.panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 1.2rem; }
.panel h2 { font-size: 1rem; margin-bottom: 0.8rem; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 0.8rem; }
th, td { text-align: left; padding: 0.55rem 0.7rem; border-bottom: 1px solid #f1f5f9; }
th { color: #64748b; }
.status-pill { background: #dbeafe; color: #1d4ed8; padding: 0.15rem 0.55rem; border-radius: 999px; font-weight: 600; font-size: 0.73rem; }
.empty-note { font-size: 0.83rem; color: #64748b; }
</style>
