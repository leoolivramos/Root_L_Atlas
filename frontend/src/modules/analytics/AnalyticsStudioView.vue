<template>
  <section class="explorer-page">
    <header class="section-header">
      <div>
        <h1>Analytics Studio</h1>
        <p>Indicadores formais, rankings estaduais, comparação entre municípios, cruzamentos e exportação aberta.</p>
      </div>
      <div class="header-actions" v-if="selectedIndicatorId">
        <a :href="atlasApi.getIndicatorCsvUrl(selectedIndicatorId)" target="_blank" class="btn-export">
          Exportar CSV
        </a>
      </div>
    </header>

    <div class="controls-bar">
      <label class="field-group">
        <span>Indicador</span>
        <select v-model="selectedIndicatorId" class="input-field" @change="loadIndicatorValues">
          <option v-for="ind in indicators" :key="indKey(ind)" :value="indKey(ind)">
            {{ ind.name }} ({{ ind.unit }})
          </option>
        </select>
      </label>

      <label class="field-group">
        <span>Comparar municípios (códigos IBGE separados por vírgula)</span>
        <input v-model="compareCodesInput" type="text" class="input-field" placeholder="5103403, 5108402, 5107602" />
      </label>

      <button class="btn-primary" @click="runComparison">Comparar</button>

      <label class="field-group">
        <span>Cruzamento exploratório</span>
        <select v-model="crossType" class="input-field" @change="loadCrossAnalysis">
          <option value="population_vs_schools">População × Escolas</option>
          <option value="population_vs_health">População × Saúde (CNES/SUS)</option>
          <option value="roads_vs_schools">Rede Viária (OSM) × Escolas</option>
        </select>
      </label>
    </div>

    <div class="studio-grid">
      <section class="panel">
        <h2>Top Municípios — {{ activeIndicator?.name }}</h2>
        <p class="formula-note" v-if="activeIndicator">
          Fórmula: <code>{{ activeIndicator.formula }}</code> · Fontes: {{ activeIndicator.sources?.join(', ') }}
        </p>

        <div v-if="rankingRows.length" class="bar-chart">
          <div v-for="row in rankingRows.slice(0, 12)" :key="String(row.ibge_code)" class="bar-row">
            <span class="bar-label">{{ row.territory_name || row.ibge_code }}</span>
            <div class="bar-track">
              <div class="bar-fill" :style="{ width: barWidth(Number(row.value || 0)) }" />
            </div>
            <span class="bar-val">{{ formatNumber(row.value) }}</span>
          </div>
        </div>
        <p v-else class="empty-note">
          Nenhum valor computado ainda em <code>atlas.indicator_values</code>. Execute <code>make indicators-compute</code> após a carga dos dados.
        </p>
      </section>

      <section class="panel" v-if="comparisonResult">
        <h2>Comparação entre Municípios</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Código IBGE</th>
                <th v-for="indId in (comparisonResult.indicators as string[])" :key="indId">{{ indId }}</th>
                <th>Relatório</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="code in (comparisonResult.territories as string[])" :key="code">
                <td><code>{{ code }}</code></td>
                <td v-for="indId in (comparisonResult.indicators as string[])" :key="indId">
                  {{ formatNumber((comparisonResult.matrix as any)?.[code]?.[indId]?.value) }}
                </td>
                <td>
                  <a :href="atlasApi.getMunicipalityReportUrl(code, 'markdown')" target="_blank" class="mini-link">MD</a>
                  ·
                  <a :href="atlasApi.getMunicipalityReportUrl(code, 'csv')" target="_blank" class="mini-link">CSV</a>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <ul v-if="(comparisonResult.warnings as string[] | undefined)?.length" class="warnings-list">
          <li v-for="(w, idx) in (comparisonResult.warnings as string[])" :key="idx">{{ w }}</li>
        </ul>
      </section>
    </div>

    <section class="panel" v-if="crossResult">
      <h2>{{ crossResult.question }}</h2>
      <p class="method-note">{{ crossResult.methodological_note }}</p>
      <div class="table-wrap" v-if="(crossResult.results as any[])?.length">
        <table>
          <thead>
            <tr>
              <th v-for="col in Object.keys((crossResult.results as any[])[0])" :key="col">{{ col }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(r, idx) in (crossResult.results as any[])" :key="idx">
              <td v-for="col in Object.keys((crossResult.results as any[])[0])" :key="col">{{ r[col] ?? 'NULL' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { atlasApi, type IndicatorItem } from '@/services/atlasApi'

const indicators = ref<IndicatorItem[]>([])
const selectedIndicatorId = ref('')
const rankingRows = ref<Record<string, unknown>[]>([])
const compareCodesInput = ref('5103403, 5108402, 5107602')
const comparisonResult = ref<Record<string, unknown> | null>(null)
const crossType = ref<'population_vs_schools' | 'population_vs_health' | 'roads_vs_schools'>('population_vs_schools')
const crossResult = ref<Record<string, unknown> | null>(null)

function indKey(i: IndicatorItem): string {
  return i.indicator_id || i.id || ''
}

const activeIndicator = computed(() =>
  indicators.value.find((i) => indKey(i) === selectedIndicatorId.value) || null
)

const maxVal = computed(() => {
  const vals = rankingRows.value.map((r) => Number(r.value || 0))
  return Math.max(...vals, 1)
})

function barWidth(v: number): string {
  return `${Math.max(2, Math.min(100, (v / maxVal.value) * 100))}%`
}

function formatNumber(val: unknown): string {
  if (val === null || val === undefined) return 'NULL (ausente)'
  const num = Number(val)
  return Number.isNaN(num) ? String(val) : num.toLocaleString('pt-BR', { maximumFractionDigits: 2 })
}

async function loadIndicatorValues() {
  if (!selectedIndicatorId.value) return
  try {
    const res = await atlasApi.getIndicatorValues(selectedIndicatorId.value, 20)
    rankingRows.value = res.values || []
  } catch {
    rankingRows.value = []
  }
}

async function runComparison() {
  const codes = compareCodesInput.value.split(',').map((s) => s.trim()).filter((s) => s.length === 7)
  if (codes.length < 2 || !selectedIndicatorId.value) return
  try {
    comparisonResult.value = await atlasApi.compareIndicators(codes, [selectedIndicatorId.value])
  } catch (err) {
    console.error(err)
  }
}

async function loadCrossAnalysis() {
  try {
    crossResult.value = await atlasApi.runCrossAnalysis(crossType.value, 12)
  } catch {
    crossResult.value = null
  }
}

onMounted(async () => {
  const res = await atlasApi.listIndicators()
  indicators.value = res.indicators
  if (indicators.value.length) {
    selectedIndicatorId.value = indKey(indicators.value[0])
    await Promise.all([loadIndicatorValues(), loadCrossAnalysis()])
  }
})
</script>

<style scoped>
.explorer-page {
  height: 100%; overflow-y: auto; padding: 5.25rem 2rem 2.5rem;
  max-width: 1240px; margin: 0 auto; display: flex; flex-direction: column; gap: 1.25rem;
}
.section-header { display: flex; justify-content: space-between; align-items: flex-end; gap: 1rem; flex-wrap: wrap; }
.section-header h1 { font-size: 1.45rem; }
.section-header p { font-size: 0.88rem; color: #475569; margin-top: 0.2rem; }
.controls-bar {
  background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 1rem;
  display: flex; align-items: flex-end; gap: 0.9rem; flex-wrap: wrap;
}
.field-group { display: flex; flex-direction: column; gap: 0.3rem; font-size: 0.76rem; font-weight: 600; color: #475569; }
.input-field { padding: 0.5rem 0.75rem; border: 1px solid #cbd5e1; border-radius: 10px; font-size: 0.84rem; background: #fff; min-width: 210px; }
.btn-primary, .btn-export {
  background: #2563eb; color: #fff; border: none; border-radius: 10px; padding: 0.55rem 1rem;
  font-weight: 600; font-size: 0.83rem; cursor: pointer; text-decoration: none;
}
.studio-grid { display: grid; grid-template-columns: 1.15fr 1fr; gap: 1.25rem; align-items: start; }
@media (max-width: 960px) { .studio-grid { grid-template-columns: 1fr; } }
.panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 1.2rem; display: flex; flex-direction: column; gap: 0.8rem; }
.panel h2 { font-size: 1rem; }
.formula-note, .method-note, .empty-note { font-size: 0.8rem; color: #475569; }
.bar-chart { display: flex; flex-direction: column; gap: 0.5rem; }
.bar-row { display: grid; grid-template-columns: 150px 1fr 80px; align-items: center; gap: 0.6rem; font-size: 0.8rem; }
.bar-label { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: #0f172a; font-weight: 500; }
.bar-track { height: 10px; background: #f1f5f9; border-radius: 999px; overflow: hidden; }
.bar-fill { height: 100%; background: linear-gradient(90deg, #2563eb, #38bdf8); border-radius: 999px; }
.bar-val { text-align: right; font-variant-numeric: tabular-nums; font-weight: 600; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 0.8rem; }
th, td { text-align: left; padding: 0.5rem 0.65rem; border-bottom: 1px solid #f1f5f9; }
th { color: #64748b; }
.mini-link { color: #2563eb; font-weight: 600; text-decoration: none; }
.warnings-list { font-size: 0.78rem; color: #92400e; background: #fffbeb; padding: 0.6rem 1.2rem; border-radius: 8px; }
</style>
