<template>
  <section class="explorer-page">
    <header class="section-header">
      <div>
        <h1>Explorador de Dados & Proveniência</h1>
        <p>Catálogo unificado de fontes, contratos versionados, qualidade e linhagem Bronze → Silver → Gold.</p>
      </div>
      <div class="filters-row">
        <input v-model="searchText" type="search" placeholder="Filtrar datasets ou fontes..." class="input-field" />
        <select v-model="selectedDomain" class="input-field">
          <option value="">Todos os domínios</option>
          <option value="territory_demography">Território & Demografia</option>
          <option value="education">Educação</option>
          <option value="health">Saúde</option>
          <option value="infrastructure">Infraestrutura</option>
        </select>
      </div>
    </header>

    <div class="catalog-layout">
      <div class="dataset-list">
        <article
          v-for="ds in filteredDatasets"
          :key="datasetKey(ds)"
          class="dataset-card"
          :class="{ active: selectedId === datasetKey(ds) }"
          @click="selectDataset(datasetKey(ds))"
        >
          <div class="card-top">
            <span class="domain-tag">{{ ds.domain }}</span>
            <span class="status-tag">{{ ds.operational_status || 'active' }}</span>
          </div>
          <h3>{{ ds.name }}</h3>
          <p class="ds-meta">
            <code>{{ datasetKey(ds) }}</code> · Fonte: <strong>{{ ds.source_id }}</strong> · v{{ ds.schema_version || ds.version || '1.0' }}
          </p>
        </article>
      </div>

      <aside class="detail-pane" v-if="selectedMetadata">
        <h2>Detalhes & Linhagem — <code>{{ selectedId }}</code></h2>
        <div v-if="contractObj" class="meta-block">
          <p><strong>Instituição:</strong> {{ contractObj.institution }}</p>
          <p><strong>Licença:</strong> {{ contractObj.license }}</p>
          <p><strong>Resolução espacial:</strong> {{ contractObj.geography?.spatial_resolution }} ({{ contractObj.geography?.crs }})</p>
          <p><strong>Atualização:</strong> {{ contractObj.temporal?.update_frequency }}</p>
        </div>

        <div v-if="contractObj?.limitations?.length" class="meta-block warn">
          <h4>Limitações Conhecidas</h4>
          <ul>
            <li v-for="(lim, i) in contractObj.limitations" :key="i">{{ lim }}</li>
          </ul>
        </div>

        <div v-if="selectedMetadata.latest_quality_report" class="meta-block">
          <h4>Último Relatório de Qualidade</h4>
          <pre>{{ JSON.stringify(selectedMetadata.latest_quality_report, null, 2) }}</pre>
        </div>

        <div v-if="lineageData" class="meta-block">
          <h4>Ativos e Versões Registrados</h4>
          <p>
            Versões: {{ (lineageData.versions as unknown[] | undefined)?.length ?? 0 }} ·
            Execuções: {{ (lineageData.runs as unknown[] | undefined)?.length ?? 0 }} ·
            Ativos Lakehouse: {{ (lineageData.assets as unknown[] | undefined)?.length ?? 0 }}
          </p>
        </div>
      </aside>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { atlasApi, type DatasetItem } from '@/services/atlasApi'

const datasets = ref<DatasetItem[]>([])
const searchText = ref('')
const selectedDomain = ref('')
const selectedId = ref('')
const selectedMetadata = ref<Record<string, unknown> | null>(null)
const lineageData = ref<Record<string, unknown> | null>(null)

function datasetKey(ds: DatasetItem): string {
  return ds.dataset_id || ds.id || ''
}

const filteredDatasets = computed(() =>
  datasets.value.filter((d) => {
    const matchesDomain = !selectedDomain.value || d.domain === selectedDomain.value
    const q = searchText.value.trim().toLowerCase()
    const matchesQ =
      !q ||
      d.name.toLowerCase().includes(q) ||
      datasetKey(d).toLowerCase().includes(q) ||
      d.source_id.toLowerCase().includes(q)
    return matchesDomain && matchesQ
  })
)

const contractObj = computed(() => {
  return (selectedMetadata.value?.contract as Record<string, any> | undefined) || null
})

async function selectDataset(id: string) {
  selectedId.value = id
  lineageData.value = null
  try {
    selectedMetadata.value = await atlasApi.getDatasetMetadata(id)
    lineageData.value = await atlasApi.getDatasetLineage(id).catch(() => null)
  } catch (err) {
    console.error(err)
  }
}

onMounted(async () => {
  const res = await atlasApi.listDatasets()
  datasets.value = res.datasets
  if (datasets.value.length) {
    await selectDataset(datasetKey(datasets.value[0]))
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
.section-header p { font-size: 0.88rem; color: #475569; margin-top: 0.25rem; }
.filters-row { display: flex; gap: 0.6rem; flex-wrap: wrap; }
.input-field { padding: 0.5rem 0.75rem; border: 1px solid #cbd5e1; border-radius: 10px; font-size: 0.85rem; background: #fff; }
.catalog-layout { display: grid; grid-template-columns: 1fr 1.15fr; gap: 1.25rem; align-items: start; }
@media (max-width: 900px) { .catalog-layout { grid-template-columns: 1fr; } }
.dataset-list { display: flex; flex-direction: column; gap: 0.75rem; }
.dataset-card {
  background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 1rem; cursor: pointer;
}
.dataset-card.active { border-color: #2563eb; background: #eff6ff; }
.card-top { display: flex; justify-content: space-between; margin-bottom: 0.45rem; font-size: 0.72rem; font-weight: 700; }
.domain-tag { color: #2563eb; text-transform: uppercase; }
.status-tag { color: #15803d; background: #dcfce7; padding: 0.1rem 0.5rem; border-radius: 999px; }
.dataset-card h3 { font-size: 0.96rem; margin-bottom: 0.35rem; }
.ds-meta { font-size: 0.78rem; color: #475569; }
.detail-pane { background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 1.25rem; display: flex; flex-direction: column; gap: 0.9rem; }
.detail-pane h2 { font-size: 1.05rem; }
.meta-block { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 0.85rem; font-size: 0.83rem; line-height: 1.5; }
.meta-block.warn { background: #fffbeb; border-color: #fde68a; }
.meta-block ul { margin-left: 1.1rem; margin-top: 0.35rem; }
pre { font-size: 0.74rem; overflow-x: auto; margin-top: 0.35rem; }
</style>
