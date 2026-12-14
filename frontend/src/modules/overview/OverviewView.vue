<template>
  <section class="explorer-page">
    <header class="page-hero">
      <div>
        <span class="badge">ROOTL ATLAS v2.0 · ARQUITETURA NACIONAL</span>
        <h1>Inteligência Territorial Integrada — Mato Grosso</h1>
        <p class="subtitle">
          Dados públicos geoespaciais, estatísticos e de infraestrutura conectados com
          proveniência verificável, motor analítico DuckDB/PostGIS e assistente IA controlado.
        </p>
      </div>
      <div class="hero-actions">
        <button class="btn-primary" @click="nav.navigateTo('map')">Explorar Mapa 2D/3D</button>
        <button class="btn-secondary" @click="nav.navigateTo('intelligence')">Abrir Atlas Intelligence</button>
      </div>
    </header>

    <div class="kpi-grid">
      <article class="kpi-card">
        <span class="kpi-label">Datasets com Contrato</span>
        <strong class="kpi-value">{{ info?.contracts_loaded.datasets ?? '—' }}</strong>
        <span class="kpi-meta">IBGE · INEP · DATASUS/CNES · OSM</span>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Indicadores Formais</span>
        <strong class="kpi-value">{{ info?.contracts_loaded.indicators ?? '—' }}</strong>
        <span class="kpi-meta">Com fórmula, unidade e limitações</span>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Camadas MVT Ativas</span>
        <strong class="kpi-value">{{ info?.mvt_layers.length ?? '—' }}</strong>
        <span class="kpi-meta">ST_AsMVT em tempo real no PostGIS</span>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Ferramentas IA (Read-Only)</span>
        <strong class="kpi-value">{{ info?.contracts_loaded.ai_tools ?? '—' }}</strong>
        <span class="kpi-meta">OpenAI Responses API + Guardrails</span>
      </article>
    </div>

    <div class="module-cards">
      <article
        v-for="item in nav.sections.filter((s) => s.id !== 'overview')"
        :key="item.id"
        class="module-card"
        @click="nav.navigateTo(item.id)"
      >
        <h3>{{ item.label }}</h3>
        <p>{{ item.description }}</p>
        <span class="module-link">Acessar →</span>
      </article>
    </div>

    <section class="panel" v-if="recentRuns.length">
      <h2>Atividade Recente dos Pipelines</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Dataset</th>
              <th>Tipo</th>
              <th>Status</th>
              <th>Válidos</th>
              <th>Rejeitados</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="run in recentRuns.slice(0, 6)" :key="String(run.run_id)">
              <td><code>{{ run.dataset_id }}</code></td>
              <td>{{ run.run_type }}</td>
              <td><span class="status-pill">{{ run.status }}</span></td>
              <td>{{ run.records_valid ?? '—' }}</td>
              <td>{{ run.records_rejected ?? '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <p v-if="errorMsg" class="error-banner">{{ errorMsg }}</p>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { atlasApi, type SystemInfo } from '@/services/atlasApi'
import { useNavigationStore } from '@/stores/navigationStore'

const nav = useNavigationStore()
const info = ref<SystemInfo | null>(null)
const recentRuns = ref<Record<string, unknown>[]>([])
const errorMsg = ref('')

onMounted(async () => {
  try {
    const [sysInfo, runsRes] = await Promise.all([
      atlasApi.getSystemInfo(),
      atlasApi.listIngestionRuns(6).catch(() => ({ count: 0, runs: [] })),
    ])
    info.value = sysInfo
    recentRuns.value = runsRes.runs
  } catch (err) {
    errorMsg.value = 'Não foi possível conectar à API /api/v1. Verifique se o backend está ativo.'
    console.error(err)
  }
})
</script>

<style scoped>
.explorer-page {
  height: 100%;
  overflow-y: auto;
  padding: 5.25rem 2rem 2.5rem;
  max-width: 1240px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 1.5rem;
}
.page-hero {
  background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
  color: #f8fafc;
  padding: 2rem;
  border-radius: 18px;
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 1.5rem;
  flex-wrap: wrap;
}
.badge {
  display: inline-block;
  font-size: 0.7rem;
  font-weight: 700;
  letter-spacing: 0.08em;
  background: rgba(255, 255, 255, 0.14);
  padding: 0.25rem 0.65rem;
  border-radius: 999px;
  margin-bottom: 0.6rem;
}
.page-hero h1 { font-size: 1.7rem; margin-bottom: 0.5rem; }
.subtitle { color: #cbd5e1; max-width: 680px; line-height: 1.5; font-size: 0.92rem; }
.hero-actions { display: flex; gap: 0.75rem; flex-wrap: wrap; }
.btn-primary, .btn-secondary {
  border: none; border-radius: 10px; padding: 0.65rem 1.1rem; font-weight: 600;
  cursor: pointer; font-size: 0.85rem;
}
.btn-primary { background: #3b82f6; color: #fff; }
.btn-secondary { background: rgba(255, 255, 255, 0.14); color: #fff; }
.kpi-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 1rem;
}
.kpi-card {
  background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 1.15rem;
  display: flex; flex-direction: column; gap: 0.35rem;
}
.kpi-label { font-size: 0.75rem; font-weight: 600; color: #64748b; text-transform: uppercase; }
.kpi-value { font-size: 1.85rem; color: #0f172a; }
.kpi-meta { font-size: 0.76rem; color: #475569; }
.module-cards {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 1rem;
}
.module-card {
  background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 1.15rem;
  cursor: pointer; transition: transform 0.15s, border-color 0.15s;
  display: flex; flex-direction: column; gap: 0.45rem;
}
.module-card:hover { transform: translateY(-2px); border-color: #3b82f6; }
.module-card h3 { font-size: 1rem; color: #0f172a; }
.module-card p { font-size: 0.83rem; color: #475569; line-height: 1.4; flex: 1; }
.module-link { font-size: 0.8rem; font-weight: 700; color: #2563eb; }
.panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 1.25rem; }
.panel h2 { font-size: 1rem; margin-bottom: 0.85rem; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 0.83rem; }
th, td { text-align: left; padding: 0.55rem 0.75rem; border-bottom: 1px solid #f1f5f9; }
th { color: #64748b; font-weight: 600; }
.status-pill { background: #dbeafe; color: #1d4ed8; padding: 0.15rem 0.55rem; border-radius: 999px; font-weight: 600; font-size: 0.74rem; }
.error-banner { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; padding: 0.75rem 1rem; border-radius: 10px; font-size: 0.85rem; }
</style>
